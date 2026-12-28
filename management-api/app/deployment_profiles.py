"""Phase 1 ??Deployment Profiles.

A project can own several deployment profiles (Local Dev, Home Hosting, Cloud, School ...).
Each profile independently describes its deployment target, Git source, runtime, deploy
directory, database wiring, environment variables, domain, access mode and deploy state.

Design rules
------------
* Existing projects get exactly one *default* profile, created lazily and idempotently.
  Its infrastructure fields are a live overlay of the project's current configuration
  (visibility card, Git integration, attached databases), so there is a single source of
  truth and nothing can drift.  Only name/description/environment/env-vars are editable.
* Profiles never store credentials in their database config.  Passwords/tokens belong in
  environment variables flagged ``secret``; secret values are encrypted at rest and never
  returned by the API.
* This module only manages *configuration*.  Deploying to a profile target is implemented
  by later phases (internal environments, External Deployment Engine).
"""
import json
import re
import secrets
import time
from datetime import datetime, timezone

from . import core, platform_config

TARGETS = ("gyulab_private", "gyulab_public", "personal_cloud", "school_server")
ENVIRONMENTS = ("development", "staging", "production", "demo")
ACCESS_MODES = ("private", "invite_only", "public")
DB_MODES = ("none", "isolated", "external")
DB_ENGINES = ("postgres", "mysql", "mongodb")
DEFAULT_DB_PORTS = {"postgres": 5432, "mysql": 3306, "mongodb": 27017}
RUNTIMES_BY_TARGET = {
    "gyulab_private": ("docker",),
    "gyulab_public": ("docker",),
    "personal_cloud": ("docker",),
    "school_server": ("static", "process"),
}
ACCESS_BY_TARGET = {
    "gyulab_private": ("private",),
    "gyulab_public": ("invite_only", "public"),
    "personal_cloud": ACCESS_MODES,
    "school_server": ACCESS_MODES,
}
INTERNAL_TARGETS = ("gyulab_private", "gyulab_public")
INTERNAL_DOMAIN_SUFFIX = "." + platform_config.INTERNAL_DOMAIN
MAX_PROFILES = 10
MAX_ENV_VARS = 100

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,39}$")
REF_RE = re.compile(r"^[A-Za-z0-9_-]{0,64}$")
PROFILE_ID_RE = re.compile(r"^prof_[a-f0-9]{16}$")
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
DB_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,63}$")
ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
ENV_RESERVED_PREFIX = "GYULAB_"
ENV_RESERVED_KEYS = {"PATH", "HOME", "SHELL", "USER", "LD_PRELOAD", "LD_LIBRARY_PATH", "PYTHONPATH", "NODE_OPTIONS"}
REMOTE_DIR_RE = re.compile(r"^/?[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
FORBIDDEN_REMOTE_ROOTS = ("etc", "bin", "sbin", "usr", "boot", "proc", "sys", "dev", "lib", "lib64", "run", "var/lib/docker")

CREATE_FIELDS = {
    "name", "description", "targetType", "targetRef", "environment", "repoUrl", "branch",
    "appPath", "runtime", "deployDir", "database", "domain", "accessMode", "requiresApproval",
}
DEFAULT_EDITABLE = {"name", "description", "environment", "requiresApproval"}
CONFIG_FIELDS = (
    "targetType", "targetRef", "environment", "repoUrl", "branch", "appPath",
    "runtime", "deployDir", "database", "domain", "accessMode",
)


def _fail(message, status=422):
    raise core.CoreError(message, status)


def _iso(ts):
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat() if ts else None


def _git():
    # Imported lazily: git_deploy owns repository URL/branch validation and secret encryption.
    from . import git_deploy
    return git_deploy


def options():
    return {
        "targets": list(TARGETS),
        "environments": list(ENVIRONMENTS),
        "accessModes": list(ACCESS_MODES),
        "databaseModes": list(DB_MODES),
        "databaseEngines": list(DB_ENGINES),
        "runtimesByTarget": {k: list(v) for k, v in RUNTIMES_BY_TARGET.items()},
        "accessByTarget": {k: list(v) for k, v in ACCESS_BY_TARGET.items()},
        "maxProfiles": MAX_PROFILES,
        "maxEnvVars": MAX_ENV_VARS,
    }


def initialize(connection_fn):
    with connection_fn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS deployment_profiles(
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            project_name TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            target_type TEXT NOT NULL,
            target_ref TEXT NOT NULL DEFAULT '',
            environment TEXT NOT NULL,
            repo_url TEXT NOT NULL DEFAULT '',
            branch TEXT NOT NULL DEFAULT 'main',
            app_path TEXT NOT NULL DEFAULT '.',
            runtime TEXT NOT NULL DEFAULT 'docker',
            deploy_dir TEXT NOT NULL DEFAULT '',
            db_config TEXT NOT NULL DEFAULT '{}',
            domain TEXT NOT NULL DEFAULT '',
            access_mode TEXT NOT NULL DEFAULT 'private',
            status TEXT NOT NULL DEFAULT 'not_deployed',
            current_version TEXT NOT NULL DEFAULT '',
            deployed_commit TEXT NOT NULL DEFAULT '',
            deployed_at REAL,
            is_default INTEGER NOT NULL DEFAULT 0,
            requires_approval INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL DEFAULT 'system',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            UNIQUE(project_id, name)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_profiles_one_default ON deployment_profiles(project_id) WHERE is_default=1;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_profiles_domain ON deployment_profiles(domain) WHERE domain<>'' AND is_default=0;
        CREATE TABLE IF NOT EXISTS deployment_profile_env(
            profile_id TEXT NOT NULL,
            key TEXT NOT NULL,
            value_enc TEXT NOT NULL,
            is_secret INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL,
            PRIMARY KEY(profile_id, key)
        );
        -- Phase 2: a GyuLab-hosted profile owns a dedicated sibling project (own container, network and databases).
        CREATE TABLE IF NOT EXISTS profile_environments(
            profile_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            env_project_id TEXT NOT NULL UNIQUE,
            env_project_name TEXT NOT NULL UNIQUE,
            slug TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at REAL NOT NULL,
            UNIQUE(project_id, slug)
        );
        """)
        if "requires_approval" not in {r[1] for r in db.execute("PRAGMA table_info(deployment_profiles)")}:
            db.execute("ALTER TABLE deployment_profiles ADD COLUMN requires_approval INTEGER NOT NULL DEFAULT 0")


# --------------------------------------------------------------------------- live overlay

def live_state(project_view, exposure=None, git_cfg=None):
    """Describe the project's current real configuration (used for the default profile)."""
    cfg = git_cfg or {}
    project_status = project_view.get("status", "stopped")
    status = {"running": "running", "stopped": "stopped", "error": "failed", "deploying": "deploying"}.get(project_status, project_status)
    engines = [d["engine"] for d in project_view.get("databases", []) if d.get("status") != "deleted" and d.get("engine") in DB_ENGINES]
    repo_url = cfg.get("repo_url") or project_view.get("repoUrl") or ""
    return {
        "status": status,
        "targetType": "gyulab_public" if exposure else "gyulab_private",
        "accessMode": exposure["accessMode"] if exposure else "private",
        "publicUrl": exposure.get("publicUrl") if exposure else None,
        "publicProvider": exposure.get("provider") if exposure else None,
        "domain": project_view.get("domain") or "",
        "repoUrl": repo_url,
        "branch": (cfg.get("branch") or project_view.get("gitBranch") or "main") if repo_url else "main",
        "appPath": (cfg.get("app_path") or ".") if repo_url else ".",
        "currentVersion": cfg.get("current_version") or "",
        "deployedCommit": cfg.get("deployed_commit") or "",
        "deployedAt": _iso(cfg.get("deployed_at")),
        "databaseEngines": sorted(dict.fromkeys(engines)),
    }


def _empty_db():
    return {"mode": "none", "engines": [], "host": "", "port": None, "name": ""}


def _load_db(raw):
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        data = {}
    base = _empty_db()
    if isinstance(data, dict):
        base.update({k: data[k] for k in base if k in data})
    return base


def _row_fields(row):
    return {
        "targetType": row["target_type"],
        "targetRef": row["target_ref"],
        "environment": row["environment"],
        "repoUrl": row["repo_url"],
        "branch": row["branch"],
        "appPath": row["app_path"],
        "runtime": row["runtime"],
        "deployDir": row["deploy_dir"],
        "database": _load_db(row["db_config"]),
        "domain": row["domain"],
        "accessMode": row["access_mode"],
        "status": row["status"],
        "currentVersion": row["current_version"],
        "deployedCommit": row["deployed_commit"],
        "deployedAt": _iso(row["deployed_at"]),
    }


def _effective(row, live):
    fields = _row_fields(row)
    if live is not None:  # default profile or provisioned environment: mirror the real project
        engines = live["databaseEngines"]
        fields.update({
            "targetType": live["targetType"],
            "targetRef": "",
            "repoUrl": live["repoUrl"],
            "branch": live["branch"],
            "appPath": live["appPath"],
            "runtime": "docker",
            "deployDir": "",
            "database": {"mode": "isolated" if engines else "none", "engines": engines, "host": "", "port": None, "name": ""},
            "domain": live["domain"],
            "accessMode": live["accessMode"],
            "status": live["status"],
            "currentVersion": live["currentVersion"],
            "deployedCommit": live["deployedCommit"],
            "deployedAt": live["deployedAt"],
        })
    return fields


def _env_rows(db, profile_id):
    return db.execute("SELECT key,value_enc,is_secret,updated_at FROM deployment_profile_env WHERE profile_id=? ORDER BY key", (profile_id,)).fetchall()


def _env_view(rows):
    git = _git()
    return [{
        "key": r["key"],
        "secret": bool(r["is_secret"]),
        "value": None if r["is_secret"] else git.decrypt_secret(r["value_enc"]),
        "updatedAt": _iso(r["updated_at"]),
    } for r in rows]


def link_row(db, profile_id):
    return db.execute("SELECT * FROM profile_environments WHERE profile_id=?", (profile_id,)).fetchone()


def _resolve(row, live, env_lives):
    """Live configuration mirrored by this profile, or None for a not-yet-provisioned blueprint."""
    if row["is_default"]:
        return live
    return (env_lives or {}).get(row["id"])


def _view(db, row, live, is_admin):
    fields = _effective(row, live)
    managed = live is not None
    link = link_row(db, row["id"])
    view = {
        "id": row["id"],
        "projectId": row["project_id"],
        "projectName": row["project_name"],
        "name": row["name"],
        "description": row["description"],
        "isDefault": bool(row["is_default"]),
        "requiresApproval": bool(row["requires_approval"]),
        "runtimeProject": {"id": link["env_project_id"], "name": link["env_project_name"], "slug": link["slug"]} if link else None,
        "provisionable": bool(not row["is_default"] and not link and row["target_type"] in INTERNAL_TARGETS),
        "publicUrl": live.get("publicUrl") if live else None,
        "publicProvider": live.get("publicProvider") if live else None,
        "managedFields": [f for f in CONFIG_FIELDS if f != "environment"] if managed else [],
        **fields,
        "createdBy": row["created_by"],
        "createdAt": _iso(row["created_at"]),
        "updatedAt": _iso(row["updated_at"]),
        "envVars": _env_view(_env_rows(db, row["id"])) if is_admin else [],
    }
    if not is_admin:
        view["targetRef"] = ""
        view["deployDir"] = ""
        view["database"] = {**fields["database"], "host": "", "port": None, "name": ""}
    return view


# --------------------------------------------------------------------------- default profile

def _row(db, project_id, profile_id):
    if not isinstance(profile_id, str) or not PROFILE_ID_RE.fullmatch(profile_id):
        _fail("Invalid profile identifier")
    row = db.execute("SELECT * FROM deployment_profiles WHERE id=? AND project_id=?", (profile_id, str(project_id))).fetchone()
    if not row:
        _fail("Deployment profile not found", 404)
    return row


def ensure_default(db, project, live):
    """Register the project's current configuration as its default profile (idempotent)."""
    row = db.execute("SELECT * FROM deployment_profiles WHERE project_id=? AND is_default=1", (str(project["id"]),)).fetchone()
    if row:
        return row
    now = time.time()
    name = "Home Server"
    taken = {r["name"] for r in db.execute("SELECT name FROM deployment_profiles WHERE project_id=?", (str(project["id"]),))}
    suffix = 2
    while name in taken:
        name = f"Home Server {suffix}"
        suffix += 1
    db.execute(
        """INSERT OR IGNORE INTO deployment_profiles(id,project_id,project_name,name,description,target_type,environment,runtime,db_config,
           domain,access_mode,is_default,requires_approval,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,1,1,'system',?,?)""",
        ("prof_" + secrets.token_hex(8), str(project["id"]), project["name"], name,
         "Current GyuLab hosting configuration (migrated automatically).", live["targetType"], "production", "docker",
         json.dumps(_empty_db()), live["domain"], live["accessMode"], now, now),
    )
    return db.execute("SELECT * FROM deployment_profiles WHERE project_id=? AND is_default=1", (str(project["id"]),)).fetchone()


# --------------------------------------------------------------------------- validation

def _text(value, label, limit, allow_empty=True):
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 or ord(c) == 127 for c in value):
        _fail(f"Invalid {label}")
    value = value.strip()
    if not value and not allow_empty:
        _fail(f"{label[0].upper() + label[1:]} is required")
    return value


def _clean_database(value, target):
    if not isinstance(value, dict) or set(value) - {"mode", "engines", "host", "port", "name"}:
        _fail("Invalid database configuration")
    mode = value.get("mode", "none")
    if mode not in DB_MODES:
        _fail("Unsupported database mode")
    engines = value.get("engines", [])
    if not isinstance(engines, list) or any(e not in DB_ENGINES for e in engines) or len(set(engines)) != len(engines):
        _fail("Unsupported database engine")
    config = _empty_db()
    config["mode"] = mode
    if mode == "none":
        return config
    if mode == "isolated":
        if target == "school_server":
            _fail("School servers cannot host isolated database containers; use an external database")
        if not engines:
            _fail("Select at least one database engine")
        if any(value.get(k) not in (None, "") for k in ("host", "port", "name")):
            _fail("Isolated databases are provisioned automatically; host/port/name must be empty")
        config["engines"] = sorted(engines, key=DB_ENGINES.index)
        return config
    if len(engines) != 1:
        _fail("External database mode requires exactly one database engine")
    host = _text(value.get("host"), "database host", 253, allow_empty=False)
    if not HOST_RE.fullmatch(host):
        _fail("Invalid database host")
    port = value.get("port")
    if port in (None, ""):
        port = DEFAULT_DB_PORTS[engines[0]]
    if type(port) is not int or not 1 <= port <= 65535:
        _fail("Invalid database port")
    name = _text(value.get("name"), "database name", 63, allow_empty=False)
    if not DB_NAME_RE.fullmatch(name):
        _fail("Invalid database name")
    config.update({"engines": engines, "host": host, "port": port, "name": name})
    return config


def _clean_deploy_dir(value, target):
    value = _text(value, "deploy directory", 200)
    if target in INTERNAL_TARGETS:
        if value:
            _fail("GyuLab-hosted profiles manage their own deploy directory")
        return ""
    if not value:
        _fail("Deploy directory is required for external targets")
    value = value.rstrip("/") if value != "/" else value
    if not REMOTE_DIR_RE.fullmatch(value) or any(part in ("..", ".") for part in value.split("/")):
        _fail("Deploy directory must be a safe path without '..' or special characters")
    stripped = value.lstrip("/")
    if value.startswith("/") and any(stripped == root or stripped.startswith(root + "/") for root in FORBIDDEN_REMOTE_ROOTS):
        _fail("Deploy directory points to a protected system location")
    return value


def _normalize(fields, project_name, db, reserved_domains, exclude_id=None):
    target = fields["targetType"]
    if target not in TARGETS:
        _fail("Unsupported deployment target")
    if fields["environment"] not in ENVIRONMENTS:
        _fail("Unsupported environment")
    out = {"targetType": target, "environment": fields["environment"]}

    ref = _text(fields["targetRef"], "server reference", 64)
    if not REF_RE.fullmatch(ref):
        _fail("Invalid server reference")
    if ref and target in INTERNAL_TARGETS:
        _fail("GyuLab-hosted profiles do not use an external server")
    out["targetRef"] = ref

    runtime = fields["runtime"]
    if runtime not in RUNTIMES_BY_TARGET[target]:
        _fail(f"Runtime '{runtime}' is not supported by this target")
    out["runtime"] = runtime

    access = fields["accessMode"]
    if access not in ACCESS_BY_TARGET[target]:
        _fail(f"Access mode '{access}' is not allowed for this target")
    out["accessMode"] = access

    out["deployDir"] = _clean_deploy_dir(fields["deployDir"], target)
    out["database"] = _clean_database(fields["database"], target)

    git = _git()
    repo = _text(fields["repoUrl"], "repository URL", 300)
    if repo:
        repo = git.parse_github_url(repo)[0]
        out["branch"] = git.validate_branch(fields["branch"] or "main")
        out["appPath"] = git.validate_app_path(fields["appPath"])
    else:
        out["branch"] = "main"
        out["appPath"] = git.validate_app_path(fields.get("appPath")) if target not in INTERNAL_TARGETS else "."
    out["repoUrl"] = repo

    domain = _text(fields["domain"], "domain", 253).lower()
    if not domain and target in INTERNAL_TARGETS:
        env_prefix = {"development": "dev", "staging": "stg", "production": "prod", "demo": "demo"}.get(fields["environment"], "env")
        for suffix in ("", *(str(i) for i in range(2, 20))):
            pfx = f"{env_prefix}{suffix}"
            max_proj = 40 - len(pfx) - 1
            if max_proj < 2:
                break
            cand_name = f"{pfx}-{project_name[:max_proj].rstrip('-')}"
            cand_dom = f"{cand_name}{INTERNAL_DOMAIN_SUFFIX}"
            if cand_dom in reserved_domains:
                continue
            clash = db.execute("SELECT 1 FROM deployment_profiles WHERE domain=? AND is_default=0 AND id<>?", (cand_dom, exclude_id or "")).fetchone()
            if not clash:
                domain = cand_dom
                break
    elif domain:
        if not DOMAIN_RE.fullmatch(domain):
            _fail("Invalid domain name")
        if target == "gyulab_private" and not domain.endswith(INTERNAL_DOMAIN_SUFFIX):
            _fail(f"Private GyuLab profiles must use a {INTERNAL_DOMAIN_SUFFIX} domain")
        if domain in reserved_domains:
            _fail("Domain is already used by a project", 409)
        clash = db.execute("SELECT 1 FROM deployment_profiles WHERE domain=? AND is_default=0 AND id<>?", (domain, exclude_id or "")).fetchone()
        if clash:
            _fail("Domain is already assigned to another deployment profile", 409)
    out["domain"] = domain
    return out


def _save_fields(out):
    return (
        out["targetType"], out["targetRef"], out["environment"], out["repoUrl"], out["branch"], out["appPath"],
        out["runtime"], out["deployDir"], json.dumps(out["database"]), out["domain"], out["accessMode"],
    )


def _profile_name(db, project_id, name, exclude_id=None):
    name = _text(name, "profile name", 40, allow_empty=False)
    if not NAME_RE.fullmatch(name):
        _fail("Profile name may use letters, numbers, spaces, '.', '_' and '-' (max 40)")
    if db.execute("SELECT 1 FROM deployment_profiles WHERE project_id=? AND lower(name)=lower(?) AND id<>?", (str(project_id), name, exclude_id or "")).fetchone():
        _fail("A profile with this name already exists", 409)
    return name


# --------------------------------------------------------------------------- public API
# ``live`` is the project's live state (default profile); ``env_lives`` maps profile id -> live
# state of its provisioned environment project.  Profiles absent from both are editable blueprints.

def _bool(value, label):
    if type(value) is not bool:
        _fail(f"Invalid {label}")
    return value


def _present(db, row, live, env_lives, is_admin=True):
    return _view(db, row, _resolve(row, live, env_lives), is_admin)


def list_profiles(db, project, live, is_admin, env_lives=None):
    ensure_default(db, project, live)
    rows = db.execute("SELECT * FROM deployment_profiles WHERE project_id=? ORDER BY is_default DESC, created_at", (str(project["id"]),)).fetchall()
    return {
        "projectId": str(project["id"]),
        "projectName": project["name"],
        "profiles": [_present(db, r, live, env_lives, is_admin) for r in rows],
        "options": options(),
    }


def get_profile(db, project, live, profile_id, is_admin, env_lives=None):
    ensure_default(db, project, live)
    return _present(db, _row(db, project["id"], profile_id), live, env_lives, is_admin)


def create_profile(db, actor, project, live, params, reserved_domains=frozenset(), env_lives=None):
    if not isinstance(params, dict) or set(params) - CREATE_FIELDS:
        _fail("Unexpected deployment profile fields")
    ensure_default(db, project, live)
    if db.execute("SELECT count(*) FROM deployment_profiles WHERE project_id=?", (str(project["id"]),)).fetchone()[0] >= MAX_PROFILES:
        _fail(f"A project can have at most {MAX_PROFILES} deployment profiles", 409)
    target = params.get("targetType")
    if target not in TARGETS:
        _fail("Choose a deployment target")
    name = _profile_name(db, project["id"], params.get("name"))
    fields = {
        "targetType": target,
        "targetRef": params.get("targetRef", ""),
        "environment": params.get("environment", "development" if target == "gyulab_private" else "production"),
        "repoUrl": params.get("repoUrl", ""),
        "branch": params.get("branch", "main"),
        "appPath": params.get("appPath", "."),
        "runtime": params.get("runtime", RUNTIMES_BY_TARGET[target][0]),
        "deployDir": params.get("deployDir", ""),
        "database": params.get("database", _empty_db()),
        "domain": params.get("domain", ""),
        "accessMode": params.get("accessMode", {"gyulab_private": "private", "gyulab_public": "invite_only"}.get(target, "public")),
    }
    out = _normalize(fields, project["name"], db, reserved_domains)
    description = _text(params.get("description"), "description", 280)
    requires_approval = _bool(params["requiresApproval"], "approval flag") if "requiresApproval" in params else out["environment"] == "production"
    now = time.time()
    profile_id = "prof_" + secrets.token_hex(8)
    db.execute(
        """INSERT INTO deployment_profiles(id,project_id,project_name,name,description,target_type,target_ref,environment,repo_url,branch,
           app_path,runtime,deploy_dir,db_config,domain,access_mode,is_default,requires_approval,created_by,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,?)""",
        (profile_id, str(project["id"]), project["name"], name, description, *_save_fields(out), int(requires_approval), actor, now, now),
    )
    return _present(db, _row(db, project["id"], profile_id), live, env_lives)


def update_profile(db, project, live, profile_id, params, reserved_domains=frozenset(), env_lives=None):
    if not isinstance(params, dict) or set(params) - CREATE_FIELDS or not params:
        _fail("Unexpected deployment profile fields")
    ensure_default(db, project, live)
    row = _row(db, project["id"], profile_id)
    resolved = _resolve(row, live, env_lives)
    current = _effective(row, resolved)
    now = time.time()
    requires_approval = int(_bool(params["requiresApproval"], "approval flag")) if "requiresApproval" in params else row["requires_approval"]
    if resolved is not None:
        for key in set(params) - DEFAULT_EDITABLE:
            if params[key] != current.get(key):
                _fail("This field mirrors the live project configuration; change it in the project's Domains, Git or Databases settings", 409)
        name = _profile_name(db, project["id"], params["name"], row["id"]) if "name" in params else row["name"]
        environment = params.get("environment", row["environment"])
        if environment not in ENVIRONMENTS:
            _fail("Unsupported environment")
        description = _text(params["description"], "description", 280) if "description" in params else row["description"]
        db.execute("UPDATE deployment_profiles SET name=?,description=?,environment=?,requires_approval=?,updated_at=? WHERE id=?",
                   (name, description, environment, requires_approval, now, row["id"]))
        return _present(db, _row(db, project["id"], profile_id), live, env_lives)

    merged = {**current, **{k: v for k, v in params.items() if k in CONFIG_FIELDS}}
    if "targetType" in params and params["targetType"] != row["target_type"]:
        if row["status"] != "not_deployed":
            _fail("The deployment target cannot be changed after the profile has been deployed", 409)
        # A new target needs its own runtime/access defaults unless the caller supplied them.
        if "runtime" not in params:
            merged["runtime"] = RUNTIMES_BY_TARGET[params["targetType"]][0]
        if "accessMode" not in params and merged["accessMode"] not in ACCESS_BY_TARGET[params["targetType"]]:
            merged["accessMode"] = ACCESS_BY_TARGET[params["targetType"]][0]
    out = _normalize(merged, project["name"], db, reserved_domains, row["id"])
    name = _profile_name(db, project["id"], params["name"], row["id"]) if "name" in params else row["name"]
    description = _text(params["description"], "description", 280) if "description" in params else row["description"]
    db.execute(
        """UPDATE deployment_profiles SET name=?,description=?,target_type=?,target_ref=?,environment=?,repo_url=?,branch=?,app_path=?,
           runtime=?,deploy_dir=?,db_config=?,domain=?,access_mode=?,requires_approval=?,updated_at=? WHERE id=?""",
        (name, description, *_save_fields(out), requires_approval, now, row["id"]),
    )
    return _present(db, _row(db, project["id"], profile_id), live, env_lives)


def delete_profile(db, project, live, profile_id, confirm_name, env_lives=None):
    ensure_default(db, project, live)
    row = _row(db, project["id"], profile_id)
    if row["is_default"]:
        _fail("The default profile mirrors the project and cannot be deleted", 409)
    if link_row(db, row["id"]):
        _fail("This profile owns a provisioned environment project; delete that project first", 409)
    if row["status"] in ("running", "deploying"):
        _fail("Stop and undeploy this profile before deleting it", 409)
    if confirm_name != row["name"]:
        _fail("Confirm the profile name to delete it")
    db.execute("DELETE FROM deployment_profile_env WHERE profile_id=?", (row["id"],))
    db.execute("DELETE FROM deployment_profiles WHERE id=?", (row["id"],))
    return {"deletedId": row["id"], "message": f"Profile '{row['name']}' deleted"}


def set_env_var(db, project, live, profile_id, key, value, secret, env_lives=None):
    ensure_default(db, project, live)
    row = _row(db, project["id"], profile_id)
    if not isinstance(key, str) or not ENV_KEY_RE.fullmatch(key):
        _fail("Environment variable names must be UPPER_SNAKE_CASE (max 64 characters)")
    if key.startswith(ENV_RESERVED_PREFIX) or key in ENV_RESERVED_KEYS:
        _fail("This environment variable name is reserved by GyuLab")
    if not isinstance(value, str) or len(value) > 4096 or "\x00" in value:
        _fail("Invalid environment variable value")
    if type(secret) is not bool:
        _fail("Invalid secret flag")
    exists = db.execute("SELECT 1 FROM deployment_profile_env WHERE profile_id=? AND key=?", (row["id"], key)).fetchone()
    if not exists and db.execute("SELECT count(*) FROM deployment_profile_env WHERE profile_id=?", (row["id"],)).fetchone()[0] >= MAX_ENV_VARS:
        _fail(f"A profile can have at most {MAX_ENV_VARS} environment variables", 409)
    now = time.time()
    db.execute(
        "INSERT INTO deployment_profile_env(profile_id,key,value_enc,is_secret,updated_at) VALUES (?,?,?,?,?) "
        "ON CONFLICT(profile_id,key) DO UPDATE SET value_enc=excluded.value_enc,is_secret=excluded.is_secret,updated_at=excluded.updated_at",
        (row["id"], key, _git().encrypt_secret(value), int(secret), now),
    )
    db.execute("UPDATE deployment_profiles SET updated_at=? WHERE id=?", (now, row["id"]))
    return _present(db, _row(db, project["id"], profile_id), live, env_lives)


def delete_env_var(db, project, live, profile_id, key, env_lives=None):
    ensure_default(db, project, live)
    row = _row(db, project["id"], profile_id)
    if not isinstance(key, str) or not ENV_KEY_RE.fullmatch(key):
        _fail("Invalid environment variable name")
    if not db.execute("DELETE FROM deployment_profile_env WHERE profile_id=? AND key=?", (row["id"], key)).rowcount:
        _fail("Environment variable not found", 404)
    db.execute("UPDATE deployment_profiles SET updated_at=? WHERE id=?", (time.time(), row["id"]))
    return _present(db, _row(db, project["id"], profile_id), live, env_lives)


def cleanup_project(db, project_id):
    """Remove everything owned by a deleted project (as parent) and unlink it when it was an environment."""
    pid = str(project_id)
    db.execute("DELETE FROM deployment_profile_env WHERE profile_id IN (SELECT id FROM deployment_profiles WHERE project_id=?)", (pid,))
    db.execute("DELETE FROM profile_environments WHERE project_id=? OR env_project_id=?", (pid, pid))
    db.execute("DELETE FROM deployment_profiles WHERE project_id=?", (pid,))
