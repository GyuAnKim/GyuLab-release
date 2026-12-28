"""Phase 6 — Remote Database Migration Engine.

Extends GyuLab's versioned, approved schema migration engine (``db_migration``)
to external / remote PostgreSQL, MySQL, and MongoDB databases.

Safety rule
-----------
Automatic failure recovery (auto-restore from pre-migration backup) is enabled
**only** when both backup and restore privileges have been explicitly verified
against the target database.
"""
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from . import core, db_migration, git_deploy

ENGINES = ("postgres", "mysql", "mongodb")
DEFAULT_PORTS = {"postgres": 5432, "mysql": 3306, "mongodb": 27017}
LOCATIONS = ("remote", "local")
TLS_MODES = ("disable", "prefer", "require")
BACKUP_ROOT = Path("/var/lib/gyulab/management/remote-db-backups")

CONN_ID_RE = re.compile(r"^rdb_[a-f0-9]{16}$")
PLAN_ID_RE = re.compile(r"^rmp_[a-f0-9]{16}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,47}$")
HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
DB_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,63}$")
USER_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
CONN_FIELDS = {"name", "engine", "location", "host", "port", "databaseName", "username", "password", "tlsMode", "managedDatabaseId"}


def _fail(message, status=422):
    raise core.CoreError(message, status)


def _iso(ts):
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat() if ts else None


def initialize(connection_fn):
    with connection_fn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS remote_db_connections(
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            project_name TEXT NOT NULL,
            name TEXT NOT NULL,
            engine TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT 'remote',
            host TEXT NOT NULL,
            port INTEGER NOT NULL,
            database_name TEXT NOT NULL,
            username TEXT NOT NULL,
            password_enc TEXT NOT NULL DEFAULT '',
            tls_mode TEXT NOT NULL DEFAULT 'require',
            can_backup INTEGER NOT NULL DEFAULT 0,
            can_restore INTEGER NOT NULL DEFAULT 0,
            auto_recovery_supported INTEGER NOT NULL DEFAULT 0,
            last_checked_at REAL,
            last_check_ok INTEGER,
            last_check_error TEXT,
            created_by TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            UNIQUE(project_id, name)
        );
        CREATE TABLE IF NOT EXISTS remote_migration_plans(
            id TEXT PRIMARY KEY,
            connection_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            manifest_sha256 TEXT NOT NULL,
            pending_json TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS remote_migration_history(
            id TEXT PRIMARY KEY,
            connection_id TEXT NOT NULL,
            connection_name TEXT NOT NULL,
            project_id TEXT NOT NULL,
            project_name TEXT NOT NULL,
            engine TEXT NOT NULL,
            plan_id TEXT NOT NULL,
            applied_ids_json TEXT NOT NULL DEFAULT '[]',
            backup_path TEXT NOT NULL DEFAULT '',
            backup_sha256 TEXT NOT NULL DEFAULT '',
            auto_recovery_enabled INTEGER NOT NULL DEFAULT 0,
            recovered INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            logs_json TEXT NOT NULL DEFAULT '[]',
            error_summary TEXT,
            actor TEXT NOT NULL,
            started_at REAL NOT NULL,
            finished_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_remote_mig_hist_proj ON remote_migration_history(project_id, started_at DESC);
        """)


def _text(value, label, limit, allow_empty=True):
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 or ord(c) == 127 for c in value):
        _fail(f"Invalid {label}")
    value = value.strip()
    if not value and not allow_empty:
        _fail(f"{label[0].upper() + label[1:]} is required")
    return value


def _conn_row(db, project_id, conn_id):
    if not isinstance(conn_id, str) or not CONN_ID_RE.fullmatch(conn_id):
        _fail("Invalid remote DB connection identifier")
    row = db.execute("SELECT * FROM remote_db_connections WHERE id=? AND project_id=?", (conn_id, str(project_id))).fetchone()
    if not row:
        _fail("Remote database connection not found", 404)
    return row


def _conn_view(row):
    return {
        "id": row["id"],
        "projectId": row["project_id"],
        "projectName": row["project_name"],
        "name": row["name"],
        "engine": row["engine"],
        "location": row["location"],
        "host": row["host"],
        "port": int(row["port"]),
        "databaseName": row["database_name"],
        "username": row["username"],
        "hasPassword": bool(row["password_enc"]),
        "tlsMode": row["tls_mode"],
        "canBackup": bool(row["can_backup"]),
        "canRestore": bool(row["can_restore"]),
        "autoRecoverySupported": bool(row["auto_recovery_supported"]),
        "connectionStatus": "connected" if row["last_check_ok"] == 1 else "error" if row["last_check_ok"] == 0 else "untested",
        "lastCheckedAt": _iso(row["last_checked_at"]),
        "lastCheckError": row["last_check_error"],
        "createdBy": row["created_by"],
        "createdAt": _iso(row["created_at"]),
    }


def list_connections(db, project_id):
    rows = db.execute("SELECT * FROM remote_db_connections WHERE project_id=? ORDER BY created_at DESC", (str(project_id),)).fetchall()
    return [_conn_view(r) for r in rows]


def create_connection(db, actor, project, params):
    if not isinstance(params, dict) or set(params) - CONN_FIELDS:
        _fail("Unexpected remote database connection fields")
    location = params.get("location", "remote")
    if location not in LOCATIONS:
        _fail("Location must be 'remote' or 'local'")

    managed_id = params.get("managedDatabaseId")
    if managed_id is not None and str(managed_id).strip() != "":
        if location != "local":
            _fail("Managed project databases can only be linked with location='local'")
        rows = core.registry(
            "SELECT * FROM databases WHERE CAST(id AS TEXT)=? AND project_id=? AND status='active'",
            (str(managed_id).strip(), project["id"]),
        )
        if not rows:
            _fail("Managed project database not found or inactive", 404)
        mrow = rows[0]
        engine = mrow["engine"]
        if engine not in ENGINES:
            _fail("Unsupported database engine (postgres, mysql, mongodb)")
        creds = core.credentials(mrow["id"])
        host = "127.0.0.1"
        port = int(mrow["port"] or DEFAULT_PORTS[engine])
        database_name = mrow["database_name"]
        username = creds["username"]
        password = creds["password"]
        tls_mode = "disable"
        default_name = f"Local {'PostgreSQL' if engine == 'postgres' else 'MySQL' if engine == 'mysql' else 'MongoDB'}"
        name = _text(params.get("name") or default_name, "connection name", 48, allow_empty=False)
    else:
        name = _text(params.get("name"), "connection name", 48, allow_empty=False)
        engine = params.get("engine")
        if engine not in ENGINES:
            _fail("Unsupported database engine (postgres, mysql, mongodb)")
        host = _text(params.get("host") or ("127.0.0.1" if location == "local" else ""), "host", 253, allow_empty=False)
        if not HOST_RE.fullmatch(host):
            _fail("Invalid database host")
        port = params.get("port") or DEFAULT_PORTS[engine]
        if type(port) is not int or not 1 <= port <= 65535:
            _fail("Invalid database port")
        database_name = _text(params.get("databaseName"), "database name", 63, allow_empty=False)
        if not DB_NAME_RE.fullmatch(database_name):
            _fail("Invalid database name")
        username = _text(params.get("username"), "username", 64, allow_empty=False)
        if not USER_RE.fullmatch(username):
            _fail("Invalid database username")
        password = params.get("password") or ""
        if not isinstance(password, str) or len(password) > 256:
            _fail("Invalid password")
        tls_mode = params.get("tlsMode") or ("disable" if location == "local" else "require")
        if tls_mode not in TLS_MODES:
            _fail("Unsupported TLS mode")

    if not NAME_RE.fullmatch(name):
        _fail("Invalid connection name")
    if db.execute("SELECT 1 FROM remote_db_connections WHERE project_id=? AND lower(name)=lower(?)", (str(project["id"]), name)).fetchone():
        _fail("A connection with this name already exists for this project", 409)
    now = time.time()
    cid = "rdb_" + secrets.token_hex(8)
    db.execute(
        """INSERT INTO remote_db_connections(
               id,project_id,project_name,name,engine,location,host,port,database_name,
               username,password_enc,tls_mode,created_by,created_at,updated_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (cid, str(project["id"]), project["name"], name, engine, location, host, port,
         database_name, username, git_deploy.encrypt_secret(password) if password else "",
         tls_mode, actor, now, now),
    )
    return _conn_view(_conn_row(db, project["id"], cid))


def delete_connection(db, project_id, conn_id, confirm_name):
    row = _conn_row(db, project_id, conn_id)
    if confirm_name != row["name"]:
        _fail("Confirm the connection name to remove it")
    db.execute("DELETE FROM remote_migration_plans WHERE connection_id=?", (conn_id,))
    db.execute("DELETE FROM remote_db_connections WHERE id=?", (conn_id,))
    return {"deletedId": conn_id, "message": f"Removed database connection '{row['name']}'"}


# --------------------------------------------------------------------------- remote drivers

def _has_driver(binary, engine):
    """True if ``binary`` is installed on the host or accessible via GyuLab's Docker engine container."""
    if shutil.which(binary):
        return True
    return bool(shutil.which("docker")) and engine in ENGINES


def _wrap_docker_cmd(engine, cmd, env=None):
    """If the DB CLI binary is absent on host, execute it inside GyuLab's managed DB container."""
    if shutil.which(cmd[0]):
        return cmd, {**os.environ, **(env or {})}, False
    if not shutil.which("docker"):
        _fail(f"Required database client '{cmd[0]}' is not installed on host", 503)
    docker_cmd = ["docker", "exec", "-i"]
    for k, v in (env or {}).items():
        docker_cmd += ["-e", f"{k}={v}"]
    docker_cmd.append(engine)
    docker_cmd.extend(cmd)
    return docker_cmd, os.environ.copy(), True


def _run_driver(cmd, env=None, input_text=None, input_bytes=None, engine=None, timeout=60, binary_mode=False):
    if engine:
        exec_cmd, merged, _ = _wrap_docker_cmd(engine, cmd, env)
    else:
        exec_cmd, merged = cmd, {**os.environ, **(env or {})}
    try:
        if binary_mode:
            return subprocess.run(exec_cmd, input=input_bytes, capture_output=True, env=merged, timeout=timeout)
        return subprocess.run(exec_cmd, input=input_text, text=True, capture_output=True, env=merged, timeout=timeout)
    except FileNotFoundError:
        _fail(f"Required database client '{cmd[0]}' is not installed on host", 503)
    except subprocess.TimeoutExpired:
        _fail("Remote database command timed out", 504)


def _exec_query(conn_row, query_text, timeout=45):
    engine = conn_row["engine"]
    pwd = git_deploy.decrypt_secret(conn_row["password_enc"]) if conn_row["password_enc"] else ""
    if engine == "postgres":
        env = {"PGPASSWORD": pwd, "PGSSLMODE": conn_row["tls_mode"]}
        cmd = ["psql", "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1",
               "-h", conn_row["host"], "-p", str(conn_row["port"]),
               "-U", conn_row["username"], "-d", conn_row["database_name"], "-c", query_text]
        res = _run_driver(cmd, env=env, engine="postgres", timeout=timeout)
    elif engine == "mysql":
        env = {"MYSQL_PWD": pwd}
        cmd = ["mysql", "--batch", "--skip-column-names",
               "-h", conn_row["host"], "-P", str(conn_row["port"]),
               "-u", conn_row["username"], conn_row["database_name"], "-e", query_text]
        res = _run_driver(cmd, env=env, engine="mysql", timeout=timeout)
    else:
        uri = f"mongodb://{quote(conn_row['username'], safe='')}:{quote(pwd, safe='')}@{conn_row['host']}:{conn_row['port']}/{quote(conn_row['database_name'], safe='')}?authSource={quote(conn_row['database_name'], safe='')}"
        cmd = ["mongosh", "--quiet", uri, "--eval", query_text]
        res = _run_driver(cmd, engine="mongodb", timeout=timeout)
    if res.returncode != 0:
        _fail(core.redact(res.stderr or res.stdout or "Remote database query failed", (pwd,))[:240], 409)
    return (res.stdout or "").strip()


def _create_backup(conn_row, backup_dir):
    """Create a remote DB backup (streaming stdout so Docker fallback writes to host) and return ``(file, sha256)``."""
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    engine = conn_row["engine"]
    pwd = git_deploy.decrypt_secret(conn_row["password_enc"]) if conn_row["password_enc"] else ""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    if engine == "postgres":
        out = backup_dir / f"{conn_row['database_name']}-{stamp}.dump"
        env = {"PGPASSWORD": pwd, "PGSSLMODE": conn_row["tls_mode"]}
        cmd = ["pg_dump", "-Fc", "-h", conn_row["host"], "-p", str(conn_row["port"]),
               "-U", conn_row["username"], conn_row["database_name"]]
        res = _run_driver(cmd, env=env, engine="postgres", timeout=300, binary_mode=True)
    elif engine == "mysql":
        out = backup_dir / f"{conn_row['database_name']}-{stamp}.sql"
        env = {"MYSQL_PWD": pwd}
        cmd = ["mysqldump", "--single-transaction", "-h", conn_row["host"], "-P", str(conn_row["port"]),
               "-u", conn_row["username"], conn_row["database_name"]]
        res = _run_driver(cmd, env=env, engine="mysql", timeout=300, binary_mode=True)
    else:
        out = backup_dir / f"{conn_row['database_name']}-{stamp}.archive.gz"
        uri = f"mongodb://{quote(conn_row['username'], safe='')}:{quote(pwd, safe='')}@{conn_row['host']}:{conn_row['port']}/{quote(conn_row['database_name'], safe='')}?authSource={quote(conn_row['database_name'], safe='')}"
        cmd = ["mongodump", f"--uri={uri}", "--archive", "--gzip"]
        res = _run_driver(cmd, engine="mongodb", timeout=300, binary_mode=True)
    if res.returncode != 0 or not res.stdout:
        err = res.stderr.decode(errors="replace") if isinstance(res.stderr, bytes) else (res.stderr or "")
        _fail(f"Remote database backup failed: {core.redact(err or 'empty backup', (pwd,))[:200]}", 409)
    out.write_bytes(res.stdout)
    os.chmod(out, 0o600)
    return out, hashlib.sha256(res.stdout).hexdigest()


def _restore_backup(conn_row, backup_file, expected_sha256):
    path = Path(backup_file)
    if not path.is_file():
        _fail("Backup file missing for recovery", 503)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        _fail("Backup SHA-256 verification failed before recovery", 503)
    engine = conn_row["engine"]
    pwd = git_deploy.decrypt_secret(conn_row["password_enc"]) if conn_row["password_enc"] else ""
    if engine == "postgres":
        env = {"PGPASSWORD": pwd, "PGSSLMODE": conn_row["tls_mode"]}
        cmd = ["pg_restore", "--clean", "--if-exists", "-h", conn_row["host"], "-p", str(conn_row["port"]),
               "-U", conn_row["username"], "-d", conn_row["database_name"]]
        res = _run_driver(cmd, env=env, input_bytes=raw, engine="postgres", timeout=300, binary_mode=True)
    elif engine == "mysql":
        env = {"MYSQL_PWD": pwd}
        cmd = ["mysql", "-h", conn_row["host"], "-P", str(conn_row["port"]),
               "-u", conn_row["username"], conn_row["database_name"]]
        res = _run_driver(cmd, env=env, input_bytes=raw, engine="mysql", timeout=300, binary_mode=True)
    else:
        uri = f"mongodb://{quote(conn_row['username'], safe='')}:{quote(pwd, safe='')}@{conn_row['host']}:{conn_row['port']}/{quote(conn_row['database_name'], safe='')}?authSource={quote(conn_row['database_name'], safe='')}"
        cmd = ["mongorestore", f"--uri={uri}", "--archive", "--gzip", "--drop"]
        res = _run_driver(cmd, input_bytes=raw, engine="mongodb", timeout=300, binary_mode=True)
    if res.returncode != 0:
        err = res.stderr.decode(errors="replace") if isinstance(res.stderr, bytes) else (res.stderr or "")
        _fail(f"Remote database recovery failed: {core.redact(err, (pwd,))[:200]}", 503)


def test_connection(db, project_id, conn_id):
    """Test connectivity and explicitly probe backup + restore privileges."""
    row = _conn_row(db, project_id, conn_id)
    now = time.time()
    try:
        engine = row["engine"]
        if engine == "postgres":
            _exec_query(row, "SELECT 1;")
            can_backup = _has_driver("pg_dump", "postgres")
            priv = _exec_query(row, "SELECT has_schema_privilege(current_user, 'public', 'CREATE');")
            can_restore = _has_driver("pg_restore", "postgres") and priv.strip().lower() in ("t", "true", "1")
        elif engine == "mysql":
            _exec_query(row, "SELECT 1;")
            can_backup = _has_driver("mysqldump", "mysql")
            grants = _exec_query(row, "SHOW GRANTS FOR CURRENT_USER();").upper()
            can_restore = _has_driver("mysql", "mysql") and (("ALL PRIVILEGES" in grants) or ("CREATE" in grants and "DROP" in grants))
        else:
            _exec_query(row, "db.runCommand({ ping: 1 })")
            can_backup = _has_driver("mongodump", "mongodb")
            can_restore = _has_driver("mongorestore", "mongodb")
        auto_rec = int(can_backup and can_restore)
        db.execute(
            """UPDATE remote_db_connections
                  SET can_backup=?,can_restore=?,auto_recovery_supported=?,
                      last_checked_at=?,last_check_ok=1,last_check_error=NULL,updated_at=?
                WHERE id=?""",
            (int(can_backup), int(can_restore), auto_rec, now, now, conn_id),
        )
        return {"ok": True, "connection": _conn_view(_conn_row(db, project_id, conn_id))}
    except core.CoreError as exc:
        db.execute(
            """UPDATE remote_db_connections
                  SET can_backup=0,can_restore=0,auto_recovery_supported=0,
                      last_checked_at=?,last_check_ok=0,last_check_error=?,updated_at=?
                WHERE id=?""",
            (now, str(exc)[:240], now, conn_id),
        )
        raise


# --------------------------------------------------------------------------- ledger, preview & execution

def _remote_ledger(conn_row):
    engine = conn_row["engine"]
    if engine == "mongodb":
        out = _exec_query(conn_row, f'print(JSON.stringify(db.getCollection("{db_migration.LEDGER}").find({{}}, {{_id:0,id:1,checksum:1}}).toArray()))')
        return {r["id"]: r["checksum"] for r in json.loads(out or "[]")}
    if engine == "postgres":
        exists = _exec_query(conn_row, f"SELECT to_regclass('public.{db_migration.LEDGER}') IS NOT NULL;") == "t"
        if not exists:
            return {}
        out = _exec_query(conn_row, f"SELECT id||'|'||checksum FROM public.{db_migration.LEDGER} ORDER BY id;")
    else:
        exists = _exec_query(conn_row, f"SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name='{db_migration.LEDGER}';") == "1"
        if not exists:
            return {}
        out = _exec_query(conn_row, f"SELECT CONCAT(id,'|',checksum) FROM {db_migration.LEDGER} ORDER BY id;")
    return dict(line.split("|", 1) for line in out.splitlines() if "|" in line)


def _load_manifest(project, manifest_override=None):
    if manifest_override is not None:
        if not isinstance(manifest_override, dict):
            _fail("Invalid migration manifest")
        return manifest_override
    path = Path(project["path"]) / db_migration.MANIFEST
    if not path.is_file():
        return {"migrations": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _fail("Invalid gyulab-migrations.json in project")
    return data if isinstance(data, dict) else {"migrations": []}


def preview_migration(db, actor, project, conn_id, manifest_override=None):
    """Compile pending migrations against the target remote DB and create an approval plan."""
    row = _conn_row(db, project["id"], conn_id)
    engine = row["engine"]
    manifest = _load_manifest(project, manifest_override)
    raw_items = manifest.get("migrations") or []
    if not isinstance(raw_items, list):
        _fail("Migration manifest 'migrations' must be a list")

    applied = _remote_ledger(row)
    pending = []
    for item in raw_items:
        if not isinstance(item, dict) or item.get("engine") != engine:
            continue
        mid = str(item.get("id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", mid):
            _fail(f"Invalid migration id: {mid}")
        ops = item.get("operations") or []
        if not isinstance(ops, list) or not ops:
            _fail(f"Migration '{mid}' has no operations")
        compiled = [db_migration.compile_operation(engine, op) for op in ops]
        chk = db_migration.digest({"id": mid, "engine": engine, "operations": ops})
        if mid in applied:
            if applied[mid] != chk:
                _fail(f"Applied migration '{mid}' checksum mismatch on remote database", 409)
            continue
        pending.append({"id": mid, "engine": engine, "checksum": chk, "compiled": compiled})

    manifest_sha = db_migration.digest(pending)
    plan_id = "rmp_" + secrets.token_hex(8)
    db.execute(
        "INSERT INTO remote_migration_plans(id,connection_id,project_id,manifest_sha256,pending_json,created_by,created_at) VALUES (?,?,?,?,?,?,?)",
        (plan_id, conn_id, str(project["id"]), manifest_sha, json.dumps(pending), actor, time.time()),
    )
    return {
        "planId": plan_id,
        "connection": _conn_view(row),
        "appliedCount": len(applied),
        "pendingCount": len(pending),
        "pending": pending,
        "autoRecoverySupported": bool(row["auto_recovery_supported"]),
    }


def _apply_one(conn_row, item):
    engine = conn_row["engine"]
    mid = item["id"]
    chk = item["checksum"]
    if engine == "postgres":
        stmts = [
            f"CREATE TABLE IF NOT EXISTS public.{db_migration.LEDGER} (id TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW());",
            *item["compiled"],
            f"INSERT INTO public.{db_migration.LEDGER}(id, checksum) VALUES ('{mid}', '{chk}');",
        ]
        _exec_query(conn_row, "BEGIN;\n" + "\n".join(stmts) + "\nCOMMIT;")
    elif engine == "mysql":
        stmts = [
            f"CREATE TABLE IF NOT EXISTS `{db_migration.LEDGER}` (id VARCHAR(64) PRIMARY KEY, checksum VARCHAR(64) NOT NULL, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);",
            *item["compiled"],
            f"INSERT INTO `{db_migration.LEDGER}`(id, checksum) VALUES ('{mid}', '{chk}');",
        ]
        _exec_query(conn_row, "\n".join(stmts))
    else:
        js_lines = []
        for op in item["compiled"]:
            if op["op"] == "create_collection":
                js_lines.append(f"db.createCollection({json.dumps(op['collection'])});")
            elif op["op"] == "create_index":
                js_lines.append(
                    f"db.getCollection({json.dumps(op['collection'])}).createIndex({json.dumps(op['fields'])}, {{name: {json.dumps(op['name'])}, unique: {json.dumps(op['unique'])}}});"
                )
        js_lines.append(
            f"db.getCollection({json.dumps(db_migration.LEDGER)}).insertOne({{id: {json.dumps(mid)}, checksum: {json.dumps(chk)}, appliedAt: new Date()}});"
        )
        _exec_query(conn_row, "\n".join(js_lines))


def execute_migration(connection_fn, actor, project, conn_id, plan_id, confirm_name, allow_without_auto_recovery=False, backup_root=None):
    """Execute an approved remote DB migration with verified backup and conditional auto-recovery."""
    started = time.time()
    hist_id = "rmh_" + secrets.token_hex(8)
    logs = []

    def log(msg):
        logs.append(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}")

    with connection_fn() as db:
        row = _conn_row(db, project["id"], conn_id)
        if confirm_name != row["name"]:
            _fail(f"Confirm '{row['name']}' to approve this remote database migration")
        if not isinstance(plan_id, str) or not PLAN_ID_RE.fullmatch(plan_id):
            _fail("Invalid migration plan identifier")
        plan = db.execute("SELECT * FROM remote_migration_plans WHERE id=? AND connection_id=? AND project_id=?", (plan_id, conn_id, str(project["id"]))).fetchone()
        if not plan:
            _fail("Migration plan not found; preview changes again", 404)
        pending = json.loads(plan["pending_json"] or "[]")
        conn_dict = dict(row)

    if not pending:
        return {"historyId": hist_id, "applied": [], "status": "succeeded", "message": "No pending migrations to apply"}

    auto_rec = bool(conn_dict["auto_recovery_supported"])
    if not auto_rec and not allow_without_auto_recovery:
        _fail("Backup/restore permissions are not verified on this remote DB; verify permissions or explicitly acknowledge running without auto-recovery", 409)

    backup_path = ""
    backup_sha = ""
    applied_ids = []
    recovered = False
    broot = Path(backup_root) if backup_root else BACKUP_ROOT

    try:
        if auto_rec:
            log(f"Creating verified pre-migration backup of {conn_dict['database_name']} ({conn_dict['engine']})...")
            bpath, bsha = _create_backup(conn_dict, broot / conn_dict["id"])
            backup_path, backup_sha = str(bpath), bsha
            log(f"Backup verified (sha256: {bsha[:16]}...)")
        else:
            log("Proceeding without automatic recovery (backup/restore privileges not verified)")

        for item in pending:
            log(f"Applying migration {item['id']}...")
            _apply_one(conn_dict, item)
            applied_ids.append(item["id"])
        log(f"Successfully applied {len(applied_ids)} migration(s)")

        finished = time.time()
        with connection_fn() as db:
            db.execute(
                """INSERT INTO remote_migration_history(
                       id,connection_id,connection_name,project_id,project_name,engine,plan_id,
                       applied_ids_json,backup_path,backup_sha256,auto_recovery_enabled,recovered,
                       status,logs_json,error_summary,actor,started_at,finished_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,0,'succeeded',?,NULL,?,?,?)""",
                (hist_id, conn_dict["id"], conn_dict["name"], str(project["id"]), project["name"],
                 conn_dict["engine"], plan_id, json.dumps(applied_ids), backup_path, backup_sha,
                 int(auto_rec), json.dumps(logs), actor, started, finished),
            )
            db.execute("DELETE FROM remote_migration_plans WHERE id=?", (plan_id,))
        return {
            "historyId": hist_id,
            "applied": applied_ids,
            "backupSha256": backup_sha,
            "autoRecoveryEnabled": auto_rec,
            "status": "succeeded",
            "message": f"Applied {len(applied_ids)} migration(s) to '{conn_dict['name']}'",
        }
    except core.CoreError as exc:
        log(f"[ERROR] Migration failed: {exc}")
        if auto_rec and backup_path and backup_sha:
            try:
                log("Initiating automatic recovery from verified pre-migration backup...")
                _restore_backup(conn_dict, backup_path, backup_sha)
                recovered = True
                log("Automatic recovery completed successfully")
            except core.CoreError as rec_exc:
                log(f"[ERROR] Automatic recovery failed: {rec_exc}")
        finished = time.time()
        with connection_fn() as db:
            db.execute(
                """INSERT INTO remote_migration_history(
                       id,connection_id,connection_name,project_id,project_name,engine,plan_id,
                       applied_ids_json,backup_path,backup_sha256,auto_recovery_enabled,recovered,
                       status,logs_json,error_summary,actor,started_at,finished_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (hist_id, conn_dict["id"], conn_dict["name"], str(project["id"]), project["name"],
                 conn_dict["engine"], plan_id, json.dumps(applied_ids), backup_path, backup_sha,
                 int(auto_rec), int(recovered), "rolled_back" if recovered else "failed",
                 json.dumps(logs), str(exc)[:300], actor, started, finished),
            )
        raise


def list_history(db, project_id):
    rows = db.execute("SELECT * FROM remote_migration_history WHERE project_id=? ORDER BY started_at DESC LIMIT 50", (str(project_id),)).fetchall()
    return [
        {
            "id": r["id"],
            "connectionId": r["connection_id"],
            "connectionName": r["connection_name"],
            "projectId": r["project_id"],
            "projectName": r["project_name"],
            "engine": r["engine"],
            "planId": r["plan_id"],
            "appliedIds": json.loads(r["applied_ids_json"] or "[]"),
            "backupSha256": r["backup_sha256"] or "",
            "autoRecoveryEnabled": bool(r["auto_recovery_enabled"]),
            "recovered": bool(r["recovered"]),
            "status": r["status"],
            "logs": json.loads(r["logs_json"] or "[]"),
            "errorSummary": r["error_summary"],
            "actor": r["actor"],
            "startedAt": _iso(r["started_at"]),
            "finishedAt": _iso(r["finished_at"]),
        }
        for r in rows
    ]
