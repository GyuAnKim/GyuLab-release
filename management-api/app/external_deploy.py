"""Phase 3 — External Deployment Engine (Personal Cloud & School Server).

Provides secure SSH / SFTP remote server registration, strict SSH host key
verification, environment capability probing, SHA-256 transfer integrity
verification, Docker-based deployment & lifecycle control for Personal Cloud,
and SFTP / static / permitted-runtime deployment with backup & recovery for
School Servers.
"""
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import core, deployment_profiles, git_deploy

SERVER_TYPES = ("personal_cloud", "school_server")
PROTOCOLS = ("ssh", "sftp")
AUTH_MODES = ("key", "password")
HTTPS_MODES = ("none", "caddy", "nginx_certbot", "reverse_proxy")
SCHOOL_RUN_MODES = ("static", "process")
REMOTE_ACTIONS = ("start", "stop", "restart")

SERVER_ID_RE = re.compile(r"^srv_[a-f0-9]{16}$")
RELEASE_ID_RE = re.compile(r"^rel_[a-f0-9]{16}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,47}$")
HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
USER_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
HOST_KEY_LINE_RE = re.compile(r"^[^\r\n]{10,4096}$")
SAFE_CMD_RE = re.compile(r"^[A-Za-z0-9_./:=,@%+\- ]{1,200}$")
MAX_SERVERS = 25
SFTP_SNAPSHOT_ROOT = Path("/var/lib/gyulab/management/sftp-releases")

SERVER_FIELDS = {
    "name", "serverType", "host", "port", "username", "protocol", "authMode",
    "privateKey", "password", "knownHostsLine", "baseDir", "settings",
}


def _fail(message, status=422):
    raise core.CoreError(message, status)


def _iso(ts):
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat() if ts else None


def initialize(connection_fn):
    with connection_fn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS external_servers(
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            server_type TEXT NOT NULL,
            host TEXT NOT NULL,
            port INTEGER NOT NULL DEFAULT 22,
            username TEXT NOT NULL,
            protocol TEXT NOT NULL DEFAULT 'ssh',
            auth_mode TEXT NOT NULL DEFAULT 'key',
            private_key_enc TEXT NOT NULL DEFAULT '',
            password_enc TEXT NOT NULL DEFAULT '',
            host_key_fingerprint TEXT NOT NULL DEFAULT '',
            known_hosts_line TEXT NOT NULL DEFAULT '',
            base_dir TEXT NOT NULL DEFAULT '',
            capabilities_json TEXT NOT NULL DEFAULT '{}',
            settings_json TEXT NOT NULL DEFAULT '{}',
            last_checked_at REAL,
            last_check_ok INTEGER,
            last_check_error TEXT,
            created_by TEXT NOT NULL DEFAULT 'system',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS external_releases(
            id TEXT PRIMARY KEY,
            deployment_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            project_name TEXT NOT NULL,
            profile_id TEXT NOT NULL,
            profile_name TEXT NOT NULL,
            server_id TEXT NOT NULL,
            server_name TEXT NOT NULL,
            server_type TEXT NOT NULL,
            version TEXT NOT NULL,
            commit_sha TEXT NOT NULL DEFAULT '',
            branch TEXT NOT NULL DEFAULT '',
            archive_sha256 TEXT NOT NULL DEFAULT '',
            remote_release_path TEXT NOT NULL DEFAULT '',
            remote_backup_path TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ext_releases_profile ON external_releases(profile_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_ext_releases_project ON external_releases(project_id, created_at DESC);
        """)
        # Extend unified deployments table for Phase 3 + Phase 4
        dep_cols = {r[1] for r in db.execute("PRAGMA table_info(deployments)")}
        if dep_cols:
            for col, ddl in (
                ("profile_id", "TEXT NOT NULL DEFAULT ''"),
                ("profile_name", "TEXT NOT NULL DEFAULT ''"),
                ("target_type", "TEXT NOT NULL DEFAULT 'gyulab_private'"),
                ("target_name", "TEXT NOT NULL DEFAULT ''"),
                ("artifact_sha256", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col not in dep_cols:
                    db.execute(f"ALTER TABLE deployments ADD COLUMN {col} {ddl}")


# --------------------------------------------------------------------------- validation & view

def _text(value, label, limit, allow_empty=True):
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 or ord(c) == 127 for c in value):
        _fail(f"Invalid {label}")
    value = value.strip()
    if not value and not allow_empty:
        _fail(f"{label[0].upper() + label[1:]} is required")
    return value


def _validate_host_key_line(line):
    if not line:
        return "", ""
    if not isinstance(line, str) or "\n" in line.strip() or not HOST_KEY_LINE_RE.fullmatch(line.strip()):
        _fail("Invalid SSH known_hosts entry")
    clean = line.strip()
    parts = clean.split()
    if len(parts) < 3 or parts[1] not in (
        "ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
    ):
        _fail("Unsupported SSH host key format")
    fp = _fingerprint_from_known_hosts(clean)
    return clean, fp


def _fingerprint_from_known_hosts(line):
    try:
        res = subprocess.run(["ssh-keygen", "-lf", "-"], input=line + "\n", text=True, capture_output=True, timeout=5)
        if res.returncode == 0:
            tokens = res.stdout.strip().split()
            if len(tokens) >= 2:
                return tokens[1]
    except (OSError, subprocess.SubprocessError):
        pass
    return "SHA256:" + hashlib.sha256(line.encode("utf-8")).hexdigest()[:32]


def _validate_settings(server_type, raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        _fail("Invalid server settings")
    allowed = {"domain", "httpsMode", "appPort", "dockerNetwork", "startCommand", "runMode"}
    if set(raw) - allowed:
        _fail("Unexpected server setting fields")
    out = {}
    if "domain" in raw and raw["domain"]:
        dom = _text(raw["domain"], "domain", 253).lower()
        if not DOMAIN_RE.fullmatch(dom):
            _fail("Invalid external domain name")
        out["domain"] = dom
    if "httpsMode" in raw and raw["httpsMode"]:
        if raw["httpsMode"] not in HTTPS_MODES:
            _fail("Unsupported HTTPS mode")
        out["httpsMode"] = raw["httpsMode"]
    if "appPort" in raw and raw["appPort"] not in (None, ""):
        port = raw["appPort"]
        if type(port) is not int or not 1 <= port <= 65535:
            _fail("Invalid remote application port")
        out["appPort"] = port
    if "dockerNetwork" in raw and raw["dockerNetwork"]:
        net = _text(raw["dockerNetwork"], "docker network", 64)
        if not re.fullmatch(r"[A-Za-z0-9._-]+", net):
            _fail("Invalid docker network name")
        out["dockerNetwork"] = net
    if server_type == "school_server":
        if "runMode" in raw and raw["runMode"]:
            if raw["runMode"] not in SCHOOL_RUN_MODES:
                _fail("Unsupported school server run mode")
            out["runMode"] = raw["runMode"]
        if "startCommand" in raw and raw["startCommand"]:
            cmd = _text(raw["startCommand"], "start command", 200)
            if not SAFE_CMD_RE.fullmatch(cmd) or any(ch in cmd for ch in (";", "|", "&", "`", "$", ">", "<")):
                _fail("Start command contains disallowed shell characters")
            out["startCommand"] = cmd
    return out


def _server_row(db, server_id):
    if not isinstance(server_id, str) or not SERVER_ID_RE.fullmatch(server_id):
        _fail("Invalid external server identifier")
    row = db.execute("SELECT * FROM external_servers WHERE id=?", (server_id,)).fetchone()
    if not row:
        _fail("External server not found", 404)
    return row


def _server_view(row):
    caps = json.loads(row["capabilities_json"] or "{}")
    settings = json.loads(row["settings_json"] or "{}")
    return {
        "id": row["id"],
        "name": row["name"],
        "serverType": row["server_type"],
        "host": row["host"],
        "port": int(row["port"]),
        "username": row["username"],
        "protocol": row["protocol"],
        "authMode": row["auth_mode"],
        "hasPrivateKey": bool(row["private_key_enc"]),
        "hasPassword": bool(row["password_enc"]),
        "hostKeyVerified": bool(row["known_hosts_line"]),
        "hostKeyFingerprint": row["host_key_fingerprint"] or "",
        "baseDir": row["base_dir"],
        "capabilities": caps,
        "settings": settings,
        "connectionStatus": "connected" if row["last_check_ok"] == 1 else "error" if row["last_check_ok"] == 0 else "untested",
        "lastCheckedAt": _iso(row["last_checked_at"]),
        "lastCheckError": row["last_check_error"],
        "createdBy": row["created_by"],
        "createdAt": _iso(row["created_at"]),
        "updatedAt": _iso(row["updated_at"]),
    }


def _release_view(row):
    return {
        "id": row["id"],
        "deploymentId": row["deployment_id"],
        "projectId": row["project_id"],
        "projectName": row["project_name"],
        "profileId": row["profile_id"],
        "profileName": row["profile_name"],
        "serverId": row["server_id"],
        "serverName": row["server_name"],
        "serverType": row["server_type"],
        "version": row["version"],
        "commitSha": (row["commit_sha"] or "")[:7],
        "fullCommitSha": row["commit_sha"] or "",
        "branch": row["branch"] or "",
        "archiveSha256": row["archive_sha256"] or "",
        "remoteReleasePath": row["remote_release_path"] or "",
        "remoteBackupPath": row["remote_backup_path"] or "",
        "status": row["status"],
        "createdBy": row["created_by"],
        "createdAt": _iso(row["created_at"]),
    }


# --------------------------------------------------------------------------- server CRUD & host-key scan

def scan_host_key(host, port=22):
    host = _text(host, "host", 253, allow_empty=False)
    if not HOST_RE.fullmatch(host):
        _fail("Invalid hostname or IP address")
    if type(port) is not int or not 1 <= port <= 65535:
        _fail("Invalid SSH port")
    try:
        res = subprocess.run(
            ["ssh-keyscan", "-T", "8", "-p", str(port), "-t", "ed25519,ecdsa,rsa", host],
            text=True, capture_output=True, timeout=12,
        )
    except (OSError, subprocess.TimeoutExpired):
        _fail("Unable to reach SSH server to scan host key", 504)
    lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        _fail("No SSH host key returned by server", 409)
    # Prefer ed25519
    chosen = next((ln for ln in lines if " ssh-ed25519 " in ln), lines[0])
    fp = _fingerprint_from_known_hosts(chosen)
    return {"host": host, "port": port, "knownHostsLine": chosen, "fingerprint": fp}


def list_servers(db):
    rows = db.execute("SELECT * FROM external_servers ORDER BY server_type, name").fetchall()
    return [_server_view(r) for r in rows]


def create_server(db, actor, params):
    if not isinstance(params, dict) or set(params) - SERVER_FIELDS:
        _fail("Unexpected external server fields")
    if db.execute("SELECT count(*) FROM external_servers").fetchone()[0] >= MAX_SERVERS:
        _fail(f"Maximum of {MAX_SERVERS} external servers reached", 409)
    name = _text(params.get("name"), "server name", 48, allow_empty=False)
    if not NAME_RE.fullmatch(name):
        _fail("Server name may use letters, numbers, spaces, '.', '_' and '-'")
    if db.execute("SELECT 1 FROM external_servers WHERE lower(name)=lower(?)", (name,)).fetchone():
        _fail("A server with this name already exists", 409)
    server_type = params.get("serverType")
    if server_type not in SERVER_TYPES:
        _fail("Select personal_cloud or school_server")
    host = _text(params.get("host"), "host", 253, allow_empty=False)
    if not HOST_RE.fullmatch(host):
        _fail("Invalid host")
    port = params.get("port", 22)
    if type(port) is not int or not 1 <= port <= 65535:
        _fail("Invalid port")
    username = _text(params.get("username"), "username", 64, allow_empty=False)
    if not USER_RE.fullmatch(username):
        _fail("Invalid SSH username")
    protocol = params.get("protocol", "ssh")
    if protocol not in PROTOCOLS or (server_type == "personal_cloud" and protocol != "ssh"):
        _fail("Personal Cloud requires SSH; School Server supports SSH or SFTP")
    auth_mode = params.get("authMode", "key")
    if auth_mode not in AUTH_MODES:
        _fail("Select key or password authentication")

    priv_key = params.get("privateKey") or ""
    password = params.get("password") or ""
    if auth_mode == "key":
        if not isinstance(priv_key, str) or "PRIVATE KEY" not in priv_key or len(priv_key) > 16384:
            _fail("Provide a valid PEM/OpenSSH private key")
        priv_enc = git_deploy.encrypt_secret(priv_key.strip() + "\n")
        pass_enc = ""
    else:
        if not isinstance(password, str) or not 1 <= len(password) <= 256:
            _fail("Provide a valid password")
        priv_enc = ""
        pass_enc = git_deploy.encrypt_secret(password)

    known_line, fp = _validate_host_key_line(params.get("knownHostsLine", ""))
    base_dir = deployment_profiles._clean_deploy_dir(params.get("baseDir") or ("/opt/gyulab" if server_type == "personal_cloud" else "public_html"), server_type)
    settings = _validate_settings(server_type, params.get("settings"))
    now = time.time()
    sid = "srv_" + secrets.token_hex(8)
    db.execute(
        """INSERT INTO external_servers(
               id,name,server_type,host,port,username,protocol,auth_mode,private_key_enc,password_enc,
               host_key_fingerprint,known_hosts_line,base_dir,capabilities_json,settings_json,
               created_by,created_at,updated_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'{}',?,?,?,?)""",
        (sid, name, server_type, host, port, username, protocol, auth_mode, priv_enc, pass_enc,
         fp, known_line, base_dir, json.dumps(settings), actor, now, now),
    )
    return _server_view(_server_row(db, sid))


def update_server(db, server_id, params):
    if not isinstance(params, dict) or set(params) - SERVER_FIELDS or not params:
        _fail("Unexpected external server fields")
    row = _server_row(db, server_id)
    name = _text(params["name"], "server name", 48, allow_empty=False) if "name" in params else row["name"]
    if not NAME_RE.fullmatch(name):
        _fail("Invalid server name")
    if db.execute("SELECT 1 FROM external_servers WHERE lower(name)=lower(?) AND id<>?", (name, server_id)).fetchone():
        _fail("A server with this name already exists", 409)
    host = _text(params["host"], "host", 253, allow_empty=False) if "host" in params else row["host"]
    if not HOST_RE.fullmatch(host):
        _fail("Invalid host")
    port = params.get("port", int(row["port"]))
    if type(port) is not int or not 1 <= port <= 65535:
        _fail("Invalid port")
    username = _text(params["username"], "username", 64, allow_empty=False) if "username" in params else row["username"]
    if not USER_RE.fullmatch(username):
        _fail("Invalid username")
    protocol = params.get("protocol", row["protocol"])
    if protocol not in PROTOCOLS or (row["server_type"] == "personal_cloud" and protocol != "ssh"):
        _fail("Unsupported protocol for server type")
    auth_mode = params.get("authMode", row["auth_mode"])
    if auth_mode not in AUTH_MODES:
        _fail("Unsupported auth mode")
    priv_enc = row["private_key_enc"]
    pass_enc = row["password_enc"]
    if "privateKey" in params and params["privateKey"]:
        if not isinstance(params["privateKey"], str) or "PRIVATE KEY" not in params["privateKey"]:
            _fail("Provide a valid private key")
        priv_enc = git_deploy.encrypt_secret(params["privateKey"].strip() + "\n")
    if "password" in params and params["password"]:
        if not isinstance(params["password"], str) or len(params["password"]) > 256:
            _fail("Invalid password")
        pass_enc = git_deploy.encrypt_secret(params["password"])
    known_line, fp = (row["known_hosts_line"], row["host_key_fingerprint"])
    if "knownHostsLine" in params:
        known_line, fp = _validate_host_key_line(params["knownHostsLine"])
    base_dir = deployment_profiles._clean_deploy_dir(params["baseDir"], row["server_type"]) if "baseDir" in params else row["base_dir"]
    settings = _validate_settings(row["server_type"], params["settings"]) if "settings" in params else json.loads(row["settings_json"] or "{}")
    db.execute(
        """UPDATE external_servers SET name=?,host=?,port=?,username=?,protocol=?,auth_mode=?,
           private_key_enc=?,password_enc=?,host_key_fingerprint=?,known_hosts_line=?,base_dir=?,
           settings_json=?,updated_at=? WHERE id=?""",
        (name, host, port, username, protocol, auth_mode, priv_enc, pass_enc, fp, known_line,
         base_dir, json.dumps(settings), time.time(), server_id),
    )
    return _server_view(_server_row(db, server_id))


def delete_server(db, server_id, confirm_name):
    row = _server_row(db, server_id)
    if confirm_name != row["name"]:
        _fail("Confirm the server name to delete it")
    in_use = db.execute("SELECT name FROM deployment_profiles WHERE target_ref=?", (server_id,)).fetchone()
    if in_use:
        _fail(f"Server is referenced by profile '{in_use['name']}'; unlink it first", 409)
    db.execute("DELETE FROM external_servers WHERE id=?", (server_id,))
    return {"deletedId": server_id, "message": f"External server '{row['name']}' removed"}


# --------------------------------------------------------------------------- SSH / SFTP transport

@contextmanager
def _ssh_context(server_row):
    if not server_row["known_hosts_line"]:
        _fail("SSH host key identity must be verified and pinned before connecting", 409)
    tmp = Path(tempfile.mkdtemp(prefix=".gyulab-ssh-"))
    try:
        os.chmod(tmp, 0o700)
        kh = tmp / "known_hosts"
        kh.write_text(server_row["known_hosts_line"] + "\n", encoding="utf-8")
        os.chmod(kh, 0o600)
        opts = [
            "-o", "StrictHostKeyChecking=yes",
            "-o", f"UserKnownHostsFile={kh}",
            "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=10",
            "-o", "ServerAliveCountMax=3",
        ]
        env = {
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            "HOME": "/root",
            "LC_ALL": "C.UTF-8",
        }
        prefix = []
        if server_row["auth_mode"] == "key":
            if not server_row["private_key_enc"]:
                _fail("Server SSH private key is missing", 409)
            key_file = tmp / "id_key"
            key_file.write_text(git_deploy.decrypt_secret(server_row["private_key_enc"]), encoding="utf-8")
            os.chmod(key_file, 0o600)
            opts += ["-i", str(key_file), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes"]
        else:
            if not server_row["password_enc"]:
                _fail("Server password is missing", 409)
            secret_pw = git_deploy.decrypt_secret(server_row["password_enc"])
            if shutil.which("sshpass"):
                env["SSHPASS"] = secret_pw
                prefix = ["sshpass", "-e"]
            else:
                askpass = tmp / "askpass.sh"
                askpass.write_text("#!/bin/sh\nprintf '%s\\n' \"$GYULAB_SSH_PASS\"\n", encoding="utf-8")
                os.chmod(askpass, 0o700)
                env["GYULAB_SSH_PASS"] = secret_pw
                env["SSH_ASKPASS"] = str(askpass)
                env["SSH_ASKPASS_REQUIRE"] = "force"
                env["DISPLAY"] = "none"
            opts += ["-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1"]
        yield prefix, opts, env, tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _ssh_exec(server_row, remote_script, timeout=60):
    with _ssh_context(server_row) as (prefix, opts, env, _):
        cmd = [*prefix, "ssh", *opts, "-p", str(server_row["port"]), f"{server_row['username']}@{server_row['host']}", "sh", "-s"]
        try:
            res = subprocess.run(cmd, input=remote_script, text=True, capture_output=True, env=env, timeout=timeout, start_new_session=True)
        except subprocess.TimeoutExpired:
            _fail("Remote SSH command timed out", 504)
        return res


def _scp_upload(server_row, local_path, remote_path, timeout=180):
    with _ssh_context(server_row) as (prefix, opts, env, _):
        if server_row["protocol"] == "sftp":
            batch = f"put {shlex.quote(str(local_path))} {shlex.quote(str(remote_path))}\n"
            cmd = [*prefix, "sftp", *opts, "-P", str(server_row["port"]), "-b", "-", f"{server_row['username']}@{server_row['host']}"]
            try:
                res = subprocess.run(cmd, input=batch, text=True, capture_output=True, env=env, timeout=timeout, start_new_session=True)
            except subprocess.TimeoutExpired:
                _fail("SFTP upload timed out", 504)
            return res
        cmd = [*prefix, "scp", *opts, "-P", str(server_row["port"]), str(local_path), f"{server_row['username']}@{server_row['host']}:{remote_path}"]
        try:
            res = subprocess.run(cmd, text=True, capture_output=True, env=env, timeout=timeout, start_new_session=True)
        except subprocess.TimeoutExpired:
            _fail("SCP file transfer timed out", 504)
        return res


def _sftp_batch(server_row, commands_text, timeout=60):
    with _ssh_context(server_row) as (prefix, opts, env, _):
        cmd = [*prefix, "sftp", *opts, "-P", str(server_row["port"]), "-b", "-", f"{server_row['username']}@{server_row['host']}"]
        try:
            res = subprocess.run(cmd, input=commands_text, text=True, capture_output=True, env=env, timeout=timeout, start_new_session=True)
        except subprocess.TimeoutExpired:
            _fail("SFTP operation timed out", 504)
        return res


# --------------------------------------------------------------------------- connection test & probe

def test_server(db, server_id):
    row = _server_row(db, server_id)
    now = time.time()
    try:
        if row["protocol"] == "sftp":
            res = _sftp_batch(row, f"pwd\nls {shlex.quote(row['base_dir'])}\n", timeout=25)
            if res.returncode != 0:
                raise core.CoreError(core.redact(res.stderr or res.stdout or "SFTP connection failed")[:240], 409)
            caps = {
                "sftp": True,
                "sshShell": False,
                "docker": False,
                "dockerCompose": False,
                "allowedModes": ["static"],
            }
        else:
            probe = (
                "set +e\n"
                "echo OS=$(uname -s -m)\n"
                "command -v docker >/dev/null 2>&1 && echo DOCKER=1 || echo DOCKER=0\n"
                "docker compose version >/dev/null 2>&1 && echo COMPOSE=1 || echo COMPOSE=0\n"
                "command -v nginx >/dev/null 2>&1 && echo NGINX=1 || echo NGINX=0\n"
                "command -v caddy >/dev/null 2>&1 && echo CADDY=1 || echo CADDY=0\n"
                "command -v certbot >/dev/null 2>&1 && echo CERTBOT=1 || echo CERTBOT=0\n"
                "command -v python3 >/dev/null 2>&1 && echo PYTHON3=1 || echo PYTHON3=0\n"
                "command -v node >/dev/null 2>&1 && echo NODE=1 || echo NODE=0\n"
                "command -v php >/dev/null 2>&1 && echo PHP=1 || echo PHP=0\n"
                "command -v sha256sum >/dev/null 2>&1 && echo SHA256=1 || echo SHA256=0\n"
            )
            res = _ssh_exec(row, probe, timeout=25)
            if res.returncode != 0:
                raise core.CoreError(core.redact(res.stderr or res.stdout or "SSH connection failed")[:240], 409)
            kv = {}
            for line in (res.stdout or "").splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    kv[k.strip()] = v.strip()
            allowed_modes = ["static"]
            if kv.get("PYTHON3") == "1" or kv.get("NODE") == "1" or kv.get("PHP") == "1":
                allowed_modes.append("process")
            caps = {
                "os": kv.get("OS", ""),
                "sshShell": True,
                "sftp": True,
                "docker": kv.get("DOCKER") == "1",
                "dockerCompose": kv.get("COMPOSE") == "1",
                "nginx": kv.get("NGINX") == "1",
                "caddy": kv.get("CADDY") == "1",
                "certbot": kv.get("CERTBOT") == "1",
                "python3": kv.get("PYTHON3") == "1",
                "node": kv.get("NODE") == "1",
                "php": kv.get("PHP") == "1",
                "sha256sum": kv.get("SHA256") == "1",
                "allowedModes": allowed_modes,
            }
        db.execute(
            "UPDATE external_servers SET capabilities_json=?,last_checked_at=?,last_check_ok=1,last_check_error=NULL,updated_at=? WHERE id=?",
            (json.dumps(caps), now, now, server_id),
        )
        return {"ok": True, "server": _server_view(_server_row(db, server_id))}
    except core.CoreError as exc:
        db.execute(
            "UPDATE external_servers SET last_checked_at=?,last_check_ok=0,last_check_error=?,updated_at=? WHERE id=?",
            (now, str(exc)[:240], now, server_id),
        )
        raise


# --------------------------------------------------------------------------- packaging & checksum

def build_source_bundle(project, profile_row, work_dir, commit_sha=None):
    """Package project source (or configured ``app_path`` publish folder like ``dist``) into a tar.gz bundle."""
    archive_path = Path(work_dir) / f"{project['name']}-bundle.tar.gz"
    src_dir = Path(project["path"]).resolve()
    if not src_dir.is_dir():
        _fail("Project source directory is not available on host", 409)

    raw_app_path = ""
    if profile_row is not None:
        raw_app_path = (profile_row["app_path"] if "app_path" in profile_row.keys() else "") or ""
    app_path = git_deploy.validate_app_path(raw_app_path)
    bundle_root = (src_dir / app_path).resolve() if app_path != "." else src_dir
    if src_dir != bundle_root and src_dir not in bundle_root.parents:
        _fail("Publish directory escapes project root", 422)
    if not bundle_root.is_dir():
        _fail(
            f"Publish directory '{app_path}' was not found in project '{project['name']}'. "
            "Run your frontend build (e.g., npm run build) or update the profile's publish folder.",
            409,
        )

    file_count = 0
    with tarfile.open(archive_path, "w:gz") as tar:
        for item in sorted(bundle_root.rglob("*")):
            rel = item.relative_to(bundle_root)
            if any(part in (".git", "__pycache__", "node_modules", ".venv") for part in rel.parts):
                continue
            if len(rel.parts) == 1 and (rel.name == ".env" or rel.name.startswith(".env.")):
                continue
            if item.is_symlink():
                continue
            if item.is_file():
                tar.add(item, arcname=rel.as_posix())
                file_count += 1
    if file_count == 0:
        _fail(f"Publish directory '{app_path}' contains no deployable files", 409)
    digest = hashlib.sha256()
    with open(archive_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return archive_path, digest.hexdigest(), commit_sha or ""


# --------------------------------------------------------------------------- deployment, control, logs, rollback

def _resolve_external_target(db, parent_project, profile_id):
    profile = deployment_profiles._row(db, parent_project["id"], profile_id)
    if profile["target_type"] not in SERVER_TYPES:
        _fail("Select a Personal Cloud or School Server deployment profile", 409)
    if not profile["target_ref"]:
        _fail("Assign a registered external server to this profile before deploying", 409)
    server = _server_row(db, profile["target_ref"])
    if server["server_type"] != profile["target_type"]:
        _fail("Assigned server type does not match this profile's deployment target", 409)
    return profile, server


def validate_external_deploy(db, parent_project, params):
    if set(params) - {"id", "profileId", "confirmName", "commitSha"}:
        _fail("Unexpected external deploy arguments")
    profile, _ = _resolve_external_target(db, parent_project, params.get("profileId"))
    if profile["requires_approval"] and params.get("confirmName") != profile["name"]:
        _fail(f"Administrator approval requires confirming '{profile['name']}'")


def validate_external_action(db, parent_project, params):
    if set(params) - {"id", "profileId", "action"}:
        _fail("Unexpected remote action arguments")
    if params.get("action") not in REMOTE_ACTIONS:
        _fail("Unsupported remote action (start, stop, restart)")
    profile, server = _resolve_external_target(db, parent_project, params.get("profileId"))
    if server["protocol"] == "sftp":
        _fail("SFTP-only servers do not support remote start/stop/restart commands", 409)
    return profile, server


def validate_external_rollback(db, parent_project, params):
    if set(params) - {"id", "profileId", "releaseId", "confirmName"}:
        _fail("Unexpected external rollback arguments")
    profile, _ = _resolve_external_target(db, parent_project, params.get("profileId"))
    if params.get("confirmName") != profile["name"]:
        _fail(f"Confirm '{profile['name']}' to roll back this external deployment")
    rid = params.get("releaseId")
    if not isinstance(rid, str) or not RELEASE_ID_RE.fullmatch(rid):
        _fail("Select a valid release to restore")
    rel = db.execute("SELECT * FROM external_releases WHERE id=? AND profile_id=?", (rid, profile["id"])).fetchone()
    if not rel:
        _fail("Release not found for this profile", 404)


def requires_approval(db, parent_project, profile_id):
    profile = deployment_profiles._row(db, parent_project["id"], profile_id)
    return bool(profile["requires_approval"])


def _next_profile_version(db, profile_id):
    rows = db.execute("SELECT version FROM external_releases WHERE profile_id=?", (profile_id,)).fetchall()
    highest = 0
    for r in rows:
        m = re.fullmatch(r"v([0-9]+)", r["version"] or "")
        if m:
            highest = max(highest, int(m.group(1)))
    return f"v{highest + 1}"


def _record_deployment(db, dep_id, project, profile, server, version, commit_sha, trigger_kind, actor, status, phase, started, finished, logs, sha256="", error_summary=None, restored_from=""):
    db.execute(
        """INSERT OR REPLACE INTO deployments(
               id, job_id, project_id, project_name, version, commit_sha, commit_message,
               branch, trigger_kind, triggered_by, status, phase, started_at, finished_at,
               image_digest, rollback_backup_id, restored_from_version, logs, error_summary,
               profile_id, profile_name, target_type, target_name, artifact_sha256
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            dep_id, "", str(project["id"]), project["name"], version, commit_sha,
            f"{trigger_kind.title()} to {server['name']} ({profile['name']})",
            profile["branch"] or "main", trigger_kind, actor, status, phase, started, finished,
            "", "", restored_from, json.dumps(logs), error_summary,
            profile["id"], profile["name"], profile["target_type"], server["name"], sha256,
        ),
    )


def _build_https_config_script(deploy_dir, domain, app_port, https_mode):
    """Generate and safely apply/reload HTTPS proxy config for Personal Cloud."""
    if not domain or https_mode == "none":
        return ""
    base = deploy_dir.rstrip("/")
    if https_mode == "caddy":
        caddyfile = f"{base}/Caddyfile"
        return (
            f"cat > {shlex.quote(caddyfile)} <<'EOF'\n"
            f"{domain} {{\n  reverse_proxy 127.0.0.1:{app_port}\n}}\nEOF\n"
            f"if command -v caddy >/dev/null 2>&1; then\n"
            f"  caddy validate --config {shlex.quote(caddyfile)} >/dev/null 2>&1 || true\n"
            f"  caddy reload --config {shlex.quote(caddyfile)} >/dev/null 2>&1 || true\n"
            "fi\n"
        )
    if https_mode == "nginx_certbot":
        nginx_conf = f"{base}/nginx-site.conf"
        return (
            f"cat > {shlex.quote(nginx_conf)} <<'EOF'\n"
            "server {\n"
            f"  listen 80;\n  server_name {domain};\n"
            "  location / {\n"
            f"    proxy_pass http://127.0.0.1:{app_port};\n"
            "    proxy_set_header Host $host;\n"
            "    proxy_set_header X-Real-IP $remote_addr;\n"
            "    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n"
            "    proxy_set_header X-Forwarded-Proto $scheme;\n"
            "    proxy_http_version 1.1;\n"
            "    proxy_set_header Upgrade $http_upgrade;\n"
            "    proxy_set_header Connection \"upgrade\";\n"
            "  }\n"
            "}\nEOF\n"
            f"if [ -w /etc/nginx/sites-enabled ]; then\n"
            f"  ln -sfn {shlex.quote(nginx_conf)} /etc/nginx/sites-enabled/{shlex.quote(domain)}.conf\n"
            "  nginx -t >/dev/null 2>&1 && (systemctl reload nginx >/dev/null 2>&1 || nginx -s reload >/dev/null 2>&1 || true)\n"
            "fi\n"
        )
    if https_mode == "reverse_proxy":
        proxy_conf = f"{base}/reverse-proxy.conf"
        return (
            f"cat > {shlex.quote(proxy_conf)} <<'EOF'\n"
            f"# GyuLab External Reverse Proxy Upstream\n"
            f"DOMAIN={domain}\n"
            f"UPSTREAM=http://127.0.0.1:{app_port}\n"
            "EOF\n"
        )
    return ""


def _sftp_deploy_bundle_files(server_dict, bundle_path, remote_base_dir, version, bundle_sha, work_dir):
    """Extract bundle and upload static/project file tree directly over SFTP with manifest verification."""
    extract_dir = Path(work_dir) / f"sftp-stage-{version}"
    extract_dir.mkdir(parents=True, exist_ok=True)
    files_manifest = {}
    dirs_to_create = {remote_base_dir}

    with tarfile.open(bundle_path, "r:gz") as tar:
        for member in tar:
            rel = Path(member.name)
            if rel.is_absolute() or ".." in rel.parts or member.issym() or member.islnk() or not member.isfile():
                continue
            dest = (extract_dir / rel).resolve()
            if extract_dir.resolve() not in (dest, *dest.parents):
                _fail("Unsafe path inside deployment bundle")
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = tar.extractfile(member).read()
            dest.write_bytes(data)
            files_manifest[rel.as_posix()] = hashlib.sha256(data).hexdigest()
            cur = Path(remote_base_dir)
            for part in rel.parent.parts:
                if part and part != ".":
                    cur = cur / part
                    dirs_to_create.add(cur.as_posix())

    manifest_file = extract_dir / ".gyulab-release.json"
    manifest_payload = json.dumps(
        {"version": version, "archiveSha256": bundle_sha, "fileCount": len(files_manifest), "files": files_manifest},
        indent=2, sort_keys=True,
    ).encode("utf-8")
    manifest_file.write_bytes(manifest_payload)

    batch_lines = [f"-mkdir {shlex.quote(d)}" for d in sorted(dirs_to_create, key=lambda s: (s.count("/"), s))]
    for rel_posix in sorted(files_manifest):
        local_f = extract_dir / rel_posix
        remote_f = f"{remote_base_dir.rstrip('/')}/{rel_posix}"
        batch_lines.append(f"put {shlex.quote(str(local_f))} {shlex.quote(remote_f)}")
    remote_manifest = f"{remote_base_dir.rstrip('/')}/.gyulab-release.json"
    batch_lines.append(f"put {shlex.quote(str(manifest_file))} {shlex.quote(remote_manifest)}")

    res = _sftp_batch(server_dict, "\n".join(batch_lines) + "\n", timeout=300)
    if res.returncode != 0:
        _fail(f"SFTP file upload failed: {core.redact(res.stderr or res.stdout)[:200]}", 409)
    chk = _sftp_batch(server_dict, f"ls -l {shlex.quote(remote_manifest)}\n", timeout=30)
    if chk.returncode != 0 or str(len(manifest_payload)) not in (chk.stdout or ""):
        _fail("SFTP transfer manifest size verification failed", 409)
    return len(files_manifest)


def execute_deploy(connection_fn, actor, parent_project, profile_id, commit_sha=None, sftp_snapshot_root=None):
    started = time.time()
    dep_id = secrets.token_hex(16)
    logs = []

    def log(msg):
        logs.append(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}")

    with connection_fn() as db:
        profile, server = _resolve_external_target(db, parent_project, profile_id)
        version = _next_profile_version(db, profile["id"])
        deploy_dir = profile["deploy_dir"] or server["base_dir"]
        settings = json.loads(server["settings_json"] or "{}")
        profile_dict = dict(profile)
        server_dict = dict(server)

    work_dir = Path(tempfile.mkdtemp(prefix=".gyulab-ext-"))
    remote_release_path = ""
    remote_backup_path = ""
    bundle_sha = ""
    try:
        pub_sub = profile_dict.get("app_path") or "."
        log(
            f"Packaging {'root' if pub_sub == '.' else repr(pub_sub)} of {parent_project['name']} "
            f"-> {server_dict['name']} ({profile_dict['target_type']}) as {version}"
        )
        bundle_path, bundle_sha, resolved_sha = build_source_bundle(parent_project, profile_dict, work_dir, commit_sha)
        log(f"Bundle created (sha256: {bundle_sha[:16]}...)")

        if server_dict["server_type"] == "personal_cloud":
            remote_release_path = f"{deploy_dir.rstrip('/')}/releases/{version}"
            remote_tar = f"{remote_release_path}/bundle.tar.gz"
            prep = _ssh_exec(server_dict, f"set -e; mkdir -p {shlex.quote(remote_release_path)}")
            if prep.returncode != 0:
                _fail(f"Failed to prepare remote directory: {core.redact(prep.stderr)[:200]}", 409)
            up = _scp_upload(server_dict, bundle_path, remote_tar)
            if up.returncode != 0:
                _fail(f"Failed to upload bundle: {core.redact(up.stderr)[:200]}", 409)
            log("Verifying remote bundle SHA-256 integrity...")
            verify = _ssh_exec(server_dict, f"sha256sum {shlex.quote(remote_tar)} | awk '{{print $1}}'")
            if verify.returncode != 0 or verify.stdout.strip() != bundle_sha:
                _fail("Remote file integrity check failed (SHA-256 mismatch); deployment aborted", 409)
            log("Integrity verified; deploying Docker workload on Personal Cloud...")
            compose_proj = f"gyulab-{parent_project['name']}-{profile_dict['environment']}"
            app_port = int(settings.get("appPort") or 8000)
            domain = profile_dict["domain"] or settings.get("domain") or ""
            https_mode = settings.get("httpsMode", "none")
            deploy_script = (
                "set -euo pipefail\n"
                f"cd {shlex.quote(remote_release_path)}\n"
                "tar -xzf bundle.tar.gz && rm -f bundle.tar.gz\n"
                f"ln -sfn {shlex.quote(remote_release_path)} {shlex.quote(deploy_dir.rstrip('/') + '/current')}\n"
                f"if [ -f compose.yaml ] || [ -f docker-compose.yml ]; then\n"
                f"  docker compose -p {shlex.quote(compose_proj)} up -d --build\n"
                f"elif [ -f Dockerfile ]; then\n"
                f"  docker build -t {shlex.quote(compose_proj + ':' + version)} .\n"
                f"  docker rm -f {shlex.quote(compose_proj)} >/dev/null 2>&1 || true\n"
                f"  docker run -d --restart unless-stopped --name {shlex.quote(compose_proj)} -p 127.0.0.1:{app_port}:8000 {shlex.quote(compose_proj + ':' + version)}\n"
                "else\n"
                "  echo 'No Dockerfile or compose.yaml found' >&2; exit 1\n"
                "fi\n"
            )
            deploy_script += _build_https_config_script(deploy_dir, domain, app_port, https_mode)
            run_res = _ssh_exec(server_dict, deploy_script, timeout=600)
            if run_res.returncode != 0:
                _fail(f"Remote Docker deployment failed: {core.redact(run_res.stderr or run_res.stdout)[:240]}", 409)
            if domain and https_mode != "none":
                log(f"HTTPS configuration ({https_mode}) applied for {domain}")
            log(f"Personal Cloud release {version} started successfully")
        else:
            # School Server (SSH or SFTP)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            remote_release_path = deploy_dir.rstrip("/")
            remote_backup_path = f"{remote_release_path}.gyulab-bak-{version}-{stamp}.tar.gz"
            if server_dict["protocol"] == "sftp":
                snap_root = Path(sftp_snapshot_root) if sftp_snapshot_root else SFTP_SNAPSHOT_ROOT
                snap_dir = snap_root / server_dict["id"] / profile_dict["id"]
                snap_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                snapshot_archive = snap_dir / f"{version}-{stamp}.tar.gz"
                shutil.copyfile(bundle_path, snapshot_archive)
                os.chmod(snapshot_archive, 0o600)
                remote_backup_path = str(snapshot_archive)
                uploaded_count = _sftp_deploy_bundle_files(
                    server_dict, bundle_path, remote_release_path, version, bundle_sha, work_dir,
                )
                log(f"Uploaded {uploaded_count} verified static file(s) via SFTP to {remote_release_path} (local snapshot saved for rollback)")
            else:
                remote_tar = f"/tmp/gyulab-{dep_id[:12]}.tar.gz"
                up = _scp_upload(server_dict, bundle_path, remote_tar)
                if up.returncode != 0:
                    _fail(f"Upload to school server failed: {core.redact(up.stderr)[:200]}", 409)
                verify = _ssh_exec(server_dict, f"sha256sum {shlex.quote(remote_tar)} | awk '{{print $1}}'")
                if verify.returncode != 0 or verify.stdout.strip() != bundle_sha:
                    _ssh_exec(server_dict, f"rm -f {shlex.quote(remote_tar)}", timeout=15)
                    _fail("School server transfer SHA-256 verification failed", 409)
                log("Integrity verified; backing up previous files and unpacking release...")
                run_mode = settings.get("runMode") or profile_dict["runtime"] or "static"
                start_cmd = settings.get("startCommand", "") if run_mode == "process" else ""
                script = (
                    "set -euo pipefail\n"
                    f"mkdir -p {shlex.quote(remote_release_path)}\n"
                    f"if [ -n \"$(ls -A {shlex.quote(remote_release_path)} 2>/dev/null)\" ]; then\n"
                    f"  tar -czf {shlex.quote(remote_backup_path)} -C {shlex.quote(remote_release_path)} .\n"
                    "fi\n"
                    f"tar -xzf {shlex.quote(remote_tar)} -C {shlex.quote(remote_release_path)}\n"
                    f"rm -f {shlex.quote(remote_tar)}\n"
                )
                if start_cmd:
                    script += f"cd {shlex.quote(remote_release_path)} && nohup {start_cmd} >/tmp/gyulab-app.log 2>&1 &\n"
                run_res = _ssh_exec(server_dict, script, timeout=180)
                if run_res.returncode != 0:
                    _fail(f"School server deployment failed: {core.redact(run_res.stderr or run_res.stdout)[:240]}", 409)
                log(f"School server release {version} unpacked (backup: {remote_backup_path})")

        finished = time.time()
        rel_id = "rel_" + secrets.token_hex(8)
        with connection_fn() as db:
            db.execute(
                """INSERT INTO external_releases(
                       id,deployment_id,project_id,project_name,profile_id,profile_name,
                       server_id,server_name,server_type,version,commit_sha,branch,
                       archive_sha256,remote_release_path,remote_backup_path,status,created_by,created_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'succeeded',?,?)""",
                (rel_id, dep_id, str(parent_project["id"]), parent_project["name"], profile_dict["id"],
                 profile_dict["name"], server_dict["id"], server_dict["name"], server_dict["server_type"],
                 version, resolved_sha, profile_dict["branch"] or "main", bundle_sha,
                 remote_release_path, remote_backup_path, actor, finished),
            )
            _record_deployment(
                db, dep_id, parent_project, profile_dict, server_dict, version, resolved_sha,
                "manual", actor, "succeeded", "completed", started, finished, logs, sha256=bundle_sha,
            )
            db.execute(
                "UPDATE deployment_profiles SET status='running',current_version=?,deployed_commit=?,deployed_at=?,updated_at=? WHERE id=?",
                (version, resolved_sha, finished, finished, profile_dict["id"]),
            )
        return {
            "deploymentId": dep_id,
            "releaseId": rel_id,
            "version": version,
            "serverName": server_dict["name"],
            "archiveSha256": bundle_sha,
            "message": f"Deployed {version} to {server_dict['name']} ({profile_dict['name']})",
        }
    except core.CoreError as exc:
        log(f"[ERROR] {exc}")
        finished = time.time()
        with connection_fn() as db:
            _record_deployment(
                db, dep_id, parent_project, profile_dict, server_dict, version, commit_sha or "",
                "manual", actor, "failed", "failed", started, finished, logs,
                sha256=bundle_sha, error_summary=str(exc)[:300],
            )
            db.execute("UPDATE deployment_profiles SET status='failed', updated_at=? WHERE id=?", (finished, profile_dict["id"]))
        raise
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def execute_remote_action(connection_fn, actor, parent_project, profile_id, action):
    with connection_fn() as db:
        profile, server = _resolve_external_target(db, parent_project, profile_id)
        profile_dict, server_dict = dict(profile), dict(server)
    if server_dict["protocol"] == "sftp":
        _fail("SFTP-only servers do not support remote lifecycle commands", 409)
    compose_proj = f"gyulab-{parent_project['name']}-{profile_dict['environment']}"
    deploy_dir = (profile_dict["deploy_dir"] or server_dict["base_dir"]).rstrip("/")
    script = (
        "set -e\n"
        f"if [ -d {shlex.quote(deploy_dir + '/current')} ] && ([ -f {shlex.quote(deploy_dir + '/current/compose.yaml')} ] || [ -f {shlex.quote(deploy_dir + '/current/docker-compose.yml')} ]); then\n"
        f"  cd {shlex.quote(deploy_dir + '/current')} && docker compose -p {shlex.quote(compose_proj)} {action}\n"
        "else\n"
        f"  docker {action} {shlex.quote(compose_proj)}\n"
        "fi\n"
    )
    res = _ssh_exec(server_dict, script, timeout=90)
    if res.returncode != 0:
        _fail(f"Remote {action} failed: {core.redact(res.stderr or res.stdout)[:240]}", 409)
    new_status = "stopped" if action == "stop" else "running"
    with connection_fn() as db:
        db.execute("UPDATE deployment_profiles SET status=?, updated_at=? WHERE id=?", (new_status, time.time(), profile_id))
    return {"profileId": profile_id, "serverName": server_dict["name"], "status": new_status, "message": f"Remote {action} completed on {server_dict['name']}"}


def fetch_remote_status_and_logs(db, parent_project, profile_id, tail=100):
    profile, server = _resolve_external_target(db, parent_project, profile_id)
    if server["protocol"] == "sftp":
        return {"status": profile["status"], "serverName": server["name"], "logs": ["SFTP-only server: remote runtime logs are not available."]}
    compose_proj = f"gyulab-{parent_project['name']}-{profile['environment']}"
    if server["server_type"] == "personal_cloud":
        script = (
            f"docker ps -a --filter name={shlex.quote(compose_proj)} --format '{{{{.Status}}}}' | head -n 1\n"
            "echo '---GYULAB-LOGS---'\n"
            f"docker logs --tail {int(min(max(tail, 10), 200))} {shlex.quote(compose_proj)} 2>&1 || true\n"
        )
    else:
        script = (
            f"echo 'files:' $(ls -1 {shlex.quote(profile['deploy_dir'] or server['base_dir'])} 2>/dev/null | wc -l)\n"
            "echo '---GYULAB-LOGS---'\n"
            f"tail -n {int(min(max(tail, 10), 200))} /tmp/gyulab-app.log 2>/dev/null || echo 'No process log'\n"
        )
    res = _ssh_exec(server, script, timeout=25)
    if res.returncode != 0:
        _fail(f"Unable to query remote status: {core.redact(res.stderr or res.stdout)[:200]}", 409)
    head, _, body = (res.stdout or "").partition("---GYULAB-LOGS---")
    lines = [core.redact(ln)[:500] for ln in body.splitlines() if ln.strip()]
    return {"status": head.strip() or profile["status"], "serverName": server["name"], "logs": lines}


def execute_rollback(connection_fn, actor, parent_project, profile_id, release_id):
    started = time.time()
    dep_id = secrets.token_hex(16)
    logs = []
    with connection_fn() as db:
        profile, server = _resolve_external_target(db, parent_project, profile_id)
        rel = db.execute("SELECT * FROM external_releases WHERE id=? AND profile_id=?", (release_id, profile["id"])).fetchone()
        if not rel:
            _fail("Release not found", 404)
        profile_dict, server_dict, rel_dict = dict(profile), dict(server), dict(rel)

    deploy_dir = (profile_dict["deploy_dir"] or server_dict["base_dir"]).rstrip("/")
    if server_dict["protocol"] == "sftp":
        snap_path = Path(rel_dict["remote_backup_path"] or "")
        if not snap_path.is_file():
            _fail("No verified local SFTP snapshot archive found for this release", 409)
        digest = hashlib.sha256()
        with snap_path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                digest.update(chunk)
        if rel_dict["archive_sha256"] and digest.hexdigest() != rel_dict["archive_sha256"]:
            _fail("SFTP release snapshot integrity verification failed (SHA-256 mismatch)", 409)
        work_dir = Path(tempfile.mkdtemp(prefix=".gyulab-sftp-rb-"))
        try:
            _sftp_deploy_bundle_files(
                server_dict, snap_path, deploy_dir, rel_dict["version"], digest.hexdigest(), work_dir,
            )
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
    elif server_dict["server_type"] == "personal_cloud":
        compose_proj = f"gyulab-{parent_project['name']}-{profile_dict['environment']}"
        script = (
            "set -euo pipefail\n"
            f"test -d {shlex.quote(rel_dict['remote_release_path'])}\n"
            f"ln -sfn {shlex.quote(rel_dict['remote_release_path'])} {shlex.quote(deploy_dir + '/current')}\n"
            f"cd {shlex.quote(rel_dict['remote_release_path'])}\n"
            f"if [ -f compose.yaml ] || [ -f docker-compose.yml ]; then docker compose -p {shlex.quote(compose_proj)} up -d; "
            f"else docker rm -f {shlex.quote(compose_proj)} >/dev/null 2>&1 || true; docker run -d --restart unless-stopped --name {shlex.quote(compose_proj)} {shlex.quote(compose_proj + ':' + rel_dict['version'])}; fi\n"
        )
        res = _ssh_exec(server_dict, script, timeout=180)
        if res.returncode != 0:
            _fail(f"External rollback failed: {core.redact(res.stderr or res.stdout)[:240]}", 409)
    else:
        if not rel_dict["remote_backup_path"]:
            _fail("Selected school server release has no backup archive recorded", 409)
        script = (
            "set -euo pipefail\n"
            f"test -f {shlex.quote(rel_dict['remote_backup_path'])}\n"
            f"tar -xzf {shlex.quote(rel_dict['remote_backup_path'])} -C {shlex.quote(deploy_dir)}\n"
        )
        res = _ssh_exec(server_dict, script, timeout=180)
        if res.returncode != 0:
            _fail(f"External rollback failed: {core.redact(res.stderr or res.stdout)[:240]}", 409)

    finished = time.time()
    logs.append(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] Restored {rel_dict['version']} on {server_dict['name']}")
    with connection_fn() as db:
        _record_deployment(
            db, dep_id, parent_project, profile_dict, server_dict, rel_dict["version"], rel_dict["commit_sha"],
            "rollback", actor, "succeeded", "completed", started, finished, logs,
            sha256=rel_dict["archive_sha256"], restored_from=profile_dict["current_version"],
        )
        db.execute(
            "UPDATE deployment_profiles SET status='running',current_version=?,deployed_at=?,updated_at=? WHERE id=?",
            (rel_dict["version"], finished, finished, profile_dict["id"]),
        )
    return {"deploymentId": dep_id, "version": rel_dict["version"], "message": f"Rolled back '{profile_dict['name']}' on {server_dict['name']} to {rel_dict['version']}"}


def list_releases(db, profile_id):
    rows = db.execute("SELECT * FROM external_releases WHERE profile_id=? ORDER BY created_at DESC LIMIT 30", (profile_id,)).fetchall()
    return [_release_view(r) for r in rows]
