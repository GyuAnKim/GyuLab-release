import json
import tempfile
import unittest
from pathlib import Path

from installer.setup_config import SOURCE_ROOT, collect, write_new


class SetupConfigTests(unittest.TestCase):
    def test_collect_and_create_private_settings_without_identity(self):
        answers = iter(["class.internal", "", "class-server", "Class Server", "192.168.10.4", "", ""])
        settings = collect(lambda _: next(answers))
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "site.json"
            write_new(target, settings)
            stored = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(stored["adminHost"], "admin.class.internal")
            self.assertEqual(stored["serverName"], "Class Server")
            self.assertEqual(stored["privateAddress"], "192.168.10.4")
            self.assertFalse(any("password" in key.lower() or "email" in key.lower() for key in stored))
            with self.assertRaises(FileExistsError):
                write_new(target, settings)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), stored)

    def test_invalid_domain_creates_no_file(self):
        answers = iter(["bad domain", "", "class-server", "Class Server", "", "", ""])
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "site.json"
            with self.assertRaises(ValueError):
                write_new(target, collect(lambda _: next(answers)))
            self.assertFalse(target.exists())

    def test_source_tree_is_not_a_settings_store(self):
        answers = iter(["class.internal", "", "class-server", "Class Server", "", "", ""])
        with self.assertRaisesRegex(ValueError, "outside the source tree"):
            write_new(SOURCE_ROOT / "site.json", collect(lambda _: next(answers)))


if __name__ == "__main__":
    unittest.main()
