"""The new-install CLI must require MFA and preserve existing users."""

import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = r'''
import sys, types
from unittest.mock import patch
auth = types.ModuleType("app.auth")
auth.initialize = lambda: None
class DB:
    def __enter__(self): return self
    def __exit__(self, *args): return None
    def execute(self, sql):
        assert sql.startswith("SELECT 1 FROM users")
        return self
    def fetchone(self): return object() if EXISTING else None
auth.connect = lambda: DB()
created = []
auth.create_user = lambda *args, **kwargs: created.append((args, kwargs))
sys.modules["app.auth"] = auth
from app import cli
sys.argv = ["cli", "bootstrap-admin"]
EXISTING = False
with patch("builtins.input", side_effect=["Student", "student@example.invalid"]), patch("getpass.getpass", side_effect=["sample-password", "sample-password"]):
    try: cli.main()
    except SystemExit as exc: print("REFUSED", str(exc))
print("CREATED", len(created), created[0][1].get("mfa_enrollment_required") if created else "")
'''


class BootstrapCliTests(unittest.TestCase):
    def run_case(self, existing):
        script = SCRIPT.replace('EXISTING = False', f'EXISTING = {existing!r}')
        result = subprocess.run([sys.executable, "-c", script], cwd=ROOT,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_new_bootstrap_requires_mfa(self):
        self.assertIn("CREATED 1 True", self.run_case(False))

    def test_existing_user_blocks_bootstrap(self):
        output = self.run_case(True)
        self.assertIn("REFUSED Bootstrap requires an empty user database", output)
        self.assertIn("CREATED 0", output)


if __name__ == "__main__":
    unittest.main()
