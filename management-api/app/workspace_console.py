"""Project-scoped web DB consoles on an isolated workspace network."""
import ipaddress
import http.client
import json
import os
import secrets
import time
from . import platform_config, workspace as ws, workspace_db as db

def console_host(project,engine):return platform_config.console_host(project,engine)
PORTS={'postgres':8080,'mysql':80,'mongodb':8081}
MEMORY={'postgres':512,'mysql':256,'mongodb':256}
IMAGES={'postgres':'gyulab-pgadmin','mysql':'gyulab-phpmyadmin','mongodb':'gyulab-mongo-express'}
IDLE_SECONDS=1800


def name(row,engine):return 'gyu-ws-console-'+row['tag']+'-'+engine

def stamp(row,engine):return ws.RUN/(name(row,engine)+'.json')


def inspect(row,engine):
    result=ws.run('docker','container','inspect',name(row,engine),required=False)
    if result.returncode:return None
    info=json.loads(result.stdout)[0]
    labels=info['Config'].get('Labels') or {}
    if labels.get('gyulab.workspace.console')!=row['tag'] or labels.get('gyulab.workspace.engine')!=engine:ws.error('Console identity mismatch')
    return info


def memory(row):return sum(MEMORY[e] for e in PORTS if stamp(row,e).is_file())


def rules(row,engine,console_ip,workspace_ip,remove=False):
    br=ws.bridge(row);port=str(db.ENGINES[engine][1])
    for args in (['-i',br,'-o',br,'-s',console_ip,'-d',workspace_ip,'-p','tcp','--dport',port,'-j','ACCEPT'],
                 ['-i',br,'-o',br,'-s',workspace_ip,'-d',console_ip,'-p','tcp','--sport',port,'-m','conntrack','--ctstate','ESTABLISHED,RELATED','-j','ACCEPT']):
        ws.rule('DOCKER-USER',args,remove)


def stop(row,engine):
    if engine not in PORTS:return
    path=stamp(row,engine)
    if path.is_file():
        record=json.loads(path.read_text());rules(row,engine,record['consoleIp'],record['workspaceIp'],True);path.unlink()
    info=inspect(row,engine)
    if info:ws.run('docker','rm','-f','-v',name(row,engine),timeout=45)


def reap(row):
    for engine in PORTS:
        path=stamp(row,engine)
        if path.is_file() and time.time()-path.stat().st_mtime>IDLE_SECONDS:stop(row,engine)


def route(row,engine):
    if engine not in PORTS:ws.error('Unsupported console engine',422)
    if not db.config(row,engine) or db.view(row,engine)['state']!='running':ws.error('Development database is stopped')
    path=stamp(row,engine)
    if not path.is_file():ws.error('Open the development database console first',404)
    record=json.loads(path.read_text());info=inspect(row,engine)
    if record.get('httpPort')!=PORTS[engine]:ws.error('Console configuration changed; reopen it',409)
    if not info or not info['State']['Running'] or info['Id']!=record['containerId']:ws.error('Development console is unavailable',503)
    address=info['NetworkSettings']['Networks'][ws.name(row)]['IPAddress']
    if address!=record['consoleIp'] or db.workspace_ip(row)!=record['workspaceIp'] or not ipaddress.ip_address(address).is_private:ws.error('Development console network identity changed',503)
    os.utime(path,None)
    return {'ip':address,'port':PORTS[engine],'projectId':row['project_id'],'engine':engine,'routeId':info['Id'],'consoleHost':console_host(row['project_id'],engine)}


def open_console(row,engine):
    engine=db.engine_for(row,engine)
    state=db.view(row,engine)
    if state['state']!='running':ws.error('Start the workspace and development database first')
    try:
        route(row,engine)
        return {'ready':True,'engine':engine}
    except ws.core.CoreError:
        stop(row,engine)
    for other in PORTS:
        if other!=engine:stop(row,other)
    current=db.inspect(row,engine)
    if (current['Config'].get('Labels') or {}).get('gyulab.workspace.database.bridge')!='v2':
        db.stop(row,engine);db.start(row,engine)
    db.budget(row,console_memory=MEMORY[engine])
    ip=db.workspace_ip(row);credentials=json.loads((db.directory(row,engine)/'connection.json').read_text())
    password=credentials['password'];host=console_host(row['project_id'],engine);base='/console/'+row['project_id']+'/'+engine+'/'
    tool=ws.run('docker','container','inspect','--format','{{.Image}}',IMAGES[engine]).stdout.strip()
    if not tool.startswith('sha256:'):ws.error('Installed database management image unavailable')
    directory=db.directory(row,engine)/'console'
    directory.mkdir(mode=0o700,exist_ok=True)
    mounts=[]
    if engine=='postgres':
        env={'PGADMIN_DEFAULT_EMAIL':f'developer@{platform_config.CONSOLE_DOMAIN}','PGADMIN_LISTEN_PORT':'8080','PGADMIN_DISABLE_POSTFIX':'1','PGADMIN_REPLACE_SERVERS_ON_STARTUP':'True','PGADMIN_DEFAULT_PASSWORD':secrets.token_hex(20),'PGADMIN_CONFIG_SERVER_MODE':'False','PGADMIN_CONFIG_MASTER_PASSWORD_REQUIRED':'False','PGADMIN_CONFIG_ENABLE_PSQL':'False','PGADMIN_CONFIG_MAIL_SERVER':'None','PGADMIN_CONFIG_CHECK_EMAIL_DELIVERABILITY':'False','PGADMIN_CONFIG_SESSION_COOKIE_SECURE':'True','PGADMIN_LISTEN_ADDRESS':'0.0.0.0','GUNICORN_THREADS':'4'}
        servers={'Servers':{'1':{'Name':'Development PostgreSQL','Group':'Development','Host':ip,'Port':5432,'MaintenanceDB':db.DATABASE,'Username':db.USER,'SSLMode':'prefer','PassFile':'/pgadmin4/gyulab.pgpass'}}}
        ws.atomic(directory/'servers.json',json.dumps(servers),0o444)
        ws.atomic(directory/'pgpass',f'{ip}:5432:{db.DATABASE}:{db.USER}:{password}\n',0o600)
        os.chown(directory/'pgpass',5050,5050)
        state_dir=directory/'pgadmin-state'
        state_dir.mkdir(mode=0o700,exist_ok=True)
        os.chown(state_dir,5050,5050)
        mounts=['--mount',f"type=bind,src={directory/'servers.json'},dst=/pgadmin4/servers.json,readonly",'--mount',f"type=bind,src={directory/'pgpass'},dst=/pgadmin4/gyulab.pgpass,readonly",'--mount',f"type=bind,src={state_dir},dst=/var/lib/pgadmin"]
    elif engine=='mysql':
        env={'PMA_HOST':ip,'PMA_PORT':'3306','PMA_USER':db.USER,'PMA_PASSWORD':password,'PMA_ARBITRARY':'0','PMA_ABSOLUTE_URI':'https://'+host+base,'UPLOAD_LIMIT':'8M'}
    else:
        env={'ME_CONFIG_MONGODB_SERVER':'','ME_CONFIG_MONGODB_URL':f'mongodb://{db.USER}:{password}@{ip}:27017/{db.DATABASE}?authSource={db.DATABASE}','ME_CONFIG_MONGODB_ENABLE_ADMIN':'false','ME_CONFIG_BASICAUTH_ENABLED':'false','ME_CONFIG_BASICAUTH':'false','ME_CONFIG_SITE_BASEURL':base,'ME_CONFIG_SITE_COOKIESECRET':secrets.token_hex(32),'ME_CONFIG_SITE_SESSIONSECRET':secrets.token_hex(32)}
    ws.atomic(directory/'environment',''.join(f'{k}={v}\n' for k,v in env.items()),0o600)
    try:
        ws.run('docker','run','-d','--pull=never','--name',name(row,engine),'--label','gyulab.workspace.console='+row['tag'],'--label','gyulab.workspace.engine='+engine,'--network',ws.name(row),'--restart','no','--memory',f'{MEMORY[engine]}m','--memory-swap',f'{MEMORY[engine]}m','--cpus','1' if engine=='postgres' else '0.5','--pids-limit','128','--cap-drop','NET_RAW','--security-opt','no-new-privileges:true','--log-opt','max-size=5m','--log-opt','max-file=2','--env-file',directory/'environment',*mounts,tool,timeout=90)
        info=inspect(row,engine);address=info['NetworkSettings']['Networks'][ws.name(row)]['IPAddress']
        ws.atomic(stamp(row,engine),json.dumps({'consoleIp':address,'workspaceIp':ip,'containerId':info['Id'],'httpPort':PORTS[engine]}),0o600)
        rules(row,engine,address,ip)
        last_result="No HTTP response"
        deadline=time.monotonic()+(240 if engine=="postgres" else 90)
        while time.monotonic()<deadline:
            current=inspect(row,engine)
            if not current or not current["State"]["Running"]:
                last_result="Container stopped"
                break
            connection=http.client.HTTPConnection(address,PORTS[engine],timeout=2)
            try:
                connection.request('GET',base if engine=='mongodb' else '/',headers={'Host':host,'X-Script-Name':base.rstrip('/'),'X-Forwarded-Proto':'https'})
                response=connection.getresponse()
                if response.status<500:return {'ready':True,'engine':engine}
                last_result=f"HTTP {response.status}"
            except (OSError,http.client.HTTPException) as exc:last_result=type(exc).__name__
            finally:connection.close()
            time.sleep(1)
        current=inspect(row,engine)
        state=current.get('State',{}) if current else {}
        log_result=ws.run('docker','logs','--tail','18',name(row,engine),required=False)
        output=log_result.stdout+'\n'+log_result.stderr
        sensitive=[password]+[v for k,v in env.items() if any(word in k for word in ('PASSWORD','SECRET','URL'))]
        details=ws.core.redact(output,sensitive).strip().splitlines()
        print('Development console diagnostic',engine,last_result,'exit',state.get('ExitCode'),'OOM',state.get('OOMKilled'),details[-8:],flush=True)
        safe_hints=[]
        for line in details:
            if any(term in line.lower() for term in ('error','invalid','permission denied','failed','traceback','exception','address already','not valid')):safe_hints.append(line[:160])
        hint='; '.join(safe_hints[-2:])
        ws.error(f'{engine} console not ready ({last_result}; exit={state.get("ExitCode")}; OOM={state.get("OOMKilled")}): {hint}',503)
    except BaseException:
        stop(row,engine);raise

