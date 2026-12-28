"""Phase 12 — Public HTTP routing, Tailscale Funnel & Cloudflare Tunnel lifecycle, TLS certificate inspection, and Invite-Only project sharing."""
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from . import core, platform_config

CONFIG = Path("/etc/gyulab/public-share.json")
TS_CERT_DIR = Path("/etc/gyulab/pki/tailscale")
INTERNAL_CERT = Path("/etc/gyulab/pki/certs/gyulab.crt")
INTERNAL_ROOT_CA = Path("/etc/gyulab/pki/ca/rootCA.crt")
# Port 443 on the Tailscale IP is reserved for GyuLab's internal Nginx (*.gyulab.internal).
# Binding Tailscale Funnel to 443 hijacks Tailscale-mesh port 443 traffic away from Nginx,
# so Funnel shares strictly use Tailscale's non-443 HTTPS Funnel ports (8443, 10000).
FUNNEL_PORTS = {8443: 18843, 10000: 18000}
LEGACY_FUNNEL_PORTS = {443: 18743}
CLOUDFLARE_GATEWAY = 18787
ALL_GATEWAYS = (CLOUDFLARE_GATEWAY, *FUNNEL_PORTS.values())
DURATIONS = {"1h": 3600, "24h": 86400, "7d": 604800, "30d": 2592000, "always": None}
ACCESS_MODES = ("public", "invite_only")
DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")


def _utc_iso(ts):
    if ts is None:
        return None
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat()


def cookie_name(gateway):
    return f"__Host-gyulab_share_{int(gateway)}"


def initialize(connection_fn):
    TS_CERT_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not TS_CERT_DIR.is_symlink() and TS_CERT_DIR.stat().st_uid == 0:
        os.chmod(TS_CERT_DIR, 0o700)
    with connection_fn() as db:
        cols = {r[1] for r in db.execute("PRAGMA table_info(public_shares)")}
        if cols and "access_mode" not in cols:
            db.execute("ALTER TABLE public_shares ADD COLUMN access_mode TEXT NOT NULL DEFAULT 'public'")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS share_invites(
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            project_name TEXT NOT NULL,
            label TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            token_hint TEXT NOT NULL,
            pin_hash TEXT,
            max_uses INTEGER,
            use_count INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at REAL NOT NULL,
            expires_at REAL,
            revoked_at REAL,
            revoked_by TEXT,
            last_used_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_share_invites_project ON share_invites(project_id, created_at DESC);
        CREATE TABLE IF NOT EXISTS share_sessions(
            id TEXT PRIMARY KEY,
            invite_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            gateway_port INTEGER NOT NULL,
            session_token_hash TEXT NOT NULL UNIQUE,
            client_ip TEXT NOT NULL DEFAULT '',
            user_agent TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL,
            last_seen_at REAL NOT NULL,
            revoked INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_share_sessions_invite ON share_sessions(invite_id);
        CREATE INDEX IF NOT EXISTS idx_share_sessions_project ON share_sessions(project_id);
        """)
        # Migrate/release any legacy Tailscale Funnel binding on port 443 so it never hijacks *.gyulab.internal:443
        legacy_443 = db.execute(
            "SELECT * FROM public_shares WHERE provider='tailscale-funnel' AND public_port=443"
        ).fetchall()
        for row in legacy_443:
            db.execute("DELETE FROM public_shares WHERE project_id=?", (row["project_id"],))
            db.execute("UPDATE share_sessions SET revoked=1 WHERE project_id=? AND revoked=0", (row["project_id"],))
        disable_funnel_port(443)


def _configured_cloudflare_domain():
    try:
        if CONFIG.is_file() and not CONFIG.is_symlink():
            domain = str(json.loads(CONFIG.read_text()).get("cloudflareDomain", "")).strip().lower()
        else:
            domain = ""
    except (OSError, ValueError):
        return ""
    if not domain or not DOMAIN_RE.fullmatch(domain):
        return ""
    if domain.endswith((".internal", ".localhost", ".ts.net")) or domain == "example.com":
        return ""
    return domain


def cloudflare_status():
    configured = _configured_cloudflare_domain()
    binary = shutil.which("cloudflared") or ""
    svc = core.command(["systemctl", "is-active", "cloudflared"], required=False)
    service_active = svc.returncode == 0 and svc.stdout.strip() == "active"
    available = bool(configured and service_active)
    if available:
        reason = ""
    elif not configured and not binary:
        reason = "No external domain configured yet (cloudflared not installed). Use Tailscale Funnel or configure a Cloudflare domain when ready."
    elif not configured:
        reason = "Configure your owned Cloudflare domain in Public Access settings."
    elif not binary:
        reason = f"Domain '{configured}' is saved, but cloudflared is not installed on this server yet."
    else:
        reason = f"Domain '{configured}' is saved, but cloudflared.service is not active."
    return {
        "available": available,
        "configuredDomain": configured,
        "wildcardPattern": f"*.{configured}" if configured else "",
        "gatewayEndpoint": f"http://127.0.0.1:{CLOUDFLARE_GATEWAY}",
        "binaryInstalled": bool(binary),
        "serviceActive": service_active,
        "reason": reason,
    }


def save_cloudflare_config(domain_raw):
    domain = str(domain_raw or "").strip().lower()
    if domain:
        if len(domain) > 190 or not DOMAIN_RE.fullmatch(domain):
            raise core.CoreError("Enter a valid owned domain name (e.g. example.org)", 422)
        if domain.endswith((".internal", ".localhost", ".ts.net", ".local")) or domain == "example.com":
            raise core.CoreError("Internal, Tailscale (.ts.net), and placeholder domains cannot be used for Cloudflare Tunnel", 422)
    CONFIG.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    if CONFIG.exists() and CONFIG.is_symlink():
        raise core.CoreError("Unsafe public-share configuration path", 409)
    if not domain:
        CONFIG.unlink(missing_ok=True)
    else:
        fd, tmp = tempfile.mkstemp(prefix=".public-share-", dir=CONFIG.parent)
        with os.fdopen(fd, "w") as f:
            json.dump({"cloudflareDomain": domain}, f, indent=2)
            f.write("\n")
            os.fchmod(f.fileno(), 0o600)
            os.fchown(f.fileno(), 0, 0)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, CONFIG)
    return cloudflare_status()


def tailscale_state():
    try:
        result = core.command(["tailscale", "status", "--json"], required=False)
    except FileNotFoundError:
        return "", False, []
    try:
        payload = json.loads(result.stdout)
        node = payload["Self"]
        host = node["DNSName"].rstrip(".").lower()
        capabilities = set(node.get("CapMap", {})) | set(node.get("Capabilities", []))
        cert_domains = payload.get("CertDomains") or []
    except (ValueError, KeyError, TypeError):
        return "", False, []
    if not re.fullmatch(r"[a-z0-9.-]+\.ts\.net", host):
        return "", False, []
    funnel_ok = any(cap == "funnel" or cap.rstrip("/").endswith("/funnel") or "funnel-ports" in cap for cap in capabilities)
    return host, funnel_ok, cert_domains


def providers():
    cf = cloudflare_status()
    host, funnel, _ = tailscale_state()
    return {
        "cloudflare-tunnel": {
            "available": cf["available"],
            "domain": cf["configuredDomain"],
            "configuredDomain": cf["configuredDomain"],
            "binaryInstalled": cf["binaryInstalled"],
            "serviceActive": cf["serviceActive"],
            "reason": cf["reason"],
        },
        "tailscale-funnel": {
            "available": bool(host and funnel),
            "domain": host,
            "reason": "" if (host and funnel) else "Enable HTTPS and Funnel for this node in your Tailscale tailnet policy.",
        },
    }


def _funnel_config():
    res = core.command(["tailscale", "funnel", "status", "--json"], required=False)
    if res.returncode != 0:
        return {}
    try:
        return json.loads(res.stdout or "{}") or {}
    except ValueError:
        return {}


def ensure_funnel(port, host):
    gateway = FUNNEL_PORTS[port]
    expected = f"http://127.0.0.1:{gateway}"
    config = _funnel_config()
    key = f"{host}:{port}"
    existing = (config.get("Web") or {}).get(key)
    if existing:
        handlers = existing.get("Handlers") or {}
        if set(handlers) != {"/"} or handlers["/"].get("Proxy") != expected or not (config.get("AllowFunnel") or {}).get(key):
            raise core.CoreError(f"Tailscale port {port} is already used by another service", 409)
        return
    if str(port) in (config.get("TCP") or {}):
        raise core.CoreError(f"Tailscale TCP port {port} is already used by another service", 409)
    core.command(["tailscale", "funnel", "--bg", "--yes", f"--https={port}", expected], timeout=35)


def disable_funnel_port(port, host=""):
    gateway = FUNNEL_PORTS.get(port) or LEGACY_FUNNEL_PORTS.get(port)
    if not gateway:
        return
    expected = f"http://127.0.0.1:{gateway}"
    if not host:
        host, _, _ = tailscale_state()
    if not host:
        return
    config = _funnel_config()
    web = config.get("Web") or {}
    key = f"{host}:{port}"
    entry = web.get(key)
    if not entry:
        return
    handlers = entry.get("Handlers") or {}
    if set(handlers) != {"/"} or handlers.get("/", {}).get("Proxy") != expected:
        # Never touch an unrelated user-configured Funnel/Serve rule
        return
    off = core.command(["tailscale", "funnel", f"--https={port}", "off"], timeout=20, required=False)
    if off.returncode != 0:
        off2 = core.command(["tailscale", "serve", f"--https={port}", "off"], timeout=20, required=False)
        if off2.returncode != 0 and set(web.keys()) == {key} and not (config.get("TCP") or {}):
            core.command(["tailscale", "funnel", "reset"], timeout=20, required=False)


def _inspect_cert_file(cert_path):
    if not cert_path.is_file() or cert_path.is_symlink():
        return None
    res = core.command(
        ["openssl", "x509", "-in", str(cert_path), "-noout", "-subject", "-issuer", "-startdate", "-enddate", "-fingerprint", "-sha256"],
        required=False,
    )
    if res.returncode != 0:
        return None
    fields = {}
    for line in res.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            fields[k.strip().lower()] = v.strip()
    expires_iso = ""
    days_left = None
    if "notafter" in fields:
        try:
            dt = datetime.strptime(fields["notafter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
            expires_iso = dt.isoformat()
            days_left = max(0, int((dt.timestamp() - time.time()) // 86400))
        except ValueError:
            pass
    started_iso = ""
    if "notbefore" in fields:
        try:
            started_iso = datetime.strptime(fields["notbefore"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            pass
    return {
        "subject": fields.get("subject", ""),
        "issuer": fields.get("issuer", ""),
        "validFrom": started_iso or None,
        "expiresAt": expires_iso or None,
        "daysRemaining": days_left,
        "fingerprintSha256": fields.get("sha256 fingerprint", fields.get("fingerprint", "")),
    }


def _find_tailscale_cert(host):
    if not host:
        return None
    for candidate in (
        TS_CERT_DIR / f"{host}.crt",
        Path("/var/lib/tailscale/certs") / f"{host}.crt",
    ):
        parsed = _inspect_cert_file(candidate)
        if parsed:
            return parsed
    return None


def provision_tailscale_cert():
    host, funnel, cert_domains = tailscale_state()
    if not host or (host not in cert_domains and not funnel):
        raise core.CoreError("Tailscale HTTPS certificates are not enabled on this tailnet node", 409)
    TS_CERT_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    cert_file = TS_CERT_DIR / f"{host}.crt"
    key_file = TS_CERT_DIR / f"{host}.key"
    core.command(
        ["tailscale", "cert", f"--cert-file={cert_file}", f"--key-file={key_file}", host],
        timeout=60,
    )
    for f in (cert_file, key_file):
        if f.is_file() and not f.is_symlink():
            os.chown(f, 0, 0)
            os.chmod(f, 0o600)
    info = _inspect_cert_file(cert_file)
    if not info:
        raise core.CoreError("Tailscale certificate was issued but could not be verified", 503)
    return {"domain": host, "certificate": info}


def reap_expired(db):
    now = time.time()
    expired_rows = db.execute(
        "SELECT * FROM public_shares WHERE expires_at IS NOT NULL AND expires_at<=?",
        (now,),
    ).fetchall()
    for row in expired_rows:
        db.execute("DELETE FROM public_shares WHERE project_id=?", (row["project_id"],))
        db.execute("UPDATE share_sessions SET revoked=1 WHERE project_id=? AND revoked=0", (row["project_id"],))
        if row["provider"] == "tailscale-funnel":
            still_used = db.execute(
                "SELECT 1 FROM public_shares WHERE provider='tailscale-funnel' AND public_port=?",
                (row["public_port"],),
            ).fetchone()
            if not still_used:
                disable_funnel_port(int(row["public_port"]), row["hostname"])


def active_shares(db):
    return db.execute(
        "SELECT * FROM public_shares WHERE expires_at IS NULL OR expires_at>?",
        (time.time(),),
    ).fetchall()


def _share_base_url(row):
    port = "" if int(row["public_port"]) == 443 else f":{row['public_port']}"
    return f"https://{row['hostname']}{port}"


def exposure(row, db=None):
    mode = row["access_mode"] if "access_mode" in row.keys() and row["access_mode"] in ACCESS_MODES else "public"
    active_invite_count = 0
    active_session_count = 0
    now = time.time()
    if db is not None:
        active_invite_count = db.execute(
            "SELECT count(*) FROM share_invites WHERE project_id=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)",
            (str(row["project_id"]), now),
        ).fetchone()[0]
        active_session_count = db.execute(
            "SELECT count(*) FROM share_sessions WHERE project_id=? AND revoked=0 AND expires_at>?",
            (str(row["project_id"]), now),
        ).fetchone()[0]
    return {
        "provider": row["provider"],
        "accessMode": mode,
        "publicUrl": _share_base_url(row),
        "expiresIn": row["duration"],
        "enabledAt": _utc_iso(row["enabled_at"]),
        "expiresAt": _utc_iso(row["expires_at"]),
        "activeInvites": active_invite_count,
        "activeSessions": active_session_count,
    }


def enable(db, project, params):
    reap_expired(db)
    provider = params.get("provider")
    duration = params.get("expiresIn")
    access_mode = params.get("accessMode") or "invite_only"
    if provider not in ("cloudflare-tunnel", "tailscale-funnel") or duration not in DURATIONS:
        raise core.CoreError("Select a supported provider and share duration", 422)
    if access_mode not in ACCESS_MODES:
        raise core.CoreError("Select public or invite_only share access mode", 422)

    name = core.valid_project(project["name"])
    origin_port = int(project["port"])
    if not 8100 <= origin_port <= 8999:
        raise core.CoreError("Project origin port is outside the registered application range", 403)
    if not any(c["name"] == f"gyulab-{name}-app-1" and c["state"] == "running" for c in core.containers()):
        raise core.CoreError("Start the project before enabling external sharing", 409)

    previous = db.execute("SELECT * FROM public_shares WHERE project_id=?", (str(project["id"]),)).fetchone()

    if provider == "cloudflare-tunnel":
        cf = cloudflare_status()
        if not cf["available"]:
            raise core.CoreError(cf["reason"] or "Cloudflare Tunnel is not configured", 409)
        host = f"{name}.{cf['configuredDomain']}"
        if platform_config.is_reserved_public_host(host):
            raise core.CoreError("This hostname is reserved for GyuLab platform services", 409)
        port = 443
        gateway = CLOUDFLARE_GATEWAY
    else:
        host, ready, _ = tailscale_state()
        if not ready:
            raise core.CoreError("Enable HTTPS and Funnel in the Tailscale tailnet policy first", 409)
        used = {
            int(r["public_port"])
            for r in active_shares(db)
            if r["provider"] == provider and r["project_id"] != str(project["id"])
        }
        available = [p for p in FUNNEL_PORTS if p not in used]
        if not available:
            raise core.CoreError(f"All available Tailscale Funnel ports (8443, 10000) are currently in use (port 443 is reserved for internal *.{platform_config.INTERNAL_DOMAIN} HTTPS)", 409)
        existing_same = previous if (previous and previous["provider"] == provider) else None
        existing_port = int(existing_same["public_port"]) if existing_same else None
        port = existing_port if (existing_port in FUNNEL_PORTS and existing_port not in used) else available[0]
        gateway = FUNNEL_PORTS[port]
        ensure_funnel(port, host)

    if previous and previous["provider"] == "tailscale-funnel":
        if provider != "tailscale-funnel" or int(previous["public_port"]) != port:
            disable_funnel_port(int(previous["public_port"]), previous["hostname"])

    now = time.time()
    expires = now + DURATIONS[duration] if DURATIONS[duration] else None
    db.execute(
        """INSERT OR REPLACE INTO public_shares(
               project_id, project_name, origin_port, project_created, provider,
               hostname, public_port, gateway_port, duration, enabled_at, expires_at, access_mode
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (str(project["id"]), name, origin_port, str(project["created_at"]), provider, host, port, gateway, duration, now, expires, access_mode),
    )


def disable(db, project_id):
    pid = str(project_id)
    existing = db.execute("SELECT * FROM public_shares WHERE project_id=?", (pid,)).fetchone()
    db.execute("DELETE FROM public_shares WHERE project_id=?", (pid,))
    db.execute("UPDATE share_sessions SET revoked=1 WHERE project_id=? AND revoked=0", (pid,))
    if existing and existing["provider"] == "tailscale-funnel":
        still_used = db.execute(
            "SELECT 1 FROM public_shares WHERE provider='tailscale-funnel' AND public_port=?",
            (existing["public_port"],),
        ).fetchone()
        if not still_used:
            disable_funnel_port(int(existing["public_port"]), existing["hostname"])


def cleanup_project(db, project_id):
    disable(db, project_id)
    pid = str(project_id)
    db.execute("DELETE FROM share_sessions WHERE project_id=?", (pid,))
    db.execute("DELETE FROM share_invites WHERE project_id=?", (pid,))


def _hash_pin(pin):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, 120_000)
    return salt.hex() + ":" + dk.hex()


def _verify_pin(pin, stored):
    if not stored or ":" not in stored:
        return False
    salt_hex, dk_hex = stored.split(":", 1)
    try:
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", str(pin or "").encode("utf-8"), salt, 120_000)
    return hmac.compare_digest(actual, expected)


def create_invite(db, actor, project, params):
    if not isinstance(params, dict) or set(params) - {"label", "expiresIn", "maxUses", "pin"}:
        raise core.CoreError("Unexpected invite fields", 422)
    reap_expired(db)
    pid = str(project["id"])
    share = db.execute(
        "SELECT * FROM public_shares WHERE project_id=? AND (expires_at IS NULL OR expires_at>?)",
        (pid, time.time()),
    ).fetchone()
    if not share:
        raise core.CoreError("Enable Invite-Only or Public sharing on this project before generating invite links", 409)

    label = str(params.get("label") or "").strip()
    if not label or len(label) > 80:
        raise core.CoreError("Provide an invite recipient or label (1–80 characters)", 422)
    duration = str(params.get("expiresIn") or "24h")
    if duration not in DURATIONS:
        raise core.CoreError("Select a valid invite expiration duration", 422)

    max_uses = params.get("maxUses")
    if max_uses in ("", None, 0):
        max_uses = None
    else:
        if type(max_uses) is not int or not 1 <= max_uses <= 1000:
            raise core.CoreError("Max uses must be an integer between 1 and 1,000 (or empty for unlimited)", 422)

    pin_raw = str(params.get("pin") or "").strip()
    pin_hash = None
    if pin_raw:
        if not 4 <= len(pin_raw) <= 16 or any(ch.isspace() for ch in pin_raw):
            raise core.CoreError("Optional invite passcode must be 4–16 non-whitespace characters", 422)
        pin_hash = _hash_pin(pin_raw)

    raw_token = "inv_" + secrets.token_urlsafe(24)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    token_hint = f"{raw_token[:8]}••••{raw_token[-4:]}"
    now = time.time()
    invite_exp = now + DURATIONS[duration] if DURATIONS[duration] else None
    if share["expires_at"] is not None:
        invite_exp = min(invite_exp, share["expires_at"]) if invite_exp is not None else share["expires_at"]

    invite_id = secrets.token_hex(16)
    db.execute(
        """INSERT INTO share_invites(
               id, project_id, project_name, label, token_hash, token_hint, pin_hash,
               max_uses, use_count, created_by, created_at, expires_at
           ) VALUES (?,?,?,?,?,?,?,?,0,?,?,?)""",
        (invite_id, pid, project["name"], label, token_hash, token_hint, pin_hash, max_uses, actor, now, invite_exp),
    )
    invite_url = f"{_share_base_url(share)}/_gyulab/share/invite/{raw_token}"
    row = db.execute("SELECT * FROM share_invites WHERE id=?", (invite_id,)).fetchone()
    return {
        "invite": _invite_dict(db, row, share),
        "inviteUrl": invite_url,
        "token": raw_token,
        "pinRequired": bool(pin_hash),
    }


def _invite_dict(db, row, share=None):
    now = time.time()
    active_sessions = db.execute(
        "SELECT count(*) FROM share_sessions WHERE invite_id=? AND revoked=0 AND expires_at>?",
        (row["id"], now),
    ).fetchone()[0]
    if row["revoked_at"] is not None:
        status = "revoked"
    elif row["expires_at"] is not None and row["expires_at"] <= now:
        status = "expired"
    elif row["max_uses"] is not None and row["use_count"] >= row["max_uses"] and active_sessions == 0:
        status = "exhausted"
    else:
        status = "active"
    return {
        "id": row["id"],
        "projectId": row["project_id"],
        "projectName": row["project_name"],
        "label": row["label"],
        "tokenHint": row["token_hint"],
        "pinProtected": bool(row["pin_hash"]),
        "maxUses": row["max_uses"],
        "useCount": row["use_count"],
        "activeSessions": active_sessions,
        "status": status,
        "createdBy": row["created_by"],
        "createdAt": _utc_iso(row["created_at"]),
        "expiresAt": _utc_iso(row["expires_at"]),
        "revokedAt": _utc_iso(row["revoked_at"]),
        "revokedBy": row["revoked_by"],
        "lastUsedAt": _utc_iso(row["last_used_at"]),
        "shareActive": bool(share),
    }


def list_invites(db, project):
    reap_expired(db)
    pid = str(project["id"])
    share = db.execute(
        "SELECT * FROM public_shares WHERE project_id=? AND (expires_at IS NULL OR expires_at>?)",
        (pid, time.time()),
    ).fetchone()
    rows = db.execute(
        "SELECT * FROM share_invites WHERE project_id=? ORDER BY created_at DESC LIMIT 100",
        (pid,),
    ).fetchall()
    return {
        "exposure": exposure(share, db) if share else None,
        "invites": [_invite_dict(db, r, share) for r in rows],
    }


def revoke_invite(db, actor, project, invite_id):
    pid = str(project["id"])
    row = db.execute("SELECT * FROM share_invites WHERE id=? AND project_id=?", (str(invite_id), pid)).fetchone()
    if not row:
        raise core.CoreError("Invite link not found", 404)
    now = time.time()
    db.execute(
        "UPDATE share_invites SET revoked_at=COALESCE(revoked_at, ?), revoked_by=COALESCE(revoked_by, ?) WHERE id=?",
        (now, actor, row["id"]),
    )
    revoked_sessions = db.execute(
        "UPDATE share_sessions SET revoked=1 WHERE invite_id=? AND revoked=0",
        (row["id"],),
    ).rowcount
    share = db.execute(
        "SELECT * FROM public_shares WHERE project_id=? AND (expires_at IS NULL OR expires_at>?)",
        (pid, now),
    ).fetchone()
    return {"invite": _invite_dict(db, db.execute("SELECT * FROM share_invites WHERE id=?", (row["id"],)).fetchone(), share), "revokedSessions": revoked_sessions}


def revoke_all_invites(db, actor, project):
    pid = str(project["id"])
    now = time.time()
    revoked_invites = db.execute(
        "UPDATE share_invites SET revoked_at=?, revoked_by=? WHERE project_id=? AND revoked_at IS NULL",
        (now, actor, pid),
    ).rowcount
    revoked_sessions = db.execute(
        "UPDATE share_sessions SET revoked=1 WHERE project_id=? AND revoked=0",
        (pid,),
    ).rowcount
    return {"revokedInvites": revoked_invites, "revokedSessions": revoked_sessions}


def delete_invite(db, actor, project, invite_id):
    pid = str(project["id"])
    row = db.execute("SELECT * FROM share_invites WHERE id=? AND project_id=?", (str(invite_id), pid)).fetchone()
    if not row:
        raise core.CoreError("Invite link not found", 404)
    deleted_sessions = db.execute("DELETE FROM share_sessions WHERE invite_id=?", (row["id"],)).rowcount
    db.execute("DELETE FROM share_invites WHERE id=? AND project_id=?", (row["id"], pid))
    return {"deletedId": row["id"], "label": row["label"], "deletedSessions": deleted_sessions}


def clear_inactive_invites(db, actor, project):
    pid = str(project["id"])
    now = time.time()
    rows = db.execute(
        """SELECT id FROM share_invites
            WHERE project_id=?
              AND (revoked_at IS NOT NULL
                   OR (expires_at IS NOT NULL AND expires_at<=?)
                   OR (max_uses IS NOT NULL AND use_count>=max_uses))""",
        (pid, now),
    ).fetchall()
    ids = [r["id"] for r in rows]
    for iid in ids:
        db.execute("DELETE FROM share_sessions WHERE invite_id=?", (iid,))
        db.execute("DELETE FROM share_invites WHERE id=? AND project_id=?", (iid, pid))
    return {"deletedInvites": len(ids)}


def _resolve_active_share(db, host_header, gateway):
    if gateway not in ALL_GATEWAYS or not isinstance(host_header, str) or not host_header:
        raise core.CoreError("Share unavailable", 403)
    hostname = host_header.split(":", 1)[0].strip().lower()
    now = time.time()
    row = db.execute(
        "SELECT * FROM public_shares WHERE hostname=? AND gateway_port=?",
        (hostname, int(gateway)),
    ).fetchone()
    if not row:
        raise core.CoreError("Share unavailable", 403)
    if row["expires_at"] is not None and row["expires_at"] <= now:
        reap_expired(db)
        raise core.CoreError("Share unavailable", 403)
    project = core.project_row(row["project_id"])
    if (
        project["name"] != row["project_name"]
        or str(project["created_at"]) != row["project_created"]
        or int(project["port"]) != int(row["origin_port"])
        or not 8100 <= int(row["origin_port"]) <= 8999
    ):
        raise core.CoreError("Share unavailable", 403)
    return row


def _valid_session(db, share, raw_cookie_token):
    if not isinstance(raw_cookie_token, str) or not 20 <= len(raw_cookie_token) <= 120:
        return None
    now = time.time()
    token_hash = hashlib.sha256(raw_cookie_token.encode("utf-8")).hexdigest()
    sess = db.execute(
        """SELECT s.*, i.revoked_at AS invite_revoked, i.expires_at AS invite_expires
             FROM share_sessions s
             JOIN share_invites i ON i.id = s.invite_id
            WHERE s.session_token_hash=? AND s.project_id=? AND s.gateway_port=?""",
        (token_hash, str(share["project_id"]), int(share["gateway_port"])),
    ).fetchone()
    if not sess:
        return None
    if (
        sess["revoked"]
        or sess["expires_at"] <= now
        or sess["invite_revoked"] is not None
        or (sess["invite_expires"] is not None and sess["invite_expires"] <= now)
    ):
        return None
    if now - float(sess["last_seen_at"]) > 60:
        db.execute("UPDATE share_sessions SET last_seen_at=? WHERE id=?", (now, sess["id"]))
    return sess


def origin(db, host, gateway, session_cookie=""):
    row = _resolve_active_share(db, host, gateway)
    from . import db_migration
    if db_migration.blocked(row["project_name"]):raise core.CoreError("Project maintenance in progress",503)
    mode = row["access_mode"] if "access_mode" in row.keys() and row["access_mode"] in ACCESS_MODES else "public"
    if mode == "invite_only":
        if not _valid_session(db, row, session_cookie):
            raise core.CoreError("Invite authorization required", 401)
    return {"port": int(row["origin_port"]), "mode": mode, "project": row["project_name"]}


def inspect_gate_invite(db, host, gateway, raw_token, existing_cookie=""):
    share = _resolve_active_share(db, host, gateway)
    token = str(raw_token or "").strip()
    if not token.startswith("inv_") or not 20 <= len(token) <= 120:
        raise core.CoreError("Invalid invite link", 403)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    invite = db.execute(
        "SELECT * FROM share_invites WHERE token_hash=? AND project_id=?",
        (token_hash, str(share["project_id"])),
    ).fetchone()
    if not invite:
        raise core.CoreError("Invite link is invalid", 403)
    now = time.time()
    if invite["revoked_at"] is not None:
        raise core.CoreError("This invite link has been revoked by the administrator", 403)
    if invite["expires_at"] is not None and invite["expires_at"] <= now:
        raise core.CoreError("This invite link has expired", 403)
    existing_sess = _valid_session(db, share, existing_cookie)
    already_this_invite = bool(existing_sess and existing_sess["invite_id"] == invite["id"])
    if not already_this_invite and invite["max_uses"] is not None and invite["use_count"] >= invite["max_uses"]:
        raise core.CoreError("This invite link has reached its maximum allowed uses", 403)
    return {
        "projectName": share["project_name"],
        "label": invite["label"],
        "pinRequired": bool(invite["pin_hash"]) and not already_this_invite,
        "alreadyAuthorized": already_this_invite,
    }


def redeem_gate_invite(db, host, gateway, raw_token, pin="", client_ip="", user_agent="", existing_cookie=""):
    db.execute("BEGIN IMMEDIATE")
    share = _resolve_active_share(db, host, gateway)
    token = str(raw_token or "").strip()
    if not token.startswith("inv_") or not 20 <= len(token) <= 120:
        raise core.CoreError("Invalid invite token", 403)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    invite = db.execute(
        "SELECT * FROM share_invites WHERE token_hash=? AND project_id=?",
        (token_hash, str(share["project_id"])),
    ).fetchone()
    if not invite:
        raise core.CoreError("Invite link is invalid", 403)
    now = time.time()
    if invite["revoked_at"] is not None:
        raise core.CoreError("This invite link has been revoked", 403)
    if invite["expires_at"] is not None and invite["expires_at"] <= now:
        raise core.CoreError("This invite link has expired", 403)

    existing_sess = _valid_session(db, share, existing_cookie)
    already_this_invite = bool(existing_sess and existing_sess["invite_id"] == invite["id"])
    if already_this_invite:
        max_age = max(60, int(existing_sess["expires_at"] - now))
        return {
            "sessionToken": existing_cookie,
            "cookieName": cookie_name(gateway),
            "maxAge": max_age,
            "projectName": share["project_name"],
            "inviteLabel": invite["label"],
        }

    if invite["max_uses"] is not None and invite["use_count"] >= invite["max_uses"]:
        raise core.CoreError("This invite link has reached its maximum allowed uses", 403)
    if invite["pin_hash"] and not _verify_pin(pin, invite["pin_hash"]):
        raise core.CoreError("Incorrect invite passcode", 401)

    sess_exp = now + 7 * 86400
    if invite["expires_at"] is not None:
        sess_exp = min(sess_exp, float(invite["expires_at"]))
    if share["expires_at"] is not None:
        sess_exp = min(sess_exp, float(share["expires_at"]))
    max_age = max(60, int(sess_exp - now))

    raw_sess = "shs_" + secrets.token_urlsafe(32)
    sess_hash = hashlib.sha256(raw_sess.encode("utf-8")).hexdigest()
    db.execute(
        "UPDATE share_invites SET use_count=use_count+1, last_used_at=? WHERE id=?",
        (now, invite["id"]),
    )
    db.execute(
        """INSERT INTO share_sessions(
               id, invite_id, project_id, gateway_port, session_token_hash,
               client_ip, user_agent, created_at, expires_at, last_seen_at, revoked
           ) VALUES (?,?,?,?,?,?,?,?,?,?,0)""",
        (
            secrets.token_hex(16),
            invite["id"],
            str(share["project_id"]),
            int(gateway),
            sess_hash,
            str(client_ip)[:64],
            str(user_agent)[:160],
            now,
            sess_exp,
            now,
        ),
    )
    return {
        "sessionToken": raw_sess,
        "cookieName": cookie_name(gateway),
        "maxAge": max_age,
        "projectName": share["project_name"],
        "inviteLabel": invite["label"],
    }


def domains_overview(db):
    reap_expired(db)
    internal_cert = _inspect_cert_file(INTERNAL_CERT)
    root_ca = _inspect_cert_file(INTERNAL_ROOT_CA)
    ts_host, ts_funnel, cert_domains = tailscale_state()
    ts_cert = _find_tailscale_cert(ts_host)
    cf = cloudflare_status()
    funnel_cfg = _funnel_config()
    shares = [dict(r) for r in active_shares(db)]

    port_allocations = []
    for public_port, gw_port in FUNNEL_PORTS.items():
        bound = next((s for s in shares if s["provider"] == "tailscale-funnel" and int(s["public_port"]) == public_port), None)
        key = f"{ts_host}:{public_port}" if ts_host else ""
        funnel_live = bool(key and (funnel_cfg.get("AllowFunnel") or {}).get(key))
        port_allocations.append({
            "publicPort": public_port,
            "gatewayPort": gw_port,
            "funnelActive": funnel_live,
            "projectName": bound["project_name"] if bound else None,
            "accessMode": (bound.get("access_mode") or "public") if bound else None,
            "publicUrl": _share_base_url(bound) if bound else (f"https://{ts_host}" if (ts_host and public_port == 443) else f"https://{ts_host}:{public_port}" if ts_host else ""),
        })

    return {
        "internalPki": {
            "domainSuffix": platform_config.INTERNAL_DOMAIN,
            "crlEndpoint": f"http://{platform_config.INTERNAL_DOMAIN}/.well-known/gyulab-root.crl",
            "leafCertificate": internal_cert,
            "rootCa": root_ca,
        },
        "tailscaleFunnel": {
            "available": bool(ts_host and ts_funnel),
            "domain": ts_host,
            "httpsEnabled": bool(ts_host and ts_host in cert_domains),
            "certificate": ts_cert,
            "ports": port_allocations,
        },
        "cloudflareTunnel": cf,
        "activeShares": [
            {
                "projectId": s["project_id"],
                "projectName": s["project_name"],
                **exposure(s, db),
            }
            for s in shares
        ],
    }


def render_gate_html(title, message, token="", require_pin=False, error_msg=""):
    safe_title = html.escape(title)
    safe_msg = html.escape(message)
    safe_token = html.escape(token)
    safe_err = html.escape(error_msg)
    error_block = (
        f'<div class="alert">{safe_err}</div>'
        if safe_err
        else ""
    )
    if require_pin:
        form_html = f"""
        <form method="POST" action="/_gyulab/share/redeem" autocomplete="off" class="form">
          <input type="hidden" name="token" value="{safe_token}" />
          <div class="field">
            <label for="gate-pin">Passcode (PIN)</label>
            <input id="gate-pin" type="password" name="pin" required autofocus autocomplete="one-time-code"
              placeholder="Enter invite passcode" class="input" />
            <span class="hint">Enter the 4–16 character passcode shared with your invite link.</span>
          </div>
          <button type="submit" class="btn">Verify &amp; Continue</button>
        </form>"""
    else:
        form_html = """
        <form method="POST" action="/_gyulab/share/redeem" autocomplete="off" class="form">
          <div class="field">
            <label for="gate-token">Invite Token or Full Link <span class="req">*</span></label>
            <input id="gate-token" type="text" name="token" required autofocus autocomplete="off" spellcheck="false"
              placeholder="inv_... or https://.../_gyulab/share/invite/inv_..." class="input" />
            <span class="hint">Paste the invite token (<code>inv_...</code>) or the entire invite URL.</span>
          </div>
          <div class="field">
            <label for="gate-pin">Passcode <span class="opt">(Optional)</span></label>
            <input id="gate-pin" type="password" name="pin" autocomplete="one-time-code"
              placeholder="Leave blank if not required" class="input" />
            <span class="hint">Only needed if the project owner protected this link with a PIN.</span>
          </div>
          <button type="submit" class="btn">Verify &amp; Continue</button>
        </form>"""
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe_title} — GyuLab Protected Share</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
      background: radial-gradient(circle at top, #121521 0%, #070709 55%);
      color: #f4f4f5; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      padding: 20px;
    }}
    .card {{
      width: 100%; max-width: 430px; background: #111115; border: 1px solid #27272a;
      border-radius: 16px; padding: 28px; box-shadow: 0 24px 60px rgba(0, 0, 0, 0.65);
    }}
    .eyebrow {{
      display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 999px;
      border: 1px solid rgba(59, 130, 246, 0.35); background: rgba(59, 130, 246, 0.1);
      color: #93c5fd; font-family: ui-monospace, SFMono-Regular, monospace;
      font-size: 11px; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase;
      margin-bottom: 14px;
    }}
    h1 {{ margin: 0 0 8px; font-size: 19px; font-weight: 600; letter-spacing: -0.01em; color: #fafafa; }}
    .desc {{ margin: 0 0 20px; font-size: 13px; line-height: 1.55; color: #a1a1aa; }}
    .alert {{
      background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.35);
      color: #fca5a5; padding: 10px 12px; border-radius: 10px; font-size: 12.5px; margin-bottom: 16px;
    }}
    .form {{ display: flex; flex-direction: column; gap: 16px; }}
    .field {{ display: flex; flex-direction: column; gap: 6px; }}
    label {{ font-size: 12.5px; font-weight: 500; color: #e4e4e7; }}
    .req {{ color: #60a5fa; }}
    .opt {{ color: #71717a; font-weight: 400; font-size: 11.5px; }}
    .input {{
      height: 40px; width: 100%; border-radius: 9px; border: 1px solid #2e2e35;
      background: #09090b; color: #fafafa; padding: 0 12px;
      font-family: ui-monospace, SFMono-Regular, monospace; font-size: 13px;
      transition: border-color 0.15s, box-shadow 0.15s;
    }}
    .input::placeholder {{ color: #52525b; }}
    .input:focus {{
      outline: none; border-color: #3b82f6; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.22);
    }}
    .input:-webkit-autofill,
    .input:-webkit-autofill:hover,
    .input:-webkit-autofill:focus {{
      -webkit-text-fill-color: #fafafa !important;
      -webkit-box-shadow: 0 0 0 1000px #09090b inset !important;
      transition: background-color 5000s ease-in-out 0s;
    }}
    .hint {{ font-size: 11.5px; color: #71717a; line-height: 1.4; }}
    .hint code {{ color: #a1a1aa; font-family: ui-monospace, SFMono-Regular, monospace; }}
    .btn {{
      height: 40px; margin-top: 4px; border-radius: 9px; border: none;
      background: #3b82f6; color: #ffffff; font-weight: 600; font-size: 13.5px;
      cursor: pointer; transition: background 0.15s;
    }}
    .btn:hover {{ background: #2563eb; }}
  </style>
</head>
<body>
  <div class="card">
    <div class="eyebrow">
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
      GyuLab Access Gate
    </div>
    <h1>{safe_title}</h1>
    <p class="desc">{safe_msg}</p>
    {error_block}
    {form_html}
  </div>
</body>
</html>"""
