"""Read-only host conflict report for a prospective GyuLab installation.

This is not an installer or a supported-OS certification. It never invokes
package managers, systemctl, Docker, Nginx, or the privileged worker.
"""

from __future__ import annotations

import json
import platform
import shutil
import sys
from pathlib import Path

from .render_config import load_settings


MANAGED_PATHS = (
    "etc/gyulab",
    "etc/nginx/sites-available/gyulab",
    "etc/nginx/sites-available/gyulab-developer-portal",
    "etc/nginx/sites-available/gyulab-showcase",
    "etc/systemd/system/gyulab-management-api.service",
    "etc/systemd/system/gyulab-management-worker.service",
    "opt/gyulab-management",
    "var/lib/gyulab",
    "var/lib/gyulab-management",
)
SHARED_PATHS = ("srv/projects", "srv/scripts", "etc/nginx", "etc/bind")
STORAGE_PATHS = (
    "var/lib/gyulab", "var/lib/gyulab-management", "var/lib/docker",
    "srv/projects", "srv/backups", "opt/gyulab-management",
)
MANAGED_GLOBS = ("etc/nginx/sites-available/gyulab*", "etc/systemd/system/gyulab*")
TOOLS = ("python3", "systemctl", "docker", "nginx", "git", "openssl")
SUPPORTED_UBUNTU = frozenset({"24.04"})
SUPPORTED_ARCHITECTURES = frozenset({"x86_64", "aarch64"})
MINIMUM_FREE_BYTES = 20 * 1024**3


def _os_release(path):
    result = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" not in line or line.startswith("#"):
                continue
            name, value = line.split("=", 1)
            if name in ("ID", "VERSION_ID"):
                result[name] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return result


def _tcp_listeners(proc_root):
    ports = set()
    inspected = 0
    for name in ("tcp", "tcp6"):
        try:
            lines = (proc_root / "net" / name).read_text(encoding="ascii").splitlines()
        except OSError:
            continue
        inspected += 1
        for line in lines[1:]:
            fields = line.split()
            if len(fields) < 4 or fields[3] != "0A":
                continue
            try:
                ports.add(int(fields[1].rsplit(":", 1)[1], 16))
            except (IndexError, ValueError):
                continue
    return ports, bool(inspected)


def _storage_paths(root):
    """Report the existing ancestor that would hold each planned install path."""
    result = {}
    for relative in STORAGE_PATHS:
        probe = root / relative
        while not probe.exists() and not probe.is_symlink() and probe != root:
            probe = probe.parent
        try:
            disk = shutil.disk_usage(probe)
            device = probe.stat().st_dev
            ancestor = probe.relative_to(root)
            result["/" + relative] = {
                "probedAncestor": "/" + ancestor.as_posix() if ancestor.parts else "/",
                "deviceId": device,
                "totalBytes": disk.total,
                "freeBytes": disk.free,
            }
        except OSError:
            result["/" + relative] = None
    return result


def _separate_storage_paths(root_device, storage_paths):
    return sorted(path for path, info in storage_paths.items()
                  if info is not None and info["deviceId"] != root_device)


def inspect(settings, root=Path("/"), proc_root=Path("/proc"), *, system=None, machine=None, which=None):
    root = Path(root)
    proc_root = Path(proc_root)
    system = platform.system() if system is None else system
    machine = platform.machine() if machine is None else machine
    which = shutil.which if which is None else which
    os_info = _os_release(root / "etc/os-release")
    blockers = []
    if system != "Linux" or os_info.get("ID") != "ubuntu":
        blockers.append("Host is not confirmed as Ubuntu Linux")
    if os_info.get("VERSION_ID") not in SUPPORTED_UBUNTU:
        blockers.append("Ubuntu version is outside the tested installation profile")
    if machine not in SUPPORTED_ARCHITECTURES:
        blockers.append("CPU architecture is outside the installation profile")

    existing_managed = {"/" + path for path in MANAGED_PATHS if (root / path).exists() or (root / path).is_symlink()}
    for pattern in MANAGED_GLOBS:
        existing_managed.update("/" + path.relative_to(root).as_posix() for path in root.glob(pattern))
    existing_managed = sorted(existing_managed)
    existing_shared = ["/" + path for path in SHARED_PATHS if (root / path).exists() or (root / path).is_symlink()]
    if existing_managed:
        blockers.append("Existing GyuLab-managed paths require operator inspection")

    needed_ports = {80, 443, 8001}
    if settings["developerHost"]:
        needed_ports.add(18785)
    if settings["showcaseHost"]:
        needed_ports.add(18788)
    listening, inspected = _tcp_listeners(proc_root)
    occupied = sorted(needed_ports & listening)
    if not inspected:
        blockers.append("TCP listener state could not be inspected")
    if occupied:
        blockers.append("A required TCP port already has a listener")

    try:
        free_bytes = shutil.disk_usage(root).free
    except OSError:
        free_bytes = None
        blockers.append("Free disk space could not be inspected")
    if free_bytes is not None and free_bytes < MINIMUM_FREE_BYTES:
        blockers.append("Less than 20 GiB of free disk space is available")

    storage_paths = _storage_paths(root)
    if any(value is None for value in storage_paths.values()):
        blockers.append("Planned storage paths could not all be inspected")
    try:
        root_device = root.stat().st_dev
    except OSError:
        root_device = None
        blockers.append("Root filesystem could not be inspected")
    separate_storage = _separate_storage_paths(root_device, storage_paths) if root_device is not None else []
    if separate_storage:
        blockers.append("Separate storage filesystems need a mount-aware retention policy")

    return {
        "status": "blocked" if blockers else "candidate",
        "hostConflictsClear": not blockers,
        "os": {"id": os_info.get("ID", ""), "version": os_info.get("VERSION_ID", ""),
               "system": system, "architecture": machine},
        "diskFreeBytes": free_bytes,
        "minimumFreeBytes": MINIMUM_FREE_BYTES,
        "plannedStoragePaths": storage_paths,
        "separateStoragePaths": separate_storage,
        "toolsPresent": {name: bool(which(name)) for name in TOOLS},
        "managedPathsPresent": existing_managed,
        "sharedPathsPresent": existing_shared,
        "requiredTcpPorts": sorted(needed_ports),
        "occupiedTcpPorts": occupied,
        "blockers": blockers,
        "notVerified": ["installation on the reported Ubuntu version and architecture", "CPU and memory capacity",
                        "storage policy suitability and future mount changes",
                        "DNS and TLS", "installed service health", "credentials", "clean installation"],
    }


def main(argv):
    if len(argv) != 2:
        raise SystemExit("Usage: python -m installer.preflight SETTINGS.json")
    try:
        settings = load_settings(argv[1])
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Preflight settings rejected: {type(exc).__name__}") from exc
    report = inspect(settings)
    print(json.dumps(report, indent=2))
    if report["blockers"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main(sys.argv)
