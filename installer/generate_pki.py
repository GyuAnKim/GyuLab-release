"""Create a new private CA and internal leaf in a new directory outside source.

Offline preparation only: no trust-store, Nginx, or system service changes.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .render_config import HERE, _internal_tls_extension, load_settings


SOURCE_ROOT = HERE.parent


def _run(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def generate(settings_path, output_path):
    settings = load_settings(settings_path)
    output = Path(output_path)
    if output.resolve(strict=False).is_relative_to(SOURCE_ROOT):
        raise ValueError("PKI output must be outside the source tree")
    if output.exists() or output.is_symlink() or output.parent.is_symlink() or not output.parent.is_dir():
        raise ValueError("PKI output must be a new directory with an existing regular parent")
    old_umask = os.umask(0o077)
    try:
        output.mkdir(mode=0o700)
        ca_key = output / "rootCA.key"
        ca_cert = output / "rootCA.crt"
        leaf_key = output / "gyulab.key"
        leaf_csr = output / "gyulab.csr"
        leaf_cert = output / "gyulab.crt"
        extension = output / "internal-leaf.ext.cnf"
        extension.write_text(_internal_tls_extension(settings["internalDomain"]), encoding="ascii")
        _run("openssl", "req", "-x509", "-newkey", "rsa:3072", "-noenc", "-sha256",
             "-days", "3650", "-subj", f"/CN=GyuLab private CA {settings['serverId']}",
             "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
             "-addext", "keyUsage=critical,keyCertSign,cRLSign",
             "-keyout", str(ca_key), "-out", str(ca_cert))
        _run("openssl", "req", "-new", "-newkey", "rsa:2048", "-noenc", "-sha256",
             "-subj", f"/CN={settings['internalDomain']}",
             "-keyout", str(leaf_key), "-out", str(leaf_csr))
        _run("openssl", "x509", "-req", "-sha256", "-days", "825",
             "-in", str(leaf_csr), "-CA", str(ca_cert), "-CAkey", str(ca_key),
             "-CAcreateserial", "-extfile", str(extension), "-extensions", "gyulab_server",
             "-out", str(leaf_cert))
        for hostname in (settings["internalDomain"], settings["adminHost"],
                         f"db-1-postgres.{settings['internalDomain']}"):
            _run("openssl", "verify", "-CAfile", str(ca_cert),
                 "-verify_hostname", hostname, str(leaf_cert))
        for path in (ca_key, leaf_key):
            path.chmod(0o600)
        leaf_csr.unlink()
        extension.unlink()
        (output / "rootCA.srl").unlink(missing_ok=True)
    finally:
        os.umask(old_umask)
    return output


def main(argv):
    if len(argv) != 3:
        raise SystemExit("Usage: python3 -m installer.generate_pki SETTINGS.json NEW_OUTPUT_DIRECTORY")
    try:
        generate(argv[1], argv[2])
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"PKI generation failed ({type(exc).__name__}); inspect protected output directory") from exc
    print("Private CA and internal server certificate generated and hostname verified.")


if __name__ == "__main__":
    main(sys.argv)
