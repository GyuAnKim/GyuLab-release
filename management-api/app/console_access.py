"""One-use console tickets and isolated-origin HTTP reverse proxy."""
import hashlib
import http.client
import json
import re
import secrets
import time
from urllib.parse import urlsplit
from . import auth, platform_config

def host(project,engine):return platform_config.console_host(project,engine)

def is_host(value):return platform_config.is_console_host(value)
COOKIE='__Secure-gyulab-db-console'
LIMIT=8*1024*1024


def initialize():
    with auth.connect() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS development_console_sessions (
            digest TEXT PRIMARY KEY,parent TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            project_id TEXT NOT NULL,engine TEXT NOT NULL,route_id TEXT NOT NULL,expires REAL NOT NULL,mode TEXT NOT NULL)''')


def token_hash(token):return hashlib.sha256(token.encode()).hexdigest()


def create_ticket(parent,route):
    token=secrets.token_urlsafe(32)
    with auth.connect() as conn:
        conn.execute('DELETE FROM development_console_sessions WHERE expires<?',(time.time(),))
        conn.execute('INSERT INTO development_console_sessions VALUES (?,?,?,?,?,?,?)',(token_hash(token),parent,str(route['projectId']),route['engine'],route['routeId'],time.time()+90,'ticket'))
    return {'url':'https://'+host(route['projectId'],route['engine'])+'/open#'+token}


def redeem(token):
    if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):return None
    secret=secrets.token_urlsafe(32)
    with auth.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row=conn.execute("SELECT * FROM development_console_sessions WHERE digest=? AND expires>? AND mode='ticket'",(token_hash(token),time.time())).fetchone()
        if not row:return None
        conn.execute('DELETE FROM development_console_sessions WHERE digest=?',(row['digest'],))
        conn.execute('INSERT INTO development_console_sessions VALUES (?,?,?,?,?,?,?)',(token_hash(secret),row['parent'],row['project_id'],row['engine'],row['route_id'],time.time()+1800,'session'))
    return secret,dict(row)


def resolve(token,project,engine):
    if not token or not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):return None
    with auth.connect() as conn:
        row=conn.execute("SELECT * FROM development_console_sessions WHERE digest=? AND project_id=? AND engine=? AND expires>? AND mode='session'",(token_hash(token),project,engine,time.time())).fetchone()
        if not row:return None
        parent=conn.execute('SELECT s.mfa_verified,s.expires_at,u.role,u.disabled,u.expires_at AS user_expiry,u.must_change,u.mfa_enrollment_required FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.id=?',(row['parent'],)).fetchone()
        if not parent or parent['disabled'] or parent['must_change'] or parent['mfa_enrollment_required'] or parent['expires_at']<=time.time() or (parent['user_expiry'] and parent['user_expiry']<=time.time()) or (parent['role']=='developer' and not parent['mfa_verified']):return None
    return dict(row)


def prefix(project,engine):return '/console/'+project+'/'+engine+'/'


def upstream(route,method,raw_path,query,request_headers,body):
    base=prefix(str(route['projectId']),route['engine'])
    if not raw_path.startswith(base):raise ValueError('Console request target mismatch')
    target=raw_path if route['engine']=='mongodb' else '/'+raw_path[len(base):]
    if query:target+='?'+query
    hostname=host(route['projectId'],route['engine'])
    headers={'Host':hostname,'X-Forwarded-Proto':'https','X-Scheme':'https','X-Forwarded-Host':hostname,'X-Script-Name':base.rstrip('/'),'Accept-Encoding':'identity','Connection':'close'}
    for key in ('accept','accept-language','content-type','origin','referer','x-pgadmin-csrf-token','x-requested-with','user-agent'):
        if key in request_headers:headers[key]=request_headers[key]
    cookies=[]
    for item in request_headers.get('cookie','').split(';'):
        name=item.strip().split('=',1)[0]
        if name and name!=COOKIE and not name.startswith(('__Host-gyulab','__Secure-gyulab')):cookies.append(item.strip())
    if cookies:headers['Cookie']='; '.join(cookies)
    connection=http.client.HTTPConnection(route['ip'],route['port'],timeout=35)
    try:
        connection.request(method,target,body=body or None,headers=headers)
        response=connection.getresponse();data=response.read(LIMIT+1)
        if len(data)>LIMIT:raise ValueError('Console response exceeds limit')
        out=[]
        for key,value in response.getheaders():
            lower=key.lower()
            if lower in ('content-type','content-disposition','content-encoding','content-language','etag','last-modified'):
                out.append((key,value))
            elif lower=='location':
                parsed=urlsplit(value)
                if parsed.scheme and parsed.hostname not in (hostname,route['ip']):raise ValueError('Unexpected console redirect')
                path=parsed.path or '/'
                if path.startswith('/') and not path.startswith(base):path=base+path.lstrip('/')
                out.append(('Location',path+('?' +parsed.query if parsed.query else '')+('#'+parsed.fragment if parsed.fragment else '')))
            elif lower=='set-cookie':
                parts=value.split(';');name=parts[0].strip().split('=',1)[0]
                if name.startswith(('__Host-gyulab','__Secure-gyulab')):continue
                rest=[x.strip() for x in parts[1:] if not x.strip().lower().startswith(('domain=','path=','samesite='))]
                if not any(x.lower()=='secure' for x in rest):rest.append('Secure')
                out.append(('Set-Cookie','; '.join([parts[0],*rest,'Path='+base,'SameSite=Strict'])))
        return response.status,out,data
    finally:
        connection.close()


OPEN_PAGE='''<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer"><title>GyuLab Database Console</title><p id="status">Opening the scoped database console…</p><script>
(async()=>{const token=location.hash.slice(1);history.replaceState(null,'','/open');if(!token){document.getElementById('status').textContent='Open the console from GyuLab Developer Portal.';return;}try{const r=await fetch('/open',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token})});if(!r.ok)throw Error();const d=await r.json();location.replace(d.path);}catch(e){document.getElementById('status').textContent='Console access expired. Open it again from GyuLab.';}})();</script>'''
