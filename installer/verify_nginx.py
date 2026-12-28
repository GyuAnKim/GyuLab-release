"""Syntax-check rendered private Nginx sites in an isolated Docker container.

Uses a throwaway test certificate. Does not install or reload host services.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from .render_config import load_settings, render


def verify(config_path):
    settings = load_settings(config_path)
    rendered = render(settings)
    with tempfile.TemporaryDirectory(prefix="gyulab-nginx-check-") as directory:
        root = Path(directory)
        sites = root / "sites"
        sites.mkdir()
        for relative, content in rendered.items():
            if Path(relative).parent.as_posix() == "nginx" and relative.endswith(".conf"):
                (sites / Path(relative).name).write_text(content, encoding="utf-8")
        snippets = root / "snippets"
        snippets.mkdir()
        (snippets / "gyulab-ssl.conf").write_text(
            "ssl_certificate /check/test.crt;\nssl_certificate_key /check/test.key;\n",
            encoding="utf-8",
        )
        (root / "nginx.conf").write_text(
            "events {}\nhttp { include /check/sites/*.conf; }\n", encoding="utf-8"
        )
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-days", "1", "-subj", "/CN=localhost", "-keyout", str(root / "test.key"),
             "-out", str(root / "test.crt")],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        command = ["docker", "run", "--rm", "--network", "none", "--read-only",
                   "--tmpfs", "/run:rw,noexec,nosuid,size=1m",
                   "--tmpfs", "/var/cache/nginx:rw,noexec,nosuid,size=4m",
                   "--mount", f"type=bind,src={root},dst=/check,readonly",
                   "nginx:alpine", "nginx", "-t", "-c", "/check/nginx.conf", "-p", "/check/"]
        result = subprocess.run(command, text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "Nginx configuration check failed")
        return sorted(Path(path).name for path in rendered if Path(path).parent.as_posix() == "nginx" and path.endswith(".conf"))


def main(argv):
    if len(argv) != 2:
        raise SystemExit("Usage: python3 -m installer.verify_nginx SETTINGS.json")
    try:
        names = verify(argv[1])
    except (OSError, ValueError, subprocess.CalledProcessError, RuntimeError) as exc:
        raise SystemExit(f"Nginx check failed: {type(exc).__name__}: {exc}") from exc
    print(json.dumps({"status": "syntax-valid", "sites": names}))


if __name__ == "__main__":
    main(sys.argv)
