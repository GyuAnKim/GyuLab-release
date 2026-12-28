"""Non-secret host settings shared by standalone Core scripts."""

import json
import re
import sys
from pathlib import Path


SITE_CONFIG = Path("/etc/gyulab/site.json")
HOST_RE = re.compile(
    r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)


def internal_domain(path=None):
    source = SITE_CONFIG if path is None else Path(path)
    if source.is_symlink():
        raise ValueError("Invalid GyuLab site configuration file")
    if not source.exists():
        return "gyulab.internal"  # Existing installations without site.json.
    if not source.is_file() or source.stat().st_size > 16 * 1024:
        raise ValueError("Invalid GyuLab site configuration file")
    settings = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(settings, dict):
        raise ValueError("Invalid GyuLab site configuration")
    domain = settings.get("internalDomain")
    if not isinstance(domain, str) or not HOST_RE.fullmatch(domain):
        raise ValueError("Invalid GyuLab internal domain")
    return domain


def main(argv):
    if argv != ["internal-domain"]:
        raise SystemExit("Usage: gyulab_settings.py internal-domain")
    try:
        print(internal_domain())
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Invalid GyuLab site configuration: {type(exc).__name__}") from exc


if __name__ == "__main__":
    main(sys.argv[1:])
