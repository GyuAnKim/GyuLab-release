"""Public project showcase with strict double opt-in, thumbnails, and site settings."""
import hashlib
import ipaddress
import json
import os
import re
import secrets
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from . import core, platform_config

HOST = platform_config.SHOWCASE_HOST
ORIGIN = "https://" + HOST if HOST else ""
THUMBNAIL_DIR = Path(os.environ.get("GYULAB_SHOWCASE_THUMBNAIL_DIR", "/var/lib/gyulab/management/showcase-thumbnails"))
MAX_THUMBNAIL_BYTES = 3 * 1024 * 1024  # 3 MiB
EXT_TO_MIME = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}

CATEGORIES = ("Web App", "AI / ML", "Tools", "Game", "Experiment", "Other")
ACCENT_COLORS = ("blue", "emerald", "violet", "amber", "rose", "cyan", "indigo", "slate")
ALLOWED_UPDATE_FIELDS = {
    "enabled",
    "displayTitle",
    "tagline",
    "description",
    "category",
    "tags",
    "showRepo",
    "repoUrl",
    "showDocs",
    "docsLabel",
    "docsUrl",
    "externalUrl",
    "featured",
    "accentColor",
}
ALLOWED_SITE_FIELDS = {"title", "heroHeadline", "subtitle", "homeLabel", "homeUrl"}

DEFAULT_SITE = {
    "title": "GyuLab Showcase",
    "heroHeadline": "Built in the lab. Live on the web.",
    "subtitle": "Live web apps, experiments, and tools built and hosted on GyuLab.",
    "homeLabel": "",
    "homeUrl": "",
}

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
ACTION_PATH_RE = re.compile(r"^/api/showcase/projects/[a-z][a-z0-9-]{0,39}/(?:visit|like)$")
THUMBNAIL_PATH_RE = re.compile(r"^/api/showcase/projects/[a-z][a-z0-9-]{0,39}/thumbnail$")
TAG_RE = re.compile(r"^[A-Za-z0-9._+#/\- ]{1,28}$")
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")

VISIT_COOLDOWN_SECONDS = 600
LIKE_COOLDOWN_SECONDS = 86400
EVENT_RETENTION_SECONDS = 7 * 86400

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, list[float]] = {}


def is_host(hostname):
    return bool(HOST and (hostname or "").strip().lower() == HOST)


def permits(method, path):
    if method in ("GET", "HEAD"):
        return path == "/api/showcase/projects" or bool(THUMBNAIL_PATH_RE.fullmatch(path))
    if method == "POST":
        return bool(ACTION_PATH_RE.fullmatch(path))
    return False


def rate_limit(key, limit=30, window=60):
    now = time.monotonic()
    with _RATE_LOCK:
        bucket = [t for t in _RATE_BUCKETS.get(key, ()) if now - t < window]
        if len(bucket) >= limit:
            _RATE_BUCKETS[key] = bucket
            return False
        bucket.append(now)
        _RATE_BUCKETS[key] = bucket
        if len(_RATE_BUCKETS) > 4096:
            stale = [k for k, vals in _RATE_BUCKETS.items() if not vals or now - vals[-1] >= window]
            for k in stale:
                _RATE_BUCKETS.pop(k, None)
        return True


def _utc_iso(ts):
    if not ts:
        return None
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat()


def initialize(connection_fn):
    with connection_fn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS project_showcase(
            project_id TEXT PRIMARY KEY,
            project_name TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 0,
            display_title TEXT NOT NULL DEFAULT '',
            tagline TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT 'Web App',
            tags_json TEXT NOT NULL DEFAULT '[]',
            show_repo INTEGER NOT NULL DEFAULT 0,
            repo_url TEXT NOT NULL DEFAULT '',
            show_docs INTEGER NOT NULL DEFAULT 0,
            docs_label TEXT NOT NULL DEFAULT 'Docs',
            docs_url TEXT NOT NULL DEFAULT '',
            external_url TEXT NOT NULL DEFAULT '',
            featured INTEGER NOT NULL DEFAULT 0,
            accent_color TEXT NOT NULL DEFAULT 'blue',
            thumbnail_ext TEXT NOT NULL DEFAULT '',
            thumbnail_version TEXT NOT NULL DEFAULT '',
            visit_count INTEGER NOT NULL DEFAULT 0,
            like_count INTEGER NOT NULL DEFAULT 0,
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS showcase_events(
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            actor_hash TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_showcase_events_lookup
            ON showcase_events(project_id, kind, actor_hash, created_at DESC);
        CREATE TABLE IF NOT EXISTS showcase_site_settings(
            id INTEGER PRIMARY KEY CHECK(id=1),
            title TEXT NOT NULL DEFAULT 'GyuLab Showcase',
            hero_headline TEXT NOT NULL DEFAULT 'Built in the lab. Live on the web.',
            subtitle TEXT NOT NULL DEFAULT 'Live web apps, experiments, and tools built and hosted on GyuLab.',
            home_label TEXT NOT NULL DEFAULT '',
            home_url TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL DEFAULT 0
        );
        """)
        cols = {r[1] for r in db.execute("PRAGMA table_info(project_showcase)")}
        if "thumbnail_ext" not in cols:
            db.execute("ALTER TABLE project_showcase ADD COLUMN thumbnail_ext TEXT NOT NULL DEFAULT ''")
        if "thumbnail_version" not in cols:
            db.execute("ALTER TABLE project_showcase ADD COLUMN thumbnail_version TEXT NOT NULL DEFAULT ''")
        if "show_docs" not in cols:
            db.execute("ALTER TABLE project_showcase ADD COLUMN show_docs INTEGER NOT NULL DEFAULT 0")
        if "docs_label" not in cols:
            db.execute("ALTER TABLE project_showcase ADD COLUMN docs_label TEXT NOT NULL DEFAULT 'Docs'")
        if "docs_url" not in cols:
            db.execute("ALTER TABLE project_showcase ADD COLUMN docs_url TEXT NOT NULL DEFAULT ''")


def _clean_text(value, label, limit, allow_newlines=False):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise core.CoreError(f"Invalid {label}", 422)
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > limit:
        raise core.CoreError(f"{label} must be {limit} characters or fewer", 422)
    for ch in text:
        code = ord(ch)
        if allow_newlines and ch == "\n":
            continue
        if code < 32 or code == 127:
            raise core.CoreError(f"Invalid characters in {label}", 422)
    return text


def _clean_tags(raw):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise core.CoreError("Tags must be a list", 422)
    if len(raw) > 8:
        raise core.CoreError("Specify at most 8 tags", 422)
    result = []
    seen = set()
    for item in raw:
        if not isinstance(item, str):
            raise core.CoreError("Each tag must be a string", 422)
        cleaned = re.sub(r"\s+", " ", item.strip())
        if not cleaned:
            continue
        if not TAG_RE.fullmatch(cleaned):
            raise core.CoreError(f"Invalid tag '{cleaned}'", 422)
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def _is_private_or_internal_host(hostname):
    host = (hostname or "").strip().lower().rstrip(".")
    if not host or host == "localhost" or host.endswith((".internal", ".local", ".localhost", ".lan", ".home")):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        )
    except ValueError:
        return not DOMAIN_RE.fullmatch(host)


def _clean_https_url(value, label, disallow_internal=True):
    raw = _clean_text(value, label, 240, allow_newlines=False)
    if not raw:
        return ""
    if any(c.isspace() for c in raw):
        raise core.CoreError(f"{label} cannot contain spaces", 422)
    parsed = urlparse(raw)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise core.CoreError(f"{label} must be a valid https:// URL", 422)
    hostname = (parsed.hostname or "").lower()
    if disallow_internal and _is_private_or_internal_host(hostname):
        raise core.CoreError(f"{label} must point to a public domain", 422)
    if not disallow_internal and not DOMAIN_RE.fullmatch(hostname):
        raise core.CoreError(f"{label} must point to a valid domain", 422)
    return raw


def detect_image_type(data: bytes):
    if not isinstance(data, (bytes, bytearray)) or len(data) < 12:
        raise core.CoreError("Image file is empty or corrupted", 422)
    if len(data) > MAX_THUMBNAIL_BYTES:
        raise core.CoreError("Thumbnail image must be 3 MB or smaller", 413)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    raise core.CoreError("Unsupported image format. Upload a PNG, JPEG, or WebP image.", 422)


def _safe_pid_token(project_id):
    pid = str(project_id).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", pid):
        raise core.CoreError("Invalid project identifier", 422)
    return pid


def _thumbnail_path(project_id, ext):
    if ext not in EXT_TO_MIME:
        return None
    pid = _safe_pid_token(project_id)
    return THUMBNAIL_DIR / f"{pid}.{ext}"


def _remove_thumbnail_files(project_id):
    pid = _safe_pid_token(project_id)
    if not THUMBNAIL_DIR.is_dir():
        return
    for ext in EXT_TO_MIME:
        path = THUMBNAIL_DIR / f"{pid}.{ext}"
        if path.exists() or path.is_symlink():
            try:
                path.unlink()
            except OSError:
                pass


def _share_base_url(share_row):
    port = "" if int(share_row["public_port"]) == 443 else f":{share_row['public_port']}"
    return f"https://{share_row['hostname']}{port}"


def _active_share_matches_project(share_row, project, now=None):
    if not share_row:
        return False
    now = time.time() if now is None else now
    expires_at = share_row["expires_at"]
    if expires_at is not None and float(expires_at) <= now:
        return False
    return (
        str(share_row["project_id"]) == str(project["id"])
        and str(share_row["project_name"]) == str(project["name"])
        and str(share_row["project_created"]) == str(project["created_at"])
        and int(share_row["origin_port"]) == int(project["port"])
    )


def _share_access_mode(share_row):
    if not share_row:
        return "private"
    keys = share_row.keys() if hasattr(share_row, "keys") else share_row
    mode = share_row["access_mode"] if "access_mode" in keys else "public"
    return mode if mode in ("public", "invite_only") else "public"


def _resolve_publication(showcase_row, project, share_row, now=None):
    """Determine whether a project is eligible to appear on the configured showcase.

    Requires double opt-in:
      1) showcase_row.enabled == 1
      2) Active Open Public share (NOT private, NOT invite_only) OR explicit public external_url.
    """
    enabled = bool(showcase_row and showcase_row["enabled"])
    external_url = (showcase_row["external_url"] if showcase_row else "") or ""
    share_valid = _active_share_matches_project(share_row, project, now=now)
    access_mode = _share_access_mode(share_row) if share_valid else "private"

    live_url = ""
    source = ""
    if share_valid and access_mode == "public":
        live_url = _share_base_url(share_row)
        source = "gyulab"
    elif external_url:
        live_url = external_url
        source = "external"

    eligible = bool(enabled and live_url)
    if eligible:
        reason = ""
    elif not enabled:
        reason = "Showcase listing is turned off for this project."
    elif share_valid and access_mode == "invite_only":
        reason = f"Invite-Only projects are never listed on {HOST or 'the showcase'}. Switch to Open Public Share or set an External URL."
    else:
        reason = f"Project is currently Private. Enable Open Public Share or set an External URL to publish it on {HOST or 'the showcase'}."

    return {
        "eligible": eligible,
        "reason": reason,
        "liveUrl": live_url,
        "source": source,
        "accessMode": access_mode,
    }


def _parse_tags_json(raw):
    try:
        parsed = json.loads(raw or "[]")
        return [str(x) for x in parsed if isinstance(x, str)]
    except (ValueError, TypeError):
        return []


def _row_thumb_fields(row):
    if not row:
        return "", ""
    keys = row.keys() if hasattr(row, "keys") else row
    ext = row["thumbnail_ext"] if "thumbnail_ext" in keys else ""
    ver = row["thumbnail_version"] if "thumbnail_version" in keys else ""
    if ext not in EXT_TO_MIME:
        return "", ""
    return ext, ver or "1"


def get_site_settings(db):
    row = db.execute("SELECT * FROM showcase_site_settings WHERE id=1").fetchone()
    if not row:
        return {
            "host": HOST,
            "url": ORIGIN,
            "title": DEFAULT_SITE["title"],
            "heroHeadline": DEFAULT_SITE["heroHeadline"],
            "subtitle": DEFAULT_SITE["subtitle"],
            "homeLabel": DEFAULT_SITE["homeLabel"],
            "homeUrl": DEFAULT_SITE["homeUrl"],
            "updatedBy": "",
            "updatedAt": None,
        }
    return {
        "host": HOST,
        "url": ORIGIN,
        "title": row["title"] or DEFAULT_SITE["title"],
        "heroHeadline": row["hero_headline"] or DEFAULT_SITE["heroHeadline"],
        "subtitle": row["subtitle"] if row["subtitle"] is not None else DEFAULT_SITE["subtitle"],
        "homeLabel": row["home_label"] or "",
        "homeUrl": row["home_url"] or "",
        "updatedBy": row["updated_by"] or "",
        "updatedAt": _utc_iso(row["updated_at"]),
    }


def update_site_settings(db, actor_email, params):
    if not isinstance(params, dict):
        raise core.CoreError("Invalid showcase site settings payload", 422)
    unknown = set(params) - ALLOWED_SITE_FIELDS
    if unknown:
        raise core.CoreError(f"Unsupported site setting field(s): {', '.join(sorted(unknown))}", 422)

    current = get_site_settings(db)
    title = _clean_text(params.get("title", current["title"]), "Site title", 60)
    if not title:
        raise core.CoreError("Site title is required", 422)
    hero_headline = _clean_text(params.get("heroHeadline", current["heroHeadline"]), "Hero headline", 100)
    if not hero_headline:
        raise core.CoreError("Hero headline is required", 422)
    subtitle = _clean_text(params.get("subtitle", current["subtitle"]), "Subtitle", 220)
    home_label = _clean_text(params.get("homeLabel", current["homeLabel"]), "Home link label", 40)
    home_url = _clean_https_url(params.get("homeUrl", current["homeUrl"]), "Home link URL", disallow_internal=True)

    now = time.time()
    db.execute(
        """INSERT OR REPLACE INTO showcase_site_settings(
               id, title, hero_headline, subtitle, home_label, home_url, updated_by, updated_at
           ) VALUES (1,?,?,?,?,?,?,?)""",
        (title, hero_headline, subtitle, home_label, home_url, str(actor_email or "admin"), now),
    )
    return get_site_settings(db)


def get_project_config(db, project, share_row=None, git_row=None, project_meta=None):
    pid = str(project["id"])
    row = db.execute("SELECT * FROM project_showcase WHERE project_id=?", (pid,)).fetchone()
    meta = project_meta or {}
    if share_row is None:
        share_row = db.execute("SELECT * FROM public_shares WHERE project_id=?", (pid,)).fetchone()
    if git_row is None:
        git_row = db.execute("SELECT repo_url FROM git_configs WHERE project_id=?", (pid,)).fetchone()

    pub = _resolve_publication(row, project, share_row)
    detected_repo = (git_row["repo_url"] if git_row and git_row["repo_url"] else "") or meta.get("repoUrl", "")
    thumb_ext, thumb_ver = _row_thumb_fields(row)
    thumb_path = _thumbnail_path(pid, thumb_ext) if thumb_ext else None
    has_thumb = bool(thumb_path and thumb_path.is_file() and not thumb_path.is_symlink())

    return {
        "projectId": pid,
        "projectName": project["name"],
        "configured": row is not None,
        "enabled": bool(row and row["enabled"]),
        "eligible": pub["eligible"],
        "eligibilityReason": pub["reason"],
        "liveUrl": pub["liveUrl"],
        "publicationSource": pub["source"],
        "shareAccessMode": pub["accessMode"],
        "showcaseHost": HOST,
        "showcaseUrl": ORIGIN,
        "displayTitle": (row["display_title"] if row else "") or "",
        "tagline": (row["tagline"] if row else "") or "",
        "description": (row["description"] if row else "") or "",
        "category": (row["category"] if row and row["category"] in CATEGORIES else "Web App"),
        "tags": _parse_tags_json(row["tags_json"]) if row else [],
        "showRepo": bool(row and row["show_repo"]),
        "repoUrl": (row["repo_url"] if row else "") or "",
        "detectedRepoUrl": detected_repo,
        "showDocs": bool(row and "show_docs" in row.keys() and row["show_docs"]),
        "docsLabel": ((row["docs_label"] if row and "docs_label" in row.keys() else "") or "Docs"),
        "docsUrl": ((row["docs_url"] if row and "docs_url" in row.keys() else "") or ""),
        "externalUrl": (row["external_url"] if row else "") or "",
        "featured": bool(row and row["featured"]),
        "accentColor": (row["accent_color"] if row and row["accent_color"] in ACCENT_COLORS else "blue"),
        "hasThumbnail": has_thumb,
        "thumbnailVersion": thumb_ver if has_thumb else "",
        "adminThumbnailUrl": f"/api/v1/projects/{project['name']}/showcase/thumbnail?v={thumb_ver}" if has_thumb else "",
        "publicThumbnailUrl": f"/api/showcase/projects/{project['name']}/thumbnail?v={thumb_ver}" if (has_thumb and pub["eligible"]) else "",
        "visits": int(row["visit_count"]) if row else 0,
        "likes": int(row["like_count"]) if row else 0,
        "updatedBy": (row["updated_by"] if row else "") or "",
        "updatedAt": _utc_iso(row["updated_at"]) if row else None,
        "categories": list(CATEGORIES),
        "accentColors": list(ACCENT_COLORS),
    }


def update_project_config(db, actor_email, project, params, share_row=None, git_row=None, project_meta=None):
    if not isinstance(params, dict):
        raise core.CoreError("Invalid showcase payload", 422)
    unknown = set(params) - ALLOWED_UPDATE_FIELDS
    if unknown:
        raise core.CoreError(f"Unsupported showcase field(s): {', '.join(sorted(unknown))}", 422)

    pid = str(project["id"])
    existing = db.execute("SELECT * FROM project_showcase WHERE project_id=?", (pid,)).fetchone()

    def pick(key, default):
        if key in params:
            return params[key]
        return default

    enabled_raw = pick("enabled", bool(existing["enabled"]) if existing else False)
    if not isinstance(enabled_raw, bool):
        raise core.CoreError("enabled must be a boolean", 422)

    show_repo_raw = pick("showRepo", bool(existing["show_repo"]) if existing else False)
    if not isinstance(show_repo_raw, bool):
        raise core.CoreError("showRepo must be a boolean", 422)

    existing_keys = existing.keys() if existing else ()
    show_docs_raw = pick("showDocs", bool(existing["show_docs"]) if (existing and "show_docs" in existing_keys) else False)
    if not isinstance(show_docs_raw, bool):
        raise core.CoreError("showDocs must be a boolean", 422)

    featured_raw = pick("featured", bool(existing["featured"]) if existing else False)
    if not isinstance(featured_raw, bool):
        raise core.CoreError("featured must be a boolean", 422)

    display_title = _clean_text(
        pick("displayTitle", existing["display_title"] if existing else ""),
        "Display title",
        80,
    )
    tagline = _clean_text(
        pick("tagline", existing["tagline"] if existing else ""),
        "Tagline",
        160,
    )
    description = _clean_text(
        pick("description", existing["description"] if existing else ""),
        "Description",
        1000,
        allow_newlines=True,
    )
    category = pick("category", existing["category"] if existing else "Web App")
    if not isinstance(category, str) or category not in CATEGORIES:
        raise core.CoreError(f"Category must be one of: {', '.join(CATEGORIES)}", 422)

    accent_color = pick("accentColor", existing["accent_color"] if existing else "blue")
    if not isinstance(accent_color, str) or accent_color not in ACCENT_COLORS:
        raise core.CoreError(f"Accent color must be one of: {', '.join(ACCENT_COLORS)}", 422)

    tags = _clean_tags(
        pick("tags", _parse_tags_json(existing["tags_json"]) if existing else []),
    )
    repo_url = _clean_https_url(
        pick("repoUrl", existing["repo_url"] if existing else ""),
        "Repository URL",
        disallow_internal=True,
    )
    docs_label = _clean_text(
        pick("docsLabel", existing["docs_label"] if (existing and "docs_label" in existing_keys) else "Docs"),
        "Docs link label",
        24,
    ) or "Docs"
    docs_url = _clean_https_url(
        pick("docsUrl", existing["docs_url"] if (existing and "docs_url" in existing_keys) else ""),
        "Docs URL",
        disallow_internal=True,
    )
    external_url = _clean_https_url(
        pick("externalUrl", existing["external_url"] if existing else ""),
        "External URL",
        disallow_internal=True,
    )

    now = time.time()
    visit_count = int(existing["visit_count"]) if existing else 0
    like_count = int(existing["like_count"]) if existing else 0
    thumb_ext, thumb_ver = _row_thumb_fields(existing)
    db.execute(
        """INSERT OR REPLACE INTO project_showcase(
               project_id, project_name, enabled, display_title, tagline, description,
               category, tags_json, show_repo, repo_url, show_docs, docs_label, docs_url,
               external_url, featured, accent_color, thumbnail_ext, thumbnail_version,
               visit_count, like_count, updated_by, updated_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            pid,
            project["name"],
            1 if enabled_raw else 0,
            display_title,
            tagline,
            description,
            category,
            json.dumps(tags, ensure_ascii=False),
            1 if show_repo_raw else 0,
            repo_url,
            1 if show_docs_raw else 0,
            docs_label,
            docs_url,
            external_url,
            1 if featured_raw else 0,
            accent_color,
            thumb_ext,
            thumb_ver,
            visit_count,
            like_count,
            str(actor_email or "admin"),
            now,
        ),
    )
    return get_project_config(db, project, share_row=share_row, git_row=git_row, project_meta=project_meta)


def save_thumbnail(db, actor_email, project, raw_bytes, share_row=None, git_row=None, project_meta=None):
    ext, _ = detect_image_type(raw_bytes)
    pid = _safe_pid_token(project["id"])
    THUMBNAIL_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = THUMBNAIL_DIR / f"{pid}.{ext}"

    fd, tmp_path = tempfile.mkstemp(prefix=f".thumb-{pid}-", dir=str(THUMBNAIL_DIR))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o600)
        _remove_thumbnail_files(pid)
        os.replace(tmp_path, target)
    except BaseException:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

    version = secrets.token_hex(6)
    now = time.time()
    existing = db.execute("SELECT * FROM project_showcase WHERE project_id=?", (pid,)).fetchone()
    if existing:
        db.execute(
            """UPDATE project_showcase
               SET thumbnail_ext=?, thumbnail_version=?, updated_by=?, updated_at=?
               WHERE project_id=?""",
            (ext, version, str(actor_email or "admin"), now, pid),
        )
    else:
        db.execute(
            """INSERT INTO project_showcase(
                   project_id, project_name, enabled, display_title, tagline, description,
                   category, tags_json, show_repo, repo_url, external_url, featured,
                   accent_color, thumbnail_ext, thumbnail_version, visit_count, like_count,
                   updated_by, updated_at
               ) VALUES (?,?,0,'','','','Web App','[]',0,'','',0,'blue',?,?,0,0,?,?)""",
            (pid, project["name"], ext, version, str(actor_email or "admin"), now),
        )
    return get_project_config(db, project, share_row=share_row, git_row=git_row, project_meta=project_meta)


def delete_thumbnail(db, actor_email, project, share_row=None, git_row=None, project_meta=None):
    pid = _safe_pid_token(project["id"])
    _remove_thumbnail_files(pid)
    now = time.time()
    db.execute(
        """UPDATE project_showcase
           SET thumbnail_ext='', thumbnail_version='', updated_by=?, updated_at=?
           WHERE project_id=?""",
        (str(actor_email or "admin"), now, pid),
    )
    return get_project_config(db, project, share_row=share_row, git_row=git_row, project_meta=project_meta)


def read_admin_thumbnail(db, project):
    pid = _safe_pid_token(project["id"])
    row = db.execute("SELECT thumbnail_ext FROM project_showcase WHERE project_id=?", (pid,)).fetchone()
    ext = row["thumbnail_ext"] if row else ""
    path = _thumbnail_path(pid, ext)
    if not path or not path.is_file() or path.is_symlink():
        raise core.CoreError("Thumbnail not found", 404)
    return path.read_bytes(), EXT_TO_MIME[ext]


def read_public_thumbnail(db, slug, projects, containers=None, now=None):
    pid, _ = _find_eligible_project_id(db, slug, projects, containers=containers, now=now)
    row = db.execute("SELECT thumbnail_ext FROM project_showcase WHERE project_id=?", (pid,)).fetchone()
    ext = row["thumbnail_ext"] if row else ""
    path = _thumbnail_path(pid, ext)
    if not path or not path.is_file() or path.is_symlink():
        raise core.CoreError("Thumbnail not found", 404)
    return path.read_bytes(), EXT_TO_MIME[ext]


def cleanup_project(db, project_id):
    pid = str(project_id)
    db.execute("DELETE FROM project_showcase WHERE project_id=?", (pid,))
    db.execute("DELETE FROM showcase_events WHERE project_id=?", (pid,))
    try:
        _remove_thumbnail_files(pid)
    except core.CoreError:
        pass


def _eligible_entries(db, projects, containers=None, now=None):
    now = time.time() if now is None else now
    showcase_rows = {
        str(r["project_id"]): r
        for r in db.execute("SELECT * FROM project_showcase WHERE enabled=1").fetchall()
    }
    if not showcase_rows:
        return []

    shares = {
        str(r["project_id"]): r
        for r in db.execute(
            "SELECT * FROM public_shares WHERE expires_at IS NULL OR expires_at>?",
            (now,),
        ).fetchall()
    }
    git_rows = {
        str(r["project_id"]): r["repo_url"]
        for r in db.execute("SELECT project_id, repo_url FROM git_configs").fetchall()
        if r["repo_url"]
    }
    meta_rows = {}
    for r in db.execute("SELECT project_id, data FROM project_metadata").fetchall():
        try:
            meta_rows[str(r["project_id"])] = json.loads(r["data"])
        except (ValueError, TypeError):
            pass

    running_containers = {
        c["name"] for c in (containers or ()) if c.get("state") == "running"
    }

    entries = []
    for project in projects:
        name = str(project["name"])
        if name in core.PROTECTED:
            continue
        pid = str(project["id"])
        srow = showcase_rows.get(pid)
        if not srow:
            continue
        share = shares.get(pid)
        pub = _resolve_publication(srow, project, share, now=now)
        if not pub["eligible"]:
            continue

        meta = meta_rows.get(pid) or {}
        if pub["source"] == "gyulab":
            is_live = (
                f"gyulab-{name}-app-1" in running_containers
                if containers is not None
                else True
            )
        else:
            is_live = True

        effective_repo = ""
        if srow["show_repo"]:
            candidate_repo = srow["repo_url"] or git_rows.get(pid) or meta.get("repoUrl", "")
            try:
                effective_repo = _clean_https_url(candidate_repo, "Repository URL", disallow_internal=True)
            except core.CoreError:
                effective_repo = ""

        srow_keys = srow.keys()
        effective_docs_url = ""
        effective_docs_label = ""
        if "show_docs" in srow_keys and srow["show_docs"]:
            candidate_docs = srow["docs_url"] if "docs_url" in srow_keys else ""
            try:
                effective_docs_url = _clean_https_url(candidate_docs, "Docs URL", disallow_internal=True)
            except core.CoreError:
                effective_docs_url = ""
            if effective_docs_url:
                effective_docs_label = ((srow["docs_label"] if "docs_label" in srow_keys else "") or "Docs").strip() or "Docs"

        thumb_ext, thumb_ver = _row_thumb_fields(srow)
        thumb_path = _thumbnail_path(pid, thumb_ext) if thumb_ext else None
        thumb_url = (
            f"/api/showcase/projects/{name}/thumbnail?v={thumb_ver}"
            if (thumb_path and thumb_path.is_file() and not thumb_path.is_symlink())
            else ""
        )

        live_url = pub["liveUrl"]
        parsed_live = urlparse(live_url)
        entries.append((
            pid,
            {
                "slug": name,
                "title": srow["display_title"] or name,
                "tagline": srow["tagline"] or str(meta.get("description", ""))[:160],
                "description": srow["description"] or "",
                "category": srow["category"] if srow["category"] in CATEGORIES else "Web App",
                "tags": _parse_tags_json(srow["tags_json"]),
                "liveUrl": live_url,
                "displayHost": parsed_live.netloc,
                "repoUrl": effective_repo,
                "docsUrl": effective_docs_url,
                "docsLabel": effective_docs_label,
                "thumbnailUrl": thumb_url,
                "featured": bool(srow["featured"]),
                "accentColor": srow["accent_color"] if srow["accent_color"] in ACCENT_COLORS else "blue",
                "isLive": is_live,
                "source": pub["source"],
                "visits": int(srow["visit_count"]),
                "likes": int(srow["like_count"]),
                "updatedAt": _utc_iso(srow["updated_at"]),
            },
        ))

    entries.sort(
        key=lambda item: (
            not item[1]["featured"],
            not item[1]["isLive"],
            -item[1]["visits"],
            item[1]["title"].lower(),
        )
    )
    return entries


def public_catalog(db, projects, containers=None, now=None):
    entries = _eligible_entries(db, projects, containers=containers, now=now)
    items = [item for _, item in entries]
    site_cfg = get_site_settings(db)
    return {
        "site": {
            "host": site_cfg["host"],
            "title": site_cfg["title"],
            "heroHeadline": site_cfg["heroHeadline"],
            "subtitle": site_cfg["subtitle"],
            "homeLabel": site_cfg["homeLabel"],
            "homeUrl": site_cfg["homeUrl"],
        },
        "stats": {
            "totalProjects": len(items),
            "liveProjects": sum(1 for item in items if item["isLive"]),
            "totalVisits": sum(item["visits"] for item in items),
            "totalLikes": sum(item["likes"] for item in items),
        },
        "categories": list(CATEGORIES),
        "projects": items,
    }


def _actor_hash(client_ip, user_agent):
    raw = f"{(client_ip or 'unknown').strip()}|{(user_agent or '').strip()[:120]}"
    return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:32]


def _find_eligible_project_id(db, slug, projects, containers=None, now=None):
    clean = (slug or "").strip().lower()
    if not SLUG_RE.fullmatch(clean):
        raise core.CoreError("Project not found", 404)
    for pid, item in _eligible_entries(db, projects, containers=containers, now=now):
        if item["slug"] == clean:
            return pid, item
    raise core.CoreError("Project not found", 404)


def _prune_old_events(db, now):
    db.execute("DELETE FROM showcase_events WHERE created_at<?", (now - EVENT_RETENTION_SECONDS,))


def record_visit(db, slug, client_ip, user_agent, projects, containers=None, now=None):
    now = time.time() if now is None else now
    pid, item = _find_eligible_project_id(db, slug, projects, containers=containers, now=now)
    actor = _actor_hash(client_ip, user_agent)
    recent = db.execute(
        """SELECT 1 FROM showcase_events
           WHERE project_id=? AND kind='visit' AND actor_hash=? AND created_at>?
           LIMIT 1""",
        (pid, actor, now - VISIT_COOLDOWN_SECONDS),
    ).fetchone()
    if recent:
        return {"slug": item["slug"], "visits": item["visits"], "counted": False}

    db.execute(
        "INSERT INTO showcase_events(id, project_id, kind, actor_hash, created_at) VALUES (?,?,?,?,?)",
        (secrets.token_hex(12), pid, "visit", actor, now),
    )
    db.execute(
        "UPDATE project_showcase SET visit_count=visit_count+1 WHERE project_id=?",
        (pid,),
    )
    _prune_old_events(db, now)
    updated = db.execute(
        "SELECT visit_count FROM project_showcase WHERE project_id=?",
        (pid,),
    ).fetchone()
    return {"slug": item["slug"], "visits": int(updated["visit_count"]), "counted": True}


def record_like(db, slug, client_ip, user_agent, projects, containers=None, now=None):
    now = time.time() if now is None else now
    pid, item = _find_eligible_project_id(db, slug, projects, containers=containers, now=now)
    actor = _actor_hash(client_ip, user_agent)
    recent = db.execute(
        """SELECT 1 FROM showcase_events
           WHERE project_id=? AND kind='like' AND actor_hash=? AND created_at>?
           LIMIT 1""",
        (pid, actor, now - LIKE_COOLDOWN_SECONDS),
    ).fetchone()
    if recent:
        return {"slug": item["slug"], "likes": item["likes"], "liked": True, "alreadyLiked": True}

    db.execute(
        "INSERT INTO showcase_events(id, project_id, kind, actor_hash, created_at) VALUES (?,?,?,?,?)",
        (secrets.token_hex(12), pid, "like", actor, now),
    )
    db.execute(
        "UPDATE project_showcase SET like_count=like_count+1 WHERE project_id=?",
        (pid,),
    )
    _prune_old_events(db, now)
    updated = db.execute(
        "SELECT like_count FROM project_showcase WHERE project_id=?",
        (pid,),
    ).fetchone()
    return {"slug": item["slug"], "likes": int(updated["like_count"]), "liked": True, "alreadyLiked": False}
