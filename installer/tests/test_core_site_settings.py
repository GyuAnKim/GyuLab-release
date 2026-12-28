import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from installer.render_config import render, validate


SCRIPT = Path(__file__).resolve().parents[2] / "phase9-closeout/scripts/gyulab_settings.py"
SPEC = importlib.util.spec_from_file_location("gyulab_settings", SCRIPT)
settings_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(settings_module)


class CoreSiteSettingsTests(unittest.TestCase):
    def test_core_reads_installer_domain(self):
        settings = validate({
            "adminHost": "admin.lab.internal",
            "internalDomain": "lab.internal",
            "consoleDomain": "lab.internal",
            "serverId": "student-lab",
            "serverName": "Student Lab",
        })
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "site.json"
            source.write_text(render(settings)["etc/gyulab/site.json"], encoding="utf-8")
            self.assertEqual(settings_module.internal_domain(source), "lab.internal")
            output = io.StringIO()
            with patch.object(settings_module, "SITE_CONFIG", source), redirect_stdout(output):
                settings_module.main(["internal-domain"])
            self.assertEqual(output.getvalue(), "lab.internal\n")

    def test_existing_server_uses_legacy_domain_without_site_file(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(settings_module.internal_domain(Path(directory) / "missing.json"), "gyulab.internal")

    def test_invalid_site_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "site.json"
            source.write_text(json.dumps({"internalDomain": "bad domain"}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "internal domain"):
                settings_module.internal_domain(source)

    def test_site_symlink_is_rejected_even_when_broken(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "site.json"
            try:
                source.symlink_to(Path(directory) / "missing.json")
            except OSError:
                self.skipTest("Symlinks are unavailable on this host")
            with self.assertRaisesRegex(ValueError, "configuration file"):
                settings_module.internal_domain(source)


if __name__ == "__main__":
    unittest.main()
