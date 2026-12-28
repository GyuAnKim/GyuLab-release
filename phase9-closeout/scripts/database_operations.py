"""Shared, journaled destructive database operations for registered projects."""

import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

from database_backup import create_backup, verify_backup
from database_safety import (credentials_for, guard_destructive, mongo_query, mysql_query,
                             mysql_restore_project, pg_query, snapshot, validate_backup_contents)


RECOVERY = Path("/var/lib/gyulab/databases/recovery")
HISTORY = Path("/var/lib/gyulab/databases/restore-history")


def protected_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or not path.is_dir() or path.stat().st_uid != 0 or path.stat().st_mode & 0o077:
        raise RuntimeError("Unsafe recovery directory")


def write_record(path, data, exclusive=False):
    temporary = path if exclusive else path.with_name(path.name + ".pending")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(data, file, indent=2)
        file.flush()
        os.fsync(file.fileno())
    if not exclusive:
        os.replace(temporary, path)
    directory = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def finish_record(path, record, state, preserve=False):
    record["status"] = state
    record["finished_at"] = datetime.now(timezone.utc).isoformat()
    write_record(path, record)
    if not preserve:
        os.replace(path, HISTORY / (record["operation_id"] + ".json"))


def fresh_backup(conn, target):
    existing = {row[0] for row in conn.execute("SELECT id FROM database_backups WHERE database_id=?", (target["id"],))}
    create_backup(conn, target["project"], target["engine"])
    rows = [row for row in conn.execute("SELECT id FROM database_backups WHERE database_id=? AND status='completed'", (target["id"],)) if row[0] not in existing]
    if len(rows) != 1:
        raise RuntimeError("Cannot identify fresh safety backup")
    return rows[0][0], verify_backup(conn, rows[0][0])


def restore_content(source, credentials):
    engine, database, username = credentials["engine"], credentials["database"], credentials["username"]
    if engine == "postgres":
        from database_recovery import restore_postgres_owned
        restore_postgres_owned(source, database, username)
    elif engine == "mysql":
        mysql_restore_project(source, database, username, credentials["password"])
    else:
        from mongodb_recovery import restore_archive
        restore_archive(source, database, database, username, credentials["password"])


def authenticate(target, credentials):
    engine, database, username = credentials["engine"], credentials["database"], credentials["username"]
    if engine == "postgres":
        from database_recovery import verify_postgres_account
        verify_postgres_account(target)
    elif engine == "mysql":
        from mysql_live_recovery import mysql_execute
        result = mysql_execute(database, username, credentials["password"], "SELECT DATABASE(), CURRENT_USER();")
        if result != f"{database}\t{username}@%":
            raise RuntimeError("MySQL account verification failed")
    else:
        # The credential is passed via stdin and never printed.
        from database_safety import run
        script = f'''const c=new Mongo("mongodb://127.0.0.1:27017");const t=c.getDB({json.dumps(database)});const a=t.auth({json.dumps(username)},{json.dumps(credentials['password'])});if(a!==1 && a?.ok!==1)throw new Error('Authentication failed');print('AUTH_OK');'''
        result = run(["docker", "exec", "-i", "mongodb", "mongosh", "--nodb", "--quiet", "--file", "/dev/stdin"], script.encode())
        if result.decode().splitlines()[-1:] != ["AUTH_OK"]:
            raise RuntimeError("MongoDB account verification failed")


def recreate_and_restore(target, source, credentials, simulate=False):
    from database_delete_confirm import check_connections
    engine, database, username = credentials["engine"], credentials["database"], credentials["username"]
    check_connections(engine, database, username)
    if engine == "postgres":
        from database_recovery import recreate_postgres
        pg_query("postgres", f'ALTER ROLE "{username}" NOLOGIN;')
        try:
            check_connections(engine, database, username)
            recreate_postgres(database, username)
            if simulate:
                raise RuntimeError("Simulated PostgreSQL restore failure")
            restore_content(source, credentials)
        finally:
            pg_query("postgres", f'ALTER ROLE "{username}" LOGIN;')
    elif engine == "mysql":
        from mysql_live_recovery import recreate_database
        mysql_query(f"ALTER USER '{username}'@'%' ACCOUNT LOCK;")
        try:
            check_connections(engine, database, username)
            recreate_database(database, username)
        finally:
            mysql_query(f"ALTER USER '{username}'@'%' ACCOUNT UNLOCK;")
        if simulate:
            raise RuntimeError("Simulated MySQL restore failure")
        restore_content(source, credentials)
    else:
        result = mongo_query(f'const target=conn.getDB({json.dumps(database)});if(target.dropDatabase().ok!==1)throw new Error("Drop failed");if(target.getUser({json.dumps(username)})===null)throw new Error("Managed user missing");print("OK");')
        if result != "OK":
            raise RuntimeError("MongoDB database reset failed")
        if simulate:
            raise RuntimeError("Simulated MongoDB restore failure")
        restore_content(source, credentials)
    authenticate(target, credentials)


def restore_managed(conn, project, engine, backup_id, simulate_failure=False):
    from database_recovery import get_target, get_backup, validate_target_backup, update_status
    from database_safety import SIMULATION_PROJECTS
    if simulate_failure and project not in SIMULATION_PROJECTS:
        raise ValueError("Failure injection is limited to dedicated tests")
    target = get_target(conn, project, engine)
    backup = get_backup(conn, backup_id)
    validate_target_backup(target, backup)
    pending = conn.execute("""SELECT 1 FROM database_deletions d WHERE project_name=? AND engine=?
                              AND status IN ('pending','deleting','failed') AND NOT EXISTS
                              (SELECT 1 FROM database_deletion_cancellations c WHERE c.deletion_id=d.id)""", (project, engine)).fetchone()
    if pending:
        raise RuntimeError("Cancel or resolve the pending deletion before restoring")
    guard_destructive(conn, target)
    credentials = credentials_for(target)
    authenticate(target, credentials)
    protected_directory(RECOVERY)
    protected_directory(HISTORY)
    if any(RECOVERY.iterdir()):
        raise RuntimeError("Unresolved database recovery journal exists")
    source = verify_backup(conn, backup_id)
    print("Validating restore archive in an isolated database container")
    expected = validate_backup_contents(conn, backup_id)
    print(f"Project: {project}\nEngine: {engine}\nDatabase: {target['database_name']}\nBackup: {backup_id}")
    confirmation = f"{project}/{engine}"
    if input(f"Type {confirmation} to replace the database: ") != confirmation:
        raise ValueError("Operation cancelled")
    current = snapshot(engine, target["database_name"])
    safety_id, safety_source = fresh_backup(conn, target)
    safety = validate_backup_contents(conn, safety_id)
    if safety != current:
        raise RuntimeError("Safety backup content mismatch")
    guard_destructive(conn, target)
    if snapshot(engine, target["database_name"]) != current:
        raise RuntimeError("Database changed during preparation")
    journal = RECOVERY / f"{project}-{engine}.json"
    record = {"operation_id": f"{project}-{engine}-{secrets.token_hex(12)}", "project": project, "engine": engine,
              "database": target["database_name"], "restore_backup": backup_id, "safety_backup": safety_id,
              "status": "restoring", "started_at": datetime.now(timezone.utc).isoformat()}
    write_record(journal, record, exclusive=True)
    update_status(conn, target["id"], "failed")
    try:
        recreate_and_restore(target, source, credentials, simulate=simulate_failure)
        if snapshot(engine, target["database_name"]) != expected:
            raise RuntimeError("Restored database content mismatch")
        update_status(conn, target["id"], "active")
        finish_record(journal, record, "completed")
    except BaseException:
        print("Restore failed; restoring the verified safety backup")
        try:
            recreate_and_restore(target, safety_source, credentials)
            if snapshot(engine, target["database_name"]) != safety:
                raise RuntimeError("Recovered data mismatch")
            update_status(conn, target["id"], "active")
            finish_record(journal, record, "rolled_back")
            print("Safety backup recovery successful")
        except BaseException:
            update_status(conn, target["id"], "failed")
            finish_record(journal, record, "failed", preserve=True)
            print(f"Recovery requires administrator attention: {journal}\nSafety backup: {safety_id}")
        raise
    print(f"Database restore successful\nRestored backup: {backup_id}\nSafety backup: {safety_id}")


def compensate_deletion(target, credentials, source, expected):
    """Re-establish the same managed identity if an approved deletion partly failed."""
    from database_delete_confirm import check_connections, user_exists
    from database_restore import database_exists
    engine, database, username, password = (credentials[key] for key in ("engine", "database", "username", "password"))
    check_connections(engine, database, username)
    if not user_exists(engine, database, username):
        if engine == "postgres":
            pg_query("postgres", f'CREATE ROLE "{username}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD \'{password}\';')
        elif engine == "mysql":
            mysql_query(f"CREATE USER '{username}'@'%' IDENTIFIED BY '{password}';")
        else:
            mongo_query(f'const t=conn.getDB({json.dumps(database)});t.createUser({{user:{json.dumps(username)},pwd:{json.dumps(password)},roles:[{{role:"readWrite",db:{json.dumps(database)}}}]}});print("OK");')
    if engine == "postgres":
        pg_query("postgres", f'ALTER ROLE "{username}" LOGIN;')
    elif engine == "mysql":
        mysql_query(f"ALTER USER '{username}'@'%' ACCOUNT UNLOCK; GRANT ALL PRIVILEGES ON `{database}`.* TO '{username}'@'%';")
    path = Path(target["credential_path"])
    if not path.exists():
        write_record(path, credentials, exclusive=True)
    elif json.loads(path.read_text()) != credentials:
        raise RuntimeError("Credential mismatch during deletion compensation")
    if not database_exists(engine, database) or snapshot(engine, database) != expected:
        recreate_and_restore(target, source, credentials)
    authenticate(target, credentials)
    if snapshot(engine, database) != expected:
        raise RuntimeError("Deletion compensation data mismatch")
