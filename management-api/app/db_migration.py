"""Approved, versioned schema migrations for registered project databases."""
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
from pathlib import Path
from contextlib import closing
from . import core

ROOT = Path('/var/lib/gyulab/management/migrations')
LEDGER = 'gyulab_schema_migrations'
MANIFEST = 'gyulab-migrations.json'


def fail(message, status=409):
    raise core.CoreError(message, status)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,47}', value) or value.startswith('gyulab_schema_'):
        fail('Invalid or reserved migration identifier', 422)
    return value


def exact(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys.split()):
        fail('Invalid migration fields', 422)


def coltype(value, engine):
    if not isinstance(value, str): fail('Invalid column type',422)
    if value in ('integer','bigint','text','boolean','date','timestamp'):
        return value.upper()
    if re.fullmatch(r'varchar\([1-9][0-9]{0,2}\)', value) or re.fullmatch(r'decimal\([1-9][0-9]?,[0-9]{1,2}\)', value):
        return value.upper()
    fail('Unsupported column type',422)


def compile_operation(engine, operation):
    if not isinstance(operation, dict): fail('Invalid migration operation',422)
    kind=operation.get('op')
    if engine=='mongodb':
        if kind=='create_collection':
            exact(operation,'op collection'); return {'op':kind,'collection':identifier(operation['collection'])}
        if kind=='create_index':
            exact(operation,'op collection name fields unique')
            fields=operation['fields']
            if not isinstance(fields,dict) or not fields or len(fields)>8 or any(type(v) is not int or v not in (-1,1) for v in fields.values()) or type(operation['unique']) is not bool: fail('Invalid MongoDB index',422)
            return {'op':kind,'collection':identifier(operation['collection']),'name':identifier(operation['name']),'fields':{identifier(k):v for k,v in fields.items()},'unique':operation['unique']}
        fail('Unsupported MongoDB migration operation',422)
    quote='"' if engine=='postgres' else '`'
    def ident(value):return quote+identifier(value)+quote
    def table(value):return ('public.' if engine=='postgres' else '')+ident(value)
    def column(value):
        exact(value,'name type nullable')
        if type(value['nullable']) is not bool:fail('Invalid nullable flag',422)
        return ident(value['name'])+' '+coltype(value['type'],engine)+('' if value['nullable'] else ' NOT NULL')
    if kind=='create_table':
        exact(operation,'op table columns'); columns=operation['columns']
        if not isinstance(columns,list) or not 1<=len(columns)<=32:fail('Invalid column list',422)
        return 'CREATE TABLE '+table(operation['table'])+' ('+', '.join(column(c) for c in columns)+');'
    if kind=='add_column':
        exact(operation,'op table column');return 'ALTER TABLE '+table(operation['table'])+' ADD COLUMN '+column(operation['column'])+';'
    if kind=='rename_column':
        exact(operation,'op table from to');return 'ALTER TABLE '+table(operation['table'])+' RENAME COLUMN '+ident(operation['from'])+' TO '+ident(operation['to'])+';'
    if kind=='rename_table':
        exact(operation,'op table to');return 'ALTER TABLE '+table(operation['table'])+' RENAME TO '+ident(operation['to'])+';'
    if kind=='create_index':
        exact(operation,'op table name columns unique');cols=operation['columns']
        if not isinstance(cols,list) or not 1<=len(cols)<=8 or type(operation['unique']) is not bool:fail('Invalid index',422)
        return 'CREATE '+('UNIQUE ' if operation['unique'] else '')+'INDEX '+ident(operation['name'])+' ON '+table(operation['table'])+' ('+', '.join(ident(v) for v in cols)+');'
    if kind=='alter_column_type' and engine=='postgres':
        exact(operation,'op table column type');return 'ALTER TABLE '+table(operation['table'])+' ALTER COLUMN '+ident(operation['column'])+' TYPE '+coltype(operation['type'],engine)+';'
    if kind=='alter_column_type' and engine=='mysql':
        exact(operation,'op table column type nullable');return 'ALTER TABLE '+table(operation['table'])+' MODIFY COLUMN '+column({'name':operation['column'],'type':operation['type'],'nullable':operation['nullable']})+';'
    fail('Unsupported schema migration operation',422)


def library():
    if str(core.SCRIPTS) not in sys.path:sys.path.insert(0,str(core.SCRIPTS))
    import database_safety, database_operations, database_network, database_recovery
    return database_safety,database_operations,database_network,database_recovery


def targets(project):
    return {r['engine']:r for r in core.registry("SELECT d.*,p.name project,COALESCE(c.status,'detached') connection_status FROM databases d JOIN projects p ON p.id=d.project_id LEFT JOIN database_connections c ON c.database_id=d.id WHERE d.project_id=? AND d.status='active'",(project['id'],))}


def execute_sql(target, text):
    safety,*_=library(); engine=target['engine']; db=target['database_name']
    safety.credentials_for(target)
    if engine=='postgres':
        return safety.pg_query(db,text)
    return safety.mysql_query(text,db)


def mongo(target, text):
    safety,*_=library();safety.credentials_for(target)
    return safety.mongo_query('const d=conn.getDB('+json.dumps(target['database_name'])+');'+text)


def ledger(target):
    engine=target['engine']
    if engine=='mongodb':
        result=mongo(target,'print(JSON.stringify(d.getCollection("'+LEDGER+'").find({}, {_id:0,id:1,checksum:1}).toArray()));')
        return {r['id']:r['checksum'] for r in json.loads(result)}
    if engine=='postgres':
        exists=execute_sql(target,"SELECT to_regclass('public."+LEDGER+"') IS NOT NULL;")=='t'
        query='SELECT id||\'|\'||checksum FROM public.'+LEDGER+' ORDER BY id;'
    else:
        exists=execute_sql(target,"SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name='"+LEDGER+"';")=='1'
        query='SELECT CONCAT(id,\'|\',checksum) FROM '+LEDGER+' ORDER BY id;'
    return dict(line.split('|',1) for line in execute_sql(target,query).splitlines()) if exists else {}


def plan(project, stage, commit):
    path=stage/MANIFEST
    if path.exists():
        if not path.is_file() or path.stat().st_size>65536:fail('Invalid migration manifest',422)
        try: contents=json.loads(path.read_text())
        except (ValueError,UnicodeError):fail('Invalid migration manifest JSON',422)
        exact(contents,'version migrations'); items=contents['migrations']
        if contents['version']!=1 or not isinstance(items,list) or len(items)>100:fail('Invalid migration manifest version or length',422)
    else:items=[]
    dbs=targets(project); known={engine:ledger(r) for engine,r in dbs.items()}; seen={engine:{} for engine in dbs}; pending=[]
    for item in items:
        exact(item,'id engine operations'); mid=item['id']; engine=item['engine'];ops=item['operations']
        if not isinstance(mid,str) or not re.fullmatch(r'[0-9]{4,12}_[a-z0-9_]{1,40}',mid) or not isinstance(engine,str) or engine not in dbs or not isinstance(ops,list) or not 1<=len(ops)<=32:fail('Invalid migration ID, target engine or operations',422)
        if mid in seen[engine] or (seen[engine] and mid<=max(seen[engine])):fail('Migration IDs must be unique and ordered for each engine',422)
        checksum=digest(item);seen[engine][mid]=checksum
        commands=[compile_operation(engine,op) for op in ops]
        if mid in known[engine]:
            if known[engine][mid]!=checksum:fail('Previously applied migration was modified: '+mid)
        else:
            if known[engine] and mid<=max(known[engine]):fail('Migration cannot be inserted before applied history')
            pending.append({'id':mid,'engine':engine,'databaseId':str(dbs[engine]['id']),'database':dbs[engine]['database_name'],'checksum':checksum,'operations':ops,'commands':commands})
    if any(set(known[e])-set(seen[e]) for e in dbs):fail('Selected commit omits applied migration history; use a forward migration')
    backup_targets=[{'engine':engine,'database':row['database_name'],'databaseId':str(row['id']),'connection':row['connection_status']} for engine,row in sorted(dbs.items()) if row['connection_status']=='attached' or any(m['engine']==engine for m in pending)] if pending else []
    result={'project':project['name'],'projectId':str(project['id']),'commitSha':commit,'pending':pending,'backupTargets':backup_targets}
    result['planId']=digest(result)
    return result


def apply(target, migrations):
    engine=target['engine']; username=target['username']
    if engine=='mongodb':
        for migration in migrations:
            for op in migration['commands']:
                data=json.dumps(op)
                result=mongo(target,'const o='+data+';if(o.op==="create_collection"){if(d.createCollection(o.collection).ok!==1)throw Error("create failed");}else{d.getCollection(o.collection).createIndex(o.fields,{name:o.name,unique:o.unique});}print("OK");')
                if result!='OK':fail('MongoDB schema change failed')
            mongo(target,'d.getCollection("'+LEDGER+'").insertOne('+json.dumps({'_id':migration['id'],'id':migration['id'],'checksum':migration['checksum']})+');print("OK");')
    else:
        prefix='public.' if engine=='postgres' else ''
        sql=[f'CREATE TABLE IF NOT EXISTS {prefix}{LEDGER} (id VARCHAR(64) PRIMARY KEY, checksum VARCHAR(64) NOT NULL);']
        for migration in migrations:
            sql.extend(migration['commands']);sql.append(f"INSERT INTO {prefix}{LEDGER}(id,checksum) VALUES ('{migration['id']}','{migration['checksum']}');")
        if engine=='postgres':
            sql=['BEGIN;',f'SET LOCAL ROLE "{username}";','SET LOCAL statement_timeout=\'60s\';',*sql,'COMMIT;']
        execute_sql(target,'\n'.join(sql))


def journal_path(name):
    return ROOT/(core.valid_project(name)+'.json')


def blocked(name):
    return isinstance(name,str) and bool(re.fullmatch(r"[a-z][a-z0-9-]{1,39}",name)) and (ROOT/(name+".json")).is_file()


def ensure_ready(name):
    if blocked(name):fail('Unresolved migration recovery journal; project requires administrator recovery',503)


def atomic(path, content, mode=0o600):
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.migration-')
    try:
        with os.fdopen(fd,'w') as f:f.write(content);f.flush();os.fsync(f.fileno());os.fchmod(f.fileno(),mode)
        os.replace(tmp,path)
        directory=os.open(path.parent,os.O_DIRECTORY)
        try:os.fsync(directory)
        finally:os.close(directory)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


class MigrationRun:
    """Held under the existing exclusive provisioning lock during the live switch."""
    def __init__(self, project, plan, compose, log, snapshot_id):
        self.project=project;self.name=project['name'];self.plan=plan;self.compose=compose;self.log=log
        self.path=journal_path(self.name);self.site=Path('/etc/nginx/sites-available')/('gyulab-'+self.name)
        self.dbs=targets(project); self.targets={t['engine']:self.dbs[t['engine']] for t in plan['backupTargets']}
        ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
        ensure_ready(self.name)
        if self.site.is_symlink() or not self.site.is_file() or self.site.stat().st_uid!=0:fail('Unsafe project Nginx configuration')
        source=self.site.read_text(); pattern=r'location\s+/\s*\{'
        if len(re.findall(pattern,source))!=1:fail('Unsupported project routing layout; migration requires maintenance gate')
        self.maintenance=re.sub(pattern,lambda m:m.group(0)+'\n        allow 127.0.0.1;\n        deny all;',source,count=1)
        self.record={'project':self.name,'projectId':str(project['id']),'commit':plan['commitSha'],'snapshot':snapshot_id,'nginx':source,'mode':self.site.stat().st_mode&0o777,'backups':{},'originallyAttached':[e for e,r in self.targets.items() if r['connection_status']=='attached'],'targets':{e:str(r['id']) for e,r in self.targets.items()},'mutated':[],'state':'preparing'}
        if any(r['connection_status'] not in ('attached','detached') for r in self.targets.values()):fail('Resolve database connectivity before migration')

    def save(self):atomic(self.path,json.dumps(self.record))

    def connection(self):
        db=sqlite3.connect(core.REGISTRY,timeout=10);db.row_factory=sqlite3.Row;return db

    def set_attachment(self, conn, target, attach):
        safety,_,network,_=library();state=conn.execute('SELECT status FROM database_connections WHERE database_id=?',(target['id'],)).fetchone()
        if bool(state and state[0]=='attached')==attach:return
        network.mutate_connection(conn,self.name,target['engine'],target,safety.credentials_for(target) if attach else None,attach)

    def suspend_console(self, conn, target):
        # Reuse the Core console identity checks; retain only the exact target grant
        # in the protected journal so interrupted migrations can restore it.
        safety,_,network,_=library()
        from database_delete_confirm import check_connections
        safety.credentials_for(target)
        network.require_detached(conn,target)
        check_connections(target['engine'],target['database_name'],target['username'])
        engine=target['engine'];saved=self.record.setdefault('consoleGrants',{})
        if engine=='mongodb':
            from database_console_safety import CONSOLE_ENV, CONSOLE_USER, role_action
            if not CONSOLE_ENV.is_file():return
            state=role_action(conn,target,'inspect')
            if state=='ABSENT':return
            if state!='UNCHANGED':fail('MongoDB console account has unexpected privileges')
            if engine not in saved:
                database=json.dumps(target['database_name'])
                present=safety.mongo_query('const u=admin.getUser('+json.dumps(CONSOLE_USER)+');print(u.roles.some(r=>r.role==="readWrite"&&r.db==='+database+')?"YES":"NO");')
                if present not in ('YES','NO'):fail('Could not inspect managed MongoDB grant')
                if present=='YES':saved[engine]={'original':True};self.save()
            if role_action(conn,target,'suspend') not in ('CHANGED','UNCHANGED'):fail('Could not suspend managed MongoDB grant')
        elif engine=='mysql':
            from . import mysql_console
            if not mysql_console.MARKER.is_file():return
            info=json.loads(mysql_console.MARKER.read_text());host=mysql_console.console_host()
            if info.get('username')!=mysql_console.USERNAME or info.get('host')!=host:fail('MySQL console identity changed')
            account=mysql_console.account(host)
            partial=mysql_console.admin('SELECT @@GLOBAL.partial_revokes;')=='1'
            schema=target['database_name'] if partial else target['database_name'].replace('_',r'\_')
            scope=f'`{schema}`.*'
            if engine not in saved:
                mysql_console.verify_grants(host)
                grants=mysql_console.admin(f'SHOW GRANTS FOR {account};').splitlines()
                matching=[m.group(1) for line in grants if (m:=re.match(r'GRANT (.+) ON '+re.escape(scope)+r' TO ',line))]
                if len(matching)!=1:fail('Cannot verify managed MySQL target grant')
                saved[engine]={'host':host,'scope':scope,'privileges':matching[0]};self.save()
            grant=saved[engine]
            if grant['host']!=host or grant['scope']!=scope:fail('MySQL console target changed')
            if any(re.match(r'GRANT .+ ON '+re.escape(scope)+r' TO ',line) for line in mysql_console.admin(f'SHOW GRANTS FOR {account};').splitlines()):
                mysql_console.admin(f'ReVOKE {grant["privileges"]} ON {scope} FROM {account};')
            if any(re.match(r'GRANT .+ ON '+re.escape(scope)+r' TO ',line) for line in mysql_console.admin(f'SHOW GRANTS FOR {account};').splitlines()):fail('Managed MySQL target grant was not suspended')

    def restore_console(self):
        grants=self.record.get('consoleGrants',{})
        with closing(self.connection()) as conn:
            for engine,grant in grants.items():
                target=self.targets[engine]
                live=conn.execute('SELECT status FROM databases WHERE id=?',(target['id'],)).fetchone()
                if not live or live[0]!='active':fail('Cannot restore console privilege before database recovery',503)
                if engine=='mongodb':
                    from database_console_safety import role_action
                    if role_action(conn,target,'restore') not in ('CHANGED','UNCHANGED'):fail('Managed MongoDB grant restoration failed',503)
                elif engine=='mysql':
                    from . import mysql_console
                    host=mysql_console.console_host()
                    if grant['host']!=host:fail('MySQL console network changed',503)
                    mysql_console.admin(f'GRANT {grant["privileges"]} ON {grant["scope"]} TO {mysql_console.account(host)};')
                    mysql_console.verify_grants(host)

    def prepare(self):
        from . import retention
        safety,operations,_,_=library()
        if operations.RECOVERY.exists() and any(operations.RECOVERY.iterdir()):fail('Resolve existing database recovery before migration')
        self.save()
        atomic(self.site,self.maintenance,self.record['mode']);core.command(['nginx','-t']);core.command(['systemctl','reload','nginx'])
        core.command([*self.compose,'stop','app'],timeout=90)
        with closing(self.connection()) as conn:
            for engine,target in self.targets.items():
                if engine in self.record['originallyAttached']:self.set_attachment(conn,target,False)
                self.suspend_console(conn,target)
                safety.guard_destructive(conn,target)
                if conn.execute("SELECT 1 FROM database_deletions d WHERE project_name=? AND engine=? AND status IN ('pending','deleting','failed') AND NOT EXISTS(SELECT 1 FROM database_deletion_cancellations c WHERE c.deletion_id=d.id)",(self.name,engine)).fetchone():fail('Pending database deletion blocks migration')
                retention.capacity_guard('db.backup',{'id':str(target['id'])})
                before=safety.snapshot(engine,target['database_name']);backup,_=operations.fresh_backup(conn,target)
                self.record['backups'][engine]=backup;self.save()
                if safety.validate_backup_contents(conn,backup)!=before:fail('Pre-migration backup content mismatch')
                safety.guard_destructive(conn,target)
                if safety.snapshot(engine,target['database_name'])!=before:fail('Database changed during migration preparation')
                self.log('Verified pre-migration database backup '+backup)
            for engine,target in self.targets.items():
                if not any(m['engine']==engine for m in self.plan['pending']):continue
                safety.guard_destructive(conn,target)
                self.record['mutated'].append(engine);self.record['state']='applying';self.save()
                apply(target,[m for m in self.plan['pending'] if m['engine']==engine])
                applied=ledger(target)
                if any(applied.get(m['id'])!=m['checksum'] for m in self.plan['pending'] if m['engine']==engine):fail('Migration ledger verification failed')
                self.log('Applied approved schema migrations to '+engine)
            for engine in self.record['originallyAttached']:self.set_attachment(conn,self.targets[engine],True)
        # The candidate may write through any originally attached DB during health checks.
        self.record['mutated']=sorted(set(self.record['mutated'])|set(self.record['originallyAttached']))
        self.record['state']='switching';self.save()

    def recover_databases(self):
        if not self.path.exists():return
        safety,operations,_,recovery=library()
        core.command([*self.compose,'stop','app'],timeout=90)
        with closing(self.connection()) as conn:
            for engine in self.record['mutated']:
                target=self.targets[engine];self.set_attachment(conn,target,False);self.suspend_console(conn,target);safety.guard_destructive(conn,target)
                backup=self.record['backups'][engine];source=operations.verify_backup(conn,backup)
                expected=safety.validate_backup_contents(conn,backup)
                recovery.update_status(conn,target['id'],'failed')
                operations.recreate_and_restore(target,source,safety.credentials_for(target))
                if safety.snapshot(engine,target['database_name'])!=expected:fail('Recovered database content mismatch',503)
                recovery.update_status(conn,target['id'],'active');self.log('Restored verified migration backup '+backup)
            for engine in self.record['originallyAttached']:self.set_attachment(conn,self.targets[engine],True)
        self.record['state']='recovered';self.save()

    def finish(self):
        if not self.path.exists():return
        self.restore_console()
        atomic(self.site,self.record['nginx'],self.record['mode']);core.command(['nginx','-t']);core.command(['systemctl','reload','nginx'])
        self.path.unlink()


def resume_recovery(project):
    from . import project_rollback
    name=core.valid_project(project['name'])
    path=journal_path(name)
    if not path.is_file():fail('No unresolved migration recovery',404)
    with open('/run/lock/gyulab-provision.lock','a') as lock:
        project_rollback.acquire_provision_lock(lock,wait_seconds=15)
        record=json.loads(path.read_text())
        if record['projectId']!=str(project['id']) or record['project']!=name:fail('Migration recovery target mismatch')
        run=MigrationRun.__new__(MigrationRun)
        run.project=project;run.name=name;run.path=path;run.record=record;run.log=lambda msg: print('Migration recovery:',msg,flush=True)
        run.site=Path('/etc/nginx/sites-available')/('gyulab-'+name)
        project_dir=Path(project['path'])
        run.compose=['docker','compose','--project-directory',str(project_dir),'-f',str(project_dir/'compose.yaml'),'-p','gyulab-'+name]
        run.targets={engine:core.db_row(identity) for engine,identity in record['targets'].items()}
        if any(t['project']!=name or t['engine']!=engine for engine,t in run.targets.items()):fail('Migration recovery database identity mismatch')
        backup=core.PROJECT_BACKUPS/record['snapshot']
        if backup.parent!=core.PROJECT_BACKUPS or not project_rollback.trusted(backup/'project.tar.gz') or not re.fullmatch(r'sha256:[a-f0-9]{64}',record['oldImage']):fail('Migration recovery snapshot is unavailable',503)
        core.command([*run.compose,'stop','app'],timeout=90)
        # Core bridge recovery requires a registered deployed project; ingress stays gated.
        core.cli('registry','set-status',name,'deployed')
        try:
            run.recover_databases()
            project_rollback.restore_project_source(backup/'project.tar.gz',project_dir)
            core.command(['docker','image','tag',record['oldImage'],record['targetImage']])
            core.command([*run.compose,'up','-d','--no-build','--force-recreate','app'],timeout=180)
            if not project_rollback.health(project):fail('Recovered app health check failed',503)
            previous=record.get('previousRelease')
            if previous:
                from .worker import connection
                with connection() as db:
                    db.execute('UPDATE git_configs SET current_version=?,deployed_commit=?,deployed_message=?,deployed_branch=? WHERE project_id=?',(previous['version'],previous['commitSha'],previous['commitMessage'],previous['branch'],str(project['id'])))
                    db.execute("UPDATE deployments SET status='failed',phase='failed',error_summary='Recovered previous application and database' WHERE id=?",(record.get('deploymentId'),))
            run.finish()
        except BaseException:
            core.command([*run.compose,'stop','app'],timeout=90,required=False)
            core.cli('registry','set-status',name,'failed')
            raise
    return {'message':'Verified database and application recovery completed'}
