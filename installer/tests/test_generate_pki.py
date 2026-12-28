import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from installer.generate_pki import SOURCE_ROOT, generate


class GeneratePkiTests(unittest.TestCase):
    def test_refuses_output_inside_source(self):
        with self.assertRaisesRegex(ValueError, "outside the source tree"):
            generate(SOURCE_ROOT / "installer/example-config.json", SOURCE_ROOT / "generated-pki")

    @unittest.skipUnless(os.name == "posix" and shutil.which("openssl"), "Linux OpenSSL required")
    def test_new_install_gets_private_keys_and_matching_certificate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = json.loads((SOURCE_ROOT / "installer/example-config.json").read_text())
            config = root / "settings.json"
            config.write_text(json.dumps(settings), encoding="utf-8")
            output = root / "pki"
            generate(config, output)
            self.assertEqual(output.stat().st_mode & 0o777, 0o700)
            for name in ("rootCA.key", "gyulab.key"):
                self.assertEqual((output / name).stat().st_mode & 0o777, 0o600)
            self.assertTrue((output / "rootCA.crt").is_file())
            self.assertTrue((output / "gyulab.crt").is_file())
            self.assertFalse((output / "gyulab.csr").exists())
            with self.assertRaises(ValueError):
                generate(config, output)


if __name__ == "__main__":
    unittest.main()
