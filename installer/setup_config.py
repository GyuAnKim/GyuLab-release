"""Collect non-secret site settings for a future clean installation."""

import argparse
import json
import os
from pathlib import Path

from .render_config import validate

SOURCE_ROOT = Path(__file__).resolve().parents[1]


def collect(ask=input):
    domain = ask("Internal domain (example: lab.internal): ").strip()
    admin_label = ask("Administrator host label [admin]: ").strip() or "admin"
    server_id = ask("Server ID (example: student-lab): ").strip()
    server_name = ask("Server display name: ").strip()
    private_address = ask("Stable private IPv4 address [configure later]: ").strip()
    developer = ask("Optional developer portal hostname [disabled]: ").strip()
    showcase = ask("Optional showcase hostname [disabled]: ").strip()
    return validate({
        "adminHost": f"{admin_label}.{domain}",
        "internalDomain": domain,
        "consoleDomain": domain,
        "serverId": server_id,
        "serverName": server_name,
        "privateAddress": private_address,
        "developerHost": developer,
        "showcaseHost": showcase,
    })


def write_new(path, settings):
    target = Path(path)
    if target.resolve(strict=False).is_relative_to(SOURCE_ROOT):
        raise ValueError("Output must be outside the source tree")
    if target.parent.is_symlink() or not target.parent.is_dir():
        raise ValueError("Output parent must be an existing regular directory")
    data = (json.dumps(validate(settings), indent=2, ensure_ascii=True) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(target, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", help="new JSON path outside the source tree")
    args = parser.parse_args()
    settings = collect()
    write_new(args.output, settings)
    print("Site settings saved. Administrator credentials are created separately during installation.")


if __name__ == "__main__":
    main()
