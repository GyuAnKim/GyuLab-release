"""Verify a prepared staging tree before any host installation."""

import stat
import subprocess
from pathlib import Path

from .render_config import load_settings, render


def verify(config, stage):
    settings = load_settings(config)
    root = Path(stage)
    if root.is_symlink() or not root.is_dir() or stat.S_IMODE(root.stat().st_mode) != 0o700:
        raise ValueError("Staging directory must be private and regular")
    expected = render(settings)
    rendered_root = root / "rendered"
    if rendered_root.is_symlink() or not rendered_root.is_dir():
        raise ValueError("Rendered settings directory missing or unsafe")
    if any(path.is_symlink() for path in rendered_root.rglob("*")):
        raise ValueError("Symlinks are not allowed in staging")
    actual = {path.relative_to(rendered_root).as_posix() for path in rendered_root.rglob("*") if path.is_file() or path.is_symlink()}
    if actual != set(expected):
        raise ValueError("Unexpected or missing staging files")
    for relative, content in expected.items():
        path = root / "rendered" / relative
        if path.is_symlink() or not path.is_file() or path.read_text(encoding="utf-8") != content:
            raise ValueError(f"Staging file missing or changed: {relative}")
    pki = root / "pki"
    if pki.is_symlink() or not pki.is_dir() or stat.S_IMODE(pki.stat().st_mode) != 0o700:
        raise ValueError("PKI directory must be private and regular")
    for name in ("rootCA.key", "gyulab.key"):
        path = pki / name
        if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise ValueError("PKI key missing or has unsafe permissions")
    for name in ("rootCA.crt", "gyulab.crt"):
        path = pki / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("PKI certificate missing or unsafe")
    if {path.name for path in pki.iterdir()} != {"rootCA.key", "gyulab.key", "rootCA.crt", "gyulab.crt"}:
        raise ValueError("Unexpected PKI file")
    for host in (settings["internalDomain"], settings["adminHost"],
                 f"db-1-postgres.{settings['internalDomain']}"):
        result = subprocess.run(
            ["openssl", "verify", "-CAfile", str(pki / "rootCA.crt"),
             "-verify_hostname", host, str(pki / "gyulab.crt")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if result.returncode:
            raise ValueError("PKI chain or hostname verification failed")
    return len(expected)
