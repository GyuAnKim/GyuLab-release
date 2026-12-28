"""Prepare a new, private install staging directory without changing host services."""

import os
import subprocess
import sys
from pathlib import Path

from .generate_pki import generate
from .preflight import inspect
from .render_config import load_settings, write_new_directory
from .verify_stage import verify


SOURCE_ROOT = Path(__file__).resolve().parents[1]


def prepare(config, output):
    settings = load_settings(config)
    report = inspect(settings)
    if report["blockers"]:
        raise ValueError("Host preflight has blockers")
    if not settings["privateAddress"]:
        raise ValueError("A stable privateAddress is required before preparation")
    target = Path(output)
    if target.resolve(strict=False).is_relative_to(SOURCE_ROOT):
        raise ValueError("Staging must be outside the source tree")
    if target.exists() or target.is_symlink() or target.parent.is_symlink() or not target.parent.is_dir():
        raise ValueError("Staging must be a new directory with an existing regular parent")
    previous_umask = os.umask(0o077)
    try:
        target.mkdir(mode=0o700)
        write_new_directory(config, target / "rendered")
        generate(config, target / "pki")
        verify(config, target)
    finally:
        os.umask(previous_umask)
    return target


def main(argv):
    if len(argv) != 3:
        raise SystemExit("Usage: python3 -m installer.prepare SETTINGS.json NEW_STAGING_DIRECTORY")
    try:
        prepare(argv[1], argv[2])
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Preparation failed ({type(exc).__name__}); inspect protected staging directory") from exc
    print("Protected install staging prepared. No host services were changed.")


if __name__ == "__main__":
    main(sys.argv)
