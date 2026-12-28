"""Slack-only delivery, durable incident deduplication and protected configuration."""
import fcntl
import http.client
import json
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import core, git_deploy, host, retention

DB=Path("/var/lib/gyulab/management/slack-alerts.db")
LOCK=Path("/run/lock/gyulab-slack-alerts.lock")
SLACK_URL=re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9_-]{1,100}/[A-Za-z0-9_-]{1,100}/[A-Za-z0-9_-]{1,200}")
SERVICES=("nginx","named","tailscaled","docker","chrony","gyulab-management-api","gyulab-management-worker",
          "gyulab-retention.timer","gyulab-workspace-gateway","gyulab-workspace-reconcile.timer")


@contextmanager
def connect():
    with closing(sqlite3.connect(DB,timeout=10)) as db,db:
        db.row_factory=sqlite3.Row
        yield db


@contextmanager
def locked():
    with LOCK.open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        yield


def initialize():
    DB.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS config(id INTEGER PRIMARY KEY CHECK(id=1),
            enabled INTEGER NOT NULL DEFAULT 0, secret TEXT NOT NULL DEFAULT '',
            last_sent REAL, last_test REAL, last_error TEXT, retry_at REAL NOT NULL DEFAULT 0);
        INSERT OR IGNORE INTO config(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS delivered(key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, message TEXT NOT NULL);
        """)
    DB.chmod(0o600)


def validate_url(value):
    if not isinstance(value,str) or not SLACK_URL.fullmatch(value.strip()):
        raise core.CoreError("Enter a valid Slack Incoming Webhook HTTPS URL",422)
    return value.strip()


def status():
    with connect() as db:row=db.execute("SELECT * FROM config WHERE id=1").fetchone()
    return {"slackEnabled":bool(row["enabled"]),"configured":bool(row["secret"]),
            "webhookUrlMasked":"https://hooks.slack.com/services/••••••••" if row["secret"] else "",
            "lastSentAt":datetime.fromtimestamp(row["last_sent"],timezone.utc).isoformat() if row["last_sent"] else None,
            "lastTestAt":datetime.fromtimestamp(row["last_test"],timezone.utc).isoformat() if row["last_test"] else None,
            "lastError":row["last_error"],"discordEnabled":False,"telegramEnabled":False}


def save(params):
    if not isinstance(params,dict) or set(params)-{"slackEnabled","webhookUrl","remove"}:
        raise core.CoreError("Invalid Slack settings",422)
    enabled=params.get("slackEnabled")
    remove=params.get("remove",False)
    if type(enabled) is not bool or type(remove) is not bool or remove and enabled:
        raise core.CoreError("Invalid Slack delivery setting",422)
    url=params.get("webhookUrl","")
    if not isinstance(url,str):
        raise core.CoreError("Invalid Slack webhook URL",422)
    if url and remove:
        raise core.CoreError("Remove or replace the webhook in a single operation",422)
    if url:url=validate_url(url)
    with locked(),connect() as db:
        row=db.execute("SELECT * FROM config WHERE id=1").fetchone()
        secret="" if remove else git_deploy.encrypt_secret(url) if url else row["secret"]
        if enabled and not secret:raise core.CoreError("Configure a Slack webhook before enabling alerts",422)
        changed=bool(url or remove or bool(row["enabled"])!=enabled)
        db.execute("UPDATE config SET enabled=?,secret=?,retry_at=0,last_error=NULL WHERE id=1",(int(enabled),secret))
        if changed:
            db.execute("DELETE FROM delivered")
            if url or remove:db.execute("UPDATE config SET last_sent=NULL,last_test=NULL WHERE id=1")
    return status()


class DeliveryError(Exception):
    def __init__(self,message,retry_after=300):
        super().__init__(message)
        self.retry_after=retry_after


def send(secret,message):
    url=validate_url(git_deploy.decrypt_secret(secret))
    # Fixed host and TLS verification; no redirects, proxy tunnelling or user-supplied hosts.
    conn=http.client.HTTPSConnection("hooks.slack.com",timeout=10)
    try:
        conn.request("POST",url[len("https://hooks.slack.com"):],
                     body=json.dumps({"text":message,"mrkdwn":False,"unfurl_links":False,"unfurl_media":False}).encode(),
                     headers={"Content-Type":"application/json","User-Agent":"GyuLab-Alerts/1"})
        response=conn.getresponse()
        reply=response.read(256).strip()
        if response.status==200 and reply==b"ok":return
        if response.status==429:
            try:delay=max(60,min(3600,int(response.getheader("Retry-After","300"))))
            except ValueError:delay=300
            raise DeliveryError("Slack rate limit reached",delay)
        raise DeliveryError(f"Slack rejected the delivery (HTTP {response.status})",300)
    except (OSError,http.client.HTTPException):
        raise DeliveryError("Slack HTTPS delivery unavailable",300) from None
    finally:
        conn.close()


def test():
    with locked():
        with connect() as db:
            row=db.execute("SELECT * FROM config WHERE id=1").fetchone()
            if not row["secret"]:raise core.CoreError("Configure a Slack webhook first",409)
            if row["last_test"] and time.time()-row["last_test"]<30:raise core.CoreError("Wait 30 seconds before sending another test",429)
            db.execute("UPDATE config SET last_test=? WHERE id=1",(time.time(),))
        try:
            send(row["secret"],"GyuLab test alert\nSlack notifications are connected.")
        except DeliveryError as exc:
            with connect() as db:db.execute("UPDATE config SET last_error=?,retry_at=? WHERE id=1",(str(exc),time.time()+exc.retry_after))
            raise core.CoreError(str(exc),502) from None
        with connect() as db:db.execute("UPDATE config SET last_sent=?,last_error=NULL,retry_at=0 WHERE id=1",(time.time(),))
    return {"sent":True}


def collect():
    incidents={}
    def alert(key,fingerprint,message):
        incidents[key]=(fingerprint,message)
    units=list(SERVICES)
    from . import public_share
    if public_share._configured_cloudflare_domain():units.append("cloudflared")
    docker_active=False
    for unit in units:
        state=core.command(["systemctl","is-active",unit],required=False).stdout.strip()
        if unit=="docker":docker_active=state=="active"
        if state!="active":alert("service:"+unit,"down",f"CRITICAL: {unit} is {state or 'unavailable'}")
    if docker_active:
        try:
            containers={c["name"]:c for c in core.containers()}
            for engine in core.ENGINE_VERSIONS:
                c=containers.get(engine)
                if not c or c["health"]!="healthy":
                    alert("database:"+engine,"down",f"CRITICAL: {engine} database container is unavailable or unhealthy")
        except core.CoreError:
            alert("service:docker-inspection","down","CRITICAL: Docker container health could not be inspected")
    else:
        for engine in core.ENGINE_VERSIONS:alert("database:"+engine,"down",f"CRITICAL: {engine} database container unavailable while Docker is down")
    disk=retention.disk_status()
    if disk["warningStage"] or disk["targetFreeBreached"]:
        level="CRITICAL" if disk["warningStage"]>=3 else "WARNING"
        alert("storage",f"{disk['warningStage']}:{disk['targetFreeBreached']}",f"{level}: Disk usage {disk['usedPercent']}%; {disk['availableBytes']//(1024**3)} GiB available (storage stage {disk['warningStage']})")
    days=host.crl_days()
    if days<=7:
        alert("crl","expired" if days<0 else "warning","CRITICAL: CRL expired or unreadable" if days<0 else f"WARNING: CRL expires in {days} day(s)")
    return incidents


def tick():
    initialize()
    with locked():
        with connect() as db:
            row=db.execute("SELECT * FROM config WHERE id=1").fetchone()
            if not row["enabled"] or not row["secret"] or row["retry_at"]>time.time():return
            previous={r["key"]:(r["fingerprint"],r["message"]) for r in db.execute("SELECT * FROM delivered")}
        try:current=collect()
        except (OSError,core.CoreError,ValueError):
            with connect() as db:db.execute("UPDATE config SET last_error='Server alert collection failed' WHERE id=1")
            return
        changes=[message for key,(fingerprint,message) in current.items() if key not in previous or previous[key][0]!=fingerprint]
        changes.extend("RECOVERED: "+old[1] for key,old in previous.items() if key not in current)
        if not changes:return
        try:
            send(row["secret"],"GyuLab infrastructure alerts\n"+"\n".join(changes))
        except DeliveryError as exc:
            with connect() as db:db.execute("UPDATE config SET last_error=?,retry_at=? WHERE id=1",(str(exc),time.time()+exc.retry_after))
            return
        with connect() as db:
            db.execute("DELETE FROM delivered")
            db.executemany("INSERT INTO delivered VALUES(?,?,?)",[(key,*value) for key,value in current.items()])
            db.execute("UPDATE config SET last_sent=?,last_error=NULL,retry_at=0 WHERE id=1",(time.time(),))


if __name__=="__main__":
    os.umask(0o077)
    tick()
