"""Configuration of optional site hosts and database console origins."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = """import json
import sys
import types
for name in ('fcntl', 'pwd'):
    sys.modules.setdefault(name, types.ModuleType(name))
# Host helpers do not use authentication; keep this subprocess independent of argon2.
sys.modules.setdefault('app.auth', types.ModuleType('app.auth'))
from app import platform_config as c
from app import console_access, developer_portal, showcase
print(json.dumps({
    'developer': c.DEVELOPER_HOST,
    'showcase': c.SHOWCASE_HOST,
    'console': c.console_host(7, 'postgres'),
    'internalDomain': c.INTERNAL_DOMAIN,
    'adminHost': c.ADMIN_HOST,
    'serverId': c.SERVER_ID,
    'serverName': c.SERVER_NAME,
    'portalUsesConfig': developer_portal.HOST == c.DEVELOPER_HOST,
    'showcaseUsesConfig': showcase.HOST == c.SHOWCASE_HOST,
    'consoleUsesConfig': console_access.host(7, 'postgres') == c.console_host(7, 'postgres'),
    'isConsole': c.is_console_host(c.console_host(7, 'postgres')),
    'reservedDeveloper': c.is_reserved_public_host('dev.example.org'),
    'reservedShowcase': c.is_reserved_public_host('lab.example.org'),
    'reservedConsole': c.is_reserved_public_host(c.console_host(7, 'postgres')),
}))
"""


def run_config(overrides=None):
    env = os.environ.copy()
    for name in ("GYULAB_DEVELOPER_HOST", "GYULAB_SHOWCASE_HOST", "GYULAB_CONSOLE_DOMAIN",
                 "GYULAB_INTERNAL_DOMAIN", "GYULAB_ORIGIN", "GYULAB_SERVER_ID", "GYULAB_SERVER_NAME"):
        env.pop(name, None)
    env.update(overrides or {})
    return subprocess.run(
        [sys.executable, "-c", SCRIPT], cwd=ROOT, env=env,
        text=True, capture_output=True, check=False,
    )


class PlatformConfigTests(unittest.TestCase):
    def test_defaults_disable_optional_sites(self):
        result = run_config()
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["developer"], "")
        self.assertEqual(data["showcase"], "")
        self.assertEqual(data["console"], "db-7-postgres.gyulab.internal")
        self.assertEqual(data["internalDomain"], "gyulab.internal")
        self.assertEqual(data["adminHost"], "admin.gyulab.internal")
        self.assertEqual(data["serverId"], "home-server")
        self.assertEqual(data["serverName"], "")
        self.assertTrue(data["isConsole"])
        self.assertTrue(data["portalUsesConfig"])
        self.assertTrue(data["showcaseUsesConfig"])
        self.assertTrue(data["consoleUsesConfig"])

    def test_unset_admin_and_console_follow_the_internal_domain(self):
        result = run_config({"GYULAB_INTERNAL_DOMAIN": "team.internal"})
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["adminHost"], "admin.team.internal")
        self.assertEqual(data["console"], "db-7-postgres.team.internal")

    def test_custom_hosts_share_one_reservation_policy(self):
        result = run_config({
            "GYULAB_DEVELOPER_HOST": "dev.example.org",
            "GYULAB_SHOWCASE_HOST": "lab.example.org",
            "GYULAB_CONSOLE_DOMAIN": "example.org",
            "GYULAB_INTERNAL_DOMAIN": "lab.example.org",
            "GYULAB_ORIGIN": "https://admin.lab.example.org",
            "GYULAB_SERVER_ID": "student-lab",
            "GYULAB_SERVER_NAME": "Student Lab",
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["console"], "db-7-postgres.example.org")
        self.assertEqual(data["internalDomain"], "lab.example.org")
        self.assertEqual(data["adminHost"], "admin.lab.example.org")
        self.assertEqual(data["serverId"], "student-lab")
        self.assertEqual(data["serverName"], "Student Lab")
        self.assertTrue(data["reservedDeveloper"])
        self.assertTrue(data["reservedShowcase"])
        self.assertTrue(data["reservedConsole"])

    def test_optional_sites_can_be_disabled(self):
        result = run_config({
            "GYULAB_DEVELOPER_HOST": "",
            "GYULAB_SHOWCASE_HOST": "",
            "GYULAB_CONSOLE_DOMAIN": "example.org",
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["developer"], "")
        self.assertEqual(data["showcase"], "")
        self.assertFalse(data["reservedDeveloper"])
        self.assertFalse(data["reservedShowcase"])
        self.assertTrue(data["reservedConsole"])

    def test_invalid_host_is_rejected(self):
        result = run_config({"GYULAB_CONSOLE_DOMAIN": "bad host"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid GYULAB_CONSOLE_DOMAIN hostname", result.stderr)

        result = run_config({"GYULAB_INTERNAL_DOMAIN": "bad domain"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid GYULAB_INTERNAL_DOMAIN hostname", result.stderr)

        result = run_config({"GYULAB_ORIGIN": "https://user@example.org/"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid GYULAB_ORIGIN", result.stderr)

    def test_optional_site_host_collision_is_rejected(self):
        result = run_config({
            "GYULAB_DEVELOPER_HOST": "lab.example.org",
            "GYULAB_SHOWCASE_HOST": "lab.example.org",
        })
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Developer and showcase hostnames must differ", result.stderr)


if __name__ == "__main__":
    unittest.main()
