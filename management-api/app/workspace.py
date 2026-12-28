"""Project-scoped development workspaces. Only the root worker may call this module."""
import base64
import fcntl
import grp
import gzip
import hashlib
import json
import os
import pwd
import re
import secrets
import selectors
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import core, retention, workspace_db

ROOT = Path("/srv/gyulab-workspaces")
STATE = Path("/var/lib/gyulab/management")
ARCHIVES = Path("/var/lib/gyulab/workspace-deleted")
RUN = Path("/run/gyulab-workspaces")
DB = STATE / "workspaces.db"
AUTH = Path("/var/lib/gyulab-management/auth.db")
MIB = 1024**2
PACKAGES = {"jq", "make", "gcc", "g++", "pkg-config", "sqlite3", "ripgrep", "unzip", "python3-dev"}
FIELDS = {
    "workspace.db_configure": {"id", "engine"},
    "workspace.db_enable": {"id", "engine", "enabled"},
    "workspace.db_query": {"id", "engine", "query", "operation", "collection", "filter", "document"},
    "workspace.db_delete": {"id", "engine", "confirmation"},
    "workspace.db_restore": {"id", "engine", "archiveId", "confirmation"},
    "workspace.db_console_open": {"id", "engine"},
    "workspace.create": {"id", "cpu", "memoryMiB", "diskMiB", "pids"},
    "workspace.start": {"id"}, "workspace.stop": {"id"},
    "workspace.limits": {"id", "cpu", "memoryMiB", "pids"},
    "workspace.grant": {"id", "kind", "userId", "label", "publicKey", "hours"},
    "workspace.revoke": {"id", "grantId"},
    "workspace.execute": {"id", "argv"},
    "workspace.packages": {"id", "packages"},
    "workspace.delete": {"id", "confirmation"},
    "workspace.promote": {"id", "confirmation", "commitSha"},
    "workspace.restore": {"id", "archiveId", "confirmation"},
}


def error(message, status=409):
    raise core.CoreError(message, status)


@contextmanager
def connect():
    with closing(sqlite3.connect(DB, timeout=15)) as db, db:
        db.row_factory = sqlite3.Row
        yield db


@contextmanager
def lock():
    with open("/run/lock/gyulab-workspace.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def initialize():
    for path in (ROOT, ARCHIVES, RUN):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chown(RUN, 0, grp.getgrnam("gyulab-management").gr_gid)
    RUN.chmod(0o750)
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS workspaces (
            project_id TEXT PRIMARY KEY, project_name TEXT NOT NULL, project_created TEXT NOT NULL,
            tag TEXT UNIQUE NOT NULL, uid INTEGER UNIQUE NOT NULL, port INTEGER UNIQUE NOT NULL,
            cpu REAL NOT NULL, memory INTEGER NOT NULL, disk INTEGER NOT NULL, pids INTEGER NOT NULL,
            packages TEXT NOT NULL DEFAULT '[]', desired INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL DEFAULT 'provisioning', key_digest TEXT NOT NULL DEFAULT '', archive_id TEXT
        );
        CREATE TABLE IF NOT EXISTS grants (
            id TEXT PRIMARY KEY, project_id TEXT NOT NULL, kind TEXT NOT NULL, user_id TEXT,
            label TEXT NOT NULL, public_key TEXT NOT NULL, expires REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0
        );
        """)
    DB.chmod(0o600)


def run(*args, timeout=60, required=True):
    try:
        result = subprocess.run([str(arg) for arg in args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        error("Workspace operation timed out", 503)
    if result.returncode and required:
        # Command output may contain credentials or source code.
        print("Workspace command failed:", str(args[0]), str(args[1]) if len(args)>1 else "", result.returncode, flush=True)
        error("Workspace operation failed; consult protected worker logs")
    return result


def record(project, required=True):
    with connect() as db:
        row = db.execute("SELECT * FROM workspaces WHERE project_id=?", (str(project["id"]),)).fetchone()
    if row and (row["project_name"] != project["name"] or row["project_created"] != str(project["created_at"])):
        error("Workspace registry identity mismatch")
    if not row and required:
        error("Workspace is not enabled for this project", 404)
    return dict(row) if row else None


def change(row, **values):
    with connect() as db:
        db.execute("UPDATE workspaces SET "+",".join(k+"=?" for k in values)+" WHERE project_id=?",
                   (*values.values(), row["project_id"]))
    row.update(values)


def folder(row): return ROOT / row["tag"]
def name(row): return "gyu-ws-" + row["tag"]
def bridge(row): return "gw" + row["tag"]
def image(row): return name(row) + ":local"


def resource_limits(p, existing=None):
    defaults = (1, 1024, 4096, 128) if existing is None else (existing["cpu"], existing["memory"], existing["disk"], existing["pids"])
    values = [p.get(k, v) for k, v in zip(("cpu", "memoryMiB", "diskMiB", "pids"), defaults)]
    cpu, memory, disk, pids = values
    if type(cpu) not in (int, float) or not 0.25 <= cpu <= 2:
        error("CPU limit must be 0.25–2", 422)
    for value, low, high in ((memory, 256, 2048), (disk, 256, 4096), (pids, 32, 256)):
        if type(value) is not int or not low <= value <= high:
            error("Invalid workspace resource limit", 422)
    return values


def validate(operation, p):
    if operation not in FIELDS or set(p) - FIELDS[operation] or not isinstance(p.get("id"), (str, int)):
        error("Invalid workspace request", 422)
    if operation == "workspace.db_query": workspace_db.validate_query(p)
    if operation == "workspace.db_enable" and type(p.get("enabled")) is not bool: error("Specify enabled state",422)
    if operation == "workspace.db_configure" and (not isinstance(p.get("engine"),str) or p["engine"] not in workspace_db.ENGINES): error("Unsupported development database engine",422)
    if operation == "workspace.execute":
        argv = p.get("argv")
        if not isinstance(argv, list) or not 1 <= len(argv) <= 64 or any(not isinstance(a, str) or not a or "\0" in a or len(a)>4096 for a in argv):
            error("Provide a bounded command argument array", 422)
    if operation == "workspace.packages":
        packages = p.get("packages")
        if not isinstance(packages,list) or any(not isinstance(x,str) or x not in PACKAGES for x in packages):
            error("Select allowed sandbox packages", 422)


def human_active(user_id, project):
    with closing(sqlite3.connect(f"file:{AUTH}?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT role,assigned_projects,disabled,expires_at,must_change,mfa_enrollment_required FROM users WHERE id=?", (user_id,)).fetchone()
    return bool(row and not row["disabled"] and not row["must_change"] and not row["mfa_enrollment_required"]
                and (row["expires_at"] is None or row["expires_at"]>time.time())
                and (row["role"]=="admin" or project in json.loads(row["assigned_projects"])))


def grants(row):
    with connect() as db:
        return [dict(g) for g in db.execute("SELECT * FROM grants WHERE project_id=? ORDER BY expires", (row["project_id"],))]


def active(g, row):
    return not g["revoked"] and g["expires"] > time.time() and (g["kind"]=="ai" or human_active(g["user_id"],row["project_name"]))


def authorize(actor, project, execute=False):
    if actor["role"]=="admin":
        return
    if project["name"] not in json.loads(actor["assigned_projects"]):
        error("Project access denied",403)
    row=record(project)
    if execute and not any(g["kind"]=="human" and g["user_id"]==actor["id"] and active(g,row) for g in grants(row)):
        error("Active workspace grant required",403)


def public_key(value):
    if not isinstance(value, str) or len(value)>4096:
        error("Provide a single Ed25519 public key",422)
    value=value.strip()
    if "\n" in value or "\r" in value:
        error("Provide a single Ed25519 public key",422)
    parts=value.split()
    try:
        if len(parts)<2 or parts[0]!="ssh-ed25519": raise ValueError()
        data=base64.b64decode(parts[1],validate=True)
        if data[:15] != b"\x00\x00\x00\x0bssh-ed25519" or len(data)!=51 or data[15:19]!=struct.pack(">I",32): raise ValueError()
    except (ValueError,TypeError):
        error("Invalid Ed25519 public key",422)
    return "ssh-ed25519 "+parts[1]


def atomic(path, data, mode=0o600, group=0):
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"w") as file: file.write(data)
        os.chown(temp,0,group)
        os.chmod(temp,mode)
        os.replace(temp,path)
    finally:
        if os.path.exists(temp): os.unlink(temp)


def write_keys(row):
    lines=[]
    for grant in grants(row):
        if active(grant,row):
            expiry=datetime.fromtimestamp(grant["expires"],timezone.utc).strftime("%Y%m%d%H%M%SZ")
            lines.append(f'expiry-time="{expiry}",restrict,pty '+grant["public_key"])
    data="\n".join(sorted(lines))+("\n" if lines else "")
    digest=hashlib.sha256(data.encode()).hexdigest()
    # Bind the directory, not the file, so atomic replacement is visible in the container.
    atomic(folder(row)/"ssh"/"authorized_keys",data,0o644)
    changed=bool(row["key_digest"] and digest!=row["key_digest"])
    change(row,key_digest=digest)
    return changed


def inspect_container(row):
    result=run("docker","container","inspect",name(row),required=False)
    if result.returncode: return None
    info=json.loads(result.stdout)[0]
    if info["Config"]["Labels"].get("gyulab.workspace")!=row["tag"]:
        error("Workspace container identity mismatch")
    return info


def stop(row):
    workspace_db.stop(row)
    info=inspect_container(row)
    if info: run("docker","rm","-f",name(row),timeout=45)


def mount_disk(row, restore=None):
    path=folder(row); disk=path/"disk.img"; target=path/"mount"
    target.mkdir(mode=0o700,exist_ok=True)
    if not disk.exists():
        if restore:
            with gzip.open(restore,"rb") as source, disk.open("xb") as output:
                shutil.copyfileobj(source,output)
            if disk.stat().st_size!=row["disk"]*MIB: error("Archive size mismatch")
        else:
            run("fallocate","-l",str(row["disk"]*MIB),disk)
            run("mkfs.ext4","-F","-q","-m","0",disk)
    if disk.is_symlink() or disk.stat().st_size!=row["disk"]*MIB:
        error("Workspace disk identity mismatch")
    if not os.path.ismount(target):
        run("mount","-o","loop,nodev,nosuid",disk,target)
    source=run("findmnt","-n","-o","SOURCE","--target",target).stdout.strip()
    if not source.startswith("/dev/loop") or str(disk) not in run("losetup","-n","-O","BACK-FILE",source).stdout.strip():
        error("Workspace mount identity mismatch")
    data=target/"data"
    data.mkdir(mode=0o700,exist_ok=True)
    if data.is_symlink() or not data.is_dir(): error("Unsafe workspace data directory")
    os.chown(data,row["uid"],row["uid"])
    data.chmod(0o700)


def login_identity(row):
    username=name(row)
    try:
        group=grp.getgrnam(username)
        if group.gr_gid!=row["uid"]: error("Workspace group identity mismatch")
    except KeyError:
        run("groupadd","-g",row["uid"],username)
    try:
        user=pwd.getpwnam(username)
        if user.pw_uid!=row["uid"] or user.pw_gid!=row["uid"] or user.pw_shell!="/usr/sbin/nologin": error("Workspace user identity mismatch")
    except KeyError:
        run("useradd","-u",row["uid"],"-g",row["uid"],"-M","-d",str(folder(row)/"mount/data"),"-s","/usr/sbin/nologin",username)


def build(row):
    path=folder(row)
    packages=" ".join(json.loads(row["packages"]))
    base="gyulab-workspace-base:bookworm"
    if run("docker","image","inspect",base,required=False).returncode:
        with tempfile.TemporaryDirectory(dir=path) as context:
            atomic(Path(context)/"Dockerfile","FROM python:3.12-slim-bookworm\nRUN apt-get update && apt-get install -y --no-install-recommends openssh-server git nodejs npm ca-certificates curl util-linux && rm -rf /var/lib/apt/lists/*\n")
            run("docker","build","--label","gyulab.workspace.base=true","-t",base,context,timeout=1800)
    install_packages=(
        f"RUN apt-get update && apt-get install -y --no-install-recommends {packages} && rm -rf /var/lib/apt/lists/*"
        if packages else ""
    )
    dockerfile=f"""FROM {base}
{install_packages}
RUN groupadd -g {row['uid']} workspace && useradd -u {row['uid']} -g workspace -d /workspace -s /bin/bash -p x workspace && mkdir -p /workspace /run/sshd
ENV HOME=/workspace PATH=/workspace/.local/bin:/workspace/.venv/bin:/usr/local/bin:/usr/bin:/bin
WORKDIR /workspace
CMD ["sh","-c","mkdir -p /run/sshd && exec /usr/sbin/sshd -D -e -f /etc/gyulab-workspace/sshd_config"]
"""
    with tempfile.TemporaryDirectory(dir=path) as context:
        atomic(Path(context)/"Dockerfile",dockerfile)
        run("docker","build","--label","gyulab.workspace="+row["tag"],"-t",image(row),context,timeout=1800)


def network(row):
    result=run("docker","network","inspect",name(row),required=False)
    if result.returncode:
        run("docker","network","create","--internal","--opt","com.docker.network.bridge.name="+bridge(row),"--label","gyulab.workspace="+row["tag"],name(row))
        result=run("docker","network","inspect",name(row))
    info=json.loads(result.stdout)[0]
    if not info["Internal"] or info["EnableIPv6"] or info["Labels"].get("gyulab.workspace")!=row["tag"] or info["Options"].get("com.docker.network.bridge.name")!=bridge(row):
        error("Workspace network identity mismatch")
    return info["IPAM"]["Config"][0]["Gateway"]


def rule(chain, args, remove=False):
    check=run("iptables","-w","-C",chain,*args,required=False)
    if remove:
        if not check.returncode: run("iptables","-w","-D",chain,*args)
    elif check.returncode:
        run("iptables","-w","-I",chain,"1",*args)


def firewall(row, gateway, remove=False):
    br=bridge(row)
    rules=[
        ("INPUT",["-i",br,"-j","DROP"]),
        ("INPUT",["-i",br,"-d",gateway,"-p","tcp","--dport","18080","-j","ACCEPT"]),
        ("INPUT",["-i",br,"-m","conntrack","--ctstate","ESTABLISHED,RELATED","-j","ACCEPT"]),
        ("DOCKER-USER",["-i",br,"-j","DROP"]),
        ("DOCKER-USER",["-o",br,"-j","DROP"]),
        ("INPUT",["-i","tailscale0","-p","tcp","--dport",str(row["port"]),"-j","ACCEPT"]),
    ]
    for chain,args in rules: rule(chain,args,remove)


def start(row):
    with connect() as db:
        running=db.execute("SELECT count(*),coalesce(sum(memory),0) FROM workspaces WHERE desired=1 AND project_id!=?",(row["project_id"],)).fetchone()
    if running[0]>=2 or running[1]+row["memory"]>4096: error("Workspace concurrency or memory limit reached")
    stop(row)
    mount_disk(row)
    workspace_db.budget(row)
    gateway=network(row)
    # Reinstall only workspace-specific firewall rules before any untrusted process starts.
    firewall(row,gateway,remove=True)
    firewall(row,gateway)
    ssh=folder(row)/"ssh"
    # The worker umask is 077, so mkdir(0755) alone cannot grant the
    # unprivileged sshd authentication process directory traversal.
    ssh.chmod(0o755)
    proxy="http://"+gateway+":18080"
    config=f"""Port 2222
ListenAddress 0.0.0.0
HostKey /etc/gyulab-workspace/host_key
AuthorizedKeysFile /etc/gyulab-workspace/authorized_keys
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM no
AllowUsers workspace
AllowTcpForwarding no
AllowAgentForwarding no
X11Forwarding no
PermitTunnel no
PermitUserEnvironment no
PermitUserRC no
StrictModes yes
MaxSessions 3
MaxAuthTries 3
Subsystem sftp internal-sftp
SetEnv HOME=/workspace PATH=/workspace/.local/bin:/workspace/.venv/bin:/usr/local/bin:/usr/bin:/bin HTTPS_PROXY={proxy} HTTP_PROXY={proxy} https_proxy={proxy} http_proxy={proxy}
"""
    atomic(ssh/"sshd_config",config,0o644)
    write_keys(row)
    run("docker","run","-d","--name",name(row),"--label","gyulab.workspace="+row["tag"],
        "--network",name(row),"--restart","no","--read-only","--cap-drop","ALL",
        "--cap-add","SETUID","--cap-add","SETGID","--cap-add","SYS_CHROOT","--cap-add","CHOWN","--cap-add","FOWNER","--cap-add","DAC_OVERRIDE","--cap-add","KILL",
        "--security-opt","no-new-privileges:true","--memory",f"{row['memory']}m","--memory-swap",f"{row['memory']}m",
        "--cpus",row["cpu"],"--pids-limit",row["pids"],"--log-opt","max-size=10m","--log-opt","max-file=3",
        "--sysctl","net.ipv6.conf.all.disable_ipv6=1","--tmpfs","/run:rw,nosuid,nodev,size=16m",
        "--tmpfs","/tmp:rw,nosuid,nodev,size=64m","--mount",f"type=bind,src={folder(row)/'mount/data'},dst=/workspace",
        "--mount",f"type=bind,src={ssh},dst=/etc/gyulab-workspace,readonly",
        *workspace_db.mount_args(row),
        "-e",f"HTTPS_PROXY={proxy}","-e",f"HTTP_PROXY={proxy}","-e",f"https_proxy={proxy}","-e",f"http_proxy={proxy}",image(row),timeout=90)
    change(row,desired=1,state="running")
    workspace_db.start(row)


def routes():
    with connect() as db: rows=[dict(r) for r in db.execute("SELECT * FROM workspaces WHERE desired=1 AND state='running'")]
    entries=[]
    for row in rows:
        info=inspect_container(row)
        if not info or not info["State"]["Running"]: continue
        net=info["NetworkSettings"]["Networks"].get(name(row))
        if net and net["IPAddress"]: entries.append({"port":row["port"],"ip":net["IPAddress"],"gateway":network(row)})
    ip=run("tailscale","ip","-4",required=False).stdout.strip()
    atomic(RUN/"routes.json",json.dumps({"tailscale":ip,"routes":entries}),0o640,grp.getgrnam("gyulab-management").gr_gid)


def provision(project,p,archive=None):
    if record(project,False): error("Workspace already exists")
    cpu,memory,disk,pids=resource_limits(p)
    with connect() as db:
        used = db.execute("SELECT coalesce(sum(disk),0) FROM workspaces").fetchone()[0]
        allocated={r[0] for r in db.execute("SELECT uid FROM workspaces")}
        ports={r[0] for r in db.execute("SELECT port FROM workspaces")}
    if used+disk>20*1024 or shutil.disk_usage("/").free-disk*MIB<retention.policy()["policy"]["limits"]["targetFreeBytes"]:
        error("Workspace disk budget or free-space reserve would be exceeded")
    allocated.update(u.pw_uid for u in pwd.getpwall())
    allocated.update(g.gr_gid for g in grp.getgrall())
    uid=next((x for x in range(20000,30000) if x not in allocated),None)
    port=next((x for x in range(22000,22200) if x not in ports),None)
    if uid is None or port is None: error("Workspace allocation exhausted")
    tag=secrets.token_hex(5)
    with connect() as db:
        db.execute("INSERT INTO workspaces(project_id,project_name,project_created,tag,uid,port,cpu,memory,disk,pids) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (str(project["id"]),project["name"],str(project["created_at"]),tag,uid,port,cpu,memory,disk,pids))
    row=record(project)
    folder(row).mkdir(mode=0o700)
    (folder(row)/"ssh").mkdir(mode=0o755)
    run("ssh-keygen","-q","-t","ed25519","-N","","-f",folder(row)/"ssh/host_key")
    login_identity(row)
    mount_disk(row,archive)
    if archive:
        # Reassign only numeric ownership inside the isolated disk; do not traverse symlinks.
        run("chown","-hR",f"{uid}:{uid}",folder(row)/"mount/data",timeout=300)
    build(row)
    change(row,state="stopped")
    return row


def archive_workspace(row):
    root=ARCHIVES/(row["tag"]+"-"+secrets.token_hex(6))
    with retention.locked():
        if retention.physical_bytes([ARCHIVES,retention.PROJECT_DELETED,retention.DB_DELETED,retention.LEGACY_DELETED])+row["disk"]*MIB>retention.policy()["policy"]["limits"]["recycleBytes"]:
            error("Workspace recovery archive may exceed recycle limit")
        root.mkdir(mode=0o700)
        try:
            disk=folder(row)/"disk.img"
            digest=hashlib.sha256()
            with disk.open("rb") as source,gzip.open(root/"disk.img.gz","wb",compresslevel=4) as output:
                while chunk:=source.read(MIB):
                    digest.update(chunk);output.write(chunk)
            verified=hashlib.sha256()
            with gzip.open(root/"disk.img.gz","rb") as source:
                while chunk:=source.read(MIB): verified.update(chunk)
            if verified.digest()!=digest.digest(): error("Workspace archive integrity verification failed")
            atomic(root/"metadata.json",json.dumps({"project":row["project_name"],"projectId":row["project_id"],"diskMiB":row["disk"],"sha256":digest.hexdigest(),"created":time.time()}))
            atomic(root/"COMPLETE","")
        except BaseException:
            shutil.rmtree(root)
            raise
    return root.name


def delete(row):
    stop(row)
    change(row,desired=0,state="deleting")
    routes()
    target=folder(row)/"mount"
    if os.path.ismount(target): run("umount",target)
    archive=row["archive_id"]
    if archive and not (ARCHIVES/archive/"COMPLETE").is_file():error("Recovery archive missing; deletion suspended")
    if not archive:
        if not (folder(row)/"disk.img").is_file():error("Workspace disk unavailable; preserve partial provisioning for recovery")
        archive=archive_workspace(row)
        change(row,archive_id=archive)
    result=run("docker","network","inspect",name(row),required=False)
    if not result.returncode:
        gateway=network(row);firewall(row,gateway,remove=True)
        run("docker","network","rm",name(row))
    run("docker","image","rm",image(row),required=False)
    try: user=pwd.getpwnam(name(row))
    except KeyError: user=None
    if user:
        if user.pw_uid!=row["uid"] or user.pw_gid!=row["uid"]: error("Workspace account identity mismatch")
        run("userdel",name(row))
    if any(g.gr_name==name(row) and g.gr_gid==row["uid"] for g in grp.getgrall()): run("groupdel",name(row))
    if folder(row).exists():shutil.rmtree(folder(row))
    with connect() as db:
        db.execute("DELETE FROM grants WHERE project_id=?",(row["project_id"],))
        db.execute("DELETE FROM workspaces WHERE project_id=?",(row["project_id"],))
    return {"archiveId":archive}


def view(project, actor):
    row=record(project,False)
    if not row: return {"enabled":False}
    authorize(actor,project)
    result={"enabled":True,"projectId":row["project_id"],"state":row["state"],"cpu":row["cpu"],"memoryMiB":row["memory"],"diskMiB":row["disk"],"pids":row["pids"],"packages":json.loads(row["packages"]),
            "sshUser":"workspace","sshPort":row["port"],"sshHost":run("tailscale","ip","-4",required=False).stdout.strip(),
            "hostPublicKey":(folder(row)/"ssh/host_key.pub").read_text().strip() if (folder(row)/"ssh/host_key.pub").is_file() else None}
    result["developmentDatabase"]=workspace_db.view(row)
    result["developmentDatabases"]=workspace_db.views(row)
    result["availableDevelopmentEngines"]=workspace_db.allowed_engines(row)
    if actor["role"]=="admin":result["developmentDatabaseArchives"]=workspace_db.archive_list(row)
    if actor["role"]=="admin":
        result["grants"]=[{**{k:g[k] for k in ("id","kind","user_id","label","expires","revoked")},"active":active(g,row)} for g in grants(row)]
        result["linuxUser"]=name(row)
        result["allowedPackages"]=sorted(PACKAGES)
    return result


def execute(operation,p,actor):
    validate(operation,p)
    project=core.project_row(p["id"])
    with lock():
        if operation=="workspace.create":
            provision(project,p)
        elif operation=="workspace.restore":
            if p.get("confirmation")!=project["name"] or not re.fullmatch(r"[a-f0-9]{10}-[a-f0-9]{12}",str(p.get("archiveId",""))): error("Confirm target and archive",422)
            with retention.locked():
                root=ARCHIVES/p["archiveId"]
                meta=json.loads((root/"metadata.json").read_text())
                if meta["project"]!=project["name"] or not (root/"COMPLETE").is_file(): error("Archive target mismatch")
                digest=hashlib.sha256()
                with gzip.open(root/"disk.img.gz","rb") as file:
                    while chunk:=file.read(MIB): digest.update(chunk)
                if digest.hexdigest()!=meta["sha256"]: error("Archive integrity check failed")
                provision(project,{"diskMiB":meta["diskMiB"]},root/"disk.img.gz")
        else:
            row=record(project)
            if row["state"] in ("provisioning","deleting") and operation!="workspace.delete":error("Workspace requires recovery or explicit deletion")
            if operation=="workspace.db_query":
                authorize(actor,project)
                return workspace_db.query(row,p)
            if operation=="workspace.db_console_open":
                authorize(actor,project)
                from . import workspace_console
                return workspace_console.open_console(row,p.get("engine"))
            if operation in ("workspace.db_configure","workspace.db_enable","workspace.db_delete","workspace.db_restore"):
                if actor["role"]!="admin": error("Administrator required",403)
                if operation=="workspace.db_configure": workspace_db.configure(row,p["engine"])
                elif operation=="workspace.db_enable": workspace_db.enable(row,p["enabled"],p.get("engine"))
                elif operation=="workspace.db_delete":return workspace_db.delete_database(row,p.get("engine"),p.get("confirmation"))
                else:return workspace_db.restore_database(row,p.get("engine"),p.get("archiveId"),p.get("confirmation"))
            elif operation=="workspace.start": start(row)
            elif operation=="workspace.stop": stop(row);change(row,desired=0,state="stopped")
            elif operation=="workspace.limits":
                cpu,memory,_,pids=resource_limits(p,row)
                stop(row);change(row,cpu=cpu,memory=memory,pids=pids,desired=0,state="stopped")
            elif operation=="workspace.packages":
                stop(row);change(row,desired=0,state="stopped",packages=json.dumps(sorted(set(p["packages"]))))
                build(row)
            elif operation=="workspace.grant":
                kind=p.get("kind");hours=p.get("hours",24);label=p.get("label","")
                if kind not in ("human","ai") or type(hours) is not int or not 1<=hours<=(24 if kind=="ai" else 720) or not isinstance(label,str) or not 1<=len(label)<=80: error("Invalid grant duration or identity",422)
                user=p.get("userId")
                if kind=="human" and (not isinstance(user,str) or not human_active(user,project["name"])): error("User has no active project permission",403)
                key=public_key(p.get("publicKey"))
                with connect() as db:
                    if db.execute("SELECT 1 FROM grants WHERE project_id=? AND public_key=? AND revoked=0 AND expires>?",(row["project_id"],key,time.time())).fetchone():error("Public key already granted")
                    db.execute("INSERT INTO grants VALUES(?,?,?,?,?,?,?,0)",(secrets.token_hex(16),row["project_id"],kind,user if kind=="human" else None,label,key,time.time()+hours*3600))
                write_keys(row)
            elif operation=="workspace.revoke":
                with connect() as db:
                    if not db.execute("UPDATE grants SET revoked=1 WHERE id=? AND project_id=?",(p.get("grantId"),row["project_id"])).rowcount: error("Grant not found",404)
                write_keys(row)
                if row["desired"]: start(row)
            elif operation=="workspace.execute":
                if not row["desired"] or not inspect_container(row): error("Workspace is stopped")
                command=["docker","exec","--user",f"{row['uid']}:{row['uid']}","--workdir","/workspace",name(row),
                         "/usr/bin/timeout","-k","5s","--","60s",*p["argv"]]
                # Read bounded output without allowing command output to fill host storage.
                proc=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
                output=bytearray()
                try:
                    deadline=time.monotonic()+75
                    with selectors.DefaultSelector() as selector:
                        selector.register(proc.stdout,selectors.EVENT_READ)
                        while True:
                            remaining=deadline-time.monotonic()
                            if remaining<=0 or not selector.select(remaining):error("Workspace command output timed out")
                            chunk=os.read(proc.stdout.fileno(),8192)
                            if not chunk:break
                            if len(output)<65536:output.extend(chunk[:65536-len(output)])
                    code=proc.wait(timeout=5)
                finally:
                    if proc.poll() is None: proc.kill();proc.wait()
                return {"exitCode":code,"output":output.decode(errors="replace"),"truncated":len(output)==65536}
            elif operation=="workspace.delete":
                if p.get("confirmation")!=project["name"]: error("Confirm project name",422)
                return delete(row)
        routes()
        return view(project,actor)


def cleanup_project(project):
    with lock():
        row=record(project,False)
        if row: return delete(row)


def reconcile():
    initialize()
    with lock():
        with connect() as db: rows=[dict(r) for r in db.execute("SELECT * FROM workspaces")]
        for row in rows:
            try:
                try:
                    project=core.project_row(row["project_id"])
                except core.CoreError as exc:
                    if exc.status!=404:raise
                    archive=delete(row)
                    from .worker import audit
                    audit("system","workspace.orphan_cleanup",row["project_name"],"success","Archive "+archive["archiveId"])
                    continue
                record(project)
                if row["state"] in ("provisioning","deleting"): continue
                if not row["desired"]:
                    if row["state"]=="stopped" and (folder(row)/"disk.img").is_file() and not os.path.ismount(folder(row)/"mount"):mount_disk(row)
                    continue
                changed=write_keys(row)
                info=inspect_container(row)
                if changed or not info or not info["State"]["Running"]:
                    start(row)
                else:
                    try:
                        workspace_db.start(row)
                        from . import workspace_console
                        workspace_console.reap(row)
                    except Exception:
                        print("Development database reconcile failed:",row["tag"],flush=True)
            except Exception:
                try:stop(row)
                finally:change(row,desired=0,state="needs_attention")
                print("Workspace reconcile failed:",row["tag"],flush=True)
        routes()


if __name__=="__main__":
    reconcile()
