"""Approved infrastructure retention, with no Docker volume/container pruning."""
import gzip
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path

from . import core

STATE=Path("/var/lib/gyulab/management")
SECURITY=Path("/var/log/gyulab-security")
CONFIG_BACKUP=STATE/"retention-config-backups"


def write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    mode=0o644
    if path.exists():
        if path.is_symlink() or path.stat().st_uid!=0:raise core.CoreError("Unsafe infrastructure configuration")
        mode=path.stat().st_mode&0o777
        CONFIG_BACKUP.mkdir(mode=0o700,exist_ok=True)
        backup=CONFIG_BACKUP/(str(path).strip("/").replace("/","_")+".original")
        if not backup.exists():shutil.copy2(path,backup)
    fd,temp=tempfile.mkstemp(prefix=".gyulab-retention-",dir=path.parent)
    with os.fdopen(fd,"wb") as file:
        file.write(data);os.fchmod(file.fileno(),mode);file.flush();os.fsync(file.fileno())
    os.replace(temp,path)


def configure(policy):
    days=policy["retentionDays"];limits=policy["limits"]
    nginx=""
    for pattern,count in (("/var/log/nginx/*access*.log",days["nginxAccess"]),("/var/log/nginx/*error*.log",days["errorLogs"])):
        nginx+=f"""{pattern} {{
    daily
    rotate {count}
    maxage {count}
    missingok
    notifempty
    compress
    delaycompress
    create 0640 www-data adm
    sharedscripts
    postrotate
        /usr/sbin/nginx -s reopen >/dev/null 2>&1 || true
    endscript
}}
"""
    with tempfile.NamedTemporaryFile(mode="w",delete=False) as test:
        test.write(nginx);test_path=Path(test.name)
    try:
        core.command(["logrotate","--debug",str(test_path)])
    finally:test_path.unlink(missing_ok=True)
    journal=f"[Journal]\nMaxRetentionSec={days['systemLogs']}day\nSystemMaxUse={limits['logsBytes']//2}\nMaxFileSec=1day\n"
    # Docker only applies default rotation options to newly created containers.
    # Persist the configuration; never restart Docker or recreate live services here.
    docker_path=Path("/etc/docker/daemon.json")
    config=json.loads(docker_path.read_text()) if docker_path.exists() else {}
    if config.get("log-driver","json-file") not in ("json-file","local"):
        raise core.CoreError("Existing Docker logging driver requires administrator review",409)
    config.setdefault("log-driver","json-file")
    config.setdefault("log-opts",{})
    config["log-opts"].update({"max-size":str(limits["containerLogBytes"]//3),"max-file":"3"})
    docker_data=(json.dumps(config,indent=2)+"\n").encode()
    with tempfile.NamedTemporaryFile(delete=False) as test:
        test.write(docker_data);test_path=Path(test.name)
    try:
        core.command(["dockerd","--validate","--config-file",str(test_path)])
    finally:test_path.unlink(missing_ok=True)
    updates={
        Path("/etc/logrotate.d/nginx"):nginx.encode(),
        Path("/etc/systemd/journald.conf.d/gyulab-retention.conf"):journal.encode(),
        docker_path:docker_data,
    }
    # Apply logging to the managed app template and project Compose files.
    # These edits take effect at the next independently authorized recreation.
    import yaml
    compose_paths=[Path("/srv/templates/fastapi/compose.yaml")]
    compose_paths.extend(Path(row["path"])/"compose.yaml" for row in core.registry("SELECT name,path FROM projects")
                         if row["name"] not in core.PROTECTED and Path(row["path"])==Path("/srv/projects")/row["name"])
    for path in compose_paths:
        if not path.is_file() or path.is_symlink() or path.stat().st_uid!=0 or path.stat().st_mode&0o022:continue
        compose=yaml.safe_load(path.read_text());service=compose.get("services",{}).get("app")
        if not isinstance(service,dict):continue
        existing=service.get("logging") or {}
        if existing.get("driver","json-file") not in ("json-file","local"):continue
        service["logging"]={"driver":existing.get("driver","json-file"),
            "options":{**(existing.get("options") or {}),"max-size":str(limits["containerLogBytes"]//3),"max-file":"3"}}
        updates[path]=yaml.safe_dump(compose,sort_keys=False).encode()
    previous={}
    try:
        for path,data in updates.items():
            previous[path]=(path.read_bytes(),path.stat().st_mode&0o777) if path.exists() else None
            write(path,data)
    except BaseException:
        for path,snapshot in previous.items():
            if snapshot is None:path.unlink(missing_ok=True)
            else:
                write(path,snapshot[0]);path.chmod(snapshot[1])
        raise


def storage_size(path):
    try:return sum(p.stat().st_blocks*512 for p in path.rglob("*") if p.is_file() and not p.is_symlink())
    except OSError:return 0


def rotated_logs(days):
    now=time.time();result=[]
    root=Path("/var/log/nginx")
    if not root.is_dir():return result
    for file in root.iterdir():
        if file.is_symlink() or not file.is_file():continue
        name=file.name
        if ".log." not in name:continue
        category="nginxAccess" if "access" in name else "errorLogs" if "error" in name else None
        if category and file.stat().st_mtime<now-days[category]*86400:
            result.append(file)
    return result


def preview(policy):
    days=policy["retentionDays"]
    files=rotated_logs(days)
    counts={}
    with closing(sqlite3.connect(f"file:{STATE/'jobs.db'}?mode=ro",uri=True)) as db:
        counts["workerAudit"]=db.execute("SELECT count(*) FROM audit WHERE timestamp<?",(time.time()-days["securityAudit"]*86400,)).fetchone()[0]
        counts["deploymentJobs"]=db.execute("SELECT count(*) FROM jobs WHERE finished<? AND status IN ('succeeded','failed')",(time.time()-days["deploymentLogs"]*86400,)).fetchone()[0]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deployments'").fetchone():
            counts["deploymentHistoryLogs"]=db.execute("SELECT count(*) FROM deployments WHERE finished_at IS NOT NULL AND finished_at<? AND status!='building'",(time.time()-days["deploymentLogs"]*86400,)).fetchone()[0]
    with closing(sqlite3.connect("file:/var/lib/gyulab-management/auth.db?mode=ro",uri=True)) as db:
        counts["authenticationAudit"]=db.execute("SELECT count(*) FROM audit WHERE timestamp<?",(time.time()-days["securityAudit"]*86400,)).fetchone()[0]
    docker=core.command(["docker","ps","-aq"],required=False).stdout.splitlines()
    unbounded=0
    for identity in docker:
        config=core.command(["docker","inspect","--format","{{json .HostConfig.LogConfig}}",identity],required=False)
        try:
            value=json.loads(config.stdout);opts=value.get("Config",{})
            if not opts.get("max-size") or not opts.get("max-file"):unbounded+=1
        except ValueError:unbounded+=1
    return {"expiredLogFiles":[{"name":p.name,"bytes":p.stat().st_blocks*512} for p in files],
            "expiredSqliteRows":counts,"existingContainersWithoutRotation":unbounded,
            "dockerAgeLimitation":"Docker-managed log files are never manually truncated; size rotation applies on container creation."}


def security_archive(days):
    SECURITY.mkdir(mode=0o700,exist_ok=True)
    now=datetime.now().astimezone()
    complete=True
    for offset in range(1,days+1):
        start=(now-timedelta(days=offset)).replace(hour=0,minute=0,second=0,microsecond=0)
        end=start+timedelta(days=1);path=SECURITY/(start.strftime("%Y-%m-%d")+".log.gz")
        if path.exists():continue
        result=core.command(["journalctl","--no-pager","--quiet","--since",start.strftime("%Y-%m-%d %H:%M:%S"),
            "--until",end.strftime("%Y-%m-%d %H:%M:%S"),"-u","ssh.service","-u","sshd.service",
            "+","SYSLOG_IDENTIFIER=sudo","+", "SYSLOG_IDENTIFIER=sshd"],required=False,timeout=90)
        if result.returncode==0:
            fd,temp=tempfile.mkstemp(dir=SECURITY,prefix=".security-")
            os.close(fd)
            with gzip.open(temp,"wb") as stream:stream.write(result.stdout.encode())
            os.replace(temp,path)
        else:complete=False
    cutoff=(now-timedelta(days=days)).date()
    for path in SECURITY.glob("????-??-??.log.gz"):
        try:
            date=datetime.strptime(path.name[:10],"%Y-%m-%d").date()
            if path.is_file() and not path.is_symlink() and date<cutoff:path.unlink()
        except ValueError:continue
    return complete


def prune_sqlite(days):
    now=time.time()
    with closing(sqlite3.connect(STATE/"jobs.db",timeout=15)) as db,db:
        audit=db.execute("DELETE FROM audit WHERE timestamp<?",(now-days["securityAudit"]*86400,)).rowcount
        jobs=db.execute("DELETE FROM jobs WHERE finished<? AND status IN ('succeeded','failed')",(now-days["deploymentLogs"]*86400,)).rowcount
        dep_cutoff=now-days["deploymentLogs"]*86400
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='webhook_deliveries'").fetchone():
            db.execute("DELETE FROM webhook_deliveries WHERE received_at<?",(dep_cutoff,))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deployments'").fetchone():
            db.execute("DELETE FROM deployments WHERE finished_at IS NOT NULL AND finished_at<? AND status='failed'",(dep_cutoff,))
            db.execute("UPDATE deployments SET logs='[\"[Deployment logs expired per 14-day retention policy]\"]' WHERE finished_at IS NOT NULL AND finished_at<? AND status!='building'",(dep_cutoff,))
    # The authentication database is owned by the unprivileged API account.
    code="""import sys
from app import auth
with auth.connect() as db:
    count=db.execute("DELETE FROM audit WHERE timestamp<?",(float(sys.argv[1]),)).rowcount
print(count)
"""
    auth=core.command(["runuser","-u","gyulab-management","--","/opt/gyulab-management/venv/bin/python","-c",code,
        str(now-days["securityAudit"]*86400)],required=False)
    return {"workerAudit":audit,"jobs":jobs,"authenticationAudit":int(auth.stdout.strip()) if auth.returncode==0 and auth.stdout.strip().isdigit() else None}


def cleanup(policy):
    from . import retention
    days=policy["retentionDays"];limits=policy["limits"]
    security_ok=security_archive(days["securityAudit"])
    removed=[]
    for path in rotated_logs(days):
        try:
            path.unlink();removed.append(path.name)
        except OSError:continue
    if security_ok:
        core.command(["journalctl","--rotate"],required=False)
        core.command(["journalctl",f"--vacuum-time={days['systemLogs']}d",f"--vacuum-size={limits['logsBytes']//2}"],required=False)
    else:retention.audit("system","retention.journal","logs","error","Security export incomplete; journal vacuum skipped")
    sqlite_result=prune_sqlite(days)
    try:
        with retention.locked(core_lock=True):
            core.command(["docker","builder","prune","--force","--filter",f"until={policy['temporaryHours']}h",
                          "--keep-storage",str(limits["buildCacheBytes"])],timeout=120,required=False)
    except core.CoreError:
        pass
    dedup=retention.deduplicate()
    with retention.connect() as db:
        db.execute("DELETE FROM audit WHERE timestamp<?",(time.time()-days["securityAudit"]*86400,))
        db.execute("DELETE FROM plans WHERE expires<?",(time.time()-86400,))
    retention.audit("system","retention.logs.cleanup","logs",details=f"{len(removed)} expired rotated log files; {sqlite_result}; deduplicated {dedup} bytes")
    return {"expiredLogsRemoved":removed,"sqlite":sqlite_result,"deduplicatedBytes":dedup}
