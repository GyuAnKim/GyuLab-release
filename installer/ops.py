"""Operational commands for a GyuLab host: status, doctor, backup, uninstall.

Designed around data preservation:
- ``status`` and ``doctor`` are strictly read-only and never emit credentials.
- ``backup`` snapshots application state and site configuration into a private
  directory outside the source replacement path.
- ``uninstall`` removes service units, Nginx configs, and code while preserving
  application data, projects, and backups by default. Purging user data
  requires an explicit confirmation phrase.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .install_engine import UNITS, _atomic_write_bytes, _default_runner, _target
from .version import INSTALL_SCHEMA_VERSION, RELEASE_VERSION


PURGE_CONFIRMATION = "DELETE-GYULAB-DATA"
PROVISION_LOCK_PATH = "/run/lock/gyulab-provision.lock"


def _write_state(root: Path, payload: dict) -> None:
    state_path = _target(root, "/var/lib/gyulab-install/state.json")
    state_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        state_path.parent.chmod(0o700)
    except OSError:
        pass
    _atomic_write_bytes(
        state_path,
        (json.dumps(payload, ensure_ascii=True, indent=2) + "\n").encode("utf-8"),
        mode=0o600,
    )


def _check_provision_lock(root: Path) -> None:
    lock_path = _target(root, PROVISION_LOCK_PATH)
    if not lock_path.exists():
        return
    try:
        import fcntl
    except ImportError:
        return
    with lock_path.open("r+") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Provisioning lock is currently held by an active job") from exc
        finally:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass


def _copy_clean_tree(src: Path, dst: Path) -> None:
    if src.is_symlink() or not src.is_dir():
        raise ValueError(f"Source directory missing or unsafe: {src}")
    dst.mkdir(parents=True, exist_ok=True)
    try:
        dst.chmod(0o755)
    except OSError:
        pass
    for item in sorted(src.rglob("*")):
        if item.is_symlink():
            raise ValueError(f"Refusing symlink in source tree: {item}")
        rel = item.relative_to(src)
        if "__pycache__" in rel.parts:
            continue
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            try:
                target.chmod(0o755)
            except OSError:
                pass
        elif item.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(item.read_bytes())
            try:
                target.chmod(0o644)
            except OSError:
                pass


def _swap_directory(live_dir: Path, staged_dir: Path, backup_dst: Path) -> None:
    if live_dir.exists():
        os.replace(live_dir, backup_dst)
    try:
        os.replace(staged_dir, live_dir)
    except BaseException:
        if backup_dst.exists() and not live_dir.exists():
            os.replace(backup_dst, live_dir)
        raise


def version(*, root: str | Path = "/") -> dict:
    root_path = Path(root)
    state = _read_state(root_path)
    return {
        "packageVersion": RELEASE_VERSION,
        "schemaVersion": INSTALL_SCHEMA_VERSION,
        "installedVersion": state.get("releaseVersion") if isinstance(state, dict) else None,
        "installedStatus": state.get("status") if isinstance(state, dict) else None,
    }


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _read_state(root: Path) -> dict | None:
    state_path = _target(root, "/var/lib/gyulab-install/state.json")
    if state_path.is_symlink() or not state_path.is_file():
        return None
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "corrupt"}


def status(*, root: str | Path = "/", check_services: bool = False, runner: Callable = _default_runner) -> dict:
    root_path = Path(root)
    state = _read_state(root_path)
    present = {
        "siteConfig": _target(root_path, "/etc/gyulab/site.json").is_file(),
        "managementCode": _target(root_path, "/opt/gyulab-management/app").is_dir(),
        "managementData": _target(root_path, "/var/lib/gyulab-management").is_dir(),
        "adminFrontend": _target(root_path, "/srv/projects/admin/public/index.html").is_file(),
        "nginxSslSnippet": _target(root_path, "/etc/nginx/snippets/gyulab-ssl.conf").is_file(),
    }
    services = {}
    if check_services:
        for unit in UNITS:
            try:
                result = runner(["systemctl", "is-active", unit], capture_output=True, text=True)
                services[unit] = (result.stdout or "active").strip() if result else "active"
            except (OSError, subprocess.CalledProcessError):
                services[unit] = "inactive"
    return {
        "installed": bool(state and state.get("status") == "installed"),
        "state": state,
        "paths": present,
        "services": services,
    }


def doctor(*, root: str | Path = "/") -> dict:
    root_path = Path(root)
    issues: list[str] = []
    state = _read_state(root_path)
    if not state:
        issues.append("Install state file is missing")
    elif state.get("status") != "installed":
        issues.append(f"Install state is not installed (status={state.get('status')})")

    required_files = (
        "/etc/gyulab/site.json",
        "/etc/gyulab/pki/rootCA.crt",
        "/etc/gyulab/pki/gyulab.crt",
        "/etc/gyulab/pki/gyulab.key",
        "/etc/nginx/snippets/gyulab-ssl.conf",
        "/etc/nginx/sites-available/gyulab-admin.conf",
        "/srv/projects/admin/public/index.html",
        "/srv/projects/admin/public/gyulab-config.js",
        "/opt/gyulab-management/requirements.txt",
    )
    for rel in required_files:
        path = _target(root_path, rel)
        if path.is_symlink() or not path.is_file():
            issues.append(f"Missing or unsafe file: {rel}")

    for unit in UNITS:
        for rel in (f"/etc/systemd/system/{unit}", f"/etc/systemd/system/{unit}.d/10-site.conf"):
            path = _target(root_path, rel)
            if path.is_symlink() or not path.is_file():
                issues.append(f"Missing systemd file: {rel}")

    site_path = _target(root_path, "/etc/gyulab/site.json")
    if site_path.is_file() and not site_path.is_symlink():
        try:
            site = json.loads(site_path.read_text(encoding="utf-8"))
            if not isinstance(site.get("internalDomain"), str) or not site["internalDomain"].strip():
                issues.append("Invalid internalDomain in /etc/gyulab/site.json")
        except (OSError, ValueError):
            issues.append("Unreadable /etc/gyulab/site.json")

    return {
        "healthy": not issues,
        "issueCount": len(issues),
        "issues": issues,
    }


def backup(
    *,
    root: str | Path = "/",
    backup_dir: str | Path | None = None,
) -> dict:
    root_path = Path(root)
    base = Path(backup_dir) if backup_dir else _target(root_path, "/var/lib/gyulab/backups")
    base.mkdir(parents=True, exist_ok=True)
    try:
        base.chmod(0o700)
    except OSError:
        pass
    snapshot = base / f"gyulab-backup-{_now_stamp()}"
    suffix = 1
    while snapshot.exists():
        snapshot = base / f"gyulab-backup-{_now_stamp()}-{suffix}"
        suffix += 1
    snapshot.mkdir(mode=0o700)

    copied: list[dict] = []
    sources = (
        ("etc/gyulab/site.json", _target(root_path, "/etc/gyulab/site.json")),
        ("var/lib/gyulab-install/state.json", _target(root_path, "/var/lib/gyulab-install/state.json")),
        ("var/lib/gyulab-management", _target(root_path, "/var/lib/gyulab-management")),
    )
    for rel, src in sources:
        if src.is_symlink() or not src.exists():
            continue
        dst = snapshot / rel
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            data = src.read_bytes()
            dst.write_bytes(data)
            copied.append({"path": rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        elif src.is_dir():
            for item in sorted(src.rglob("*")):
                if item.is_symlink() or not item.is_file():
                    continue
                item_rel = f"{rel}/{item.relative_to(src).as_posix()}"
                target = snapshot / item_rel
                target.parent.mkdir(parents=True, exist_ok=True)
                data = item.read_bytes()
                target.write_bytes(data)
                copied.append({"path": item_rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})

    manifest = {
        "schemaVersion": 1,
        "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fileCount": len(copied),
        "files": copied,
    }
    (snapshot / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "status": "backed_up",
        "snapshot": str(snapshot),
        "fileCount": len(copied),
    }


def uninstall(
    *,
    root: str | Path = "/",
    runner: Callable = _default_runner,
    purge_data: bool = False,
    confirm_purge: str = "",
) -> dict:
    if purge_data and confirm_purge != PURGE_CONFIRMATION:
        raise ValueError(f"Purging data requires confirm_purge={PURGE_CONFIRMATION!r}")

    root_path = Path(root)
    removed: list[str] = []

    for unit in UNITS:
        try:
            runner(["systemctl", "disable", "--now", unit])
        except Exception:
            pass

    code_and_config_paths = [
        "/opt/gyulab-management",
        "/srv/projects/admin/public",
        "/etc/nginx/snippets/gyulab-ssl.conf",
        "/etc/bind/gyulab",
        "/etc/gyulab/site.json",
    ]
    for unit in UNITS:
        code_and_config_paths.append(f"/etc/systemd/system/{unit}")
        code_and_config_paths.append(f"/etc/systemd/system/{unit}.d")

    for site_dir in ("/etc/nginx/sites-enabled", "/etc/nginx/sites-available"):
        directory = _target(root_path, site_dir)
        if directory.is_dir():
            for entry in sorted(directory.iterdir()):
                if entry.name.startswith("gyulab-") and entry.name.endswith(".conf"):
                    code_and_config_paths.append(f"{site_dir}/{entry.name}")

    for rel in code_and_config_paths:
        path = _target(root_path, rel)
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
            removed.append(rel)
        elif path.is_dir():
            shutil.rmtree(path)
            removed.append(rel)

    preserved = [
        "/var/lib/gyulab-management",
        "/var/lib/gyulab/backups",
        "/etc/gyulab/pki",
        "/srv/projects",
    ]
    purged: list[str] = []
    if purge_data:
        for rel in ("/var/lib/gyulab-management", "/etc/gyulab/pki"):
            path = _target(root_path, rel)
            if path.is_dir():
                shutil.rmtree(path)
                purged.append(rel)
        preserved = [p for p in preserved if p not in purged]

    state_path = _target(root_path, "/var/lib/gyulab-install/state.json")
    if state_path.is_file() and not state_path.is_symlink():
        state_path.unlink(missing_ok=True)

    try:
        runner(["systemctl", "daemon-reload"])
    except Exception:
        pass

    return {
        "status": "uninstalled",
        "removed": removed,
        "preservedData": preserved,
        "purgedData": purged,
    }


def update(
    source_dir: str | Path,
    *,
    root: str | Path = "/",
    runner: Callable = _default_runner,
    target_version: str = RELEASE_VERSION,
    lock_check_fn: Callable[[Path], None] | None = None,
) -> dict:
    """Atomically update API code and frontend while preserving user data.

    Creates a pre-update data backup and a separate code rollback snapshot.
    If dependency installation or service restart fails, code and frontend
    are automatically restored from the rollback snapshot without touching
    ``/var/lib/gyulab-management`` user data.
    """
    root_path = Path(root)
    source_path = Path(source_dir)
    state = _read_state(root_path)
    if not state or state.get("status") != "installed":
        raise RuntimeError("Cannot update: no healthy GyuLab installation found")

    (lock_check_fn or _check_provision_lock)(root_path)

    api_src = source_path / "management-api" / "app"
    req_src = source_path / "management-api" / "requirements.txt"
    frontend_dist = source_path / "frontend" / "dist"
    if not api_src.is_dir() or not req_src.is_file():
        raise ValueError("management-api source files are missing")
    if not frontend_dist.is_dir() or not (frontend_dist / "index.html").is_file():
        raise ValueError("Built frontend/dist directory is missing")

    app_root = _target(root_path, "/opt/gyulab-management")
    live_app = app_root / "app"
    live_req = app_root / "requirements.txt"
    live_public = _target(root_path, "/srv/projects/admin/public")
    if not live_app.is_dir() or not live_public.is_dir():
        raise RuntimeError("Installed code or frontend directory is missing")

    data_backup = backup(root=root_path)

    releases_dir = _target(root_path, "/var/lib/gyulab-install/releases")
    releases_dir.mkdir(parents=True, exist_ok=True)
    try:
        releases_dir.chmod(0o700)
    except OSError:
        pass
    stamp = _now_stamp()
    rollback_dir = releases_dir / f"rollback-{stamp}"
    suffix = 1
    while rollback_dir.exists():
        rollback_dir = releases_dir / f"rollback-{stamp}-{suffix}"
        suffix += 1
    rollback_dir.mkdir(mode=0o700)

    previous_version = state.get("releaseVersion") or RELEASE_VERSION
    previous_req_bytes = live_req.read_bytes() if live_req.is_file() else b""
    (rollback_dir / "requirements.txt").write_bytes(previous_req_bytes)
    (rollback_dir / "metadata.json").write_text(
        json.dumps(
            {
                "schemaVersion": INSTALL_SCHEMA_VERSION,
                "previousVersion": previous_version,
                "targetVersion": target_version,
                "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "dataBackup": data_backup["snapshot"],
            },
            ensure_ascii=True,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    staged_app = app_root / f".app-next-{stamp}"
    staged_public = live_public.parent / f".public-next-{stamp}"
    swapped_app = False
    swapped_public = False
    try:
        _copy_clean_tree(api_src, staged_app)
        _copy_clean_tree(frontend_dist, staged_public)
        # Preserve rendered installation site config inside admin frontend.
        site_js = live_public / "gyulab-config.js"
        if site_js.is_file() and not site_js.is_symlink():
            (staged_public / "gyulab-config.js").write_bytes(site_js.read_bytes())

        _swap_directory(live_app, staged_app, rollback_dir / "app")
        swapped_app = True
        _atomic_write_bytes(live_req, req_src.read_bytes(), mode=0o644)

        _swap_directory(live_public, staged_public, rollback_dir / "public")
        swapped_public = True

        runner([
            str(app_root / "venv/bin/python"), "-m", "pip", "install",
            "--disable-pip-version-check", "--no-cache-dir",
            "-r", str(live_req),
        ])
        runner(["systemctl", "restart", *UNITS])
        runner(["systemctl", "reload-or-restart", "nginx"])

        updated_state = {
            **state,
            "releaseVersion": target_version,
            "previousVersion": previous_version,
            "lastRollbackSnapshot": str(rollback_dir),
            "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        _write_state(root_path, updated_state)
        return {
            "status": "updated",
            "previousVersion": previous_version,
            "releaseVersion": target_version,
            "dataBackup": data_backup["snapshot"],
            "rollbackSnapshot": str(rollback_dir),
        }
    except BaseException:
        if staged_app.exists():
            shutil.rmtree(staged_app, ignore_errors=True)
        if staged_public.exists():
            shutil.rmtree(staged_public, ignore_errors=True)
        if swapped_app and (rollback_dir / "app").is_dir():
            shutil.rmtree(live_app, ignore_errors=True)
            shutil.copytree(rollback_dir / "app", live_app)
            if previous_req_bytes:
                _atomic_write_bytes(live_req, previous_req_bytes, mode=0o644)
        if swapped_public and (rollback_dir / "public").is_dir():
            shutil.rmtree(live_public, ignore_errors=True)
            shutil.copytree(rollback_dir / "public", live_public)
        if swapped_app or swapped_public:
            for unit in UNITS:
                try:
                    runner(["systemctl", "restart", unit])
                except Exception:
                    pass
            try:
                runner(["systemctl", "reload", "nginx"])
            except Exception:
                pass
        raise


def rollback(
    *,
    root: str | Path = "/",
    snapshot: str | Path | None = None,
    runner: Callable = _default_runner,
    lock_check_fn: Callable[[Path], None] | None = None,
) -> dict:
    """Restore code and frontend from a saved rollback snapshot.

    Application data in ``/var/lib/gyulab-management`` is intentionally
    untouched; data restoration is a separate procedure.
    """
    root_path = Path(root)
    state = _read_state(root_path)
    if not state or state.get("status") != "installed":
        raise RuntimeError("Cannot rollback: no healthy GyuLab installation found")

    (lock_check_fn or _check_provision_lock)(root_path)

    if snapshot:
        snap_dir = Path(snapshot)
    else:
        recorded = state.get("lastRollbackSnapshot")
        if not recorded:
            raise RuntimeError("No rollback snapshot is recorded")
        snap_dir = Path(recorded)

    meta_path = snap_dir / "metadata.json"
    if not snap_dir.is_dir() or not meta_path.is_file() or not (snap_dir / "app").is_dir() or not (snap_dir / "public").is_dir():
        raise RuntimeError(f"Invalid or incomplete rollback snapshot: {snap_dir}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    app_root = _target(root_path, "/opt/gyulab-management")
    live_app = app_root / "app"
    live_req = app_root / "requirements.txt"
    live_public = _target(root_path, "/srv/projects/admin/public")

    stamp = _now_stamp()
    staged_app = app_root / f".app-rollback-{stamp}"
    staged_public = live_public.parent / f".public-rollback-{stamp}"
    discarded_app = app_root / f".app-discard-{stamp}"
    discarded_public = live_public.parent / f".public-discard-{stamp}"
    try:
        _copy_clean_tree(snap_dir / "app", staged_app)
        _copy_clean_tree(snap_dir / "public", staged_public)
        _swap_directory(live_app, staged_app, discarded_app)
        _swap_directory(live_public, staged_public, discarded_public)
        if (snap_dir / "requirements.txt").is_file():
            _atomic_write_bytes(live_req, (snap_dir / "requirements.txt").read_bytes(), mode=0o644)
        runner(["systemctl", "restart", *UNITS])
        runner(["systemctl", "reload-or-restart", "nginx"])
    finally:
        shutil.rmtree(discarded_app, ignore_errors=True)
        shutil.rmtree(discarded_public, ignore_errors=True)

    restored_version = meta.get("previousVersion") or RELEASE_VERSION
    _write_state(
        root_path,
        {
            **state,
            "releaseVersion": restored_version,
            "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    )
    return {
        "status": "rolled_back",
        "releaseVersion": restored_version,
        "snapshot": str(snap_dir),
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("version", help="Show package and installed GyuLab versions")
    sub.add_parser("status", help="Show GyuLab installation status")
    sub.add_parser("doctor", help="Check installed files and configuration integrity")
    b = sub.add_parser("backup", help="Create a protected snapshot of site config and state")
    b.add_argument("--output-dir", default=None, help="Optional backup base directory")
    upd = sub.add_parser("update", help="Atomically update GyuLab code and frontend")
    upd.add_argument("source_dir", help="Path to the new GyuLab source directory")
    rb = sub.add_parser("rollback", help="Roll back code and frontend to a previous snapshot")
    rb.add_argument("--snapshot", default=None, help="Optional rollback snapshot path")
    u = sub.add_parser("uninstall", help="Remove GyuLab services and code (preserves data by default)")
    u.add_argument("--purge-data", action="store_true", help="Also delete application data and PKI")
    u.add_argument("--confirm-purge", default="", help=f"Must equal {PURGE_CONFIRMATION} when purging")

    args = parser.parse_args(argv)
    if args.command == "version":
        print(json.dumps(version(), indent=2, ensure_ascii=False))
    elif args.command == "status":
        print(json.dumps(status(check_services=True), indent=2, ensure_ascii=False))
    elif args.command == "doctor":
        report = doctor()
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if not report["healthy"]:
            raise SystemExit(1)
    elif args.command == "backup":
        print(json.dumps(backup(backup_dir=args.output_dir), indent=2, ensure_ascii=False))
    elif args.command == "update":
        print(json.dumps(update(args.source_dir), indent=2, ensure_ascii=False))
    elif args.command == "rollback":
        print(json.dumps(rollback(snapshot=args.snapshot), indent=2, ensure_ascii=False))
    elif args.command == "uninstall":
        print(json.dumps(
            uninstall(purge_data=args.purge_data, confirm_purge=args.confirm_purge),
            indent=2,
            ensure_ascii=False,
        ))


if __name__ == "__main__":
    main(sys.argv[1:])
