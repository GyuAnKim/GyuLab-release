import json
import os
import re
import shutil

from pathlib import Path

from database_backup import (
    create_backup,
    verify_backup,
)

from database_restore import (
    postgres_admin,
    mysql_admin,
    mongo_admin,
    restore_test,
    database_exists,
)

from database_recovery import get_target
from database_network import require_detached
from database_safety import guard_destructive, snapshot, validate_backup_contents
from database_operations import compensate_deletion

from database_delete import (
    DELETED_ROOT,
    RECOVERY_ROOT,
    check_directory,
)


def get_request(conn, deletion_id):
    row = conn.execute(
        """
        SELECT *
        FROM database_deletions
        WHERE id = ?
        """,
        (deletion_id,),
    ).fetchone()

    if row is None:
        raise ValueError("Deletion request not found")

    if row["status"] != "pending":
        raise ValueError("Request is not pending")

    cancelled = conn.execute(
        """
        SELECT 1
        FROM database_deletion_cancellations
        WHERE deletion_id = ?
        """,
        (deletion_id,),
    ).fetchone()

    if cancelled:
        raise ValueError("Request was cancelled")

    return row


def validate_identifier(value):
    if not re.fullmatch(
        r"[a-z0-9_]{1,63}", value
    ):
        raise ValueError("Invalid identifier")

    return value


def check_connections(engine, database, username):
    if engine == "postgres":
        count = postgres_admin(
            f"""
            SELECT COUNT(*)
            FROM pg_stat_activity
            WHERE datname = '{database}'
               OR usename = '{username}';
            """
        )

    elif engine == "mysql":
        count = mysql_admin(
            f"""
            SELECT COUNT(*)
            FROM information_schema.PROCESSLIST
            WHERE DB = '{database}'
               OR USER = '{username}';
            """
        )

    else:
        result = mongo_admin(
            f"""
            const operations = admin.aggregate([
                {{
                    $currentOp: {{
                        allUsers: true,
                        idleConnections: true
                    }}
                }},
                {{
                    $match: {{
                        $or: [
                            {{
                                "effectiveUsers.user":
                                    {json.dumps(username)},
                                "effectiveUsers.db":
                                    {json.dumps(database)}
                            }},
                            {{
                                ns: {{
                                    $regex:
                                    {json.dumps("^" + database + r"[.]")}
                                }}
                            }}
                        ]
                    }}
                }}
            ]).toArray();

            print(operations.length);
            """
        )

        count = result.splitlines()[-1]

    if int(count) != 0:
        raise RuntimeError(
            "Database connections detected"
        )


def remove_database(engine, database, username):
    if engine == "postgres":
        postgres_admin(
            f'ALTER ROLE "{username}" NOLOGIN;'
        )

        check_connections(
            engine, database, username
        )

        postgres_admin(
            f'DROP DATABASE "{database}";'
        )

        postgres_admin(
            f'DROP ROLE "{username}";'
        )

    elif engine == "mysql":
        mysql_admin(
            f"ALTER USER '{username}'@'%' ACCOUNT LOCK;"
        )

        check_connections(
            engine, database, username
        )

        mysql_admin(
            f"DROP DATABASE `{database}`;"
        )

        mysql_admin(
            f"DROP USER '{username}'@'%';"
        )

    elif engine == "mongodb":
        mongo_admin(
            f"""
            const target = conn.getDB(
                {json.dumps(database)}
            );

            if (!target.dropUser(
                {json.dumps(username)}
            )) {{
                throw new Error(
                    "User removal failed"
                );
            }}
            """
        )

        check_connections(
            engine, database, username
        )

        mongo_admin(
            f"""
            const target = conn.getDB(
                {json.dumps(database)}
            );

            const result = target.dropDatabase();

            if (result.ok !== 1) {{
                throw new Error(
                    "Database removal failed"
                );
            }}
            """
        )

    else:
        raise ValueError("Unsupported engine")


def user_exists(engine, database, username):
    if engine == "postgres":
        return postgres_admin(
            f"""
            SELECT EXISTS (
                SELECT 1 FROM pg_roles
                WHERE rolname = '{username}'
            );
            """
        ).strip() == "t"

    if engine == "mysql":
        return int(mysql_admin(
            f"""
            SELECT COUNT(*)
            FROM mysql.user
            WHERE User = '{username}';
            """
        )) > 0

    result = mongo_admin(
        f"""
        const target = conn.getDB(
            {json.dumps(database)}
        );

        print(
            target.getUser(
                {json.dumps(username)}
            ) === null ? "ABSENT" : "EXISTS"
        );
        """
    )

    return result.splitlines()[-1] != "ABSENT"


def cancel_deletion(conn, deletion_id):
    get_request(conn, deletion_id)

    conn.execute(
        """
        INSERT INTO database_deletion_cancellations (
            deletion_id
        )
        VALUES (?)
        """,
        (deletion_id,),
    )

    conn.commit()

    print("Deletion request cancelled")
    print("Database and backups preserved")


def confirm_deletion(conn, deletion_id):
    conn.execute("PRAGMA foreign_keys = ON")

    check_directory(DELETED_ROOT)
    check_directory(RECOVERY_ROOT)

    if any(RECOVERY_ROOT.iterdir()):
        raise RuntimeError(
            "Unresolved recovery operation exists"
        )

    request = get_request(conn, deletion_id)

    project = request["project_name"]
    engine = request["engine"]

    target = get_target(
        conn, project, engine
    )
    guard_destructive(conn, target)

    database = validate_identifier(
        target["database_name"]
    )

    username = validate_identifier(
        target["username"]
    )

    if (
        database != request["database_name"]
        or username != request["username"]
    ):
        raise RuntimeError(
            "Database identity changed"
        )

    archive = Path(request["archive_path"])

    if archive != DELETED_ROOT / deletion_id:
        raise RuntimeError("Unsafe archive path")

    check_directory(archive)

    credential = Path(
        target["credential_path"]
    )

    expected = Path(
        "/var/lib/gyulab/databases/credentials"
    ) / f"{project}-{engine}.json"

    if (
        credential != expected
        or credential.is_symlink()
        or not credential.is_file()
        or credential.stat().st_uid != 0
        or credential.stat().st_mode & 0o077
    ):
        raise RuntimeError(
            "Unsafe credential file"
        )

    credentials = json.loads(
        credential.read_text()
    )

    for key, value in {
        "project": project,
        "engine": engine,
        "database": database,
        "username": username,
    }.items():
        if credentials.get(key) != value:
            raise RuntimeError(
                "Credential identity mismatch"
            )

    print("[1/7] Checking database")

    check_connections(
        engine, database, username
    )

    print(f"Project: {project}")
    print(f"Engine: {engine}")
    print(f"Database: {database}")
    print("WARNING: Database and user will be removed.")
    print("All application clients must remain stopped.")

    confirmation = f"{project}/{engine}"

    if input(
        f"Type {confirmation} to confirm: "
    ) != confirmation:
        raise ValueError("Operation cancelled")

    print("[2/7] Creating fresh safety backup")

    previous_ids = {
        row["id"]
        for row in conn.execute(
            "SELECT id FROM database_backups"
        )
    }

    create_backup(conn, project, engine)

    backups = [
        row for row in conn.execute(
            """
            SELECT *
            FROM database_backups
            WHERE database_id = ?
              AND status = 'completed'
            """,
            (target["id"],),
        )
        if row["id"] not in previous_ids
    ]

    if len(backups) != 1:
        raise RuntimeError(
            "Cannot identify safety backup"
        )

    backup_id = backups[0]["id"]

    print("[3/7] Verifying safety backup")

    safety_source = verify_backup(conn, backup_id)
    safety_snapshot = validate_backup_contents(conn, backup_id)
    if safety_snapshot != snapshot(engine, database):
        raise RuntimeError("Fresh deletion backup content mismatch")
    guard_destructive(conn, target)

    print("[4/7] Archiving credentials")

    archived_credential = (
        archive / "credentials.json"
    )

    if os.path.lexists(archived_credential):
        raise RuntimeError(
            "Archived credential already exists"
        )

    shutil.copy2(
        credential, archived_credential
    )

    archived_credential.chmod(0o600)

    with archived_credential.open("rb") as file:
        os.fsync(file.fileno())

    check_connections(
        engine, database, username
    )

    journal = RECOVERY_ROOT / (
        f"{project}-{engine}-deletion.json"
    )
    guard_destructive(conn, target)
    require_detached(conn, target, clear_record=True)

    recovery_info = {
        "deletion_id": deletion_id,
        "project": project,
        "engine": engine,
        "database": database,
        "username": username,
        "backup_id": backup_id,
        "archive_path": str(archive),
    }

    fd = os.open(
        journal,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )

    with os.fdopen(fd, "w") as file:
        json.dump(
            recovery_info, file, indent=2
        )
        file.flush()
        os.fsync(file.fileno())

    directory_fd = os.open(
        RECOVERY_ROOT, os.O_DIRECTORY
    )

    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)

    conn.execute(
        """
        UPDATE database_deletions
        SET status = 'deleting',
            backup_id = ?
        WHERE id = ?
        """,
        (backup_id, deletion_id),
    )

    conn.execute(
        """
        UPDATE databases
        SET status = 'deleting',
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (target["id"],),
    )

    conn.commit()

    try:
        print("[5/7] Removing database and user")

        remove_database(
            engine, database, username
        )

        print("[6/7] Verifying removal")

        if database_exists(engine, database):
            raise RuntimeError(
                "Database still exists"
            )

        if user_exists(
            engine, database, username
        ):
            raise RuntimeError(
                "Database user still exists"
            )

        credential.unlink()

        print("[7/7] Updating registry")

        conn.execute(
            """
            DELETE FROM databases
            WHERE id = ?
            """,
            (target["id"],),
        )

        conn.execute(
            """
            UPDATE database_deletions
            SET status = 'completed',
                completed_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (deletion_id,),
        )

        conn.commit()

    except BaseException:
        conn.rollback()

        try:
            compensate_deletion(target, credentials, safety_source, safety_snapshot)
            conn.execute("UPDATE database_deletions SET status='failed' WHERE id=?", (deletion_id,))
            conn.execute("UPDATE databases SET status='active' WHERE id=?", (target["id"],))
            conn.execute("INSERT INTO database_deletion_cancellations(deletion_id) VALUES (?)", (deletion_id,))
            conn.commit()
            journal.unlink()
            print("Deletion failed; original database and account restored from verified safety state")
        except BaseException:
            conn.rollback()
            conn.execute("UPDATE database_deletions SET status='failed' WHERE id=?", (deletion_id,))
            conn.execute("UPDATE databases SET status='failed' WHERE id=?", (target["id"],))
            conn.commit()
            print("Deletion compensation failed")
            print(f"Recovery journal: {journal}")
            print(f"Safety backup: {backup_id}")
        raise

    journal.unlink()

    print()
    print("Database deletion successful")
    print(f"Deletion ID: {deletion_id}")
    print(f"Safety backup: {backup_id}")
    print("Credentials archived")
    print("Backup history preserved")
