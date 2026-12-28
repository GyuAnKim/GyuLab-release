"""Dedicated, quota-backed development databases. Called under workspace.lock()."""
import base64
import json
import os
import re
import secrets
import selectors
import stat
import subprocess
import time
import shutil
import hashlib
import tarfile
import tempfile
from pathlib import Path

from . import workspace as ws

ENGINES = {
    "postgres": ("postgres:17", 5432, "/var/lib/postgresql/data"),
    "mysql": ("mysql:8.4", 3306, "/var/lib/mysql"),
    "mongodb": ("mongo:8.0", 27017, "/data/db"),
}
MEMORY = 768
USER = "gyulab_dev"
DATABASE = "development"


def root(row):
    return ws.folder(row) / "mount/devdb"


def configs(row):
    result={}
    for directory in [root(row),*(root(row)/e for e in ENGINES)]:
        path=directory/'config.json'
        if not path.is_file():continue
        if path.is_symlink() or directory.is_symlink():ws.error('Unsafe development database directory')
        data=json.loads(path.read_text())
        if data.get('engine') not in ENGINES or type(data.get('enabled')) is not bool or data['engine'] in result:
            ws.error('Invalid development database manifest')
        if directory!=root(row) and directory.name!=data['engine']:ws.error('Development database engine mismatch')
        result[data['engine']]=data
    return result


def config(row,engine=None):
    data=configs(row)
    return data.get(engine) if engine else next(iter(data.values()),None)


def engine_for(row,engine=None):
    if engine in ENGINES:return engine
    data=configs(row)
    if engine is None and len(data)==1:return next(iter(data))
    ws.error('Explicit development database engine required',422)


def directory(row,engine):
    legacy=root(row)/'config.json'
    if legacy.is_file() and json.loads(legacy.read_text())['engine']==engine:return root(row)
    return root(row)/engine


def name(row,engine=None):
    engine=engine_for(row,engine)
    return 'gyu-ws-db-'+row['tag']+('' if directory(row,engine)==root(row) else '-'+engine)


def inspect(row,engine=None):
    if not configs(row):return None
    engine=engine_for(row,engine)
    result=ws.run('docker','container','inspect',name(row,engine),required=False)
    if result.returncode:return None
    info=json.loads(result.stdout)[0]
    if (info['Config'].get('Labels') or {}).get('gyulab.workspace.database')!=row['tag']:
        ws.error('Development database container identity mismatch')
    return info


def stop(row,engine=None):
    from . import workspace_console
    engines=[engine_for(row,engine)] if engine else list(configs(row))
    for selected in engines:
        workspace_console.stop(row,selected)
        if inspect(row,selected):
            ws.run('docker','stop','-t','25',name(row,selected),timeout=40)
            ws.run('docker','rm','-v',name(row,selected),timeout=30)


def view(row,engine=None):
    data=config(row,engine)
    if not data:return {'engine':None,'state':'not_configured'}
    engine=data['engine'];info=inspect(row,engine)
    running=bool(info and info['State']['Running'])
    return {'engine':engine,'state':'running' if running else 'stopped','enabled':data['enabled'],'database':DATABASE,'host':'127.0.0.1',
            'port':ENGINES[engine][1],'credentialsFile':'/etc/gyulab-devdb.json' if directory(row,engine)==root(row) else '/etc/gyulab-devdb-'+engine+'.json','memoryMiB':MEMORY}


def allowed_engines(row):
    return [r['engine'] for r in ws.core.registry("SELECT engine FROM databases WHERE project_id=? AND status='active' ORDER BY engine",(row['project_id'],)) if r['engine'] in ENGINES]


def views(row):return [view(row,e) for e in configs(row)]


def budget(row,engine=None,console_memory=None):
    from . import workspace_console
    total=row['memory']+(workspace_console.memory(row) if console_memory is None else console_memory)
    current=configs(row)
    total+=MEMORY*sum(d['enabled'] or e==engine for e,d in current.items())
    if engine and engine not in current:total+=MEMORY
    with ws.connect() as db:
        others=[dict(r) for r in db.execute('SELECT * FROM workspaces WHERE desired=1 AND project_id!=?',(row['project_id'],))]
    for other in others:
        total+=other['memory']+MEMORY*sum(d['enabled'] for d in configs(other).values())
        from . import workspace_console
        total+=workspace_console.memory(other)
    if total>4096:ws.error('Workspace and development database memory budget exceeded')


def engine_image(engine):
    tag = ENGINES[engine][0]
    result = ws.run("docker", "image", "inspect", "--format", "{{.Id}}", tag, required=False)
    if result.returncode:
        # Reuse the installed engine image, without reading its environment or pulling another image.
        result = ws.run("docker", "container", "inspect", "--format", "{{.Image}}", engine)
    identity = result.stdout.strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", identity):
        ws.error("Development database engine image unavailable")
    return identity


def configure(row, engine):
    if not isinstance(engine, str) or engine not in ENGINES:
        ws.error("Select PostgreSQL, MySQL or MongoDB", 422)
    if engine not in allowed_engines(row):ws.error("Development engine must match a registered project database",422)
    ws.mount_disk(row)
    existing = config(row,engine)
    if existing:return enable(row,True,engine)
    if row["disk"] < 2048:
        ws.error("Development databases require a workspace disk of at least 2048 MiB")
    enabled=bool(row["desired"])
    if enabled:
        try:budget(row,engine)
        except ws.core.CoreError:enabled=False
    ws.mount_disk(row)
    _, port, _ = ENGINES[engine]
    image = engine_image(engine)
    directory = root(row)/engine
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    (directory / "data").mkdir(mode=0o700, exist_ok=True)
    password, admin = secrets.token_hex(24), secrets.token_hex(24)
    if engine == "postgres":
        env = f"POSTGRES_PASSWORD={admin}\nPOSTGRES_DB={DATABASE}\nPOSTGRES_INITDB_ARGS=--auth-host=scram-sha-256\n"
        init = f"CREATE ROLE {USER} LOGIN PASSWORD '{password}' NOSUPERUSER NOCREATEDB NOCREATEROLE;\nGRANT CONNECT ON DATABASE {DATABASE} TO {USER};\nGRANT USAGE, CREATE ON SCHEMA public TO {USER};\nREVOKE CONNECT ON DATABASE postgres, template1 FROM PUBLIC;\n"
        filename = "init.sql"
    elif engine == "mysql":
        env = f"MYSQL_ROOT_PASSWORD={admin}\nMYSQL_DATABASE={DATABASE}\nMYSQL_USER={USER}\nMYSQL_PASSWORD={password}\n"
        init = f"REVOKE DROP ON `{DATABASE}`.* FROM '{USER}'@'%';\n"
        filename = "init.sql"
    else:
        env = f"MONGO_INITDB_ROOT_USERNAME=root\nMONGO_INITDB_ROOT_PASSWORD={admin}\nMONGO_INITDB_DATABASE={DATABASE}\n"
        init = f"db.createUser({{user:'{USER}',pwd:'{password}',roles:[{{role:'readWrite',db:'{DATABASE}'}}]}});\n"
        filename = "init.js"
    ws.atomic(directory / "environment", env, 0o600)
    ws.atomic(directory / filename, init, 0o444)
    ws.atomic(directory / "connection.json", json.dumps({"engine": engine, "host": "127.0.0.1", "port": port, "database": DATABASE, "username": USER, "password": password}), 0o444)
    ws.atomic(directory / "config.json", json.dumps({"engine": engine, "enabled": enabled, "image": image}), 0o600)
    if row["desired"]:
        ws.start(row)
    return view(row,engine)


def enable(row, enabled, engine=None):
    ws.mount_disk(row)
    engine=engine_for(row,engine)
    data = config(row,engine)
    if not data:
        ws.error("Configure a development database first", 404)
    if enabled:
        budget(row,engine)
    else:
        stop(row,engine)
    data["enabled"] = enabled
    ws.atomic(directory(row,engine) / "config.json", json.dumps(data), 0o600)
    if enabled and row["desired"]:
        start(row,engine)
    return view(row,engine)


def mount_args(row):
    args=[]
    for engine in configs(row):
        args.extend(['--mount',f"type=bind,src={directory(row,engine)/'connection.json'},dst=/etc/gyulab-devdb-{engine}.json,readonly"])
    first=config(row)
    if first:args.extend(['--mount',f"type=bind,src={directory(row,first['engine'])/'connection.json'},dst=/etc/gyulab-devdb.json,readonly"])
    return args


def workspace_ip(row):
    info=ws.inspect_container(row)
    if not info or not info['State']['Running']:ws.error('Workspace is stopped')
    return info['NetworkSettings']['Networks'][ws.name(row)]['IPAddress']


def start(row,engine=None):
    if engine is None:
        for selected in configs(row):start(row,selected)
        return
    data=config(row,engine)
    if not data or not data['enabled']:return
    info=inspect(row,engine)
    if info and info['State']['Running']:return
    if info:ws.run('docker','rm','-v',name(row,engine))
    budget(row,engine)
    engine = data["engine"]
    _, _, destination = ENGINES[engine]
    image = data.get("image")
    if not isinstance(image, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        ws.error("Development database image identity unavailable")
    db_directory=directory(row,engine)
    ip=workspace_ip(row)
    filename = "init.js" if engine == "mongodb" else "init.sql"
    arguments = {
        "postgres": ["postgres", "-c", "listen_addresses=127.0.0.1,"+ip, "-c", "max_connections=20", "-c", "statement_timeout=30000"],
        "mysql": ["mysqld", "--bind-address=127.0.0.1,"+ip, "--innodb-buffer-pool-size=64M", "--performance-schema=OFF", "--max-connections=20", "--local-infile=OFF"],
        "mongodb": ["mongod", "--bind_ip", "127.0.0.1,"+ip, "--wiredTigerCacheSizeGB", "0.25", "--maxConns", "20", "--noscripting"],
    }[engine]
    # MongoDB's init script needs its internal shell, not server-side JavaScript.
    extra = {"postgres": ["--tmpfs", "/var/run/postgresql:rw,nosuid,nodev,size=16m,mode=1777"],
             "mysql": ["--tmpfs", "/var/run/mysqld:rw,nosuid,nodev,size=16m,mode=1777", "--tmpfs", "/var/lib/mysql-files:rw,nosuid,nodev,size=16m"],
             "mongodb": ["--tmpfs", "/data/configdb:rw,nosuid,nodev,size=16m", "--tmpfs", "/root:rw,nosuid,nodev,size=16m"]}[engine]
    ws.run("docker", "run", "-d", "--pull=never", "--name", name(row,engine), "--label", "gyulab.workspace.database="+row["tag"],"--label","gyulab.workspace.database.bridge=v2",
           "--network", "container:"+ws.name(row), "--restart", "no", "--read-only", "--memory", f"{MEMORY}m", "--memory-swap", f"{MEMORY}m",
           "--cpus", "0.5", "--pids-limit", "128", "--security-opt", "no-new-privileges:true", "--log-opt", "max-size=10m", "--log-opt", "max-file=3",
           "--tmpfs", "/tmp:rw,nosuid,nodev,size=128m,mode=1777", *extra,
           "--mount", f"type=bind,src={db_directory/'data'},dst={destination}",
           "--mount", f"type=bind,src={db_directory/filename},dst=/docker-entrypoint-initdb.d/{filename},readonly",
           "--env-file", db_directory / "environment", image, *arguments, timeout=90)
    try:
        for _ in range(90):
            current = inspect(row,engine)
            if not current or not current["State"]["Running"]:
                ws.error("Development database initialization stopped; inspect protected container logs")
            result = query(row, {"engine":engine,"query": "SELECT 1"} if engine != "mongodb" else {"engine":engine,"operation": "collections"})
            if result["exitCode"] == 0:
                return
            time.sleep(2)
        ws.error("Development database did not become ready", 503)
    except BaseException:
        stop(row,engine)
        raise


def validate_query(p):
    if len(json.dumps(p, ensure_ascii=True)) > 16384:
        ws.error("Database query exceeds 16 KiB", 422)


def mongo_command(p):
    operation = p.get("operation")
    if operation == "collections":
        return "print(EJSON.stringify(db.getCollectionNames()));"
    collection = p.get("collection")
    if not isinstance(collection, str) or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,95}", collection) or collection.startswith("system."):
        ws.error("Invalid collection name", 422)
    commands = {"find": "c.find(input.filter).limit(100).maxTimeMS(10000).toArray()", "insert": "c.insertOne(input.document)",
                "update": "c.updateMany(input.filter, {$set: input.document})", "delete": "c.deleteMany(input.filter)"}
    if operation not in commands:
        ws.error("Select a supported MongoDB operation", 422)
    filters, document = p.get("filter", {}), p.get("document", {})
    if not isinstance(filters, dict) or not isinstance(document, dict):
        ws.error("Filter and document must be JSON objects", 422)
    if operation in ("update", "delete") and not filters:
        ws.error("A nonempty filter is required for update or delete", 422)
    encoded = base64.b64encode(json.dumps({"collection": collection, "filter": filters, "document": document}).encode()).decode()
    return "const input=EJSON.parse(Buffer.from('"+encoded+"','base64').toString('utf8'));const c=db.getCollection(input.collection);print(EJSON.stringify("+commands[operation]+"));"


def query(row, p):
    validate_query(p)
    engine=engine_for(row,p.get("engine"))
    data=config(row,engine)
    info=inspect(row,engine)
    if not data or not data["enabled"] or not info or not info["State"]["Running"]:
        ws.error("Development database is stopped", 409)
    credentials = json.loads((directory(row,engine) / "connection.json").read_text())
    password = credentials["password"]
    engine = data["engine"]
    command = ["docker", "exec", "-i", "--user", "65534:65534", name(row,engine), "env", "-i", "PATH=/usr/local/bin:/usr/bin:/bin", "HOME=/tmp", "timeout", "-k", "2s", "30s"]
    stdin = None
    if engine == "mongodb":
        command += ["mongosh", "--norc", "--quiet", "--username", USER, "--password", password, "--authenticationDatabase", DATABASE,
                    "mongodb://127.0.0.1:27017/"+DATABASE+"?serverSelectionTimeoutMS=2000", "--eval", mongo_command(p)]
    else:
        sql = p.get("query")
        if not isinstance(sql, str) or not sql.strip() or "\0" in sql or sql.lstrip().startswith("\\"):
            ws.error("Enter a SQL statement", 422)
        if engine == "postgres":
            command += ["env", "PGPASSWORD="+password, "PGCONNECT_TIMEOUT=2", "psql", "-X", "--csv", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-U", USER, "-d", DATABASE, "-c", sql]
        else:
            command += ["env", "MYSQL_PWD="+password, "mysql", "--no-defaults", "--binary-mode", "--batch", "--connect-timeout=2", "--local-infile=0", "-h", "127.0.0.1", "-u", USER, DATABASE]
            stdin = sql.encode()+b"\n"
    # Child command output is bounded even for very large query results.
    # MySQL stdin is written before reading; a single bounded statement fits the pipe.
    proc = subprocess.Popen(command, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    output = bytearray()
    truncated = False
    try:
        if stdin is not None:
            try:
                proc.stdin.write(stdin)
                proc.stdin.close()
            except BrokenPipeError:
                pass
        deadline = time.monotonic()+35
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline-time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    ws.error("Development database query timed out", 503)
                chunk = os.read(proc.stdout.fileno(), 8192)
                if not chunk:
                    break
                truncated |= len(output)+len(chunk)>65536
                output.extend(chunk[:max(0,65536-len(output))])
        code = proc.wait(timeout=3)
    finally:
        if proc.poll() is None:
            proc.kill(); proc.wait()
        proc.stdout.close()
    return {"exitCode": code, "output": output.decode(errors="replace").replace(password, "[redacted]"), "truncated": truncated}



def archive_list(row):
    result=[]
    for path in ws.ARCHIVES.iterdir() if ws.ARCHIVES.is_dir() else ():
        if not re.fullmatch(r'[a-f0-9]{10}-[a-f0-9]{12}',path.name) or path.is_symlink() or not (path/'COMPLETE').is_file():continue
        try:
            meta=json.loads((path/'metadata.json').read_text())
            if meta.get('kind')=='developmentDatabase' and meta['projectId']==row['project_id'] and meta['project']==row['project_name'] and meta['projectCreated']==row['project_created']:
                result.append({'archiveId':path.name,'engine':meta['engine'],'created':meta['created'],'sizeBytes':(path/'database.tar.gz').stat().st_size})
        except (OSError,ValueError,KeyError):continue
    return sorted(result,key=lambda item:item['created'],reverse=True)


def inventory(archive):
    with tarfile.open(archive,'r:gz') as tar:
        for member in tar:
            path=Path(member.name)
            if path.is_absolute() or '..' in path.parts or not (member.isdir() or member.isfile()):ws.error('Unsafe database archive entry')
            if not path.parts or path.parts[0] not in ('data','environment','config.json','connection.json','init.sql','init.js'):ws.error('Unexpected database archive entry')


def _archive_source(source, names, output):
    """Archive regular files and directories while skipping sockets, FIFOs, and symlinks."""
    with tarfile.open(output, 'w:gz') as tar:
        for entry in names:
            target = source / entry
            if not target.exists():
                continue
            st = os.lstat(target)
            if stat.S_ISREG(st.st_mode):
                info = tar.gettarinfo(str(target), arcname=entry)
                with target.open('rb') as fh:
                    tar.addfile(info, fh)
            elif stat.S_ISDIR(st.st_mode):
                tar.addfile(tar.gettarinfo(str(target), arcname=entry))
                for root_dir, dirs, files in os.walk(target, followlinks=False):
                    root_path = Path(root_dir)
                    dirs.sort()
                    for d in list(dirs):
                        dp = root_path / d
                        dst = os.lstat(dp)
                        if not stat.S_ISDIR(dst.st_mode):
                            dirs.remove(d)
                            continue
                        rel = dp.relative_to(source).as_posix()
                        tar.addfile(tar.gettarinfo(str(dp), arcname=rel))
                    for f in sorted(files):
                        fp = root_path / f
                        fst = os.lstat(fp)
                        if not stat.S_ISREG(fst.st_mode):
                            continue
                        rel = fp.relative_to(source).as_posix()
                        info = tar.gettarinfo(str(fp), arcname=rel)
                        with fp.open('rb') as fh:
                            tar.addfile(info, fh)


def delete_database(row,engine,confirmation):
    ws.mount_disk(row)
    engine=engine_for(row,engine)
    if confirmation!=row['project_name']+'/'+engine:ws.error('Confirm project name and database engine',422)
    if not config(row,engine):ws.error('Development database not found',404)
    previous=bool(row['desired']);ws.stop(row);ws.change(row,desired=0,state='stopped');ws.mount_disk(row)
    source=directory(row,engine)
    archive=ws.ARCHIVES/(row['tag']+'-'+secrets.token_hex(6))
    try:
        with ws.retention.locked():
            archive.mkdir(mode=0o700)
            try:
                names=['data','environment','config.json','connection.json','init.js' if engine=='mongodb' else 'init.sql']
                output=archive/'database.tar.gz'
                _archive_source(source, names, output)
                inventory(output)
                with output.open('rb') as handle:digest=hashlib.file_digest(handle,'sha256').hexdigest()
                if ws.retention.physical_bytes([ws.ARCHIVES,ws.retention.PROJECT_DELETED,ws.retention.DB_DELETED,ws.retention.LEGACY_DELETED])>ws.retention.policy()['policy']['limits']['recycleBytes']:ws.error('Recycle storage limit exceeded')
                ws.atomic(archive/'metadata.json',json.dumps({'kind':'developmentDatabase','project':row['project_name'],'projectId':row['project_id'],'projectCreated':row['project_created'],'engine':engine,'sha256':digest,'created':time.time()}))
                ws.atomic(archive/'COMPLETE','')
            except BaseException:
                shutil.rmtree(archive);raise
            # Remove only the selected database, preserving legacy sibling databases.
            disabled=config(row,engine);disabled["enabled"]=False;ws.atomic(source/"config.json",json.dumps(disabled))
            if source==root(row):
                shutil.rmtree(source/'data')
                if (source/"console").exists():shutil.rmtree(source/"console")
                for filename in names[1:]: (source/filename).unlink()
            else:shutil.rmtree(source)
    finally:
        if previous:ws.start(row)
        ws.routes()
    return {'archiveId':archive.name}


def restore_database(row,engine,archive_id,confirmation):
    ws.mount_disk(row)
    if not isinstance(engine,str) or engine not in allowed_engines(row) or confirmation!=row['project_name']+'/'+engine:ws.error('Confirm a registered project database engine',422)
    if config(row,engine):ws.error('Delete or archive the existing development database first')
    if not isinstance(archive_id,str) or not re.fullmatch(r'[a-f0-9]{10}-[a-f0-9]{12}',archive_id):ws.error('Invalid database archive ID',422)
    if not any(a['archiveId']==archive_id and a['engine']==engine for a in archive_list(row)):ws.error('Database archive target mismatch',404)
    previous=bool(row['desired']);ws.stop(row);ws.change(row,desired=0,state='stopped');ws.mount_disk(row)
    target=root(row)/engine;archive=ws.ARCHIVES/archive_id
    try:
        with ws.retention.locked():
            meta=json.loads((archive/'metadata.json').read_text());source=archive/'database.tar.gz'
            with source.open('rb') as handle:digest=hashlib.file_digest(handle,'sha256').hexdigest()
            if digest!=meta['sha256']:ws.error('Database recovery archive checksum mismatch')
            inventory(source);root(row).mkdir(mode=0o700,exist_ok=True)
            with tempfile.TemporaryDirectory(dir=root(row),prefix='.restore-') as staging:
                staging=Path(staging)
                ws.run('tar','-xzf',source,'--numeric-owner','-C',staging,timeout=600)
                data=json.loads((staging/'config.json').read_text())
                if data.get('engine')!=engine:ws.error('Database recovery engine mismatch')
                data['enabled']=False;ws.atomic(staging/'config.json',json.dumps(data))
                os.rename(staging,target)
    finally:
        if previous:ws.start(row)
        ws.routes()
    return view(row,engine)
