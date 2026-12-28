#!/usr/bin/python3
import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from database_network import strip_restored_connections
from gyulab_settings import internal_domain

# ==============================
# GyuLab Project Restore Engine
# ==============================

PROJECT_ROOT = Path("/srv/projects")
BACKUP_ROOT = Path("/var/lib/gyulab/backups")
DELETED_ROOT = Path("/var/lib/gyulab/deleted")

NGINX_AVAILABLE = Path("/etc/nginx/sites-available")
NGINX_ENABLED = Path("/etc/nginx/sites-enabled")

CA_CERT = "/etc/gyulab/pki/ca/rootCA.crt"
REGISTRY = "/usr/local/bin/gyulab-registry"
LOCK_FILE = "/run/lock/gyulab-provision.lock"

RESERVED_NAMES = {
    "admin", "api", "main", "portfolio",
    "postgres", "mysql", "mongodb",
    "ns", "server", "db", "monitor",
    "storage", "staging", "test",
    "ai", "default",
}


def run(*args, capture=False):
    result = subprocess.run(
        args,
        check=True,
        text=True,
        capture_output=capture,
    )

    return result.stdout.strip() if capture else None


def trusted_path(path):
    info = path.lstat()

    if path.is_symlink():
        raise ValueError(f"Symlink rejected: {path}")

    if info.st_uid != 0:
        raise ValueError(f"Not owned by root: {path}")

    if info.st_mode & 0o022:
        raise ValueError(f"Unsafe permissions: {path}")

    if not (
        stat.S_ISREG(info.st_mode)
        or stat.S_ISDIR(info.st_mode)
    ):
        raise ValueError(f"Unsupported file type: {path}")


def validate_tree(root):
    trusted_path(root)

    for directory, dirs, files in os.walk(root):
        for name in dirs + files:
            trusted_path(Path(directory) / name)


def validate_backup_path(path):
    path = Path(os.path.abspath(path))

    if path.parent not in {BACKUP_ROOT, DELETED_ROOT}:
        raise ValueError("Backup location is not allowed")

    for parent in reversed(path.parents):
        trusted_path(parent)

    trusted_path(path)

    if not path.is_dir():
        raise ValueError("Backup directory required")

    return path


def verify_checksum(backup):
    archive = backup / "backup.tar.gz"
    checksum = backup / "backup.sha256"
    complete = backup / "COMPLETE"

    for path in (archive, checksum, complete):
        trusted_path(path)

        if not path.is_file():
            raise ValueError(f"Missing backup file: {path}")

    expected = checksum.read_text().split()[0]

    with archive.open("rb") as file:
        actual = hashlib.file_digest(
            file, "sha256"
        ).hexdigest()

    if actual != expected:
        raise ValueError("Backup checksum mismatch")

    print("[OK] SHA-256 checksum verified")

    return archive


def extract_archive(archive, destination):
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()

        for member in members:
            path = Path(member.name)

            if path.is_absolute() or ".." in path.parts:
                raise ValueError("Unsafe archive path")

            if not (member.isfile() or member.isdir()):
                raise ValueError("Unsafe archive member")

            if member.uid != 0 or member.mode & 0o022:
                raise ValueError("Unsafe archive permissions")

        tar.extractall(
            destination,
            members=members,
            filter="data",
        )

    validate_tree(destination)


def validate_metadata(metadata):
    name = metadata["name"]
    port = metadata["port"]

    if not re.fullmatch(r"[a-z][a-z0-9-]{1,39}", name):
        raise ValueError("Invalid project name")

    if name in RESERVED_NAMES:
        raise ValueError("Reserved project name")

    if type(port) is not int or not 8100 <= port <= 8999:
        raise ValueError("Invalid backup port")

    if metadata["stack"] != "fastapi":
        raise ValueError("Unsupported stack")

    if metadata["visibility"] != "private":
        raise ValueError("Only private projects supported")

    if metadata["path"] != str(PROJECT_ROOT / name):
        raise ValueError("Invalid project path")

    if metadata["domain"] != f"{name}.{internal_domain()}":
        raise ValueError("Invalid domain")

    return name, port


def choose_port(preferred):
    projects = json.loads(
        run(REGISTRY, "list", capture=True)
    )

    unavailable = {project["port"] for project in projects}

    for directory in PROJECT_ROOT.iterdir():
        if directory.is_symlink() or not directory.is_dir():
            continue

        env = directory / ".env"

        if env.is_file() and not env.is_symlink():
            for line in env.read_text().splitlines():
                if line.startswith("APP_PORT="):
                    value = line.split("=", 1)[1].strip()

                    if value.isdigit():
                        unavailable.add(int(value))

    listening = run(
        "ss", "-H", "-ltn", capture=True
    )

    for line in listening.splitlines():
        fields = line.split()

        if len(fields) >= 4:
            value = fields[3].rsplit(":", 1)[-1]

            if value.isdigit():
                unavailable.add(int(value))

    if preferred not in unavailable:
        return preferred

    return int(
        run(REGISTRY, "next-port", capture=True)
    )


def update_env(path, name, port):
    trusted_path(path)

    lines = path.read_text().splitlines()

    lines = [
        line for line in lines
        if not re.match(
            r"^\s*(?:export\s+)?(?:PROJECT_NAME|APP_PORT)\s*=",
            line,
        )
    ]

    lines.extend([
        f"PROJECT_NAME={name}",
        f"APP_PORT={port}",
    ])

    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o600)


def nginx_configuration(domain, port):
    return f"""
server {{
    listen 80;
    server_name {domain};
    return 308 https://$host$request_uri;
}}

server {{
    listen 443 ssl;
    server_name {domain};

    include snippets/gyulab-ssl.conf;

    location / {{
        proxy_pass http://127.0.0.1:{port};
        proxy_http_version 1.1;

        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }}
}}
"""


def health_check(url, extra=()):
    for attempt in range(1, 31):
        print(f"Health check attempt: {attempt}")

        result = subprocess.run(
            [
                "curl", "-fsS",
                "--max-time", "5",
                *extra,
                url,
            ],
            capture_output=True,
            text=True,
        )

        if result.returncode == 0:
            print(result.stdout)
            return

        time.sleep(2)

    raise RuntimeError("Health check failed")


def restore(backup, work):
    print("[1/8] Validating backup")

    if backup.parent == BACKUP_ROOT:
        archive = verify_checksum(backup)
        extract_archive(archive, work)
        source = work

    else:
        validate_tree(backup)
        source = backup

    metadata_path = source / "registry.json"
    trusted_path(metadata_path)

    metadata = json.loads(metadata_path.read_text())

    name, preferred_port = validate_metadata(metadata)

    source_project = source / "project"
    validate_tree(source_project)

    for filename in (
        "compose.yaml",
        "Dockerfile",
        ".env",
    ):
        path = source_project / filename
        trusted_path(path)

        if not path.is_file():
            raise ValueError(f"Missing file: {filename}")

    project = PROJECT_ROOT / name
    domain = f"{name}.{internal_domain()}"

    nginx_config = NGINX_AVAILABLE / f"gyulab-{name}"
    nginx_link = NGINX_ENABLED / f"gyulab-{name}"

    for path in (project, nginx_config, nginx_link):
        if path.exists() or path.is_symlink():
            raise ValueError(f"Already exists: {path}")

    projects = json.loads(
        run(REGISTRY, "list", capture=True)
    )

    if any(p["name"] == name for p in projects):
        raise ValueError("Project already registered")

    run("nginx", "-t")

    config_dump = run("nginx", "-T", capture=True)

    if domain in config_dump:
        raise ValueError("Domain already configured")

    port = choose_port(preferred_port)

    print()
    print("================================")
    print(f"Restore project: {name}")
    print(f"Original port: {preferred_port}")
    print(f"Assigned port: {port}")
    print(f"Domain: {domain}")
    print("================================")
    print("Only restore backups you trust.")
    print("Docker volumes are not restored.")

    if input(f"Type '{name}' to confirm: ") != name:
        print("Restore cancelled")
        return

    reserved = False
    created = False
    config_created = False
    link_created = False
    compose_started = False

    compose = [
        "docker", "compose",
        "--project-directory", str(project),
        "-f", str(project / "compose.yaml"),
        "-p", f"gyulab-{name}",
    ]

    try:
        print("[2/8] Reserving registry entry")

        port = int(
            run(
                REGISTRY,
                "reserve",
                name,
                str(port),
                capture=True,
            )
        )

        reserved = True

        print("[3/8] Restoring project files")

        project.mkdir(mode=0o750)
        created = True

        shutil.copytree(
            source_project,
            project,
            dirs_exist_ok=True,
        )

        validate_tree(project)

        update_env(project / ".env", name, port)
        strip_restored_connections(project / "compose.yaml", name)

        print("[4/8] Building Docker container")

        compose_started = True

        run(*compose, "up", "-d", "--build")

        print("[5/8] Checking application health")

        health_check(
            f"http://127.0.0.1:{port}/health"
        )

        print("[6/8] Configuring Nginx")

        with nginx_config.open("x") as file:
            config_created = True

            file.write(
                nginx_configuration(domain, port)
            )

        nginx_config.chmod(0o640)

        nginx_link.symlink_to(nginx_config)
        link_created = True

        run("nginx", "-t")
        run("systemctl", "reload", "nginx")

        print("[7/8] Checking HTTPS")

        health_check(
            f"https://{domain}/health",
            (
                "--cacert", CA_CERT,
                "--resolve",
                f"{domain}:443:127.0.0.1",
            ),
        )

        print("[8/8] Updating registry")

        run(
            REGISTRY,
            "set-status",
            name,
            "deployed",
        )

    except BaseException:
        print("[ERROR] Restore failed")
        print("[ROLLBACK] Cleaning resources")

        if link_created:
            nginx_link.unlink(missing_ok=True)

        if config_created:
            nginx_config.unlink(missing_ok=True)

            if subprocess.run(
                ["nginx", "-t"]
            ).returncode == 0:
                subprocess.run(
                    ["systemctl", "reload", "nginx"]
                )

        if compose_started:
            subprocess.run([*compose, "down"])

        if reserved:
            subprocess.run([
                REGISTRY,
                "set-status",
                name,
                "failed",
            ])

        if created:
            print(f"Project retained: {project}")

        raise

    print()
    print("================================")
    print("Restore successful")
    print(f"Project: {name}")
    print(f"Port: {port}")
    print(f"URL: https://{domain}")
    print("================================")


def main():
    os.umask(0o077)

    if os.geteuid() != 0:
        raise PermissionError("Run with sudo")

    parser = argparse.ArgumentParser(
        description="GyuLab Project Restore Engine"
    )

    parser.add_argument("backup")
    args = parser.parse_args()

    with open(LOCK_FILE, "a") as lock:
        fcntl.flock(
            lock,
            fcntl.LOCK_EX | fcntl.LOCK_NB,
        )

        backup = validate_backup_path(args.backup)

        with tempfile.TemporaryDirectory(
            prefix=".restore-",
            dir=BACKUP_ROOT,
        ) as temporary:
            restore(backup, Path(temporary))


if __name__ == "__main__":
    try:
        main()

    except KeyboardInterrupt:
        print("\nInterrupted", file=sys.stderr)
        sys.exit(130)

    except Exception as error:
        print(f"[ERROR] {error}", file=sys.stderr)
        sys.exit(1)
