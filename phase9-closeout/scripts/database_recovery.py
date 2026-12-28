import json
import re
import subprocess

from pathlib import Path
from datetime import datetime, timezone

from database_backup import (
    create_backup,
    verify_backup,
)

from database_restore import (
    restore_test,
    postgres_admin,
)
from database_safety import validate_identity


RECOVERY_ROOT = Path(
    "/var/lib/gyulab/databases/recovery"
)


def validate_identifier(value):
    if not re.fullmatch(
        r"[a-z0-9_]{1,63}", value
    ):
        raise ValueError("Invalid identifier")

    return value


def get_target(conn, project, engine):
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

    if row["status"] != "active":
        raise ValueError("Database is not active")

    validate_identity(project, engine, row["database_name"], row["username"])

    return row


def get_backup(conn, backup_id):
    row = conn.execute(
        """
        SELECT *
        FROM database_backups
        WHERE id = ?
        """,
        (backup_id,),
    ).fetchone()

    if row is None:
        raise ValueError("Backup not found")

    if row["status"] != "completed":
        raise ValueError("Backup is not completed")

    return row


def validate_target_backup(target, backup):
    for key in ("engine", "database_name"):
        if target[key] != backup[key]:
            raise ValueError(
                f"Backup mismatch: {key}"
            )

    if target["project"] != backup["project_name"]:
        raise ValueError("Project mismatch")

    if target["id"] != backup["database_id"]:
        raise ValueError("Database ID mismatch")


def update_status(conn, database_id, status):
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


def postgres_connections(database):
    database = validate_identifier(database)

    result = postgres_admin(
        f"""
        SELECT count(*)
        FROM pg_stat_activity
        WHERE datname = '{database}';
        """
    )

    return int(result)


def recreate_postgres(database, username):
    database = validate_identifier(database)
    username = validate_identifier(username)

    if postgres_connections(database) != 0:
        raise RuntimeError(
            "Active database connections detected"
        )

    postgres_admin(
        f'DROP DATABASE IF EXISTS "{database}";'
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


def restore_postgres_owned(
    source, database, username
):
    database = validate_identifier(database)
    username = validate_identifier(username)

    command = [
        "docker", "exec", "-i", "postgres",
        "sh", "-c",
        'PGPASSWORD="$POSTGRES_PASSWORD" '
        'exec pg_restore '
        '-h 127.0.0.1 '
        '-U "$POSTGRES_USER" '
        '--dbname="$1" '
        '--role="$2" '
        '--no-owner --no-acl '
        '--exit-on-error '
        '--single-transaction',
        "sh", database, username,
    ]

    with source.open("rb") as file:
        result = subprocess.run(
            command,
            stdin=file,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=300,
        )

    if result.returncode != 0:
        raise RuntimeError(
            "PostgreSQL restore failed"
        )


def verify_postgres_account(target):
    path = Path(target["credential_path"])

    expected = Path(
        "/var/lib/gyulab/databases/credentials"
    ) / f"{target['project']}-postgres.json"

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
        credentials["username"] != target["username"]
        or credentials["database"] != target["database_name"]
    ):
        raise ValueError("Credential mismatch")

    command = [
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
        target["username"],
        target["database_name"],
    ]

    result = subprocess.run(
        command,
        input=credentials["password"] + "\n",
        text=True,
        capture_output=True,
        timeout=30,
    )

    expected_output = (
        f"{target['database_name']}|"
        f"{target['username']}"
    )

    if (
        result.returncode != 0
        or result.stdout.strip() != expected_output
    ):
        raise RuntimeError(
            "Database authentication failed"
        )


def restore_database(conn, project, engine, backup_id):
    from database_operations import restore_managed
    if engine != "postgres":
        raise ValueError("Only PostgreSQL restore is supported")
    return restore_managed(conn, project, engine, backup_id)
