import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from installer.prepare import prepare
from installer.verify_stage import verify


class PrepareTests(unittest.TestCase):
    def test_requires_private_address_before_creating_staging(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config.json"
            config.write_text((Path(__file__).parents[1] / "example-config.json").read_text())
            target = root / "stage"
            with patch("installer.prepare.inspect", return_value={"blockers": []}):
                with self.assertRaisesRegex(ValueError, "privateAddress"):
                    prepare(config, target)
            self.assertFalse(target.exists())

    @unittest.skipUnless(os.name == "posix" and shutil.which("openssl"), "Linux OpenSSL required")
    def test_generates_staging_without_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config.json"
            settings = json.loads((Path(__file__).parents[1] / "example-config.json").read_text())
            settings["privateAddress"] = "192.168.10.4"
            config.write_text(json.dumps(settings))
            target = root / "stage"
            with patch("installer.prepare.inspect", return_value={"blockers": []}):
                prepare(config, target)
                self.assertTrue((target / "pki/rootCA.key").is_file())
                self.assertTrue((target / "rendered/network/private-zone.db").is_file())
                self.assertGreater(verify(config, target), 8)
                site = target / "rendered/nginx/gyulab-admin.conf"
                site.write_text(site.read_text() + "# altered\n")
                with self.assertRaisesRegex(ValueError, "changed"):
                    verify(config, target)
                site.write_text(site.read_text().removesuffix("# altered\n"))
                (target / "rendered/extra-link").symlink_to(config)
                with self.assertRaisesRegex(ValueError, "Symlinks"):
                    verify(config, target)
                with self.assertRaisesRegex(ValueError, "new directory"):
                    prepare(config, target)
            self.assertEqual(target.stat().st_mode & 0o777, 0o700)


if __name__ == "__main__":
    unittest.main()
