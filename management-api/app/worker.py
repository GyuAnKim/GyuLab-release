"""Restricted root worker. The web API can submit typed operations, never shell commands."""
import hashlib
import importlib.util
import json
import os
import pwd
import re
import secrets
import socket
import socketserver
import sqlite3
import struct
import tempfile
import threading
import time
from contextlib import contextmanager, closing
from pathlib import Path

from . import core, host, public_share, project_rollback, mongo_console, mysql_console, retention, git_deploy, system_admin, templates, workspace, slack_alerts, db_migration, deployment_profiles, internal_deploy, external_deploy, project_transfer, remote_db_migration, showcase
from . import persistent_storage

STATE=Path("/var/lib/gyulab/management")
DB=STATE/"jobs.db"
AUTH=Path("/var/lib/gyulab-management/auth.db")
SOCKET=Path("/run/gyulab-management/worker.sock")
ADMIN_ACTIONS={"project.create","project.action","project.delete","project.visibility","db.create","db.attach","db.test","db.reset","db.backup","db.delete","db.recover","db.restore","backup.verify","backup.validate","backup.project_restore","deployment.rollback","git.deploy","git.migration_plan","git.migration_recover","project.git_rollback","system.package_apply","system.service_action","retention.backup_create","retention.delete","retention.cleanup","retention.restore","retention.approve","profile.provision","profile.action","profile.visibility","external.deploy","external.action","external.rollback","project.export","project.import","remote_db.migrate"}


ADMIN_ACTIONS.update({'storage.enable', 'storage.backup', 'storage.restore', 'storage.delete_backup'})


@contextmanager
def connection():
    with closing(sqlite3.connect(DB,timeout=10)) as db, db:
        db.row_factory=sqlite3.Row
        yield db


def initialize():
    STATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    with connection() as db:
        db.executescript("""PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, actor_id TEXT NOT NULL, actor TEXT NOT NULL, session_id TEXT NOT NULL, operation TEXT NOT NULL, payload TEXT NOT NULL, fingerprint TEXT NOT NULL, idempotency_key TEXT NOT NULL, status TEXT NOT NULL, result TEXT, error TEXT, created REAL NOT NULL, started REAL, finished REAL, UNIQUE(actor_id,idempotency_key));
        CREATE TABLE IF NOT EXISTS project_metadata(project_id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY,timestamp REAL,actor TEXT,action TEXT,target TEXT,result TEXT,details TEXT);
        CREATE TABLE IF NOT EXISTS metrics(timestamp REAL PRIMARY KEY,cpu REAL,memory REAL,disk REAL,network_in REAL,network_out REAL);
        CREATE TABLE IF NOT EXISTS public_shares(project_id TEXT PRIMARY KEY,project_name TEXT NOT NULL,origin_port INTEGER NOT NULL,project_created TEXT NOT NULL,provider TEXT NOT NULL,hostname TEXT NOT NULL,public_port INTEGER NOT NULL,gateway_port INTEGER NOT NULL,duration TEXT NOT NULL,enabled_at REAL NOT NULL,expires_at REAL);
        UPDATE jobs SET status='needs_attention',error='Worker restarted during operation; inspect Core state before retrying',finished=strftime('%s','now') WHERE status='running';
        """)
    DB.chmod(0o600)
    retention.initialize()
    git_deploy.initialize(connection)
    deployment_profiles.initialize(connection)
    external_deploy.initialize(connection)
    project_transfer.initialize(connection)
    remote_db_migration.initialize(connection)
    system_admin.initialize(connection)
    public_share.initialize(connection)
    showcase.initialize(connection)
    workspace.initialize()
    slack_alerts.initialize()


def session_actor(sid):
    if not isinstance(sid,str) or not __import__("re").fullmatch(r"[a-f0-9]{32}",sid):raise core.CoreError("Authentication required",401)
    try:
        with closing(sqlite3.connect(f"file:{AUTH}?mode=ro",uri=True,timeout=5)) as db:
            db.row_factory=sqlite3.Row
            row=db.execute("""SELECT u.id,u.email,u.role,u.assigned_projects,u.expires_at,u.disabled,u.must_change,u.mfa_enrollment_required,s.expires_at session_expiry,s.step_up_at FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.id=?""",(sid,)).fetchone()
    except sqlite3.Error:raise core.CoreError("Authentication store unavailable",503) from None
    if not row or row["disabled"] or row["must_change"] or row["mfa_enrollment_required"] or row["session_expiry"]<=time.time() or row["expires_at"] is not None and row["expires_at"]<=time.time():raise core.CoreError("Session is no longer authorized",401)
    return dict(row)


def admin(actor):
    if actor["role"]!="admin":raise core.CoreError("Administrator permission required",403)


def allowed(actor,project):
    if actor["role"]!="admin" and project not in json.loads(actor["assigned_projects"]):raise core.CoreError("Project access denied",403)


def metadata():
    with connection() as db:
        result={r["project_id"]:json.loads(r["data"]) for r in db.execute("SELECT * FROM project_metadata")}
        git_rows={r["project_id"]:dict(r) for r in db.execute("SELECT * FROM git_configs")}
        projects={str(r["id"]):r for r in core.registry("SELECT id,name,port,path,created_at FROM projects")}
        for project in projects.values():
            pid=str(project["id"])
            if project["name"] not in core.PROTECTED:
                gcfg=git_rows.get(pid)
                if gcfg:
                    meta_entry=result.setdefault(pid,{})
                    if gcfg["repo_url"]:
                        meta_entry["repoUrl"]=gcfg["repo_url"]
                        meta_entry["gitBranch"]=gcfg["branch"]
                    if gcfg["deployed_commit"]:
                        meta_entry["gitCommit"]=gcfg["deployed_commit"][:7]
                valid_rb=project_rollback.candidates(project,include_rolled_back=True,verify_docker=False,exclude_current=True)
                selected=project_rollback.candidate(project)
                if selected:
                    result.setdefault(pid,{})["rollbackBackupId"]=selected[0].name
                elif valid_rb:
                    result.setdefault(pid,{})["rollbackBackupId"]=valid_rb[0]["backupId"]
        for share in public_share.active_shares(db):
            project=projects.get(share["project_id"])
            if project and project["name"]==share["project_name"] and str(project["created_at"])==share["project_created"] and int(project["port"])==share["origin_port"]:
                result.setdefault(share["project_id"],{})["publicExposure"]=public_share.exposure(share,db)
        return result


def profile_live(row,db):
    """Current real configuration of a project, used as the default deployment profile."""
    view=core.project_view(row["name"])
    cfg=git_deploy._config_row(db,row["id"])
    share=next((s for s in public_share.active_shares(db) if s["project_id"]==str(row["id"]) and s["project_name"]==row["name"]),None)
    return deployment_profiles.live_state(view,public_share.exposure(share,db) if share else None,cfg)


def audit(actor,action,target,result,details=""):
    with connection() as db:db.execute("INSERT INTO audit VALUES (?,?,?,?,?,?,?)",(secrets.token_hex(16),time.time(),actor,action,str(target)[:120],result,details[:400]))


def audit_list():
    with connection() as db:return [{"id":r["id"],"timestamp":core.iso(datetime_from(r["timestamp"])),"actor":r["actor"],"action":r["action"],"targetType":"network" if r["action"].startswith(("share.","public_share.")) else "server" if r["action"].startswith("system.") else "deployment" if r["action"].startswith(("git.","deployment.")) else "project" if r["action"].startswith(("project","workspace")) else "database" if r["action"].startswith("db") else "backup","targetName":r["target"],"result":r["result"],"details":r["details"]} for r in db.execute("SELECT * FROM audit ORDER BY timestamp DESC LIMIT 500")]


def datetime_from(value):
    from datetime import datetime,timezone
    return datetime.fromtimestamp(value,timezone.utc).isoformat()


def job_info(row):
    return {"id":row["id"],"status":row["status"],"operation":row["operation"],"createdAt":datetime_from(row["created"]),"result":json.loads(row["result"]) if row["result"] else None,"error":row["error"]}


def get_job(identity,actor):
    with connection() as db:row=db.execute("SELECT * FROM jobs WHERE id=?",(identity,)).fetchone()
    if actor["role"]!="admin":
        if not row or row["operation"] not in ("workspace.execute","workspace.db_query","workspace.db_console_open") or row["actor_id"]!=actor["id"]:raise core.CoreError("Job access denied",403)
        workspace.authorize(actor,core.project_row(json.loads(row["payload"])["id"]),execute=row["operation"]=="workspace.execute")
    if not row:raise core.CoreError("Job not found",404)
    return job_info(row)


def submit(sid,actor,operation,payload,key):
    if operation in ("workspace.execute","workspace.db_query","workspace.db_console_open"):
        workspace.authorize(actor,core.project_row(payload.get("id")),execute=operation=="workspace.execute")
    else:admin(actor)
    if operation not in ADMIN_ACTIONS and operation not in workspace.FIELDS or not isinstance(payload,dict):raise core.CoreError("Unsupported operation",422)
    validate_operation(operation,payload)
    encoded=json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=True)
    signature=hashlib.sha256((operation+encoded).encode()).hexdigest()
    if not isinstance(key,str) or not 1<=len(key)<=100:raise core.CoreError("Invalid idempotency key",422)
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        old=db.execute("SELECT * FROM jobs WHERE actor_id=? AND idempotency_key=?",(actor["id"],key)).fetchone()
        if old:
            if old["fingerprint"]!=signature:raise core.CoreError("Idempotency key already used for a different request")
            return job_info(old)
        if db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0]>=32:raise core.CoreError("Management queue is full",429)
        identity=secrets.token_hex(16)
        if operation=="git.deploy":
            project=core.project_row(payload["id"])
            dep_id,selected_branch=git_deploy.prepare_deployment_record(db,project,payload.get("branch"),payload.get("commitSha"),"manual",actor["email"],job_id=identity)
            enriched={**payload,"id":str(project["id"]),"deploymentId":dep_id,"branch":selected_branch,"trigger":"manual"}
            encoded=json.dumps(enriched,sort_keys=True,separators=(",",":"),ensure_ascii=True)
        db.execute("INSERT INTO jobs(id,actor_id,actor,session_id,operation,payload,fingerprint,idempotency_key,status,created) VALUES (?,?,?,?,?,?,?,?,?,?)",(identity,actor["id"],actor["email"],sid,operation,encoded,signature,key,"queued",time.time()))
        row=db.execute("SELECT * FROM jobs WHERE id=?",(identity,)).fetchone()
    audit(actor["email"],operation,str(payload.get("id",payload.get("name",payload.get("projectName","")))),"success","Queued job "+identity)
    return job_info(row)


def validate_operation(operation,p):
    if operation.startswith('storage.'):
        persistent_storage.validate(operation,p)
        return
    if operation in workspace.FIELDS:
        return workspace.validate(operation,p)
    if operation.startswith("retention."):
        allowed={
            "retention.backup_create":{"targetType","targetId"},
            "retention.delete":{"ids","confirmation","permanentConfirmation","pinnedConfirmation","earlyConfirmation"},
            "retention.cleanup":{"confirmation"},
            "retention.restore":{"id","confirmation"},
            "retention.approve":{"planId","confirmation"},
        }[operation]
        if not isinstance(p,dict) or set(p)-allowed:
            raise core.CoreError("Unexpected retention operation arguments",422)
        return
    if operation in ("project.export","project.import","remote_db.migrate"):
        if operation=="project.export":
            core.project_row(p.get("id"))
        elif operation=="project.import":
            core.valid_project(p.get("targetProjectName"))
        else:
            core.project_row(p.get("id"))
        return
    if operation in ("external.deploy","external.action","external.rollback"):
        row=core.project_row(p.get("id"))
        with connection() as db:
            if operation=="external.deploy":external_deploy.validate_external_deploy(db,row,p)
            elif operation=="external.action":external_deploy.validate_external_action(db,row,p)
            else:external_deploy.validate_external_rollback(db,row,p)
        return
    if operation in ("profile.provision","profile.action","profile.visibility"):
        row=core.project_row(p.get("id"))
        with connection() as db:
            if operation=="profile.provision":internal_deploy.validate_provision(db,row,p)
            elif operation=="profile.action":internal_deploy.validate_action(db,row,p)
            else:internal_deploy.validate_visibility(db,row,p)
        return
    allowed_fields={"project.create":{"name","description","framework","visibility","stage","internalPort","databaseEngine","databaseEngines","gitBranch","repoUrl"},"project.action":{"id","action","confirmName"},"project.delete":{"id","confirmName"},"project.visibility":{"id","visibility","provider","publicUrl","expiresIn","accessMode"},"project.git_rollback":{"id","backupId","confirmName"},"git.deploy":{"id","branch","commitSha","deploymentId","trigger","migrationPlanId","confirmName"},"git.migration_plan":{"id","branch","commitSha"},"git.migration_recover":{"id","confirmName"},"system.package_apply":{"planId","confirmation"},"system.service_action":{"unit","action"},"db.create":{"projectName","engine","databaseName","attachImmediately"},"db.attach":{"id","attach","projectId"},"db.test":{"id"},"db.reset":{"id"},"db.backup":{"id"},"db.delete":{"id","confirmPhrase"},"db.recover":{"id","confirmPhrase"},"db.restore":{"id","backupId","confirmPhrase"},"backup.verify":{"id"},"backup.validate":{"id"},"backup.project_restore":{"id","confirmName"},"deployment.rollback":{"id","confirmName"}}[operation]
    if set(p)-allowed_fields:raise core.CoreError("Unexpected operation arguments",422)
    if operation=="project.create":
        core.valid_project(p.get("name"));
        templates.get_spec(p.get("framework"))
        if p.get("internalPort")!=8000:raise core.CoreError("Internal container port must be 8000",422)
        if p.get("visibility","private")!="private":raise core.CoreError("Public project exposure is disabled",403)
        if p.get("stage","production") not in ("production","test"):raise core.CoreError("Project stage must be production or test",422)
        engines=p.get("databaseEngines") or ([p["databaseEngine"]] if p.get("databaseEngine") not in (None,"none") else [])
        if not isinstance(engines,list) or len(engines)>3 or len(set(engines))!=len(engines):raise core.CoreError("Invalid database selection",422)
        for engine in engines:core.valid_engine(engine)
        if core.registry("SELECT id FROM projects WHERE name=?",(p["name"],)):raise core.CoreError("Project already exists")
    elif operation=="db.create":
        core.project_row(p.get("projectName"));core.valid_engine(p.get("engine"));
        if not isinstance(p.get("attachImmediately"),bool):raise core.CoreError("Invalid attachment choice",422)
    elif operation.startswith("project."):
        row=core.project_row(p.get("id"))
        if operation=="project.delete":
            if p.get("confirmName")!=row["name"]:raise core.CoreError("Confirmation must match the project name",422)
            if core.registry("SELECT id FROM databases WHERE project_id=?",(row["id"],)):
                raise core.CoreError("Project still has registered databases. Back up and remove them explicitly before deleting the project.",409)
        if operation=="project.visibility":
            if p.get("visibility") not in ("private","public"):raise core.CoreError("Invalid project visibility",422)
            if p["visibility"]=="public":
                if p.get("provider") not in ("cloudflare-tunnel","tailscale-funnel") or not isinstance(p.get("expiresIn"),str) or p.get("expiresIn") not in public_share.DURATIONS:
                    raise core.CoreError("Select a supported provider and duration",422)
                if p.get("accessMode") is not None and p.get("accessMode") not in public_share.ACCESS_MODES:
                    raise core.CoreError("Select public or invite_only access mode",422)
        if operation=="project.action" and p.get("action") not in ("start","stop","restart","redeploy","backup","rollback"):raise core.CoreError("Unsupported project action",422)
        if operation=="project.action" and p["action"]=="rollback":
            if p.get("confirmName")!=row["name"]:raise core.CoreError("Confirmation must match the project name",422)
            if not project_rollback.candidate(row) and not project_rollback.candidates(row,include_rolled_back=True,verify_docker=True,exclude_current=True):
                raise core.CoreError("No completed redeployment backup is available",409)
        if operation=="project.git_rollback":
            if p.get("confirmName")!=row["name"]:raise core.CoreError("Confirmation must match the project name",422)
            if not isinstance(p.get("backupId"),str) or not p["backupId"]:raise core.CoreError("Select a rollback version",422)
            valid=project_rollback.candidates(row,include_rolled_back=True,verify_docker=True,exclude_current=True)
            if not any(item["backupId"]==p["backupId"] for item in valid):
                raise core.CoreError("Selected rollback version is not available",409)
    elif operation=="system.package_apply":
        if not isinstance(p.get("planId"),str) or not p["planId"] or not isinstance(p.get("confirmation"),str) or not p["confirmation"]:
            raise core.CoreError("Provide an approved plan ID and confirmation phrase",422)
    elif operation=="system.service_action":
        system_admin.validate_service_action(p.get("unit"),p.get("action"))
    elif operation in ("git.deploy","git.migration_plan","git.migration_recover"):
        row=core.project_row(p.get("id"))
        if p.get("branch"):git_deploy.validate_branch(p["branch"])
        if p.get("commitSha") is not None and p.get("commitSha")!="" and (not isinstance(p["commitSha"],str) or not git_deploy.SHA_RE.fullmatch(p["commitSha"].strip().lower())):
            raise core.CoreError("Invalid Git commit SHA",422)
        if operation=="git.migration_recover":
            if p.get("confirmName")!=row["name"]:raise core.CoreError("Confirm project name",422)
            return
        if p.get("migrationPlanId") is not None and (not re.fullmatch(r"[a-f0-9]{64}",str(p["migrationPlanId"])) or not re.fullmatch(r"[a-f0-9]{40}",str(p.get("commitSha",""))) or p.get("confirmName")!=row["name"]):raise core.CoreError("Confirm migration plan, exact commit and project",422)
        with connection() as db:
            cfg=db.execute("SELECT repo_url FROM git_configs WHERE project_id=?",(str(row["id"]),)).fetchone()
            if not cfg or not cfg["repo_url"]:
                meta=metadata().get(str(row["id"]),{})
                cfg=git_deploy.ensure_config_from_metadata(db,row,meta)
            if not cfg or not cfg["repo_url"]:
                raise core.CoreError("Connect a GitHub repository before deploying",409)
    elif operation.startswith("db."):
        if operation=="db.recover":
            row=core.database_view(p.get("id"));
            if row["status"]!="deleted":raise core.CoreError("Database is not a recoverable deletion")
            if p.get("confirmPhrase")!=f"{row['projectName']}/{row['engine']}":raise core.CoreError("Confirm project/engine to recover",422)
        else:
            row=core.db_row(p.get("id"));phrase=f"{row['project']}/{row['engine']}"
            if operation in ("db.delete","db.restore") and p.get("confirmPhrase")!=phrase:raise core.CoreError("Confirm project/engine explicitly",422)
            if operation=="db.attach" and not isinstance(p.get("attach"),bool):raise core.CoreError("Invalid attachment choice",422)
            if p.get("projectId") is not None and str(row["project_id"])!=str(core.project_row(p["projectId"])["id"]):raise core.CoreError("Database does not belong to project",403)
    elif operation.startswith("backup."):
        row=core.backup_view(p.get("id"));
        if operation=="backup.project_restore" and (row["targetType"]!="project" or p.get("confirmName")!=row["projectName"]):raise core.CoreError("Confirm the project name to restore",422)
    elif operation=="deployment.rollback":
        deployment,project,backup=rollback_target(p.get("id"))
        if p.get("confirmName")!=project["name"]:raise core.CoreError("Confirmation must match the project name",422)


def rollback_target(identity):
    if not isinstance(identity,str) or not identity:
        raise core.CoreError("Deployment not found",404)
    if identity.startswith("v0:"):
        project=core.project_row(identity.removeprefix("v0:"))
        valid=project_rollback.candidates(project,include_rolled_back=True,verify_docker=True,exclude_current=True)
        matched=next((c for c in valid if (c["release"].get("version") or "v0")=="v0"),None)
        if not matched:raise core.CoreError("Initial rollback version is no longer available",409)
        return None,project,matched["backupId"]
    with connection() as db:
        dep=db.execute("SELECT * FROM deployments WHERE id=?",(identity,)).fetchone()
        if dep:
            project=core.project_row(dep["project_id"])
            valid=project_rollback.candidates(project,include_rolled_back=True,verify_docker=True,exclude_current=True)
            matched=next((c for c in valid if (c["release"].get("version") or "v0")==dep["version"] or (dep["commit_sha"] and c["release"].get("commitSha")==dep["commit_sha"])),None)
            if not matched and dep["rollback_backup_id"]:
                matched=next((c for c in valid if c["backupId"]==dep["rollback_backup_id"]),None)
            if not matched:
                raise core.CoreError("Selected deployment version is not available for rollback",409)
            return dep,project,matched["backupId"]
        deployment=db.execute("SELECT * FROM jobs WHERE id=? AND operation IN ('project.action','project.create') AND status='succeeded'",(identity,)).fetchone()
    if not deployment:
        raise core.CoreError("Deployment not found",404)
    data=json.loads(deployment["payload"])
    if deployment["operation"]=="project.create":
        project=core.project_row(data["name"])
        valid=project_rollback.candidates(project,include_rolled_back=True,verify_docker=True,exclude_current=True)
        matched=next((c for c in valid if (c["release"].get("version") or "v0")=="v0"),None)
        if not matched:raise core.CoreError("Initial rollback version is no longer available",409)
        return deployment,project,matched["backupId"]
    if data.get("action")!="redeploy":
        raise core.CoreError("This operation is not a redeployment",422)
    project=core.project_row(data["id"])
    selected=project_rollback.candidate(project)
    if not selected:
        raise core.CoreError("No completed redeployment backup is available",409)
    backup=selected[0].name
    result=json.loads(deployment["result"] or "{}")
    if result.get("rollbackBackupId")!=backup:
        raise core.CoreError("Only the latest verified redeployment can be rolled back",409)
    return deployment,project,backup


def backup_path(identity):
    name=identity.removeprefix("project:")
    path=core.PROJECT_BACKUPS/name
    if not identity.startswith("project:") or path.parent!=core.PROJECT_BACKUPS or path.is_symlink():raise core.CoreError("Unsafe backup identity",422)
    return path


def verify_project_backup(identity):
    spec=importlib.util.spec_from_file_location("core_project_restore",str(core.SCRIPTS/"restore-project.py"))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    module.verify_checksum(backup_path(identity))


def backup_project(name,backup_class="manual"):
    core.clear_cache()
    previous={b["id"] for b in core.project_backups() if b["projectName"]==name}
    core.cli("backup",name,confirmation=name)
    core.clear_cache()
    created=next((b for b in core.project_backups() if b["projectName"]==name and b["id"] not in previous),None)
    if not created:
        raise core.CoreError("Backup command did not produce a completed project backup",409)
    verify_project_backup(created["id"])
    retention.mark_new([created["id"]],backup_class)
    return created


def prune_project_assignments(name, actor):
    core.valid_project(name)
    result=core.command(["runuser","-u","gyulab-management","--",
        "/opt/gyulab-management/venv/bin/python","-c",
        "import sys;from app import auth;print(auth.remove_project_assignment(sys.argv[1]))",name],timeout=30)
    audit(actor,"project.access_cleanup",name,"success","Removed "+result.stdout.strip()+" obsolete developer assignment(s)")


def execute(operation,p,actor="system",actor_id=""):
    validate_operation(operation,p)
    retention.capacity_guard(operation,p)
    if operation.startswith('storage.'):
        return persistent_storage.execute(operation,p)
    if operation in workspace.FIELDS:
        if operation=="workspace.promote":
            row=core.project_row(p["id"])
            if p.get("confirmation")!=row["name"] or not __import__("re").fullmatch(r"[a-f0-9]{40}",str(p.get("commitSha",""))):raise core.CoreError("Confirm project name and full Git commit SHA",422)
            workspace.record(row)
            retention.capacity_guard("git.deploy",p)
            with connection() as db:
                dep_id,branch=git_deploy.prepare_deployment_record(db,row,None,p["commitSha"],"manual",actor)
            return git_deploy.execute_deploy(connection,row,dep_id,branch,p["commitSha"],"manual",actor)
        return workspace.execute(operation,p,{"role":"admin","id":actor_id,"email":actor})
    if operation=="system.package_apply":
        return system_admin.consume_and_apply_package_plan(connection,actor_id,p.get("planId"),p.get("confirmation"))
    if operation=="system.service_action":
        return system_admin.execute_service_action(p.get("unit"),p.get("action"))
    if operation=="retention.backup_create":return retention.create_backup(actor,p)
    if operation=="retention.delete":return retention.delete_selected(actor,p.get("ids"),p.get("confirmation"),p.get("permanentConfirmation"),p.get("pinnedConfirmation"),p.get("earlyConfirmation"))
    if operation=="retention.cleanup":return retention.cleanup(actor,confirmation=p.get("confirmation"))
    if operation=="retention.restore":return retention.restore_backup(actor,p.get("id"),p.get("confirmation"))
    if operation=="retention.approve":return retention.approve(actor,p.get("planId"),p.get("confirmation"))
    if operation=="project.export":
        return project_transfer.export_project(connection,actor,core.project_row(p["id"]),bool(p.get("includeDbBackup",False)))
    if operation=="project.import":
        return project_transfer.import_project(connection,actor,p.get("exportId"),p)
    if operation=="remote_db.migrate":
        return remote_db_migration.execute_migration(connection,actor,core.project_row(p["id"]),p.get("connectionId"),p.get("planId"),p.get("confirmName"),bool(p.get("allowWithoutAutoRecovery",False)))
    if operation=="external.deploy":
        return external_deploy.execute_deploy(connection,actor,core.project_row(p["id"]),p["profileId"],p.get("commitSha"))
    if operation=="external.action":
        return external_deploy.execute_remote_action(connection,actor,core.project_row(p["id"]),p["profileId"],p["action"])
    if operation=="external.rollback":
        return external_deploy.execute_rollback(connection,actor,core.project_row(p["id"]),p["profileId"],p["releaseId"])
    if operation=="profile.provision":
        return internal_deploy.provision_profile(connection,actor,core.project_row(p["id"]),p["profileId"],p,prune_fn=prune_project_assignments)
    if operation=="profile.action":
        return internal_deploy.execute_action(connection,actor,core.project_row(p["id"]),p["profileId"],p["action"])
    if operation=="profile.visibility":
        return internal_deploy.execute_visibility(connection,actor,core.project_row(p["id"]),p["profileId"],p)
    if operation=="project.create":
        name=p["name"];framework=p["framework"];spec=templates.get_spec(framework)
        prune_project_assignments(name,actor);core.cli("create",name)
        row=core.project_row(name)
        templates.apply_template(row,framework)
        meta_obj={k:str(p[k])[:500] for k in ("description","gitBranch","repoUrl") if p.get(k)}
        meta_obj["stage"]=p.get("stage") if p.get("stage") in ("production","test") else "production"
        meta_obj["framework"]=spec["label"]
        meta_obj["runtime"]=spec["runtime"]
        with connection() as db:
            db.execute("INSERT INTO project_metadata VALUES (?,?)",(str(row["id"]),json.dumps(meta_obj)))
            git_deploy.ensure_config_from_metadata(db,row,meta_obj)
        for engine in p.get("databaseEngines") or ([p["databaseEngine"]] if p.get("databaseEngine") not in (None,"none") else []):
            core.cli("db","create",name,engine);core.cli("db","attach",name,engine)
            if engine=="mongodb":mongo_console.sync()
            if engine=="mysql":mysql_console.sync()
        core.clear_cache();return core.project_view(name,metadata())
    if operation=="git.migration_plan":return git_deploy.preview_migration(connection,core.project_row(p["id"]),p.get("branch"),p.get("commitSha"))
    if operation=="git.migration_recover":return db_migration.resume_recovery(core.project_row(p["id"]))
    if operation=="git.deploy":
        row=core.project_row(p["id"])
        dep_id=p.get("deploymentId")
        if not dep_id:
            with connection() as db:
                dep_id,_=git_deploy.prepare_deployment_record(db,row,p.get("branch"),p.get("commitSha"),p.get("trigger","manual"),actor)
        return git_deploy.execute_deploy(connection,row,dep_id,p.get("branch"),p.get("commitSha"),p.get("trigger","manual"),actor,p.get("migrationPlanId"))
    if operation.startswith("project."):
        row=core.project_row(p["id"]);name=row["name"]
        db_migration.ensure_ready(name)
        if operation=="project.delete":
            backup_project(name,"preDeletion")
            workspace.cleanup_project(row)
            with connection() as db:
                public_share.cleanup_project(db,row["id"])
                showcase.cleanup_project(db,row["id"])
                git_deploy.cleanup_project(db,row["id"])
                deployment_profiles.cleanup_project(db,row["id"])
            core.cli("delete",name,confirmation=p["confirmName"])
            try:prune_project_assignments(name,actor)
            except core.CoreError:audit(actor,"project.access_cleanup",name,"error","Access cleanup pending; project creation checks stale grants")
            core.clear_cache();return {"deletedId":str(row["id"]),"message":"Project deleted and backed up"}
        if operation=="project.git_rollback":
            return git_deploy.execute_rollback(connection,row,backup_id=p["backupId"],actor=actor)
        if operation=="project.visibility":
            with connection() as db:
                db.execute("BEGIN IMMEDIATE")
                if p["visibility"]=="private":
                    public_share.disable(db,row["id"])
                else:
                    public_share.enable(db,row,p)
            return core.project_view(name,metadata())
        action=p["action"]
        message=f"{action} completed for {name}"
        git_rb_backup=""
        if action in ("start","stop","restart"):core.cli("manage",action,name)
        elif action=="redeploy":
            with connection() as db:
                gcfg=db.execute("SELECT repo_url,branch FROM git_configs WHERE project_id=?",(str(row["id"]),)).fetchone()
            if gcfg and gcfg["repo_url"]:
                with connection() as db:
                    dep_id,sel_branch=git_deploy.prepare_deployment_record(db,row,gcfg["branch"],None,"manual",actor)
                dep_res=git_deploy.execute_deploy(connection,row,dep_id,sel_branch,None,"manual",actor)
                message=dep_res["message"]
                git_rb_backup=dep_res.get("rollbackBackupId","")
            else:
                previous=project_rollback.candidate(row)
                core.cli("redeploy",name,confirmation=name)
                selected=project_rollback.candidate(row)
                if not selected or previous and previous[0]==selected[0]:
                    raise core.CoreError("Redeployment did not produce a completed rollback backup",409)
        elif action=="backup":backup_project(name)
        elif action=="rollback":
            with connection() as db:
                has_git=bool(db.execute("SELECT 1 FROM git_configs WHERE project_id=?",(str(row["id"]),)).fetchone())
            if has_git:
                message=git_deploy.execute_rollback(connection,row,actor=actor)["message"]
            else:
                message=project_rollback.rollback(row)
        core.clear_cache();project=core.project_view(name,metadata())
        result={"project":project,"message":message,"status":project["status"]}
        if action=="redeploy":
            if git_rb_backup:result["rollbackBackupId"]=git_rb_backup
            else:
                selected=project_rollback.candidate(row)
                if selected:result["rollbackBackupId"]=selected[0].name
        return result
    if operation=="deployment.rollback":
        dep,project,backup=rollback_target(p["id"])
        if dep is not None and "trigger_kind" in dep.keys() or str(p["id"]).startswith("v0:"):
            return git_deploy.execute_rollback(connection,project,backup_id=backup,deployment_id=p["id"],actor=actor)
        with connection() as db:
            has_git=bool(db.execute("SELECT 1 FROM git_configs WHERE project_id=?",(str(project["id"]),)).fetchone())
        if has_git:
            return git_deploy.execute_rollback(connection,project,backup_id=backup,actor=actor)
        message=project_rollback.rollback(project,backup)
        core.clear_cache()
        return {"message":message}
    if operation=="db.create":
        name=core.project_row(p["projectName"])["name"];engine=p["engine"];db_migration.ensure_ready(name);core.cli("db","create",name,engine)
        if engine=="mongodb":mongo_console.sync()
        if engine=="mysql":mysql_console.sync()
        if p["attachImmediately"]:core.cli("db","attach",name,engine)
        core.clear_cache();return next(r for r in core.live_databases() if r["projectName"]==name and r["engine"]==engine)
    if operation=="db.recover":
        view=core.database_view(p["id"]);db_migration.ensure_ready(view["projectName"]);core.cli("db","recover-deleted",view["deletionId"],confirmation=p["confirmPhrase"])
        if view["engine"]=="mongodb":mongo_console.sync()
        if view["engine"]=="mysql":mysql_console.sync()
        core.clear_cache();return next(r for r in core.live_databases() if r["projectName"]==view["projectName"] and r["engine"]==view["engine"])
    if operation.startswith("db."):
        row=core.db_row(p["id"]);name,engine=row["project"],row["engine"]
        db_migration.ensure_ready(name)
        if operation=="db.attach":
            core.cli("db","attach" if p["attach"] else "detach",name,engine);core.clear_cache();return core.project_view(name,metadata()) if p.get("projectId") is not None else core.database_view(row["id"])
        if operation=="db.test":
            start=time.monotonic();core.cli("db","test",name,engine);return {"ok":True,"latencyMs":round((time.monotonic()-start)*1000),"message":"Core database authentication verified"}
        if operation=="db.reset":
            core.cli("db","reset-password",name,engine,confirmation=name);core.clear_cache();return {"database":core.database_view(row["id"]),"message":"Password rotated"}
        if operation=="db.backup":
            core.cli("db","backup",name,engine);record=core.registry("SELECT id FROM database_backups WHERE database_id=? AND status='completed' AND retention_deleted_at IS NULL ORDER BY created_at DESC,rowid DESC LIMIT 1",(row["id"],))[0]
            retention.mark_new([record["id"]],"manual");return core.backup_view(record["id"])
        if operation=="db.delete":
            previous={r["id"] for r in core.registry("SELECT id FROM database_backups WHERE database_id=?",(row["id"],))}
            core.cli("db","delete-prepare",name,engine,confirmation=p["confirmPhrase"])
            deletion=core.registry("SELECT id FROM database_deletions WHERE project_name=? AND engine=? AND status='pending' ORDER BY created_at DESC LIMIT 1",(name,engine))[0]["id"]
            core.cli("db","delete-confirm",deletion,confirmation=p["confirmPhrase"])
            retention.mark_new([r["id"] for r in core.registry("SELECT id FROM database_backups WHERE database_id=?",(row["id"],)) if r["id"] not in previous],"preDeletion")
            if engine=="mongodb":mongo_console.sync()
            if engine=="mysql":mysql_console.sync()
            core.clear_cache();return core.database_view("deleted:"+deletion)
        if operation=="db.restore":
            core.cli("db","restore",name,engine,p["backupId"],confirmation=p["confirmPhrase"]);core.clear_cache();return core.database_view(row["id"])
    if operation.startswith("backup."):
        row=core.backup_view(p["id"])
        if operation=="backup.project_restore":
            db_migration.ensure_ready(p["confirmName"]);core.cli("restore",str(backup_path(row["id"])),confirmation=p["confirmName"]);core.clear_cache();return core.project_view(p["confirmName"],metadata())
        if row["targetType"]=="project":
            if operation=="backup.validate":raise core.CoreError("Project backups require explicit project recovery; isolated DB restore-test is available for database backups",501)
            verify_project_backup(row["id"])
        elif operation=="backup.validate":
            core.cli("db","restore-test",row["id"]);return {"id":secrets.token_hex(12),"targetName":row["targetName"],"engine":row["engine"],"backupId":row["id"],"outcome":"completed","timestamp":core.iso(),"durationSeconds":0,"details":"Core isolated restore validation passed"}
        else:core.cli("db","verify",row["id"])
        return core.backup_view(row["id"])
    raise core.CoreError("Unsupported operation",501)


def jobs_loop():
    while True:
        with connection() as db:
            db.execute("BEGIN IMMEDIATE");row=db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
            if row:db.execute("UPDATE jobs SET status='running',started=? WHERE id=?",(time.time(),row["id"]))
        if not row:time.sleep(1);continue
        try:
            if row["session_id"]=="webhook" and row["operation"]=="git.deploy":
                result=execute(row["operation"],json.loads(row["payload"]),row["actor"]);status,error="succeeded",None
            else:
                actor=session_actor(row["session_id"])
                if row["operation"] in ("workspace.execute","workspace.db_query","workspace.db_console_open"):
                    payload=json.loads(row["payload"])
                    workspace.authorize(actor,core.project_row(payload["id"]),execute=row["operation"]=="workspace.execute")
                    result=workspace.execute(row["operation"],payload,actor)
                else:
                    admin(actor)
                    result=execute(row["operation"],json.loads(row["payload"]),row["actor"],actor["id"])
                status,error="succeeded",None
        except core.CoreError as exc:
            result=None;status="needs_attention" if exc.status==503 else "failed";error=str(exc)
        except Exception:
            result=None;status,error="needs_attention","Unexpected Core state; inspect protected logs before retrying"
        with connection() as db:db.execute("UPDATE jobs SET status=?,result=?,error=?,finished=? WHERE id=?",(status,json.dumps(result) if result is not None else None,error,time.time(),row["id"]))
        audit(row["actor"],row["operation"],row["id"],"success" if status=="succeeded" else "error",error or "Core operation completed")
        core.clear_cache()


def metrics_loop():
    prior=None
    while True:
        try:
            s=host.server();now=time.time();rx,tx=host.network_counters();elapsed=now-prior[0] if prior else 1
            incoming=max(0,(rx-prior[1])*8/elapsed/1e6) if prior else 0;outgoing=max(0,(tx-prior[2])*8/elapsed/1e6) if prior else 0;prior=(now,rx,tx)
            with connection() as db:
                db.execute("INSERT INTO metrics VALUES (?,?,?,?,?,?)",(now,s["cpuPercent"],s["memoryUsedGb"]/s["memoryTotalGb"]*100,s["diskUsedGb"]/s["diskTotalGb"]*100,incoming,outgoing));db.execute("DELETE FROM metrics WHERE timestamp<?",(now-7*86400,))
        except Exception as exc:
            print("Metrics collection failed:",type(exc).__name__,flush=True)
        time.sleep(60)


def metrics(range_name):
    period={"1h":3600,"6h":21600,"24h":86400,"7d":604800}.get(range_name)
    if not period:raise core.CoreError("Invalid metrics range",422)
    bucket=max(60,period//120)
    with connection() as db:rows=db.execute("SELECT min(timestamp) timestamp,avg(cpu) cpu,avg(memory) memory,avg(disk) disk,avg(network_in) incoming,avg(network_out) outgoing FROM metrics WHERE timestamp>? GROUP BY cast(timestamp/? AS INTEGER) ORDER BY timestamp",(time.time()-period,bucket)).fetchall()
    return [{"time":datetime_from(r["timestamp"]),"cpu":round(r["cpu"],1),"memory":round(r["memory"],1),"disk":round(r["disk"],1),"netInMbps":round(r["incoming"],2),"netOutMbps":round(r["outgoing"],2)} for r in rows]


def deployments(actor,project=None,target=None,profile_id=None):
    with connection() as db:
        return git_deploy.list_deployments(db,actor,project,target_filter=target,profile_filter=profile_id)


def read(actor,kind,p):
    if kind=="workspace-console-route":
        project=core.project_row(p.get("id"));workspace.authorize(actor,project)
        from . import workspace_console
        return workspace_console.route(workspace.record(project),p.get("engine"))
    if kind=="workspace-db-credentials":
        project=core.project_row(p.get("id"));workspace.authorize(actor,project)
        row=workspace.record(project);engine=workspace.workspace_db.engine_for(row,p.get("engine"))
        if not workspace.workspace_db.config(row,engine):raise core.CoreError("Development database not found",404)
        data=json.loads((workspace.workspace_db.directory(row,engine)/"connection.json").read_text())
        audit(actor["email"],"workspace.db_credentials",project["name"]+"/"+engine,"success","Scoped development credentials requested")
        return data
    if kind=="workspace":
        project=core.project_row(p.get("id"));workspace.authorize(actor,project);return workspace.view(project,actor)
    if kind=="projects":
        rows=[x for x in core.projects(metadata()) if actor["role"]=="admin" or x["name"] in json.loads(actor["assigned_projects"])]
        if actor["role"]!="admin":
            for row in rows:row["databases"]=[];row["envVars"]=[]
        return rows
    if kind in ("project-profiles","project-profile"):
        row=core.project_row(p.get("id"));allowed(actor,row["name"])
        project={"id":row["id"],"name":row["name"]};is_admin=actor["role"]=="admin"
        with connection() as db:
            live=profile_live(row,db)
            env_lives=internal_deploy.env_lives_for_project(db,row["id"],lambda r:profile_live(r,db))
            if kind=="project-profiles":return deployment_profiles.list_profiles(db,project,live,is_admin,env_lives=env_lives)
            return deployment_profiles.get_profile(db,project,live,p.get("profileId"),is_admin,env_lives=env_lives)
    if kind in ("project","project-logs","project-git","project-git-branches","project-git-commits"):
        row=core.project_row(p.get("id"));allowed(actor,row["name"])
        if kind=="project-logs":return core.log_entries(row["name"])
        if kind=="project-git":
            meta=metadata().get(str(row["id"]),{})
            with connection() as db:result=git_deploy.overview(db,actor,row,meta)
            if actor["role"]=="admin":result["migrationRecoveryRequired"]=db_migration.blocked(row["name"])
            return result
        if kind=="project-git-branches":
            with connection() as db:return git_deploy.list_branches(db,actor,row)
        if kind=="project-git-commits":
            with connection() as db:return git_deploy.list_commits(db,actor,row,p.get("branch"),p.get("limit",20))
        project=core.project_view(row["name"],metadata())
        if actor["role"]!="admin":project["databases"]=[];project["envVars"]=[]
        return project
    if kind=="deployments":
        if p.get("project"):allowed(actor,core.project_row(p["project"])["name"])
        return deployments(actor,p.get("project"),p.get("target") or None,p.get("profileId") or None)
    if kind=="overview":
        ps=read(actor,"projects",{});is_admin=actor["role"]=="admin"
        return {"server":host.server() if is_admin else None,"totalProjects":len(ps),"runningProjects":sum(x["status"]=="running" for x in ps),"activeDatabases":sum(d["attached"] for d in core.live_databases()) if is_admin else 0,"detachedDatabases":sum(not d["attached"] for d in core.live_databases()) if is_admin else 0,"runningContainers":host.server()["runningContainers"] if is_admin else sum(x["status"]=="running" for x in ps),"recentDeployments":deployments(actor)[:8],"recentBackups":core.backups()[:8] if is_admin else [],"recentActivity":audit_list()[:8] if is_admin else [],"alerts":host.alerts() if is_admin else [],"infraServices":host.infrastructure() if is_admin else [],"metrics":{r:metrics(r) if is_admin else [] for r in ("1h","6h","24h","7d")}}
    if kind=="notifications":return host.alerts() if actor["role"]=="admin" else []
    admin(actor)
    if kind=='project-storage':
        return persistent_storage.status(core.project_row(p.get('id')))
    if kind=="databases":return core.databases()
    if kind=="backups":return core.backups()
    if kind=="recovery-history":return core.recovery_history()
    if kind=="servers":return [host.server()]
    if kind=="external-servers":
        with connection() as db:return external_deploy.list_servers(db)
    if kind=="external-releases":
        row=core.project_row(p.get("id"))
        with connection() as db:return external_deploy.list_releases(db,p.get("profileId"))
    if kind=="external-status":
        row=core.project_row(p.get("id"))
        with connection() as db:return external_deploy.fetch_remote_status_and_logs(db,row,p.get("profileId"),p.get("tail",100))
    if kind=="project-exports":
        pid=str(core.project_row(p["id"])["id"]) if p.get("id") else None
        with connection() as db:return project_transfer.list_exports(db,pid)
    if kind=="project-export-inspect":
        with connection() as db:return project_transfer.inspect_export(db,p.get("exportId"))
    if kind=="remote-db-connections":
        row=core.project_row(p.get("id"))
        with connection() as db:return remote_db_migration.list_connections(db,row["id"])
    if kind=="remote-db-history":
        row=core.project_row(p.get("id"))
        with connection() as db:return remote_db_migration.list_history(db,row["id"])
    if kind=="containers":
        stats=core.docker_stats();return [dict(c,cpuPercent=stats.get(c["name"],(0,0,0))[0],memoryMb=stats.get(c["name"],(0,0,0))[1],memoryLimitMb=stats.get(c["name"],(0,0,0))[2]) for c in core.containers()]
    if kind=="metrics":return metrics(p.get("range","24h"))
    if kind=="logs":return core.log_entries(filters=p)
    if kind=="security":return host.security()
    if kind=="audit":return sorted(audit_list()+retention.audit_entries(),key=lambda item:item["timestamp"],reverse=True)[:500]
    if kind=="retention-policy":return retention.policy()
    if kind=="retention-storage":return retention.storage_status()
    if kind=="retention-catalog":
        with retention.locked(shared=True),retention.locked(shared=True,core_lock=True):
            items=retention.catalog(p);offset=p.get("offset",0);limit=p.get("limit",50)
            if type(offset) is not int or type(limit) is not int or offset<0 or not 1<=limit<=200:
                raise core.CoreError("Invalid catalog pagination",422)
            return {"items":items[offset:offset+limit],"total":len(items),"offset":offset,"limit":limit}
    if kind=="retention-detail":
        with retention.locked(shared=True),retention.locked(shared=True,core_lock=True):
            return retention.detail(p.get("id"))
    if kind=="retention-plan":return retention.plan(actor["email"])
    if kind=="retention-preview-delete":return retention.preview_selection(p.get("ids"))
    if kind=="project-names":return [p["name"] for p in core.registry("SELECT name FROM projects") if p["name"] not in core.PROTECTED]
    if kind=="share-providers":return public_share.providers()
    if kind=="public-share-overview":
        with connection() as db:return public_share.domains_overview(db)
    if kind=="project-invites":
        row=core.project_row(p.get("id"))
        with connection() as db:return public_share.list_invites(db,row)
    if kind=="project-showcase":
        row=core.project_row(p.get("id"))
        meta=metadata().get(str(row["id"]),{})
        with connection() as db:return showcase.get_project_config(db,row,project_meta=meta)
    if kind=="showcase-site-settings":
        with connection() as db:return showcase.get_site_settings(db)
    if kind=="system-packages":return system_admin.list_packages(p)
    if kind=="system-services":return system_admin.list_services()
    raise core.CoreError("Unknown read operation",404)


def dispatch(request):
    if request.get("op")=="showcase-catalog":
        projects=core.registry("SELECT id,name,port,path,created_at FROM projects")
        containers=core.containers()
        with connection() as db:
            return showcase.public_catalog(db,projects,containers=containers)
    if request.get("op")=="showcase-visit":
        params=request.get("params",{})
        projects=core.registry("SELECT id,name,port,path,created_at FROM projects")
        containers=core.containers()
        with connection() as db:
            return showcase.record_visit(
                db,
                params.get("slug"),
                params.get("clientIp",""),
                params.get("userAgent",""),
                projects,
                containers=containers,
            )
    if request.get("op")=="showcase-like":
        params=request.get("params",{})
        projects=core.registry("SELECT id,name,port,path,created_at FROM projects")
        containers=core.containers()
        with connection() as db:
            return showcase.record_like(
                db,
                params.get("slug"),
                params.get("clientIp",""),
                params.get("userAgent",""),
                projects,
                containers=containers,
            )
    if request.get("op")=="public-origin":
        params=request.get("params",{})
        with connection() as db:return public_share.origin(db,params.get("host"),params.get("gateway"),params.get("cookie",""))
    if request.get("op")=="public-gate-inspect":
        params=request.get("params",{})
        with connection() as db:return public_share.inspect_gate_invite(db,params.get("host"),params.get("gateway"),params.get("token"),params.get("cookie",""))
    if request.get("op")=="public-gate-redeem":
        params=request.get("params",{})
        with connection() as db:
            res=public_share.redeem_gate_invite(
                db,
                params.get("host"),
                params.get("gateway"),
                params.get("token"),
                params.get("pin",""),
                params.get("clientIp",""),
                params.get("userAgent",""),
                params.get("cookie",""),
            )
        audit("invite-visitor","share.invite.redeemed",res["projectName"],"success",f"Invite '{res['inviteLabel']}'")
        return res
    if request.get("op")=="git-webhook":
        params=request.get("params",{})
        res=git_deploy.verify_and_enqueue_webhook(connection,params)
        audit("github-webhook","git.webhook_deploy",str(params.get("project","")),"success","Queued auto-deploy" if res.get("queued") else str(res.get("reason","Ignored")))
        return res
    actor=session_actor(request.get("session"));operation=request.get("op");p=request.get("params",{})
    if operation=="read":return read(actor,request.get("kind"),p)
    if operation=="submit":
        kind=request.get("kind")
        if kind in ("workspace.grant","workspace.revoke","workspace.delete","workspace.restore","workspace.promote","workspace.db_delete","workspace.db_restore") and time.time()-actor["step_up_at"]>60:raise core.CoreError("Re-authentication required",403)
        if (kind=="git.deploy" and p.get("migrationPlanId") or kind=="git.migration_recover") and time.time()-actor["step_up_at"]>60:raise core.CoreError("Migration approval requires administrator re-authentication",403)
        if kind=="profile.action":
            with connection() as db:
                needs_approval=internal_deploy.requires_deployment_approval(db,core.project_row(p.get("id")),p.get("profileId"),p.get("action"))
            if needs_approval and time.time()-actor["step_up_at"]>60:raise core.CoreError("Deployment approval requires administrator re-authentication",403)
        if kind=="external.deploy":
            with connection() as db:
                needs_approval=external_deploy.requires_approval(db,core.project_row(p.get("id")),p.get("profileId"))
            if needs_approval and time.time()-actor["step_up_at"]>60:raise core.CoreError("External deployment approval requires administrator re-authentication",403)
        if kind in ("external.rollback","remote_db.migrate") and time.time()-actor["step_up_at"]>60:
            raise core.CoreError("Administrator re-authentication required",403)
        return submit(request["session"],actor,kind,p,request.get("key"))
    if operation=="job":return get_job(p.get("id"),actor)
    if operation in ("slack-status","slack-config","slack-test"):
        admin(actor)
        if operation=="slack-status":return slack_alerts.status()
        if operation=="slack-config":
            if time.time()-actor["step_up_at"]>60:raise core.CoreError("Re-authentication required",403)
            result=slack_alerts.save(p)
            audit(actor["email"],"settings.slack.configure","Slack alerts","success","Configuration updated")
            return result
        try:
            result=slack_alerts.test()
        except core.CoreError as exc:
            audit(actor["email"],"settings.slack.test","Slack alerts","error",str(exc))
            raise
        audit(actor["email"],"settings.slack.test","Slack alerts","success","Slack acknowledged test")
        return result
    if operation in ("git-save","git-disconnect","git-test","git-deploy-key-generate","git-deploy-key-delete","git-auto-deploy","git-webhook-secret"):
        admin(actor)
        row=core.project_row(p.get("id"))
        body_params={k:v for k,v in p.items() if k!="id"}
        with connection() as db:
            if operation=="git-save":
                res=git_deploy.save_config(db,actor,row,body_params)
            elif operation=="git-disconnect":
                res=git_deploy.disconnect_config(db,actor,row)
            elif operation=="git-test":
                res=git_deploy.test_connection(db,actor,row,body_params)
            elif operation=="git-deploy-key-generate":
                git_deploy.generate_deploy_key(row)
                res=git_deploy.overview(db,actor,row)
            elif operation=="git-deploy-key-delete":
                git_deploy.delete_deploy_key(db,row)
                res=git_deploy.overview(db,actor,row)
            elif operation=="git-auto-deploy":
                res=git_deploy.set_auto_deploy(db,actor,row,body_params.get("enabled"))
            elif operation=="git-webhook-secret":
                res=git_deploy.rotate_webhook_secret(db,actor,row)
        audit(actor["email"],operation.replace("-","."),row["name"],"success")
        core.clear_cache()
        return res
    if operation in ("profile-create","profile-update","profile-delete","profile-env-set","profile-env-delete"):
        admin(actor)
        row=core.project_row(p.get("id"));project={"id":row["id"],"name":row["name"]}
        body_params={k:v for k,v in p.items() if k not in ("id","profileId","key")}
        reserved={r["domain"] for r in core.registry("SELECT domain FROM projects") if r["domain"]}
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            live=profile_live(row,db)
            env_lives=internal_deploy.env_lives_for_project(db,row["id"],lambda r:profile_live(r,db))
            if operation=="profile-create":
                res=deployment_profiles.create_profile(db,actor["email"],project,live,body_params,reserved,env_lives=env_lives)
                audit_action,audit_detail="deployment.profile_create",f"Profile '{res['name']}' ({res['targetType']}/{res['environment']})"
            elif operation=="profile-update":
                res=deployment_profiles.update_profile(db,project,live,p.get("profileId"),body_params,reserved,env_lives=env_lives)
                audit_action,audit_detail="deployment.profile_update",f"Profile '{res['name']}' fields: {', '.join(sorted(body_params))}"
            elif operation=="profile-delete":
                res=deployment_profiles.delete_profile(db,project,live,p.get("profileId"),body_params.get("confirmName"),env_lives=env_lives)
                audit_action,audit_detail="deployment.profile_delete",res["message"]
            elif operation=="profile-env-set":
                res=deployment_profiles.set_env_var(db,project,live,p.get("profileId"),p.get("key"),body_params.get("value"),body_params.get("secret"),env_lives=env_lives)
                audit_action,audit_detail="deployment.profile_env_set",f"Profile '{res['name']}' variable {p.get('key')}"
            else:
                res=deployment_profiles.delete_env_var(db,project,live,p.get("profileId"),p.get("key"),env_lives=env_lives)
                audit_action,audit_detail="deployment.profile_env_delete",f"Profile '{res['name']}' variable {p.get('key')}"
        audit(actor["email"],audit_action,row["name"],"success",audit_detail)
        return res
    if operation in ("remote-db-create","remote-db-delete","remote-db-test","remote-db-preview"):
        admin(actor)
        row=core.project_row(p.get("id"))
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if operation=="remote-db-create":
                body_params={k:v for k,v in p.items() if k!="id"}
                res=remote_db_migration.create_connection(db,actor["email"],row,body_params)
                audit_action,target_name="remote_db.create",res["name"]
            elif operation=="remote-db-delete":
                res=remote_db_migration.delete_connection(db,row["id"],p.get("connectionId"),p.get("confirmName"))
                audit_action,target_name="remote_db.delete",str(p.get("connectionId"))
            elif operation=="remote-db-test":
                res=remote_db_migration.test_connection(db,row["id"],p.get("connectionId"))
                audit_action,target_name="remote_db.test",res["connection"]["name"]
            else:
                res=remote_db_migration.preview_migration(db,actor["email"],row,p.get("connectionId"),p.get("manifest"))
                audit_action,target_name="remote_db.preview",res["connection"]["name"]
        audit(actor["email"],audit_action,target_name,"success")
        return res
    if operation in ("external-server-scan","external-server-create","external-server-update","external-server-delete","external-server-test"):
        admin(actor)
        if operation=="external-server-scan":
            return external_deploy.scan_host_key(p.get("host"),p.get("port",22))
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if operation=="external-server-create":
                res=external_deploy.create_server(db,actor["email"],p)
                audit_action,target_name="external_server.create",res["name"]
            elif operation=="external-server-update":
                body_params={k:v for k,v in p.items() if k!="serverId"}
                res=external_deploy.update_server(db,p.get("serverId"),body_params)
                audit_action,target_name="external_server.update",res["name"]
            elif operation=="external-server-delete":
                res=external_deploy.delete_server(db,p.get("serverId"),p.get("confirmName"))
                audit_action,target_name="external_server.delete",str(p.get("serverId"))
            else:
                res=external_deploy.test_server(db,p.get("serverId"))
                audit_action,target_name="external_server.test",res["server"]["name"]
        audit(actor["email"],audit_action,target_name,"success")
        return res
    if operation=="project-stage-update":
        admin(actor)
        stage=p.get("stage")
        if stage not in ("production","test"):
            raise core.CoreError("Project stage must be production or test",422)
        row=core.project_row(p.get("id"))
        pid=str(row["id"])
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            existing=db.execute("SELECT data FROM project_metadata WHERE project_id=?",(pid,)).fetchone()
            try:meta_obj=json.loads(existing["data"]) if existing else {}
            except (ValueError,TypeError):meta_obj={}
            if not isinstance(meta_obj,dict):meta_obj={}
            meta_obj["stage"]=stage
            db.execute("INSERT OR REPLACE INTO project_metadata(project_id,data) VALUES (?,?)",(pid,json.dumps(meta_obj)))
        audit(actor["email"],"project.stage_update",row["name"],"success","Tagged as Production" if stage=="production" else "Tagged as Test")
        core.clear_cache()
        return core.project_view(row["name"],metadata())
    if operation=="project-showcase-update":
        admin(actor)
        row=core.project_row(p.get("id"))
        body_params={k:v for k,v in p.items() if k!="id"}
        meta=metadata().get(str(row["id"]),{})
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            res=showcase.update_project_config(db,actor["email"],row,body_params,project_meta=meta)
        audit(actor["email"],"project.showcase_update",row["name"],"success","Listed on showcase" if res["enabled"] else "Hidden from showcase")
        core.clear_cache()
        return res
    if operation=="project-showcase-thumbnail-delete":
        admin(actor)
        row=core.project_row(p.get("id"))
        meta=metadata().get(str(row["id"]),{})
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            res=showcase.delete_thumbnail(db,actor["email"],row,project_meta=meta)
        audit(actor["email"],"project.showcase_thumbnail_delete",row["name"],"success","Removed showcase thumbnail")
        core.clear_cache()
        return res
    if operation=="showcase-site-settings-update":
        admin(actor)
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            res=showcase.update_site_settings(db,actor["email"],p)
        audit(actor["email"],"showcase.site_settings_update",res["host"],"success","Updated showcase site settings")
        return res
    if operation=="share-cloudflare-config":
        admin(actor)
        res=public_share.save_cloudflare_config(p.get("domain"))
        audit(actor["email"],"public_share.cloudflare_config",res["configuredDomain"] or "cleared","success")
        return res
    if operation=="share-tailscale-cert":
        admin(actor)
        res=public_share.provision_tailscale_cert()
        audit(actor["email"],"public_share.tailscale_cert",res["domain"],"success")
        return res
    if operation in ("share-invite-create","share-invite-revoke","share-invite-revoke-all","share-invite-delete","share-invite-clear-inactive"):
        admin(actor)
        row=core.project_row(p.get("id"))
        body_params={k:v for k,v in p.items() if k not in ("id","inviteId")}
        with connection() as db:
            if operation=="share-invite-create":
                res=public_share.create_invite(db,actor["email"],row,body_params)
                audit_action="share.invite.create"
                audit_detail=f"Label '{res['invite']['label']}'"
            elif operation=="share-invite-revoke":
                res=public_share.revoke_invite(db,actor["email"],row,p.get("inviteId"))
                audit_action="share.invite.revoke"
                audit_detail=f"Revoked invite ({res['revokedSessions']} active session(s) terminated)"
            elif operation=="share-invite-revoke-all":
                res=public_share.revoke_all_invites(db,actor["email"],row)
                audit_action="share.invite.revoke_all"
                audit_detail=f"Revoked {res['revokedInvites']} invite(s), {res['revokedSessions']} session(s)"
            elif operation=="share-invite-delete":
                res=public_share.delete_invite(db,actor["email"],row,p.get("inviteId"))
                audit_action="share.invite.delete"
                audit_detail=f"Deleted invite '{res['label']}'"
            else:
                res=public_share.clear_inactive_invites(db,actor["email"],row)
                audit_action="share.invite.clear_inactive"
                audit_detail=f"Cleared {res['deletedInvites']} inactive invite(s)"
        audit(actor["email"],audit_action,row["name"],"success",audit_detail)
        core.clear_cache()
        return res
    if operation=="system-package-plan":
        admin(actor)
        res=system_admin.create_package_plan(connection,actor,p)
        audit(actor["email"],"system.package_plan",f"{res['action']}:{res['package']}","success",f"Plan {res['planId'][:10]}")
        return res
    if operation=="retention-policy-update":
        admin(actor);return retention.update_policy(actor["email"],p)
    if operation=="retention-disable":
        admin(actor);return retention.disable(actor["email"])
    if operation=="retention-metadata":
        admin(actor);return retention.change_metadata(p.get("id"),actor["email"],p.get("changes"))
    if operation=="reveal":
        admin(actor)
        if time.time()-actor["step_up_at"]>60:raise core.CoreError("Re-authentication required",403)
        row=core.db_row(p.get("id"));result=core.credentials(row["id"]);audit(actor["email"],"database.credentials.viewed",f"{row['project']}/{row['engine']}","success");return result
    raise core.CoreError("Unknown worker operation",404)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        _,uid,_=struct.unpack("3i",self.request.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        if uid!=pwd.getpwnam("gyulab-management").pw_uid:return
        try:
            self.request.settimeout(15);line=self.rfile.readline(65537)
            if not line or len(line)>65536:raise core.CoreError("Invalid request",422)
            request=json.loads(line)
            if request.get("op")=="retention-download":
                actor=session_actor(request.get("session"));admin(actor)
                self.request.settimeout(90)
                retention.verify_download(request.get("params",{}).get("id"),actor["email"],self.wfile)
                return
            if request.get('op')=='storage-download':
                actor=session_actor(request.get('session'));admin(actor)
                self.request.settimeout(180)
                params=request.get('params',{})
                row=core.project_row(params.get('id'))
                persistent_storage.stream_download(row,params.get('backupId'),self.wfile)
                audit(actor['email'],'storage.download',row['name'],'success')
                return
            if request.get("op")=="project-export-download":
                actor=session_actor(request.get("session"));admin(actor)
                self.request.settimeout(120)
                exp_id=request.get("params",{}).get("exportId")
                with connection() as db:
                    project_transfer.stream_download(db,exp_id,self.wfile)
                audit(actor["email"],"project.export_download",str(exp_id),"success")
                return
            if request.get("op")=="project-showcase-thumbnail-upload":
                actor=session_actor(request.get("session"));admin(actor)
                params=request.get("params",{})
                size=params.get("size")
                if type(size) is not int or not 1<=size<=showcase.MAX_THUMBNAIL_BYTES:
                    raise core.CoreError("Thumbnail image must be between 1 byte and 3 MB",422)
                self.request.settimeout(60)
                buf=bytearray()
                remaining=size
                while remaining>0:
                    chunk=self.rfile.read(min(65536,remaining))
                    if not chunk:
                        raise core.CoreError("Incomplete thumbnail upload",400)
                    buf.extend(chunk)
                    remaining-=len(chunk)
                row=core.project_row(params.get("id"))
                meta=metadata().get(str(row["id"]),{})
                with connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    res=showcase.save_thumbnail(db,actor["email"],row,bytes(buf),project_meta=meta)
                audit(actor["email"],"project.showcase_thumbnail_upload",row["name"],"success","Uploaded showcase thumbnail")
                core.clear_cache()
                self.wfile.write(json.dumps({"data":res},ensure_ascii=False).encode()+b"\n")
                return
            if request.get("op") in ("project-showcase-thumbnail-read","showcase-public-thumbnail"):
                params=request.get("params",{})
                if request.get("op")=="project-showcase-thumbnail-read":
                    actor=session_actor(request.get("session"));admin(actor)
                    row=core.project_row(params.get("id"))
                    with connection() as db:
                        raw,mime=showcase.read_admin_thumbnail(db,row)
                else:
                    projects=core.registry("SELECT id,name,port,path,created_at FROM projects")
                    containers=core.containers()
                    with connection() as db:
                        raw,mime=showcase.read_public_thumbnail(db,params.get("slug"),projects,containers=containers)
                self.wfile.write(json.dumps({"data":{"contentType":mime,"size":len(raw)}}).encode()+b"\n")
                self.wfile.write(raw)
                self.wfile.flush()
                return
            if request.get("op")=="project-export-upload":
                actor=session_actor(request.get("session"));admin(actor)
                size=request.get("params",{}).get("size")
                if type(size) is not int or not 1<=size<=100*1024*1024:
                    raise core.CoreError("Export bundle size must be between 1 byte and 100 MiB",422)
                self.request.settimeout(180)
                project_transfer.EXPORT_ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
                fd,tmp_path=tempfile.mkstemp(prefix=".upload-",suffix=".tar.gz",dir=str(project_transfer.EXPORT_ROOT))
                try:
                    remaining=size
                    with os.fdopen(fd,"wb") as fh:
                        while remaining>0:
                            chunk=self.rfile.read(min(65536,remaining))
                            if not chunk:
                                raise core.CoreError("Incomplete export bundle upload",400)
                            fh.write(chunk)
                            remaining-=len(chunk)
                    res=project_transfer.register_uploaded_bundle(connection,actor["email"],tmp_path)
                    audit(actor["email"],"project.export_upload",res["projectName"],"success",f"Bundle {res['id']}")
                    response={"data":res}
                finally:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                self.wfile.write(json.dumps(response,ensure_ascii=False).encode()+b"\n")
                return
            response={"data":dispatch(request)}
        except core.CoreError as exc:response={"error":str(exc),"status":exc.status}
        except Exception:response={"error":"Management worker failed safely","status":503}
        self.wfile.write(json.dumps(response,ensure_ascii=False).encode()+b"\n")


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads=True
    request_queue_size=32

    def service_actions(self):
        if not self.jobs_thread.is_alive():
            raise RuntimeError("Job queue thread stopped; systemd must restart the worker")


def main():
    os.umask(0o077);initialize();SOCKET.parent.mkdir(mode=0o750,parents=True,exist_ok=True)
    if SOCKET.exists():
        if not SOCKET.is_socket():raise RuntimeError("Unsafe worker socket")
        SOCKET.unlink()
    with Server(str(SOCKET),Handler) as server:
        os.chown(SOCKET,0,pwd.getpwnam("gyulab-management").pw_gid);SOCKET.chmod(0o660)
        server.jobs_thread=threading.Thread(target=jobs_loop,daemon=True)
        server.jobs_thread.start()
        threading.Thread(target=metrics_loop,daemon=True).start()
        server.serve_forever()


if __name__=="__main__":main()
