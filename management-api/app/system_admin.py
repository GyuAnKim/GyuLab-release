"""Phase 14 — Allowlisted System Package & Service Management with core protection and dependency-checked approval plans."""
import hashlib
import json
import os
import re
import secrets
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from . import core

PLAN_TTL_SECONDS = 900
APT_LOCK_TIMEOUT = 30
PKG_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]{1,80}$")

# Explicitly allowlisted operational utility packages (no core runtime/infra packages)
ALLOWED_PACKAGES = {
    "htop": "Interactive process viewer",
    "jq": "Command-line JSON processor",
    "tree": "Recursive directory tree viewer",
    "ncdu": "NCurses disk usage analyzer",
    "ripgrep": "Fast recursive text search tool",
    "unzip": "De-archiver for .zip files",
    "zip": "Archiver for .zip files",
    "vim": "Vi IMproved text editor",
    "nano": "Compact terminal text editor",
    "tmux": "Terminal multiplexer",
    "dnsutils": "DNS lookup utilities (dig/nslookup)",
    "traceroute": "Network packet route tracing utility",
    "iotop": "Disk I/O monitoring utility",
    "sysstat": "System performance statistics tools",
    "lsof": "List open files and sockets utility",
    "netcat-openbsd": "TCP/UDP network debugging utility",
}

# Core infrastructure packages that must never be removed or modified through the dashboard
PROTECTED_PACKAGE_EXACT = {
    "apt",
    "apt-utils",
    "base-files",
    "base-passwd",
    "bash",
    "bind9",
    "bind9-utils",
    "ca-certificates",
    "chrony",
    "containerd",
    "containerd.io",
    "coreutils",
    "cron",
    "curl",
    "dash",
    "dbus",
    "debianutils",
    "docker-ce",
    "docker-ce-cli",
    "docker-compose-plugin",
    "docker.io",
    "dpkg",
    "e2fsprogs",
    "findutils",
    "glibc-source",
    "grep",
    "gzip",
    "hostname",
    "init",
    "iproute2",
    "iptables",
    "libc6",
    "login",
    "logrotate",
    "mount",
    "nginx",
    "nginx-common",
    "openssl",
    "passwd",
    "sed",
    "sqlite3",
    "sudo",
    "tailscale",
    "tar",
    "ufw",
    "util-linux",
}

PROTECTED_PACKAGE_PREFIXES = (
    "linux-",
    "systemd",
    "libsystemd",
    "openssh-",
    "docker-",
    "containerd",
    "python3",
    "libpython3",
    "libc-",
    "libssl",
    "bind9",
    "nginx-",
    "libsqlite3",
    "libapt-",
    "grub-",
)

# Explicitly allowlisted non-critical services/timers that admins may start/stop/restart
ALLOWED_SERVICES = {
    "chrony.service": "NTP time synchronization daemon",
    "logrotate.timer": "Daily log rotation scheduler",
    "apt-daily.timer": "Daily APT metadata download timer",
    "apt-daily-upgrade.timer": "Daily APT unattended upgrade timer",
    "gyulab-retention.timer": "GyuLab backup & retention daily timer",
}

# Protected core services (read-only visibility only; mutations strictly refused)
PROTECTED_SERVICES = {
    "ssh.service": "OpenSSH remote administration daemon",
    "tailscaled.service": "Tailscale private mesh VPN daemon",
    "docker.service": "Docker container engine",
    "containerd.service": "containerd container runtime",
    "nginx.service": "Nginx TLS reverse proxy",
    "named.service": "BIND9 internal authoritative DNS",
    "ufw.service": "UFW host firewall",
    "gyulab-management-api.service": "GyuLab Management FastAPI server",
    "gyulab-management-worker.service": "GyuLab privileged Core Engine worker",
    "systemd-journald.service": "systemd journal logging daemon",
    "systemd-resolved.service": "systemd DNS resolver",
    "systemd-udevd.service": "systemd device manager",
    "dbus.service": "D-Bus system message bus",
}

SAFE_ENV = {
    "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    "HOME": "/root",
    "LC_ALL": "C.UTF-8",
    "DEBIAN_FRONTEND": "noninteractive",
}


def _utc_iso(ts):
    if not ts:
        return None
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat()


def initialize(connection_fn):
    with connection_fn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS system_action_plans(
            id TEXT PRIMARY KEY,
            actor_id TEXT NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            package_name TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            digest TEXT NOT NULL,
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL,
            used INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_sys_plans_expires ON system_action_plans(expires_at);
        """)


def is_protected_package(name):
    pkg = str(name or "").strip().lower()
    if pkg in PROTECTED_PACKAGE_EXACT:
        return True
    return any(pkg.startswith(prefix) for prefix in PROTECTED_PACKAGE_PREFIXES)


def _installed_packages_map():
    res = subprocess.run(
        ["dpkg-query", "-W", "-f=${Package}\t${Version}\t${Architecture}\t${db:Status-Abbrev}\t${binary:Summary}\n"],
        env=SAFE_ENV,
        text=True,
        capture_output=True,
        timeout=20,
    )
    if res.returncode != 0:
        raise core.CoreError("Failed to query installed system packages", 503)
    installed = {}
    for line in res.stdout.splitlines():
        parts = line.split("\t", 4)
        if len(parts) < 4:
            continue
        pkg, version, arch, status = parts[0].strip(), parts[1].strip(), parts[2].strip(), parts[3].strip()
        summary = parts[4].strip() if len(parts) > 4 else ""
        if not pkg or not status.startswith("ii"):
            continue
        installed[pkg] = {
            "name": pkg,
            "version": version,
            "architecture": arch,
            "status": "installed",
            "summary": summary[:180],
        }
    return installed


def _upgradable_map():
    res = subprocess.run(
        ["apt", "list", "--upgradable"],
        env=SAFE_ENV,
        text=True,
        capture_output=True,
        timeout=25,
    )
    upgradable = {}
    if res.returncode != 0:
        return upgradable
    for line in res.stdout.splitlines():
        # Example: curl/noble-updates 8.5.0-2ubuntu10.6 amd64 [upgradable from: 8.5.0-2ubuntu10.5]
        if "[upgradable" not in line or "/" not in line:
            continue
        pkg = line.split("/", 1)[0].strip()
        tokens = line.split()
        candidate = tokens[1].strip() if len(tokens) >= 2 else ""
        if pkg and candidate:
            upgradable[pkg] = candidate
    return upgradable


def list_packages(params=None):
    params = params or {}
    query = str(params.get("q") or "").strip().lower()[:120]
    scope = str(params.get("scope") or "all").strip().lower()
    if scope not in ("all", "allowed", "upgradable", "protected"):
        scope = "all"

    def load():
        return _installed_packages_map(), _upgradable_map()

    installed, upgradable = core.cached("system-packages-raw", 15, load)
    all_names = sorted(set(installed.keys()) | set(ALLOWED_PACKAGES.keys()))
    items = []
    for name in all_names:
        info = installed.get(name)
        is_allowed = name in ALLOWED_PACKAGES
        is_protected = is_protected_package(name)
        cand_ver = upgradable.get(name)
        if not info and not is_allowed:
            continue
        item = {
            "name": name,
            "installed": bool(info),
            "version": info["version"] if info else "",
            "candidateVersion": cand_ver or None,
            "upgradable": bool(info and cand_ver),
            "architecture": info["architecture"] if info else "",
            "summary": (info["summary"] if info else "") or ALLOWED_PACKAGES.get(name, ""),
            "allowed": is_allowed and not is_protected,
            "protected": is_protected,
        }
        items.append(item)

    if scope == "allowed":
        filtered = [i for i in items if i["allowed"]]
    elif scope == "upgradable":
        filtered = [i for i in items if i["upgradable"]]
    elif scope == "protected":
        filtered = [i for i in items if i["protected"]]
    else:
        filtered = items

    if query:
        filtered = [i for i in filtered if query in i["name"].lower() or query in i["summary"].lower()]

    # Sort allowed/upgradable items first in default view for usability
    filtered.sort(key=lambda i: (not i["allowed"], not i["upgradable"], not i["installed"], i["name"]))

    try:
        offset = int(params.get("offset", 0))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = int(params.get("limit", 50))
    except (TypeError, ValueError):
        limit = 50
    offset = max(0, offset)
    limit = max(1, min(limit, 200))

    return {
        "items": filtered[offset : offset + limit],
        "total": len(filtered),
        "offset": offset,
        "limit": limit,
        "counts": {
            "installed": len(installed),
            "allowed": sum(1 for i in items if i["allowed"]),
            "upgradable": sum(1 for i in items if i["upgradable"]),
            "protected": sum(1 for i in items if i["protected"]),
        },
        "allowlist": sorted(ALLOWED_PACKAGES.keys()),
    }


def _validate_package_action(action, package_name):
    if action not in ("install", "remove", "upgrade"):
        raise core.CoreError("Unsupported package action (use install, remove, or upgrade)", 422)
    pkg = str(package_name or "").strip().lower()
    if not PKG_NAME_RE.fullmatch(pkg):
        raise core.CoreError("Invalid package name format", 422)
    if is_protected_package(pkg):
        raise core.CoreError(f"Package '{pkg}' is a protected core system package and cannot be modified", 403)
    if pkg not in ALLOWED_PACKAGES:
        raise core.CoreError(f"Package '{pkg}' is not in the approved management allowlist", 403)
    return pkg


def _simulate_apt(action, pkg):
    cmd = ["apt-get", "-s", "-o", f"DPkg::Lock::Timeout={APT_LOCK_TIMEOUT}"]
    if action == "install":
        cmd.extend(["--no-install-recommends", "install", pkg])
    elif action == "upgrade":
        cmd.extend(["--only-upgrade", "--no-install-recommends", "install", pkg])
    else:
        cmd.extend(["remove", pkg])

    res = subprocess.run(cmd, env=SAFE_ENV, text=True, capture_output=True, timeout=45)
    output = (res.stdout or "") + "\n" + (res.stderr or "")
    if res.returncode != 0:
        err_line = next((ln.strip() for ln in reversed(output.splitlines()) if ln.strip().startswith(("E:", "Error:"))), "APT dependency simulation failed")
        raise core.CoreError(err_line[:240], 409)

    to_install = []
    to_remove = []
    to_upgrade = []
    for line in output.splitlines():
        s = line.strip()
        if s.startswith("Inst "):
            parts = s.split()
            name = parts[1] if len(parts) > 1 else ""
            if not name:
                continue
            if "(" in s and "[" in s:
                to_upgrade.append(name)
            else:
                to_install.append(name)
        elif s.startswith("Remv "):
            parts = s.split()
            name = parts[1] if len(parts) > 1 else ""
            if name:
                to_remove.append(name)

    protected_removed = sorted({p for p in to_remove if is_protected_package(p)})
    return {
        "toInstall": sorted(set(to_install)),
        "toRemove": sorted(set(to_remove)),
        "toUpgrade": sorted(set(to_upgrade)),
        "protectedRemovals": protected_removed,
        "safe": len(protected_removed) == 0,
        "rawPreview": "\n".join(output.splitlines()[:60]),
    }


def create_package_plan(connection_fn, actor, params):
    if not isinstance(params, dict) or set(params) - {"action", "package"}:
        raise core.CoreError("Unexpected package plan arguments", 422)
    action = str(params.get("action") or "").strip().lower()
    pkg = _validate_package_action(action, params.get("package"))

    installed = _installed_packages_map()
    if action == "install" and pkg in installed:
        raise core.CoreError(f"Package '{pkg}' is already installed", 409)
    if action in ("remove", "upgrade") and pkg not in installed:
        raise core.CoreError(f"Package '{pkg}' is not currently installed", 409)

    sim = _simulate_apt(action, pkg)
    if sim["protectedRemovals"]:
        raise core.CoreError(
            f"Operation blocked: would remove protected core package(s): {', '.join(sim['protectedRemovals'])}",
            409,
        )

    plan_id = secrets.token_urlsafe(24)
    now = time.time()
    expires_at = now + PLAN_TTL_SECONDS
    summary = {
        "action": action,
        "package": pkg,
        "currentVersion": installed[pkg]["version"] if pkg in installed else None,
        "dependencies": sim,
    }
    digest = hashlib.sha256(
        json.dumps(
            {
                "action": action,
                "package": pkg,
                "toInstall": sim["toInstall"],
                "toRemove": sim["toRemove"],
                "toUpgrade": sim["toUpgrade"],
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    with connection_fn() as db:
        db.execute("DELETE FROM system_action_plans WHERE expires_at<?", (now - 3600,))
        db.execute(
            """INSERT INTO system_action_plans(id, actor_id, actor, action, package_name, summary_json, digest, created_at, expires_at, used)
               VALUES (?,?,?,?,?,?,?,?,?,0)""",
            (plan_id, actor["id"], actor["email"], action, pkg, json.dumps(summary), digest, now, expires_at),
        )

    return {
        "planId": plan_id,
        "action": action,
        "package": pkg,
        "currentVersion": summary["currentVersion"],
        "dependencies": sim,
        "expiresAt": _utc_iso(expires_at),
        "confirmationPhrase": f"{action.upper()} {pkg}",
    }


def consume_and_apply_package_plan(connection_fn, actor_id, plan_id, confirmation):
    if not isinstance(plan_id, str) or not plan_id:
        raise core.CoreError("Missing approved plan ID", 422)
    now = time.time()
    with connection_fn() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM system_action_plans WHERE id=?", (plan_id,)).fetchone()
        if not row:
            raise core.CoreError("Approval plan not found; generate a fresh dependency plan", 404)
        if row["used"]:
            raise core.CoreError("Approval plan has already been executed", 409)
        if row["expires_at"] <= now:
            raise core.CoreError("Approval plan expired; generate a fresh dependency plan", 409)
        if row["actor_id"] != actor_id:
            raise core.CoreError("Approval plan must be executed by the administrator who reviewed it", 403)
        action = row["action"]
        pkg = row["package_name"]
        expected_phrase = f"{action.upper()} {pkg}"
        if confirmation != expected_phrase:
            raise core.CoreError(f"Type '{expected_phrase}' to confirm this package change", 422)
        _validate_package_action(action, pkg)

        # Re-simulate immediately before executing to verify dependency set did not drift
        fresh = _simulate_apt(action, pkg)
        if fresh["protectedRemovals"]:
            raise core.CoreError("Operation blocked: dependency check now touches protected packages", 409)
        fresh_digest = hashlib.sha256(
            json.dumps(
                {
                    "action": action,
                    "package": pkg,
                    "toInstall": fresh["toInstall"],
                    "toRemove": fresh["toRemove"],
                    "toUpgrade": fresh["toUpgrade"],
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        if fresh_digest != row["digest"]:
            raise core.CoreError("Dependency plan changed since approval; run a fresh dependency check", 409)
        db.execute("UPDATE system_action_plans SET used=1 WHERE id=?", (plan_id,))

    cmd = ["apt-get", "-y", "-o", f"DPkg::Lock::Timeout={APT_LOCK_TIMEOUT}"]
    if action == "install":
        cmd.extend(["--no-install-recommends", "install", pkg])
    elif action == "upgrade":
        cmd.extend(["--only-upgrade", "--no-install-recommends", "install", pkg])
    else:
        cmd.extend(["remove", pkg])

    res = subprocess.run(cmd, env=SAFE_ENV, text=True, capture_output=True, timeout=300)
    output = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
    core.clear_cache()
    if res.returncode != 0:
        err_line = next((ln.strip() for ln in reversed(output.splitlines()) if ln.strip()), f"APT {action} failed")
        raise core.CoreError(core.redact(err_line)[:240], 409)

    return {
        "action": action,
        "package": pkg,
        "message": f"Package '{pkg}' {action} completed successfully",
        "outputTail": "\n".join(output.splitlines()[-20:]),
    }


def _service_props(unit):
    res = subprocess.run(
        [
            "systemctl", "show", unit,
            "--property=Id,LoadState,ActiveState,SubState,UnitFileState,Description,MainPID,MemoryCurrent,ActiveEnterTimestamp",
        ],
        env=SAFE_ENV,
        text=True,
        capture_output=True,
        timeout=10,
    )
    props = {}
    if res.returncode == 0:
        for line in res.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                props[k.strip()] = v.strip()
    return props


def list_services():
    ordered = [(u, ALLOWED_SERVICES[u], True, False) for u in sorted(ALLOWED_SERVICES)]
    ordered.extend((u, PROTECTED_SERVICES[u], False, True) for u in sorted(PROTECTED_SERVICES))
    results = []
    for unit, desc, allowed, protected in ordered:
        props = _service_props(unit)
        mem_raw = props.get("MemoryCurrent", "")
        memory_mb = None
        if mem_raw.isdigit() and int(mem_raw) < (1 << 60):
            memory_mb = round(int(mem_raw) / (1024 * 1024), 1)
        pid_raw = props.get("MainPID", "0")
        pid = int(pid_raw) if pid_raw.isdigit() and int(pid_raw) > 0 else None
        results.append({
            "unit": unit,
            "description": props.get("Description") or desc,
            "loadState": props.get("LoadState", "unknown"),
            "activeState": props.get("ActiveState", "unknown"),
            "subState": props.get("SubState", "unknown"),
            "enabledState": props.get("UnitFileState", "unknown"),
            "activeSince": props.get("ActiveEnterTimestamp") or None,
            "pid": pid,
            "memoryMb": memory_mb,
            "allowed": allowed,
            "protected": protected,
        })
    return {
        "items": results,
        "counts": {
            "total": len(results),
            "active": sum(1 for r in results if r["activeState"] == "active"),
            "allowed": sum(1 for r in results if r["allowed"]),
            "protected": sum(1 for r in results if r["protected"]),
        },
    }


def validate_service_action(unit, action):
    unit_name = str(unit or "").strip()
    act = str(action or "").strip().lower()
    if act not in ("start", "stop", "restart"):
        raise core.CoreError("Unsupported service action (use start, stop, or restart)", 422)
    if unit_name in PROTECTED_SERVICES:
        raise core.CoreError(f"Service '{unit_name}' is protected and cannot be controlled from the dashboard", 403)
    if unit_name not in ALLOWED_SERVICES:
        raise core.CoreError(f"Service '{unit_name}' is not in the approved management allowlist", 403)
    return unit_name, act


def execute_service_action(unit, action):
    unit_name, act = validate_service_action(unit, action)
    res = subprocess.run(
        ["systemctl", act, unit_name],
        env=SAFE_ENV,
        text=True,
        capture_output=True,
        timeout=30,
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout or f"systemctl {act} failed").strip().splitlines()[-1]
        raise core.CoreError(core.redact(err)[:240], 409)
    props = _service_props(unit_name)
    return {
        "unit": unit_name,
        "action": act,
        "activeState": props.get("ActiveState", "unknown"),
        "subState": props.get("SubState", "unknown"),
        "message": f"Service '{unit_name}' {act} completed (now {props.get('ActiveState', 'unknown')})",
    }
