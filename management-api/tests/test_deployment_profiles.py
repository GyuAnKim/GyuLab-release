"""Unit tests for Phase 1 Deployment Profiles (run: python -m unittest discover -s tests)."""
import base64
import sqlite3
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _name in ("fcntl", "pwd"):  # POSIX-only modules imported by sibling app modules
    sys.modules.setdefault(_name, types.ModuleType(_name))

from app import core, deployment_profiles as dp, git_deploy  # noqa: E402


class FakeConnection:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        return False


PROJECT = {"id": 7, "name": "demo-app"}


def live(public=False, engines=("postgres",)):
    view = {"status": "running", "domain": "demo-app.gyulab.internal", "databases": [{"engine": e, "status": "active"} for e in engines], "repoUrl": "", "gitBranch": ""}
    exposure = {"accessMode": "public"} if public else None
    cfg = {"repo_url": "https://github.com/octo/demo", "branch": "develop", "app_path": "api", "current_version": "v3", "deployed_commit": "a" * 40, "deployed_at": 1_700_000_000.0}
    return dp.live_state(view, exposure, cfg)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self._enc, self._dec = git_deploy.encrypt_secret, git_deploy.decrypt_secret
        git_deploy.encrypt_secret = lambda value: base64.b64encode(("enc:" + value).encode()).decode()
        git_deploy.decrypt_secret = lambda token: base64.b64decode(token).decode()[4:]
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        dp.initialize(lambda: FakeConnection(self.db))
        self.live = live()
        self.reserved = frozenset({"demo-app.gyulab.internal", "other.gyulab.internal"})

    def tearDown(self):
        git_deploy.encrypt_secret, git_deploy.decrypt_secret = self._enc, self._dec
        self.db.close()

    def create(self, **params):
        base = {"name": "Local Dev", "targetType": "gyulab_private"}
        return dp.create_profile(self.db, "admin@gyulab", PROJECT, self.live, {**base, **params}, self.reserved)

    def assertRejected(self, status, fn, *args, **kwargs):
        with self.assertRaises(core.CoreError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.status, status, str(ctx.exception))

    # ---- default profile -------------------------------------------------
    def test_default_profile_is_created_once_and_mirrors_live_config(self):
        first = dp.list_profiles(self.db, PROJECT, live(public=True), True)
        second = dp.list_profiles(self.db, PROJECT, live(public=True), True)
        self.assertEqual(len(first["profiles"]), 1)
        self.assertEqual(first["profiles"][0]["id"], second["profiles"][0]["id"])
        profile = first["profiles"][0]
        self.assertTrue(profile["isDefault"])
        self.assertEqual(profile["targetType"], "gyulab_public")
        self.assertEqual(profile["accessMode"], "public")
        self.assertEqual(profile["repoUrl"], "https://github.com/octo/demo")
        self.assertEqual((profile["branch"], profile["appPath"], profile["currentVersion"]), ("develop", "api", "v3"))
        self.assertEqual(profile["database"], {"mode": "isolated", "engines": ["postgres"], "host": "", "port": None, "name": ""})
        self.assertEqual(profile["status"], "running")

    def test_default_profile_follows_visibility_changes_without_drift(self):
        dp.list_profiles(self.db, PROJECT, live(public=True), True)
        again = dp.list_profiles(self.db, PROJECT, live(public=False), True)["profiles"][0]
        self.assertEqual((again["targetType"], again["accessMode"]), ("gyulab_private", "private"))

    def test_default_profile_only_allows_metadata_edits(self):
        default = dp.list_profiles(self.db, PROJECT, self.live, True)["profiles"][0]
        updated = dp.update_profile(self.db, PROJECT, self.live, default["id"], {"name": "Production", "environment": "staging", "description": "x"})
        self.assertEqual((updated["name"], updated["environment"]), ("Production", "staging"))
        self.assertRejected(409, dp.update_profile, self.db, PROJECT, self.live, default["id"], {"domain": "x.gyulab.internal"})
        # echoing the current live value is harmless
        dp.update_profile(self.db, PROJECT, self.live, default["id"], {"domain": default["domain"], "name": "Production"})
        self.assertRejected(409, dp.delete_profile, self.db, PROJECT, self.live, default["id"], "Production")

    # ---- creation & validation ------------------------------------------
    def test_create_profiles_for_each_target(self):
        dev = self.create(domain="demo-dev.gyulab.internal")
        cloud = self.create(name="Cloud", targetType="personal_cloud", deployDir="/opt/gyulab/demo", domain="demo.example.com",
                            database={"mode": "external", "engines": ["postgres"], "host": "db.example.com", "name": "demo"})
        school = self.create(name="School", targetType="school_server", environment="demo", deployDir="public_html/demo", runtime="static")
        self.assertEqual((dev["environment"], dev["accessMode"], dev["runtime"]), ("development", "private", "docker"))
        self.assertEqual(cloud["database"]["port"], 5432)
        self.assertEqual((school["runtime"], school["status"]), ("static", "not_deployed"))
        self.assertEqual(len(dp.list_profiles(self.db, PROJECT, self.live, True)["profiles"]), 4)

    def test_create_rejects_invalid_combinations(self):
        self.assertRejected(422, self.create, accessMode="public")  # private target cannot be public
        self.assertRejected(422, self.create, name="Pub", targetType="gyulab_public", accessMode="private")
        self.assertRejected(422, self.create, targetType="personal_cloud", runtime="static", deployDir="/opt/x")
        self.assertRejected(422, self.create, domain="demo.example.com")  # private needs .gyulab.internal
        self.assertRejected(422, self.create, deployDir="/opt/x")  # internal manages its own directory
        self.assertRejected(422, self.create, targetType="personal_cloud")  # deploy dir required
        self.assertRejected(422, self.create, unknown="x")
        self.assertRejected(422, self.create, name="bad/name")
        self.assertRejected(422, self.create, targetType="nope")
        self.assertRejected(422, self.create, repoUrl="https://gitlab.com/a/b")
        self.assertRejected(422, self.create, repoUrl="https://github.com/a/b", branch="../x")

    def test_deploy_directory_safety(self):
        for bad in ("/etc/gyulab", "/usr/local/x", "/var/lib/docker/vol", "../escape", "a/../b", "/", "/opt//x", "/opt/x y", "/opt/$(id)"):
            self.assertRejected(422, self.create, name="x" + str(abs(hash(bad)) % 999), targetType="personal_cloud", deployDir=bad)
        ok = self.create(targetType="personal_cloud", deployDir="/opt/apps/demo/")
        self.assertEqual(ok["deployDir"], "/opt/apps/demo")

    def test_database_configuration_rules(self):
        school = {"targetType": "school_server", "deployDir": "www", "runtime": "static"}
        self.assertRejected(422, self.create, **school, database={"mode": "isolated", "engines": ["mysql"]})
        self.assertRejected(422, self.create, targetType="personal_cloud", deployDir="/srv/a", database={"mode": "isolated", "engines": []})
        self.assertRejected(422, self.create, targetType="personal_cloud", deployDir="/srv/a", database={"mode": "isolated", "engines": ["mysql"], "host": "h"})
        self.assertRejected(422, self.create, targetType="personal_cloud", deployDir="/srv/a", database={"mode": "external", "engines": ["mysql"], "host": "db", "name": "n", "port": 70000})
        self.assertRejected(422, self.create, targetType="personal_cloud", deployDir="/srv/a", database={"mode": "external", "engines": ["mysql", "postgres"], "host": "db", "name": "n"})
        self.assertRejected(422, self.create, targetType="personal_cloud", deployDir="/srv/a", database={"mode": "external", "engines": ["mysql"], "host": "db", "name": "n", "password": "x"})
        ok = self.create(**school, database={"mode": "external", "engines": ["mongodb"], "host": "mongo.school.edu", "name": "demo"})
        self.assertEqual(ok["database"]["port"], 27017)

    def test_domain_and_name_uniqueness(self):
        self.create(domain="a-dev.gyulab.internal")
        self.assertRejected(409, self.create, name="Other", domain="a-dev.gyulab.internal")
        self.assertRejected(409, self.create, name="Other", domain="demo-app.gyulab.internal")  # project's own domain
        self.assertRejected(409, self.create, name="local dev")  # name is case-insensitive unique

    def test_profile_limit(self):
        for index in range(dp.MAX_PROFILES - 1):  # default profile occupies one slot
            self.create(name=f"P{index}")
        self.assertRejected(409, self.create, name="One too many")

    # ---- update / delete -------------------------------------------------
    def test_update_and_target_change(self):
        profile = self.create(domain="a.gyulab.internal")
        moved = dp.update_profile(self.db, PROJECT, self.live, profile["id"], {"targetType": "personal_cloud", "deployDir": "/srv/demo", "domain": "demo.example.com"})
        self.assertEqual((moved["targetType"], moved["runtime"], moved["accessMode"]), ("personal_cloud", "docker", "private"))
        self.assertRejected(422, dp.update_profile, self.db, PROJECT, self.live, profile["id"], {"accessMode": "bogus"})
        self.assertRejected(404, dp.update_profile, self.db, PROJECT, self.live, "prof_" + "0" * 16, {"name": "x"})
        self.assertRejected(422, dp.update_profile, self.db, PROJECT, self.live, "../x", {"name": "x"})
        self.db.execute("UPDATE deployment_profiles SET status='stopped' WHERE id=?", (profile["id"],))
        self.assertRejected(409, dp.update_profile, self.db, PROJECT, self.live, profile["id"], {"targetType": "school_server"})

    def test_profiles_are_scoped_to_their_project(self):
        profile = self.create()
        other = {"id": 8, "name": "other-app"}
        self.assertRejected(404, dp.get_profile, self.db, other, self.live, profile["id"], True)

    def test_delete_requires_confirmation(self):
        profile = self.create()
        dp.set_env_var(self.db, PROJECT, self.live, profile["id"], "API_URL", "https://x", False)
        self.assertRejected(422, dp.delete_profile, self.db, PROJECT, self.live, profile["id"], "wrong")
        self.assertEqual(dp.delete_profile(self.db, PROJECT, self.live, profile["id"], "Local Dev")["deletedId"], profile["id"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM deployment_profile_env").fetchone()[0], 0)

    def test_running_profile_cannot_be_deleted(self):
        profile = self.create()
        self.db.execute("UPDATE deployment_profiles SET status='running' WHERE id=?", (profile["id"],))
        self.assertRejected(409, dp.delete_profile, self.db, PROJECT, self.live, profile["id"], "Local Dev")

    # ---- environment variables ------------------------------------------
    def test_environment_variables_mask_secrets(self):
        profile = self.create()
        dp.set_env_var(self.db, PROJECT, self.live, profile["id"], "API_URL", "https://api.example.com", False)
        view = dp.set_env_var(self.db, PROJECT, self.live, profile["id"], "API_TOKEN", "s3cret-value", True)
        by_key = {v["key"]: v for v in view["envVars"]}
        self.assertEqual(by_key["API_URL"]["value"], "https://api.example.com")
        self.assertIsNone(by_key["API_TOKEN"]["value"])
        self.assertTrue(by_key["API_TOKEN"]["secret"])
        self.assertNotIn("s3cret-value", repr(view))
        stored = self.db.execute("SELECT value_enc FROM deployment_profile_env WHERE key='API_TOKEN'").fetchone()[0]
        self.assertNotIn("s3cret-value", stored)
        # updating flips visibility and replaces the value
        view = dp.set_env_var(self.db, PROJECT, self.live, profile["id"], "API_TOKEN", "plain", False)
        self.assertEqual({v["key"]: v["value"] for v in view["envVars"]}["API_TOKEN"], "plain")
        view = dp.delete_env_var(self.db, PROJECT, self.live, profile["id"], "API_TOKEN")
        self.assertEqual([v["key"] for v in view["envVars"]], ["API_URL"])
        self.assertRejected(404, dp.delete_env_var, self.db, PROJECT, self.live, profile["id"], "API_TOKEN")

    def test_environment_variable_validation(self):
        profile = self.create()
        for key in ("lower", "1BAD", "GYULAB_POSTGRES_URL", "PATH", "LD_PRELOAD", "A" * 65, "BAD-KEY"):
            self.assertRejected(422, dp.set_env_var, self.db, PROJECT, self.live, profile["id"], key, "v", False)
        self.assertRejected(422, dp.set_env_var, self.db, PROJECT, self.live, profile["id"], "OK", "x" * 4097, False)
        self.assertRejected(422, dp.set_env_var, self.db, PROJECT, self.live, profile["id"], "OK", "a\x00b", False)
        self.assertRejected(422, dp.set_env_var, self.db, PROJECT, self.live, profile["id"], "OK", "v", "yes")
        for index in range(dp.MAX_ENV_VARS):
            dp.set_env_var(self.db, PROJECT, self.live, profile["id"], f"VAR_{index}", "v", False)
        self.assertRejected(409, dp.set_env_var, self.db, PROJECT, self.live, profile["id"], "ONE_MORE", "v", False)
        dp.set_env_var(self.db, PROJECT, self.live, profile["id"], "VAR_0", "changed", False)  # updates stay allowed

    def test_default_profile_accepts_environment_variables(self):
        default = dp.list_profiles(self.db, PROJECT, self.live, True)["profiles"][0]
        view = dp.set_env_var(self.db, PROJECT, self.live, default["id"], "FEATURE_FLAG", "on", False)
        self.assertEqual(view["envVars"][0]["key"], "FEATURE_FLAG")

    # ---- non-admin view & cleanup ---------------------------------------
    def test_non_admin_view_hides_sensitive_configuration(self):
        profile = self.create(name="Cloud", targetType="personal_cloud", deployDir="/opt/demo", targetRef="srv_1",
                              database={"mode": "external", "engines": ["mysql"], "host": "db.internal.example", "name": "demo"})
        dp.set_env_var(self.db, PROJECT, self.live, profile["id"], "API_URL", "https://x", False)
        view = dp.get_profile(self.db, PROJECT, self.live, profile["id"], False)
        self.assertEqual(view["envVars"], [])
        self.assertEqual((view["deployDir"], view["targetRef"]), ("", ""))
        self.assertEqual((view["database"]["host"], view["database"]["name"]), ("", ""))
        self.assertEqual(view["database"]["engines"], ["mysql"])

    def test_cleanup_project_removes_everything(self):
        profile = self.create()
        dp.set_env_var(self.db, PROJECT, self.live, profile["id"], "A_B", "v", False)
        dp.cleanup_project(self.db, PROJECT["id"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM deployment_profiles").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM deployment_profile_env").fetchone()[0], 0)

    def test_initialize_is_idempotent(self):
        self.create()
        dp.initialize(lambda: FakeConnection(self.db))
        self.assertEqual(len(dp.list_profiles(self.db, PROJECT, self.live, True)["profiles"]), 2)


if __name__ == "__main__":
    unittest.main()
