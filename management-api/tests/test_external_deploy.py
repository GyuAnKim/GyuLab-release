"""Unit tests for Phase 3 External Deployment Engine & Phase 4 Unified History."""
import base64
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _name in ("fcntl", "pwd"):
    sys.modules.setdefault(_name, types.ModuleType(_name))
if not hasattr(sys.modules["pwd"], "getpwuid"):
    sys.modules["pwd"].getpwuid = lambda uid: ("root",)

from app import core, deployment_profiles as dp, external_deploy as ed, git_deploy  # noqa: E402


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


SAMPLE_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nTESTKEYDATA\n-----END OPENSSH PRIVATE KEY-----\n"
SAMPLE_HOST_KEY = "cloud.example.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestHostKeyData1234567890"


class ExternalDeployTests(unittest.TestCase):
    def setUp(self):
        self._enc, self._dec = git_deploy.encrypt_secret, git_deploy.decrypt_secret
        git_deploy.encrypt_secret = lambda value: base64.b64encode(("enc:" + value).encode()).decode()
        git_deploy.decrypt_secret = lambda token: base64.b64decode(token).decode()[4:]
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.conn = lambda: FakeConnection(self.db)
        self.db.executescript("""
            CREATE TABLE deployments(
                id TEXT PRIMARY KEY, job_id TEXT, project_id TEXT NOT NULL, project_name TEXT NOT NULL,
                version TEXT NOT NULL DEFAULT '', commit_sha TEXT NOT NULL DEFAULT '',
                commit_message TEXT NOT NULL DEFAULT '', branch TEXT NOT NULL DEFAULT '',
                trigger_kind TEXT NOT NULL DEFAULT 'manual', triggered_by TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL, phase TEXT NOT NULL DEFAULT 'queued',
                started_at REAL NOT NULL, finished_at REAL, image_digest TEXT NOT NULL DEFAULT '',
                rollback_backup_id TEXT NOT NULL DEFAULT '', restored_from_version TEXT NOT NULL DEFAULT '',
                logs TEXT NOT NULL DEFAULT '[]', error_summary TEXT
            );
        """)
        dp.initialize(self.conn)
        ed.initialize(self.conn)
        self.src_dir = Path(tempfile.mkdtemp(prefix="gyulab-proj-"))
        (self.src_dir / "Dockerfile").write_text("FROM alpine\n", encoding="utf-8")
        (self.src_dir / "index.html").write_text("<h1>Hello</h1>\n", encoding="utf-8")
        (self.src_dir / ".env").write_text("SECRET=never_upload\n", encoding="utf-8")
        self.project = {"id": 5, "name": "portal", "path": str(self.src_dir)}
        self.live = dp.live_state({"status": "running", "domain": "portal.gyulab.internal", "databases": []})

    def tearDown(self):
        git_deploy.encrypt_secret, git_deploy.decrypt_secret = self._enc, self._dec
        shutil.rmtree(self.src_dir, ignore_errors=True)
        self.db.close()

    def assertRejected(self, status, fn, *args, **kwargs):
        with self.assertRaises(core.CoreError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.status, status, str(ctx.exception))

    def create_cloud_server(self):
        return ed.create_server(self.db, "admin@gyulab", {
            "name": "My VPS",
            "serverType": "personal_cloud",
            "host": "cloud.example.com",
            "port": 22,
            "username": "deploy",
            "protocol": "ssh",
            "authMode": "key",
            "privateKey": SAMPLE_KEY,
            "knownHostsLine": SAMPLE_HOST_KEY,
            "baseDir": "/opt/gyulab",
            "settings": {"domain": "portal.example.com", "httpsMode": "caddy", "appPort": 8080},
        })

    def create_school_server(self, protocol="ssh"):
        return ed.create_server(self.db, "admin@gyulab", {
            "name": f"School-{protocol}",
            "serverType": "school_server",
            "host": "ver.dcism.org",
            "port": 22072,
            "username": "s25102633",
            "protocol": protocol,
            "authMode": "key",
            "privateKey": SAMPLE_KEY,
            "knownHostsLine": "ver.dcism.org ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAISchoolKeyData",
            "baseDir": "public_html",
            "settings": {"runMode": "static"},
        })

    def test_server_crud_hides_secrets_and_validates_protocol(self):
        srv = self.create_cloud_server()
        self.assertTrue(srv["hasPrivateKey"])
        self.assertTrue(srv["hostKeyVerified"])
        self.assertNotIn("TESTKEYDATA", repr(srv))
        self.assertRejected(422, ed.create_server, self.db, "admin", {
            "name": "BadCloud", "serverType": "personal_cloud", "host": "a.com", "username": "u",
            "protocol": "sftp", "authMode": "key", "privateKey": SAMPLE_KEY,
        })
        self.assertRejected(422, ed.delete_server, self.db, srv["id"], "wrong")
        res = ed.delete_server(self.db, srv["id"], "My VPS")
        self.assertEqual(res["deletedId"], srv["id"])

    def test_server_probe_detects_capabilities(self):
        srv = self.create_cloud_server()
        fake = subprocess.CompletedProcess([], 0, stdout="OS=Linux x86_64\nDOCKER=1\nCOMPOSE=1\nCADDY=1\nSHA256=1\n", stderr="")
        with patch.object(ed, "_ssh_exec", return_value=fake):
            res = ed.test_server(self.db, srv["id"])
        self.assertTrue(res["ok"])
        self.assertTrue(res["server"]["capabilities"]["docker"])
        self.assertTrue(res["server"]["capabilities"]["caddy"])

    def test_personal_cloud_deploy_verifies_sha256_and_records_unified_history(self):
        srv = self.create_cloud_server()
        prof = dp.create_profile(self.db, "admin", self.project, self.live, {
            "name": "Cloud Prod", "targetType": "personal_cloud", "targetRef": srv["id"], "deployDir": "/opt/gyulab/portal",
        })
        self.db.commit()

        def fake_ssh(server_row, script, timeout=60):
            if "sha256sum" in script:
                return subprocess.CompletedProcess([], 0, stdout=captured_sha["val"] + "\n", stderr="")
            return subprocess.CompletedProcess([], 0, stdout="ok\n", stderr="")

        captured_sha = {"val": ""}
        orig_bundle = ed.build_source_bundle

        def capture_bundle(*args, **kwargs):
            path, sha, commit = orig_bundle(*args, **kwargs)
            captured_sha["val"] = sha
            return path, sha, commit

        with patch.object(ed, "build_source_bundle", side_effect=capture_bundle), \
             patch.object(ed, "_ssh_exec", side_effect=fake_ssh), \
             patch.object(ed, "_scp_upload", return_value=subprocess.CompletedProcess([], 0, stdout="", stderr="")):
            res = ed.execute_deploy(self.conn, "admin@gyulab", self.project, prof["id"])

        self.assertEqual(res["version"], "v1")
        self.assertEqual(res["archiveSha256"], captured_sha["val"])
        releases = ed.list_releases(self.db, prof["id"])
        self.assertEqual(len(releases), 1)
        dep_row = self.db.execute("SELECT * FROM deployments WHERE id=?", (res["deploymentId"],)).fetchone()
        self.assertEqual((dep_row["target_type"], dep_row["target_name"], dep_row["profile_name"]), ("personal_cloud", "My VPS", "Cloud Prod"))

    def test_integrity_mismatch_aborts_deployment_and_marks_failed(self):
        srv = self.create_cloud_server()
        prof = dp.create_profile(self.db, "admin", self.project, self.live, {
            "name": "Cloud Prod", "targetType": "personal_cloud", "targetRef": srv["id"], "deployDir": "/opt/gyulab/portal",
        })
        self.db.commit()

        def bad_sha(server_row, script, timeout=60):
            if "sha256sum" in script:
                return subprocess.CompletedProcess([], 0, stdout="0000000000000000\n", stderr="")
            return subprocess.CompletedProcess([], 0, stdout="", stderr="")

        with patch.object(ed, "_ssh_exec", side_effect=bad_sha), \
             patch.object(ed, "_scp_upload", return_value=subprocess.CompletedProcess([], 0, stdout="", stderr="")):
            self.assertRejected(409, ed.execute_deploy, self.conn, "admin@gyulab", self.project, prof["id"])
        row = self.db.execute("SELECT status, error_summary FROM deployments ORDER BY started_at DESC LIMIT 1").fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertIn("SHA-256", row["error_summary"])

    def test_school_server_deploy_and_rollback(self):
        srv = self.create_school_server(protocol="ssh")
        prof = dp.create_profile(self.db, "admin", self.project, self.live, {
            "name": "School Demo", "targetType": "school_server", "targetRef": srv["id"],
            "environment": "demo", "deployDir": "public_html/portal", "runtime": "static",
        })
        self.db.commit()
        captured_sha = {"val": ""}
        orig_bundle = ed.build_source_bundle

        def capture_bundle(*args, **kwargs):
            path, sha, commit = orig_bundle(*args, **kwargs)
            captured_sha["val"] = sha
            return path, sha, commit

        def fake_ssh(server_row, script, timeout=60):
            if "sha256sum" in script:
                return subprocess.CompletedProcess([], 0, stdout=captured_sha["val"] + "\n", stderr="")
            return subprocess.CompletedProcess([], 0, stdout="", stderr="")

        with patch.object(ed, "build_source_bundle", side_effect=capture_bundle), \
             patch.object(ed, "_ssh_exec", side_effect=fake_ssh), \
             patch.object(ed, "_scp_upload", return_value=subprocess.CompletedProcess([], 0, stdout="", stderr="")):
            dep = ed.execute_deploy(self.conn, "admin@gyulab", self.project, prof["id"])
            rb = ed.execute_rollback(self.conn, "admin@gyulab", self.project, prof["id"], dep["releaseId"])
        self.assertEqual(rb["version"], "v1")

    def test_sftp_only_school_server_uploads_file_tree_and_rolls_back(self):
        srv = self.create_school_server(protocol="sftp")
        prof = dp.create_profile(self.db, "admin", self.project, self.live, {
            "name": "School SFTP", "targetType": "school_server", "targetRef": srv["id"],
            "environment": "demo", "deployDir": "public_html/sftp-app", "runtime": "static",
        })
        self.db.commit()
        snap_root = Path(tempfile.mkdtemp(prefix="gyulab-sftp-snap-"))
        self.addCleanup(lambda: shutil.rmtree(snap_root, ignore_errors=True))
        batches = []

        def fake_sftp(server_row, commands_text, timeout=60):
            batches.append(commands_text)
            if commands_text.startswith("ls -l "):
                # Extract manifest path from previous put batch to get exact byte size
                for line in reversed(batches[-2].splitlines()):
                    if ".gyulab-release.json" in line and line.startswith("put "):
                        import shlex
                        local_manifest = shlex.split(line)[1]
                        sz = Path(local_manifest).stat().st_size
                        return subprocess.CompletedProcess([], 0, stdout=f"-rw-r--r-- 1 u g {sz} .gyulab-release.json\n", stderr="")
            return subprocess.CompletedProcess([], 0, stdout="", stderr="")

        with patch.object(ed, "_sftp_batch", side_effect=fake_sftp):
            dep = ed.execute_deploy(self.conn, "admin@gyulab", self.project, prof["id"], sftp_snapshot_root=snap_root)
            rb = ed.execute_rollback(self.conn, "admin@gyulab", self.project, prof["id"], dep["releaseId"])

        self.assertEqual(dep["version"], "v1")
        self.assertEqual(rb["version"], "v1")
        self.assertTrue(any("index.html" in b and "put " in b for b in batches))
        self.assertTrue(any(".gyulab-release.json" in b for b in batches))

    def test_https_config_scripts_for_caddy_nginx_and_reverse_proxy(self):
        caddy = ed._build_https_config_script("/opt/app", "app.example.com", 8080, "caddy")
        self.assertIn("caddy reload", caddy)
        self.assertIn("reverse_proxy 127.0.0.1:8080", caddy)
        nginx = ed._build_https_config_script("/opt/app", "app.example.com", 8080, "nginx_certbot")
        self.assertIn("proxy_pass http://127.0.0.1:8080", nginx)
        self.assertIn("nginx -t", nginx)
        proxy = ed._build_https_config_script("/opt/app", "app.example.com", 8080, "reverse_proxy")
        self.assertIn("UPSTREAM=http://127.0.0.1:8080", proxy)

    def test_publish_subfolder_dist_bundles_only_frontend_build_output(self):
        dist_dir = self.src_dir / "frontend" / "dist"
        (dist_dir / "assets").mkdir(parents=True)
        (dist_dir / "index.html").write_text("<html>Built React App</html>", encoding="utf-8")
        (dist_dir / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
        (self.src_dir / "server_secret.py").write_text("BACKEND_ONLY=1", encoding="utf-8")

        srv = self.create_school_server(protocol="sftp")
        prof = dp.create_profile(self.db, "admin", self.project, self.live, {
            "name": "School React",
            "targetType": "school_server",
            "targetRef": srv["id"],
            "environment": "demo",
            "deployDir": "public_html/react-app",
            "appPath": "frontend/dist",
            "runtime": "static",
        })
        self.assertEqual(prof["appPath"], "frontend/dist")
        self.db.commit()

        import tarfile
        work = Path(tempfile.mkdtemp(prefix="gyulab-dist-test-"))
        self.addCleanup(lambda: shutil.rmtree(work, ignore_errors=True))
        row = self.db.execute("SELECT * FROM deployment_profiles WHERE id=?", (prof["id"],)).fetchone()
        archive_path, _, _ = ed.build_source_bundle(self.project, dict(row), work)
        with tarfile.open(archive_path, "r:gz") as tar:
            names = sorted(tar.getnames())
        self.assertEqual(names, ["assets/app.js", "index.html"])

        # Missing publish folder fails with helpful error
        bad_row = dict(row)
        bad_row["app_path"] = "nonexistent/dist"
        self.assertRejected(409, ed.build_source_bundle, self.project, bad_row, work)


if __name__ == "__main__":
    unittest.main()
