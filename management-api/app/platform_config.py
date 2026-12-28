"""Host names for optional platform sites and scoped database consoles.

The installer supplies each site's hostnames. Empty optional hosts leave those
sites disabled, and consoles use the internal domain unless configured separately.
"""

import os
import re
from urllib.parse import urlsplit


_HOST_RE = re.compile(
    r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)


def _host(name, default, optional=False):
    value = os.environ.get(name, default).strip().lower()
    if optional and not value:
        return ""
    if not _HOST_RE.fullmatch(value):
        raise ValueError(f"Invalid {name} hostname")
    return value


INTERNAL_DOMAIN = _host("GYULAB_INTERNAL_DOMAIN", "gyulab.internal")
CONSOLE_DOMAIN = _host("GYULAB_CONSOLE_DOMAIN", INTERNAL_DOMAIN)
DEVELOPER_HOST = _host("GYULAB_DEVELOPER_HOST", "", optional=True)
SHOWCASE_HOST = _host("GYULAB_SHOWCASE_HOST", "", optional=True)
_origin = os.environ.get("GYULAB_ORIGIN", f"https://admin.{INTERNAL_DOMAIN}").strip()
_parsed_origin = urlsplit(_origin)
if (_parsed_origin.scheme != "https" or not _parsed_origin.hostname
        or not _HOST_RE.fullmatch(_parsed_origin.hostname)
        or _parsed_origin.netloc != _parsed_origin.hostname
        or _parsed_origin.path or _parsed_origin.query or _parsed_origin.fragment):
    raise ValueError("Invalid GYULAB_ORIGIN")
ADMIN_HOST = _parsed_origin.hostname
ADMIN_ORIGIN = "https://" + ADMIN_HOST
SERVER_ID = os.environ.get("GYULAB_SERVER_ID", "home-server").strip().lower()
if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", SERVER_ID):
    raise ValueError("Invalid GYULAB_SERVER_ID")
SERVER_NAME = os.environ.get("GYULAB_SERVER_NAME", "").strip()
if len(SERVER_NAME) > 80 or any(ord(char) < 32 or ord(char) == 127 for char in SERVER_NAME):
    raise ValueError("Invalid GYULAB_SERVER_NAME")
_CONSOLE_RE = re.compile(
    rf"db-[0-9]+-(?:postgres|mysql|mongodb)\.{re.escape(CONSOLE_DOMAIN)}"
)
if DEVELOPER_HOST and DEVELOPER_HOST == SHOWCASE_HOST:
    raise ValueError("Developer and showcase hostnames must differ")
if any(_CONSOLE_RE.fullmatch(host) for host in (DEVELOPER_HOST, SHOWCASE_HOST) if host):
    raise ValueError("Optional site hostname conflicts with a database console")


def console_host(project, engine):
    if not re.fullmatch(r"[0-9]+", str(project)) or engine not in ("postgres", "mysql", "mongodb"):
        raise ValueError("Invalid database console identity")
    return f"db-{project}-{engine}.{CONSOLE_DOMAIN}"


def is_console_host(value):
    return bool(value and _CONSOLE_RE.fullmatch(value))


def is_reserved_public_host(value):
    return bool(value and (value in (DEVELOPER_HOST, SHOWCASE_HOST) or is_console_host(value)))
