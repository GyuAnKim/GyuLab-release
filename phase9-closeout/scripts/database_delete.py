import json
import os
import secrets

from pathlib import Path
from datetime import datetime, timezone

from database_backup import (
    create_backup,
    verify_backup,
)

from database_recovery import get_target
from database_safety import guard_destructive, snapshot, validate_backup_contents

DELETED_ROOT = Path(
    "/var/lib/gyulab/databases/deleted"
)

RECOVERY_ROOT = Path(
    "/var/lib/gyulab/databases/recovery"
)


def check_directory(path):
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError("Unsafe directory")

    info = path.stat()

    if info.st_uid != 0 or info.st_mode & 0o077:
        raise RuntimeError("Unsafe permissions")


def list_deletions(conn):
    rows = conn.execute(
        """
        SELECT d.*,
               CASE
                   WHEN c.deletion_id IS NOT NULL
                   THEN 'cancelled'
                   ELSE d.status
               END AS effective_status
        FROM database_deletions d
        LEFT JOIN database_deletion_cancellations c
            ON c.deletion_id = d.id
        ORDER BY d.created_at DESC
        """
    ).fetchall()

    print(json.dumps(
        [dict(row) for row in rows],
        indent=2
    ))


def prepare_deletion(conn, project, engine):
    check_directory(DELETED_ROOT)
    check_directory(RECOVERY_ROOT)

    target = get_target(
        conn, project, engine
    )
    guard_destructive(conn, target)

    if any(RECOVERY_ROOT.iterdir()):
        raise RuntimeError(
            "Unresolved recovery operation exists"
        )

    pending = conn.execute(
        """
        SELECT id
        FROM database_deletions
        WHERE project_name = ?
          AND engine = ?
          AND status IN (
              'pending', 'deleting', 'failed'
          )
          AND NOT EXISTS (
              SELECT 1
              FROM database_deletion_cancellations c
              WHERE c.deletion_id = database_deletions.id
          )
        """,
        (project, engine)
    ).fetchone()

    if pending:
        raise RuntimeError(
            f"Existing deletion: {pending['id']}"
        )

    credential_path = Path(
        target["credential_path"]
    )

    expected = Path(
        "/var/lib/gyulab/databases/credentials"
    ) / f"{project}-{engine}.json"

    if (
        credential_path != expected
        or credential_path.is_symlink()
        or not credential_path.is_file()
    ):
        raise RuntimeError(
            "Unsafe credential path"
        )

    info = credential_path.stat()

    if info.st_uid != 0 or info.st_mode & 0o077:
        raise RuntimeError(
            "Unsafe credential permissions"
        )

    credentials = json.loads(
        credential_path.read_text()
    )

    for key, value in {
        "project": project,
        "engine": engine,
        "database": target["database_name"],
        "username": target["username"],
    }.items():
        if credentials.get(key) != value:
            raise RuntimeError(
                f"Credential mismatch: {key}"
            )

    print("[1/5] Database registry verified")

    print(f"Project: {project}")
    print(f"Engine: {engine}")
    print(f"Database: {target['database_name']}")

    print(
        "This operation prepares a deletion backup."
    )

    print(
        "No database or account will be removed."
    )

    if input(
        f"Type {project}/{engine} to confirm: "
    ) != f"{project}/{engine}":
        raise ValueError("Operation cancelled")

    print("[2/5] Creating safety backup")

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
            (target["id"],)
        )
        if row["id"] not in previous_ids
    ]

    if len(backups) != 1:
        raise RuntimeError(
            "Cannot identify safety backup"
        )

    backup_id = backups[0]["id"]

    print("[3/5] Verifying safety backup")

    verify_backup(conn, backup_id)
    if validate_backup_contents(conn, backup_id) != snapshot(engine, target["database_name"]):
        raise RuntimeError("Deletion backup content mismatch")
    guard_destructive(conn, target)

    timestamp = datetime.now(
        timezone.utc
    ).strftime("%Y%m%d-%H%M%S")

    deletion_id = (
        f"{project}-{engine}-"
        f"{timestamp}-{secrets.token_hex(6)}"
    )

    archive = DELETED_ROOT / deletion_id

    archive.mkdir(mode=0o700)

    print("[4/5] Archiving database metadata")

    metadata = {
        "deletion_id": deletion_id,
        "project": project,
        "engine": engine,
        "database": target["database_name"],
        "username": target["username"],
        "backup_id": backup_id,
        "status": "pending",
    }

    path = archive / "metadata.json"

    fd = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600
    )

    with os.fdopen(fd, "w") as file:
        json.dump(metadata, file, indent=2)
        file.flush()
        os.fsync(file.fileno())

    print("[5/5] Registering deletion request")

    conn.execute(
        """
        INSERT INTO database_deletions (
            id,
            project_name,
            engine,
            database_name,
            username,
            backup_id,
            archive_path,
            status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
        """,
        (
            deletion_id,
            project,
            engine,
            target["database_name"],
            target["username"],
            backup_id,
            str(archive)
        )
    )

    conn.commit()

    print()
    print("Database deletion prepared")
    print(f"Deletion ID: {deletion_id}")
    print(f"Safety backup: {backup_id}")
    print(f"Archive: {archive}")
    print("Database remains active")
