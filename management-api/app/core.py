"""Root-worker adapter for the existing GyuLab CLI and protected registry."""
import importlib.util
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import tarfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

REGISTRY = Path("/var/lib/gyulab/registry.db")
PROJECT_BACKUPS = Path("/var/lib/gyulab/backups")
ENGINE_VERSIONS = {"postgres":"17", "mysql":"8.4", "mongodb":"8.0"}
PROTECTED = {"admin","api","main","portfolio","postgres","mysql","mongodb","ns","server","db","monitor","storage","staging","test","ai","default","pgadmin","phpmyadmin","mongo-express","adminer"}
CLI = Path("/usr/local/bin")
SCRIPTS = Path("/srv/scripts")


class CoreError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def iso(value=None):
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            return ""
    return datetime.now(timezone.utc).isoformat() if value is None else ""


def valid_project(name):
    if not isinstance(name,str) or not re.fullmatch(r"[a-z][a-z0-9-]{1,39}",name) or name in PROTECTED:
        raise CoreError("Invalid or reserved project name",422)
    return name


def valid_engine(engine):
    if engine not in ENGINE_VERSIONS:
        raise CoreError("Unsupported database engine",422)
    return engine


def registry(sql, params=()):
    with closing(sqlite3.connect(f"file:{REGISTRY}?mode=ro",uri=True,timeout=5)) as db:
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        return [dict(row) for row in db.execute(sql,params)]


def project_row(identity):
    rows=registry("SELECT * FROM projects WHERE name=? OR CAST(id AS TEXT)=?",(str(identity),str(identity)))
    if len(rows)!=1:
        raise CoreError("Project not found",404)
    valid_project(rows[0]["name"])
    return rows[0]


def db_row(identity):
    rows=registry("SELECT d.*,p.name AS project FROM databases d JOIN projects p ON p.id=d.project_id WHERE CAST(d.id AS TEXT)=?",(str(identity),))
    if not rows:
        raise CoreError("Database not found",404)
    valid_project(rows[0]["project"]);valid_engine(rows[0]["engine"])
    return rows[0]


def command(args, data=None, timeout=30, required=True):
    try:
        result=subprocess.run([str(v) for v in args], input=data,text=True,capture_output=True,timeout=timeout)
    except subprocess.TimeoutExpired:
        raise CoreError("Core command timed out; inspect its recovery state before retrying",503) from None
    if required and result.returncode:
        lines=(result.stderr+"\n"+result.stdout).splitlines()
        safe=next((x.strip() for x in reversed(lines) if x.startswith(("Error:","[ERROR]","Operation refused:","Another ","Operation cancelled","RuntimeError: Project ","Unsafe project","Project is not deployed","No running app container","Application is not running","Registry path mismatch"))), "Core operation failed; consult the protected server log")
        raise CoreError(redact(safe)[:250],409)
    return result


def cli(name,*args,confirmation=None):
    if name not in {"create","manage","db","backup","delete","redeploy","restore","registry"}:
        raise CoreError("Unsupported command",422)
    return command([CLI / f"gyulab-{name}",*args],data=(confirmation+"\n") if confirmation else "",timeout=1800)


def redact(value, passwords=()):
    for password in passwords:
        if password:
            value=value.replace(password,"[redacted]")
    value=re.sub(r"(?i)(password|passwd|token|secret|api[_-]?key|authorization)(\s*[=:]\s*)[^\s,;]+",r"\1\2[redacted]",value)
    value=re.sub(r"(?i)([a-z][a-z0-9+.-]*://)[^\s/@]+:[^\s/@]+@",r"\1[redacted]@",value)
    return value


def secrets_for(project=None):
    values=[]
    for row in registry("SELECT d.credential_path FROM databases d JOIN projects p ON p.id=d.project_id"+(" WHERE p.name=?" if project else ""),(project,) if project else ()):
        path=Path(row["credential_path"])
        if path.parent==Path("/var/lib/gyulab/databases/credentials") and path.is_file() and not path.is_symlink():
            try: values.append(json.loads(path.read_text()).get("password",""))
            except (OSError,ValueError): pass
    return values


_cache={}


def cached(key,seconds,fn):
    now=time.monotonic()
    if key in _cache and now-_cache[key][0]<seconds:
        return _cache[key][1]
    value=fn();_cache[key]=(now,value);return value


def clear_cache():
    _cache.clear()


def containers():
    def load():
        rows=[]
        fmt='{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.State}}\t{{.Status}}\t{{.Ports}}\t{{.Networks}}'
        for line in command(["docker","ps","-a","--format",fmt]).stdout.splitlines():
            fields=line.split("\t")
            if len(fields)!=7: continue
            identity,name,image,state,status,ports,networks=fields
            project=next((p["name"] for p in registry("SELECT name FROM projects") if name==f"gyulab-{p['name']}-app-1"),None)
            role="app" if project or name=="gyulab-api" else "database" if name in ENGINE_VERSIONS else "system"
            rows.append({"id":identity,"name":name,"image":image,"projectName":project,"role":role,"state":"running" if state=="running" else "stopped" if state=="exited" else "degraded","health":"healthy" if state=="running" and "unhealthy" not in status else "down" if state=="exited" else "degraded","ports":[p.strip() for p in ports.split(",") if p],"networks":[n for n in networks.split(",") if n],"cpuPercent":0,"memoryMb":0,"memoryLimitMb":0,"uptime":status,"startedAt":"","logs":[]})
        return rows
    return cached("containers",5,load)


def docker_stats():
    def load():
        result=command(["docker","stats","--no-stream","--format","{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"],timeout=12,required=False)
        stats={}
        def mb(size):
            match=re.match(r"\s*([\d.]+)\s*(GiB|MiB|KiB|B|GB|MB|kB)",size)
            if not match:return 0
            return round(float(match[1])*{"GiB":1024,"MiB":1,"KiB":1/1024,"B":1/1048576,"GB":1000,"MB":1,"kB":1/1000}[match[2]],1)
        for line in result.stdout.splitlines():
            parts=line.split("\t")
            if len(parts)==3:
                usage=parts[2].split("/");stats[parts[0]]=(float(parts[1].rstrip("%") or 0),mb(usage[0]),mb(usage[-1]))
        return stats
    return cached("stats",15,load)


def live_databases():
    rows=registry("""SELECT d.*,p.name project,c.network_name,c.status connection_status FROM databases d JOIN projects p ON p.id=d.project_id LEFT JOIN database_connections c ON c.database_id=d.id ORDER BY p.name,d.engine""")
    by_name={c["name"]:c for c in containers()}
    results=[]
    for row in rows:
        backup=registry("SELECT completed_at,status,backup_path FROM database_backups WHERE database_id=? AND retention_deleted_at IS NULL ORDER BY created_at DESC LIMIT 1",(row["id"],))
        network=row["network_name"] or f"gyulab-{row['project']}-db"
        app=by_name.get(f"gyulab-{row['project']}-app-1",{}); engine=by_name.get(row["engine"],{})
        attached=row["connection_status"]=="attached" and network in app.get("networks",[]) and network in engine.get("networks",[])
        state="failed" if row["status"]=="failed" or row["connection_status"] in ("failed","attaching","detaching") or row["connection_status"]=="attached" and not attached else "active" if attached else "detached" if row["status"]=="active" else "recovering"
        sessions,size=database_measurements(row)
        results.append({"id":str(row["id"]),"projectId":str(row["project_id"]),"projectName":row["project"],"engine":row["engine"],"version":ENGINE_VERSIONS[row["engine"]],"databaseName":row["database_name"],"host":row["host"],"port":row["port"],"networkName":network,"attached":attached,"status":state,"connectionHealth":"healthy" if attached else "maintenance" if state=="detached" else "degraded","envPrefix":f"GYULAB_{row['engine'].upper()}_","maskedUsername":"••••••","maskedPassword":"••••••••","maskedUrl":"[protected]","activeSessions":sessions,"sizeMb":size,"lastBackupAt":iso(backup[0]["completed_at"]) if backup and backup[0]["completed_at"] else None,"backupVerified":bool(backup and backup[0]["status"]=="completed" and (Path(backup[0]["backup_path"])/"COMPLETE").is_file()),"lastVerifiedAt":iso(row["updated_at"])})
    return results


def database_measurements(row):
    def load():
        import sys
        sys.path.insert(0,str(SCRIPTS)) if str(SCRIPTS) not in sys.path else None
        from database_safety import pg_query,mysql_query,mongo_query,validate_identity
        db,username,engine=row["database_name"],row["username"],row["engine"]
        try:
            validate_identity(row["project"],engine,db,username)
            if engine=="postgres":
                output=pg_query("postgres",f"SELECT count(*)||'|'||pg_database_size('{db}') FROM pg_stat_activity WHERE datname='{db}' OR usename='{username}';").split("|")
            elif engine=="mysql":
                output=mysql_query(f"SELECT (SELECT count(*) FROM information_schema.PROCESSLIST WHERE DB='{db}' OR USER='{username}'),(SELECT COALESCE(SUM(DATA_LENGTH+INDEX_LENGTH),0) FROM information_schema.TABLES WHERE TABLE_SCHEMA='{db}');").split("\t")
            else:
                script = """const t=conn.getDB(DB_NAME);const ops=admin.aggregate([{$currentOp:{allUsers:true,idleConnections:true}},{$match:{$or:[{"effectiveUsers.user":USER_NAME,"effectiveUsers.db":DB_NAME},{ns:{$regex:DB_REGEX}}]}}]).toArray();print(JSON.stringify([ops.length,t.stats().storageSize]));"""
                script=script.replace("DB_NAME",json.dumps(db)).replace("USER_NAME",json.dumps(username)).replace("DB_REGEX",json.dumps("^"+db+r"[.]"))
                output=json.loads(mongo_query(script))
            return int(output[0]),round(int(output[1])/1048576,2)
        except Exception:
            return -1,0 # unknown, never treated as a safe zero by a mutation
    return cached(f"db:{row['id']}",20,load)


def databases(include_deleted=True):
    active=live_databases()
    if not include_deleted:return active
    for row in registry("""SELECT x.*,p.id project_id FROM database_deletions x JOIN projects p ON p.name=x.project_name WHERE x.status='completed' AND x.retention_deleted_at IS NULL AND NOT EXISTS(SELECT 1 FROM database_recoveries r WHERE r.deletion_id=x.id AND r.status='completed') AND NOT EXISTS(SELECT 1 FROM databases d WHERE d.project_id=p.id AND d.engine=x.engine) ORDER BY x.created_at DESC"""):
        active.append({"id":"deleted:"+row["id"],"projectId":str(row["project_id"]),"projectName":row["project_name"],"engine":row["engine"],"version":ENGINE_VERSIONS[row["engine"]],"databaseName":row["database_name"],"host":row["engine"],"port":{"postgres":5432,"mysql":3306,"mongodb":27017}[row["engine"]],"networkName":f"gyulab-{row['project_name']}-db","attached":False,"status":"deleted","connectionHealth":"down","envPrefix":f"GYULAB_{row['engine'].upper()}_","maskedUsername":"••••••","maskedPassword":"••••••","maskedUrl":"[protected]","activeSessions":0,"sizeMb":0,"lastBackupAt":None,"backupVerified":True,"lastVerifiedAt":iso(row["completed_at"]),"deletedAt":iso(row["completed_at"]),"deletionId":row["id"]})
    return active


def cert_expiry():
    def load():
        r=command(["openssl","x509","-in","/etc/gyulab/pki/certs/gyulab.crt","-noout","-enddate"],required=False)
        try:return datetime.strptime(r.stdout.strip().split("=",1)[1],"%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc).isoformat()
        except (ValueError,IndexError):return ""
    return cached("cert",60,load)


def projects(metadata=None):
    items=[]; dbs=live_databases(); inventory={c["name"]:c for c in containers()}; stats=docker_stats()
    for row in registry("SELECT * FROM projects ORDER BY port"):
        name=row["name"]; container=inventory.get(f"gyulab-{name}-app-1",{}); cpu,mem,limit=stats.get(container.get("name"),(0,0,0))
        attached=[dict(d,databaseId=d["id"]) for d in dbs if d["projectName"]==name]
        state="deploying" if row["deployment_status"]=="provisioning" else "error" if row["deployment_status"]=="failed" else container.get("state","stopped")
        meta=(metadata or {}).get(str(row["id"]),{})
        latest=next((b for b in project_backups() if b["projectName"]==name),None)
        exposure=meta.get("publicExposure")
        stage=meta.get("stage") if meta.get("stage") in ("production","test") else "production"
        items.append({"id":str(row["id"]),"name":name,"displayName":name,"description":meta.get("description",""),"stage":stage,"status":state,"framework":meta.get("framework","FastAPI"),"runtime":meta.get("runtime","Python"),"domain":row["domain"],"visibility":"public" if exposure else "private","publicExposure":exposure,"internalPort":8000,"hostPort":row["port"],"containerName":container.get("name",f"gyulab-{name}-app-1"),"imageTag":container.get("image",""),"networkName":f"gyulab-{name}_default","httpsEnabled":Path(f"/etc/nginx/sites-enabled/gyulab-{name}").exists(),"certExpiresAt":cert_expiry(),"cpuPercent":cpu,"memoryMb":mem,"memoryLimitMb":limit,"uptimeSeconds":0,"lastDeployedAt":iso(row["updated_at"]),"createdAt":iso(row["created_at"]),"gitBranch":meta.get("gitBranch",""),"gitCommit":meta.get("gitCommit",""),"repoUrl":meta.get("repoUrl"),"databases":attached,"envVars":[{"key":d["envPrefix"]+key,"maskedValue":"••••••","source":"injected","engine":d["engine"]} for d in attached if d["attached"] for key in ("HOST","PORT","DATABASE","USERNAME","PASSWORD","URL")],"lastBackupAt":latest["createdAt"] if latest else None,"backupVerified":bool(latest and latest["verified"]),"tags":[stage,"public" if exposure else "private"]})
        items[-1]["canRollback"]=bool(meta.get("rollbackBackupId"))
    return items


def project_view(identity, metadata=None):
    name=project_row(identity)["name"]
    return next(p for p in projects(metadata) if p["name"]==name)


def database_view(identity):
    result=next((b for b in databases() if b["id"]==str(identity)),None)
    if result is None: raise CoreError("Database not found",404)
    return result


def project_backups():
    def load():
        results=[]
        if not PROJECT_BACKUPS.is_dir():return results
        for folder in PROJECT_BACKUPS.iterdir():
            if not folder.is_dir() or folder.is_symlink() or not re.fullmatch(r"[a-zA-Z0-9_-]+",folder.name):continue
            try:
                archive=folder/"backup.tar.gz";checksum=(folder/"backup.sha256").read_text().split()[0]
                if not archive.is_file() or archive.is_symlink() or not (folder/"COMPLETE").is_file():continue
                metadata=folder/"registry.json"
                if metadata.is_file() and not metadata.is_symlink():
                    info=json.loads(metadata.read_text())
                else:
                    # Core archives the registry metadata inside backup.tar.gz.
                    # Read just that regular file without extracting project files.
                    with tarfile.open(archive,"r|gz") as stream:
                        member=next((item for item in stream if item.name in ("registry.json","./registry.json")),None)
                        if not member or not member.isfile() or member.size>65536:
                            continue
                        with stream.extractfile(member) as file:
                            info=json.load(file)
                name=info["name"]
                results.append({"id":"project:"+folder.name,"targetType":"project","targetId":str(info.get("id",name)),"targetName":name,"projectName":name,"sizeBytes":archive.stat().st_size,"createdAt":datetime.fromtimestamp(archive.stat().st_mtime,timezone.utc).isoformat(),"checksumSha256":checksum,"verified":True,"verificationStatus":"verified","retentionDays":0})
            except (OSError,ValueError,KeyError,IndexError,TypeError,tarfile.TarError):continue
        return sorted(results,key=lambda x:x["createdAt"],reverse=True)
    return cached("project-backups",10,load)


def backups():
    rows=registry("SELECT * FROM database_backups WHERE retention_deleted_at IS NULL ORDER BY created_at DESC")
    result=[]
    for r in rows:
        verified=r["status"]=="completed" and (Path(r["backup_path"])/"COMPLETE").is_file()
        result.append({"id":r["id"],"targetType":"database","targetId":str(r["database_id"]),"targetName":r["database_name"],"projectName":r["project_name"],"engine":r["engine"],"sizeBytes":r["size_bytes"] or 0,"createdAt":iso(r["created_at"]),"checksumSha256":r["checksum"] or "","verified":verified,"verificationStatus":"verified" if verified else "failed" if r["status"] in ("completed","failed") else "pending","retentionDays":0})
    return sorted(result+project_backups(),key=lambda x:x["createdAt"],reverse=True)


def backup_view(identity):
    result=next((b for b in backups() if b["id"]==identity),None)
    if result is None:raise CoreError("Backup not found",404)
    return result


def recovery_history():
    result=[]
    directory=Path("/var/lib/gyulab/databases/restore-history")
    if directory.is_dir():
        for path in directory.glob("*.json"):
            try:
                r=json.loads(path.read_text());result.append({"id":r["operation_id"],"targetName":r["database"],"engine":r["engine"],"backupId":r["restore_backup"],"outcome":"completed" if r["status"]=="completed" else "compensated" if r["status"]=="rolled_back" else "failed","timestamp":r["finished_at"],"durationSeconds":0,"details":"Managed database restore"})
            except (OSError,ValueError,KeyError):pass
    for r in registry("SELECT r.*,d.database_name,d.backup_id FROM database_recoveries r JOIN database_deletions d ON d.id=r.deletion_id ORDER BY r.created_at DESC"):
        result.append({"id":r["id"],"targetName":r["database_name"],"engine":r["engine"],"backupId":r["backup_id"],"outcome":"completed" if r["status"]=="completed" else "failed","timestamp":iso(r["completed_at"] or r["created_at"]),"durationSeconds":0,"details":"Deleted database recovery"})
    return sorted(result,key=lambda x:x["timestamp"],reverse=True)


def log_entries(project=None,filters=None):
    from . import retention
    days=retention.policy()["policy"]["retentionDays"]
    if project:
        name=valid_project(project_row(project)["name"])
        r=command(["docker","logs","--since",f"{days['dockerLogs']*24}h","--tail","120","--timestamps",f"gyulab-{name}-app-1"],required=False)
        source=name;output=r.stdout+r.stderr
    else:
        source="system";output=command(["journalctl","--no-pager","--since",f"{days['systemLogs']} days ago","-n","160","-o","short-iso","-u","nginx","-u","named","-u","chrony","-u","docker"],required=False).stdout
    passwords=secrets_for(project_row(project)["name"] if project else None)
    results=[]
    for line in output.splitlines()[-160:]:
        message=redact(line,passwords)[:1600];upper=message.upper();level="ERROR" if "ERROR" in upper or "FAILED" in upper else "WARN" if "WARN" in upper else "DEBUG" if "DEBUG" in upper else "INFO"
        if filters and ((filters.get("level") and filters["level"]!=level) or (filters.get("q") and filters["q"].lower() not in message.lower()) or (filters.get("service") and filters["service"].lower() not in message.lower())):continue
        results.append({"id":str(len(results)),"timestamp":iso(),"level":level,"service":source,"message":message})
    return results


def credentials(identity):
    row=db_row(identity)
    import sys
    if str(SCRIPTS) not in sys.path:sys.path.insert(0,str(SCRIPTS))
    from database_safety import credentials_for
    c=credentials_for(row);scheme={"postgres":"postgresql","mysql":"mysql","mongodb":"mongodb"}[c["engine"]]
    url=f"{scheme}://{quote(c['username'],safe='')}:{quote(c['password'],safe='')}@{c['host']}:{c['port']}/{quote(c['database'],safe='')}"
    if c["engine"]=="mongodb":url+="?authSource="+quote(c["database"],safe="")
    return {"username":c["username"],"password":c["password"],"url":url}
