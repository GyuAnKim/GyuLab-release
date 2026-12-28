"""Unit tests for the public project showcase."""
import json
import sqlite3
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _name in ("fcntl", "pwd"):  # POSIX-only modules imported by sibling app modules
    sys.modules.setdefault(_name, types.ModuleType(_name))

from app import core, showcase  # noqa: E402


class FakeConnection:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        return False


def make_project(pid, name, port=8101, created_at="2026-01-01T00:00:00Z"):
    return {"id": pid, "name": name, "port": port, "path": f"/srv/projects/{name}", "created_at": created_at}


class ShowcaseTests(unittest.TestCase):
    def setUp(self):
        self._tmp_thumbs = tempfile.TemporaryDirectory()
        self._orig_thumb_dir = showcase.THUMBNAIL_DIR
        showcase.THUMBNAIL_DIR = Path(self._tmp_thumbs.name)
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE public_shares(
            project_id TEXT PRIMARY KEY,
            project_name TEXT NOT NULL,
            origin_port INTEGER NOT NULL,
            project_created TEXT NOT NULL,
            provider TEXT NOT NULL,
            hostname TEXT NOT NULL,
            public_port INTEGER NOT NULL,
            gateway_port INTEGER NOT NULL,
            duration TEXT NOT NULL,
            enabled_at REAL NOT NULL,
            expires_at REAL,
            access_mode TEXT NOT NULL DEFAULT 'public'
        );
        CREATE TABLE git_configs(
            project_id TEXT PRIMARY KEY,
            repo_url TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE project_metadata(
            project_id TEXT PRIMARY KEY,
            data TEXT NOT NULL
        );
        """)
        showcase.initialize(lambda: FakeConnection(self.db))

    def tearDown(self):
        self.db.close()
        showcase.THUMBNAIL_DIR = self._orig_thumb_dir
        self._tmp_thumbs.cleanup()

    def add_share(self, project, access_mode="public", expires_at=None, hostname=None, public_port=443):
        host = hostname or f"{project['name']}.example.org"
        self.db.execute(
            """INSERT OR REPLACE INTO public_shares(
                   project_id, project_name, origin_port, project_created, provider,
                   hostname, public_port, gateway_port, duration, enabled_at, expires_at, access_mode
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                str(project["id"]),
                project["name"],
                project["port"],
                project["created_at"],
                "cloudflare-tunnel",
                host,
                public_port,
                18787,
                "always" if expires_at is None else "24h",
                time.time() - 60,
                expires_at,
                access_mode,
            ),
        )

    def test_host_and_route_allowlist(self):
        with patch.object(showcase, "HOST", "showcase.example.org"):
            self.assertTrue(showcase.is_host("showcase.example.org"))
            self.assertFalse(showcase.is_host("dev.example.org"))
        with patch.object(showcase, "HOST", ""):
            self.assertFalse(showcase.is_host("showcase.example.org"))
        self.assertTrue(showcase.permits("GET", "/api/showcase/projects"))
        self.assertTrue(showcase.permits("GET", "/api/showcase/projects/demo-app/thumbnail"))
        self.assertTrue(showcase.permits("POST", "/api/showcase/projects/demo-app/visit"))
        self.assertTrue(showcase.permits("POST", "/api/showcase/projects/demo-app/like"))
        self.assertFalse(showcase.permits("GET", "/api/v1/projects"))
        self.assertFalse(showcase.permits("POST", "/api/v1/auth/login"))
        self.assertFalse(showcase.permits("DELETE", "/api/showcase/projects/demo-app/like"))
        self.assertFalse(showcase.permits("POST", "/api/showcase/projects/../etc/visit"))

    def test_double_opt_in_blocks_private_invite_only_and_unlisted_projects(self):
        p_public_listed = make_project(1, "weather-app", 8101)
        p_public_unlisted = make_project(2, "internal-api", 8102)
        p_invite_only = make_project(3, "prof-review", 8103)
        p_private = make_project(4, "secret-lab", 8104)
        p_expired = make_project(5, "old-demo", 8105)
        p_external = make_project(6, "school-app", 8106)
        projects = [p_public_listed, p_public_unlisted, p_invite_only, p_private, p_expired, p_external]

        self.add_share(p_public_listed, access_mode="public")
        self.add_share(p_public_unlisted, access_mode="public")
        self.add_share(p_invite_only, access_mode="invite_only")
        self.add_share(p_expired, access_mode="public", expires_at=time.time() - 5)

        showcase.update_project_config(self.db, "admin@gyulab", p_public_listed, {
            "enabled": True,
            "displayTitle": "Weather Radar",
            "tagline": "Live weather visualizer",
            "category": "Web App",
            "tags": ["React", "FastAPI", "react"],
            "featured": True,
        })
        # Public but NOT opted in
        showcase.update_project_config(self.db, "admin@gyulab", p_public_unlisted, {"enabled": False})
        # Opted in, but Invite-Only -> MUST NOT appear
        cfg_invite = showcase.update_project_config(self.db, "admin@gyulab", p_invite_only, {"enabled": True})
        self.assertFalse(cfg_invite["eligible"])
        self.assertIn("Invite-Only", cfg_invite["eligibilityReason"])
        # Opted in, but Private -> MUST NOT appear
        cfg_private = showcase.update_project_config(self.db, "admin@gyulab", p_private, {"enabled": True})
        self.assertFalse(cfg_private["eligible"])
        # Opted in, but expired share -> MUST NOT appear
        showcase.update_project_config(self.db, "admin@gyulab", p_expired, {"enabled": True})
        # Private locally, but explicit external public URL -> SHOULD appear
        cfg_ext = showcase.update_project_config(self.db, "admin@gyulab", p_external, {
            "enabled": True,
            "displayTitle": "School Portal",
            "category": "Tools",
            "externalUrl": "https://school.example.org/demo",
        })
        self.assertTrue(cfg_ext["eligible"])

        containers = [{"name": "gyulab-weather-app-app-1", "state": "running"}]
        catalog = showcase.public_catalog(self.db, projects, containers=containers)
        slugs = [item["slug"] for item in catalog["projects"]]
        self.assertEqual(slugs, ["weather-app", "school-app"])
        self.assertEqual(catalog["stats"]["totalProjects"], 2)
        self.assertEqual(catalog["stats"]["liveProjects"], 2)

        first = catalog["projects"][0]
        self.assertEqual(first["title"], "Weather Radar")
        self.assertEqual(first["tags"], ["React", "FastAPI"])  # deduplicated case-insensitively
        self.assertEqual(first["liveUrl"], "https://weather-app.example.org")
        self.assertEqual(first["repoUrl"], "")  # showRepo defaults to False
        # Strict allowlist check: no internal fields leaked
        for forbidden in ("port", "origin_port", "containerName", "path", "project_id", "updatedBy"):
            self.assertNotIn(forbidden, first)

    def test_repo_url_only_exposed_when_show_repo_enabled(self):
        proj = make_project(10, "algo-viz", 8110)
        self.add_share(proj, access_mode="public")
        self.db.execute("INSERT INTO git_configs(project_id, repo_url) VALUES (?,?)", ("10", "https://github.com/example-org/algo-viz"))

        showcase.update_project_config(self.db, "admin@gyulab", proj, {"enabled": True, "showRepo": False})
        cat = showcase.public_catalog(self.db, [proj], containers=[{"name": "gyulab-algo-viz-app-1", "state": "running"}])
        self.assertEqual(cat["projects"][0]["repoUrl"], "")

        showcase.update_project_config(self.db, "admin@gyulab", proj, {"showRepo": True})
        cat2 = showcase.public_catalog(self.db, [proj], containers=[{"name": "gyulab-algo-viz-app-1", "state": "running"}])
        self.assertEqual(cat2["projects"][0]["repoUrl"], "https://github.com/example-org/algo-viz")

        # Docs / extra link is also strictly opt-in via showDocs
        showcase.update_project_config(self.db, "admin@gyulab", proj, {
            "showDocs": False,
            "docsLabel": "Notion Doc",
            "docsUrl": "https://notion.so/example-org/algo-viz",
        })
        cat3 = showcase.public_catalog(self.db, [proj], containers=[{"name": "gyulab-algo-viz-app-1", "state": "running"}])
        self.assertEqual(cat3["projects"][0]["docsUrl"], "")
        self.assertEqual(cat3["projects"][0]["docsLabel"], "")

        showcase.update_project_config(self.db, "admin@gyulab", proj, {"showDocs": True})
        cat4 = showcase.public_catalog(self.db, [proj], containers=[{"name": "gyulab-algo-viz-app-1", "state": "running"}])
        self.assertEqual(cat4["projects"][0]["docsUrl"], "https://notion.so/example-org/algo-viz")
        self.assertEqual(cat4["projects"][0]["docsLabel"], "Notion Doc")

    def test_validation_rejects_bad_urls_categories_and_unknown_fields(self):
        proj = make_project(11, "validator", 8111)
        for bad in (
            {"unknownField": 1},
            {"category": "NotACategory"},
            {"accentColor": "neon-pink"},
            {"externalUrl": "http://insecure.example.com"},
            {"externalUrl": "https://admin.gyulab.internal"},
            {"externalUrl": "https://127.0.0.1/test"},
            {"externalUrl": "https://10.0.0.5/app"},
            {"repoUrl": "https://user:pass@github.com/a/b"},
            {"tags": ["a"] * 9},
            {"tags": ["bad<script>"]},
            {"enabled": "yes"},
        ):
            with self.assertRaises(core.CoreError) as ctx:
                showcase.update_project_config(self.db, "admin@gyulab", proj, bad)
            self.assertEqual(ctx.exception.status, 422, f"Expected 422 for {bad}")

    def test_visits_and_likes_deduplicate_and_hide_private_slugs(self):
        pub = make_project(20, "live-game", 8120)
        priv = make_project(21, "hidden-app", 8121)
        self.add_share(pub, access_mode="public")
        showcase.update_project_config(self.db, "admin@gyulab", pub, {"enabled": True})
        showcase.update_project_config(self.db, "admin@gyulab", priv, {"enabled": True})
        projects = [pub, priv]
        containers = [{"name": "gyulab-live-game-app-1", "state": "running"}]

        # Private slug returns 404 (no existence leak)
        with self.assertRaises(core.CoreError) as ctx:
            showcase.record_visit(self.db, "hidden-app", "203.0.113.10", "Mozilla/5.0", projects, containers)
        self.assertEqual(ctx.exception.status, 404)

        now = 1_800_000_000.0
        v1 = showcase.record_visit(self.db, "live-game", "203.0.113.10", "Mozilla/5.0", projects, containers, now=now)
        v2 = showcase.record_visit(self.db, "live-game", "203.0.113.10", "Mozilla/5.0", projects, containers, now=now + 60)
        v3 = showcase.record_visit(self.db, "live-game", "203.0.113.10", "Mozilla/5.0", projects, containers, now=now + 601)
        self.assertEqual((v1["visits"], v1["counted"]), (1, True))
        self.assertEqual((v2["visits"], v2["counted"]), (1, False))
        self.assertEqual((v3["visits"], v3["counted"]), (2, True))

        l1 = showcase.record_like(self.db, "live-game", "203.0.113.10", "Mozilla/5.0", projects, containers, now=now)
        l2 = showcase.record_like(self.db, "live-game", "203.0.113.10", "Mozilla/5.0", projects, containers, now=now + 300)
        l3 = showcase.record_like(self.db, "live-game", "203.0.113.99", "Mozilla/5.0", projects, containers, now=now + 300)
        self.assertEqual((l1["likes"], l1["alreadyLiked"]), (1, False))
        self.assertEqual((l2["likes"], l2["alreadyLiked"]), (1, True))
        self.assertEqual((l3["likes"], l3["alreadyLiked"]), (2, False))

        # Cleanup removes showcase row and events
        showcase.cleanup_project(self.db, pub["id"])
        cat = showcase.public_catalog(self.db, projects, containers=containers)
        self.assertEqual(cat["projects"], [])

    def test_thumbnail_upload_public_gating_and_delete(self):
        proj = make_project(30, "thumb-demo", 8130)
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        webp_bytes = b"RIFF\x20\x00\x00\x00WEBP" + b"\x00" * 16

        # Invalid binary rejected
        with self.assertRaises(core.CoreError) as ctx:
            showcase.save_thumbnail(self.db, "admin@gyulab", proj, b"not an image at all")
        self.assertEqual(ctx.exception.status, 422)

        # Save PNG while project is still private: admin can read it, public gets 404
        cfg = showcase.save_thumbnail(self.db, "admin@gyulab", proj, png_bytes)
        self.assertTrue(cfg["hasThumbnail"])
        self.assertIn("/api/v1/projects/thumb-demo/showcase/thumbnail?v=", cfg["adminThumbnailUrl"])
        self.assertEqual(cfg["publicThumbnailUrl"], "")
        raw, mime = showcase.read_admin_thumbnail(self.db, proj)
        self.assertEqual((raw, mime), (png_bytes, "image/png"))
        with self.assertRaises(core.CoreError) as ctx:
            showcase.read_public_thumbnail(self.db, "thumb-demo", [proj])
        self.assertEqual(ctx.exception.status, 404)

        # Enable public share + showcase opt-in -> public thumbnail becomes accessible
        self.add_share(proj, access_mode="public")
        showcase.update_project_config(self.db, "admin@gyulab", proj, {"enabled": True})
        raw_pub, mime_pub = showcase.read_public_thumbnail(
            self.db, "thumb-demo", [proj], containers=[{"name": "gyulab-thumb-demo-app-1", "state": "running"}]
        )
        self.assertEqual((raw_pub, mime_pub), (png_bytes, "image/png"))
        cat = showcase.public_catalog(self.db, [proj], containers=[{"name": "gyulab-thumb-demo-app-1", "state": "running"}])
        self.assertIn("/api/showcase/projects/thumb-demo/thumbnail?v=", cat["projects"][0]["thumbnailUrl"])

        # Replacing with WebP replaces previous PNG file cleanly
        cfg2 = showcase.save_thumbnail(self.db, "admin@gyulab", proj, webp_bytes)
        self.assertNotEqual(cfg["thumbnailVersion"], cfg2["thumbnailVersion"])
        raw2, mime2 = showcase.read_public_thumbnail(
            self.db, "thumb-demo", [proj], containers=[{"name": "gyulab-thumb-demo-app-1", "state": "running"}]
        )
        self.assertEqual((raw2, mime2), (webp_bytes, "image/webp"))

        # Delete removes thumbnail cleanly
        cfg3 = showcase.delete_thumbnail(self.db, "admin@gyulab", proj)
        self.assertFalse(cfg3["hasThumbnail"])
        with self.assertRaises(core.CoreError) as ctx:
            showcase.read_public_thumbnail(self.db, "thumb-demo", [proj])
        self.assertEqual(ctx.exception.status, 404)

    def test_site_settings_update_and_catalog_reflection(self):
        defaults = showcase.get_site_settings(self.db)
        self.assertEqual(defaults["title"], "GyuLab Showcase")
        self.assertEqual(defaults["homeUrl"], "")

        updated = showcase.update_site_settings(self.db, "admin@gyulab", {
            "title": "GyuLab Works",
            "heroHeadline": "Shipped from home. Live everywhere.",
            "subtitle": "Selected public apps and prototypes.",
            "homeLabel": "example.org",
            "homeUrl": "https://example.org",
        })
        self.assertEqual(updated["title"], "GyuLab Works")
        cat = showcase.public_catalog(self.db, [])
        self.assertEqual(cat["site"]["title"], "GyuLab Works")
        self.assertEqual(cat["site"]["heroHeadline"], "Shipped from home. Live everywhere.")

        with self.assertRaises(core.CoreError) as ctx:
            showcase.update_site_settings(self.db, "admin@gyulab", {"homeUrl": "http://localhost:3000"})
        self.assertEqual(ctx.exception.status, 422)


if __name__ == "__main__":
    unittest.main()
