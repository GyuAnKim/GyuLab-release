"""Validate public installation settings and render files into a new staging directory.

This step never installs packages, changes services, or accepts credentials.
"""

from __future__ import annotations

import json
import ipaddress
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit


HERE = Path(__file__).resolve().parent
HOST_RE = re.compile(
    r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
SERVER_ID_RE = re.compile(r"[a-z][a-z0-9-]{0,39}")
FIELDS = frozenset({
    "adminHost", "internalDomain", "consoleDomain", "serverId", "serverName",
    "developerHost", "showcaseHost", "homeLabel", "homeUrl", "privateAddress",
})
REQUIRED = frozenset({"adminHost", "internalDomain", "consoleDomain", "serverId", "serverName"})


def _host(value, name, optional=False):
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a hostname")
    host = value.strip().lower()
    if optional and not host:
        return ""
    if not HOST_RE.fullmatch(host):
        raise ValueError(f"Invalid {name} hostname")
    return host


def validate(raw):
    if not isinstance(raw, dict):
        raise ValueError("Installation settings must be a JSON object")
    if set(raw) - FIELDS:
        raise ValueError("Unsupported installation setting; credentials are not accepted")
    if REQUIRED - set(raw):
        raise ValueError("Missing required installation setting")

    admin = _host(raw["adminHost"], "adminHost")
    internal = _host(raw["internalDomain"], "internalDomain")
    console = _host(raw["consoleDomain"], "consoleDomain")
    admin_prefix = admin.removesuffix("." + internal) if admin.endswith("." + internal) else ""
    if not admin_prefix or "." in admin_prefix:
        raise ValueError("adminHost must be one level below internalDomain for the private install")
    if console != internal:
        raise ValueError("consoleDomain must equal internalDomain for the private install")
    private_address = raw.get("privateAddress", "")
    if not isinstance(private_address, str):
        raise ValueError("privateAddress must be an RFC1918 IPv4 address")
    if private_address:
        try:
            address = ipaddress.IPv4Address(private_address)
        except ipaddress.AddressValueError as exc:
            raise ValueError("privateAddress must be an RFC1918 IPv4 address") from exc
        if not any(address in network for network in (
            ipaddress.IPv4Network("10.0.0.0/8"),
            ipaddress.IPv4Network("172.16.0.0/12"),
            ipaddress.IPv4Network("192.168.0.0/16"),
        )):
            raise ValueError("privateAddress must be an RFC1918 IPv4 address")
        private_address = str(address)
    developer = _host(raw.get("developerHost", ""), "developerHost", optional=True)
    showcase = _host(raw.get("showcaseHost", ""), "showcaseHost", optional=True)
    occupied = [host for host in (admin, developer, showcase) if host]
    if len(set(occupied)) != len(occupied):
        raise ValueError("Platform site hostnames must differ")
    console_re = re.compile(rf"db-[0-9]+-(?:postgres|mysql|mongodb)\.{re.escape(console)}")
    if any(console_re.fullmatch(host) for host in occupied):
        raise ValueError("Platform site hostname conflicts with a database console")

    server_id = raw["serverId"]
    if not isinstance(server_id, str) or not SERVER_ID_RE.fullmatch(server_id):
        raise ValueError("Invalid serverId")
    server_name = raw["serverName"]
    if not isinstance(server_name, str) or not server_name.strip() or len(server_name.strip()) > 80:
        raise ValueError("Invalid serverName")
    server_name = server_name.strip()
    if any(ord(char) < 32 or ord(char) == 127 or char in '\\"%' for char in server_name):
        raise ValueError("Invalid serverName")

    home_label = raw.get("homeLabel", "")
    home_url = raw.get("homeUrl", "")
    if not isinstance(home_label, str) or len(home_label.strip()) > 40 or any(ord(c) < 32 for c in home_label):
        raise ValueError("Invalid homeLabel")
    if not isinstance(home_url, str) or any(ord(c) < 32 or ord(c) == 127 for c in home_url):
        raise ValueError("Invalid homeUrl")
    home_label = home_label.strip()
    home_url = home_url.strip()
    if bool(home_label) != bool(home_url):
        raise ValueError("Home link label and URL must both be set or both be empty")
    if home_url:
        parsed = urlsplit(home_url)
        if parsed.scheme != "https" or not parsed.hostname or not HOST_RE.fullmatch(parsed.hostname):
            raise ValueError("Home link requires a valid HTTPS hostname")
        if parsed.username or parsed.password or parsed.fragment:
            raise ValueError("Home link cannot contain credentials or a fragment")

    return {
        "adminHost": admin, "internalDomain": internal, "consoleDomain": console, "serverId": server_id,
        "serverName": server_name, "developerHost": developer,
        "showcaseHost": showcase, "homeLabel": home_label, "homeUrl": home_url,
        "privateAddress": private_address,
    }


def _site_template(name, host):
    template = (HERE / "templates" / name).read_text(encoding="utf-8")
    if not host or "{{HOST}}" not in template:
        raise ValueError("Invalid optional site template")
    return template.replace("{{HOST}}", host)


def _internal_tls_extension(domain):
    return (
        "[gyulab_server]\n"
        "basicConstraints = critical,CA:FALSE\n"
        "keyUsage = critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage = serverAuth\n"
        "subjectAltName = @alt_names\n"
        f"crlDistributionPoints = URI:http://{domain}/.well-known/gyulab-root.crl\n"
        "\n[alt_names]\n"
        f"DNS.1 = {domain}\n"
        f"DNS.2 = *.{domain}\n"
    )


def _private_dns_zone(domain, address):
    return (
        "$TTL 300\n"
        f"@ IN SOA ns1.{domain}. hostmaster.{domain}. (\n"
        "    1 3600 900 604800 300 )\n"
        f"@ IN NS ns1.{domain}.\n"
        f"@ IN A {address}\n"
        f"ns1 IN A {address}\n"
        f"* IN A {address}\n"
    )


def render(settings):
    env = {
        "GYULAB_ORIGIN": "https://" + settings["adminHost"],
        "GYULAB_INTERNAL_DOMAIN": settings["internalDomain"],
        "GYULAB_DEVELOPER_HOST": settings["developerHost"],
        "GYULAB_SHOWCASE_HOST": settings["showcaseHost"],
        "GYULAB_CONSOLE_DOMAIN": settings["consoleDomain"],
        "GYULAB_SERVER_ID": settings["serverId"],
        "GYULAB_SERVER_NAME": settings["serverName"],
    }
    # Values are validated above; quotes, backslashes and specifier escapes are forbidden.
    dropin = "[Service]\n" + "".join(f'Environment="{name}={value}"\n' for name, value in env.items())
    browser = {key: settings[key] for key in ("internalDomain", "developerHost", "showcaseHost", "homeLabel", "homeUrl")}
    files = {
        "etc/gyulab/site.json": json.dumps({"internalDomain": settings["internalDomain"]}, ensure_ascii=True, indent=2) + "\n",
        "pki/internal-leaf.ext.cnf": _internal_tls_extension(settings["internalDomain"]),
        "network/private-dns-plan.json": json.dumps({
            "zone": settings["internalDomain"],
            "requiredRecords": [settings["internalDomain"], "*." + settings["internalDomain"]],
            "adminHost": settings["adminHost"],
            "consoleHostPattern": "db-<project-id>-<engine>." + settings["internalDomain"],
            "address": settings["privateAddress"] or None,
            "requiredInput": None if settings["privateAddress"] else "stable private IPv4 address",
        }, ensure_ascii=True, indent=2) + "\n",
        "systemd/gyulab-management-api.service.d/10-site.conf": dropin,
        "systemd/gyulab-management-worker.service.d/10-site.conf": dropin,
        "systemd/gyulab-management-api.service": (HERE / "templates" / "gyulab-management-api.service").read_text(encoding="utf-8"),
        "systemd/gyulab-management-worker.service": (HERE / "templates" / "gyulab-management-worker.service").read_text(encoding="utf-8"),
        "frontend/gyulab-config.js": "window.__GYULAB_SITE_CONFIG__ = " + json.dumps(browser, ensure_ascii=True) + ";\n",
        "nginx/snippets/gyulab-ssl.conf": (HERE / "templates" / "gyulab-ssl.conf.in").read_text(encoding="utf-8"),
        "nginx/gyulab-admin.conf": _site_template("admin.conf.in", settings["adminHost"]),
        "nginx/gyulab-development-console.conf": (
            (HERE / "templates" / "development-console.conf.in").read_text(encoding="utf-8")
            .replace("{{DOMAIN_RE}}", re.escape(settings["consoleDomain"]))
        ),
    }
    if settings["privateAddress"]:
        files["network/private-zone.db"] = _private_dns_zone(settings["internalDomain"], settings["privateAddress"])
        files["network/named.conf.gyulab"] = (
            f'zone "{settings["internalDomain"]}" {{\n'
            "    type master;\n"
            '    file "/etc/bind/gyulab/private-zone.db";\n'
            "};\n"
        )
    if settings["developerHost"]:
        files["nginx/gyulab-developer-portal.conf"] = _site_template("developer-portal.conf.in", settings["developerHost"])
    if settings["showcaseHost"]:
        files["nginx/gyulab-showcase.conf"] = _site_template("showcase.conf.in", settings["showcaseHost"])
    return files


def load_settings(config_path):
    source = Path(config_path)
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 16 * 1024:
        raise ValueError("Expected a small regular installation settings file")
    return validate(json.loads(source.read_text(encoding="utf-8")))


def write_new_directory(config_path, output_path):
    settings = load_settings(config_path)
    files = render(settings)
    output = Path(output_path)
    if output.exists() or output.is_symlink():
        raise FileExistsError("Output directory already exists")
    output.mkdir(mode=0o700)
    for relative, content in files.items():
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return sorted(files)


def main(argv):
    if len(argv) != 3:
        raise SystemExit("Usage: python installer/render_config.py SETTINGS.json NEW_OUTPUT_DIRECTORY")
    try:
        paths = write_new_directory(argv[1], argv[2])
    except ValueError as exc:
        raise SystemExit(f"Configuration rendering failed: {exc}") from exc
    except OSError as exc:
        raise SystemExit(f"Configuration rendering failed: {type(exc).__name__}") from exc
    for path in paths:
        print(path)


if __name__ == "__main__":
    main(sys.argv)
