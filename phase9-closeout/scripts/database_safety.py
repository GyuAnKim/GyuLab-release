"""Identity, dependency and content checks for managed database operations."""

import gzip
import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
import time
from pathlib import Path


ENGINES = {"postgres": 5432, "mysql": 3306, "mongodb": 27017}
PROTECTED = {"admin", "api", "main", "portfolio", "postgres", "mysql", "mongodb", "ns", "server", "db", "monitor", "storage", "staging", "test", "ai", "default"}
SIMULATION_PROJECTS = frozenset({"delete-test", "phase9-validation", "phase9-final-check"})


def managed_names(project, engine):
    if engine not in ENGINES or project in PROTECTED or not re.fullmatch(r"[a-z][a-z0-9-]{1,39}", project):
        raise ValueError("Invalid or protected project/database engine")
    suffix = hashlib.sha256(project.encode()).hexdigest()[:12]
    if engine == "mysql":
        database = "gyu" + project.replace("-", "_")[:12].replace("_", "") + suffix
        return database, database + "u"
    database = f"gyu_{project.replace('-', '_')}_{suffix}"
    return database, database + "_u"


def validate_identity(project, engine, database, username):
    if (database, username) != managed_names(project, engine):
        raise RuntimeError("Database identity does not match its registered project; protected")


def credentials_for(target):
    project, engine = target["project"], target["engine"]
    database, username = target["database_name"], target["username"]
    validate_identity(project, engine, database, username)
    path = Path(target["credential_path"])
    expected = Path("/var/lib/gyulab/databases/credentials") / f"{project}-{engine}.json"
    if path != expected or path.is_symlink() or not path.is_file() or path.stat().st_uid != 0 or path.stat().st_mode & 0o077:
        raise RuntimeError("Unsafe database credential file")
    data = json.loads(path.read_text())
    expected_fields = {"project": project, "engine": engine, "database": database, "username": username, "host": engine, "port": ENGINES[engine]}
    if any(data.get(key) != value for key, value in expected_fields.items()) or not re.fullmatch(r"[a-f0-9]{64}", data.get("password", "")):
        raise RuntimeError("Credential identity mismatch")
    if engine == "mongodb" and data.get("auth_source") != database:
        raise RuntimeError("Invalid MongoDB authentication database")
    if target["host"] != engine or target["port"] != ENGINES[engine]:
        raise RuntimeError("Registry engine endpoint mismatch")
    return data


def run(args, data=None, timeout=180):
    result = subprocess.run(args, input=data, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"Database utility failed ({args[0]} {args[1] if len(args)>1 else ''})")
    return result.stdout


def pg_command(container, database):
    return ["docker", "exec", "-i", container, "sh", "-c", 'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -X -qAt -h 127.0.0.1 -U "$POSTGRES_USER" -d "$1" -v ON_ERROR_STOP=1', "sh", database]


def pg_query(database, sql, container="postgres"):
    return run(pg_command(container, database), sql.encode()).decode().strip()


def mysql_command(container, database=None):
    args = ["docker", "exec", "-i", container, "sh", "-c", 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -u root --batch --raw --skip-column-names "$@"', "sh"]
    if database:
        args.append(f"--database={database}")
    return args


def mysql_query(sql, database=None, container="mysql"):
    return run(mysql_command(container, database), sql.encode()).decode().strip()


def mongo_query(script, container="mongodb"):
    prefix = '''const conn = new Mongo("mongodb://127.0.0.1:27017");
const admin = conn.getDB("admin");
const auth=admin.auth(process.env.MONGO_INITDB_ROOT_USERNAME,process.env.MONGO_INITDB_ROOT_PASSWORD);
if(auth!==1 && auth?.ok!==1) throw new Error("Authentication failed");\n'''
    result = run(["docker", "exec", "-i", container, "mongosh", "--nodb", "--quiet", "--file", "/dev/stdin"], (prefix+script).encode(), timeout=600).decode().strip()
    return result.splitlines()[-1] if result else ""


def sql_identifier(value, quote):
    return quote + value.replace(quote, quote * 2) + quote


def mysql_literal(value):
    return f"CONVERT(0x{value.encode().hex()} USING utf8mb4)"


def output_digest(command, sql):
    # Stream the ordered row hashes to disk, never their underlying record values.
    with tempfile.TemporaryFile() as output:
        result = subprocess.run(command, input=sql.encode(), stdout=output, stderr=subprocess.DEVNULL, timeout=600)
        if result.returncode:
            raise RuntimeError("Unable to compute database content checksum")
        output.seek(0)
        digest = hashlib.sha256()
        for line in output:
            if line.strip() == b"UNHASHABLE":
                raise RuntimeError("Database contains an unhashable row")
            digest.update(line)
        return digest.hexdigest()


def postgres_snapshot(database, container):
    query = lambda sql: pg_query(database, sql, container)
    schema = run(["docker", "exec", container, "sh", "-c", 'PGPASSWORD="$POSTGRES_PASSWORD" exec pg_dump -h 127.0.0.1 -U "$POSTGRES_USER" --schema-only --no-owner --no-acl -d "$1"', "sh", database], timeout=300)
    schema = b"\n".join(line for line in schema.splitlines() if not line.startswith((b"\\restrict ", b"\\unrestrict ", b"-- Dumped ")))
    snapshot = {"schema": hashlib.sha256(schema).hexdigest(), "tables": [], "sequences": query("SELECT to_jsonb(s)::text FROM pg_sequences s WHERE schemaname NOT IN ('pg_catalog','information_schema') ORDER BY schemaname,sequencename;")}
    tables = query("SELECT json_build_array(n.nspname,c.relname) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind IN ('r','p','m') AND n.nspname NOT LIKE 'pg_%' AND n.nspname<>'information_schema' ORDER BY n.nspname,c.relname;")
    for line in tables.splitlines():
        namespace, name = json.loads(line)
        identifier = sql_identifier(namespace, '"') + "." + sql_identifier(name, '"')
        digest = output_digest(pg_command(container, database), f"SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') FROM {identifier} t ORDER BY 1;")
        snapshot["tables"].append((namespace, name, digest))
    snapshot["large_objects"] = output_digest(pg_command(container, database), "SELECT loid,pageno,encode(sha256(data),'hex') FROM pg_largeobject ORDER BY loid,pageno;")
    return snapshot


def mysql_snapshot(database, container):
    query = lambda sql: mysql_query(sql, database, container)
    snapshot = {"tables": [], "metadata": []}
    tables = query("SELECT HEX(TABLE_NAME),TABLE_TYPE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME;")
    for line in tables.splitlines():
        hex_name, table_type = line.split("\t", 1)
        name = bytes.fromhex(hex_name).decode()
        quoted = sql_identifier(name, '`')
        definition = query(f"SHOW CREATE TABLE {quoted};")
        digest = None
        if table_type == "BASE TABLE":
            columns = query(f"SELECT HEX(COLUMN_NAME) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME={mysql_literal(name)} ORDER BY ORDINAL_POSITION;")
            parts = []
            for column in columns.splitlines():
                identifier = sql_identifier(bytes.fromhex(column).decode(), '`')
                parts.append(f"IF({identifier} IS NULL,'N;',CONCAT('V',HEX(CAST({identifier} AS BINARY)),';'))")
            if not parts:
                raise RuntimeError("Table has no inspectable columns")
            sql = f"SELECT IFNULL(SHA2(CONCAT({','.join(parts)}),256),'UNHASHABLE') FROM {quoted} ORDER BY 1;"
            digest = output_digest(mysql_command(container, database), sql)
        snapshot["tables"].append((name, table_type, definition, digest))
    for table, schema_field, fields, sort in (
        ("TRIGGERS", "TRIGGER_SCHEMA", "TRIGGER_NAME,EVENT_MANIPULATION,EVENT_OBJECT_TABLE,ACTION_ORDER,ACTION_STATEMENT,ACTION_TIMING,DEFINER,SQL_MODE", "TRIGGER_NAME"),
        ("ROUTINES", "ROUTINE_SCHEMA", "ROUTINE_NAME,ROUTINE_TYPE,DTD_IDENTIFIER,ROUTINE_DEFINITION,IS_DETERMINISTIC,SQL_DATA_ACCESS,SECURITY_TYPE,DEFINER,SQL_MODE", "ROUTINE_NAME,ROUTINE_TYPE"),
        ("EVENTS", "EVENT_SCHEMA", "EVENT_NAME,EVENT_DEFINITION,EVENT_TYPE,STATUS,EXECUTE_AT,INTERVAL_VALUE,INTERVAL_FIELD,STARTS,ENDS,DEFINER,SQL_MODE", "EVENT_NAME"),
    ):
        snapshot["metadata"].append(query(f"SELECT JSON_ARRAY({fields}) FROM information_schema.{table} WHERE {schema_field}=DATABASE() ORDER BY {sort};"))
    return snapshot


def mongo_snapshot(database, container):
    script = '''
const crypto = require('crypto');
const target=conn.getDB(DBNAME);
const infos=target.getCollectionInfos().filter(x=>!x.name.startsWith('system.buckets.') && x.name!=='system.views');
infos.sort((a,b)=>a.name.localeCompare(b.name));
const result=[];
for(const item of infos){
  const entry={name:item.name,type:item.type,options:item.options};
  if(item.type!=='view'){
    const collection=target.getCollection(item.name);
    entry.indexes=collection.getIndexes().sort((a,b)=>a.name.localeCompare(b.name));
    const rows=[];
    collection.find({}).forEach(document=>{
      rows.push(crypto.createHash('sha256').update(EJSON.stringify(document,null,0,{relaxed:false})).digest('hex'));
    });
    rows.sort();
    const hash=crypto.createHash('sha256');
    for(const row of rows) hash.update(row+'\\n');
    entry.count=rows.length;entry.sha256=hash.digest('hex');
  }
  result.push(entry);
}
print(EJSON.stringify(result,null,0,{relaxed:false}));
'''.replace('DBNAME', json.dumps(database))
    return json.loads(mongo_query(script, container))


def snapshot(engine, database, container=None):
    if not re.fullmatch(r"[a-z0-9_]{1,63}", database):
        raise ValueError("Unsafe database snapshot name")
    container = container or engine
    return {"postgres": postgres_snapshot, "mysql": mysql_snapshot, "mongodb": mongo_snapshot}[engine](database, container)


def mysql_restore_project(source, database, username, password, container="mysql"):
    if not re.fullmatch(r"[a-z0-9_]{1,63}", database) or not re.fullmatch(r"[a-z0-9_]{1,32}", username) or not re.fullmatch(r"[a-f0-9]{64}", password):
        raise ValueError("Unsafe MySQL restoration identity")
    args = ["docker", "exec", "-i", container, "sh", "-c", 'IFS= read -r MYSQL_PWD; export MYSQL_PWD; exec mysql --protocol=TCP -h 127.0.0.1 -u "$1" --database="$2" --binary-mode', "sh", username, database]
    with gzip.open(source, "rb") as archive, tempfile.TemporaryFile() as input_file:
        input_file.write(password.encode() + b"\n")
        for block in iter(lambda: archive.read(1024 * 1024), b""):
            input_file.write(block)
        input_file.seek(0)
        result = subprocess.run(args, stdin=input_file, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
    if result.returncode:
        raise RuntimeError("MySQL restoration failed")


def scratch_restore(engine, project, database, username, source):
    """Restore into a network-isolated container using the real engine image and role name."""
    validate_identity(project, engine, database, username)
    name = f"gyulab-restore-{engine}-{secrets.token_hex(8)}"
    root_password = secrets.token_hex(32)
    password = secrets.token_hex(32)
    image = run(["docker", "inspect", "--format", "{{.Image}}", engine]).decode().strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise RuntimeError("Unexpected database engine image")
    values = {"postgres": {"POSTGRES_USER": "postgres", "POSTGRES_PASSWORD": root_password, "POSTGRES_DB": "postgres"},
              "mysql": {"MYSQL_ROOT_PASSWORD": root_password, "MYSQL_DATABASE": database, "MYSQL_USER": username, "MYSQL_PASSWORD": password},
              "mongodb": {"MONGO_INITDB_ROOT_USERNAME": "gyulab_restore_root", "MONGO_INITDB_ROOT_PASSWORD": root_password, "GYULAB_RESTORE_PASSWORD": password}}[engine]
    with tempfile.TemporaryDirectory(prefix="gyulab-restore-env-") as directory:
        env = Path(directory) / "credentials.env"
        env.write_text("".join(f"{key}={value}\n" for key, value in values.items()))
        env.chmod(0o600)
        started = False
        try:
            args = ["docker", "run", "-d", "--rm", "--network", "none", "--memory", "1g", "--cpus", "2", "--name", name, "--label", "org.gyulab.restore-validation=true", "--env-file", str(env), image]
            if engine == "mysql":
                args.append("--event-scheduler=OFF")
            run(args)
            started = True
            process = {"postgres": "postgres", "mysql": "mysqld", "mongodb": "mongod"}[engine]
            for _ in range(90):
                try:
                    if run(["docker", "exec", name, "cat", "/proc/1/comm"]).decode().strip() != process:
                        raise RuntimeError("Engine initializing")
                    if engine == "postgres":
                        pg_query("postgres", "SELECT 1;", name)
                    elif engine == "mysql":
                        mysql_query("SELECT 1;", database, name)
                    else:
                        mongo_query("print('READY');", name)
                    break
                except RuntimeError:
                    time.sleep(2)
            else:
                raise RuntimeError("Isolated restore engine failed to become ready")
            if engine == "postgres":
                pg_query("postgres", f'CREATE ROLE "{username}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD \'{password}\';', name)
                pg_query("postgres", f'CREATE DATABASE "{database}" OWNER "{username}" TEMPLATE template0;', name)
                result_args = ["docker", "exec", "-i", name, "sh", "-c", 'PGPASSWORD="$POSTGRES_PASSWORD" exec pg_restore -h 127.0.0.1 -U "$POSTGRES_USER" --dbname="$1" --role="$2" --no-owner --no-acl --exit-on-error --single-transaction', "sh", database, username]
                with source.open("rb") as file:
                    result = subprocess.run(result_args, stdin=file, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
                if result.returncode:
                    raise RuntimeError("Isolated PostgreSQL restore failed")
            elif engine == "mysql":
                mysql_restore_project(source, database, username, password, name)
            else:
                mongo_query(f'const target=conn.getDB({json.dumps(database)});target.createUser({{user:{json.dumps(username)},pwd:{json.dumps(password)},roles:[{{role:"readWrite",db:{json.dumps(database)}}}]}});print("READY");', name)
                args = ["docker", "exec", "-i", name, "sh", "-c", 'exec mongorestore --host=127.0.0.1 --username="$1" --password="$GYULAB_RESTORE_PASSWORD" --authenticationDatabase="$2" --archive --gzip --stopOnError --nsInclude="$2.*"', "sh", username, database]
                with source.open("rb") as file:
                    result = subprocess.run(args, stdin=file, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
                if result.returncode:
                    raise RuntimeError("Isolated MongoDB restore failed")
            return snapshot(engine, database, name)
        finally:
            if started:
                stopped = subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if stopped.returncode:
                    raise RuntimeError("Isolated validation container cleanup failed")


def validate_backup_contents(conn, backup_id):
    from database_backup import verify_backup
    row = conn.execute("SELECT * FROM database_backups WHERE id=?", (backup_id,)).fetchone()
    if row is None:
        raise ValueError("Backup not found")
    database, username = managed_names(row["project_name"], row["engine"])
    if database != row["database_name"]:
        raise RuntimeError("Backup database identity mismatch")
    source = verify_backup(conn, backup_id)
    return scratch_restore(row["engine"], row["project_name"], database, username, source)


def dependency_guard(target):
    engine, database, username = target["engine"], target["database_name"], target["username"]
    validate_identity(target["project"], engine, database, username)
    if engine == "postgres":
        role = pg_query("postgres", f"SELECT count(*) FROM pg_roles WHERE rolname='{username}' AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls);")
        if role != "1":
            raise RuntimeError("PostgreSQL role missing or has elevated privileges")
        external = pg_query("postgres", f"""SELECT count(*) FROM pg_shdepend s JOIN pg_roles r ON r.oid=s.refobjid JOIN pg_database d ON d.datname='{database}' WHERE r.rolname='{username}' AND s.refclassid='pg_authid'::regclass AND s.dbid<>d.oid AND NOT (s.dbid=0 AND s.classid='pg_database'::regclass AND s.objid=d.oid);""")
        membership = pg_query("postgres", f"SELECT count(*) FROM pg_auth_members WHERE roleid=(SELECT oid FROM pg_roles WHERE rolname='{username}') OR member=(SELECT oid FROM pg_roles WHERE rolname='{username}');")
        owned = pg_query("postgres", f"SELECT count(*) FROM pg_database d JOIN pg_roles r ON d.datdba=r.oid WHERE d.datname='{database}' AND r.rolname='{username}';")
        unsupported = pg_query(database, "SELECT (SELECT count(*) FROM pg_foreign_server)+(SELECT count(*) FROM pg_subscription WHERE subdbid=(SELECT oid FROM pg_database WHERE datname=current_database()));")
        settings = pg_query("postgres", f"SELECT count(*) FROM pg_db_role_setting WHERE setdatabase=(SELECT oid FROM pg_database WHERE datname='{database}');")
        same_defaults = pg_query("postgres", f"SELECT count(*) FROM pg_database d, pg_database t WHERE d.datname='{database}' AND t.datname='template0' AND d.encoding=t.encoding AND d.datcollate=t.datcollate AND d.datctype=t.datctype AND d.datlocprovider=t.datlocprovider AND d.datlocale IS NOT DISTINCT FROM t.datlocale;")
        if external != "0" or membership != "0" or owned != "1" or unsupported != "0" or settings != "0" or same_defaults != "1":
            raise RuntimeError("PostgreSQL has additional role, foreign database or database-level dependencies; destructive action blocked")
    elif engine == "mysql":
        users = mysql_query(f"SELECT count(*) FROM mysql.user WHERE User='{username}' AND Host='%';")
        all_hosts = mysql_query(f"SELECT count(*) FROM mysql.user WHERE User='{username}';")
        grants = mysql_query(f"SHOW GRANTS FOR '{username}'@'%';").splitlines()
        allowed = (f"GRANT USAGE ON *.* TO `{username}`@`%`", f"GRANT ALL PRIVILEGES ON `{database}`.* TO `{username}`@`%`")
        if users != "1" or all_hosts != "1" or set(grants) != set(allowed):
            raise RuntimeError("MySQL account has unexpected privileges or identities")
        foreign_keys = mysql_query(f"SELECT count(*) FROM information_schema.KEY_COLUMN_USAGE WHERE REFERENCED_TABLE_SCHEMA IS NOT NULL AND ((TABLE_SCHEMA='{database}' AND REFERENCED_TABLE_SCHEMA<>'{database}') OR (REFERENCED_TABLE_SCHEMA='{database}' AND TABLE_SCHEMA<>'{database}'));")
        views = mysql_query(f"SELECT count(*) FROM information_schema.VIEW_TABLE_USAGE WHERE ((VIEW_SCHEMA='{database}' AND TABLE_SCHEMA<>'{database}') OR (TABLE_SCHEMA='{database}' AND VIEW_SCHEMA<>'{database}'));")
        definers = 0
        for table, schema_field in (("VIEWS", "TABLE_SCHEMA"), ("TRIGGERS", "TRIGGER_SCHEMA"), ("ROUTINES", "ROUTINE_SCHEMA"), ("EVENTS", "EVENT_SCHEMA")):
            definers += int(mysql_query(f"SELECT count(*) FROM information_schema.{table} WHERE ({schema_field}='{database}' AND DEFINER<>'{username}@%') OR ({schema_field}<>'{database}' AND DEFINER='{username}@%');"))
        events = mysql_query(f"SELECT count(*) FROM information_schema.EVENTS WHERE EVENT_SCHEMA='{database}' AND STATUS='ENABLED';")
        defaults = mysql_query(f"SELECT count(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{database}' AND DEFAULT_CHARACTER_SET_NAME='utf8mb4' AND DEFAULT_COLLATION_NAME='utf8mb4_0900_ai_ci';")
        if foreign_keys != "0" or views != "0" or definers or events != "0" or defaults != "1":
            raise RuntimeError("MySQL cross-schema dependencies, enabled events or unsupported database settings detected; destructive action blocked")
    else:
        script = f'''const target=conn.getDB({json.dumps(database)}); const user={json.dumps(username)};
const users=target.runCommand({{usersInfo:1}}); const all=admin.runCommand({{usersInfo:{{forAllDBs:true}}}}); const roles=target.runCommand({{rolesInfo:1,showBuiltinRoles:false}});
const match=users.ok===1 && all.ok===1 && roles.ok===1 && users.users.length===1 && users.users[0].user===user && users.users[0].roles.length===1 && users.users[0].roles[0].role==='readWrite' && users.users[0].roles[0].db===target.getName() && roles.roles.length===0 && !all.users.some(u=>u.db!==target.getName() && u.roles.some(r=>r.db===target.getName()));
print(match?'SAFE':'UNSAFE');'''
        if mongo_query(script) != "SAFE":
            raise RuntimeError("MongoDB user or role dependencies detected; destructive action blocked")


def guard_destructive(conn, target):
    from database_network import require_detached
    from database_delete_confirm import check_connections
    credentials_for(target)
    require_detached(conn, target)
    dependency_guard(target)
    check_connections(target["engine"], target["database_name"], target["username"])
