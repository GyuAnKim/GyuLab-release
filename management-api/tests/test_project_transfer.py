"""Unit tests for Phase 5 Project Export / Import."""
import base64
import json
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _name in ("fcntl", "pwd"):
    sys.modules.setdefault(_name, types.ModuleType(_name))

from app import core, deployment_profiles as dp, git_deploy, project_transfer as pt  # noqa: E402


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


class ProjectTransferTests(unittest.TestCase):
    def setUp(self):
        self._enc, self._dec = git_deploy.encrypt_secret, git_deploy.decrypt_secret
        git_deploy.encrypt_secret = lambda value: base64.b64encode(("enc:" + value).encode()).decode()
        git_deploy.decrypt_secret = lambda token: base64.b64decode(token).decode()[4:]
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.conn = lambda: FakeConnection(self.db)
        self.db.execute("CREATE TABLE project_metadata(project_id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        dp.initialize(self.conn)
        pt.initialize(self.conn)

        self.src = Path(tempfile.mkdtemp(prefix="gyulab-src-"))
        self.exports = Path(tempfile.mkdtemp(prefix="gyulab-exp-"))
        (self.src / "app.py").write_text("print('hi')\n", encoding="utf-8")
        (self.src / "Dockerfile").write_text("FROM python:3.13\n", encoding="utf-8")
        (self.src / "gyulab-migrations.json").write_text('{"migrations":[]}\n', encoding="utf-8")
        (self.src / ".env").write_text("DB_PASSWORD=topsecret\n", encoding="utf-8")
        (self.src / "id_ed25519").write_text("PRIVATE KEY\n", encoding="utf-8")
        self.project = {"id": 3, "name": "alpha", "path": str(self.src), "domain": "alpha.gyulab.internal"}
        self.live = dp.live_state({"status": "running", "domain": "alpha.gyulab.internal", "databases": []})
        self.db.execute("INSERT INTO project_metadata VALUES (?,?)", ("3", json.dumps({"framework": "FastAPI", "runtime": "Python"})))
        prof = dp.create_profile(self.db, "admin", self.project, self.live, {"name": "Cloud", "targetType": "personal_cloud", "deployDir": "/opt/alpha"})
        dp.set_env_var(self.db, self.project, self.live, prof["id"], "PUBLIC_MODE", "on", False)
        dp.set_env_var(self.db, self.project, self.live, prof["id"], "API_SECRET", "super-secret-token", True)
        self.db.commit()

    def tearDown(self):
        git_deploy.encrypt_secret, git_deploy.decrypt_secret = self._enc, self._dec
        shutil.rmtree(self.src, ignore_errors=True)
        shutil.rmtree(self.exports, ignore_errors=True)
        self.db.close()

    def test_export_excludes_secrets_and_verifies_checksums(self):
        res = pt.export_project(self.conn, "admin@gyulab", self.project, include_db_backup=False, export_root=self.exports)
        self.assertTrue(res["id"].startswith("exp_"))
        inspected = pt.inspect_export(self.db, res["id"])
        self.assertTrue(inspected["verified"])
        files = inspected["manifest"]["files"]
        self.assertIn("source/app.py", files)
        self.assertIn("source/Dockerfile", files)
        self.assertIn("source/gyulab-migrations.json", files)
        self.assertNotIn("source/.env", files)
        self.assertNotIn("source/id_ed25519", files)
        # Env template keeps public value and blanks secret value
        cloud_vars = {v["key"]: v for v in inspected["envTemplate"]["Cloud"]}
        self.assertEqual(cloud_vars["PUBLIC_MODE"]["value"], "on")
        self.assertEqual(cloud_vars["API_SECRET"]["value"], "")
        self.assertNotIn("super-secret-token", json.dumps(inspected))

    def test_corrupted_bundle_rejected_on_verify(self):
        res = pt.export_project(self.conn, "admin@gyulab", self.project, export_root=self.exports)
        row = self.db.execute("SELECT archive_path FROM project_exports WHERE id=?", (res["id"],)).fetchone()
        # Tamper with source/app.py inside archive
        tampered = self.exports / "tampered.tar.gz"
        with tarfile.open(row["archive_path"], "r:gz") as orig, tarfile.open(tampered, "w:gz") as out:
            for m in orig:
                data = orig.extractfile(m).read()
                if m.name == "source/app.py":
                    data = b"print('tampered')\n"
                m.size = len(data)
                import io
                out.addfile(m, io.BytesIO(data))
        with self.assertRaises(core.CoreError) as ctx:
            pt.verify_bundle(tampered)
        self.assertEqual(ctx.exception.status, 409)

    def test_import_restores_project_files_profiles_and_env(self):
        exp = pt.export_project(self.conn, "admin@gyulab", self.project, export_root=self.exports)
        dest_dir = Path(tempfile.mkdtemp(prefix="gyulab-dest-"))
        self.addCleanup(lambda: shutil.rmtree(dest_dir, ignore_errors=True))
        new_proj = {"id": 99, "name": "beta", "path": str(dest_dir), "domain": "beta.gyulab.internal"}
        with patch.object(core, "registry", return_value=[]), \
             patch.object(core, "cli") as mock_cli, \
             patch.object(core, "project_row", return_value=new_proj):
            imported = pt.import_project(self.conn, "admin@gyulab", exp["id"], {
                "targetProjectName": "beta",
                "databaseEngines": ["postgres"],
                "envVars": {"API_SECRET": {"value": "new-secret", "secret": True}},
                "createProfiles": True,
            })
        self.assertEqual(imported["projectName"], "beta")
        self.assertIn("Cloud", imported["restoredProfiles"])
        self.assertTrue((dest_dir / "app.py").is_file())
        self.assertTrue((dest_dir / "Dockerfile").is_file())
        self.assertTrue(any(c.args[:2] == ("create", "beta") for c in mock_cli.call_args_list))
        self.assertTrue(any(c.args[:3] == ("db", "create", "beta") for c in mock_cli.call_args_list))

    def test_download_upload_and_db_backup_restore_on_import(self):
        backup_dir = Path(tempfile.mkdtemp(prefix="gyulab-dbbak-"))
        self.addCleanup(lambda: shutil.rmtree(backup_dir, ignore_errors=True))
        (backup_dir / "database.dump").write_bytes(b"PGDMP-MOCK-DATA")
        fake_backups = [{"id": "bk_1", "targetType": "database", "projectName": "alpha", "engine": "postgres", "verified": True}]

        with patch.object(core, "backups", return_value=fake_backups), \
             patch.object(core, "registry", return_value=[{"backup_path": str(backup_dir), "database_name": "gyu_alpha_1234"}]):
            exp = pt.export_project(self.conn, "admin@gyulab", self.project, include_db_backup=True, export_root=self.exports)

        # Stream download verifies SHA-256 and writes header + archive bytes
        import io
        buf = io.BytesIO()
        pt.stream_download(self.db, exp["id"], buf)
        header_line, raw_archive = buf.getvalue().split(b"\n", 1)
        header = json.loads(header_line.decode())
        self.assertTrue(header["data"]["filename"].endswith(".tar.gz"))
        self.assertEqual(header["data"]["sha256"], exp["sha256"])

        # Upload the downloaded archive to simulate migrating to another server
        uploaded_tmp = self.exports / "incoming.tar.gz"
        uploaded_tmp.write_bytes(raw_archive)
        up = pt.register_uploaded_bundle(self.conn, "admin@gyulab", uploaded_tmp, export_root=self.exports)
        self.assertEqual(up["projectId"], "uploaded")
        self.assertTrue(up["includeDbBackup"])

        # Import from uploaded bundle and verify DB backup restore is invoked
        dest_dir = Path(tempfile.mkdtemp(prefix="gyulab-dest2-"))
        self.addCleanup(lambda: shutil.rmtree(dest_dir, ignore_errors=True))
        new_proj = {"id": 100, "name": "gamma", "path": str(dest_dir), "domain": "gamma.gyulab.internal"}

        def fake_registry(sql, params=()):
            if "FROM databases" in sql:
                return [{"database_name": "gyu_gamma_9999", "username": "gyu_gamma_9999_u"}]
            return []

        with patch.object(core, "registry", side_effect=fake_registry), \
             patch.object(core, "cli"), \
             patch.object(core, "project_row", return_value=new_proj), \
             patch.object(pt, "restore_db_backup") as mock_restore:
            imported = pt.import_project(self.conn, "admin@gyulab", up["id"], {
                "targetProjectName": "gamma",
                "databaseEngines": ["postgres"],
                "restoreDbBackup": True,
                "envVars": {"API_SECRET": {"value": "restored-secret", "secret": True, "profileName": "Cloud"}},
                "createProfiles": True,
            })

        self.assertEqual(imported["restoredDatabaseBackups"], ["postgres"])
        mock_restore.assert_called_once_with(
            "postgres", "gyu_gamma_9999", "gyu_gamma_9999_u", "database.dump", b"PGDMP-MOCK-DATA", original_db_name="gyu_alpha_1234",
        )


if __name__ == "__main__":
    unittest.main()
