import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import uuid

from datetime import datetime, timezone
from pathlib import Path


BACKUP_ROOT = Path(
    "/var/lib/gyulab/databases/backups"
)

MIN_FREE_SPACE = 512 * 1024 * 1024

FILENAMES = {
    "postgres": "database.dump",
    "mysql": "database.sql.gz",
    "mongodb": "database.archive.gz",
}


def calculate_checksum(path):
    checksum = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(
            lambda: file.read(1024 * 1024),
            b"",
        ):
            checksum.update(chunk)

    return checksum.hexdigest()


def check_directory(path):
    if (
        path.is_symlink()
        or not path.is_dir()
        or path.stat().st_uid != 0
        or path.stat().st_mode & 0o077
    ):
        raise ValueError(
            f"Unsafe backup directory: {path}"
        )


def backup_command(engine, database):
    if not re.fullmatch(
        r"[a-z0-9_]{1,63}", database
    ):
        raise ValueError("Invalid database name")

    if engine == "postgres":
        return [
            "docker", "exec", "postgres",
            "sh", "-c",
            'PGPASSWORD="$POSTGRES_PASSWORD" '
            'exec pg_dump '
            '-h 127.0.0.1 '
            '-U "$POSTGRES_USER" '
            '--format=custom '
            '--no-owner --no-acl '
            '--dbname="$1"',
            "sh", database,
        ]

    if engine == "mysql":
        return [
            "docker", "exec", "mysql",
            "sh", "-c",
            'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" '
            'exec mysqldump -u root '
            '--single-transaction '
            '--quick --no-tablespaces '
            '--set-gtid-purged=OFF '
            '--routines --triggers --events '
            '"$1"',
            "sh", database,
        ]

    if engine == "mongodb":
        return [
            "docker", "exec", "mongodb",
            "sh", "-c",
            'exec mongodump '
            '--host=127.0.0.1 '
            '--username="$MONGO_INITDB_ROOT_USERNAME" '
            '--password="$MONGO_INITDB_ROOT_PASSWORD" '
            '--authenticationDatabase=admin '
            '--db="$1" '
            '--archive --gzip',
            "sh", database,
        ]

    raise ValueError("Unsupported database engine")


def execute_backup(engine, database, output):
    command = backup_command(engine, database)

    if engine == "mysql":
        with gzip.open(output, "wb") as file:
            with subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            ) as process:
                try:
                    shutil.copyfileobj(
                        process.stdout, file
                    )

                    if process.wait() != 0:
                        raise RuntimeError(
                            "MySQL backup failed"
                        )

                except BaseException:
                    process.kill()
                    process.wait()
                    raise

    else:
        with output.open("xb") as file:
            result = subprocess.run(
                command,
                stdout=file,
                stderr=subprocess.DEVNULL,
            )

        if result.returncode != 0:
            raise RuntimeError(
                f"{engine} backup failed"
            )

    os.chmod(output, 0o600)

    if output.stat().st_size == 0:
        raise RuntimeError("Backup file is empty")

    with output.open("rb") as file:
        os.fsync(file.fileno())


def validate_archive(engine, output):
    if engine == "postgres":
        with output.open("rb") as file:
            result = subprocess.run(
                [
                    "docker", "exec", "-i",
                    "postgres",
                    "pg_restore", "--list",
                ],
                stdin=file,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        if result.returncode != 0:
            raise RuntimeError(
                "Invalid PostgreSQL archive"
            )

    elif engine in ("mysql", "mongodb"):
        with gzip.open(output, "rb") as file:
            while file.read(1024 * 1024):
                pass


def create_backup(conn, project, engine):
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

    check_directory(BACKUP_ROOT)

    engine_root = BACKUP_ROOT / engine
    check_directory(engine_root)

    free = shutil.disk_usage(engine_root).free

    if free < MIN_FREE_SPACE:
        raise RuntimeError(
            "Insufficient disk space"
        )

    timestamp = datetime.now(
        timezone.utc
    ).strftime("%Y%m%d-%H%M%S")

    backup_id = (
        f"{project}-{engine}-{timestamp}-"
        f"{uuid.uuid4().hex[:12]}"
    )

    backup_dir = engine_root / backup_id
    backup_dir.mkdir(mode=0o700)

    output = backup_dir / FILENAMES[engine]

    conn.execute(
        """
        INSERT INTO database_backups (
            id,
            database_id,
            project_name,
            engine,
            database_name,
            backup_path,
            status
        )
        VALUES (?, ?, ?, ?, ?, ?, 'creating')
        """,
        (
            backup_id,
            row["id"],
            project,
            engine,
            row["database_name"],
            str(backup_dir),
        ),
    )

    conn.commit()

    try:
        print("[1/5] Creating database backup")

        execute_backup(
            engine,
            row["database_name"],
            output,
        )

        print("[2/5] Validating archive")

        validate_archive(engine, output)

        print("[3/5] Calculating checksum")

        checksum = calculate_checksum(output)
        size = output.stat().st_size

        metadata = {
            "backup_version": 1,
            "backup_id": backup_id,
            "project": project,
            "engine": engine,
            "database": row["database_name"],
            "filename": output.name,
            "size_bytes": size,
            "sha256": checksum,
            "created_at": datetime.now(
                timezone.utc
            ).isoformat(),
        }

        print("[4/5] Saving metadata")

        (backup_dir / "metadata.json").write_text(
            json.dumps(metadata, indent=2)
        )

        (backup_dir / "SHA256SUMS").write_text(
            f"{checksum}  {output.name}\n"
        )

        if calculate_checksum(output) != checksum:
            raise RuntimeError(
                "Checksum verification failed"
            )

        (backup_dir / "COMPLETE").touch(
            mode=0o600
        )

        print("[5/5] Updating backup registry")

        conn.execute(
            """
            UPDATE database_backups
            SET size_bytes = ?,
                checksum = ?,
                status = 'completed',
                completed_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (size, checksum, backup_id),
        )

        conn.commit()

    except BaseException:
        (backup_dir / "COMPLETE").unlink(
            missing_ok=True
        )

        conn.execute(
            """
            UPDATE database_backups
            SET status = 'failed'
            WHERE id = ?
            """,
            (backup_id,),
        )

        conn.commit()
        raise

    print()
    print("Database backup successful")
    print(f"Backup ID: {backup_id}")
    print(f"Engine: {engine}")
    print(f"Size: {size:,} bytes")
    print(f"SHA256: {checksum}")
    print(f"Path: {backup_dir}")


def list_backups(conn):
    rows = conn.execute(
        """
        SELECT id, project_name, engine,
               size_bytes, status, created_at
        FROM database_backups
        ORDER BY created_at DESC
        """
    ).fetchall()

    print(json.dumps(
        [dict(row) for row in rows],
        indent=2,
    ))


def verify_backup(conn, backup_id):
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

    if not re.fullmatch(
        r"[a-z0-9-]+", backup_id
    ):
        raise ValueError("Invalid backup ID")

    directory = Path(row["backup_path"])

    expected = (
        BACKUP_ROOT / row["engine"] / backup_id
    )

    if directory != expected:
        raise ValueError("Invalid backup path")

    check_directory(BACKUP_ROOT)
    check_directory(directory.parent)
    check_directory(directory)

    output = directory / FILENAMES[row["engine"]]

    for path in (
        output,
        directory / "metadata.json",
        directory / "SHA256SUMS",
        directory / "COMPLETE",
    ):
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_uid != 0
            or path.stat().st_mode & 0o077
        ):
            raise ValueError(
                f"Missing or unsafe file: {path.name}"
            )

    checksum = calculate_checksum(output)

    if checksum != row["checksum"]:
        raise RuntimeError("Checksum mismatch")

    if output.stat().st_size != row["size_bytes"]:
        raise RuntimeError("File size mismatch")

    metadata = json.loads(
        (directory / "metadata.json").read_text()
    )

    expected_metadata = {
        "backup_id": backup_id,
        "project": row["project_name"],
        "engine": row["engine"],
        "database": row["database_name"],
        "filename": output.name,
        "sha256": checksum,
        "size_bytes": row["size_bytes"],
    }

    for key, value in expected_metadata.items():
        if metadata.get(key) != value:
            raise RuntimeError(
                f"Metadata mismatch: {key}"
            )

    expected_checksum = (
        f"{checksum}  {output.name}\n"
    )

    if (
        directory / "SHA256SUMS"
    ).read_text() != expected_checksum:
        raise RuntimeError("Checksum file mismatch")

    validate_archive(row["engine"], output)

    print("Backup verification successful")
    print(f"Backup ID: {backup_id}")
    print(f"Size: {row['size_bytes']:,} bytes")
    print(f"SHA256: {checksum}")

    return output
