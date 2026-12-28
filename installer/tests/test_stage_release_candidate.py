import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.stage_release_candidate import stage


class StageReleaseCandidateTests(unittest.TestCase):
    def test_copies_only_manifest_files_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            (source / "allowed.txt").write_text("public source")
            (source / "private.txt").write_text("excluded")
            digest = hashlib.sha256(b"public source").hexdigest()
            report = {"files": [{"path": "allowed.txt", "bytes": 13, "sha256": digest}],
                      "issues": [], "unreviewedFindings": [], "releaseBlockers": ["not tested"]}
            output = root / "review"
            self.assertEqual(stage(output, source=source, report=report), 1)
            self.assertTrue((output / "allowed.txt").is_file())
            self.assertFalse((output / "private.txt").exists())
            manifest = json.loads((output / "CANDIDATE_MANIFEST.json").read_text())
            self.assertEqual(manifest["status"], "NOT_A_RELEASE")
            with self.assertRaisesRegex(ValueError, "new directory"):
                stage(output, source=source, report=report)

    def test_unreviewed_finding_prevents_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            output = root / "review"
            report = {"files": [], "issues": [], "unreviewedFindings": ["finding"], "releaseBlockers": []}
            with self.assertRaisesRegex(ValueError, "unresolved"):
                stage(output, source=source, report=report)
            self.assertFalse(output.exists())
