import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from installer.install_engine import (
    InstallConflictError,
    InstallPreflightError,
    apply_install,
)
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


class InstallEngineTests(unittest.TestCase):
    def _make_fixture(self):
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
        return config, stage, source, target_root

    def test_apply_install_happy_path_and_idempotent_rerun(self):
        config, stage, source, target_root = self._make_fixture()
        commands = []

        def fake_runner(cmd, **kwargs):
            commands.append(list(cmd))

        result = apply_install(
            config,
            stage,
            source,
            root=target_root,
            runner=fake_runner,
            preflight_fn=lambda settings: {"blockers": []},
            verify_stage_fn=lambda cfg, stg: 11,
            enable_symlinks=False,
        )
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["adminUrl"], "https://admin.lab.internal")
        self.assertTrue((target_root / "etc/gyulab/site.json").is_file())
        self.assertTrue((target_root / "etc/gyulab/pki/gyulab.crt").is_file())
        self.assertTrue((target_root / "etc/bind/gyulab/private-zone.db").is_file())
        self.assertTrue((target_root / "etc/nginx/snippets/gyulab-ssl.conf").is_file())
        self.assertTrue((target_root / "etc/nginx/sites-available/gyulab-admin.conf").is_file())
        self.assertTrue((target_root / "etc/systemd/system/gyulab-management-api.service").is_file())
        self.assertTrue((target_root / "etc/systemd/system/gyulab-management-api.service.d/10-site.conf").is_file())
        self.assertTrue((target_root / "srv/projects/admin/public/gyulab-config.js").is_file())
        self.assertTrue((target_root / "opt/gyulab-management/app/main.py").is_file())

        # Verify key commands ran in order.
        joined = [" ".join(c) for c in commands]
        self.assertTrue(any("named-checkzone lab.internal" in line for line in joined))
        self.assertTrue(any(line == "nginx -t" for line in joined))
        self.assertTrue(any("bootstrap-admin" in line for line in joined))
        self.assertTrue(any("systemctl enable --now gyulab-management-api.service" in line for line in joined))

        # State file contains no secrets.
        state = json.loads((target_root / "var/lib/gyulab-install/state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "installed")
        self.assertEqual(state["serverId"], "student-lab")
        self.assertNotIn("PRIVATE KEY", json.dumps(state))

        # Re-running with the same settings is idempotent and runs no commands.
        commands.clear()
        rerun = apply_install(
            config,
            stage,
            source,
            root=target_root,
            runner=fake_runner,
            preflight_fn=lambda settings: {"blockers": []},
            verify_stage_fn=lambda cfg, stg: 11,
            enable_symlinks=False,
        )
        self.assertEqual(rerun["status"], "already_installed")
        self.assertEqual(commands, [])

    def test_preflight_blockers_prevent_any_host_mutation(self):
        config, stage, source, target_root = self._make_fixture()
        with self.assertRaises(InstallPreflightError):
            apply_install(
                config,
                stage,
                source,
                root=target_root,
                runner=lambda cmd, **kw: None,
                preflight_fn=lambda settings: {"blockers": ["Port 443 in use"]},
                verify_stage_fn=lambda cfg, stg: 11,
                enable_symlinks=False,
            )
        self.assertEqual(list(target_root.iterdir()), [])

    def test_existing_conflicting_file_is_never_overwritten(self):
        config, stage, source, target_root = self._make_fixture()
        existing = target_root / "etc/gyulab/site.json"
        existing.parent.mkdir(parents=True)
        existing.write_text('{"internalDomain": "other.internal"}\n', encoding="utf-8")

        with self.assertRaises(InstallConflictError):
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
        self.assertIn("other.internal", existing.read_text(encoding="utf-8"))

    def test_failure_during_nginx_test_rolls_back_created_files_and_preserves_existing_data(self):
        config, stage, source, target_root = self._make_fixture()
        # Simulate pre-existing user data outside install paths.
        preexisting = target_root / "var/lib/gyulab-management/keep.db"
        preexisting.parent.mkdir(parents=True)
        preexisting.write_text("user-data", encoding="utf-8")

        def failing_runner(cmd, **kwargs):
            if list(cmd) == ["nginx", "-t"]:
                raise subprocess.CalledProcessError(1, cmd)

        with self.assertRaises(subprocess.CalledProcessError):
            apply_install(
                config,
                stage,
                source,
                root=target_root,
                runner=failing_runner,
                preflight_fn=lambda settings: {"blockers": []},
                verify_stage_fn=lambda cfg, stg: 11,
                enable_symlinks=False,
            )

        # Created install artifacts are rolled back.
        self.assertFalse((target_root / "etc/gyulab/site.json").exists())
        self.assertFalse((target_root / "etc/gyulab/pki/gyulab.key").exists())
        self.assertFalse((target_root / "etc/nginx/sites-available/gyulab-admin.conf").exists())
        self.assertFalse((target_root / "opt/gyulab-management/app/main.py").exists())

        # Pre-existing user data is untouched!
        self.assertEqual(preexisting.read_text(encoding="utf-8"), "user-data")

        # State file records rolled_back with safe errorType only.
        state = json.loads((target_root / "var/lib/gyulab-install/state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "rolled_back")
        self.assertEqual(state["step"], "install_nginx")
        self.assertEqual(state["errorType"], "CalledProcessError")


if __name__ == "__main__":
    unittest.main()
