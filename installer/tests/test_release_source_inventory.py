import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.release_source_inventory import inventory


class ReleaseSourceInventoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "app").mkdir()
        (self.root / "README.md").write_text("Candidate source\n", encoding="utf-8")
        (self.root / "app/main.py").write_text("print('hello')\n", encoding="utf-8")

    def check(self, reviews=None):
        return inventory(self.root, exact_files=("README.md",),
                         tree_rules={"app": frozenset({".py"})}, release_blockers=(), reviews=reviews)

    def test_only_allowed_source_is_listed_and_hashed(self):
        (self.root / "old-deployment.tar.gz").write_bytes(b"not a release source")
        report = self.check()
        self.assertEqual(report["status"], "candidate")
        self.assertEqual([item["path"] for item in report["files"]], ["README.md", "app/main.py"])
        self.assertEqual(report["files"][1]["sha256"],
                         hashlib.sha256((self.root / "app/main.py").read_bytes()).hexdigest())

    def test_unlisted_content_and_secret_pattern_block_candidate(self):
        (self.root / "app/.env").write_text("do not include", encoding="utf-8")
        sample_url = "https://user:" + "pass@example.org/"
        (self.root / "app/main.py").write_text(f"url = '{sample_url}'\n", encoding="utf-8")
        report = self.check()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["issues"][0]["reason"], "unlisted source type")
        self.assertEqual(report["unreviewedFindings"][0]["rule"], "url-credentials")
        self.assertNotIn("user:pass", json.dumps(report))

    def test_review_expires_when_source_file_changes(self):
        sample_url = "https://user:" + "pass@example.org/"
        source = self.root / "app/main.py"
        source.write_text(f"url = '{sample_url}'\n", encoding="utf-8")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        review = [{"file": "app/main.py", "sha256": digest,
                   "findings": [{"line": 1, "rule": "url-credentials", "reason": "Synthetic negative test"}]}]
        approved = self.check(review)
        self.assertEqual(approved["status"], "candidate")
        self.assertEqual(len(approved["reviewedFindings"]), 1)
        source.write_text(f"url = '{sample_url}'\n# changed\n", encoding="utf-8")
        changed = self.check(review)
        self.assertEqual(changed["status"], "blocked")
        self.assertEqual(len(changed["unreviewedFindings"]), 1)
        self.assertTrue(any(item["reason"] == "stale review entry" for item in changed["issues"]))

    def test_missing_required_file_blocks_candidate(self):
        (self.root / "README.md").unlink()
        report = self.check()
        self.assertEqual(report["status"], "blocked")
        self.assertIn({"file": "README.md", "reason": "required file missing"}, report["issues"])


if __name__ == "__main__":
    unittest.main()
