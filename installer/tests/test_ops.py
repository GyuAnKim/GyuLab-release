import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from installer.install_engine import apply_install
from installer.ops import PURGE_CONFIRMATION, backup, doctor, rollback, status, uninstall, update, version
from installer.render_config import write_new_directory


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
    "privateAddress": "192.168.10.20",
}


class OpsTests(unittest.TestCase):
    def _installed_root(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)

        config = base / "site-settings.json"
        config.write_text(json.dumps(BASE), encoding="utf-8")

        stage = base / "stage"
        stage.mkdir()
        write_new_directory(config, stage / "rendered")
        pki = stage / "pki"
        pki.mkdir()
        for name in ("rootCA.crt", "gyulab.crt", "rootCA.key", "gyulab.key"):
            (pki / name).write_text(f"fixture-{name}", encoding="utf-8")

        source = base / "source"
        (source / "management-api" / "app").mkdir(parents=True)
        (source / "management-api" / "app" / "main.py").write_text("# app\n", encoding="utf-8")
        (source / "management-api" / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
        (source / "frontend" / "dist").mkdir(parents=True)
        (source / "frontend" / "dist" / "index.html").write_text("<html></html>\n", encoding="utf-8")

        target_root = base / "host-root"
        target_root.mkdir()
        apply_install(
            config,
            stage,
            source,
            root=target_root,
            runner=lambda cmd, **kw: None,
            preflight_fn=lambda settings: {"blockers": []},
            verify_stage_fn=lambda cfg, stg: 11,
            enable_symlinks=False,
        )
        # Seed simulated application data.
        (target_root / "var/lib/gyulab-management/auth.db").write_text("sqlite-data", encoding="utf-8")
        return target_root

    def test_status_and_doctor_on_healthy_install(self):
        root = self._installed_root()
        st = status(root=root)
        self.assertTrue(st["installed"])
        self.assertTrue(all(st["paths"].values()))

        doc = doctor(root=root)
        self.assertTrue(doc["healthy"], doc["issues"])
        self.assertEqual(doc["issueCount"], 0)

    def test_doctor_detects_missing_file(self):
        root = self._installed_root()
        (root / "etc/nginx/snippets/gyulab-ssl.conf").unlink()
        doc = doctor(root=root)
        self.assertFalse(doc["healthy"])
        self.assertTrue(any("gyulab-ssl.conf" in issue for issue in doc["issues"]))

    def test_backup_snapshots_config_and_data_with_hashes(self):
        root = self._installed_root()
        result = backup(root=root)
        self.assertEqual(result["status"], "backed_up")
        snapshot = Path(result["snapshot"])
        manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
        paths = {item["path"] for item in manifest["files"]}
        self.assertIn("etc/gyulab/site.json", paths)
        self.assertIn("var/lib/gyulab-management/auth.db", paths)
        self.assertEqual((snapshot / "var/lib/gyulab-management/auth.db").read_text(encoding="utf-8"), "sqlite-data")

    def test_uninstall_preserves_data_by_default_and_requires_phrase_for_purge(self):
        root = self._installed_root()
        with self.assertRaises(ValueError):
            uninstall(root=root, runner=lambda cmd, **kw: None, purge_data=True, confirm_purge="wrong")

        result = uninstall(root=root, runner=lambda cmd, **kw: None)
        self.assertEqual(result["status"], "uninstalled")
        self.assertFalse((root / "opt/gyulab-management").exists())
        self.assertFalse((root / "etc/nginx/sites-available/gyulab-admin.conf").exists())
        # User data and PKI are preserved by default!
        self.assertTrue((root / "var/lib/gyulab-management/auth.db").is_file())
        self.assertTrue((root / "etc/gyulab/pki/rootCA.crt").is_file())

    def test_uninstall_with_purge_confirmation_removes_data(self):
        root = self._installed_root()
        result = uninstall(
            root=root,
            runner=lambda cmd, **kw: None,
            purge_data=True,
            confirm_purge=PURGE_CONFIRMATION,
        )
        self.assertIn("/var/lib/gyulab-management", result["purgedData"])
        self.assertFalse((root / "var/lib/gyulab-management").exists())
        self.assertFalse((root / "etc/gyulab/pki").exists())

    def test_version_update_and_manual_rollback_preserve_site_config_and_data(self):
        root = self._installed_root()
        v0 = version(root=root)
        self.assertEqual(v0["installedStatus"], "installed")
        self.assertTrue(v0["installedVersion"])

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        new_src = Path(tmp.name) / "v2"
        (new_src / "management-api" / "app").mkdir(parents=True)
        (new_src / "management-api" / "app" / "main.py").write_text("# app v2\n", encoding="utf-8")
        (new_src / "management-api" / "requirements.txt").write_text("fastapi==2.0\n", encoding="utf-8")
        (new_src / "frontend" / "dist").mkdir(parents=True)
        (new_src / "frontend" / "dist" / "index.html").write_text("<html>v2</html>\n", encoding="utf-8")

        upd = update(new_src, root=root, runner=lambda cmd, **kw: None, target_version="0.2.0")
        self.assertEqual(upd["status"], "updated")
        self.assertEqual(upd["releaseVersion"], "0.2.0")
        self.assertIn("# app v2", (root / "opt/gyulab-management/app/main.py").read_text(encoding="utf-8"))
        self.assertIn("<html>v2</html>", (root / "srv/projects/admin/public/index.html").read_text(encoding="utf-8"))
        # Site config JS and user data were preserved across update.
        self.assertIn("lab.internal", (root / "srv/projects/admin/public/gyulab-config.js").read_text(encoding="utf-8"))
        self.assertEqual((root / "var/lib/gyulab-management/auth.db").read_text(encoding="utf-8"), "sqlite-data")

        # Manual rollback restores v1 code & frontend while keeping user data untouched.
        rb = rollback(root=root, runner=lambda cmd, **kw: None)
        self.assertEqual(rb["status"], "rolled_back")
        self.assertIn("# app\n", (root / "opt/gyulab-management/app/main.py").read_text(encoding="utf-8"))
        self.assertIn("<html></html>", (root / "srv/projects/admin/public/index.html").read_text(encoding="utf-8"))
        self.assertEqual((root / "var/lib/gyulab-management/auth.db").read_text(encoding="utf-8"), "sqlite-data")

    def test_update_auto_rolls_back_on_service_restart_failure(self):
        root = self._installed_root()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        new_src = Path(tmp.name) / "v2-bad"
        (new_src / "management-api" / "app").mkdir(parents=True)
        (new_src / "management-api" / "app" / "main.py").write_text("# broken v2\n", encoding="utf-8")
        (new_src / "management-api" / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
        (new_src / "frontend" / "dist").mkdir(parents=True)
        (new_src / "frontend" / "dist" / "index.html").write_text("<html>broken</html>\n", encoding="utf-8")

        failed_once = {"flag": False}

        def failing_runner(cmd, **kwargs):
            if "restart" in cmd and "gyulab-management-api.service" in cmd and not failed_once["flag"]:
                failed_once["flag"] = True
                raise subprocess.CalledProcessError(1, cmd)

        with self.assertRaises(subprocess.CalledProcessError):
            update(new_src, root=root, runner=failing_runner, target_version="0.2.0-bad")

        # Code and frontend were automatically restored to v1.
        self.assertIn("# app\n", (root / "opt/gyulab-management/app/main.py").read_text(encoding="utf-8"))
        self.assertIn("<html></html>", (root / "srv/projects/admin/public/index.html").read_text(encoding="utf-8"))
        self.assertEqual((root / "var/lib/gyulab-management/auth.db").read_text(encoding="utf-8"), "sqlite-data")

    def test_update_refuses_when_provisioning_lock_is_busy(self):
        root = self._installed_root()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        new_src = Path(tmp.name) / "v2"
        (new_src / "management-api" / "app").mkdir(parents=True)
        (new_src / "management-api" / "app" / "main.py").write_text("# v2\n", encoding="utf-8")
        (new_src / "management-api" / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
        (new_src / "frontend" / "dist").mkdir(parents=True)
        (new_src / "frontend" / "dist" / "index.html").write_text("<html>v2</html>\n", encoding="utf-8")

        def busy_lock(_root):
            raise RuntimeError("Provisioning lock is currently held by an active job")

        with self.assertRaisesRegex(RuntimeError, "Provisioning lock"):
            update(new_src, root=root, runner=lambda cmd, **kw: None, lock_check_fn=busy_lock)
        # Existing installation untouched.
        self.assertIn("# app\n", (root / "opt/gyulab-management/app/main.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
