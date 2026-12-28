"""Unit tests for Phase 6 Remote Database Migration Engine."""
import base64
import json
import shutil
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _name in ("fcntl", "pwd"):
    sys.modules.setdefault(_name, types.ModuleType(_name))

from app import core, git_deploy, remote_db_migration as rdm  # noqa: E402


class FakeConnection:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, exc_type, *exc):
        if exc_type is None:
            self.db.commit()
        else:
            self.db.rollback()
        return False


SAMPLE_MANIFEST = {
    "migrations": [
        {
            "id": "001_create_notes",
            "engine": "postgres",
            "operations": [
                {
                    "op": "create_table",
                    "table": "notes",
                    "columns": [
                        {"name": "id", "type": "integer", "nullable": False},
                        {"name": "body", "type": "text", "nullable": False},
                    ],
                }
            ],
        }
    ]
}


class RemoteDbMigrationTests(unittest.TestCase):
    def setUp(self):
        self._enc, self._dec = git_deploy.encrypt_secret, git_deploy.decrypt_secret
        git_deploy.encrypt_secret = lambda value: base64.b64encode(("enc:" + value).encode()).decode()
        git_deploy.decrypt_secret = lambda token: base64.b64decode(token).decode()[4:]
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.conn = lambda: FakeConnection(self.db)
        rdm.initialize(self.conn)
        self.proj_dir = Path(tempfile.mkdtemp(prefix="gyulab-rmig-"))
        self.backup_dir = Path(tempfile.mkdtemp(prefix="gyulab-rbak-"))
        (self.proj_dir / "gyulab-migrations.json").write_text(json.dumps(SAMPLE_MANIFEST), encoding="utf-8")
        self.project = {"id": 12, "name": "notesapp", "path": str(self.proj_dir)}

    def tearDown(self):
        git_deploy.encrypt_secret, git_deploy.decrypt_secret = self._enc, self._dec
        shutil.rmtree(self.proj_dir, ignore_errors=True)
        shutil.rmtree(self.backup_dir, ignore_errors=True)
        self.db.close()

    def make_conn(self, engine="postgres"):
        return rdm.create_connection(self.db, "admin@gyulab", self.project, {
            "name": f"Cloud {engine}",
            "engine": engine,
            "location": "remote",
            "host": "db.example.com",
            "databaseName": "notes_prod",
            "username": "migrator",
            "password": "pw",
            "tlsMode": "require",
        })

    def test_auto_recovery_enabled_only_when_both_backup_and_restore_verified(self):
        c = self.make_conn("postgres")
        self.assertFalse(c["autoRecoverySupported"])
        # Case 1: pg_dump present, but user lacks CREATE privilege -> autoRecoverySupported stays False
        with patch.object(rdm, "_exec_query", side_effect=["1", "f"]), \
             patch.object(shutil, "which", return_value="/usr/bin/pg_dump"):
            res = rdm.test_connection(self.db, self.project["id"], c["id"])
        self.assertTrue(res["connection"]["canBackup"])
        self.assertFalse(res["connection"]["canRestore"])
        self.assertFalse(res["connection"]["autoRecoverySupported"])

        # Case 2: both verified -> autoRecoverySupported becomes True
        with patch.object(rdm, "_exec_query", side_effect=["1", "t"]), \
             patch.object(shutil, "which", return_value="/usr/bin/pg_dump"):
            res2 = rdm.test_connection(self.db, self.project["id"], c["id"])
        self.assertTrue(res2["connection"]["autoRecoverySupported"])

    def test_preview_and_approved_execution_with_backup_and_history(self):
        c = self.make_conn("postgres")
        self.db.execute("UPDATE remote_db_connections SET can_backup=1, can_restore=1, auto_recovery_supported=1 WHERE id=?", (c["id"],))
        self.db.commit()

        with patch.object(rdm, "_remote_ledger", return_value={}):
            plan = rdm.preview_migration(self.db, "admin@gyulab", self.project, c["id"])
        self.db.commit()
        self.assertEqual(plan["pendingCount"], 1)
        self.assertIn("CREATE TABLE", plan["pending"][0]["compiled"][0])

        fake_backup = self.backup_dir / "b.dump"
        fake_backup.write_bytes(b"PGDMP-TEST")
        with patch.object(rdm, "_create_backup", return_value=(fake_backup, "abc123")), \
             patch.object(rdm, "_exec_query", return_value="OK"):
            res = rdm.execute_migration(self.conn, "admin@gyulab", self.project, c["id"], plan["planId"], c["name"], backup_root=self.backup_dir)
        self.assertEqual(res["applied"], ["001_create_notes"])
        self.assertEqual(res["backupSha256"], "abc123")
        hist = rdm.list_history(self.db, self.project["id"])
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["status"], "succeeded")

    def test_failed_migration_triggers_auto_recovery_when_verified(self):
        c = self.make_conn("postgres")
        self.db.execute("UPDATE remote_db_connections SET can_backup=1, can_restore=1, auto_recovery_supported=1 WHERE id=?", (c["id"],))
        self.db.commit()

        with patch.object(rdm, "_remote_ledger", return_value={}):
            plan = rdm.preview_migration(self.db, "admin@gyulab", self.project, c["id"])
        self.db.commit()

        fake_backup = self.backup_dir / "b.dump"
        fake_backup.write_bytes(b"PGDMP-TEST")
        with patch.object(rdm, "_create_backup", return_value=(fake_backup, "abc123")), \
             patch.object(rdm, "_exec_query", side_effect=core.CoreError("syntax error", 409)), \
             patch.object(rdm, "_restore_backup") as mock_restore:
            with self.assertRaises(core.CoreError):
                rdm.execute_migration(self.conn, "admin@gyulab", self.project, c["id"], plan["planId"], c["name"], backup_root=self.backup_dir)
        mock_restore.assert_called_once_with(unittest.mock.ANY, str(fake_backup), "abc123")
        hist = rdm.list_history(self.db, self.project["id"])
        self.assertEqual(hist[0]["status"], "rolled_back")
        self.assertTrue(hist[0]["recovered"])

    def test_docker_fallback_when_host_cli_missing(self):
        def fake_which(name):
            return "/usr/bin/docker" if name == "docker" else None

        with patch.object(shutil, "which", side_effect=fake_which):
            self.assertTrue(rdm._has_driver("pg_dump", "postgres"))
            cmd, _, used_docker = rdm._wrap_docker_cmd("postgres", ["psql", "-c", "SELECT 1;"], {"PGPASSWORD": "pw"})
        self.assertTrue(used_docker)
        self.assertEqual(cmd[:5], ["docker", "exec", "-i", "-e", "PGPASSWORD=pw"])
        self.assertEqual(cmd[5:7], ["postgres", "psql"])

    def test_local_managed_db_auto_populates_endpoint_and_credentials(self):
        fake_row = {
            "id": 7, "project_id": self.project["id"], "engine": "mysql",
            "port": 3306, "database_name": "gyu_notes_1234", "status": "active",
        }
        fake_creds = {"username": "gyu_notes_1234u", "password": "auto-secret-password", "url": "mysql://..."}
        with patch.object(core, "registry", return_value=[fake_row]), \
             patch.object(core, "credentials", return_value=fake_creds):
            conn = rdm.create_connection(self.db, "admin@gyulab", self.project, {
                "location": "local",
                "managedDatabaseId": "7",
            })
        self.assertEqual(conn["name"], "Local MySQL")
        self.assertEqual(conn["engine"], "mysql")
        self.assertEqual(conn["host"], "127.0.0.1")
        self.assertEqual(conn["port"], 3306)
        self.assertEqual(conn["databaseName"], "gyu_notes_1234")
        self.assertEqual(conn["username"], "gyu_notes_1234u")
        self.assertEqual(conn["tlsMode"], "disable")
        self.assertTrue(conn["hasPassword"])


if __name__ == "__main__":
    unittest.main()
