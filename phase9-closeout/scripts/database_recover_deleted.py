import json
import os
import re
import secrets
import hashlib

from pathlib import Path
from datetime import datetime, timezone

from database_backup import verify_backup

from database_restore import (
    postgres_admin,
    mysql_admin,
    mongo_admin,
    database_exists,
)

from database_recovery import (
    restore_postgres_owned,
    verify_postgres_account,
)

from database_delete import (
    DELETED_ROOT,
    RECOVERY_ROOT,
    check_directory,
)

from database_delete_confirm import user_exists
from database_safety import validate_identity as validate_managed_identity, validate_backup_contents, snapshot
from database_operations import restore_content

from mysql_live_recovery import mysql_execute

from mongodb_recovery import restore_archive


CREDENTIAL_ROOT = Path(
    "/var/lib/gyulab/databases/credentials"
)

ENGINES = {
    "postgres": ("postgres", 5432),
    "mysql": ("mysql", 3306),
    "mongodb": ("mongodb", 27017),
}


def list_recoveries(conn):
    rows = conn.execute(
        """
        SELECT *
        FROM database_recoveries
        ORDER BY created_at DESC
        """
    ).fetchall()

    print(json.dumps(
        [dict(row) for row in rows],
        indent=2
    ))


def write_json(path, data):
    fd = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )

    with os.fdopen(fd, "w") as file:
        json.dump(data, file, indent=2)
        file.flush()
        os.fsync(file.fileno())

    fd = os.open(path.parent, os.O_DIRECTORY)

    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def load_archived_credentials(request):
    archive = Path(request["archive_path"])

    if archive != DELETED_ROOT / request["id"]:
        raise RuntimeError("Unsafe archive path")

    check_directory(archive)

    path = archive / "credentials.json"

    if path.is_symlink() or not path.is_file():
        raise RuntimeError("Credential file missing")

    info = path.stat()

    if info.st_uid != 0 or info.st_mode & 0o077:
        raise RuntimeError("Unsafe credentials")

    credentials = json.loads(path.read_text())

    engine = request["engine"]
    host, port = ENGINES[engine]

    expected = {
        "project": request["project_name"],
        "engine": engine,
        "database": request["database_name"],
        "username": request["username"],
        "host": host,
        "port": port,
    }

    for key, value in expected.items():
        if credentials.get(key) != value:
            raise RuntimeError(
                f"Credential mismatch: {key}"
            )

    if not re.fullmatch(
        r"[a-f0-9]{64}",
        credentials["password"]
    ):
        raise RuntimeError("Invalid password")

    if engine == "mongodb":
        if credentials.get("auth_source") != expected["database"]:
            raise RuntimeError("Invalid auth source")

    return credentials


def validate_identity(credentials):
    validate_managed_identity(credentials["project"], credentials["engine"], credentials["database"], credentials["username"])


def provision_database(credentials):
    engine = credentials["engine"]
    database = credentials["database"]
    username = credentials["username"]
    password = credentials["password"]

    validate_identity(credentials)

    if engine == "postgres":
        postgres_admin(
            f"""
            CREATE ROLE "{username}"
            LOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOREPLICATION
            NOBYPASSRLS
            PASSWORD '{password}';
            """
        )

        postgres_admin(
            f"""
            CREATE DATABASE "{database}"
            OWNER "{username}"
            TEMPLATE template0;
            """
        )

        postgres_admin(
            f"""
            REVOKE ALL ON DATABASE "{database}"
            FROM PUBLIC;

            GRANT CONNECT, TEMPORARY
            ON DATABASE "{database}"
            TO "{username}";
            """
        )

    elif engine == "mysql":
        mysql_admin(
            f"""
            CREATE USER '{username}'@'%'
            IDENTIFIED BY '{password}';

            CREATE DATABASE `{database}`
            CHARACTER SET utf8mb4
            COLLATE utf8mb4_0900_ai_ci;

            GRANT ALL PRIVILEGES
            ON `{database}`.*
            TO '{username}'@'%';
            """
        )

    elif engine == "mongodb":
        mongo_admin(
            f"""
            const target = conn.getDB(
                {json.dumps(database)}
            );

            target.createUser({{
                user: {json.dumps(username)},
                pwd: {json.dumps(password)},
                roles: [{{
                    role: "readWrite",
                    db: {json.dumps(database)}
                }}]
            }});
            """
        )


def restore_data(source, credentials):
    restore_content(source, credentials)


def recover_deleted(conn, deletion_id):
    conn.execute("PRAGMA foreign_keys = ON")

    check_directory(DELETED_ROOT)
    check_directory(RECOVERY_ROOT)
    check_directory(CREDENTIAL_ROOT)

    if any(RECOVERY_ROOT.iterdir()):
        raise RuntimeError(
            "Unresolved recovery journal exists"
        )

    request = conn.execute(
        """
        SELECT *
        FROM database_deletions
        WHERE id = ?
        """,
        (deletion_id,),
    ).fetchone()

    if request is None:
        raise ValueError("Deletion not found")

    if request["status"] != "completed":
        raise ValueError(
            "Deletion has not completed"
        )

    project = request["project_name"]
    engine = request["engine"]

    previous = conn.execute(
        """
        SELECT id
        FROM database_recoveries
        WHERE deletion_id = ?
        """,
        (deletion_id,),
    ).fetchone()

    if previous:
        raise RuntimeError(
            "Recovery already attempted"
        )

    project_row = conn.execute(
        """
        SELECT *
        FROM projects
        WHERE name = ?
        """,
        (project,),
    ).fetchone()

    if project_row is None:
        raise ValueError("Project not found")

    if project_row["deployment_status"] != "deployed":
        raise RuntimeError(
            "Project is not deployed"
        )

    existing = conn.execute(
        """
        SELECT id
        FROM databases
        WHERE project_id = ?
          AND engine = ?
        """,
        (project_row["id"], engine),
    ).fetchone()

    if existing:
        raise RuntimeError(
            "Database already registered"
        )

    print("[1/7] Validating archived credentials")

    credentials = load_archived_credentials(request)

    validate_identity(credentials)

    database = credentials["database"]
    username = credentials["username"]

    credential_path = CREDENTIAL_ROOT / (
        f"{project}-{engine}.json"
    )

    if os.path.lexists(credential_path):
        raise RuntimeError(
            "Credential path already exists"
        )

    if database_exists(engine, database):
        raise RuntimeError(
            "Database already exists"
        )

    if user_exists(engine, database, username):
        raise RuntimeError(
            "Database user already exists"
        )

    print("[2/7] Verifying recovery backup")

    backup = conn.execute(
        """
        SELECT *
        FROM database_backups
        WHERE id = ?
        """,
        (request["backup_id"],),
    ).fetchone()

    if backup is None:
        raise RuntimeError("Backup not found")

    if (
        backup["project_name"] != project
        or backup["engine"] != engine
        or backup["database_name"] != database
        or backup["status"] != "completed"
    ):
        raise RuntimeError("Backup identity mismatch")

    source = verify_backup(
        conn, request["backup_id"]
    )
    expected_contents = validate_backup_contents(conn, request["backup_id"])

    print(f"Project: {project}")
    print(f"Engine: {engine}")
    print(f"Database: {database}")

    confirmation = f"{project}/{engine}"

    if input(
        f"Type {confirmation} to confirm: "
    ) != confirmation:
        raise ValueError("Recovery cancelled")

    recovery_id = (
        f"{project}-{engine}-"
        f"{secrets.token_hex(12)}"
    )

    journal = RECOVERY_ROOT / (
        f"{project}-{engine}-recover-deleted.json"
    )

    print("[3/7] Creating recovery journal")

    write_json(journal, {
        "recovery_id": recovery_id,
        "deletion_id": deletion_id,
        "project": project,
        "engine": engine,
        "database": database,
        "username": username,
        "backup_id": request["backup_id"],
        "started_at": datetime.now(
            timezone.utc
        ).isoformat(),
    })

    conn.execute(
        """
        INSERT INTO database_recoveries (
            id, deletion_id,
            project_name, engine, status
        )
        VALUES (?, ?, ?, ?, 'recovering')
        """,
        (
            recovery_id,
            deletion_id,
            project,
            engine,
        ),
    )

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
            project_row["id"],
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
        print("[4/7] Recreating database and user")

        write_json(
            credential_path, credentials
        )

        provision_database(credentials)

        print("[5/7] Restoring database backup")

        restore_data(source, credentials)
        if snapshot(engine, database) != expected_contents:
            raise RuntimeError("Recovered database content mismatch")

        print("[6/7] Testing authentication")

        if engine == "postgres":
            target = conn.execute(
                """
                SELECT d.*, p.name AS project
                FROM databases d
                JOIN projects p
                  ON p.id = d.project_id
                WHERE d.id = ?
                """,
                (database_id,),
            ).fetchone()

            verify_postgres_account(target)

        elif engine == "mysql":
            result = mysql_execute(
                database,
                username,
                credentials["password"],
                "SELECT DATABASE(), CURRENT_USER();"
            )

            if database not in result:
                raise RuntimeError(
                    "Authentication verification failed"
                )

        elif engine == "mongodb":
            # Verify the restored account explicitly.
            import subprocess

            script = f"""
            const conn = new Mongo(
                "mongodb://127.0.0.1:27017"
            );

            const target = conn.getDB(
                {json.dumps(database)}
            );

            const auth = target.auth(
                {json.dumps(username)},
                {json.dumps(credentials["password"])}
            );

            if (auth !== 1 && auth?.ok !== 1) {{
                throw new Error(
                    "Authentication failed"
                );
            }}

            const status = target.runCommand({{
                connectionStatus: 1
            }});

            if (!status.authInfo.authenticatedUsers.some(
                item =>
                    item.user === {json.dumps(username)}
                    && item.db === {json.dumps(database)}
            )) {{
                throw new Error("Unexpected account");
            }}

            print("AUTH_OK");
            """

            result = subprocess.run(
                [
                    "docker", "exec", "-i", "mongodb",
                    "mongosh", "--nodb", "--quiet",
                    "--file", "/dev/stdin"
                ],
                input=script,
                text=True,
                capture_output=True,
                timeout=60,
            )

            if (
                result.returncode != 0
                or result.stdout.splitlines()[-1:] != ["AUTH_OK"]
            ):
                raise RuntimeError(
                    "MongoDB authentication failed"
                )

        print("[7/7] Updating registry")

        conn.execute(
            """
            UPDATE databases
            SET status = 'active',
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (database_id,),
        )

        conn.execute(
            """
            UPDATE database_recoveries
            SET status = 'completed',
                completed_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (recovery_id,),
        )

        conn.commit()

    except BaseException:
        conn.rollback()

        conn.execute(
            """
            UPDATE databases
            SET status = 'failed'
            WHERE id = ?
            """,
            (database_id,),
        )

        conn.execute(
            """
            UPDATE database_recoveries
            SET status = 'failed'
            WHERE id = ?
            """,
            (recovery_id,),
        )

        conn.commit()

        print("Database recovery failed")
        print(f"Recovery journal: {journal}")
        print("Backup and partial resources preserved")

        raise

    journal.unlink()

    print()
    print("Deleted database recovery successful")
    print(f"Recovery ID: {recovery_id}")
    print(f"Database: {database}")
    print("Original credentials restored")
    print("Database status: active")
