"""New-install capacity profile and preservation of a saved retention policy."""

import json
import sqlite3
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.modules.setdefault("fcntl", types.ModuleType("fcntl"))
from app import retention


class RetentionCapacityTests(unittest.TestCase):
    def test_new_install_limits_scale_on_a_smaller_disk(self):
        small = retention.initial_policy_for_capacity(64 * retention.GIB)
        self.assertEqual(small["limits"]["backupsBytes"], 5 * retention.GIB)
        self.assertEqual(small["limits"]["targetFreeBytes"], 12 * retention.GIB + 512 * retention.MIB)
        self.assertEqual(small["limits"]["containerLogBytes"], retention.DEFAULT["limits"]["containerLogBytes"])
        self.assertEqual(retention.initial_policy_for_capacity(256 * retention.GIB), retention.DEFAULT)
        self.assertEqual(retention.initial_policy_for_capacity(1024 * retention.GIB), retention.DEFAULT)
        self.assertEqual(retention.DEFAULT["limits"]["targetFreeBytes"], 50 * retention.GIB)

    def test_existing_policy_row_is_not_replaced(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE policy(id INTEGER PRIMARY KEY, value TEXT NOT NULL, revision INTEGER NOT NULL)")
            retention.insert_initial_policy(db, 64 * retention.GIB)
            first = db.execute("SELECT value,revision FROM policy WHERE id=1").fetchone()
            retention.insert_initial_policy(db, 512 * retention.GIB)
            self.assertEqual(db.execute("SELECT value,revision FROM policy WHERE id=1").fetchone(), first)
            self.assertEqual(json.loads(first[0])["limits"]["backupsBytes"], 5 * retention.GIB)

    def test_invalid_capacity_is_rejected(self):
        for value in (0, -1, 1.5, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                retention.initial_policy_for_capacity(value)


if __name__ == "__main__":
    unittest.main()
