import json
import tempfile
import unittest
from pathlib import Path

from scripts.core_source_inventory import NAMES, collect, compare, load_report


class CoreSourceInventoryTests(unittest.TestCase):
    def test_missing_files_do_not_count_as_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            report = collect(directory)
            self.assertEqual(len(report["files"]), len(NAMES))
            self.assertEqual(compare(report, report)["status"], "review-required")
            self.assertTrue(all(row["comparison"] == "unverified" for row in compare(report, report)["files"]))

    def test_byte_match_line_endings_and_changed_source_are_distinct(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in NAMES:
                (root / name).write_bytes(b"# synthetic source\n")
            original = collect(root)
            self.assertEqual(compare(original, collect(root))["status"], "matched")
            (root / NAMES[0]).write_bytes(b"# synthetic source\r\n")
            ending = compare(original, collect(root))
            self.assertEqual(ending["files"][0]["comparison"], "line-endings-only")
            self.assertEqual(ending["status"], "review-required")
            (root / NAMES[0]).write_bytes(b"# changed\n")
            self.assertEqual(compare(original, collect(root))["files"][0]["comparison"], "different")

    def test_invalid_report_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            path.write_text(json.dumps({"schemaVersion": 1, "files": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_report(path)


if __name__ == "__main__":
    unittest.main()
