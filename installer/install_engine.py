"""Staged host installation engine for GyuLab with conflict checks and rollback.

Applies a verified staging directory (from ``installer.prepare``) onto a target
Ubuntu host root. All mutations are tracked in a root-protected state file
without recording credentials, tokens, or private keys. On failure, only paths
created during the failed run are rolled back so existing data is preserved.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from .preflight import inspect as preflight_inspect
from .render_config import load_settings
from .verify_stage import verify as verify_stage_dir
from .version import INSTALL_SCHEMA_VERSION, RELEASE_VERSION


STATE_SCHEMA_VERSION = INSTALL_SCHEMA_VERSION
SERVICE_USER = "gyulab-management"
UNITS = (
    "gyulab-management-worker.service",
    "gyulab-management-api.service",
)


class InstallError(RuntimeError):
    """Base error for host installation failures."""


class InstallConflictError(InstallError):
    """Raised when an existing installation or conflicting path is detected."""


class InstallPreflightError(InstallError):
    """Raised when host preflight reports one or more blockers."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_bytes(path: Path, data: bytes, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".gyulab-install-", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        try:
            tmp_path.chmod(mode)
        except OSError:
            pass
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _default_runner(cmd: Iterable[str], **kwargs):
    return subprocess.run([str(part) for part in cmd], check=True, **kwargs)


def _target(root: Path, absolute_posix: str) -> Path:
    return root / absolute_posix.lstrip("/")


class InstallTransaction:
    """Tracks files and directories created during a single install attempt."""

    def __init__(self, root: Path, state_path: Path, settings: dict, runner: Callable):
        self.root = root
        self.state_path = state_path
        self.settings = settings
        self.runner = runner
        self.created_files: list[Path] = []
        self.created_dirs: list[Path] = []
        self.started_units: list[str] = []
        self.completed_steps: list[str] = []

    def record_state(self, status: str, step: str, error_type: str | None = None) -> None:
        payload = {
            "schemaVersion": STATE_SCHEMA_VERSION,
            "releaseVersion": RELEASE_VERSION,
            "status": status,
            "step": step,
            "completedSteps": list(self.completed_steps),
            "serverId": self.settings["serverId"],
            "internalDomain": self.settings["internalDomain"],
            "adminHost": self.settings["adminHost"],
            "updatedAt": _now_iso(),
        }
        if error_type:
            payload["errorType"] = error_type
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.state_path.parent.chmod(0o700)
        except OSError:
            pass
        _atomic_write_bytes(
            self.state_path,
            (json.dumps(payload, ensure_ascii=True, indent=2) + "\n").encode("utf-8"),
            mode=0o600,
        )

    def ensure_dir(self, path: Path, mode: int = 0o755) -> None:
        missing = []
        cursor = path
        while not cursor.exists() and cursor != self.root and cursor != cursor.parent:
            missing.append(cursor)
            cursor = cursor.parent
        path.mkdir(parents=True, exist_ok=True)
        for created in reversed(missing):
            self.created_dirs.append(created)
        try:
            path.chmod(mode)
        except OSError:
            pass

    def write_file(self, path: Path, data: bytes, mode: int = 0o644) -> None:
        if path.exists() or path.is_symlink():
            raise InstallConflictError(f"Refusing to overwrite existing path: {path}")
        self.ensure_dir(path.parent, mode=0o755)
        _atomic_write_bytes(path, data, mode=mode)
        self.created_files.append(path)

    def copy_file(self, src: Path, dst: Path, mode: int = 0o644) -> None:
        if src.is_symlink() or not src.is_file():
            raise InstallError(f"Source file missing or unsafe: {src}")
        self.write_file(dst, src.read_bytes(), mode=mode)

    def copy_tree(self, src: Path, dst: Path, file_mode: int = 0o644, dir_mode: int = 0o755) -> None:
        if src.is_symlink() or not src.is_dir():
            raise InstallError(f"Source directory missing or unsafe: {src}")
        if dst.exists() or dst.is_symlink():
            raise InstallConflictError(f"Refusing to overwrite existing directory: {dst}")
        self.ensure_dir(dst, mode=dir_mode)
        for item in sorted(src.rglob("*")):
            if item.is_symlink():
                raise InstallError(f"Refusing symlink in source tree: {item}")
            rel = item.relative_to(src)
            if "__pycache__" in rel.parts:
                continue
            target = dst / rel
            if item.is_dir():
                self.ensure_dir(target, mode=dir_mode)
            elif item.is_file():
                self.write_file(target, item.read_bytes(), mode=file_mode)

    def create_symlink(self, link_path: Path, target_str: str) -> None:
        if link_path.exists() or link_path.is_symlink():
            raise InstallConflictError(f"Refusing to overwrite existing link: {link_path}")
        self.ensure_dir(link_path.parent, mode=0o755)
        link_path.symlink_to(target_str)
        self.created_files.append(link_path)

    def rollback(self) -> None:
        for unit in reversed(self.started_units):
            try:
                self.runner(["systemctl", "disable", "--now", unit])
            except Exception:
                pass
        for path in reversed(self.created_files):
            try:
                if path.is_symlink() or path.is_file():
                    path.unlink(missing_ok=True)
            except OSError:
                pass
        for directory in reversed(self.created_dirs):
            try:
                if directory.is_dir() and not any(directory.iterdir()):
                    directory.rmdir()
            except OSError:
                pass


def _conflict_paths(root: Path, nginx_sites: list[str]) -> list[Path]:
    paths = [
        _target(root, "/opt/gyulab-management"),
        _target(root, "/etc/gyulab/site.json"),
        _target(root, "/etc/gyulab/pki/gyulab.crt"),
        _target(root, "/etc/gyulab/pki/gyulab.key"),
        _target(root, "/etc/bind/gyulab/private-zone.db"),
        _target(root, "/etc/nginx/snippets/gyulab-ssl.conf"),
    ]
    for unit in UNITS:
        paths.append(_target(root, f"/etc/systemd/system/{unit}"))
    for site in nginx_sites:
        paths.append(_target(root, f"/etc/nginx/sites-available/{site}"))
        paths.append(_target(root, f"/etc/nginx/sites-enabled/{site}"))
    return paths


def apply_install(
    config_path: str | Path,
    stage_dir: str | Path,
    source_dir: str | Path,
    *,
    root: str | Path = "/",
    runner: Callable = _default_runner,
    preflight_fn: Callable | None = None,
    verify_stage_fn: Callable | None = None,
    run_bootstrap_admin: bool = True,
    enable_symlinks: bool = True,
) -> dict:
    """Apply a prepared GyuLab installation stage to ``root``."""
    settings = load_settings(config_path)
    if not settings["privateAddress"]:
        raise InstallError("A stable privateAddress is required before host installation")

    root_path = Path(root)
    stage_path = Path(stage_dir)
    source_path = Path(source_dir)
    state_path = _target(root_path, "/var/lib/gyulab-install/state.json")

    if state_path.is_file() and not state_path.is_symlink():
        try:
            existing = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise InstallConflictError("Existing install state file is unreadable") from exc
        if (
            existing.get("status") == "installed"
            and existing.get("serverId") == settings["serverId"]
            and existing.get("internalDomain") == settings["internalDomain"]
            and existing.get("adminHost") == settings["adminHost"]
        ):
            return {
                "status": "already_installed",
                "adminUrl": f"https://{settings['adminHost']}",
                "serverId": settings["serverId"],
                "stateFile": str(state_path),
            }
        if existing.get("status") == "installed":
            raise InstallConflictError("Another GyuLab installation is already present on this host")

    (verify_stage_fn or verify_stage_dir)(config_path, stage_path)

    report = (preflight_fn or preflight_inspect)(settings)
    if report.get("blockers"):
        raise InstallPreflightError("Host preflight reported blockers; no host changes were made")

    rendered_dir = stage_path / "rendered"
    pki_dir = stage_path / "pki"
    nginx_sites = sorted(
        p.name for p in (rendered_dir / "nginx").iterdir()
        if p.is_file() and p.suffix == ".conf"
    )

    for candidate in _conflict_paths(root_path, nginx_sites):
        if candidate.exists() or candidate.is_symlink():
            raise InstallConflictError(f"Conflicting existing path detected: {candidate}")

    # Verify required source artifacts before starting mutations.
    api_src = source_path / "management-api" / "app"
    req_src = source_path / "management-api" / "requirements.txt"
    frontend_dist = source_path / "frontend" / "dist"
    if not api_src.is_dir() or not req_src.is_file():
        raise InstallError("management-api source files are missing")
    if not frontend_dist.is_dir() or not (frontend_dist / "index.html").is_file():
        raise InstallError("Built frontend/dist directory is missing")

    tx = InstallTransaction(root_path, state_path, settings, runner)
    current_step = "init"
    try:
        current_step = "create_service_account"
        tx.record_state("in_progress", current_step)
        runner([
            "useradd", "--system", "--user-group",
            "--home-dir", "/var/lib/gyulab-management",
            "--shell", "/usr/sbin/nologin",
            SERVICE_USER,
        ])
        tx.completed_steps.append(current_step)

        current_step = "install_directories"
        tx.record_state("in_progress", current_step)
        tx.ensure_dir(_target(root_path, "/var/lib/gyulab-management"), mode=0o700)
        tx.ensure_dir(_target(root_path, "/var/lib/gyulab/backups"), mode=0o700)
        tx.ensure_dir(_target(root_path, "/srv/projects"), mode=0o755)
        tx.ensure_dir(_target(root_path, "/etc/gyulab/pki"), mode=0o700)
        tx.ensure_dir(_target(root_path, "/etc/bind/gyulab"), mode=0o755)
        tx.completed_steps.append(current_step)

        current_step = "install_pki"
        tx.record_state("in_progress", current_step)
        for cert_name, mode in (
            ("rootCA.crt", 0o644),
            ("gyulab.crt", 0o644),
            ("rootCA.key", 0o600),
            ("gyulab.key", 0o600),
        ):
            tx.copy_file(pki_dir / cert_name, _target(root_path, f"/etc/gyulab/pki/{cert_name}"), mode=mode)
        tx.completed_steps.append(current_step)

        current_step = "install_site_config"
        tx.record_state("in_progress", current_step)
        tx.copy_file(
            rendered_dir / "etc/gyulab/site.json",
            _target(root_path, "/etc/gyulab/site.json"),
            mode=0o644,
        )
        tx.completed_steps.append(current_step)

        current_step = "install_core_and_api"
        tx.record_state("in_progress", current_step)
        app_root = _target(root_path, "/opt/gyulab-management")
        tx.copy_tree(api_src, app_root / "app", file_mode=0o644, dir_mode=0o755)
        tx.copy_file(req_src, app_root / "requirements.txt", mode=0o644)
        tx.copy_file(pki_dir / "rootCA.crt", app_root / "rootCA.crt", mode=0o644)
        venv_dir = app_root / "venv"
        runner(["python3", "-m", "venv", str(venv_dir)])
        runner([
            str(venv_dir / "bin" / "python"), "-m", "pip", "install",
            "--disable-pip-version-check", "--no-cache-dir",
            "-r", str(app_root / "requirements.txt"),
        ])
        # Ensure root-owned venv is readable/executable by the unprivileged service user.
        if venv_dir.is_dir():
            for dirpath, _dirnames, filenames in os.walk(venv_dir):
                try:
                    os.chmod(dirpath, 0o755)
                except OSError:
                    pass
                for fname in filenames:
                    fpath = Path(dirpath) / fname
                    if not fpath.is_symlink():
                        try:
                            fpath.chmod(0o755 if fpath.stat().st_mode & 0o100 else 0o644)
                        except OSError:
                            pass
        tx.completed_steps.append(current_step)

        current_step = "install_frontend"
        tx.record_state("in_progress", current_step)
        admin_public = _target(root_path, "/srv/projects/admin/public")
        tx.copy_tree(frontend_dist, admin_public, file_mode=0o644, dir_mode=0o755)
        config_js_dst = admin_public / "gyulab-config.js"
        config_js_bytes = (rendered_dir / "frontend/gyulab-config.js").read_bytes()
        _atomic_write_bytes(config_js_dst, config_js_bytes, mode=0o644)
        if config_js_dst not in tx.created_files:
            tx.created_files.append(config_js_dst)
        tx.completed_steps.append(current_step)

        current_step = "install_dns"
        tx.record_state("in_progress", current_step)
        zone_dst = _target(root_path, "/etc/bind/gyulab/private-zone.db")
        named_dst = _target(root_path, "/etc/bind/gyulab/named.conf.gyulab")
        tx.copy_file(rendered_dir / "network/private-zone.db", zone_dst, mode=0o644)
        tx.copy_file(rendered_dir / "network/named.conf.gyulab", named_dst, mode=0o644)
        runner(["named-checkzone", settings["internalDomain"], str(zone_dst)])
        tx.completed_steps.append(current_step)

        current_step = "install_nginx"
        tx.record_state("in_progress", current_step)
        tx.copy_file(
            rendered_dir / "nginx/snippets/gyulab-ssl.conf",
            _target(root_path, "/etc/nginx/snippets/gyulab-ssl.conf"),
            mode=0o644,
        )
        for site in nginx_sites:
            avail = _target(root_path, f"/etc/nginx/sites-available/{site}")
            tx.copy_file(rendered_dir / "nginx" / site, avail, mode=0o644)
            if enable_symlinks:
                enabled = _target(root_path, f"/etc/nginx/sites-enabled/{site}")
                tx.create_symlink(enabled, f"/etc/nginx/sites-available/{site}")
        runner(["nginx", "-t"])
        tx.completed_steps.append(current_step)

        current_step = "install_systemd"
        tx.record_state("in_progress", current_step)
        for unit in UNITS:
            tx.copy_file(
                rendered_dir / "systemd" / unit,
                _target(root_path, f"/etc/systemd/system/{unit}"),
                mode=0o644,
            )
            tx.copy_file(
                rendered_dir / "systemd" / f"{unit}.d" / "10-site.conf",
                _target(root_path, f"/etc/systemd/system/{unit}.d/10-site.conf"),
                mode=0o644,
            )
        runner(["systemctl", "daemon-reload"])
        tx.completed_steps.append(current_step)

        if run_bootstrap_admin:
            current_step = "bootstrap_admin"
            tx.record_state("in_progress", current_step)
            runner(
                [
                    "runuser", "-u", SERVICE_USER, "--",
                    str(app_root / "venv/bin/python"), "-m", "app.cli", "bootstrap-admin",
                ],
                cwd=str(app_root),
                env={
                    **os.environ,
                    "GYULAB_API_STATE": str(_target(root_path, "/var/lib/gyulab-management")),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            )
            tx.completed_steps.append(current_step)

        current_step = "start_services"
        tx.record_state("in_progress", current_step)
        for unit in UNITS:
            runner(["systemctl", "enable", "--now", unit])
            tx.started_units.append(unit)
        runner(["systemctl", "enable", "nginx"])
        runner(["systemctl", "reload-or-restart", "nginx"])
        tx.completed_steps.append(current_step)

        tx.record_state("installed", "complete")
        return {
            "status": "installed",
            "adminUrl": f"https://{settings['adminHost']}",
            "serverId": settings["serverId"],
            "completedSteps": list(tx.completed_steps),
            "stateFile": str(state_path),
        }
    except BaseException as exc:
        tx.rollback()
        tx.record_state("rolled_back", current_step, error_type=type(exc).__name__)
        raise


def main(argv: list[str] | None = None) -> None:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", help="Path to site-settings.json")
    parser.add_argument("stage", help="Path to prepared staging directory")
    parser.add_argument("source", help="Path to GyuLab source directory")
    parser.add_argument("--skip-bootstrap-admin", action="store_true", help="Skip interactive bootstrap-admin step")
    args = parser.parse_args(argv)
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        raise SystemExit("Host installation must be run as root.")
    try:
        result = apply_install(
            args.config,
            args.stage,
            args.source,
            run_bootstrap_admin=not args.skip_bootstrap_admin,
        )
    except (InstallError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Installation failed ({type(exc).__name__}): {exc}") from exc
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
