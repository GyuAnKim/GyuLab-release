import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from installer.preflight import _separate_storage_paths, inspect
from installer.render_config import validate


BASE = validate({
    "adminHost": "admin.lab.internal",
    "internalDomain": "lab.internal",
    "consoleDomain": "lab.internal",
    "serverId": "student-lab",
    "serverName": "Student Lab",
})
TCP_HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "etc").mkdir()
        (self.root / "etc/os-release").write_text('ID=ubuntu\nVERSION_ID="24.04"\n', encoding="utf-8")
        (self.root / "proc/net").mkdir(parents=True)
        (self.root / "proc/net/tcp").write_text(TCP_HEADER, encoding="ascii")

    def check(self, settings=BASE):
        return inspect(settings, self.root, self.root / "proc", system="Linux",
                       machine="x86_64", which=lambda _: None)

    def test_clean_host_is_only_a_candidate(self):
        with patch("installer.preflight.shutil.disk_usage",
                   return_value=SimpleNamespace(total=80 * 1024**3, free=40 * 1024**3)):
            report = self.check()
        self.assertEqual(report["status"], "candidate")
        self.assertTrue(report["hostConflictsClear"])
        self.assertEqual(report["os"]["version"], "24.04")
        self.assertIn("installation on the reported Ubuntu version and architecture", report["notVerified"])
        self.assertEqual(report["minimumFreeBytes"], 20 * 1024**3)
        self.assertNotIn(18785, report["requiredTcpPorts"])
        self.assertNotIn(18788, report["requiredTcpPorts"])
        self.assertEqual(report["plannedStoragePaths"]["/srv/projects"]["probedAncestor"], "/")
        self.assertIn("storage policy suitability and future mount changes", report["notVerified"])

    def test_planned_storage_reports_existing_mount_ancestors(self):
        (self.root / "srv").mkdir()
        actual_disk_usage = __import__("shutil").disk_usage

        def disk_usage(path):
            if Path(path) == self.root / "srv":
                return SimpleNamespace(total=80 * 1024**3, free=40 * 1024**3)
            return actual_disk_usage(path)

        with patch("installer.preflight.shutil.disk_usage", side_effect=disk_usage):
            report = self.check()
        self.assertEqual(report["plannedStoragePaths"]["/srv/projects"]["probedAncestor"], "/srv")
        self.assertEqual(report["plannedStoragePaths"]["/srv/projects"]["freeBytes"], 40 * 1024**3)
        self.assertEqual(report["plannedStoragePaths"]["/var/lib/docker"]["probedAncestor"], "/")

    def test_separate_storage_device_is_an_install_blocker(self):
        root_device = self.root.stat().st_dev
        storage = {
            "/srv/projects": {"deviceId": root_device + 1},
            "/var/lib/docker": {"deviceId": root_device},
        }
        self.assertEqual(_separate_storage_paths(root_device, storage), ["/srv/projects"])
        with patch("installer.preflight._storage_paths", return_value=storage):
            report = self.check()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["separateStoragePaths"], ["/srv/projects"])

    def test_existing_application_data_blocks_new_install(self):
        (self.root / "var/lib/gyulab").mkdir(parents=True)
        report = self.check()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("/var/lib/gyulab", report["managedPathsPresent"])

    def test_existing_gyulab_nginx_site_blocks_new_install(self):
        sites = self.root / "etc/nginx/sites-available"
        sites.mkdir(parents=True)
        (sites / "gyulab-public-gateway").write_text("existing", encoding="utf-8")
        report = self.check()
        self.assertIn("/etc/nginx/sites-available/gyulab-public-gateway", report["managedPathsPresent"])
        self.assertEqual(report["status"], "blocked")

    def test_listening_port_blocks_and_optional_ports_follow_settings(self):
        port = 18785
        row = f"   0: 0100007F:{port:04X} 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 0\n"
        (self.root / "proc/net/tcp").write_text(TCP_HEADER + row, encoding="ascii")
        self.assertEqual(self.check()["occupiedTcpPorts"], [])
        active = validate({**BASE, "developerHost": "dev.example.org", "showcaseHost": "lab.example.org"})
        report = self.check(active)
        self.assertEqual(report["occupiedTcpPorts"], [18785])
        self.assertIn(18788, report["requiredTcpPorts"])
        self.assertEqual(report["status"], "blocked")

    def test_non_ubuntu_and_missing_listener_data_block(self):
        (self.root / "etc/os-release").write_text("ID=debian\nVERSION_ID=12\n", encoding="utf-8")
        (self.root / "proc/net/tcp").unlink()
        report = self.check()
        self.assertEqual(report["status"], "blocked")
        self.assertGreaterEqual(len(report["blockers"]), 2)

    def test_unsupported_version_and_architecture_block(self):
        (self.root / "etc/os-release").write_text('ID=ubuntu\nVERSION_ID="22.04"\n', encoding="utf-8")
        report = self.check()
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("Ubuntu version" in item for item in report["blockers"]))
        (self.root / "etc/os-release").write_text('ID=ubuntu\nVERSION_ID="24.04"\n', encoding="utf-8")
        report = inspect(BASE, self.root, self.root / "proc", system="Linux",
                         machine="armv7l", which=lambda _: None)
        self.assertTrue(any("architecture" in item for item in report["blockers"]))

    def test_low_free_space_blocks(self):
        actual_disk_usage = __import__("shutil").disk_usage

        def disk_usage(path):
            if Path(path) == self.root:
                return SimpleNamespace(total=40 * 1024**3, free=19 * 1024**3)
            return actual_disk_usage(path)

        with patch("installer.preflight.shutil.disk_usage", side_effect=disk_usage):
            report = self.check()
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("20 GiB" in item for item in report["blockers"]))


if __name__ == "__main__":
    unittest.main()
