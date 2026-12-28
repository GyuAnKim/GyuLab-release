import asyncio
import base64
import hmac
import io
import json
import os
import secrets
import socket
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import datetime
from urllib.parse import parse_qs, quote, urlencode, urlparse

import qrcode
from qrcode.image.svg import SvgPathImage

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auth, developer_portal, console_access, platform_config, showcase

ORIGIN=platform_config.ADMIN_ORIGIN
COOKIE="__Host-gyulab_session"
PREFIX="/api/v1"


@asynccontextmanager
async def lifespan(app):
    auth.initialize()
    console_access.initialize()
    yield


app=FastAPI(title="GyuLab Management API",version="1.0.0",docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
_trusted_hosts=[urlparse(ORIGIN).hostname,developer_portal.HOST,showcase.HOST,
                f"*.{platform_config.CONSOLE_DOMAIN}","localhost","127.0.0.1"]
app.add_middleware(TrustedHostMiddleware,allowed_hosts=[host for host in _trusted_hosts if host])


def envelope(data):return {"data":data,"meta":{"simulated":False,"source":"fastapi","generatedAt":auth.utc()}}


def fail(message,status=400):raise HTTPException(status_code=status,detail=message)


@app.exception_handler(HTTPException)
async def http_error(request,exc):return JSONResponse({"error":str(exc.detail)},status_code=exc.status_code,headers={"Cache-Control":"no-store"})


@app.exception_handler(RequestValidationError)
async def validation_error(request,exc):return JSONResponse({"error":"Invalid request parameters"},status_code=422,headers={"Cache-Control":"no-store"})


@app.middleware("http")
async def safety_headers(request,call_next):
    portal=developer_portal.is_portal(request)
    if showcase.is_host(request.url.hostname):
        if not showcase.permits(request.method,request.url.path):
            return Response(status_code=404)
        if request.method=="POST":
            origin=request.headers.get("origin")
            if origin!=showcase.ORIGIN:
                return JSONResponse({"error":"Request origin is not permitted"},status_code=403,headers={"Cache-Control":"no-store"})
            length=request.headers.get("content-length")
            if length and (not length.isdigit() or int(length)>1024):
                return JSONResponse({"error":"Request exceeds allowed size"},status_code=413,headers={"Cache-Control":"no-store"})
        response=await call_next(request)
        if request.method in ("GET","HEAD"):
            is_thumb=bool(showcase.THUMBNAIL_PATH_RE.fullmatch(request.url.path))
            response.headers["Cache-Control"]="public, max-age=86400" if is_thumb else "public, max-age=15"
        else:
            response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"]="DENY"
        return response
    if console_access.is_host(request.url.hostname):
        if request.url.path!="/open" and not request.url.path.startswith("/console/"):
            return Response(status_code=404)
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store, private"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["X-Frame-Options"]="DENY"
        return response
    if request.url.hostname not in (urlparse(ORIGIN).hostname,developer_portal.HOST,"localhost","127.0.0.1"):
        return Response(status_code=400)
    if portal:
        if not developer_portal.permits(request.method,request.url.path):
            return JSONResponse({"error":"Developer portal operation is not permitted"},status_code=403,headers={"Cache-Control":"no-store"})
    if request.method not in ("GET","HEAD","OPTIONS"):
        is_git_hook=request.method=="POST" and request.url.path==PREFIX+"/hooks/github/deploy"
        is_share_gate=request.method=="POST" and request.url.path in ("/_public_share_gate/redeem","/_public_share_gate/logout") and bool(request.client and request.client.host=="127.0.0.1")
        is_local_showcase=request.url.hostname in ("localhost","127.0.0.1") and showcase.permits(request.method,request.url.path)
        if not (is_git_hook or is_share_gate or is_local_showcase):
            origin=request.headers.get("origin")
            if origin!=(developer_portal.ORIGIN if portal else ORIGIN):return JSONResponse({"error":"Request origin is not permitted"},status_code=403,headers={"Cache-Control":"no-store"})
        length=request.headers.get("content-length")
        is_export_upload=request.method=="POST" and request.url.path==PREFIX+"/exports/upload"
        is_thumb_upload=request.method=="POST" and request.url.path.startswith(PREFIX+"/projects/") and request.url.path.endswith("/showcase/thumbnail")
        max_len=100*1024*1024 if is_export_upload else (showcase.MAX_THUMBNAIL_BYTES if is_thumb_upload else 65536)
        if length and (not length.isdigit() or int(length)>max_len):return JSONResponse({"error":"Request exceeds allowed size"},status_code=413)
    response=await call_next(request)
    response.headers["Cache-Control"]="no-store"
    response.headers["X-Content-Type-Options"]="nosniff"
    return response


def session_cookie(request):
    return "__Host-gyulab_developer_session" if developer_portal.is_portal(request) else COOKIE


def require(request,administrator=False,allow_change=False):
    resolved=auth.resolve(request.cookies.get(session_cookie(request)))
    if not resolved:fail("Authentication required",401)
    user,session=resolved
    if developer_portal.is_portal(request):
        if user["role"]!="developer":fail("Developer account required",403)
        if not user["mfa_secret"] or not session["mfa_verified"]:fail("MFA-authenticated developer session required",401)
    if request.method not in ("GET","HEAD","OPTIONS") and not hmac.compare_digest(request.headers.get("x-csrf-token",""),session["csrf"]):
        auth.audit(user["email"],"csrf.rejected","security","request","error");fail("CSRF token missing or invalid",403)
    if user["must_change"] and not allow_change:fail("Change your temporary password first",403)
    if administrator and user["role"]!="admin":
        auth.audit(user["email"],"authorization.denied","security","admin operation","error");fail("Administrator permission required",403)
    return user,session


async def body(request):
    try:
        data=await request.json()
        if not isinstance(data,dict):raise ValueError()
        return data
    except (ValueError,TypeError):fail("JSON object required",422)


def worker(session,op,kind=None,params=None,key=None):
    payload={"session":session["id"] if session else None,"op":op,"kind":kind,"params":params or {},"key":key}
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(90);client.connect("/run/gyulab-management/worker.sock");client.sendall(json.dumps(payload).encode()+b"\n")
            with client.makefile("rb") as stream:
                line=stream.readline(8*1024*1024)
            result=json.loads(line)
    except (OSError,ValueError):fail("Management worker unavailable",503)
    if "error" in result:fail(result["error"],result.get("status",409))
    return result["data"]


async def read(request,kind,params=None,admin=False):
    _,session=require(request,admin)
    return envelope(await asyncio.to_thread(worker,session,"read",kind,params))


async def enqueue(request,operation,params):
    _,session=require(request,True)
    key=request.headers.get("idempotency-key") or secrets.token_hex(16)
    job=await asyncio.to_thread(worker,session,"submit",operation,params,key)
    return JSONResponse(envelope(job),status_code=202,headers={"Location":f"{PREFIX}/jobs/{job['id']}"})


def cookie(response,token,request):response.set_cookie(session_cookie(request),token,max_age=auth.SESSION_TTL,secure=True,httponly=True,samesite="strict",path="/")


def mfa_setup_details(user, secret, expires_at):
    uri = "otpauth://totp/" + quote("GyuLab:"+user["email"],safe="") + "?" + urlencode(
        {"secret":secret,"issuer":"GyuLab","algorithm":"SHA1","digits":6,"period":30})
    stream = io.BytesIO()
    qrcode.make(uri,image_factory=SvgPathImage).save(stream)
    return {"secret":secret,"qrDataUrl":"data:image/svg+xml;base64,"+base64.b64encode(stream.getvalue()).decode(),
            "expiresAt":auth.utc(expires_at)}


@app.get(PREFIX+"/health")
def health():return envelope({"status":"healthy"})


@app.get(PREFIX+"/public-share/providers")
async def share_providers(request:Request):
    return await read(request,"share-providers",admin=True)


@app.get(PREFIX+"/public-share/overview")
async def share_overview(request:Request):
    return await read(request,"public-share-overview",admin=True)


@app.put(PREFIX+"/public-share/cloudflare")
async def share_cloudflare_update(request:Request):
    data=await body(request)
    session=await retention_step_up(request,data)
    return envelope(await asyncio.to_thread(worker,session,"share-cloudflare-config",None,{"domain":data.get("domain","")}))


@app.post(PREFIX+"/public-share/tailscale/cert")
async def share_tailscale_cert(request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"share-tailscale-cert",None,{}))


def _gate_context(request:Request):
    if not request.client or request.client.host!="127.0.0.1":
        fail("Share unavailable",403)
    try:
        gateway=int(request.headers.get("x-gyulab-gateway",""))
    except ValueError:
        fail("Share unavailable",403)
    share_host=request.headers.get("x-gyulab-share-host","")
    cookie_val=request.cookies.get(f"__Host-gyulab_share_{gateway}","")
    remote_ip=request.headers.get("x-gyulab-remote-addr","") or "visitor"
    return gateway,share_host,cookie_val,remote_ip


@app.get("/_internal/public-share")
async def share_origin(request:Request):
    gateway,share_host,cookie_val,_=_gate_context(request)
    try:
        result=await asyncio.to_thread(worker,None,"public-origin",None,{"host":share_host,"gateway":gateway,"cookie":cookie_val})
    except HTTPException as exc:
        fail("Invite required" if exc.status_code==401 else "Share unavailable",401 if exc.status_code==401 else 403)
    return Response(status_code=204,headers={"X-Gyulab-Origin-Port":str(result["port"])})


@app.get("/_public_share_gate/denied")
async def share_gate_denied(request:Request):
    _gate_context(request)
    accept=(request.headers.get("accept") or "").lower()
    if "application/json" in accept and "text/html" not in accept:
        return JSONResponse({"error":"Invite authorization required to access this shared project"},status_code=401)
    from . import public_share
    page=public_share.render_gate_html(
        "Invite-Only Shared Project",
        "Access to this application is restricted to invited recipients. Open your full invite link or enter your invite token below.",
    )
    return HTMLResponse(page,status_code=401)


@app.get("/_public_share_gate/invite/{token}")
async def share_gate_invite(token:str,request:Request):
    gateway,share_host,cookie_val,remote_ip=_gate_context(request)
    if not auth.rate_limit("share-gate:"+remote_ip,30):
        fail("Too many invite verification attempts",429)
    from . import public_share
    try:
        info=await asyncio.to_thread(worker,None,"public-gate-inspect",None,{"host":share_host,"gateway":gateway,"token":token,"cookie":cookie_val})
        if info.get("pinRequired"):
            page=public_share.render_gate_html(
                f"Passcode Required ({info['projectName']})",
                f"Enter the passcode provided with invite '{info['label']}' to continue.",
                token=token,
                require_pin=True,
            )
            return HTMLResponse(page,status_code=200)
        redeemed=await asyncio.to_thread(worker,None,"public-gate-redeem",None,{
            "host":share_host,"gateway":gateway,"token":token,"pin":"","clientIp":remote_ip,
            "userAgent":request.headers.get("user-agent",""),"cookie":cookie_val,
        })
    except HTTPException as exc:
        page=public_share.render_gate_html("Invite Unavailable",str(exc.detail),error_msg=str(exc.detail))
        return HTMLResponse(page,status_code=exc.status_code if exc.status_code in (401,403,429) else 403)
    resp=RedirectResponse(url="/",status_code=302)
    resp.set_cookie(redeemed["cookieName"],redeemed["sessionToken"],max_age=redeemed["maxAge"],secure=True,httponly=True,samesite="lax",path="/")
    return resp


@app.post("/_public_share_gate/redeem")
async def share_gate_redeem(request:Request):
    gateway,share_host,cookie_val,remote_ip=_gate_context(request)
    if not auth.rate_limit("share-redeem:"+remote_ip,12):
        fail("Too many invite verification attempts",429)
    raw=(await request.body()).decode("utf-8",errors="ignore")
    ctype=(request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            parsed=json.loads(raw) if raw else {}
        except ValueError:
            parsed={}
        token=str(parsed.get("token") or "").strip()
        pin=str(parsed.get("pin") or "").strip()
        wants_json=True
    else:
        form=parse_qs(raw,keep_blank_values=True)
        token=(form.get("token",[""])[0] or "").strip()
        pin=(form.get("pin",[""])[0] or "").strip()
        wants_json=False
    if "/_gyulab/share/invite/" in token:
        token=token.rsplit("/_gyulab/share/invite/",1)[-1].split("?",1)[0].strip("/")
    from . import public_share
    try:
        redeemed=await asyncio.to_thread(worker,None,"public-gate-redeem",None,{
            "host":share_host,"gateway":gateway,"token":token,"pin":pin,"clientIp":remote_ip,
            "userAgent":request.headers.get("user-agent",""),"cookie":cookie_val,
        })
    except HTTPException as exc:
        if wants_json:
            raise
        need_pin=exc.status_code==401 and token.startswith("inv_")
        page=public_share.render_gate_html(
            "Passcode Required" if need_pin else "Invite Verification Failed",
            "Re-enter the invite passcode to continue." if need_pin else "Verify your invite link or request a new invite from the project owner.",
            token=token if need_pin else "",
            require_pin=need_pin,
            error_msg=str(exc.detail),
        )
        return HTMLResponse(page,status_code=exc.status_code if exc.status_code in (401,403) else 403)
    if wants_json:
        resp=JSONResponse(envelope({"authorized":True,"project":redeemed["projectName"]}))
    else:
        resp=RedirectResponse(url="/",status_code=302)
    resp.set_cookie(redeemed["cookieName"],redeemed["sessionToken"],max_age=redeemed["maxAge"],secure=True,httponly=True,samesite="lax",path="/")
    return resp


@app.post(PREFIX+"/auth/login")
async def login(request:Request,response:Response):
    data=await body(request);email=str(data.get("email","")).strip().lower();password=str(data.get("password",""))
    prefix="developer-portal:" if developer_portal.is_portal(request) else ""
    if not auth.rate_limit(prefix+"login:"+(request.client.host if request.client else "local"),25) or not auth.rate_limit(prefix+"account:"+email,8):fail("Too many sign-in attempts",429)
    with auth.connect() as db:user=db.execute("SELECT * FROM users WHERE email=?",(email,)).fetchone()
    if not auth.active_user(user) or (developer_portal.is_portal(request) and user["role"]!="developer") or not await asyncio.to_thread(auth.verify_password,user,password):
        auth.audit(email[:120] or "unknown","auth.login","security","session","error");fail("Invalid email or password",401)
    with auth.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current=db.execute("SELECT * FROM users WHERE id=?",(user["id"],)).fetchone()
        if not auth.active_user(current) or current["password_hash"] != user["password_hash"]:
            fail("Please sign in again",401)
        user=current
        if developer_portal.is_portal(request) and not user["mfa_secret"] and not user["mfa_enrollment_required"]:
            db.execute("UPDATE users SET mfa_enrollment_required=1 WHERE id=?",(user["id"],))
            auth.revoke_auth(db,user["id"])
            user=db.execute("SELECT * FROM users WHERE id=?",(user["id"],)).fetchone()
        if user["mfa_secret"] or user["mfa_enrollment_required"]:
            kind="login_setup" if user["mfa_enrollment_required"] else "login_verify"
            challenge,secret,expires_at=auth.start_mfa(db,user,kind)
            result={"requiresMfa":True,"challengeId":challenge,"userPreview":{"email":user["email"],"name":user["name"],"role":user["role"]}}
            if secret:
                result["mfaSetup"]=mfa_setup_details(user,secret,expires_at)
            return envelope(result)
        token,session=auth.new_session(user["id"],db)
    cookie(response,token,request);auth.audit(email,"auth.login","security","session");return envelope({"requiresMfa":False,"session":session})


@app.post(PREFIX+"/auth/mfa/verify")
async def verify_mfa(request:Request,response:Response):
    data=await body(request);identity=str(data.get("challengeId",""));code=str(data.get("code",""))
    if developer_portal.is_portal(request):
        with auth.connect() as db:
            challenge_user=db.execute("SELECT u.role FROM challenges c JOIN users u ON u.id=c.user_id WHERE c.id=?",(identity,)).fetchone()
        if not challenge_user or challenge_user["role"]!="developer":fail("Invalid developer challenge",401)
    result=auth.complete_mfa(identity,code)
    if not result:fail("Invalid code or expired MFA challenge. Sign in again if necessary.",401)
    (token,session),kind=result
    cookie(response,token,request)
    auth.audit(session["user"]["email"],"auth.mfa_enrolled" if kind=="login_setup" else "auth.mfa","security","session")
    return envelope(session)


async def reauthenticate_mfa(request):
    user,session=require(request)
    data=await body(request)
    password=str(data.get("password",""))
    if not auth.rate_limit("mfa-settings:"+user["id"]):fail("Too many attempts",429)
    if not await asyncio.to_thread(auth.verify_password,user,password):fail("Current password is incorrect",401)
    return user,session,data,password


def check_mfa_settings(db,user,session,data):
    current=db.execute("SELECT * FROM users WHERE id=?",(user["id"],)).fetchone()
    if not auth.active_user(current) or current["mfa_enrollment_required"] or current["password_hash"]!=user["password_hash"] or current["mfa_secret"]!=user["mfa_secret"] or not db.execute(
        "SELECT 1 FROM sessions WHERE id=? AND user_id=? AND expires_at>?",(session["id"],user["id"],time.time())
    ).fetchone():
        fail("Please sign in again",401)
    if current["mfa_secret"]:
        counter=auth.totp_counter(current["mfa_secret"],str(data.get("currentCode","")),current["mfa_counter"])
        if counter is None:fail("Invalid or already used authenticator code. Wait for the next code.",401)
        db.execute("UPDATE users SET mfa_counter=? WHERE id=?",(counter,user["id"]))
    return current


@app.post(PREFIX+"/auth/mfa/setup")
async def setup_mfa(request:Request):
    user,session,data,_=await reauthenticate_mfa(request)
    with auth.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current=check_mfa_settings(db,user,session,data)
        identity,secret,expires_at=auth.start_mfa(db,current,"session_setup",session["id"])
    return envelope({"challengeId":identity,"mfaSetup":mfa_setup_details(current,secret,expires_at)})


@app.post(PREFIX+"/auth/mfa/enable")
async def enable_mfa(request:Request,response:Response):
    _,session=require(request)
    data=await body(request)
    result=auth.complete_mfa(str(data.get("challengeId","")),str(data.get("code","")),session["id"])
    if not result:fail("Invalid code or expired MFA setup. Start setup again if necessary.",401)
    (token,new_session),_=result
    cookie(response,token,request)
    auth.audit(new_session["user"]["email"],"auth.mfa_enrolled","security","account")
    return envelope(new_session)


@app.post(PREFIX+"/auth/mfa/disable")
async def disable_mfa(request:Request,response:Response):
    user,session,data,password=await reauthenticate_mfa(request)
    if len(password)<12:fail("Set a password of at least 12 characters before disabling MFA",422)
    with auth.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current=check_mfa_settings(db,user,session,data)
        if not current["mfa_secret"]:fail("MFA is already disabled",409)
        db.execute("UPDATE users SET mfa_secret=NULL,mfa_counter=-1 WHERE id=?",(user["id"],))
        auth.revoke_auth(db,user["id"])
        token,new_session=auth.new_session(user["id"],db)
    cookie(response,token,request)
    auth.audit(user["email"],"auth.mfa_disabled","security","account")
    return envelope(new_session)


@app.get(PREFIX+"/auth/me")
def me(request:Request):
    user,session=require(request,allow_change=True);return envelope(auth.session_json(user,session))


@app.post(PREFIX+"/auth/logout")
def logout(request:Request,response:Response):
    user,session=require(request,allow_change=True)
    with auth.connect() as db:db.execute("DELETE FROM sessions WHERE id=?",(session["id"],))
    response.delete_cookie(session_cookie(request),path="/",secure=True,httponly=True,samesite="strict");auth.audit(user["email"],"auth.logout","security","session");return envelope({"loggedOut":True})


@app.post(PREFIX+"/auth/change-password")
async def change_password(request:Request,response:Response):
    user,previous_session=require(request,allow_change=True);data=await body(request)
    if not auth.rate_limit("password:"+user["id"]):fail("Too many attempts",429)
    if not await asyncio.to_thread(auth.verify_password,user,str(data.get("currentPassword",""))):fail("Current password is incorrect",401)
    try:hashed=await asyncio.to_thread(auth.password_hash,str(data.get("newPassword","")),bool(user["mfa_secret"]))
    except ValueError as exc:fail(str(exc),422)
    with auth.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current=db.execute("SELECT * FROM users WHERE id=?",(user["id"],)).fetchone()
        if not auth.active_user(current) or current["mfa_enrollment_required"] or current["password_hash"]!=user["password_hash"] or current["mfa_secret"]!=user["mfa_secret"]:
            fail("Account changed. Sign in again.",409)
        db.execute("UPDATE users SET password_hash=?,must_change=0 WHERE id=?",(hashed,user["id"]))
        auth.revoke_auth(db,user["id"])
        token,_=auth.new_session(user["id"],db,mfa_verified=bool(previous_session["mfa_verified"]))
    cookie(response,token,request);auth.audit(user["email"],"auth.password_changed","security","account");return envelope({"ok":True})


async def assignable_projects(session):
    return set(await asyncio.to_thread(worker,session,"read","project-names"))


async def valid_projects(session,values,previous=()):
    if not isinstance(values,list) or len(values)>200 or any(not isinstance(x,str) for x in values):fail("Invalid project assignments",422)
    existing=await assignable_projects(session)
    requested=set(values)
    if requested-existing-set(previous):fail("Unknown project assignment",422)
    return sorted(requested & existing)


@app.get(PREFIX+"/users/assignable-projects")
async def user_assignable_projects(request:Request):
    _,session=require(request,True)
    return envelope(sorted(await assignable_projects(session)))


@app.get(PREFIX+"/users")
def users(request:Request):
    require(request,True)
    with auth.connect() as db:return envelope([auth.user_json(x) for x in db.execute("SELECT * FROM users ORDER BY role,email")])


@app.post(PREFIX+"/users")
async def new_user(request:Request):
    actor,session=require(request,True);data=await body(request);projects=await valid_projects(session,data.get("assignedProjects",[]));expiry=None
    if data.get("expiresAt"):
        try:
            expiry=datetime.fromisoformat(str(data["expiresAt"]).replace("Z","+00:00")).timestamp()
            if expiry<=time.time():raise ValueError()
        except ValueError:fail("Invalid future expiration date",422)
    password=secrets.token_urlsafe(18)
    try:user=await asyncio.to_thread(auth.create_user,str(data.get("name","")),str(data.get("email","")),password,"developer",projects,expiry,True)
    except sqlite3.IntegrityError:fail("Email already registered",409)
    except ValueError as exc:fail(str(exc),422)
    auth.audit(actor["email"],"users.create","security",user["id"]);return envelope({"user":user,"temporaryPassword":password})


def target_developer(db,identity):
    row=db.execute("SELECT * FROM users WHERE id=?",(identity,)).fetchone()
    if not row:fail("User not found",404)
    if row["role"]!="developer":fail("Administrator account is protected",403)
    return row


@app.patch(PREFIX+"/users/{identity}/projects")
async def user_projects(identity:str,request:Request):
    actor,session=require(request,True);data=await body(request)
    with auth.connect() as db:
        previous=target_developer(db,identity)["assigned_projects"]
    projects=await valid_projects(session,data.get("assignedProjects"),json.loads(previous))
    with auth.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if target_developer(db,identity)["assigned_projects"]!=previous:fail("Project assignments changed; refresh and retry",409)
        db.execute("UPDATE users SET assigned_projects=? WHERE id=?",(json.dumps(projects),identity))
        row=target_developer(db,identity)
    auth.audit(actor["email"],"users.projects","security",identity);return envelope(auth.user_json(row))


@app.patch(PREFIX+"/users/{identity}/projects/{project_name}")
async def user_project_access(identity:str,project_name:str,request:Request):
    actor,session=require(request,True);data=await body(request)
    if not isinstance(data.get("assigned"),bool):fail("Invalid assignment choice",422)
    existing=await assignable_projects(session)
    if project_name not in existing:fail("Project is no longer assignable",422)
    with auth.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current=target_developer(db,identity)
        projects=set(json.loads(current["assigned_projects"])) & existing
        if data["assigned"]:projects.add(project_name)
        else:projects.discard(project_name)
        if len(projects)>200:fail("Too many project assignments",422)
        db.execute("UPDATE users SET assigned_projects=? WHERE id=?",(json.dumps(sorted(projects)),identity))
        row=target_developer(db,identity)
    auth.audit(actor["email"],"users.projects","security",identity,details=f"{project_name} {'assigned' if data['assigned'] else 'revoked'}")
    return envelope(auth.user_json(row))


@app.patch(PREFIX+"/users/{identity}/status")
async def user_status(identity:str,request:Request):
    actor,_=require(request,True);data=await body(request)
    if not isinstance(data.get("disabled"),bool):fail("Invalid disabled status",422)
    with auth.connect() as db:
        target_developer(db,identity);db.execute("UPDATE users SET disabled=? WHERE id=?",(int(data["disabled"]),identity));db.execute("DELETE FROM sessions WHERE user_id=?",(identity,));row=db.execute("SELECT * FROM users WHERE id=?",(identity,)).fetchone()
    auth.audit(actor["email"],"users.status","security",identity);return envelope(auth.user_json(row))


@app.delete(PREFIX+"/users/{identity}")
def delete_user(identity:str,request:Request):
    actor,_=require(request,True)
    with auth.connect() as db:target_developer(db,identity);db.execute("DELETE FROM users WHERE id=?",(identity,))
    auth.audit(actor["email"],"users.delete","security",identity);return envelope({"deletedId":identity})


@app.get(PREFIX+"/overview")
async def overview(request:Request):return await read(request,"overview")


@app.get(PREFIX+"/projects")
async def projects(request:Request):return await read(request,"projects")


@app.get(PREFIX+"/projects/{identity}")
async def project(identity:str,request:Request):return await read(request,"project",{"id":identity})


@app.get(PREFIX+"/projects/{identity}/logs")
async def project_logs(identity:str,request:Request):return await read(request,"project-logs",{"id":identity})


@app.get(PREFIX+"/projects/{identity}/git")
async def project_git(identity:str,request:Request):return await read(request,"project-git",{"id":identity})


@app.get(PREFIX+"/projects/{identity}/git/branches")
async def project_git_branches(identity:str,request:Request):return await read(request,"project-git-branches",{"id":identity})


@app.get(PREFIX+"/projects/{identity}/git/commits")
async def project_git_commits(identity:str,request:Request,branch:str="",limit:int=20):
    return await read(request,"project-git-commits",{"id":identity,"branch":branch,"limit":limit})


@app.put(PREFIX+"/projects/{identity}/git")
async def project_git_save(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"git-save",None,{**(await body(request)),"id":identity}))


@app.delete(PREFIX+"/projects/{identity}/git")
async def project_git_disconnect(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"git-disconnect",None,{"id":identity}))


@app.post(PREFIX+"/projects/{identity}/git/test")
async def project_git_test(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"git-test",None,{**(await body(request)),"id":identity}))


@app.post(PREFIX+"/projects/{identity}/git/deploy-key")
async def project_git_deploy_key(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"git-deploy-key-generate",None,{"id":identity}))


@app.delete(PREFIX+"/projects/{identity}/git/deploy-key")
async def project_git_deploy_key_delete(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"git-deploy-key-delete",None,{"id":identity}))


@app.post(PREFIX+"/projects/{identity}/git/deploy")
async def project_git_deploy(identity:str,request:Request):
    data=await body(request)
    if data.get("migrationPlanId"):
        return await migration_approved_job(request,"git.deploy",identity,data)
    return await enqueue(request,"git.deploy",{**data,"id":identity})


async def migration_approved_job(request, operation, identity, data):
    session=await retention_step_up(request,data)
    data.pop("password",None)
    with auth.connect() as db:db.execute("UPDATE sessions SET step_up_at=? WHERE id=?",(time.time(),session["id"]))
    try:return await enqueue(request,operation,{**data,"id":identity})
    finally:
        with auth.connect() as db:db.execute("UPDATE sessions SET step_up_at=0 WHERE id=?",(session["id"],))


@app.post(PREFIX+"/projects/{identity}/git/migrations/preview")
async def preview_project_migrations(identity:str,request:Request):
    return await enqueue(request,"git.migration_plan",{**(await body(request)),"id":identity})


@app.post(PREFIX+"/projects/{identity}/git/migrations/recover")
async def recover_project_migration(identity:str,request:Request):
    return await migration_approved_job(request,"git.migration_recover",identity,await body(request))


@app.patch(PREFIX+"/projects/{identity}/git/auto-deploy")
async def project_git_auto_deploy(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"git-auto-deploy",None,{**(await body(request)),"id":identity}))


@app.post(PREFIX+"/projects/{identity}/git/webhook-secret")
async def project_git_webhook_secret(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"git-webhook-secret",None,{"id":identity}))


@app.post(PREFIX+"/projects/{identity}/git/rollback")
async def project_git_rollback(identity:str,request:Request):
    return await enqueue(request,"project.git_rollback",{**(await body(request)),"id":identity})


@app.get(PREFIX+"/projects/{identity}/profiles")
async def project_profiles(identity:str,request:Request):return await read(request,"project-profiles",{"id":identity})


@app.get(PREFIX+"/projects/{identity}/profiles/{profile_id}")
async def project_profile(identity:str,profile_id:str,request:Request):
    return await read(request,"project-profile",{"id":identity,"profileId":profile_id})


@app.post(PREFIX+"/projects/{identity}/profiles")
async def project_profile_create(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"profile-create",None,{**(await body(request)),"id":identity}))


@app.patch(PREFIX+"/projects/{identity}/profiles/{profile_id}")
async def project_profile_update(identity:str,profile_id:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"profile-update",None,{**(await body(request)),"id":identity,"profileId":profile_id}))


@app.delete(PREFIX+"/projects/{identity}/profiles/{profile_id}")
async def project_profile_delete(identity:str,profile_id:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"profile-delete",None,{**(await body(request)),"id":identity,"profileId":profile_id}))


@app.put(PREFIX+"/projects/{identity}/profiles/{profile_id}/env/{key}")
async def project_profile_env_set(identity:str,profile_id:str,key:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"profile-env-set",None,{**(await body(request)),"id":identity,"profileId":profile_id,"key":key}))


@app.delete(PREFIX+"/projects/{identity}/profiles/{profile_id}/env/{key}")
async def project_profile_env_delete(identity:str,profile_id:str,key:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"profile-env-delete",None,{"id":identity,"profileId":profile_id,"key":key}))


@app.post(PREFIX+"/projects/{identity}/profiles/{profile_id}/provision")
async def project_profile_provision(identity:str,profile_id:str,request:Request):
    data=await body(request)
    return await enqueue(request,"profile.provision",{**data,"id":identity,"profileId":profile_id})


@app.post(PREFIX+"/projects/{identity}/profiles/{profile_id}/actions")
async def project_profile_action(identity:str,profile_id:str,request:Request):
    data=await body(request)
    if "password" in data:
        return await migration_approved_job(request,"profile.action",identity,{**data,"profileId":profile_id})
    return await enqueue(request,"profile.action",{**data,"id":identity,"profileId":profile_id})


@app.patch(PREFIX+"/projects/{identity}/profiles/{profile_id}/visibility")
async def project_profile_visibility(identity:str,profile_id:str,request:Request):
    data=await body(request)
    return await enqueue(request,"profile.visibility",{**data,"id":identity,"profileId":profile_id})


@app.get(PREFIX+"/external-servers")
async def external_servers_list(request:Request):
    return await read(request,"external-servers",admin=True)


@app.post(PREFIX+"/external-servers/scan-host-key")
async def external_server_scan(request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"external-server-scan",None,await body(request)))


@app.post(PREFIX+"/external-servers")
async def external_server_create(request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"external-server-create",None,await body(request)))


@app.patch(PREFIX+"/external-servers/{server_id}")
async def external_server_update(server_id:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"external-server-update",None,{**(await body(request)),"serverId":server_id}))


@app.delete(PREFIX+"/external-servers/{server_id}")
async def external_server_delete(server_id:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"external-server-delete",None,{**(await body(request)),"serverId":server_id}))


@app.post(PREFIX+"/external-servers/{server_id}/test")
async def external_server_test(server_id:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"external-server-test",None,{"serverId":server_id}))


@app.post(PREFIX+"/projects/{identity}/profiles/{profile_id}/external/deploy")
async def external_profile_deploy(identity:str,profile_id:str,request:Request):
    data=await body(request)
    if "password" in data:
        return await migration_approved_job(request,"external.deploy",identity,{**data,"profileId":profile_id})
    return await enqueue(request,"external.deploy",{**data,"id":identity,"profileId":profile_id})


@app.post(PREFIX+"/projects/{identity}/profiles/{profile_id}/external/actions")
async def external_profile_action(identity:str,profile_id:str,request:Request):
    data=await body(request)
    return await enqueue(request,"external.action",{**data,"id":identity,"profileId":profile_id})


@app.get(PREFIX+"/projects/{identity}/profiles/{profile_id}/external/status")
async def external_profile_status(identity:str,profile_id:str,request:Request,tail:int=100):
    return await read(request,"external-status",{"id":identity,"profileId":profile_id,"tail":tail},admin=True)


@app.get(PREFIX+"/projects/{identity}/profiles/{profile_id}/external/releases")
async def external_profile_releases(identity:str,profile_id:str,request:Request):
    return await read(request,"external-releases",{"id":identity,"profileId":profile_id},admin=True)


@app.post(PREFIX+"/projects/{identity}/profiles/{profile_id}/external/rollback")
async def external_profile_rollback(identity:str,profile_id:str,request:Request):
    data=await body(request)
    return await migration_approved_job(request,"external.rollback",identity,{**data,"profileId":profile_id})


@app.get(PREFIX+"/exports")
async def project_exports_all(request:Request,project:str=""):
    return await read(request,"project-exports",{"id":project} if project else {},admin=True)


@app.get(PREFIX+"/exports/{export_id}")
async def project_export_inspect(export_id:str,request:Request):
    return await read(request,"project-export-inspect",{"exportId":export_id},admin=True)


def open_export_stream(session,export_id,storage_params=None):
    client=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    stream=None
    try:
        client.settimeout(120)
        client.connect("/run/gyulab-management/worker.sock")
        client.sendall(json.dumps({"session":session["id"],"op":"storage-download" if storage_params else "project-export-download","params":storage_params or {"exportId":export_id}}).encode()+b"\n")
        stream=client.makefile("rb")
        header=json.loads(stream.readline(65537))
        if "error" in header:fail(header["error"],header.get("status",409))
        return client,stream,header["data"]["filename"]
    except (OSError,ValueError,KeyError):
        if stream:stream.close()
        client.close()
        fail("Export download stream unavailable",503)
    except BaseException:
        if stream:stream.close()
        client.close()
        raise


@app.get(PREFIX+'/projects/{identity}/storage')
async def project_storage(identity:str,request:Request):
    return await read(request,'project-storage',{'id':identity},admin=True)


@app.delete(PREFIX+'/projects/{identity}/storage/backups/{backup_id}')
async def project_storage_delete_backup(identity:str,backup_id:str,request:Request):
    return await enqueue(request,'storage.delete_backup',{**(await body(request)),'id':identity,'backupId':backup_id})


@app.post(PREFIX+'/projects/{identity}/storage/{action}')
async def project_storage_action(identity:str,action:str,request:Request):
    if action not in ('enable','backup','restore'):fail('Unknown storage action',404)
    return await enqueue(request,'storage.'+action,{**(await body(request)),'id':identity})


@app.get(PREFIX+'/projects/{identity}/storage/backups/{backup_id}/download')
async def storage_download(identity:str,backup_id:str,request:Request):
    _,session=require(request,True)
    client,stream,filename=await asyncio.to_thread(open_export_stream,session,None,{'id':identity,'backupId':backup_id})
    def chunks():
        try:
            while True:
                data=stream.read(65536)
                if not data:break
                yield data
        finally:
            stream.close()
            client.close()
    return StreamingResponse(chunks(),media_type='application/gzip',headers={'Content-Disposition':f'attachment; filename="{filename}"','Cache-Control':'no-store'})


@app.get(PREFIX+"/exports/{export_id}/download")
async def project_export_download(export_id:str,request:Request):
    _,session=require(request,True)
    client,stream,filename=await asyncio.to_thread(open_export_stream,session,export_id)
    def chunks():
        try:
            while True:
                data=stream.read(65536)
                if not data:break
                yield data
        finally:
            stream.close()
            client.close()
    return StreamingResponse(chunks(),media_type="application/gzip",headers={"Content-Disposition":f'attachment; filename="{filename}"',"Cache-Control":"no-store"})


def upload_export_to_worker(session,raw_bytes):
    client=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    try:
        client.settimeout(180)
        client.connect("/run/gyulab-management/worker.sock")
        header=json.dumps({"session":session["id"],"op":"project-export-upload","params":{"size":len(raw_bytes)}}).encode()+b"\n"
        client.sendall(header)
        view=memoryview(raw_bytes)
        offset=0
        while offset<len(raw_bytes):
            sent=client.send(view[offset:offset+65536])
            if sent<=0:raise OSError("Socket closed during upload")
            offset+=sent
        with client.makefile("rb") as stream:
            line=stream.readline(8*1024*1024)
        result=json.loads(line)
    except (OSError,ValueError):
        fail("Management worker unavailable during export upload",503)
    finally:
        client.close()
    if "error" in result:fail(result["error"],result.get("status",409))
    return result["data"]


@app.post(PREFIX+"/exports/upload")
async def project_export_upload(request:Request):
    _,session=require(request,True)
    raw=await request.body()
    if not raw or len(raw)>100*1024*1024:
        fail("Export archive must be between 1 byte and 100 MiB",422)
    return envelope(await asyncio.to_thread(upload_export_to_worker,session,raw))


@app.post(PREFIX+"/projects/{identity}/export")
async def project_export_create(identity:str,request:Request):
    data=await body(request)
    return await enqueue(request,"project.export",{**data,"id":identity})


@app.post(PREFIX+"/exports/{export_id}/import")
async def project_export_import(export_id:str,request:Request):
    data=await body(request)
    return await enqueue(request,"project.import",{**data,"exportId":export_id})


@app.get(PREFIX+"/projects/{identity}/remote-databases")
async def remote_db_list(identity:str,request:Request):
    return await read(request,"remote-db-connections",{"id":identity},admin=True)


@app.post(PREFIX+"/projects/{identity}/remote-databases")
async def remote_db_create(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"remote-db-create",None,{**(await body(request)),"id":identity}))


@app.delete(PREFIX+"/projects/{identity}/remote-databases/{conn_id}")
async def remote_db_delete(identity:str,conn_id:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"remote-db-delete",None,{**(await body(request)),"id":identity,"connectionId":conn_id}))


@app.post(PREFIX+"/projects/{identity}/remote-databases/{conn_id}/test")
async def remote_db_test(identity:str,conn_id:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"remote-db-test",None,{"id":identity,"connectionId":conn_id}))


@app.post(PREFIX+"/projects/{identity}/remote-databases/{conn_id}/migrations/preview")
async def remote_db_preview(identity:str,conn_id:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"remote-db-preview",None,{**(await body(request)),"id":identity,"connectionId":conn_id}))


@app.post(PREFIX+"/projects/{identity}/remote-databases/{conn_id}/migrations/execute")
async def remote_db_execute(identity:str,conn_id:str,request:Request):
    data=await body(request)
    return await migration_approved_job(request,"remote_db.migrate",identity,{**data,"connectionId":conn_id})


@app.get(PREFIX+"/projects/{identity}/remote-databases/history")
async def remote_db_history(identity:str,request:Request):
    return await read(request,"remote-db-history",{"id":identity},admin=True)


@app.post(PREFIX+"/hooks/github/deploy")
async def github_deploy_webhook(request:Request):
    client_ip=request.client.host if request.client else "local"
    project_name=request.headers.get("x-gyulab-project","").strip()
    if not auth.rate_limit("git-hook:"+client_ip,30) or (project_name and not auth.rate_limit("git-hook-proj:"+project_name[:50],15)):
        fail("Too many webhook requests",429)
    raw=await request.body()
    if not raw or len(raw)>65536:
        fail("Invalid webhook payload size",413)
    try:
        raw_text=raw.decode("utf-8")
    except UnicodeDecodeError:
        fail("Webhook payload must be UTF-8 JSON",422)
    result=await asyncio.to_thread(worker,None,"git-webhook",None,{
        "project":project_name,
        "timestamp":request.headers.get("x-gyulab-timestamp",""),
        "delivery":request.headers.get("x-gyulab-delivery",""),
        "signature":request.headers.get("x-gyulab-signature-256",""),
        "rawBody":raw_text,
    })
    status=202 if result.get("queued") else 200
    return JSONResponse(envelope(result),status_code=status)


@app.post(PREFIX+"/projects")
async def create_project(request:Request):return await enqueue(request,"project.create",await body(request))


@app.post(PREFIX+"/projects/{identity}/actions")
async def project_action(identity:str,request:Request):return await enqueue(request,"project.action",{**(await body(request)),"id":identity})


@app.patch(PREFIX+"/projects/{identity}/databases/{db_id}")
async def project_attach(identity:str,db_id:str,request:Request):return await enqueue(request,"db.attach",{**(await body(request)),"id":db_id,"projectId":identity})


@app.patch(PREFIX+"/projects/{identity}/visibility")
async def visibility(identity:str,request:Request):return await enqueue(request,"project.visibility",{**(await body(request)),"id":identity})


@app.get(PREFIX+"/projects/{identity}/invites")
async def project_invites(identity:str,request:Request):
    return await read(request,"project-invites",{"id":identity},admin=True)


@app.post(PREFIX+"/projects/{identity}/invites")
async def project_invite_create(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"share-invite-create",None,{**(await body(request)),"id":identity}))


@app.post(PREFIX+"/projects/{identity}/invites/revoke-all")
async def project_invite_revoke_all(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"share-invite-revoke-all",None,{"id":identity}))


@app.post(PREFIX+"/projects/{identity}/invites/{invite_id}/revoke")
async def project_invite_revoke(identity:str,invite_id:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"share-invite-revoke",None,{"id":identity,"inviteId":invite_id}))


@app.delete(PREFIX+"/projects/{identity}/invites/{invite_id}")
async def project_invite_delete(identity:str,invite_id:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"share-invite-delete",None,{"id":identity,"inviteId":invite_id}))


@app.delete(PREFIX+"/projects/{identity}/invites")
async def project_invite_clear_inactive(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"share-invite-clear-inactive",None,{"id":identity}))


@app.delete(PREFIX+"/projects/{identity}")
async def delete_project(identity:str,request:Request):return await enqueue(request,"project.delete",{**(await body(request)),"id":identity})


@app.get(PREFIX+"/databases")
async def databases(request:Request):return await read(request,"databases",admin=True)


@app.post(PREFIX+"/databases")
async def create_database(request:Request):return await enqueue(request,"db.create",await body(request))


@app.patch(PREFIX+"/databases/{identity}/attachment")
async def attach(identity:str,request:Request):return await enqueue(request,"db.attach",{**(await body(request)),"id":identity})


@app.post(PREFIX+"/databases/{identity}/test")
async def test_database(identity:str,request:Request):return await enqueue(request,"db.test",{"id":identity})


@app.post(PREFIX+"/databases/{identity}/reset-password")
async def reset_database(identity:str,request:Request):return await enqueue(request,"db.reset",{"id":identity})


@app.post(PREFIX+"/databases/{identity}/backup")
async def backup_database(identity:str,request:Request):return await enqueue(request,"db.backup",{"id":identity})


@app.delete(PREFIX+"/databases/{identity}")
async def delete_database(identity:str,request:Request):return await enqueue(request,"db.delete",{**(await body(request)),"id":identity})


@app.post(PREFIX+"/databases/{identity}/recover")
async def recover_database(identity:str,request:Request):return await enqueue(request,"db.recover",{**(await body(request)),"id":identity})


@app.post(PREFIX+"/databases/{identity}/restore")
async def restore_database(identity:str,request:Request):return await enqueue(request,"db.restore",{**(await body(request)),"id":identity})


@app.post(PREFIX+"/databases/{identity}/credentials/reveal")
async def reveal(identity:str,request:Request):
    user,session=require(request,True);data=await body(request)
    if not auth.rate_limit("stepup:"+user["id"],5):fail("Too many re-authentication attempts",429)
    if not await asyncio.to_thread(auth.verify_password,user,str(data.get("password",""))):
        auth.audit(user["email"],"database.credentials.denied","database",identity,"error");fail("Re-authentication failed",401)
    with auth.connect() as db:db.execute("UPDATE sessions SET step_up_at=? WHERE id=?",(time.time(),session["id"]))
    try:return envelope(await asyncio.to_thread(worker,session,"reveal",None,{"id":identity}))
    finally:
        with auth.connect() as db:db.execute("UPDATE sessions SET step_up_at=0 WHERE id=?",(session["id"],))


@app.get(PREFIX+"/deployments")
async def deployments(request:Request,project:str="",target:str="",profileId:str=""):
    return await read(request,"deployments",{"project":project,"target":target,"profileId":profileId})


@app.post(PREFIX+"/deployments/{identity}/rollback")
async def rollback(identity:str,request:Request):return await enqueue(request,"deployment.rollback",{**(await body(request)),"id":identity})


@app.get(PREFIX+"/backups")
async def backups(request:Request):return await read(request,"backups",admin=True)


@app.get(PREFIX+"/backups/recovery-history")
async def recoveries(request:Request):return await read(request,"recovery-history",admin=True)


@app.post(PREFIX+"/backups/{identity}/verify")
async def verify(identity:str,request:Request):return await enqueue(request,"backup.verify",{"id":identity})


@app.post(PREFIX+"/backups/{identity}/restore")
async def restore_test(identity:str,request:Request):return await enqueue(request,"backup.validate",{"id":identity})


@app.post(PREFIX+"/backups/{identity}/recover-project")
async def restore_project(identity:str,request:Request):return await enqueue(request,"backup.project_restore",{**(await body(request)),"id":identity})


async def retention_step_up(request,data):
    user,session=require(request,True)
    if not auth.rate_limit("retention-stepup:"+user["id"],5):
        fail("Too many re-authentication attempts",429)
    if not await asyncio.to_thread(auth.verify_password,user,str(data.get("password",""))):
        auth.audit(user["email"],"retention.authorization.denied","security","backup","error")
        fail("Re-authentication failed",401)
    return session


@app.get(PREFIX+"/retention/policy")
async def retention_policy(request:Request):
    return await read(request,"retention-policy",admin=True)


@app.put(PREFIX+"/retention/policy")
async def retention_policy_update(request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"retention-policy-update",None,await body(request)))


@app.get(PREFIX+"/retention/storage")
async def retention_storage(request:Request):
    return await read(request,"retention-storage",admin=True)


@app.post(PREFIX+"/retention/dry-run")
async def retention_dry_run(request:Request):
    return await read(request,"retention-plan",admin=True)


@app.post(PREFIX+"/retention/approve")
async def retention_approve(request:Request):
    data=await body(request)
    await retention_step_up(request,data)
    return await enqueue(request,"retention.approve",{"planId":data.get("planId"),"confirmation":data.get("confirmation")})


@app.post(PREFIX+"/retention/disable")
async def retention_disable(request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"retention-disable"))


@app.get(PREFIX+"/retention/backups")
async def retention_catalog(request:Request,q:str="",kind:str="",project:str="",engine:str="",state:str="",
                            backupClass:str="",pinned:bool|None=None,expired:bool|None=None,sort:str="createdAt",
                            order:str="desc",offset:int=0,limit:int=50):
    return await read(request,"retention-catalog",{"q":q[:200],"kind":kind,"project":project,"engine":engine,
        "state":state,"class":backupClass,"pinned":pinned,"expired":expired,"sort":sort,"order":order,"offset":offset,"limit":limit},True)


@app.post(PREFIX+"/retention/backups/create")
async def retention_create(request:Request):
    return await enqueue(request,"retention.backup_create",await body(request))


@app.post(PREFIX+"/retention/backups/delete")
async def retention_delete(request:Request):
    data=await body(request)
    await retention_step_up(request,data)
    data.pop("password",None)
    return await enqueue(request,"retention.delete",data)


@app.post(PREFIX+"/retention/backups/preview-delete")
async def retention_preview_delete(request:Request):
    return await read(request,"retention-preview-delete",await body(request),True)


@app.post(PREFIX+"/retention/backups/cleanup")
async def retention_cleanup(request:Request):
    data=await body(request)
    await retention_step_up(request,data)
    return await enqueue(request,"retention.cleanup",{"confirmation":data.get("confirmation")})


@app.get(PREFIX+"/retention/backups/{identity}")
async def retention_detail(identity:str,request:Request):
    return await read(request,"retention-detail",{"id":identity},True)


@app.patch(PREFIX+"/retention/backups/{identity}")
async def retention_metadata(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"retention-metadata",None,{"id":identity,"changes":await body(request)}))


@app.post(PREFIX+"/retention/backups/{identity}/restore")
async def retention_restore(identity:str,request:Request):
    data=await body(request)
    await retention_step_up(request,data)
    return await enqueue(request,"retention.restore",{"id":identity,"confirmation":data.get("confirmation")})


def open_backup_stream(session,identity):
    client=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    stream=None
    try:
        client.settimeout(90)
        client.connect("/run/gyulab-management/worker.sock")
        client.sendall(json.dumps({"session":session["id"],"op":"retention-download","params":{"id":identity}}).encode()+b"\n")
        stream=client.makefile("rb")
        header=json.loads(stream.readline(65537))
        if "error" in header:fail(header["error"],header.get("status",409))
        filename=header["data"]["filename"]
        return client,stream,filename
    except (OSError,ValueError,KeyError):
        if stream:stream.close()
        client.close()
        fail("Backup stream unavailable",503)
    except BaseException:
        if stream:stream.close()
        client.close()
        raise


@app.post(PREFIX+"/retention/backups/{identity}/download")
async def retention_download(identity:str,request:Request):
    data=await body(request)
    session=await retention_step_up(request,data)
    client,stream,filename=await asyncio.to_thread(open_backup_stream,session,identity)
    def chunks():
        try:
            while chunk:=stream.read(128*1024):
                yield chunk
        finally:
            stream.close()
            client.close()
    return StreamingResponse(chunks(),media_type="application/x-tar",headers={
        "Content-Disposition":f'attachment; filename="{filename}"',"Cache-Control":"no-store"})


@app.get(PREFIX+"/servers")
async def servers(request:Request):return await read(request,"servers",admin=True)


@app.get(PREFIX+"/system/packages")
async def system_packages(request:Request,q:str="",scope:str="all",offset:int=0,limit:int=50):
    return await read(request,"system-packages",{"q":q[:120],"scope":scope,"offset":offset,"limit":limit},True)


@app.post(PREFIX+"/system/packages/plan")
async def system_package_plan(request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"system-package-plan",None,await body(request)))


@app.post(PREFIX+"/system/packages/apply")
async def system_package_apply(request:Request):
    data=await body(request)
    await retention_step_up(request,data)
    return await enqueue(request,"system.package_apply",{"planId":data.get("planId"),"confirmation":data.get("confirmation")})


@app.get(PREFIX+"/system/services")
async def system_services(request:Request):
    return await read(request,"system-services",admin=True)


@app.post(PREFIX+"/system/services/{unit}/action")
async def system_service_action(unit:str,request:Request):
    require(request,True)
    data=await body(request)
    from . import system_admin
    try:
        system_admin.validate_service_action(unit,data.get("action"))
    except Exception as exc:
        fail(str(exc),getattr(exc,"status",403))
    await retention_step_up(request,data)
    return await enqueue(request,"system.service_action",{"unit":unit,"action":data.get("action")})


@app.get(PREFIX+"/containers")
async def containers(request:Request):return await read(request,"containers",admin=True)


@app.get(PREFIX+"/monitoring/metrics")
async def monitoring(request:Request,range:str="24h"):return await read(request,"metrics",{"range":range},True)


@app.get(PREFIX+"/logs")
async def logs(request:Request,level:str="",service:str="",q:str=""):return await read(request,"logs",{"level":level,"service":service,"q":q[:200]},True)


@app.get(PREFIX+"/security/checks")
async def security(request:Request):return await read(request,"security",admin=True)


@app.get(PREFIX+"/audit-logs")
async def audit_log(request:Request,result:str="",q:str=""):
    _,session=require(request,True);events=auth.audit_list()+await asyncio.to_thread(worker,session,"read","audit")
    events=sorted(events,key=lambda r:r["timestamp"],reverse=True)
    return envelope([e for e in events if (not result or e["result"]==result) and (not q or q.lower() in json.dumps(e).lower())][:500])


async def alerts(request):
    user,session=require(request);items=await asyncio.to_thread(worker,session,"read","notifications")
    with auth.connect() as db:ids={row[0] for row in db.execute("SELECT alert_id FROM acknowledgements WHERE user_id=?",(user["id"],))}
    return user,[dict(item,acknowledged=item["id"] in ids) for item in items]


@app.get(PREFIX+"/notifications")
async def notifications(request:Request):return envelope((await alerts(request))[1])


@app.post(PREFIX+"/notifications/acknowledge-all")
async def ack_all(request:Request):
    require(request,True);user,items=await alerts(request)
    with auth.connect() as db:db.executemany("INSERT OR IGNORE INTO acknowledgements VALUES (?,?)",[(user["id"],i["id"]) for i in items])
    return envelope({"acknowledged":len(items)})


@app.post(PREFIX+"/notifications/{identity}/acknowledge")
async def ack_one(identity:str,request:Request):
    require(request,True);user,items=await alerts(request);item=next((i for i in items if i["id"]==identity),None)
    if not item:fail("Notification not found",404)
    with auth.connect() as db:db.execute("INSERT OR IGNORE INTO acknowledgements VALUES (?,?)",(user["id"],identity))
    return envelope(dict(item,acknowledged=True))


@app.get(PREFIX+"/settings/webhooks")
async def get_webhooks(request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"slack-status"))


@app.put(PREFIX+"/settings/webhooks")
async def update_webhooks(request:Request):
    data=await body(request)
    session=await retention_step_up(request,data)
    data.pop("password",None)
    with auth.connect() as db:db.execute("UPDATE sessions SET step_up_at=? WHERE id=?",(time.time(),session["id"]))
    try:return envelope(await asyncio.to_thread(worker,session,"slack-config",None,data))
    finally:
        with auth.connect() as db:db.execute("UPDATE sessions SET step_up_at=0 WHERE id=?",(session["id"],))


@app.post(PREFIX+"/settings/webhooks/test")
async def test_webhooks(request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"slack-test"))


@app.get(PREFIX+"/settings/db-admin-links")
def admin_links(request:Request):require(request,True);return envelope({})


@app.get(PREFIX+"/showcase/settings")
async def showcase_site_settings_get(request:Request):
    return await read(request,"showcase-site-settings",admin=True)


@app.put(PREFIX+"/showcase/settings")
async def showcase_site_settings_update(request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"showcase-site-settings-update",None,await body(request)))


@app.patch(PREFIX+"/projects/{identity}/stage")
async def project_stage_update(identity:str,request:Request):
    _,session=require(request,True)
    data=await body(request)
    return envelope(await asyncio.to_thread(worker,session,"project-stage-update",None,{"id":identity,"stage":data.get("stage")}))


@app.get(PREFIX+"/projects/{identity}/showcase")
async def project_showcase_get(identity:str,request:Request):
    return await read(request,"project-showcase",{"id":identity},True)


@app.put(PREFIX+"/projects/{identity}/showcase")
async def project_showcase_update(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"project-showcase-update",None,{**(await body(request)),"id":identity}))


def _upload_showcase_thumbnail_sync(session,identity,raw:bytes):
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(60)
            client.connect("/run/gyulab-management/worker.sock")
            header=json.dumps({"session":session["id"],"op":"project-showcase-thumbnail-upload","params":{"id":identity,"size":len(raw)}}).encode()+b"\n"
            client.sendall(header)
            client.sendall(raw)
            with client.makefile("rb") as stream:
                line=stream.readline(65537)
    except OSError:
        fail("Management worker unavailable",503)
    try:
        res=json.loads(line)
    except ValueError:
        fail("Management worker returned invalid response",503)
    if "error" in res:
        fail(res["error"],res.get("status",409))
    return res["data"]


def _read_showcase_thumbnail_sync(session,op,params):
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(30)
            client.connect("/run/gyulab-management/worker.sock")
            header=json.dumps({"session":session["id"] if session else None,"op":op,"params":params}).encode()+b"\n"
            client.sendall(header)
            with client.makefile("rb") as stream:
                line=stream.readline(65537)
                res=json.loads(line)
                if "error" in res:
                    fail(res["error"],res.get("status",404))
                meta=res["data"]
                size=int(meta["size"])
                raw=stream.read(size)
                return raw,meta["contentType"]
    except HTTPException:
        raise
    except (OSError,ValueError,KeyError):
        fail("Thumbnail unavailable",503)


@app.post(PREFIX+"/projects/{identity}/showcase/thumbnail")
async def project_showcase_thumbnail_upload(identity:str,request:Request):
    _,session=require(request,True)
    buf=bytearray()
    async for chunk in request.stream():
        buf.extend(chunk)
        if len(buf)>showcase.MAX_THUMBNAIL_BYTES:
            fail("Thumbnail image must be 3 MB or smaller",413)
    if not buf:
        fail("Empty thumbnail upload",422)
    return envelope(await asyncio.to_thread(_upload_showcase_thumbnail_sync,session,identity,bytes(buf)))


@app.delete(PREFIX+"/projects/{identity}/showcase/thumbnail")
async def project_showcase_thumbnail_delete(identity:str,request:Request):
    _,session=require(request,True)
    return envelope(await asyncio.to_thread(worker,session,"project-showcase-thumbnail-delete",None,{"id":identity}))


@app.get(PREFIX+"/projects/{identity}/showcase/thumbnail")
async def project_showcase_thumbnail_admin_get(identity:str,request:Request):
    _,session=require(request,True)
    raw,mime=await asyncio.to_thread(_read_showcase_thumbnail_sync,session,"project-showcase-thumbnail-read",{"id":identity})
    return Response(content=raw,media_type=mime,headers={"Cache-Control":"private, max-age=300","X-Content-Type-Options":"nosniff"})


@app.get("/api/showcase/projects/{slug}/thumbnail")
async def public_showcase_thumbnail_get(slug:str,request:Request):
    if not (showcase.is_host(request.url.hostname) or request.url.hostname in ("localhost","127.0.0.1")):
        fail("Not found",404)
    raw,mime=await asyncio.to_thread(_read_showcase_thumbnail_sync,None,"showcase-public-thumbnail",{"slug":slug})
    return Response(content=raw,media_type=mime,headers={"Cache-Control":"public, max-age=86400","X-Content-Type-Options":"nosniff"})


def _showcase_client_ip(request:Request):
    cf_ip=(request.headers.get("cf-connecting-ip") or "").strip()
    if cf_ip:
        return cf_ip[:64]
    xff=(request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if xff:
        return xff[:64]
    return (request.client.host if request.client else "unknown")[:64]


@app.get("/api/showcase/projects")
async def public_showcase_projects(request:Request):
    if not (showcase.is_host(request.url.hostname) or request.url.hostname in ("localhost","127.0.0.1")):
        fail("Not found",404)
    return envelope(await asyncio.to_thread(worker,None,"showcase-catalog"))


@app.post("/api/showcase/projects/{slug}/visit")
async def public_showcase_visit(slug:str,request:Request):
    if not (showcase.is_host(request.url.hostname) or request.url.hostname in ("localhost","127.0.0.1")):
        fail("Not found",404)
    client_ip=_showcase_client_ip(request)
    if not showcase.rate_limit("visit:"+client_ip,limit=40,window=60):
        fail("Too many requests",429)
    return envelope(await asyncio.to_thread(worker,None,"showcase-visit",None,{
        "slug":slug,
        "clientIp":client_ip,
        "userAgent":(request.headers.get("user-agent") or "")[:200],
    }))


@app.post("/api/showcase/projects/{slug}/like")
async def public_showcase_like(slug:str,request:Request):
    if not (showcase.is_host(request.url.hostname) or request.url.hostname in ("localhost","127.0.0.1")):
        fail("Not found",404)
    client_ip=_showcase_client_ip(request)
    if not showcase.rate_limit("like:"+client_ip,limit=20,window=60):
        fail("Too many requests",429)
    return envelope(await asyncio.to_thread(worker,None,"showcase-like",None,{
        "slug":slug,
        "clientIp":client_ip,
        "userAgent":(request.headers.get("user-agent") or "")[:200],
    }))


@app.get(PREFIX+"/jobs/{identity}")
async def job(identity:str,request:Request):
    _,session=require(request);return envelope(await asyncio.to_thread(worker,session,"job",None,{"id":identity}))

# Backend-only Phase 15 API.
@app.get(PREFIX+"/projects/{identity}/workspace")
async def workspace_get(identity:str,request:Request):
    return await read(request,"workspace",{"id":identity})


@app.post(PREFIX+"/projects/{identity}/workspace/{action}")
async def workspace_action(identity:str,action:str,request:Request):
    if action not in ("create","start","stop","limits","grant","revoke","execute","packages","delete","promote","restore","db_configure","db_enable","db_query","db_delete","db_restore","db_console_open","db_console_ticket","db_credentials"):
        fail("Unsupported workspace action",404)
    user,session=require(request,administrator=action not in ("execute","db_query","db_console_open","db_console_ticket","db_credentials"))
    data=await body(request)
    if action=="db_console_ticket":
        route=await asyncio.to_thread(worker,session,"read","workspace-console-route",{"id":identity,"engine":data.get("engine")})
        auth.audit(user["email"],"workspace.db_console.ticket","project",identity,"success","Scoped console ticket created")
        return envelope(console_access.create_ticket(session["id"],route))
    if action=="db_credentials":return envelope(await asyncio.to_thread(worker,session,"read","workspace-db-credentials",{"id":identity,"engine":data.get("engine")}))
    step_up=action in ("grant","revoke","delete","promote","restore","db_delete","db_restore")
    if step_up:
        await retention_step_up(request,data)
        data.pop("password",None)
        with auth.connect() as db:
            db.execute("UPDATE sessions SET step_up_at=? WHERE id=?",(time.time(),session["id"]))
    try:
        key=request.headers.get("idempotency-key") or secrets.token_hex(16)
        job=await asyncio.to_thread(worker,session,"submit","workspace."+action,{**data,"id":identity},key)
        return JSONResponse(envelope(job),status_code=202,headers={"Location":f"{PREFIX}/jobs/{job['id']}"})
    finally:
        if step_up:
            with auth.connect() as db:
                db.execute("UPDATE sessions SET step_up_at=0 WHERE id=?",(session["id"],))


@app.get("/open",response_class=HTMLResponse)
async def db_console_open_page(request:Request):
    if not console_access.is_host(request.url.hostname):fail("Not found",404)
    return HTMLResponse(console_access.OPEN_PAGE,headers={"Content-Security-Policy":"default-src 'none'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"})


@app.post("/open")
async def db_console_redeem(request:Request):
    if not console_access.is_host(request.url.hostname) or request.headers.get("origin")!="https://"+request.url.hostname:fail("Forbidden",403)
    raw=await request.body()
    if len(raw)>2048:fail("Invalid ticket",422)
    try:data=json.loads(raw)
    except ValueError:fail("Invalid ticket",422)
    value=console_access.redeem(data.get("token") if isinstance(data,dict) else None)
    if not value:fail("Expired or consumed console ticket",401)
    token,record=value
    if request.url.hostname!=console_access.host(record["project_id"],record["engine"]):fail("Console ticket target mismatch",403)
    route=await asyncio.to_thread(worker,{"id":record["parent"]},"read","workspace-console-route",{"id":record["project_id"],"engine":record["engine"]})
    if route["routeId"]!=record["route_id"]:fail("Console restarted; open again",409)
    path=console_access.prefix(record["project_id"],record["engine"])
    response=JSONResponse({"path":path})
    response.set_cookie(console_access.COOKIE,token,max_age=1800,path=path,secure=True,httponly=True,samesite="strict")
    return response


console_slots=asyncio.Semaphore(8)


@app.api_route("/console/{identity}/{engine}/{rest:path}",methods=["GET","HEAD","POST","PUT","PATCH","DELETE","OPTIONS"])
async def db_console_proxy(request:Request,identity:str,engine:str,rest:str):
    if not identity.isdigit() or engine not in ("postgres","mysql","mongodb") or request.url.hostname!=console_access.host(identity,engine):fail("Not found",404)
    if any(part in ("..",".") for part in rest.split("/")) or "\\" in rest:fail("Invalid path",400)
    if request.headers.get("sec-fetch-site") in ("cross-site","same-site") and rest:fail("Cross-origin console request blocked",403)
    if request.method not in ("GET","HEAD","OPTIONS"):
        origin=request.headers.get("origin");expected="https://"+request.url.hostname
        if origin!=expected and not (not origin and request.headers.get("referer","").startswith(expected+console_access.prefix(identity,engine))):fail("Invalid console origin",403)
    record=console_access.resolve(request.cookies.get(console_access.COOKIE),identity,engine)
    if not record:fail("Open this console from GyuLab again",401)
    raw_path=request.scope.get("raw_path",b"").decode("ascii")
    length=request.headers.get("content-length")
    if length and (not length.isdigit() or int(length)>console_access.LIMIT):fail("Console upload too large",413)
    data=bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data)>console_access.LIMIT:fail("Console upload too large",413)
    async with console_slots:
        route=await asyncio.to_thread(worker,{"id":record["parent"]},"read","workspace-console-route",{"id":identity,"engine":engine})
        if route["routeId"]!=record["route_id"]:fail("Console restarted; open again",409)
        try:status,headers,payload=await asyncio.to_thread(console_access.upstream,route,request.method,raw_path,request.url.query,dict(request.headers),bytes(data))
        except (OSError,ValueError):fail("Development database console unavailable",502)
        except Exception:fail("Development database console unavailable",502)
    response=Response(payload,status_code=status)
    for key,value in headers:response.raw_headers.append((key.lower().encode("ascii"),value.encode("latin-1")))
    return response
