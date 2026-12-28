"""Phase 5 — Project Export & Import (Portable Server Migration Bundles).

Exports a project into a verified ``.tar.gz`` bundle containing source code,
Docker configuration, Deployment Profiles, environment variable templates,
migration manifests, optional database backups, and per-file SHA-256 checksums.

Sensitive credentials (SSH private keys, real passwords, secret environment
variable values, database credentials, webhook secrets) are strictly excluded
by default.
"""
import gzip
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from . import core, deployment_profiles, git_deploy, mongo_console, mysql_console

EXPORT_ROOT = Path("/var/lib/gyulab/management/exports")
EXPORT_ID_RE = re.compile(r"^exp_[a-f0-9]{16}$")
EXCLUDED_SECRETS = [
    "ssh_private_keys",
    "passwords",
    "secret_env_values",
    "database_credentials",
    "webhook_secrets",
]
SENSITIVE_FILENAMES = {".env", "id_rsa", "id_ed25519", "id_ecdsa", "known_hosts"}
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".ppk")
MAX_IMPORT_BYTES = 500 * 1024 * 1024


def _fail(message, status=422):
    raise core.CoreError(message, status)


def _iso(ts):
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat() if ts else None


def initialize(connection_fn):
    with connection_fn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS project_exports(
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            project_name TEXT NOT NULL,
            archive_path TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            include_db_backup INTEGER NOT NULL DEFAULT 0,
            manifest_json TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_project_exports_proj ON project_exports(project_id, created_at DESC);
        """)


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_sensitive_file(rel_path):
    name = rel_path.name.lower()
    if name in SENSITIVE_FILENAMES or name.startswith(".env."):
        return True
    if any(name.endswith(sfx) for sfx in SENSITIVE_SUFFIXES):
        return True
    return False


def _add_bytes(tar, arcname, data, checksums):
    info = tarfile.TarInfo(name=arcname)
    info.size = len(data)
    info.mtime = int(time.time())
    info.mode = 0o644
    tar.addfile(info, io.BytesIO(data))
    checksums[arcname] = _sha256_bytes(data)


def list_exports(db, project_id=None):
    if project_id:
        rows = db.execute(
            "SELECT * FROM project_exports WHERE project_id=? OR project_id='uploaded' ORDER BY created_at DESC LIMIT 40",
            (str(project_id),),
        ).fetchall()
    else:
        rows = db.execute("SELECT * FROM project_exports ORDER BY created_at DESC LIMIT 50").fetchall()
    return [
        {
            "id": r["id"],
            "projectId": r["project_id"],
            "projectName": r["project_name"],
            "sha256": r["sha256"],
            "sizeBytes": int(r["size_bytes"]),
            "includeDbBackup": bool(r["include_db_backup"]),
            "manifest": json.loads(r["manifest_json"] or "{}"),
            "createdBy": r["created_by"],
            "createdAt": _iso(r["created_at"]),
            "available": Path(r["archive_path"]).is_file(),
        }
        for r in rows
    ]


def export_project(connection_fn, actor, project, include_db_backup=False, export_root=None):
    """Build a sanitized, integrity-verified export bundle for ``project``."""
    if type(include_db_backup) is not bool:
        _fail("Invalid includeDbBackup option")
    src_dir = Path(project["path"])
    if not src_dir.is_dir():
        _fail("Project source directory not found", 409)

    root = Path(export_root) if export_root else EXPORT_ROOT
    root.mkdir(mode=0o700, parents=True, exist_ok=True)

    exp_id = "exp_" + secrets.token_hex(8)
    now = time.time()
    archive_path = root / f"{project['name']}-{exp_id}.tar.gz"
    checksums = {}
    included_dbs = []

    with connection_fn() as db:
        meta_row = db.execute("SELECT data FROM project_metadata WHERE project_id=?", (str(project["id"]),)).fetchone()
        meta = json.loads(meta_row["data"]) if meta_row else {}
        profile_rows = db.execute("SELECT * FROM deployment_profiles WHERE project_id=? ORDER BY is_default DESC, created_at", (str(project["id"]),)).fetchall()
        profiles_payload = []
        env_template = {}
        for pr in profile_rows:
            profiles_payload.append({
                "name": pr["name"],
                "description": pr["description"],
                "targetType": pr["target_type"],
                "environment": pr["environment"],
                "repoUrl": pr["repo_url"],
                "branch": pr["branch"],
                "appPath": pr["app_path"],
                "runtime": pr["runtime"],
                "deployDir": pr["deploy_dir"],
                "database": deployment_profiles._load_db(pr["db_config"]),
                "domain": pr["domain"],
                "accessMode": pr["access_mode"],
                "requiresApproval": bool(pr["requires_approval"]),
                "isDefault": bool(pr["is_default"]),
            })
            vars_for_profile = []
            for ev in deployment_profiles._env_rows(db, pr["id"]):
                vars_for_profile.append({
                    "key": ev["key"],
                    "secret": bool(ev["is_secret"]),
                    # Never export real secret values — emit placeholder template only
                    "value": "" if ev["is_secret"] else git_deploy.decrypt_secret(ev["value_enc"]),
                })
            env_template[pr["name"]] = vars_for_profile

    with tarfile.open(archive_path, "w:gz") as tar:
        # 1. Project source + Docker config + migration files (sanitized)
        for item in sorted(src_dir.rglob("*")):
            rel = item.relative_to(src_dir)
            if any(part in (".git", "__pycache__", "node_modules", ".venv") for part in rel.parts):
                continue
            if item.is_symlink() or not item.is_file():
                continue
            if _is_sensitive_file(rel):
                continue
            arcname = "source/" + rel.as_posix()
            data = item.read_bytes()
            _add_bytes(tar, arcname, data, checksums)

        # 2. Deployment profiles (portable, no credentials/target_ref)
        _add_bytes(tar, "profiles.json", json.dumps(profiles_payload, indent=2, sort_keys=True).encode("utf-8"), checksums)

        # 3. Environment variable template (secret values blanked)
        _add_bytes(tar, "env-template.json", json.dumps(env_template, indent=2, sort_keys=True).encode("utf-8"), checksums)

        # 4. Optional DB backups (verified archives only, no credentials)
        if include_db_backup:
            for b in core.backups():
                if b["targetType"] == "database" and b["projectName"] == project["name"] and b["verified"]:
                    # Include at most the latest verified backup per engine
                    if b["engine"] in {d["engine"] for d in included_dbs}:
                        continue
                    rows = core.registry(
                        "SELECT b.backup_path, d.database_name FROM database_backups b LEFT JOIN databases d ON d.id=b.database_id WHERE b.id=?",
                        (b["id"],),
                    )
                    if rows:
                        bdir = Path(rows[0]["backup_path"])
                        orig_db = rows[0].get("database_name") or ""
                        for candidate in sorted(bdir.glob("*.tar.gz")) + sorted(bdir.glob("*.sql*")) + sorted(bdir.glob("*.dump")) + sorted(bdir.glob("*.archive*")):
                            if candidate.is_file() and not candidate.is_symlink():
                                arcname = f"db-backups/{b['engine']}/{candidate.name}"
                                _add_bytes(tar, arcname, candidate.read_bytes(), checksums)
                                included_dbs.append({
                                    "engine": b["engine"],
                                    "backupId": b["id"],
                                    "file": arcname,
                                    "originalDatabaseName": orig_db,
                                })
                                break

        # 5. Manifest & integrity file
        manifest = {
            "schemaVersion": "1.0",
            "exportId": exp_id,
            "projectName": project["name"],
            "framework": meta.get("framework", "FastAPI"),
            "runtime": meta.get("runtime", "Python"),
            "exportedBy": actor,
            "exportedAt": _iso(now),
            "includeDbBackup": include_db_backup,
            "includedDatabases": included_dbs,
            "excludedSecrets": EXCLUDED_SECRETS,
            "profileCount": len(profiles_payload),
            "fileCount": len(checksums),
            "files": checksums,
        }
        manifest_bytes = json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8")
        info = tarfile.TarInfo(name="manifest.json")
        info.size = len(manifest_bytes)
        info.mtime = int(now)
        info.mode = 0o644
        tar.addfile(info, io.BytesIO(manifest_bytes))

    bundle_sha = _sha256_file(archive_path)
    size_bytes = archive_path.stat().st_size
    (archive_path.with_suffix(".sha256")).write_text(f"{bundle_sha}  {archive_path.name}\n", encoding="utf-8")

    with connection_fn() as db:
        db.execute(
            """INSERT INTO project_exports(
                   id,project_id,project_name,archive_path,sha256,size_bytes,
                   include_db_backup,manifest_json,created_by,created_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (exp_id, str(project["id"]), project["name"], str(archive_path), bundle_sha,
             size_bytes, int(include_db_backup), json.dumps(manifest), actor, now),
        )
    return {
        "id": exp_id,
        "projectName": project["name"],
        "sha256": bundle_sha,
        "sizeBytes": size_bytes,
        "includeDbBackup": include_db_backup,
        "manifest": manifest,
        "message": f"Exported '{project['name']}' ({len(checksums)} files, sha256:{bundle_sha[:12]})",
    }


def verify_bundle(archive_path):
    """Validate bundle structure, path safety, and per-file SHA-256 integrity."""
    path = Path(archive_path)
    if not path.is_file() or path.is_symlink():
        _fail("Export archive not found", 404)
    if path.stat().st_size > MAX_IMPORT_BYTES:
        _fail("Export archive exceeds maximum allowed size (500 MiB)", 422)

    contents = {}
    with tarfile.open(path, "r:gz") as tar:
        for member in tar:
            rel = Path(member.name)
            if rel.is_absolute() or ".." in rel.parts or member.issym() or member.islnk():
                _fail(f"Unsafe entry in export archive: {member.name}")
            if not member.isfile():
                continue
            with tar.extractfile(member) as fh:
                contents[member.name] = fh.read()

    if "manifest.json" not in contents:
        _fail("Export archive is missing manifest.json")
    try:
        manifest = json.loads(contents["manifest.json"].decode("utf-8"))
    except ValueError:
        _fail("Export manifest.json is corrupted")

    expected_files = manifest.get("files")
    if not isinstance(expected_files, dict):
        _fail("Export manifest is missing file integrity map")
    for fname, expected_sha in expected_files.items():
        if fname not in contents:
            _fail(f"Export integrity failed: missing file '{fname}'", 409)
        actual = _sha256_bytes(contents[fname])
        if actual != expected_sha:
            _fail(f"Export integrity failed: SHA-256 mismatch on '{fname}'", 409)

    profiles = json.loads(contents.get("profiles.json", b"[]").decode("utf-8"))
    env_template = json.loads(contents.get("env-template.json", b"{}").decode("utf-8"))
    return manifest, profiles, env_template, contents


def inspect_export(db, export_id):
    if not isinstance(export_id, str) or not EXPORT_ID_RE.fullmatch(export_id):
        _fail("Invalid export identifier")
    row = db.execute("SELECT * FROM project_exports WHERE id=?", (export_id,)).fetchone()
    if not row:
        _fail("Export bundle not found", 404)
    manifest, profiles, env_template, _ = verify_bundle(row["archive_path"])
    return {
        "id": row["id"],
        "sha256": row["sha256"],
        "verified": True,
        "manifest": manifest,
        "profiles": profiles,
        "envTemplate": env_template,
    }


def stream_download(db, export_id, out_stream):
    """Verify export archive SHA-256 and stream header + raw bytes to ``out_stream``."""
    if not isinstance(export_id, str) or not EXPORT_ID_RE.fullmatch(export_id):
        _fail("Invalid export identifier")
    row = db.execute("SELECT * FROM project_exports WHERE id=?", (export_id,)).fetchone()
    if not row:
        _fail("Export bundle not found", 404)
    archive = Path(row["archive_path"])
    if not archive.is_file() or archive.is_symlink():
        _fail("Export archive file is no longer available", 404)
    actual_sha = _sha256_file(archive)
    if actual_sha != row["sha256"]:
        _fail("Export archive integrity check failed before download", 409)
    safe_name = f"{re.sub(r'[^a-zA-Z0-9._-]', '-', row['project_name'])}-{row['id']}.tar.gz"
    out_stream.write(json.dumps({"data": {"filename": safe_name, "sizeBytes": archive.stat().st_size, "sha256": actual_sha}}).encode() + b"\n")
    out_stream.flush()
    with archive.open("rb") as fh:
        shutil.copyfileobj(fh, out_stream, length=65536)
    out_stream.flush()


def register_uploaded_bundle(connection_fn, actor, temp_archive_path, export_root=None):
    """Verify an externally uploaded export ``.tar.gz`` and register it for import."""
    src = Path(temp_archive_path)
    manifest, profiles, env_template, _ = verify_bundle(src)
    proj_name = str(manifest.get("projectName") or "imported").strip().lower()
    proj_name = re.sub(r"[^a-z0-9-]", "-", proj_name)[:32].strip("-") or "imported"

    root = Path(export_root) if export_root else EXPORT_ROOT
    root.mkdir(mode=0o700, parents=True, exist_ok=True)

    exp_id = "exp_" + secrets.token_hex(8)
    now = time.time()
    dest = root / f"{proj_name}-{exp_id}.tar.gz"
    shutil.move(str(src), str(dest))
    os.chmod(dest, 0o600)
    bundle_sha = _sha256_file(dest)
    size_bytes = dest.stat().st_size
    (dest.with_suffix(".sha256")).write_text(f"{bundle_sha}  {dest.name}\n", encoding="utf-8")

    include_db = bool(manifest.get("includedDatabases"))
    with connection_fn() as db:
        db.execute(
            """INSERT INTO project_exports(
                   id,project_id,project_name,archive_path,sha256,size_bytes,
                   include_db_backup,manifest_json,created_by,created_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (exp_id, "uploaded", proj_name, str(dest), bundle_sha,
             size_bytes, int(include_db), json.dumps(manifest), actor, now),
        )
    return {
        "id": exp_id,
        "projectId": "uploaded",
        "projectName": proj_name,
        "sha256": bundle_sha,
        "sizeBytes": size_bytes,
        "includeDbBackup": include_db,
        "manifest": manifest,
        "profiles": profiles,
        "envTemplate": env_template,
        "createdBy": actor,
        "createdAt": _iso(now),
        "available": True,
        "message": f"Uploaded and verified export bundle for '{proj_name}' (sha256:{bundle_sha[:12]})",
    }


def restore_db_backup(engine, target_db_name, target_username, backup_filename, raw_bytes, original_db_name=""):
    """Restore an exported database backup into a newly provisioned GyuLab managed database."""
    if engine not in core.ENGINE_VERSIONS:
        _fail(f"Unsupported database engine for restore: {engine}")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,63}", target_db_name):
        _fail("Invalid target database identifier")

    if engine == "postgres":
        res = subprocess.run(
            [
                "docker", "exec", "-i", "postgres",
                "sh", "-c",
                'PGPASSWORD="$POSTGRES_PASSWORD" exec pg_restore -h 127.0.0.1 -U "$POSTGRES_USER" '
                '--dbname="$1" --no-owner --no-acl --exit-on-error --single-transaction',
                "sh", target_db_name,
            ],
            input=raw_bytes,
            capture_output=True,
            timeout=300,
        )
        if res.returncode != 0:
            _fail(f"PostgreSQL backup restore failed: {core.redact(res.stderr.decode(errors='replace'))[:200]}", 409)
        if target_username and re.fullmatch(r"[A-Za-z0-9_]{1,63}", target_username):
            grant_sql = (
                f'GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO "{target_username}";\n'
                f'GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO "{target_username}";\n'
            )
            subprocess.run(
                [
                    "docker", "exec", "-i", "postgres",
                    "sh", "-c",
                    'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -X -qAt -h 127.0.0.1 -U "$POSTGRES_USER" -d "$1" -v ON_ERROR_STOP=1',
                    "sh", target_db_name,
                ],
                input=grant_sql.encode("utf-8"),
                capture_output=True,
                timeout=60,
            )
    elif engine == "mysql":
        sql_bytes = gzip.decompress(raw_bytes) if backup_filename.endswith(".gz") else raw_bytes
        res = subprocess.run(
            [
                "docker", "exec", "-i", "mysql",
                "sh", "-c",
                'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -u root --database="$1"',
                "sh", target_db_name,
            ],
            input=sql_bytes,
            capture_output=True,
            timeout=300,
        )
        if res.returncode != 0:
            _fail(f"MySQL backup restore failed: {core.redact(res.stderr.decode(errors='replace'))[:200]}", 409)
    else:
        if original_db_name and re.fullmatch(r"[A-Za-z0-9_]{1,63}", original_db_name):
            cmd = [
                "docker", "exec", "-i", "mongodb",
                "sh", "-c",
                'exec mongorestore --host=127.0.0.1 '
                '--username="$MONGO_INITDB_ROOT_USERNAME" --password="$MONGO_INITDB_ROOT_PASSWORD" '
                '--authenticationDatabase=admin --archive --gzip --stopOnError '
                '--nsInclude="$1.*" --nsFrom="$1.*" --nsTo="$2.*"',
                "sh", original_db_name, target_db_name,
            ]
        else:
            cmd = [
                "docker", "exec", "-i", "mongodb",
                "sh", "-c",
                'exec mongorestore --host=127.0.0.1 '
                '--username="$MONGO_INITDB_ROOT_USERNAME" --password="$MONGO_INITDB_ROOT_PASSWORD" '
                '--authenticationDatabase=admin --archive --gzip --stopOnError --nsTo="$1.*"',
                "sh", target_db_name,
            ]
        res = subprocess.run(cmd, input=raw_bytes, capture_output=True, timeout=300)
        if res.returncode != 0:
            _fail(f"MongoDB backup restore failed: {core.redact(res.stderr.decode(errors='replace'))[:200]}", 409)


def import_project(connection_fn, actor, export_id, params):
    """Restore a project from a verified export bundle into a new GyuLab project."""
    if not isinstance(params, dict):
        _fail("Invalid import parameters")
    target_name = core.valid_project(params.get("targetProjectName"))
    if core.registry("SELECT id FROM projects WHERE name=?", (target_name,)):
        _fail(f"Project '{target_name}' already exists", 409)

    with connection_fn() as db:
        if not isinstance(export_id, str) or not EXPORT_ID_RE.fullmatch(export_id):
            _fail("Invalid export identifier")
        row = db.execute("SELECT * FROM project_exports WHERE id=?", (export_id,)).fetchone()
        if not row:
            _fail("Export bundle not found", 404)
        archive_path = row["archive_path"]

    manifest, profiles, env_template, contents = verify_bundle(archive_path)
    db_engines = params.get("databaseEngines") or []
    if not isinstance(db_engines, list) or any(e not in core.ENGINE_VERSIONS for e in db_engines):
        _fail("Invalid databaseEngines selection")
    env_overrides = params.get("envVars") or {}
    if not isinstance(env_overrides, dict):
        _fail("Invalid envVars map")
    create_profiles = params.get("createProfiles", True)
    restore_db_flag = bool(params.get("restoreDbBackup", True))

    # 1. Provision target project & restore sanitized source files
    core.cli("create", target_name)
    new_proj = core.project_row(target_name)
    proj_dir = Path(new_proj["path"])
    for fname, raw in contents.items():
        if not fname.startswith("source/"):
            continue
        rel = Path(fname.removeprefix("source/"))
        if rel.name in ("compose.yaml", "compose.yml", ".env") or rel.name.startswith(".env."):
            continue
        dest = (proj_dir / rel).resolve()
        if proj_dir.resolve() not in (dest, *dest.parents):
            _fail("Import path escaped project directory")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)

    # 2. Rebuild runtime container with restored source & Dockerfile
    core.cli("redeploy", target_name, confirmation=target_name)

    # 3. Provision & attach requested databases (+ optional backup restore from bundle)
    included_by_engine = {
        entry["engine"]: entry
        for entry in (manifest.get("includedDatabases") or [])
        if isinstance(entry, dict) and entry.get("engine") in core.ENGINE_VERSIONS and entry.get("file") in contents
    }
    restored_db_backups = []
    for engine in db_engines:
        core.cli("db", "create", target_name, engine)
        core.cli("db", "attach", target_name, engine)
        if engine == "mongodb":
            mongo_console.sync()
        elif engine == "mysql":
            mysql_console.sync()
        if restore_db_flag and engine in included_by_engine:
            entry = included_by_engine[engine]
            db_rows = core.registry(
                "SELECT database_name, username FROM databases WHERE project_id=? AND engine=? AND status='active'",
                (new_proj["id"], engine),
            )
            if db_rows:
                restore_db_backup(
                    engine,
                    db_rows[0]["database_name"],
                    db_rows[0].get("username") or "",
                    Path(entry["file"]).name,
                    contents[entry["file"]],
                    original_db_name=entry.get("originalDatabaseName") or "",
                )
                restored_db_backups.append(engine)

    # 4. Recreate metadata, default profile, portable profiles & env vars
    meta_obj = {
        "description": f"Imported from {manifest.get('projectName', 'export')} ({export_id})",
        "framework": manifest.get("framework", "FastAPI"),
        "runtime": manifest.get("runtime", "Python"),
    }
    created_profile_names = []
    with connection_fn() as db:
        db.execute("INSERT OR REPLACE INTO project_metadata VALUES (?,?)", (str(new_proj["id"]), json.dumps(meta_obj)))
        live = deployment_profiles.live_state({"status": "running", "domain": new_proj["domain"], "databases": [{"engine": e, "status": "active"} for e in db_engines]})
        default_prof = deployment_profiles.ensure_default(db, new_proj, live)
        created_by_name = {default_prof["name"]: default_prof["id"]}
        if create_profiles:
            for p in profiles:
                if p.get("isDefault"):
                    continue
                try:
                    created = deployment_profiles.create_profile(
                        db, actor, new_proj, live,
                        {
                            "name": p["name"],
                            "description": p.get("description", ""),
                            "targetType": p["targetType"],
                            "environment": p.get("environment", "development"),
                            "repoUrl": p.get("repoUrl", ""),
                            "branch": p.get("branch", "main"),
                            "appPath": p.get("appPath", "."),
                            "runtime": p.get("runtime", "docker"),
                            "deployDir": p.get("deployDir", ""),
                            "database": p.get("database", {"mode": "none", "engines": [], "host": "", "port": None, "name": ""}),
                            "domain": "",  # avoid domain collision on target server
                            "accessMode": p.get("accessMode", "private"),
                            "requiresApproval": bool(p.get("requiresApproval", False)),
                        },
                    )
                    created_profile_names.append(created["name"])
                    created_by_name[created["name"]] = created["id"]
                except core.CoreError:
                    continue
        # Restore non-secret env template defaults first, then apply user-supplied envOverrides
        for pname, vars_list in (env_template or {}).items():
            pid = created_by_name.get(pname) or default_prof["id"]
            if not isinstance(vars_list, list):
                continue
            for item in vars_list:
                if isinstance(item, dict) and not item.get("secret") and item.get("value"):
                    try:
                        deployment_profiles.set_env_var(db, new_proj, live, pid, item["key"], str(item["value"]), False)
                    except core.CoreError:
                        pass
        for key, spec in env_overrides.items():
            if not isinstance(spec, dict) or "value" not in spec or spec["value"] == "":
                continue
            target_pid = created_by_name.get(spec.get("profileName", "")) or default_prof["id"]
            deployment_profiles.set_env_var(db, new_proj, live, target_pid, key, str(spec["value"]), bool(spec.get("secret", True)))

    core.clear_cache()
    return {
        "projectName": target_name,
        "projectId": str(new_proj["id"]),
        "restoredProfiles": created_profile_names,
        "restoredDatabases": db_engines,
        "restoredDatabaseBackups": restored_db_backups,
        "message": (
            f"Imported '{manifest.get('projectName')}' into '{target_name}' with verified integrity"
            + (f" (restored DB backups: {', '.join(restored_db_backups)})" if restored_db_backups else "")
        ),
    }
