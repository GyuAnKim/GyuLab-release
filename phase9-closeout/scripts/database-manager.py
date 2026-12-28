#!/usr/bin/python3

import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys

from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent)
)

from database_restore import restore_test
from database_recovery import restore_database
from mysql_live_recovery import restore_mysql_database
from mongodb_live_recovery import restore_mongodb_database
from database_delete import prepare_deletion, list_deletions
from database_delete_confirm import confirm_deletion, cancel_deletion
from database_recover_deleted import recover_deleted, list_recoveries
from database_network import attach_database, detach_database, list_connections, require_detached
from database_safety import SIMULATION_PROJECTS
from database_operations import restore_managed
from database_recovery import get_target
from database_delete_confirm import get_request
from database_console_safety import suspend_console_access

from database_backup import (
    create_backup,
    list_backups,
    verify_backup,
)
from urllib.parse import quote


# ==============================
# GyuLab Database Management
# ==============================

DB_PATH = Path("/var/lib/gyulab/registry.db")

CREDENTIAL_ROOT = Path(
    "/var/lib/gyulab/databases/credentials"
)

LOCK_PATH = "/run/lock/gyulab-provision.lock"

ENGINES = {
    "postgres": {
        "host": "postgres",
        "port": 5432,
    },
    "mysql": {
        "host": "mysql",
        "port": 3306,
    },
    "mongodb": {
        "host": "mongodb",
        "port": 27017,
    }
}


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def validate_name(name):
    if not re.fullmatch(
        r"[a-z][a-z0-9-]{1,39}", name
    ):
        raise ValueError("Invalid project name")


def get_project(conn, name):
    validate_name(name)

    row = conn.execute(
        "SELECT * FROM projects WHERE name = ?",
        (name,),
    ).fetchone()

    if row is None:
        raise ValueError("Project not found")

    return row


def generate_names(project):
    normalized = project.replace("-", "_")

    suffix = hashlib.sha256(
        project.encode()
    ).hexdigest()[:12]

    database = f"gyu_{normalized}_{suffix}"
    username = f"{database}_u"

    return database, username


def postgres_admin(sql):
    result = subprocess.run(
        [
            "docker", "exec", "-i", "postgres",
            "sh", "-c",
            'PGPASSWORD="$POSTGRES_PASSWORD" '
            'exec psql -X -qAt '
            '-h 127.0.0.1 '
            '-U "$POSTGRES_USER" '
            '-d postgres '
            '-v ON_ERROR_STOP=1',
        ],
        input=sql,
        text=True,
        capture_output=True,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "PostgreSQL administrative operation failed"
        )

    return result.stdout.strip()


def postgres_test(credentials):
    result = subprocess.run(
        [
            "docker", "exec", "-i", "postgres",
            "sh", "-c",
            'IFS= read -r PGPASSWORD; '
            'export PGPASSWORD; '
            'exec psql -X -qAt '
            '-h 127.0.0.1 '
            '-U "$1" -d "$2" '
            '-v ON_ERROR_STOP=1 '
            '-c "SELECT current_database(), current_user;"',
            "sh",
            credentials["username"],
            credentials["database"],
        ],
        input=credentials["password"] + "\n",
        text=True,
        capture_output=True,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Database authentication test failed"
        )

    return result.stdout.strip()



def mysql_admin(sql):
    result = subprocess.run(
        [
            "docker", "exec", "-i", "mysql",
            "sh", "-c",
            'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" '
            'exec mysql -u root '
            '--batch --skip-column-names',
        ],
        input=sql,
        text=True,
        capture_output=True,
        timeout=60,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "MySQL administrative operation failed"
        )

    return result.stdout.strip()


def mysql_test(credentials):
    result = subprocess.run(
        [
            "docker", "exec", "-i", "mysql",
            "sh", "-c",
            'IFS= read -r MYSQL_PWD; '
            'export MYSQL_PWD; '
            'exec mysql --protocol=TCP '
            '-h 127.0.0.1 '
            '-u "$1" --database="$2" '
            '--batch --skip-column-names '
            '-e "SELECT DATABASE(), CURRENT_USER();" ',
            "sh",
            credentials["username"],
            credentials["database"],
        ],
        input=credentials["password"] + "\n",
        text=True,
        capture_output=True,
        timeout=30,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "MySQL authentication test failed"
        )

    return result.stdout.strip()


def mysql_collision(database, username):
    result = mysql_admin(
        f"""
        SELECT (
            EXISTS (
                SELECT 1
                FROM information_schema.schemata
                WHERE schema_name = '{database}'
            )
            OR EXISTS (
                SELECT 1
                FROM mysql.user
                WHERE User = '{username}'
            )
        );
        """
    )

    return result != "0"


def mysql_create_user(username, password):
    mysql_admin(
        f"""
        CREATE USER '{username}'@'%'
        IDENTIFIED BY '{password}';
        """
    )


def mysql_create_database(database, username):
    mysql_admin(
        f"""
        CREATE DATABASE `{database}`
        CHARACTER SET utf8mb4
        COLLATE utf8mb4_0900_ai_ci;

        GRANT ALL PRIVILEGES
        ON `{database}`.*
        TO '{username}'@'%';
        """
    )



def mongo_run(script):
    result = subprocess.run(
        [
            "docker", "exec", "-i", "mongodb",
            "mongosh", "--nodb", "--quiet",
            "--file", "/dev/stdin",
        ],
        input=script,
        text=True,
        capture_output=True,
        timeout=60,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "MongoDB operation failed"
        )

    return result.stdout.strip()


def mongo_admin(script):
    prefix = """
    const conn = new Mongo(
        "mongodb://127.0.0.1:27017"
    );

    const admin = conn.getDB("admin");

    const auth = admin.auth(
        process.env.MONGO_INITDB_ROOT_USERNAME,
        process.env.MONGO_INITDB_ROOT_PASSWORD
    );

    if (auth !== 1 && auth?.ok !== 1) {
        throw new Error("Admin authentication failed");
    }
    """

    return mongo_run(prefix + script)


def mongo_collision(database, username):
    database_json = json.dumps(database)
    username_json = json.dumps(username)

    result = mongo_admin(
        f"""
        const target = conn.getDB({database_json});

        const databases = admin.runCommand({{
            listDatabases: 1,
            nameOnly: true
        }});

        if (databases.ok !== 1) {{
            throw new Error("Database listing failed");
        }}

        const exists = databases.databases.some(
            item => item.name === {database_json}
        );

        const user = target.getUser({username_json});

        print(exists || user !== null
            ? "COLLISION"
            : "AVAILABLE");
        """
    )

    return result.splitlines()[-1:] != ["AVAILABLE"]


def mongo_create_user(database, username, password):
    mongo_admin(
        f"""
        const target = conn.getDB(
            {json.dumps(database)}
        );

        target.createUser({{
            user: {json.dumps(username)},
            pwd: {json.dumps(password)},
            roles: [
                {{
                    role: "readWrite",
                    db: {json.dumps(database)}
                }}
            ]
        }});
        """
    )


def mongo_create_database(database):
    mongo_admin(
        f"""
        const target = conn.getDB(
            {json.dumps(database)}
        );

        const result = target.runCommand({{
            create: "_gyulab_metadata"
        }});

        if (result.ok !== 1) {{
            throw new Error("Database initialization failed");
        }}
        """
    )


def mongo_test(credentials):
    username = json.dumps(credentials["username"])
    password = json.dumps(credentials["password"])
    database = json.dumps(credentials["database"])

    result = mongo_run(
        f"""
        const username = {username};
        const password = {password};
        const database = {database};

        const conn = new Mongo(
            "mongodb://127.0.0.1:27017"
        );

        const target = conn.getDB(database);

        const auth = target.auth(
            username,
            password
        );

        if (auth !== 1 && auth?.ok !== 1) {{
            throw new Error("Authentication failed");
        }}

        const status = target.runCommand({{
            connectionStatus: 1
        }});

        if (
            status.ok !== 1 ||
            !status.authInfo.authenticatedUsers.some(
                item => item.user === username &&
                        item.db === database
            )
        ) {{
            throw new Error("Unexpected authenticated user");
        }}

        const collection = target.getCollection(
            "_gyulab_metadata"
        );

        collection.findOne();

        print("AUTH_OK");
        """
    )

    if result.splitlines()[-1:] != ["AUTH_OK"]:
        raise RuntimeError(
            "MongoDB authentication test failed"
        )

    return "MongoDB authentication successful"


def save_credentials(path, credentials):
    fd = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )

    with os.fdopen(fd, "w") as file:
        json.dump(credentials, file, indent=2)
        file.flush()
        os.fsync(file.fileno())


def get_database(conn, project, engine):
    row = conn.execute(
        """
        SELECT d.*, p.name AS project
        FROM databases d
        JOIN projects p ON p.id = d.project_id
        WHERE p.name = ? AND d.engine = ?
        """,
        (project, engine),
    ).fetchone()

    if row is None:
        raise ValueError("Database not registered")

    return row


def list_databases(conn):
    rows = conn.execute(
        """
        SELECT p.name AS project,
               d.engine,
               d.database_name,
               d.username,
               d.status
        FROM databases d
        JOIN projects p ON p.id = d.project_id
        ORDER BY p.name, d.engine
        """
    ).fetchall()

    print(json.dumps(
        [dict(row) for row in rows],
        indent=2,
    ))


def database_info(conn, project, engine):
    row = get_database(conn, project, engine)
    print(json.dumps(dict(row), indent=2))


def set_status(conn, database_id, status):
    conn.execute(
        """
        UPDATE databases
        SET status = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (status, database_id),
    )

    conn.commit()


def create_database(conn, project_name, engine):
    project = get_project(conn, project_name)

    if project["deployment_status"] != "deployed":
        raise ValueError("Project is not deployed")

    if engine not in ENGINES:
        raise ValueError("Engine not supported yet")

    database, username = generate_names(project_name)

    if engine == "mysql":
        suffix = hashlib.sha256(
            project_name.encode()
        ).hexdigest()[:12]

        normalized = project_name.replace("-", "_")[:12]

        # Avoid wildcard characters in MySQL database grants.
        database = f"gyu{normalized.replace('_', '')}{suffix}"
        username = f"{database}u"

    password = secrets.token_hex(32)

    credential_path = (
        CREDENTIAL_ROOT /
        f"{project_name}-{engine}.json"
    )

    if os.path.lexists(credential_path):
        raise ValueError("Credential file already exists")

    existing = conn.execute(
        """
        SELECT id FROM databases
        WHERE project_id = ? AND engine = ?
        """,
        (project["id"], engine),
    ).fetchone()

    if existing:
        raise ValueError("Database already registered")

    # Check for existing database resources

    if engine == "postgres":
        collision = postgres_admin(
            f"""
            SELECT EXISTS (
                SELECT 1 FROM pg_database
                WHERE datname = '{database}'
            ) OR EXISTS (
                SELECT 1 FROM pg_roles
                WHERE rolname = '{username}'
            );
            """
        )

        if collision != "f":
            raise ValueError(
                "Database or role already exists"
            )

    elif engine == "mysql":
        if mysql_collision(database, username):
            raise ValueError(
                "MySQL database or user already exists"
            )

    elif engine == "mongodb":
        if mongo_collision(database, username):
            raise ValueError(
                "MongoDB database or user already exists"
            )

    credentials = {
        "project": project_name,
        "engine": engine,
        "host": ENGINES[engine]["host"],
        "port": ENGINES[engine]["port"],
        "database": database,
        "username": username,
        "password": password,
    }

    if engine == "mongodb":
        credentials["auth_source"] = database

    print("[1/6] Reserving database registry")

    cursor = conn.execute(
        """
        INSERT INTO databases (
            project_id,
            engine,
            database_name,
            username,
            host,
            port,
            credential_path,
            status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 'provisioning')
        """,
        (
            project["id"],
            engine,
            database,
            username,
            credentials["host"],
            credentials["port"],
            str(credential_path),
        ),
    )

    database_id = cursor.lastrowid
    conn.commit()

    try:
        print("[2/6] Saving credentials")

        save_credentials(
            credential_path,
            credentials,
        )

        print(f"[3/6] Creating {engine} user")

        if engine == "postgres":
            postgres_admin(
                f"""
                CREATE ROLE "{username}"
                WITH LOGIN
                NOSUPERUSER
                NOCREATEDB
                NOCREATEROLE
                NOREPLICATION
                NOBYPASSRLS
                PASSWORD '{password}';
                """
            )

        elif engine == "mysql":
            mysql_create_user(username, password)

        elif engine == "mongodb":
            mongo_create_user(
                database,
                username,
                password,
            )

        print(f"[4/6] Creating {engine} database")

        if engine == "postgres":
            postgres_admin(
                f"""
                CREATE DATABASE "{database}"
                OWNER "{username}";

                REVOKE ALL
                ON DATABASE "{database}"
                FROM PUBLIC;

                GRANT CONNECT, TEMPORARY
                ON DATABASE "{database}"
                TO "{username}";
                """
            )

        elif engine == "mysql":
            mysql_create_database(database, username)

        elif engine == "mongodb":
            mongo_create_database(database)

        print("[5/6] Testing authentication")

        if engine == "postgres":
            print(postgres_test(credentials))

        elif engine == "mysql":
            print(mysql_test(credentials))

        elif engine == "mongodb":
            print(mongo_test(credentials))

        print("[6/6] Updating registry")

        set_status(conn, database_id, "active")

    except BaseException:
        set_status(conn, database_id, "failed")

        print(
            "Provisioning failed. "
            "Resources preserved for inspection.",
            file=sys.stderr,
        )

        raise

    print()
    print("================================")
    print("Database created successfully")
    print(f"Project: {project_name}")
    print(f"Engine: {engine}")
    print(f"Database: {database}")
    print(f"Username: {username}")
    print(f"Host: {credentials['host']}")
    print(f"Port: {credentials['port']}")
    print(f"Credentials: {credential_path}")
    print("================================")


def test_database(conn, project, engine):
    row = get_database(conn, project, engine)

    if row["status"] != "active":
        raise ValueError("Database is not active")

    path = Path(row["credential_path"])

    expected = (
        CREDENTIAL_ROOT /
        f"{project}-{engine}.json"
    )

    if path != expected or path.is_symlink():
        raise ValueError("Unsafe credential path")

    info = path.stat()

    if (
        not path.is_file()
        or info.st_uid != 0
        or info.st_mode & 0o077
    ):
        raise ValueError("Unsafe credential file")

    credentials = json.loads(path.read_text())

    if (
        credentials["username"] != row["username"]
        or credentials["database"] != row["database_name"]
    ):
        raise ValueError("Credential metadata mismatch")

    if engine == "postgres":
        print(postgres_test(credentials))

    elif engine == "mysql":
        print(mysql_test(credentials))

    elif engine == "mongodb":
        print(mongo_test(credentials))

    print("Authentication successful")




# ==============================
# Credential Management
# ==============================

def load_credentials(conn, project, engine):
    validate_name(project)

    row = get_database(conn, project, engine)

    if row["status"] != "active":
        raise ValueError("Database is not active")

    path = Path(row["credential_path"])

    expected = (
        CREDENTIAL_ROOT /
        f"{project}-{engine}.json"
    )

    if path != expected or path.is_symlink():
        raise ValueError("Unsafe credential path")

    info = path.stat()

    if (
        not path.is_file()
        or info.st_uid != 0
        or info.st_mode & 0o077
    ):
        raise ValueError("Unsafe credential file")

    credentials = json.loads(path.read_text())

    expected_values = {
        "project": project,
        "engine": engine,
        "database": row["database_name"],
        "username": row["username"],
        "host": row["host"],
        "port": row["port"],
    }

    for key, value in expected_values.items():
        if credentials.get(key) != value:
            raise ValueError(
                f"Credential metadata mismatch: {key}"
            )

    if not re.fullmatch(
        r"[0-9a-f]{64}",
        credentials.get("password", "")
    ):
        raise ValueError("Invalid credential format")

    if not re.fullmatch(
        r"[a-z0-9_]{1,63}",
        credentials["username"]
    ):
        raise ValueError("Invalid database username")

    return row, path, credentials


def verify_credentials(credentials):
    engine = credentials["engine"]

    if engine == "postgres":
        return postgres_test(credentials)

    if engine == "mysql":
        return mysql_test(credentials)

    if engine == "mongodb":
        return mongo_test(credentials)

    raise ValueError("Unsupported engine")


def show_credentials(conn, project, engine):
    _, _, credentials = load_credentials(
        conn, project, engine
    )

    safe = dict(credentials)
    safe["password"] = "********"

    print(json.dumps(safe, indent=2))


def connection_string(conn, project, engine):
    _, _, credentials = load_credentials(
        conn, project, engine
    )

    username = quote(
        credentials["username"], safe=""
    )

    host = credentials["host"]
    port = credentials["port"]

    database = quote(
        credentials["database"], safe=""
    )

    schemes = {
        "postgres": "postgresql",
        "mysql": "mysql",
        "mongodb": "mongodb",
    }

    url = (
        f"{schemes[engine]}://"
        f"{username}:PASSWORD@"
        f"{host}:{port}/{database}"
    )

    if engine == "mongodb":
        url += f"?authSource={database}"

    print(url)


def change_database_password(
    credentials, password
):
    engine = credentials["engine"]
    username = credentials["username"]
    database = credentials["database"]

    if not re.fullmatch(r"[0-9a-f]{64}", password):
        raise ValueError("Invalid password format")

    if engine == "postgres":
        postgres_admin(
            f"""
            ALTER ROLE "{username}"
            PASSWORD '{password}';
            """
        )

    elif engine == "mysql":
        mysql_admin(
            f"""
            ALTER USER '{username}'@'%'
            IDENTIFIED BY '{password}';
            """
        )

    elif engine == "mongodb":
        mongo_admin(
            f"""
            const target = conn.getDB(
                {json.dumps(database)}
            );

            target.changeUserPassword(
                {json.dumps(username)},
                {json.dumps(password)}
            );
            """
        )

    else:
        raise ValueError("Unsupported engine")


def reset_password(conn, project, engine):
    row, path, old = load_credentials(
        conn, project, engine
    )
    require_detached(conn, row)

    print(f"Project: {project}")
    print(f"Engine: {engine}")
    print("Existing applications may lose access.")

    confirmation = input(
        f"Type {project} to confirm: "
    )

    if confirmation != project:
        raise ValueError("Operation cancelled")

    print("[1/5] Verifying current credentials")
    verify_credentials(old)

    updated = dict(old)
    updated["password"] = secrets.token_hex(32)

    pending = path.with_suffix(".pending.json")

    if os.path.lexists(pending):
        raise ValueError(
            "Pending password rotation exists. "
            "Manual inspection required."
        )

    print("[2/5] Preparing new credentials")
    save_credentials(pending, updated)

    try:
        print("[3/5] Changing database password")

        change_database_password(
            old, updated["password"]
        )

        print("[4/5] Verifying new credentials")
        verify_credentials(updated)

        print("[5/5] Saving new credentials")

        os.replace(pending, path)

    except BaseException:
        print(
            "Password rotation failed. "
            "Attempting rollback.",
            file=sys.stderr,
        )

        try:
            change_database_password(
                old, old["password"]
            )

            verify_credentials(old)

            # Restore original credential file.
            rollback = path.with_suffix(
                ".rollback.json"
            )

            save_credentials(rollback, old)
            os.replace(rollback, path)

            pending.unlink(missing_ok=True)

            print("Password rollback successful")

        except BaseException:
            set_status(conn, row["id"], "failed")

            print(
                "Rollback failed. "
                "Manual recovery required.",
                file=sys.stderr,
            )

        raise

    set_status(conn, row["id"], "active")

    print("Password reset successful")
    print("Credentials updated securely")



def main():
    os.umask(0o077)

    if os.geteuid() != 0:
        raise PermissionError("Run with sudo")

    parser = argparse.ArgumentParser(
        prog="gyulab-db"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    commands.add_parser("list")
    commands.add_parser("connections")
    connection_status = commands.add_parser("connection-status")
    connection_status.add_argument("project")
    commands.add_parser("deletions")
    commands.add_parser("recoveries")

    recover_parser = commands.add_parser(
        "recover-deleted"
    )

    recover_parser.add_argument("deletion_id")

    confirm_parser = commands.add_parser(
        "delete-confirm"
    )

    confirm_parser.add_argument("deletion_id")

    cancel_parser = commands.add_parser(
        "delete-cancel"
    )

    cancel_parser.add_argument("deletion_id")

    deletion_parser = commands.add_parser(
        "delete-prepare"
    )

    deletion_parser.add_argument("project")

    deletion_parser.add_argument(
        "engine",
        choices=["postgres", "mysql", "mongodb"]
    )
    commands.add_parser("backups")

    recovery_parser = commands.add_parser("restore")
    recovery_parser.add_argument("project")
    recovery_parser.add_argument(
        "engine", choices=["postgres", "mysql", "mongodb"]
    )
    recovery_parser.add_argument("backup_id")

    recovery_parser.add_argument(
        "--simulate-failure",
        action="store_true",
        help="Simulate restore failure only in a dedicated test project"
    )

    restore_parser = commands.add_parser(
        "restore-test"
    )

    restore_parser.add_argument("backup_id")

    verify_parser = commands.add_parser("verify")
    verify_parser.add_argument("backup_id")

    for command in (
        "create",
        "info",
        "test",
        "credentials",
        "connection",
        "reset-password",
        "backup",
        "attach",
        "detach",
    ):
        sub = commands.add_parser(command)

        sub.add_argument("project")

        sub.add_argument(
            "engine",
            choices=list(ENGINES),
        )

    args = parser.parse_args()

    with open(LOCK_PATH, "a") as lock:
        fcntl.flock(
            lock,
            fcntl.LOCK_EX | fcntl.LOCK_NB,
        )

        conn = connect()

        try:
            if args.command == "list":
                list_databases(conn)

            elif args.command == "connections":
                list_connections(conn)

            elif args.command == "connection-status":
                get_project(conn, args.project)
                list_connections(conn, args.project)

            elif args.command == "attach":
                attach_database(conn, args.project, args.engine, load_credentials)

            elif args.command == "detach":
                detach_database(conn, args.project, args.engine, get_database)

            elif args.command == "create":
                create_database(
                    conn,
                    args.project,
                    args.engine,
                )

            elif args.command == "info":
                database_info(
                    conn,
                    args.project,
                    args.engine,
                )

            elif args.command == "test":
                test_database(
                    conn,
                    args.project,
                    args.engine,
                )

            elif args.command == "credentials":
                show_credentials(
                    conn, args.project, args.engine
                )

            elif args.command == "connection":
                connection_string(
                    conn, args.project, args.engine
                )

            elif args.command == "reset-password":
                reset_password(
                    conn, args.project, args.engine
                )

            elif args.command == "backup":
                create_backup(
                    conn, args.project, args.engine
                )

            elif args.command == "backups":
                list_backups(conn)

            elif args.command == "verify":
                verify_backup(
                    conn, args.backup_id
                )

            elif args.command == "restore-test":
                restore_test(
                    conn, args.backup_id
                )

            elif args.command == "deletions":
                list_deletions(conn)

            elif args.command == "recover-deleted":
                recover_deleted(
                    conn, args.deletion_id
                )

            elif args.command == "recoveries":
                list_recoveries(conn)

            elif args.command == "delete-confirm":
                request = get_request(conn, args.deletion_id)
                target = get_target(conn, request["project_name"], request["engine"])
                with suspend_console_access(conn, target):
                    confirm_deletion(conn, args.deletion_id)

            elif args.command == "delete-cancel":
                cancel_deletion(
                    conn, args.deletion_id
                )

            elif args.command == "delete-prepare":
                target = get_target(conn, args.project, args.engine)
                with suspend_console_access(conn, target):
                    prepare_deletion(conn, args.project, args.engine)

            elif args.command == "restore":
                if args.simulate_failure and args.project not in SIMULATION_PROJECTS:
                    raise ValueError(
                        "Failure test restricted to dedicated test databases"
                    )
                target = get_target(conn, args.project, args.engine)
                with suspend_console_access(conn, target):
                    restore_managed(conn, args.project, args.engine, args.backup_id, args.simulate_failure)

        finally:
            conn.close()


if __name__ == "__main__":
    try:
        main()

    except BlockingIOError:
        print(
            "Another management task is running",
            file=sys.stderr,
        )
        sys.exit(1)

    except KeyboardInterrupt:
        sys.exit(130)

    except Exception as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
