"""Phase 2 — GyuLab Internal Multi-Environment Deployment Engine.

Extends Deployment Profiles so a single project can run multiple isolated GyuLab
environments simultaneously (for example Development on GyuLab Private alongside
Production on GyuLab Public / Cloudflare Tunnel).

Each provisioned non-default internal profile owns a dedicated GyuLab Core project
(``<parent>-<slug>``), giving it an independent Docker container, port, Nginx HTTPS
vhost, Docker network, and isolated databases while reusing existing Core CLI,
``git_deploy``, and ``public_share`` (Cloudflare Tunnel / Tailscale Funnel).
"""
import json
import re
import time

from . import core, db_migration, deployment_profiles, git_deploy, mongo_console, mysql_console, project_rollback, public_share, templates

ENV_ACTIONS = ("start", "stop", "restart", "redeploy")
ENV_SHORT_SLUGS = {
    "development": "dev",
    "staging": "stg",
    "production": "prod",
    "demo": "demo",
}
PROVISION_FIELDS = {"slug", "provider", "expiresIn", "accessMode"}
ACTION_FIELDS = {"id", "profileId", "action", "confirmName"}
VISIBILITY_FIELDS = {"id", "profileId", "visibility", "provider", "expiresIn", "accessMode"}
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,15}$")


def _fail(message, status=422):
    raise core.CoreError(message, status)


def derive_slug(project_name, profile_name, environment, explicit_slug=None, taken_names=frozenset()):
    """Compute a valid sibling project name ``<slug>-<project>`` within GyuLab's 40-char limit."""
    def _compose(slug_val):
        max_proj_len = 40 - len(slug_val) - 1
        if max_proj_len < 2:
            return None
        proj_part = project_name[:max_proj_len].rstrip("-")
        if not proj_part:
            return None
        return f"{slug_val}-{proj_part}"

    if explicit_slug is not None and str(explicit_slug).strip() != "":
        raw = str(explicit_slug).strip().lower()
        if not SLUG_RE.fullmatch(raw) or raw.endswith("-") or "--" in raw:
            _fail("Environment slug must be lowercase letters, numbers, and single hyphens (max 16)")
        candidate = f"{raw}-{project_name}"
        if len(candidate) > 40:
            _fail("Combined environment prefix and project name exceeds 40 characters")
        core.valid_project(candidate)
        if candidate in taken_names:
            _fail(f"Environment project '{candidate}' already exists", 409)
        return raw, candidate

    base = ENV_SHORT_SLUGS.get(environment) or re.sub(r"[^a-z0-9]+", "-", profile_name.lower()).strip("-") or "env"
    base = re.sub(r"-{2,}", "-", base)[:12].strip("-") or "env"
    for suffix in ("", *(str(i) for i in range(2, 20))):
        slug = f"{base}{suffix}"
        candidate = _compose(slug)
        if not candidate or candidate in taken_names or candidate in core.PROTECTED:
            continue
        try:
            core.valid_project(candidate)
        except core.CoreError:
            continue
        return slug, candidate
    _fail("Could not allocate a unique environment project name; specify a custom slug", 409)


def env_lives_for_project(db, project_id, live_fn):
    """Build ``{profile_id: live_state}`` for all provisioned internal environments of a project."""
    rows = db.execute(
        "SELECT profile_id, env_project_id, env_project_name FROM profile_environments WHERE project_id=?",
        (str(project_id),),
    ).fetchall()
    result = {}
    for link in rows:
        try:
            env_row = core.project_row(link["env_project_name"])
            result[link["profile_id"]] = live_fn(env_row)
        except core.CoreError:
            # Sibling project may have been removed out-of-band; leave as unlinked/stale
            continue
    return result


def runtime_project(db, parent_project, profile_id):
    """Return ``(profile_row, target_project_row, link_row)`` for an internal profile."""
    profile = deployment_profiles._row(db, parent_project["id"], profile_id)
    if profile["target_type"] not in deployment_profiles.INTERNAL_TARGETS:
        _fail("This action is only supported for GyuLab internal profiles (Private / Public)", 409)
    if profile["is_default"]:
        return profile, parent_project, None
    link = deployment_profiles.link_row(db, profile["id"])
    if not link:
        _fail("Provision this environment profile before running lifecycle actions", 409)
    target = core.project_row(link["env_project_name"])
    return profile, target, link


def requires_deployment_approval(db, parent_project, profile_id, action):
    """True when an administrator password step-up is required before executing ``action``."""
    if action != "redeploy":
        return False
    profile = deployment_profiles._row(db, parent_project["id"], profile_id)
    return bool(profile["requires_approval"])


def validate_provision(db, parent_project, params):
    extra = set(params) - (PROVISION_FIELDS | {"id", "profileId"})
    if extra:
        _fail("Unexpected environment provision arguments")
    profile = deployment_profiles._row(db, parent_project["id"], params.get("profileId"))
    if profile["is_default"]:
        _fail("The default profile already uses the main project environment", 409)
    if profile["target_type"] not in deployment_profiles.INTERNAL_TARGETS:
        _fail("Only GyuLab Private or Public profiles can be provisioned internally", 409)
    if deployment_profiles.link_row(db, profile["id"]):
        _fail("This profile already has a provisioned environment", 409)
    if profile["target_type"] == "gyulab_public" and params.get("provider"):
        _validate_public_share_params(params)
    taken = {r["name"] for r in core.registry("SELECT name FROM projects")}
    taken |= {r["env_project_name"] for r in db.execute("SELECT env_project_name FROM profile_environments")}
    derive_slug(parent_project["name"], profile["name"], profile["environment"], params.get("slug"), taken)


def _validate_public_share_params(params):
    provider = params.get("provider")
    expires_in = params.get("expiresIn", "always")
    access_mode = params.get("accessMode")
    if provider not in ("cloudflare-tunnel", "tailscale-funnel"):
        _fail("Select cloudflare-tunnel or tailscale-funnel as the public provider")
    if not isinstance(expires_in, str) or expires_in not in public_share.DURATIONS:
        _fail("Select a supported public sharing duration")
    if access_mode is not None and access_mode not in public_share.ACCESS_MODES:
        _fail("Select public or invite_only access mode")


def validate_action(db, parent_project, params):
    if set(params) - ACTION_FIELDS:
        _fail("Unexpected profile action arguments")
    action = params.get("action")
    if action not in ENV_ACTIONS:
        _fail("Unsupported environment action")
    profile, target, _ = runtime_project(db, parent_project, params.get("profileId"))
    if action == "redeploy" and profile["requires_approval"]:
        confirm = params.get("confirmName")
        if confirm not in (profile["name"], target["name"]):
            _fail(f"Administrator approval requires confirming '{profile['name']}'")


def validate_visibility(db, parent_project, params):
    if set(params) - VISIBILITY_FIELDS:
        _fail("Unexpected profile visibility arguments")
    visibility = params.get("visibility")
    if visibility not in ("private", "public"):
        _fail("Visibility must be 'private' or 'public'")
    runtime_project(db, parent_project, params.get("profileId"))
    if visibility == "public":
        _validate_public_share_params(params)


def provision_profile(connection_fn, actor, parent_project, profile_id, params, prune_fn=None):
    """Create an isolated sibling GyuLab project + DBs + Git config + optional public share."""
    with connection_fn() as db:
        profile = deployment_profiles._row(db, parent_project["id"], profile_id)
        if profile["is_default"]:
            _fail("The default profile already uses the main project environment", 409)
        if profile["target_type"] not in deployment_profiles.INTERNAL_TARGETS:
            _fail("Only GyuLab Private or Public profiles can be provisioned internally", 409)
        if deployment_profiles.link_row(db, profile["id"]):
            _fail("This profile already has a provisioned environment", 409)
        parent_meta_row = db.execute("SELECT data FROM project_metadata WHERE project_id=?", (str(parent_project["id"]),)).fetchone()
        parent_meta = json.loads(parent_meta_row["data"]) if parent_meta_row else {}
        parent_git = git_deploy._config_row(db, parent_project["id"])
        taken = {r["name"] for r in core.registry("SELECT name FROM projects")}
        taken |= {r["env_project_name"] for r in db.execute("SELECT env_project_name FROM profile_environments")}
        slug, env_name = derive_slug(parent_project["name"], profile["name"], profile["environment"], params.get("slug"), taken)
        db_cfg = deployment_profiles._load_db(profile["db_config"])
        profile_repo = profile["repo_url"]
        profile_branch = profile["branch"] or "main"
        profile_app_path = profile["app_path"] or "."
        profile_target = profile["target_type"]
        profile_access = profile["access_mode"]
        profile_env = profile["environment"]
        profile_name = profile["name"]

    framework = parent_meta.get("framework") or "FastAPI"
    try:
        spec = templates.get_spec(framework)
    except core.CoreError:
        framework = "FastAPI"
        spec = templates.get_spec(framework)

    if prune_fn:
        prune_fn(env_name, actor)
    core.cli("create", env_name)
    env_row = core.project_row(env_name)
    templates.apply_template(env_row, framework)

    # Create and attach isolated databases requested by this profile
    if db_cfg.get("mode") == "isolated":
        for engine in db_cfg.get("engines", []):
            core.cli("db", "create", env_name, engine)
            core.cli("db", "attach", env_name, engine)
            if engine == "mongodb":
                mongo_console.sync()
            elif engine == "mysql":
                mysql_console.sync()

    repo_url = profile_repo or (parent_git["repo_url"] if parent_git else "")
    branch = profile_branch if profile_repo else (parent_git["branch"] if parent_git else "main")
    app_path = profile_app_path if profile_repo else (parent_git["app_path"] if parent_git else ".")

    meta_obj = {
        "description": f"{profile_env.title()} environment for {parent_project['name']} ({profile_name})",
        "framework": spec["label"],
        "runtime": spec["runtime"],
        "parentProjectId": str(parent_project["id"]),
        "parentProjectName": parent_project["name"],
        "profileId": profile_id,
        "environment": profile_env,
    }
    if repo_url:
        meta_obj["repoUrl"] = repo_url
        meta_obj["gitBranch"] = branch

    now = time.time()
    with connection_fn() as db:
        db.execute("INSERT OR REPLACE INTO project_metadata VALUES (?,?)", (str(env_row["id"]), json.dumps(meta_obj)))
        if repo_url:
            git_deploy.ensure_config_from_metadata(db, env_row, meta_obj)
            if app_path and app_path != ".":
                db.execute("UPDATE git_configs SET app_path=?, updated_at=? WHERE project_id=?", (app_path, now, str(env_row["id"])))
        db.execute(
            """INSERT INTO profile_environments(profile_id,project_id,env_project_id,env_project_name,slug,created_by,created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (profile_id, str(parent_project["id"]), str(env_row["id"]), env_name, slug, actor, now),
        )
        db.execute(
            "UPDATE deployment_profiles SET domain=?, status='running', updated_at=? WHERE id=?",
            (env_row["domain"], now, profile_id),
        )
        if profile_target == "gyulab_public" and params.get("provider"):
            public_share.enable(
                db,
                env_row,
                {
                    "provider": params["provider"],
                    "expiresIn": params.get("expiresIn", "always"),
                    "accessMode": params.get("accessMode") or (profile_access if profile_access in public_share.ACCESS_MODES else "public"),
                },
            )

    core.clear_cache()
    return {
        "profileId": profile_id,
        "environmentProject": {"id": str(env_row["id"]), "name": env_name, "slug": slug, "domain": env_row["domain"]},
        "message": f"Provisioned isolated {profile_env} environment '{env_name}' for profile '{profile_name}'",
    }


def execute_action(connection_fn, actor, parent_project, profile_id, action):
    """Run start / stop / restart / redeploy against a profile's isolated runtime project."""
    with connection_fn() as db:
        profile, target, _ = runtime_project(db, parent_project, profile_id)
        profile_name = profile["name"]
        env_name = target["name"]
        gcfg = db.execute("SELECT repo_url, branch FROM git_configs WHERE project_id=?", (str(target["id"]),)).fetchone()

    db_migration.ensure_ready(env_name)
    message = f"{action} completed for {profile_name} ({env_name})"
    rollback_backup_id = ""
    if action in ("start", "stop", "restart"):
        core.cli("manage", action, env_name)
    elif action == "redeploy":
        if gcfg and gcfg["repo_url"]:
            with connection_fn() as db:
                dep_id, sel_branch = git_deploy.prepare_deployment_record(db, target, gcfg["branch"], None, "manual", actor)
            dep_res = git_deploy.execute_deploy(connection_fn, target, dep_id, sel_branch, None, "manual", actor)
            message = dep_res["message"]
            rollback_backup_id = dep_res.get("rollbackBackupId", "")
        else:
            previous = project_rollback.candidate(target)
            core.cli("redeploy", env_name, confirmation=env_name)
            selected = project_rollback.candidate(target)
            if not selected or (previous and previous[0] == selected[0]):
                _fail("Redeployment did not produce a completed rollback backup", 409)
            rollback_backup_id = selected[0].name
    else:
        _fail("Unsupported environment action")

    core.clear_cache()
    view = core.project_view(env_name)
    status = {"running": "running", "stopped": "stopped", "error": "failed", "deploying": "deploying"}.get(view["status"], view["status"])
    with connection_fn() as db:
        db.execute("UPDATE deployment_profiles SET status=?, updated_at=? WHERE id=?", (status, time.time(), profile_id))
    result = {"profileId": profile_id, "projectName": env_name, "status": status, "message": message}
    if rollback_backup_id:
        result["rollbackBackupId"] = rollback_backup_id
    return result


def execute_visibility(connection_fn, actor, parent_project, profile_id, params):
    """Toggle a provisioned internal profile between Private and Public (Cloudflare Tunnel / Tailscale Funnel)."""
    with connection_fn() as db:
        db.execute("BEGIN IMMEDIATE")
        profile, target, _ = runtime_project(db, parent_project, profile_id)
        visibility = params["visibility"]
        if visibility == "private":
            public_share.disable(db, target["id"])
            new_target, new_access = "gyulab_private", "private"
        else:
            share_params = {
                "provider": params["provider"],
                "expiresIn": params.get("expiresIn", "always"),
                "accessMode": params.get("accessMode", "public"),
            }
            public_share.enable(db, target, share_params)
            new_target, new_access = "gyulab_public", share_params["accessMode"]
        db.execute(
            "UPDATE deployment_profiles SET target_type=?, access_mode=?, updated_at=? WHERE id=?",
            (new_target, new_access, time.time(), profile["id"]),
        )
        profile_name = profile["name"]
        env_name = target["name"]
    core.clear_cache()
    return {
        "profileId": profile_id,
        "projectName": env_name,
        "visibility": visibility,
        "targetType": new_target,
        "accessMode": new_access,
        "message": f"Updated '{profile_name}' ({env_name}) visibility to {visibility}",
    }
