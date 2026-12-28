"""Persist project-specific database connectivity under the provisioning lock."""

import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

import yaml


PROJECT_ROOT = Path("/srv/projects")
DATABASE_COMPOSE = Path("/srv/databases/compose.yaml")
CONNECTION_ROOT = Path("/var/lib/gyulab/databases/connections")
REGISTRY = Path("/var/lib/gyulab/registry.db")
ENGINES = ("postgres", "mysql", "mongodb")
MANAGED_LABEL = "org.gyulab.database-network"
PROJECT_LABEL = "org.gyulab.project"


def docker(*args):
    result = subprocess.run(["docker", *args], capture_output=True, text=True)
    if result.returncode:
        # The Compose configuration and Docker errors can contain secrets.
        raise RuntimeError(f"Docker {args[0]} failed (exit {result.returncode})")
    return result.stdout.strip()


def project_network(project):
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,39}", project):
        raise ValueError("Invalid project name")
    return f"gyulab-{project}-db"


def project_path(project):
    project_network(project)
    path = PROJECT_ROOT / project
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError("Project directory missing or unsafe")
    if path.stat().st_uid != 0 or path.stat().st_mode & 0o022:
        raise RuntimeError("Unsafe project directory permissions")
    return path


def read_config(path, root_owned=False):
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"Invalid Compose path: {path}")
    info = path.stat()
    if root_owned and (info.st_uid != 0 or info.st_mode & 0o022):
        raise RuntimeError("Unsafe project Compose permissions")
    if not root_owned and info.st_mode & 0o022:
        raise RuntimeError("Unsafe database Compose permissions")
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError:
        raise RuntimeError(f"Invalid YAML: {path}") from None
    if not isinstance(data, dict) or not isinstance(data.get("services"), dict):
        raise RuntimeError("Invalid Compose configuration")
    return data


def file_snapshot(path):
    if path.is_symlink():
        raise RuntimeError("Unsafe managed file")
    if not path.exists():
        return None
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise RuntimeError("Managed path is not a regular file")
    return path.read_bytes(), stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid


def atomic_write(path, data, mode, uid, gid):
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(fd, mode)
        os.fchown(fd, uid, gid)
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, path)
        dir_fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def restore_file(path, snapshot):
    if snapshot is None:
        path.unlink(missing_ok=True)
    else:
        atomic_write(path, *snapshot)


def write_config(path, config, snapshot):
    if config != yaml.safe_load(snapshot[0]):
        atomic_write(path, yaml.safe_dump(config, sort_keys=False).encode(), *snapshot[1:])


def credential_directory(project):
    for path in (CONNECTION_ROOT, CONNECTION_ROOT / project):
        path.mkdir(mode=0o700, exist_ok=True)
        if path.is_symlink() or not path.is_dir():
            raise RuntimeError("Unsafe connection directory")
        info = path.stat()
        if info.st_uid != 0 or info.st_mode & 0o077:
            raise RuntimeError("Unsafe connection directory permissions")
    return CONNECTION_ROOT / project


def credential_env(project, engine):
    project_network(project)
    if engine not in ENGINES:
        raise ValueError("Unsupported database engine")
    return CONNECTION_ROOT / project / f"{engine}.env"


def credential_data(credentials):
    engine = credentials["engine"]
    prefix = f"GYULAB_{engine.upper()}"
    scheme = {"postgres": "postgresql", "mysql": "mysql", "mongodb": "mongodb"}[engine]
    database = quote(credentials["database"], safe="")
    username = quote(credentials["username"], safe="")
    password = quote(credentials["password"], safe="")
    url = f"{scheme}://{username}:{password}@{credentials['host']}:{credentials['port']}/{database}"
    if engine == "mongodb":
        url += f"?authSource={database}"
    values = {key.upper(): credentials[key] for key in ("host", "port", "database", "username", "password")}
    values["URL"] = url
    return "".join(f"{prefix}_{key}={value}\n" for key, value in values.items()).encode()


def networks(service):
    existing = service.get("networks")
    if existing is None:
        return {"default": None}
    if isinstance(existing, list):
        return dict.fromkeys(existing)
    if isinstance(existing, dict):
        return dict(existing)
    raise RuntimeError("Unsupported Compose networks format")


def env_files(service):
    files = service.get("env_file", [])
    if isinstance(files, str):
        return [files]
    if isinstance(files, list):
        return list(files)
    raise RuntimeError("Unsupported Compose env_file format")


def env_path(entry):
    return entry.get("path") if isinstance(entry, dict) else entry


def set_network(config, service_name, name, attached, alias=None):
    service = config["services"][service_name]
    service_networks = networks(service)
    definitions = config.setdefault("networks", {})
    if definitions is None:
        definitions = config["networks"] = {}
    if attached:
        definition = {"name": name, "external": True}
        if name in definitions and definitions[name] != definition:
            raise RuntimeError("Compose network name collision")
        definitions[name] = definition
        service_networks[name] = {"aliases": [alias]} if alias else None
        if "default" in service_networks and "default" not in definitions:
            definitions["default"] = {}
    else:
        service_networks.pop(name, None)
    if service_networks == {"default": None}:
        service.pop("networks", None)
    else:
        service["networks"] = service_networks
    if not attached and not any(name in networks(item) for item in config["services"].values()):
        definitions.pop(name, None)
    if not definitions:
        config.pop("networks", None)


def set_env_file(config, path, attached):
    service = config["services"]["app"]
    files = env_files(service)
    if attached and not any(env_path(item) == str(path) for item in files):
        files.append(str(path))
    elif not attached:
        files = [item for item in files if env_path(item) != str(path)]
    if files:
        service["env_file"] = files
    else:
        service.pop("env_file", None)


def inspect_network(name, project):
    names = docker("network", "ls", "--format", "{{.Name}}").splitlines()
    if name not in names:
        return None
    raw = docker("network", "inspect", "--format", "{{json .}}", name)
    value = json.loads(raw)
    labels = value.get("Labels") or {}
    if (value.get("Name") != name or value.get("Driver") != "bridge"
            or not value.get("Internal") or labels.get(MANAGED_LABEL) != "true"
            or labels.get(PROJECT_LABEL) != project):
        raise RuntimeError("Docker network name or ownership collision")
    return value


def create_network(name, project):
    docker("network", "create", "--driver", "bridge", "--internal",
           "--label", f"{MANAGED_LABEL}=true", "--label", f"{PROJECT_LABEL}={project}", name)


def container_networks(container):
    return json.loads(docker("inspect", "--type", "container", "--format",
                             "{{json .NetworkSettings.Networks}}", container)) or {}


def set_container_network(container, name, attached, alias=None):
    current = container_networks(container)
    if attached and name not in current:
        args = ["network", "connect"]
        if alias:
            args.extend(("--alias", alias))
        docker(*args, name, container)
    elif not attached and name in current:
        docker("network", "disconnect", name, container)


def app_container(project):
    containers = docker("ps", "-a", "--filter", f"label=com.docker.compose.project=gyulab-{project}",
                        "--filter", "label=com.docker.compose.service=app", "--format", "{{.ID}}").splitlines()
    if len(containers) != 1:
        raise RuntimeError("Expected exactly one project app container")
    return containers[0]


def recreate_app(project, path, running):
    args = ["compose", "--project-directory", str(path), "-f", str(path / "compose.yaml"), "-p", f"gyulab-{project}"]
    if running:
        docker(*args, "up", "-d", "--no-build", "--no-deps", "--force-recreate", "app")
    else:
        docker(*args, "create", "--no-build", "--force-recreate", "app")


def record_status(conn, database_id, name, status):
    conn.execute("""INSERT INTO database_connections(database_id, network_name, status)
                    VALUES (?, ?, ?) ON CONFLICT(database_id) DO UPDATE SET
                    network_name=excluded.network_name, status=excluded.status, updated_at=CURRENT_TIMESTAMP""",
                 (database_id, name, status))
    conn.commit()


def get_connection(conn, database_id):
    return conn.execute("SELECT * FROM database_connections WHERE database_id=?", (database_id,)).fetchone()


def mutate_connection(conn, project, engine, row, credentials, attached):
    name = project_network(project)
    path = project_path(project)
    registered = conn.execute("SELECT path,visibility,deployment_status FROM projects WHERE id=? AND name=?",
                              (row["project_id"], project)).fetchone()
    if not registered or registered["path"] != str(path) or registered["visibility"] != "private" or registered["deployment_status"] != "deployed":
        raise RuntimeError("Project must be a deployed private project")
    env = credential_env(project, engine)
    project_compose = path / "compose.yaml"
    app_config = read_config(project_compose, root_owned=True)
    db_config = read_config(DATABASE_COMPOSE)
    if set(app_config["services"]) != {"app"} or engine not in db_config["services"]:
        raise RuntimeError("Unsupported Compose service layout")
    previous = get_connection(conn, row["id"])
    if previous and previous["network_name"] != name:
        raise RuntimeError("Registry network identity mismatch")
    peers = conn.execute("""SELECT c.status,d.engine,c.network_name FROM database_connections c
                           JOIN databases d ON d.id=c.database_id WHERE d.project_id=? AND d.id<>?""",
                         (row["project_id"], row["id"])).fetchall()
    if any(p["network_name"] != name or p["status"] not in ("attached", "detached") for p in peers):
        raise RuntimeError("Resolve another incomplete project connection first")
    keep_network = attached or any(p["status"] == "attached" for p in peers)
    existing = inspect_network(name, project)
    if not existing and any(p["status"] == "attached" for p in peers):
        raise RuntimeError("Network missing while another engine has an attached connection")
    engine_connected = name in container_networks(engine)
    app = app_container(project)
    running = docker("inspect", "--format", "{{.State.Running}}", app) == "true"
    app_connected = name in container_networks(app)
    if existing:
        app_name = docker("inspect", "--format", "{{.Name}}", app).lstrip("/")
        allowed = {app_name, engine} | {p["engine"] for p in peers if p["status"] == "attached"}
        members = {entry["Name"] for entry in (existing.get("Containers") or {}).values()}
        if members - allowed:
            raise RuntimeError("Unexpected container attached to the project database network")
    credential_directory(project)
    if env.exists() and (env.is_symlink() or env.stat().st_uid != 0 or env.stat().st_mode & 0o077):
        raise RuntimeError("Unsafe credential environment file")
    snapshots = {p: file_snapshot(p) for p in (project_compose, DATABASE_COMPOSE, env)}
    expected_env = credential_data(credentials) if attached else None
    old_env = snapshots[env][0] if snapshots[env] else None
    record_status(conn, row["id"], name, "attaching" if attached else "detaching")

    try:
        if keep_network and not existing:
            create_network(name, project)
        set_network(db_config, engine, name, attached, engine)
        set_network(app_config, "app", name, keep_network)
        set_env_file(app_config, env, attached)
        if attached:
            if old_env != expected_env:
                atomic_write(env, expected_env, 0o600, 0, 0)
            # Connect the shared engine before creating the application's endpoint.
            set_container_network(engine, name, True, engine)
        write_config(DATABASE_COMPOSE, db_config, snapshots[DATABASE_COMPOSE])
        write_config(project_compose, app_config, snapshots[project_compose])
        docker("compose", "--project-directory", str(path), "-f", str(project_compose),
               "-p", f"gyulab-{project}", "config", "--quiet")
        docker("compose", "--project-directory", str(DATABASE_COMPOSE.parent), "-f", str(DATABASE_COMPOSE),
               "config", "--quiet")
        # Recreating only this app applies its environment and network configuration.
        if snapshots[project_compose][0] != project_compose.read_bytes() or app_connected != keep_network or old_env != expected_env:
            recreate_app(project, path, running)
        if not attached:
            set_container_network(engine, name, False)
            env.unlink(missing_ok=True)
        if not keep_network and inspect_network(name, project):
            docker("network", "rm", name)
        record_status(conn, row["id"], name, "attached" if attached else "detached")
    except BaseException:
        try:
            if existing and not inspect_network(name, project):
                create_network(name, project)
            for file, snapshot in snapshots.items():
                restore_file(file, snapshot)
            if engine_connected:
                set_container_network(engine, name, True, engine)
            recreate_app(project, path, running)
            if not engine_connected:
                set_container_network(engine, name, False)
            if not existing and inspect_network(name, project):
                docker("network", "rm", name)
            if previous and previous["status"] in ("attached", "detached"):
                record_status(conn, row["id"], name, previous["status"])
            elif previous:
                record_status(conn, row["id"], name, "failed")
            else:
                conn.execute("DELETE FROM database_connections WHERE database_id=?", (row["id"],))
                conn.commit()
        except BaseException:
            record_status(conn, row["id"], name, "failed")
            raise RuntimeError("Connection rollback failed; retry the same operation to reconcile") from None
        raise

    print(f"{project}/{engine}: {'attached' if attached else 'detached'}")


def attach_database(conn, project, engine, load_credentials):
    row, _, credentials = load_credentials(conn, project, engine)
    pending = conn.execute("""SELECT id FROM database_deletions d WHERE project_name=? AND engine=?
                             AND status IN ('pending','deleting','failed') AND NOT EXISTS
                             (SELECT 1 FROM database_deletion_cancellations c WHERE c.deletion_id=d.id)""",
                           (project, engine)).fetchone()
    if pending:
        raise RuntimeError("Database has an unresolved deletion request")
    mutate_connection(conn, project, engine, row, credentials, True)


def detach_database(conn, project, engine, get_database):
    row = get_database(conn, project, engine)
    mutate_connection(conn, project, engine, row, None, False)


def list_connections(conn, project=None):
    sql = """SELECT p.name AS project,d.engine,c.network_name,COALESCE(c.status,'detached') AS status,c.updated_at
             FROM databases d LEFT JOIN database_connections c ON d.id=c.database_id
             JOIN projects p ON p.id=d.project_id"""
    values = ()
    if project is not None:
        project_network(project)
        sql += " WHERE p.name=?"
        values = (project,)
    rows = []
    for row in conn.execute(sql + " ORDER BY p.name,d.engine", values):
        item = dict(row)
        name = project_network(item["project"])
        if item["network_name"] is not None and name != item["network_name"]:
            item["consistent"] = False
        else:
            try:
                network = inspect_network(name, item["project"])
                item["engine_connected"] = name in container_networks(item["engine"])
                item["app_connected"] = name in container_networks(app_container(item["project"]))
                item["credential_present"] = credential_env(item["project"], item["engine"]).is_file()
                project_config = read_config(project_path(item["project"]) / "compose.yaml", root_owned=True)
                db_config = read_config(DATABASE_COMPOSE)
                item["engine_persistent"] = name in networks(db_config["services"][item["engine"]])
                item["app_persistent"] = name in networks(project_config["services"]["app"])
                item["credential_persistent"] = str(credential_env(item["project"], item["engine"])) in [env_path(x) for x in env_files(project_config["services"]["app"])]
                item["consistent"] = (item["status"] == "attached" and bool(network) and item["engine_connected"] and item["app_connected"] and item["credential_present"] and item["engine_persistent"] and item["app_persistent"] and item["credential_persistent"]) or (item["status"] == "detached" and not item["engine_connected"] and not item["credential_present"] and not item["engine_persistent"] and not item["credential_persistent"])
            except RuntimeError:
                item["consistent"] = False
        rows.append(item)
    print(json.dumps(rows, indent=2))


def require_detached(conn, target, clear_record=False):
    """Block destructive actions before touching the database, even on interrupted attach."""
    row = get_connection(conn, target["id"])
    name = project_network(target["project"])
    if row and (row["status"] != "detached" or row["network_name"] != name):
        raise RuntimeError("Detach the database before this operation")
    if name in container_networks(target["engine"]):
        raise RuntimeError("Database is still connected to the project network")
    db_config = read_config(DATABASE_COMPOSE)
    if name in networks(db_config["services"][target["engine"]]):
        raise RuntimeError("Database Compose still declares the project network")
    env = credential_env(target["project"], target["engine"])
    if env.exists() or env.is_symlink():
        raise RuntimeError("Project database credential injection still exists")
    app_path = PROJECT_ROOT / target["project"] / "compose.yaml"
    if app_path.exists():
        config = read_config(app_path, root_owned=True)
        if str(env) in [env_path(x) for x in env_files(config["services"]["app"])]:
            raise RuntimeError("Project Compose still declares the database credential")
    if clear_record and row:
        conn.execute("DELETE FROM database_connections WHERE database_id=? AND status='detached'", (target["id"],))
        conn.commit()


def strip_restored_connections(path, project):
    """A project backup cannot restore deleted database identities or credentials."""
    config = read_config(path, root_owned=True)
    name = project_network(project)
    service = config["services"]["app"]
    found = name in networks(service) or any(
        env_path(x) in [str(credential_env(project, engine)) for engine in ENGINES]
        for x in env_files(service)
    )
    if not found:
        return
    for engine in ENGINES:
        set_env_file(config, credential_env(project, engine), False)
    set_network(config, "app", name, False)
    write_config(path, config, file_snapshot(path))
    print("Managed database connections must be attached again after project restore.")


def require_project_ready(project):
    name = project_network(project)
    with sqlite3.connect(f"file:{REGISTRY}?mode=ro", uri=True) as conn:
        rows = conn.execute("""SELECT d.engine,c.network_name,c.status FROM databases d
                            JOIN projects p ON p.id=d.project_id
                            JOIN database_connections c ON c.database_id=d.id WHERE p.name=?""",
                            (project,)).fetchall()
    if any(row[1] != name or row[2] not in ("attached", "detached") for row in rows):
        raise RuntimeError("Project has an unresolved database connection; retry attach or detach")
    attached = {engine for engine, _, status in rows if status == "attached"}
    app_config = read_config(project_path(project) / "compose.yaml", root_owned=True)
    db_config = read_config(DATABASE_COMPOSE)
    app = app_config["services"]["app"]
    network = inspect_network(name, project)
    if (name in networks(app)) != bool(attached) or bool(network) != bool(attached):
        raise RuntimeError("Project database network state is inconsistent")
    for engine in ENGINES:
        env = credential_env(project, engine)
        service = db_config["services"].get(engine)
        persistent = service is not None and name in networks(service)
        actual = bool(network and any(endpoint.get("Name") == engine
                                     for endpoint in (network.get("Containers") or {}).values()))
        injected = str(env) in [env_path(x) for x in env_files(app)]
        credentials_exist = env.is_file() and not env.is_symlink() and env.stat().st_uid == 0 and not env.stat().st_mode & 0o077
        if any(value != (engine in attached) for value in (persistent, actual, injected, credentials_exist)):
            raise RuntimeError(f"Project database connection is inconsistent: {engine}")


def require_project_removable(project):
    name = project_network(project)
    if inspect_network(name, project):
        raise RuntimeError("Remove the project database network before deleting the project")
    db_config = read_config(DATABASE_COMPOSE)
    for engine in ENGINES:
        env = credential_env(project, engine)
        service = db_config["services"].get(engine)
        if (service is not None and name in networks(service)) or env.exists() or env.is_symlink():
            raise RuntimeError("Project database connection artifacts still exist")


if __name__ == "__main__":
    try:
        if len(sys.argv) != 3 or sys.argv[1] not in ("ready", "removable"):
            raise ValueError("Usage: database_network.py ready|removable <project>")
        if sys.argv[1] == "ready":
            require_project_ready(sys.argv[2])
        else:
            require_project_removable(sys.argv[2])
    except Exception as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
