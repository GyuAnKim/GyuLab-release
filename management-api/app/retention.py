"""Durable storage policy, inventory, and approved retention operations.

The Core Engine remains the only project/database backup and recovery engine.
Only recognized, trusted artifacts may be removed by retention.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import tarfile
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import core

GIB=1024**3
MIB=1024**2
DAY=86400
STATE=Path("/var/lib/gyulab/management")
DB=STATE/"retention.db"
QUARANTINE=STATE/"retention-trash"
TEMP=STATE/"retention-temp"
JOB_DB=STATE/"jobs.db"
DB_BACKUPS=Path("/var/lib/gyulab/databases/backups")
DB_DELETED=Path("/var/lib/gyulab/databases/deleted")
PROJECT_DELETED=Path("/var/lib/gyulab/deleted")
LEGACY_DELETED=Path("/srv/backups")
WORKSPACE_DELETED=Path("/var/lib/gyulab/workspace-deleted")
PROTECTED_BACKUP_ROOTS=(Path("/var/lib/gyulab/management-deployments"),Path("/var/lib/gyulab/phase9-runs"),Path("/srv/databases/backups"))
LOCK=Path("/run/lock/gyulab-retention.lock")
PROVISION_LOCK=Path("/run/lock/gyulab-provision.lock")
SAFE_ID=re.compile(r"[A-Za-z0-9_-]{1,200}")
DEFAULT={
    "retentionDays":{"deleted":7,"applicationLogs":3,"dockerLogs":3,"nginxAccess":3,
                     "errorLogs":7,"systemLogs":7,"deploymentLogs":14,"securityAudit":30},
    "temporaryHours":24,
    "backups":{"daily":3,"weekly":2,"monthly":1,"preDeploymentMax":2,
               "preDeploymentDays":3,"preDeletionDays":7,"manualDays":7},
    "limits":{"backupsBytes":20*GIB,"recycleBytes":5*GIB,"logsBytes":3*GIB,
              "buildCacheBytes":10*GIB,"containerLogBytes":30*1024**2,"targetFreeBytes":50*GIB},
    "diskThresholds":[70,80,90,95],
}


def initial_policy_for_capacity(total_bytes):
    """Scale new-install storage limits from the legacy 256 GiB profile.

    Existing saved policies are never recalculated by this function.
    """
    if type(total_bytes) is not int or total_bytes <= 0:
        raise ValueError("Invalid disk capacity")
    limits = dict(DEFAULT["limits"])
    for key in ("backupsBytes", "recycleBytes", "logsBytes", "buildCacheBytes", "targetFreeBytes"):
        legacy = DEFAULT["limits"][key]
        scaled = (legacy * total_bytes // (256 * GIB) // MIB) * MIB
        limits[key] = min(legacy, max(MIB, scaled))
    return {**DEFAULT, "limits": limits}


def insert_initial_policy(db, total_bytes):
    db.execute("INSERT OR IGNORE INTO policy(id,value,revision) VALUES (1,?,1)",
               (json.dumps(initial_policy_for_capacity(total_bytes)),))


@contextmanager
def connect():
    with closing(sqlite3.connect(DB,timeout=15)) as db,db:
        db.row_factory=sqlite3.Row
        yield db


@contextmanager
def locked(shared=False, core_lock=False):
    path=PROVISION_LOCK if core_lock else LOCK
    with path.open("a") as file:
        try:
            fcntl.flock(file, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX)|fcntl.LOCK_NB)
        except BlockingIOError:
            raise core.CoreError("Another backup, recovery, or storage operation is in progress",409) from None
        yield


def initialize():
    for path in (STATE,QUARANTINE,TEMP):
        path.mkdir(mode=0o700,parents=True,exist_ok=True)
        if path.is_symlink() or path.stat().st_uid!=0 or path.stat().st_mode&0o077:
            raise RuntimeError("Unsafe retention state directory")
    with connect() as db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS policy(id INTEGER PRIMARY KEY CHECK(id=1),value TEXT NOT NULL,
            revision INTEGER NOT NULL,enabled INTEGER NOT NULL DEFAULT 0,approved_at REAL,approved_by TEXT);
        CREATE TABLE IF NOT EXISTS artifacts(
            id TEXT PRIMARY KEY,kind TEXT NOT NULL,project TEXT NOT NULL,engine TEXT,target_id TEXT,
            path TEXT NOT NULL,created REAL NOT NULL,size INTEGER NOT NULL,checksum TEXT,
            state TEXT NOT NULL,pinned INTEGER NOT NULL DEFAULT 0,override_expires REAL,
            tiers TEXT NOT NULL DEFAULT '[]',backup_class TEXT NOT NULL,last_seen REAL NOT NULL,
            trash_path TEXT,error TEXT,deleted_at REAL,reference TEXT,fingerprint TEXT);
        CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY,revision INTEGER NOT NULL,actor TEXT NOT NULL,
            created REAL NOT NULL,expires REAL NOT NULL,digest TEXT NOT NULL,result TEXT NOT NULL,used INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,started REAL NOT NULL,finished REAL,
            kind TEXT NOT NULL,result TEXT NOT NULL,actor TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY,timestamp REAL NOT NULL,actor TEXT NOT NULL,
            action TEXT NOT NULL,target TEXT NOT NULL,result TEXT NOT NULL,details TEXT NOT NULL);
        """)
        if db.execute("SELECT 1 FROM policy WHERE id=1").fetchone() is None:
            insert_initial_policy(db, shutil.disk_usage("/").total)
    DB.chmod(0o600)
    # Keep the Core registry's historical rows and references intact, while
    # marking removed files so the original API no longer advertises them.
    if core.REGISTRY.is_file():
        with locked(core_lock=True):
            with closing(sqlite3.connect(core.REGISTRY,timeout=15)) as db,db:
                for table in ("database_backups","database_deletions"):
                    cols={r[1] for r in db.execute(f"PRAGMA table_info({table})")}
                    if cols and "retention_deleted_at" not in cols:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN retention_deleted_at REAL")


def policy():
    with connect() as db:
        row=db.execute("SELECT * FROM policy WHERE id=1").fetchone()
    return {"policy":json.loads(row["value"]),"revision":row["revision"],"automaticEnabled":bool(row["enabled"]),
            "approvedAt":datetime.fromtimestamp(row["approved_at"],timezone.utc).isoformat() if row["approved_at"] else None,
            "approvedBy":row["approved_by"]}


def audit(actor,action,target,result="success",details=""):
    with connect() as db:
        db.execute("INSERT INTO audit VALUES (?,?,?,?,?,?,?)",
                   (secrets.token_hex(16),time.time(),actor,action,str(target)[:180],result,str(details)[:500]))


def update_policy(actor,changes):
    current=policy()
    value=current["policy"]
    if not isinstance(changes,dict) or set(changes)-set(DEFAULT):
        raise core.CoreError("Unknown retention policy fields",422)
    for key,new in changes.items():
        if isinstance(DEFAULT[key],dict):
            if not isinstance(new,dict) or set(new)-set(DEFAULT[key]):
                raise core.CoreError("Unknown retention policy fields",422)
            value[key]={**value[key],**new}
        else:
            value[key]=new
    for key in ("retentionDays","backups"):
        if any(type(v) is not int or not 1<=v<=3650 for v in value[key].values()):
            raise core.CoreError("Retention days and backup counts must be positive integers",422)
    if type(value["temporaryHours"]) is not int or not 1<=value["temporaryHours"]<=8760:
        raise core.CoreError("Invalid temporary retention",422)
    if any(type(n) is not int or n<1024**2 or n>shutil.disk_usage("/").total for n in value["limits"].values()):
        raise core.CoreError("Storage limits must be integer byte values within disk capacity",422)
    thresholds=value["diskThresholds"]
    if not isinstance(thresholds,list) or len(thresholds)!=4 or any(type(n) is not int for n in thresholds) or thresholds!=sorted(set(thresholds)) or not 50<=thresholds[0]<thresholds[-1]<=99:
        raise core.CoreError("Use four increasing disk thresholds",422)
    with locked():
        with connect() as db:
            if db.execute("UPDATE policy SET value=?,revision=revision+1,enabled=0,approved_at=NULL,approved_by=NULL WHERE id=1 AND revision=?",
                          (json.dumps(value),current["revision"])).rowcount!=1:
                raise core.CoreError("Policy changed concurrently; refresh and retry",409)
    audit(actor,"retention.policy.update","policy",details="Automatic cleanup disabled pending new dry-run approval")
    return policy()


def trusted_directory(path,root):
    if path.parent!=root or not (SAFE_ID.fullmatch(path.name) or re.fullmatch(r"\.(?:work|restore)-[A-Za-z0-9_-]+",path.name)):
        return False
    try:
        for parent in (root,path):
            info=parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:
                return False
        return path.resolve()==path
    except OSError:
        return False


def file_inventory(path):
    """Physical size and fingerprint; unsafe links/special files fail closed."""
    items={}
    signature=hashlib.sha256()
    for directory,dirs,files in os.walk(path,followlinks=False):
        dirs.sort();files.sort()
        for name in (*dirs,*files):
            child=Path(directory)/name
            info=child.lstat()
            if info.st_uid!=0 or info.st_mode&0o022 or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise ValueError("Unsafe file or permission in artifact")
            signature.update(f"{child.relative_to(path)}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}".encode())
            if stat.S_ISREG(info.st_mode):
                items[(info.st_dev,info.st_ino)]=info.st_blocks*512
    return items,signature.hexdigest()


def timestamp(value,fallback):
    try:
        parsed=datetime.fromisoformat(str(value).replace("Z","+00:00"))
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
    except (ValueError,TypeError,OverflowError):
        return fallback


def observed(identity,kind,project,engine,target,path,created,checksum,backup_class,reference=None,complete=True,root=None):
    root=root or path.parent
    state="available";size=0;fingerprint=""
    if not path.exists():state="missing"
    elif not trusted_directory(path,root):state="protected"
    elif not complete:state="incomplete"
    else:
        try:
            files,fingerprint=file_inventory(path);size=sum(files.values())
        except (OSError,ValueError):
            state="protected"
    return {"id":identity,"kind":kind,"project":project,"engine":engine,"target_id":str(target or ""),
            "path":str(path),"created":created,"size":size,"checksum":checksum,"backup_class":backup_class,
            "state":state,"reference":reference,"fingerprint":fingerprint}


def discover():
    now=time.time();items=[]
    deletions=core.registry("SELECT * FROM database_deletions WHERE retention_deleted_at IS NULL")
    safety_ids={row["backup_id"] for row in deletions}
    for row in core.registry("SELECT * FROM database_backups WHERE retention_deleted_at IS NULL"):
        identity=row["id"];root=DB_BACKUPS/row["engine"];path=root/identity
        if row["engine"] not in core.ENGINE_VERSIONS or Path(row["backup_path"])!=path:
            continue
        items.append(observed(identity,"database",row["project_name"],row["engine"],row["database_id"],path,
            timestamp(row["completed_at"] or row["created_at"],now),row["checksum"],
            "preDeletion" if identity in safety_ids else "manual",complete=row["status"]=="completed" and (path/"COMPLETE").is_file(),root=root))
    for row in deletions:
        identity=row["id"];path=DB_DELETED/identity
        if Path(row["archive_path"])!=path:continue
        items.append(observed("recycle-db:"+identity,"recycleDatabase",row["project_name"],row["engine"],identity,path,
            timestamp(row["completed_at"] or row["created_at"],now),None,"deleted",row["backup_id"],
            complete=row["status"]=="completed" and (path/"metadata.json").is_file(),root=DB_DELETED))
    core.clear_cache()
    for row in core.project_backups():
        path=core.PROJECT_BACKUPS/row["id"].removeprefix("project:")
        items.append(observed(row["id"],"project",row["projectName"],None,row["targetId"],path,
            timestamp(row["createdAt"],now),row["checksumSha256"],"manual",root=core.PROJECT_BACKUPS))
    for folder in core.PROJECT_BACKUPS.iterdir() if core.PROJECT_BACKUPS.is_dir() else ():
        if not ("-redeploy-" in folder.name or "-rollback-safety-" in folder.name):
            continue
        if not trusted_directory(folder,core.PROJECT_BACKUPS):continue
        try:
            record=json.loads((folder/"registry.json").read_text())
            checksum=(folder/"project.sha256").read_text().split()[0]
            tag=(folder/"rollback-image.txt").read_text().strip()
            items.append(observed("deployment:"+folder.name,"deployment",record["name"],None,record["id"],folder,
                folder.stat().st_mtime,checksum,"preDeployment",tag,complete=(folder/"COMPLETE").is_file(),root=core.PROJECT_BACKUPS))
        except (OSError,ValueError,KeyError,IndexError):
            continue
    for root in (PROJECT_DELETED,LEGACY_DELETED):
        if not root.is_dir():continue
        for folder in root.iterdir():
            if not re.fullmatch(r"[a-z][a-z0-9-]{1,39}-deleted-[0-9]{8}-[0-9]{6}-[A-Za-z0-9]+",folder.name):
                continue
            try:
                if folder.is_symlink() or not folder.is_dir():continue
                if root==LEGACY_DELETED and not trusted_directory(folder,root):
                    items.append(observed("legacy-recycle:"+folder.name,"recycleProject",folder.name.split("-deleted-")[0],None,"",folder,
                        folder.stat().st_mtime,None,"deleted",root=root))
                    continue
                info_path=folder/"registry.json"
                if info_path.is_symlink() or not info_path.is_file():continue
                info=json.loads(info_path.read_text())
                prefix="recycle-project:" if root==PROJECT_DELETED else "legacy-recycle:"
                items.append(observed(prefix+folder.name,"recycleProject",info["name"],None,info.get("id"),folder,
                    folder.stat().st_mtime,None,"deleted",complete=(folder/"project").is_dir(),root=root))
            except (OSError,ValueError,KeyError):continue
    for folder in WORKSPACE_DELETED.iterdir() if WORKSPACE_DELETED.is_dir() else ():
        if not re.fullmatch(r"[a-f0-9]{10}-[a-f0-9]{12}",folder.name) or not trusted_directory(folder,WORKSPACE_DELETED):continue
        try:
            info=json.loads((folder/"metadata.json").read_text())
            kind="recycleWorkspaceDatabase" if info.get("kind")=="developmentDatabase" else "recycleWorkspace"
            prefix="recycle-workspace-db:" if kind=="recycleWorkspaceDatabase" else "recycle-workspace:"
            items.append(observed(prefix+folder.name,kind,info["project"],info.get("engine"),info["projectId"],folder,
                info["created"],info["sha256"],"deleted",complete=(folder/"COMPLETE").is_file(),root=WORKSPACE_DELETED))
        except (OSError,ValueError,KeyError):continue
    for root in (TEMP,core.PROJECT_BACKUPS):
        if not root.is_dir():continue
        for folder in root.iterdir():
            if folder.is_dir() and not folder.is_symlink() and (root==TEMP or re.fullmatch(r"\.(?:work|restore)-[A-Za-z0-9_-]+",folder.name)):
                items.append(observed("temporary:"+("core-" if root==core.PROJECT_BACKUPS else "")+folder.name,
                    "temporary","",None,"",folder,folder.stat().st_mtime,None,"temporary",root=root))
    with connect() as db:
        for item in items:
            db.execute("""INSERT INTO artifacts(id,kind,project,engine,target_id,path,created,size,checksum,state,backup_class,last_seen,reference,fingerprint)
                VALUES (:id,:kind,:project,:engine,:target_id,:path,:created,:size,:checksum,:state,:backup_class,:last_seen,:reference,:fingerprint)
                ON CONFLICT(id) DO UPDATE SET size=excluded.size,checksum=excluded.checksum,
                state=CASE WHEN artifacts.state IN ('deleted','deleting','delete_failed') THEN artifacts.state ELSE excluded.state END,
                last_seen=excluded.last_seen,reference=excluded.reference,fingerprint=excluded.fingerprint,
                backup_class=CASE WHEN excluded.backup_class='preDeletion' AND artifacts.backup_class='manual' THEN 'preDeletion' ELSE artifacts.backup_class END
                """,{**item,"last_seen":now})
        db.execute("UPDATE artifacts SET state='missing' WHERE last_seen<? AND state IN ('available','incomplete')",(now,))
    return items


def classify(identity,backup_class,tiers=()):
    with connect() as db:
        db.execute("UPDATE artifacts SET backup_class=?,tiers=? WHERE id=? AND state='available'",
                   (backup_class,json.dumps(list(tiers)),identity))


def mark_new(ids,backup_class,tiers=()):
    # Call only after the Core command has completed and released its lock.
    try:
        with locked(),locked(core_lock=True):
            discover()
            for identity in ids:classify(identity,backup_class,tiers)
    except (core.CoreError,OSError,sqlite3.Error):
        audit("system","retention.classify","backup","error","New backup retained under default safe classification")


def expiration(rows,configuration,now):
    rules=configuration["backups"];deleted=configuration["retentionDays"]["deleted"];result={}
    groups={}
    for row in rows:
        if row["state"]!="available":continue
        if row["backup_class"] in ("scheduled","preDeployment"):
            groups.setdefault((row["kind"],row["project"],row["engine"],row["target_id"]),[]).append(row)
    keep=set()
    for group in groups.values():
        group.sort(key=lambda r:(r["created"],r["id"]),reverse=True)
        for tier in ("daily","weekly","monthly"):
            keep.update(r["id"] for r in [r for r in group if tier in json.loads(r["tiers"])][:rules[tier]] )
        deployments=[r for r in group if r["backup_class"]=="preDeployment"]
        keep.update(r["id"] for r in deployments[:rules["preDeploymentMax"]])
    for row in rows:
        if row["pinned"]:result[row["id"]]=None;continue
        if row["override_expires"] is not None:result[row["id"]]=row["override_expires"];continue
        kind=row["backup_class"]
        if kind=="scheduled":result[row["id"]]=None if row["id"] in keep else now
        elif kind=="preDeployment":result[row["id"]]=min(row["created"]+rules["preDeploymentDays"]*DAY,now if row["id"] not in keep else float("inf"))
        elif kind=="deleted":result[row["id"]]=row["created"]+deleted*DAY
        elif kind=="temporary":result[row["id"]]=row["created"]+configuration["temporaryHours"]*3600
        else:result[row["id"]]=row["created"]+rules["preDeletionDays" if kind=="preDeletion" else "manualDays"]*DAY
    return result


def dependency(row,rows):
    from . import db_migration
    if row.get("project") and db_migration.blocked(row["project"]):return "Project has an unresolved migration recovery journal"
    if row["state"] not in ("available","delete_failed"):return "Artifact is not a completed trusted backup"
    if row["kind"]=="database":
        if any(r["kind"]=="recycleDatabase" and r["reference"]==row["id"] and r["state"]!="deleted" for r in rows):
            return "Referenced by a database recovery record"
    if row["kind"] in ("database","recycleDatabase"):
        for journal in Path("/var/lib/gyulab/databases/recovery").glob("*.json"):
            try:
                if journal.is_symlink() or journal.stat().st_size>1024*1024:
                    return "Unresolved database recovery journal requires attention"
                content=journal.read_text()
                if row["id"] in content or row["path"] in content or row["target_id"] and row["target_id"] in content:
                    return "Referenced by an unresolved database recovery operation"
            except OSError:
                return "Unresolved database recovery journal requires attention"
    if row["kind"]=="recycleProject":
        if any(r["kind"]=="recycleDatabase" and r["project"]==row["project"] and r["state"]!="deleted" for r in rows):
            return "Required by a recoverable database of this project"
    if row["kind"]=="deployment":
        if not re.fullmatch(r"gyulab-rollback/[a-z][a-z0-9-]{1,39}:[A-Za-z0-9_-]+",row["reference"] or ""):
            return "Unrecognized rollback image reference"
        if not row["reference"].startswith("gyulab-rollback/"+row["project"]+":"):
            return "Rollback image identity mismatch"
        from . import project_rollback
        if Path(row["path"]).name in project_rollback.protected_backup_names(row["project"],keep=2):
            return "Protected active rollback snapshot (current + 2 previous versions retained)"
        image=core.command(["docker","image","inspect","--format","{{.Id}}",row["reference"]],required=False)
        if image.returncode==0:
            running=core.command(["docker","ps","-a","--filter","ancestor="+image.stdout.strip(),"--format","{{.ID}}"],required=False)
            if running.returncode or running.stdout.strip():
                return "Rollback image is used by an existing container"
    return None


def rows():
    with connect() as db:return [dict(r) for r in db.execute("SELECT * FROM artifacts ORDER BY created DESC,id")]


def public(row,expires,now,block=None):
    return {"id":row["id"],"targetType":row["kind"],"projectName":row["project"],"engine":row["engine"],
        "targetId":row["target_id"],"createdAt":datetime.fromtimestamp(row["created"],timezone.utc).isoformat(),
        "sizeBytes":row["size"],"checksumSha256":row["checksum"],"state":row["state"],"backupClass":row["backup_class"],
        "tiers":json.loads(row["tiers"]),"pinned":bool(row["pinned"]),"expiresAt":datetime.fromtimestamp(expires,timezone.utc).isoformat() if expires is not None else None,
        "expired":expires is not None and expires<=now,"blockedReason":block,"error":row["error"]}


def catalog(filters=None,refresh=True):
    if refresh:discover()
    now=time.time();records=rows();expires=expiration(records,policy()["policy"],now);filters=filters or {}
    result=[public(r,expires[r["id"]],now,dependency(r,records)) for r in records]
    for key,field in (("kind","targetType"),("class","backupClass"),("project","projectName"),("engine","engine"),("state","state")):
        if filters.get(key):result=[i for i in result if i[field]==filters[key]]
    if filters.get("pinned") in (True,False):result=[i for i in result if i["pinned"]==filters["pinned"]]
    if filters.get("expired") in (True,False):result=[i for i in result if i["expired"]==filters["expired"]]
    if filters.get("q"):
        query=str(filters["q"])[:200].lower();result=[i for i in result if query in (i["id"]+" "+i["projectName"]+" "+str(i["engine"])).lower()]
    sort=filters.get("sort","createdAt");order=filters.get("order","desc")
    if sort not in ("createdAt","sizeBytes","projectName","expiresAt") or order not in ("asc","desc"):
        raise core.CoreError("Invalid backup sort",422)
    result.sort(key=lambda r:(r[sort] is not None,r[sort] if r[sort] is not None else ""),reverse=order=="desc")
    return result


def detail(identity):
    found=next((item for item in catalog() if item["id"]==identity),None)
    if not found:raise core.CoreError("Backup not found",404)
    return found


def change_metadata(identity,actor,changes):
    if not isinstance(changes,dict) or not changes or set(changes)-{"pinned","expiresAt"}:
        raise core.CoreError("Invalid backup metadata fields",422)
    with locked(),locked(core_lock=True):
        discover()
        with connect() as db:
            row=db.execute("SELECT * FROM artifacts WHERE id=? AND state='available'",(identity,)).fetchone()
            if not row:raise core.CoreError("Completed backup not found",404)
            pinned=changes.get("pinned",bool(row["pinned"]))
            if type(pinned) is not bool:raise core.CoreError("Invalid pin value",422)
            expiry=row["override_expires"]
            if "expiresAt" in changes:
                expiry=changes["expiresAt"]
                if expiry is not None:
                    try:
                        parsed=datetime.fromisoformat(str(expiry).replace("Z","+00:00"))
                        if parsed.tzinfo is None:raise ValueError()
                        expiry=parsed.timestamp()
                        if not time.time()<expiry<time.time()+3650*DAY:raise ValueError()
                    except (ValueError,OverflowError,TypeError):raise core.CoreError("Use a future ISO 8601 expiry",422) from None
            db.execute("UPDATE artifacts SET pinned=?,override_expires=? WHERE id=?",(int(pinned),expiry,identity))
        audit(actor,"backup.metadata.update",identity,details=f"Pinned={pinned}; expiry override changed={'expiresAt' in changes}")
        return detail(identity)


def physical_bytes(roots):
    seen=set();size=0
    for root in roots:
        if not root.exists():continue
        for directory,dirs,files in os.walk(root,followlinks=False):
            dirs[:]=[d for d in dirs if not (Path(directory)/d).is_symlink()]
            for name in files:
                try:
                    info=(Path(directory)/name).lstat()
                    key=(info.st_dev,info.st_ino)
                    if stat.S_ISREG(info.st_mode) and key not in seen:
                        seen.add(key);size+=info.st_blocks*512
                except OSError:pass
    return size


def disk_status(configuration=None):
    configuration=configuration or policy()["policy"]
    disk=shutil.disk_usage("/")
    percent=round(disk.used/disk.total*100,2)
    stage=sum(percent>=point for point in configuration["diskThresholds"])
    return {"totalBytes":disk.total,"usedBytes":disk.used,"availableBytes":disk.free,"usedPercent":percent,
            "warningStage":stage,"targetFreeBytes":configuration["limits"]["targetFreeBytes"],
            "targetFreeBreached":disk.free<configuration["limits"]["targetFreeBytes"]}


def storage_status():
    configuration=policy()["policy"]
    limits=configuration["limits"]
    protected=physical_bytes(PROTECTED_BACKUP_ROOTS)
    backup=physical_bytes([core.PROJECT_BACKUPS,DB_BACKUPS,QUARANTINE,*PROTECTED_BACKUP_ROOTS])
    recycle=physical_bytes([PROJECT_DELETED,DB_DELETED,LEGACY_DELETED,WORKSPACE_DELETED])
    logs=physical_bytes([Path("/var/log"),Path("/var/lib/docker/containers")])
    docker=core.command(["docker","system","df","--format","{{json .}}"],required=False)
    build_cache=None;build_bytes=None
    for line in docker.stdout.splitlines():
        try:
            item=json.loads(line)
            if item.get("Type")=="Build Cache":
                build_cache=item.get("Size")
                match=re.fullmatch(r"([0-9.]+)\s*(B|kB|KB|MB|GB|TB)",str(build_cache))
                if match:build_bytes=int(float(match[1])*{"B":1,"kB":1000,"KB":1000,"MB":1000**2,"GB":1000**3,"TB":1000**4}[match[2]])
        except ValueError:pass
    return {**disk_status(configuration),"backups":{"usedBytes":backup,"protectedInfrastructureBytes":protected,"limitBytes":limits["backupsBytes"],"remainingBytes":max(0,limits["backupsBytes"]-backup)},
            "recycle":{"usedBytes":recycle,"limitBytes":limits["recycleBytes"]},
            "logs":{"usedBytes":logs,"limitBytes":limits["logsBytes"]},
            "dockerBuildCache":{"size":build_cache,"usedBytes":build_bytes,"limitBytes":limits["buildCacheBytes"]}}


def plan(actor,store=True):
    with locked(),locked(core_lock=True):
        items=catalog();configuration=policy();now=time.time()
        eligible=[i for i in items if i["expired"] and not i["pinned"] and not i["blockedReason"]]
        blocked=[i for i in items if i["expired"] and i["blockedReason"]]
        from . import retention_infra
        eligible_ids={item["id"] for item in eligible}
        linked={}
        for row in rows():
            if row["id"] not in eligible_ids:continue
            for directory,_,files in os.walk(row["path"],followlinks=False):
                for filename in files:
                    try:
                        info=(Path(directory)/filename).lstat()
                        if not stat.S_ISREG(info.st_mode):continue
                        key=(info.st_dev,info.st_ino)
                        count,_,_=linked.get(key,(0,info.st_nlink,info.st_blocks*512))
                        linked[key]=(count+1,info.st_nlink,info.st_blocks*512)
                    except OSError:continue
        reclaimable=sum(size for count,links,size in linked.values() if count>=links)
        result={"policyRevision":configuration["revision"],"automaticEnabled":configuration["automaticEnabled"],
                "eligible":eligible,"blocked":blocked,"estimatedBytes":reclaimable,
                "storage":storage_status(),"infrastructure":retention_infra.preview(configuration["policy"]),"createdAt":core.iso()}
        if store:
            pid=secrets.token_urlsafe(24);digest=hashlib.sha256(json.dumps(sorted((i["id"],i["sizeBytes"]) for i in eligible)).encode()).hexdigest()
            with connect() as db:db.execute("INSERT INTO plans VALUES (?,?,?,?,?,?,?,0)",(pid,configuration["revision"],actor,now,now+1800,digest,json.dumps(result)))
            result["planId"]=pid;result["expiresInSeconds"]=1800
            audit(actor,"retention.dry_run",pid,details=f"{len(eligible)} eligible artifacts")
        return result


def approve(actor,plan_id,confirmation):
    if confirmation!="ENABLE AUTOMATIC CLEANUP":raise core.CoreError("Explicit automatic cleanup approval required",422)
    current=policy()
    with connect() as db:
        row=db.execute("SELECT * FROM plans WHERE id=? AND used=0 AND expires>?",(plan_id,time.time())).fetchone()
    if not row or row["revision"]!=current["revision"] or row["actor"]!=actor:
        raise core.CoreError("Run a fresh dry-run as this administrator",409)
    fresh=plan(actor,store=False)
    fresh_digest=hashlib.sha256(json.dumps(sorted((i["id"],i["sizeBytes"]) for i in fresh["eligible"])).encode()).hexdigest()
    if fresh_digest!=row["digest"]:raise core.CoreError("Cleanup inventory changed; run a fresh dry-run",409)
    from . import retention_infra
    with locked(),locked(core_lock=True):
        if policy()["revision"]!=current["revision"]:
            raise core.CoreError("Policy changed; run another dry-run",409)
        retention_infra.configure(current["policy"])
        with connect() as db:
            db.execute("UPDATE plans SET used=1 WHERE id=?",(plan_id,))
            db.execute("UPDATE policy SET enabled=1,approved_at=?,approved_by=? WHERE id=1 AND revision=?",
                       (time.time(),actor,current["revision"]))
    audit(actor,"retention.automatic.approve",plan_id)
    return policy()


def disable(actor):
    with locked():
        with connect() as db:db.execute("UPDATE policy SET enabled=0 WHERE id=1")
    audit(actor,"retention.automatic.disable","policy")
    return policy()


def registry_mark(row):
    if row["kind"] not in ("database","recycleDatabase"):return
    table="database_backups" if row["kind"]=="database" else "database_deletions"
    identity=row["id"] if row["kind"]=="database" else row["target_id"]
    with closing(sqlite3.connect(core.REGISTRY,timeout=15)) as db,db:
        db.execute(f"UPDATE {table} SET retention_deleted_at=? WHERE id=?",(time.time(),identity))


def remove_artifact(row,actor):
    path=Path(row["path"])
    if row["state"]=="delete_failed" and row["trash_path"]:
        trash=Path(row["trash_path"])
        if trash.parent!=QUARANTINE or not trusted_directory(trash,QUARANTINE):
            raise core.CoreError("Unsafe failed-removal record",409)
    else:
        if not trusted_directory(path,path.parent):raise core.CoreError("Artifact path is no longer trusted",409)
        _,fingerprint=file_inventory(path)
        if fingerprint!=row["fingerprint"]:raise core.CoreError("Artifact changed; refresh inventory",409)
        trash=QUARANTINE/secrets.token_hex(20)
        with connect() as db:
            db.execute("UPDATE artifacts SET state='deleting',trash_path=?,error=NULL WHERE id=?",(str(trash),row["id"]))
        try:
            os.replace(path,trash)
        except OSError:
            with connect() as db:db.execute("UPDATE artifacts SET state='available',trash_path=NULL,error=? WHERE id=?",("Could not stage removal",row["id"]))
            raise core.CoreError("Backup removal could not be staged",409) from None
    try:
        if row["kind"]=="deployment":
            tag=row["reference"]
            existing=core.command(["docker","image","inspect",tag],required=False)
            if existing.returncode==0:
                # Never force-remove shared images or running containers.
                core.command(["docker","image","rm",tag])
        registry_mark(row)
        shutil.rmtree(trash)
        with connect() as db:
            db.execute("UPDATE artifacts SET state='deleted',deleted_at=?,trash_path=NULL,error=NULL WHERE id=?",
                       (time.time(),row["id"]))
        core.clear_cache()
        audit(actor,"backup.permanent_delete",row["id"],details=f"Released artifact, catalog bytes {row['size']}")
        return {"id":row["id"],"result":"deleted","estimatedBytes":row["size"]}
    except Exception:
        with connect() as db:
            db.execute("UPDATE artifacts SET state='delete_failed',error=? WHERE id=?",("Removal incomplete; retry requires administrator confirmation",row["id"]))
        audit(actor,"backup.permanent_delete",row["id"],"error","Artifact quarantined for safe retry")
        return {"id":row["id"],"result":"delete_failed"}


def reconcile_interrupted():
    with connect() as db:
        interrupted=db.execute("SELECT * FROM artifacts WHERE state='deleting'").fetchall()
        for row in interrupted:
            trash=Path(row["trash_path"] or "/")
            source=Path(row["path"])
            if trash.parent==QUARANTINE and trash.exists() and not source.exists():
                db.execute("UPDATE artifacts SET state='delete_failed',error=? WHERE id=?",("Interrupted staged removal; retry required",row["id"]))
            elif source.exists() and not trash.exists():
                db.execute("UPDATE artifacts SET state='available',trash_path=NULL,error=? WHERE id=?",("Interrupted before file removal",row["id"]))
            elif trash.parent==QUARANTINE and not trash.exists() and not source.exists():
                registry_mark(dict(row))
                db.execute("UPDATE artifacts SET state='deleted',deleted_at=?,trash_path=NULL,error=NULL WHERE id=?",(time.time(),row["id"]))


def delete_selected(actor,ids,confirmation,permanent,pinned_confirmation=None,early_confirmation=None,automatic=False):
    if not isinstance(ids,list) or not ids or len(ids)>200 or any(not isinstance(i,str) or len(i)>220 for i in ids):
        raise core.CoreError("Supply between 1 and 200 backup IDs",422)
    if len(ids)!=len(set(ids)):raise core.CoreError("Duplicate backup identities",422)
    if not automatic and (confirmation!="DELETE BACKUPS" or permanent!="PERMANENT DELETE"):
        raise core.CoreError("Explicit permanent deletion confirmation required",422)
    with locked(),locked(core_lock=True):
        if automatic and not policy()["automaticEnabled"]:
            raise core.CoreError("Automatic deletion is disabled",409)
        reconcile_interrupted();discover()
        records=rows();by_id={r["id"]:r for r in records}
        now=time.time();expires=expiration(records,policy()["policy"],now)
        selected=[]
        for identity in ids:
            row=by_id.get(identity)
            if not row:raise core.CoreError("Backup not found",404)
            if row["state"]=="deleted":
                selected.append(row);continue
            if row["pinned"] and (automatic or pinned_confirmation!="DELETE PINNED BACKUPS"):
                raise core.CoreError("Pinned backup requires independent administrator confirmation",409)
            if expires[identity] is None or expires[identity]>now:
                if automatic or early_confirmation!="DELETE UNEXPIRED BACKUPS":
                    raise core.CoreError("Unexpired backup requires independent administrator confirmation",409)
            block=dependency(row,records)
            if block:raise core.CoreError(block,409)
            selected.append(row)
        result=[]
        for row in selected:
            result.append({"id":row["id"],"result":"already_deleted"} if row["state"]=="deleted" else remove_artifact(row,actor))
        return {"items":result,"failed":sum(i["result"]=="delete_failed" for i in result)}


def preview_selection(ids):
    if not isinstance(ids,list) or not ids or len(ids)>200 or any(not isinstance(i,str) for i in ids):
        raise core.CoreError("Supply backup IDs",422)
    with locked(shared=True),locked(shared=True,core_lock=True):
        discover();records=rows();selected=[r for r in records if r["id"] in ids]
        if len({r["id"] for r in selected})!=len(set(ids)):raise core.CoreError("Backup not found",404)
        now=time.time();expires=expiration(records,policy()["policy"],now)
        items=[public(r,expires[r["id"]],now,dependency(r,records)) for r in selected]
        files={}
        for row in selected:
            if row["state"]!="available" or dependency(row,records):continue
            for directory,_,names in os.walk(row["path"],followlinks=False):
                for name in names:
                    info=(Path(directory)/name).lstat()
                    if not stat.S_ISREG(info.st_mode):continue
                    key=(info.st_dev,info.st_ino)
                    count,_,_=files.get(key,(0,info.st_nlink,info.st_blocks*512))
                    files[key]=(count+1,info.st_nlink,info.st_blocks*512)
        return {"items":items,"estimatedReclaimableBytes":sum(size for count,links,size in files.values() if count>=links)}


def cleanup(actor,automatic=False,confirmation=""):
    configuration=policy()
    if automatic and not configuration["automaticEnabled"]:
        return {"skipped":"Automatic deletion awaits administrator approval"}
    if not automatic and confirmation!="DELETE EXPIRED BACKUPS":
        raise core.CoreError("Confirm expired backup cleanup",422)
    preview=plan(actor,store=False)
    # Each candidate is revalidated under both locks; blocked resources are never forced.
    result=[]
    for item in preview["eligible"]:
        try:
            deleted=delete_selected(actor,[item["id"]],"DELETE BACKUPS","PERMANENT DELETE",automatic=automatic)
            result.extend(deleted["items"])
        except core.CoreError as exc:
            result.append({"id":item["id"],"result":"skipped","reason":str(exc)})
    audit(actor,"retention.cleanup","expired",details=f"{sum(i['result']=='deleted' for i in result)} deleted")
    return {"items":result,"blocked":preview["blocked"]}


def capacity_guard(operation,params):
    configuration=policy()["policy"]
    status=disk_status(configuration)
    stage=status["warningStage"]
    action=params.get("action")
    growth=operation in ("project.create","db.create","db.backup","db.restore","db.recover","backup.project_restore","retention.backup_create","retention.restore","deployment.rollback","git.deploy","project.git_rollback") or operation=="project.action" and action in ("backup","redeploy","rollback")
    destructive=operation in ("db.delete","project.delete","db.reset")
    if stage>=3 and growth or stage>=4 and destructive:
        raise core.CoreError("Storage pressure restricts disk-growing or backup-dependent operations",409)
    if operation in ("db.backup","retention.backup_create") or operation=="project.action" and action=="backup":
        if physical_bytes([core.PROJECT_BACKUPS,DB_BACKUPS,QUARANTINE,*PROTECTED_BACKUP_ROOTS])>=configuration["limits"]["backupsBytes"]:
            raise core.CoreError("Backup storage limit reached; run a retention dry-run",409)


def verify_download(identity,actor,stream):
    # The lock is held for the entire socket stream, preventing removal
    # while an archive is being downloaded.
    with locked(shared=True),locked(shared=True,core_lock=True):
        discover()
        row=next((r for r in rows() if r["id"]==identity),None)
        if not row or row["state"]!="available" or row["kind"] not in ("database","project","deployment"):
            raise core.CoreError("Completed downloadable backup not found",404)
        path=Path(row["path"])
        if not trusted_directory(path,path.parent):raise core.CoreError("Unsafe backup path",409)
        file_inventory(path)
        verify_file=None
        if row["kind"]=="database":
            verify_file=path/{"postgres":"database.dump","mysql":"database.sql.gz","mongodb":"database.archive.gz"}[row["engine"]]
        elif row["kind"]=="project":verify_file=path/"backup.tar.gz"
        elif row["kind"]=="deployment":verify_file=path/"project.tar.gz"
        if verify_file is not None:
            with verify_file.open("rb") as file:
                if hashlib.file_digest(file,"sha256").hexdigest()!=row["checksum"]:
                    raise core.CoreError("Backup checksum mismatch",409)
        filename=re.sub(r"[^A-Za-z0-9_.-]","-",identity)+".tar"
        stream.write(json.dumps({"data":{"filename":filename}}).encode()+b"\n")
        stream.flush()
        try:
            with tarfile.open(fileobj=stream,mode="w|") as archive:archive.add(path,arcname=path.name,recursive=True)
            audit(actor,"backup.download",identity)
        except Exception:
            audit(actor,"backup.download",identity,"error","Download interrupted")
            return


def create_backup(actor,params,backup_class="manual",tiers=()):
    kind=params.get("targetType")
    identity=params.get("targetId")
    if kind not in ("project","database") or not isinstance(identity,str):raise core.CoreError("Specify a registered project or database",422)
    capacity_guard("retention.backup_create",params)
    if kind=="project":
        project=core.project_row(identity)
        previous={r["id"] for r in core.project_backups()}
        core.cli("backup",project["name"],confirmation=project["name"])
        core.clear_cache()
        created=[r["id"] for r in core.project_backups() if r["id"] not in previous and r["projectName"]==project["name"]]
    else:
        database=core.db_row(identity)
        previous={r["id"] for r in core.registry("SELECT id FROM database_backups WHERE database_id=?",(database["id"],))}
        core.cli("db","backup",database["project"],database["engine"])
        created=[r["id"] for r in core.registry("SELECT id FROM database_backups WHERE database_id=? AND status='completed'",(database["id"],)) if r["id"] not in previous]
    if len(created)!=1:raise core.CoreError("Could not identify the completed Core backup",503)
    mark_new(created,backup_class,tiers)
    audit(actor,"backup.create",created[0],details=backup_class)
    return detail(created[0])


def restore_backup(actor,identity,confirmation):
    with locked():
        discover()
        row=next((r for r in rows() if r["id"]==identity and r["state"]=="available"),None)
        if not row:raise core.CoreError("Recoverable backup not found",404)
        from . import db_migration
        if row.get("project"):db_migration.ensure_ready(row["project"])
        if row["kind"]=="database":
            if confirmation!=f"{row['project']}/{row['engine']}":raise core.CoreError("Confirm project and database engine",422)
            core.cli("db","restore",row["project"],row["engine"],identity,confirmation=confirmation)
        elif row["kind"]=="recycleDatabase":
            if confirmation!=f"{row['project']}/{row['engine']}":raise core.CoreError("Confirm project and database engine",422)
            core.cli("db","recover-deleted",row["target_id"],confirmation=confirmation)
            if row["engine"]=="mysql":
                from . import mysql_console
                mysql_console.sync()
            elif row["engine"]=="mongodb":
                from . import mongo_console
                mongo_console.sync()
        elif row["kind"] in ("project","recycleProject") and not identity.startswith("legacy-recycle:"):
            if confirmation!=row["project"]:raise core.CoreError("Confirm project name",422)
            if not trusted_directory(Path(row["path"]),Path(row["path"]).parent):raise core.CoreError("Unsafe recovery path",409)
            core.cli("restore",row["path"],confirmation=confirmation)
        elif row["kind"]=="deployment":
            from . import project_rollback
            if confirmation!=row["project"]:raise core.CoreError("Confirm project name",422)
            project_rollback.rollback(core.project_row(row["target_id"]),Path(row["path"]).name)
        else:raise core.CoreError("This artifact cannot be restored through this operation",409)
        core.clear_cache()
        audit(actor,"backup.restore",identity)
        return {"id":identity,"restored":True}


def deduplicate():
    saved=0;groups={}
    with locked(),locked(core_lock=True):
        discover()
        for row in rows():
            if row["state"]!="available" or not row["checksum"] or row["kind"] not in ("database","project","deployment"):
                continue
            path=Path(row["path"])
            if row["kind"]=="database":name={"postgres":"database.dump","mysql":"database.sql.gz","mongodb":"database.archive.gz"}[row["engine"]]
            elif row["kind"]=="project":name="backup.tar.gz"
            else:name="project.tar.gz"
            file=path/name
            if not file.is_file() or file.is_symlink():continue
            info=file.stat();key=(row["checksum"],info.st_size,info.st_dev)
            original=groups.get(key)
            if not original:
                groups[key]=file;continue
            if original.stat().st_ino==info.st_ino:continue
            with original.open("rb") as first,file.open("rb") as second:
                if hashlib.file_digest(first,"sha256").hexdigest()!=row["checksum"] or hashlib.file_digest(second,"sha256").hexdigest()!=row["checksum"]:continue
            temporary=path/(".dedup-"+secrets.token_hex(8))
            try:
                os.link(original,temporary)
                os.replace(temporary,file)
                if info.st_nlink==1:saved+=info.st_blocks*512
            finally:temporary.unlink(missing_ok=True)
        discover()
    return saved


def audit_entries():
    with connect() as db:
        return [{"id":r["id"],"timestamp":datetime.fromtimestamp(r["timestamp"],timezone.utc).isoformat(),
                 "actor":r["actor"],"action":r["action"],"targetType":"backup","targetName":r["target"],
                 "result":r["result"],"details":r["details"]} for r in db.execute("SELECT * FROM audit ORDER BY timestamp DESC LIMIT 500")]


def scheduled():
    started=time.time();identity=secrets.token_hex(16);result={"backups":[],"cleanup":None}
    configuration=policy()
    try:
        if configuration["automaticEnabled"]:
            result["cleanup"]=cleanup("system",automatic=True)
            from . import retention_infra
            result["infrastructure"]=retention_infra.cleanup(configuration["policy"])
        else:
            result["dryRun"]=plan("system",store=False)
        disk=disk_status(configuration["policy"])
        if disk["warningStage"]>=2 or disk["targetFreeBreached"]:
            result["backupsSkipped"]="Storage pressure threshold reached"
        else:
            calendar=datetime.now().astimezone()
            tiers=["daily"]
            if calendar.weekday()==6:tiers.append("weekly")
            if calendar.day==1:tiers.append("monthly")
            targets=[("project",str(r["id"])) for r in core.registry("SELECT id,name FROM projects WHERE deployment_status='deployed'") if r["name"] not in core.PROTECTED]
            targets.extend(("database",str(r["id"])) for r in core.registry("SELECT id FROM databases WHERE status='active'"))
            for kind,target in targets:
                # One scheduled copy per target per local calendar day. The same
                # immutable file may count toward daily, weekly, and monthly tiers.
                day_start=calendar.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
                if any(r["kind"]==kind and r["target_id"]==target and r["backup_class"]=="scheduled" and r["created"]>=day_start and r["state"]=="available" for r in rows()):
                    continue
                try:result["backups"].append(create_backup("system",{"targetType":kind,"targetId":target},"scheduled",tiers))
                except (core.CoreError,OSError,sqlite3.Error) as exc:
                    result["backups"].append({"targetId":target,"error":str(exc)[:150]})
    finally:
        with connect() as db:db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?)",
            (identity,started,time.time(),"daily",json.dumps(result),"system"))
        audit("system","retention.scheduled",identity,details="Daily maintenance completed")
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("initialize","scheduled","dry-run","approve"))
    parser.add_argument("--plan")
    args=parser.parse_args()
    os.umask(0o077)
    initialize()
    if args.action=="scheduled":scheduled()
    elif args.action=="dry-run":print(json.dumps(plan("local-root"),indent=2))
    elif args.action=="approve":
        if not args.plan:raise SystemExit("Supply the reviewed dry-run --plan ID")
        confirmation=input("Type ENABLE AUTOMATIC CLEANUP to approve the reviewed retention policy: ")
        print(json.dumps(approve("local-root",args.plan,confirmation),indent=2))


if __name__=="__main__":main()
