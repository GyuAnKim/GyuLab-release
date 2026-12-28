"""Unit tests for Phase 2 Internal Multi-Environment Deployment Engine."""
import base64
import json
import sqlite3
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _name in ("fcntl", "pwd"):
    sys.modules.setdefault(_name, types.ModuleType(_name))

from app import core, deployment_profiles as dp, git_deploy, internal_deploy as idp  # noqa: E402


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


PARENT = {"id": 10, "name": "shop", "domain": "shop.gyulab.internal", "port": 8100, "path": "/srv/projects/shop"}


def make_live(domain="shop.gyulab.internal", status="running", public=False, provider="cloudflare-tunnel", engines=("postgres",)):
    view = {
        "status": status,
        "domain": domain,
        "databases": [{"engine": e, "status": "active"} for e in engines],
        "repoUrl": "",
        "gitBranch": "",
    }
    exposure = {"accessMode": "public", "publicUrl": f"https://{domain.split('.')[0]}.example.org", "provider": provider} if public else None
    return dp.live_state(view, exposure, None)


class InternalDeployTests(unittest.TestCase):
    def setUp(self):
        self._enc, self._dec = git_deploy.encrypt_secret, git_deploy.decrypt_secret
        git_deploy.encrypt_secret = lambda value: base64.b64encode(("enc:" + value).encode()).decode()
        git_deploy.decrypt_secret = lambda token: base64.b64decode(token).decode()[4:]
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.conn = lambda: FakeConnection(self.db)
        self.db.executescript("""
            CREATE TABLE project_metadata(project_id TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE git_configs(
                project_id TEXT PRIMARY KEY, project_name TEXT NOT NULL, repo_url TEXT NOT NULL DEFAULT '',
                repo_full_name TEXT NOT NULL DEFAULT '', auth_mode TEXT NOT NULL DEFAULT 'public',
                branch TEXT NOT NULL DEFAULT 'main', app_path TEXT NOT NULL DEFAULT '.',
                auto_deploy INTEGER NOT NULL DEFAULT 0, webhook_secret_enc TEXT NOT NULL DEFAULT '',
                webhook_secret_hint TEXT NOT NULL DEFAULT '', current_version TEXT NOT NULL DEFAULT '',
                deployed_commit TEXT NOT NULL DEFAULT '', deployed_message TEXT NOT NULL DEFAULT '',
                deployed_branch TEXT NOT NULL DEFAULT '', deployed_at REAL, last_checked_at REAL,
                last_check_ok INTEGER, last_check_error TEXT, latest_commit TEXT NOT NULL DEFAULT '',
                latest_message TEXT NOT NULL DEFAULT '', latest_author TEXT NOT NULL DEFAULT '',
                latest_committed_at TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL
            );
        """)
        dp.initialize(self.conn)
        self.db.execute("INSERT INTO project_metadata VALUES (?,?)", (str(PARENT["id"]), json.dumps({"framework": "FastAPI"})))
        self.live = make_live()

    def tearDown(self):
        git_deploy.encrypt_secret, git_deploy.decrypt_secret = self._enc, self._dec
        self.db.close()

    def assertRejected(self, status, fn, *args, **kwargs):
        with self.assertRaises(core.CoreError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.status, status, str(ctx.exception))

    def test_derive_slug_handles_defaults_collisions_and_validation(self):
        slug, name = idp.derive_slug("shop", "Local Dev", "development")
        self.assertEqual((slug, name), ("dev", "dev-shop"))
        slug2, name2 = idp.derive_slug("shop", "Dev 2", "development", taken_names={"dev-shop"})
        self.assertEqual((slug2, name2), ("dev2", "dev2-shop"))
        slug3, name3 = idp.derive_slug("shop", "QA", "staging", explicit_slug="qa-1")
        self.assertEqual((slug3, name3), ("qa-1", "qa-1-shop"))
        self.assertRejected(422, idp.derive_slug, "shop", "Bad", "development", explicit_slug="BAD_SLUG")
        self.assertRejected(409, idp.derive_slug, "shop", "Dup", "development", explicit_slug="dev", taken_names={"dev-shop"})

    def test_provision_creates_isolated_sibling_project_and_dbs(self):
        dev_profile = dp.create_profile(
            self.db, "admin@gyulab", PARENT, self.live,
            {"name": "Local Dev", "targetType": "gyulab_private", "environment": "development", "database": {"mode": "isolated", "engines": ["postgres", "mysql"]}},
        )
        self.assertTrue(dev_profile["provisionable"])
        self.assertFalse(dev_profile["requiresApproval"])
        self.assertEqual(dev_profile["domain"], "dev-shop.gyulab.internal")

        env_row = {"id": 22, "name": "dev-shop", "domain": "dev-shop.gyulab.internal", "port": 8101, "path": "/srv/projects/dev-shop"}
        cli_calls = []

        def fake_cli(cmd, *args, **kwargs):
            cli_calls.append((cmd, args))

        with patch.object(core, "registry", return_value=[{"name": "shop"}]), \
             patch.object(core, "cli", side_effect=fake_cli), \
             patch.object(core, "project_row", return_value=env_row), \
             patch.object(idp.templates, "apply_template") as mock_tpl, \
             patch.object(idp.mysql_console, "sync") as mock_mysql:
            res = idp.provision_profile(self.conn, "admin@gyulab", PARENT, dev_profile["id"], {})

        self.assertEqual(res["environmentProject"]["name"], "dev-shop")
        self.assertIn(("create", ("dev-shop",)), cli_calls)
        self.assertIn(("db", ("create", "dev-shop", "postgres")), cli_calls)
        self.assertIn(("db", ("attach", "dev-shop", "postgres")), cli_calls)
        self.assertIn(("db", ("create", "dev-shop", "mysql")), cli_calls)
        mock_tpl.assert_called_once_with(env_row, "FastAPI")
        mock_mysql.assert_called_once()

        # Verify simultaneous Dev + Prod live views and delete protection
        env_lives = {dev_profile["id"]: make_live(domain="dev-shop.gyulab.internal", status="running", engines=("postgres", "mysql"))}
        listed = dp.list_profiles(self.db, PARENT, self.live, True, env_lives=env_lives)["profiles"]
        self.assertEqual(len(listed), 2)
        dev_view = next(p for p in listed if p["id"] == dev_profile["id"])
        self.assertFalse(dev_view["provisionable"])
        self.assertEqual(dev_view["runtimeProject"]["name"], "dev-shop")
        self.assertEqual(dev_view["domain"], "dev-shop.gyulab.internal")
        self.assertRejected(409, dp.delete_profile, self.db, PARENT, self.live, dev_profile["id"], "Local Dev", env_lives=env_lives)

    def test_provision_public_profile_enables_cloudflare_tunnel(self):
        pub_profile = dp.create_profile(
            self.db, "admin@gyulab", PARENT, self.live,
            {"name": "Staging Public", "targetType": "gyulab_public", "environment": "staging", "accessMode": "invite_only"},
        )
        env_row = {"id": 23, "name": "stg-shop", "domain": "stg-shop.gyulab.internal", "port": 8102, "path": "/srv/projects/stg-shop"}
        with patch.object(core, "registry", return_value=[{"name": "shop"}]), \
             patch.object(core, "cli"), \
             patch.object(core, "project_row", return_value=env_row), \
             patch.object(idp.templates, "apply_template"), \
             patch.object(idp.public_share, "enable") as mock_share:
            idp.provision_profile(
                self.conn, "admin@gyulab", PARENT, pub_profile["id"],
                {"provider": "cloudflare-tunnel", "expiresIn": "7d", "accessMode": "invite_only"},
            )
        mock_share.assert_called_once()
        args = mock_share.call_args[0]
        self.assertEqual(args[1]["name"], "stg-shop")
        self.assertEqual(args[2], {"provider": "cloudflare-tunnel", "expiresIn": "7d", "accessMode": "invite_only"})

    def test_administrator_approval_required_for_protected_redeploy(self):
        default = dp.list_profiles(self.db, PARENT, self.live, True)["profiles"][0]
        self.assertTrue(default["requiresApproval"])
        self.assertTrue(idp.requires_deployment_approval(self.db, PARENT, default["id"], "redeploy"))
        self.assertFalse(idp.requires_deployment_approval(self.db, PARENT, default["id"], "restart"))
        self.assertRejected(422, idp.validate_action, self.db, PARENT, {"id": "10", "profileId": default["id"], "action": "redeploy"})
        self.assertRejected(422, idp.validate_action, self.db, PARENT, {"id": "10", "profileId": default["id"], "action": "redeploy", "confirmName": "wrong"})
        # Valid confirmation passes
        idp.validate_action(self.db, PARENT, {"id": "10", "profileId": default["id"], "action": "redeploy", "confirmName": default["name"]})

    def test_execute_action_runs_on_isolated_runtime_project(self):
        dev_profile = dp.create_profile(self.db, "admin@gyulab", PARENT, self.live, {"name": "Dev", "targetType": "gyulab_private"})
        self.db.execute(
            "INSERT INTO profile_environments VALUES (?,?,?,?,?,?,?)",
            (dev_profile["id"], str(PARENT["id"]), "22", "shop-dev", "dev", "admin@gyulab", 1.0),
        )
        env_row = {"id": 22, "name": "shop-dev", "domain": "shop-dev.gyulab.internal", "port": 8101, "path": "/srv/projects/shop-dev"}
        with patch.object(core, "project_row", return_value=env_row), \
             patch.object(idp.db_migration, "ensure_ready"), \
             patch.object(core, "cli") as mock_cli, \
             patch.object(core, "project_view", return_value={"status": "stopped"}):
            res = idp.execute_action(self.conn, "admin@gyulab", PARENT, dev_profile["id"], "stop")
        mock_cli.assert_called_once_with("manage", "stop", "shop-dev")
        self.assertEqual((res["projectName"], res["status"]), ("shop-dev", "stopped"))

    def test_visibility_toggle_between_private_and_cloudflare_public(self):
        default = dp.list_profiles(self.db, PARENT, self.live, True)["profiles"][0]
        self.db.commit()
        with patch.object(idp.public_share, "enable") as mock_enable, \
             patch.object(idp.public_share, "disable") as mock_disable:
            res_pub = idp.execute_visibility(
                self.conn, "admin@gyulab", PARENT, default["id"],
                {"visibility": "public", "provider": "cloudflare-tunnel", "expiresIn": "always", "accessMode": "public"},
            )
            self.assertEqual((res_pub["targetType"], res_pub["accessMode"]), ("gyulab_public", "public"))
            mock_enable.assert_called_once()

            res_priv = idp.execute_visibility(self.conn, "admin@gyulab", PARENT, default["id"], {"visibility": "private"})
            self.assertEqual((res_priv["targetType"], res_priv["accessMode"]), ("gyulab_private", "private"))
            mock_disable.assert_called_once()


if __name__ == "__main__":
    unittest.main()
