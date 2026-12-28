import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from installer.render_config import validate, write_new_directory


ROOT = Path(__file__).resolve().parents[2]
BASE = {
    "adminHost": "admin.lab.internal",
    "internalDomain": "lab.internal",
    "consoleDomain": "lab.internal",
    "serverId": "student-lab",
    "serverName": "Student Lab",
    "developerHost": "",
    "showcaseHost": "",
    "homeLabel": "",
    "homeUrl": "",
}


class RenderConfigTests(unittest.TestCase):
    def render_in_temp(self, settings):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        source = root / "input.json"
        target = root / "output"
        source.write_text(json.dumps(settings), encoding="utf-8")
        paths = write_new_directory(source, target)
        return target, paths

    def test_private_install_generates_only_local_site_configuration(self):
        target, paths = self.render_in_temp(BASE)
        self.assertEqual(len(paths), 11)
        ssl_snippet = (target / "nginx/snippets/gyulab-ssl.conf").read_text(encoding="utf-8")
        self.assertIn("ssl_certificate /etc/gyulab/pki/gyulab.crt;", ssl_snippet)
        self.assertIn("ssl_certificate_key /etc/gyulab/pki/gyulab.key;", ssl_snippet)
        admin = (target / "nginx/gyulab-admin.conf").read_text(encoding="utf-8")
        console = (target / "nginx/gyulab-development-console.conf").read_text(encoding="utf-8")
        self.assertIn("server_name admin.lab.internal;", admin)
        self.assertIn("location = /gyulab-config.js", admin)
        self.assertIn(r"server_name ~^db-[0-9]+-(postgres|mysql|mongodb)\.lab\.internal$;", console)
        browser = (target / "frontend/gyulab-config.js").read_text(encoding="utf-8")
        self.assertIn('"developerHost": ""', browser)
        self.assertIn('"showcaseHost": ""', browser)
        self.assertIn('"internalDomain": "lab.internal"', browser)
        self.assertEqual(json.loads((target / "etc/gyulab/site.json").read_text(encoding="utf-8")), {"internalDomain": "lab.internal"})
        tls = (target / "pki/internal-leaf.ext.cnf").read_text(encoding="utf-8")
        self.assertIn("DNS.1 = lab.internal", tls)
        self.assertIn("DNS.2 = *.lab.internal", tls)
        self.assertIn("URI:http://lab.internal/.well-known/gyulab-root.crl", tls)
        self.assertNotIn("PRIVATE KEY", tls)
        dns = json.loads((target / "network/private-dns-plan.json").read_text(encoding="utf-8"))
        self.assertEqual(dns["requiredRecords"], ["lab.internal", "*.lab.internal"])
        self.assertEqual(dns["adminHost"], "admin.lab.internal")
        api = (target / "systemd/gyulab-management-api.service.d/10-site.conf").read_text(encoding="utf-8")
        worker = (target / "systemd/gyulab-management-worker.service.d/10-site.conf").read_text(encoding="utf-8")
        self.assertEqual(api, worker)
        self.assertIn('GYULAB_SERVER_NAME=Student Lab', api)
        self.assertIn('GYULAB_ORIGIN=https://admin.lab.internal', api)
        self.assertIn('GYULAB_INTERNAL_DOMAIN=lab.internal', api)
        api_unit = (target / "systemd/gyulab-management-api.service").read_text(encoding="utf-8")
        worker_unit = (target / "systemd/gyulab-management-worker.service").read_text(encoding="utf-8")
        self.assertIn("User=gyulab-management", api_unit)
        self.assertIn("User=root", worker_unit)
        self.assertNotIn("gyuan", api_unit + worker_unit)

    def test_optional_sites_render_installation_hosts(self):
        settings = {**BASE, "developerHost": "dev.example.org", "showcaseHost": "lab.example.org"}
        target, paths = self.render_in_temp(settings)
        self.assertEqual(len(paths), 13)
        developer = (target / "nginx/gyulab-developer-portal.conf").read_text(encoding="utf-8")
        showcase = (target / "nginx/gyulab-showcase.conf").read_text(encoding="utf-8")
        self.assertIn("server_name dev.example.org;", developer)
        self.assertIn("server_name lab.example.org;", showcase)
        self.assertNotIn("{{HOST}}", developer + showcase)

    def test_private_dns_zone_uses_installer_address(self):
        target, paths = self.render_in_temp({**BASE, "privateAddress": "192.168.10.4"})
        self.assertEqual(len(paths), 13)
        zone = (target / "network/private-zone.db").read_text(encoding="utf-8")
        include = (target / "network/named.conf.gyulab").read_text(encoding="utf-8")
        self.assertIn("@ IN A 192.168.10.4", zone)
        self.assertIn("* IN A 192.168.10.4", zone)
        self.assertIn("zone \"lab.internal\"", include)
        dns = json.loads((target / "network/private-dns-plan.json").read_text(encoding="utf-8"))
        self.assertEqual(dns["address"], "192.168.10.4")

    def test_generated_environment_is_accepted_by_backend(self):
        target, _ = self.render_in_temp({
            **BASE,
            "adminHost": "control.team.internal",
            "internalDomain": "team.internal",
            "consoleDomain": "team.internal",
            "developerHost": "dev.example.org",
            "showcaseHost": "showcase.example.org",
        })
        dropin = (target / "systemd/gyulab-management-api.service.d/10-site.conf").read_text(encoding="utf-8")
        env = os.environ.copy()
        for line in dropin.splitlines()[1:]:
            self.assertTrue(line.startswith('Environment="') and line.endswith('"'))
            name, value = line[len('Environment="'):-1].split("=", 1)
            env[name] = value
        result = subprocess.run(
            [sys.executable, "-c", "from app import platform_config as c; print(c.SERVER_ID, c.SERVER_NAME, c.INTERNAL_DOMAIN, c.ADMIN_HOST, c.CONSOLE_DOMAIN, repr(c.DEVELOPER_HOST), repr(c.SHOWCASE_HOST))"],
            cwd=ROOT / "management-api", env=env, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(),
            "student-lab Student Lab team.internal control.team.internal team.internal 'dev.example.org' 'showcase.example.org'",
        )
        admin = (target / "nginx/gyulab-admin.conf").read_text(encoding="utf-8")
        self.assertIn("server_name control.team.internal;", admin)
        browser = (target / "frontend/gyulab-config.js").read_text(encoding="utf-8")
        config = json.loads(browser.removeprefix("window.__GYULAB_SITE_CONFIG__ = ").strip().removesuffix(";"))
        self.assertEqual(config["internalDomain"], "team.internal")
        self.assertEqual(config["developerHost"], "dev.example.org")
        self.assertEqual(config["showcaseHost"], "showcase.example.org")

    def test_rejects_credentials_and_unsafe_host_values(self):
        with self.assertRaisesRegex(ValueError, "credentials are not accepted"):
            validate({**BASE, "password": "example-only"})
        with self.assertRaisesRegex(ValueError, "hostnames must differ"):
            validate({**BASE, "developerHost": BASE["adminHost"]})
        with self.assertRaisesRegex(ValueError, "Invalid developerHost"):
            validate({**BASE, "developerHost": "bad host"})
        with self.assertRaisesRegex(ValueError, "Invalid internalDomain"):
            validate({**BASE, "internalDomain": "bad domain"})
        with self.assertRaisesRegex(ValueError, "one level below internalDomain"):
            validate({**BASE, "adminHost": "admin.other.example"})
        with self.assertRaisesRegex(ValueError, "one level below internalDomain"):
            validate({**BASE, "adminHost": "deep.admin.lab.internal"})
        with self.assertRaisesRegex(ValueError, "must equal internalDomain"):
            validate({**BASE, "consoleDomain": "other.example"})
        with self.assertRaisesRegex(ValueError, "credentials"):
            validate({**BASE, "homeLabel": "Home", "homeUrl": "https://u:p@example.org/"})
        with self.assertRaisesRegex(ValueError, "Invalid homeUrl"):
            validate({**BASE, "homeLabel": "Home", "homeUrl": "https://example.org/\n"})
        for address in ("127.0.0.1", "8.8.8.8", "169.254.1.1", "192.168.1.1\n", "::1"):
            with self.subTest(address=address), self.assertRaisesRegex(ValueError, "RFC1918"):
                validate({**BASE, "privateAddress": address})

    def test_refuses_to_overwrite_existing_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.json"
            target = root / "output"
            target.mkdir()
            marker = target / "keep.txt"
            marker.write_text("preserve", encoding="utf-8")
            source.write_text(json.dumps(BASE), encoding="utf-8")
            with self.assertRaises(FileExistsError):
                write_new_directory(source, target)
            self.assertEqual(marker.read_text(encoding="utf-8"), "preserve")


if __name__ == "__main__":
    unittest.main()
