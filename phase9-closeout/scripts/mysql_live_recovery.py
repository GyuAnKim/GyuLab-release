import gzip
import json
import os
import re
import secrets
import subprocess

from pathlib import Path
from datetime import datetime, timezone

from database_backup import (
    create_backup,
    verify_backup,
)

from database_restore import mysql_admin

from database_recovery import (
    get_target,
    get_backup,
    validate_target_backup,
    update_status,
)


RECOVERY_ROOT = Path(
    "/var/lib/gyulab/databases/recovery"
)

MAX_DUMP_SIZE = 16 * 1024 * 1024


def validate_name(value):
    if not re.fullmatch(r"[a-z0-9]{1,32}", value):
        raise ValueError("Invalid MySQL identifier")

    return value


def load_credentials(target):
    path = Path(target["credential_path"])

    expected = Path(
        "/var/lib/gyulab/databases/credentials"
    ) / f"{target['project']}-mysql.json"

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

    for key, expected_value in {
        "project": target["project"],
        "engine": "mysql",
        "database": target["database_name"],
        "username": target["username"],
    }.items():
        if credentials[key] != expected_value:
            raise ValueError("Credential mismatch")

    return credentials


def mysql_execute(database, username, password, sql):
    validate_name(database)
    validate_name(username)

    if not re.fullmatch(r"[a-f0-9]{64}", password):
        raise ValueError("Invalid password format")

    command = [
        "docker", "exec", "-i", "mysql",
        "sh", "-c",
        'IFS= read -r MYSQL_PWD; '
        'export MYSQL_PWD; '
        'exec mysql --protocol=TCP '
        '-h 127.0.0.1 '
        '-u "$1" --database="$2" '
        '--binary-mode '
        '--batch --skip-column-names',
        "sh", username, database,
    ]

    result = subprocess.run(
        command,
        input=password + "\n" + sql,
        text=True,
        capture_output=True,
        timeout=180,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "MySQL execution failed"
        )

    return result.stdout.strip()


def read_dump(source):
    with gzip.open(source, "rb") as file:
        data = file.read(MAX_DUMP_SIZE + 1)

    if len(data) > MAX_DUMP_SIZE:
        raise RuntimeError("Dump exceeds test limit")

    return data.decode("utf-8")


def check_connections(database, username):
    validate_name(database)
    validate_name(username)

    result = mysql_admin(
        f"""
        SELECT COUNT(*)
        FROM information_schema.PROCESSLIST
        WHERE DB = '{database}'
           OR USER = '{username}';
        """
    )

    if int(result.strip()) != 0:
        raise RuntimeError(
            "Active database connections detected"
        )


def inspect_data(database, username, password):
    return mysql_execute(
        database,
        username,
        password,
        """
        SELECT id, message
        FROM gyulab_recovery_test
        ORDER BY id;
        """,
    )


def validate_dump(sql):
    suffix = secrets.token_hex(10)
    database = f"gyurestore{suffix}"
    username = f"{database}u"
    password = secrets.token_hex(32)

    database_created = False
    user_created = False

    try:
        mysql_admin(
            f"CREATE DATABASE `{database}` "
            "CHARACTER SET utf8mb4 "
            "COLLATE utf8mb4_0900_ai_ci;"
        )

        database_created = True

        mysql_admin(
            f"CREATE USER '{username}'@'%' "
            f"IDENTIFIED BY '{password}';"
        )

        user_created = True

        mysql_admin(
            f"GRANT ALL PRIVILEGES "
            f"ON `{database}`.* "
            f"TO '{username}'@'%';"
        )

        mysql_execute(
            database, username, password, sql
        )

        return inspect_data(
            database, username, password
        )

    finally:
        try:
            if user_created:
                mysql_admin(
                    f"DROP USER '{username}'@'%';"
                )
        finally:
            if database_created:
                mysql_admin(
                    f"DROP DATABASE `{database}`;"
                )


def recreate_database(database, username):
    validate_name(database)
    validate_name(username)

    check_connections(database, username)

    mysql_admin(
        f"DROP DATABASE IF EXISTS `{database}`;"
    )

    mysql_admin(
        f"CREATE DATABASE `{database}` "
        "CHARACTER SET utf8mb4 "
        "COLLATE utf8mb4_0900_ai_ci;"
    )

    mysql_admin(
        f"GRANT ALL PRIVILEGES "
        f"ON `{database}`.* "
        f"TO '{username}'@'%';"
    )


def restore_mysql_database(conn, project, backup_id, simulate_failure=False):
    from database_operations import restore_managed
    return restore_managed(conn, project, "mysql", backup_id, simulate_failure)
