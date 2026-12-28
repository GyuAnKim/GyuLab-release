import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import struct
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError

STATE = Path(os.environ.get("GYULAB_API_STATE", "/var/lib/gyulab-management"))
DB = STATE / "auth.db"
HASHER = PasswordHasher(time_cost=2, memory_cost=32768, parallelism=2)
SESSION_TTL = 8 * 3600


def utc(timestamp=None):
    return datetime.fromtimestamp(timestamp if timestamp is not None else time.time(), timezone.utc).isoformat()


@contextmanager
def connect():
    with closing(sqlite3.connect(DB, timeout=10)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn


def initialize():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with connect() as db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL CHECK(role IN ('admin','developer')), password_hash TEXT NOT NULL,
            assigned_projects TEXT NOT NULL DEFAULT '[]', disabled INTEGER NOT NULL DEFAULT 0,
            expires_at REAL, must_change INTEGER NOT NULL DEFAULT 0, last_login REAL,
            mfa_secret TEXT, mfa_counter INTEGER NOT NULL DEFAULT -1
        );
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            csrf TEXT NOT NULL, issued_at REAL NOT NULL, expires_at REAL NOT NULL, step_up_at REAL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS challenges (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS attempts (key TEXT NOT NULL, timestamp REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS attempts_key ON attempts(key,timestamp);
        CREATE TABLE IF NOT EXISTS audit (
            id TEXT PRIMARY KEY, timestamp REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
            target_type TEXT NOT NULL, target_name TEXT NOT NULL, result TEXT NOT NULL, details TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS acknowledgements (user_id TEXT NOT NULL, alert_id TEXT NOT NULL, PRIMARY KEY(user_id,alert_id));
        """)
        db.execute("BEGIN IMMEDIATE")
        for table, name, definition in (
            ("users", "mfa_enrollment_required", "INTEGER NOT NULL DEFAULT 0"),
            ("sessions", "mfa_verified", "INTEGER NOT NULL DEFAULT 0"),
            ("challenges", "kind", "TEXT NOT NULL DEFAULT 'login_verify'"),
            ("challenges", "secret", "TEXT"),
            ("challenges", "session_id", "TEXT"),
        ):
            if name not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    DB.chmod(0o600)


def active_user(row):
    return row is not None and not row["disabled"] and (row["expires_at"] is None or row["expires_at"] > time.time())


def user_json(row):
    return {"id": row["id"], "name": row["name"], "email": row["email"], "role": row["role"],
            "assignedProjects": json.loads(row["assigned_projects"]), "mfaEnabled": bool(row["mfa_secret"]),
            "lastLoginAt": utc(row["last_login"]) if row["last_login"] else "", "expiresAt": utc(row["expires_at"]) if row["expires_at"] else None,
            "disabled": bool(row["disabled"]), "mustChangePassword": bool(row["must_change"])}


def audit(actor, action, target_type, target_name, result="success", details=""):
    with connect() as db:
        db.execute("INSERT INTO audit VALUES (?,?,?,?,?,?,?,?)", (secrets.token_hex(16), time.time(), actor, action, target_type, target_name, result, details[:500]))


def audit_list():
    with connect() as db:
        return [{"id": r["id"], "timestamp": utc(r["timestamp"]), "actor": r["actor"], "action": r["action"], "targetType": r["target_type"], "targetName": r["target_name"], "result": r["result"], "details": r["details"]} for r in db.execute("SELECT * FROM audit ORDER BY timestamp DESC LIMIT 500")]


def verify_password(row, password):
    if not row or len(password) > 1024:
        return False
    try:
        return HASHER.verify(row["password_hash"], password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_hash(password, mfa_enabled=False):
    minimum=8 if mfa_enabled else 12
    if not minimum <= len(password) <= 1024:
        raise ValueError(f"Password must contain at least {minimum} characters")
    return HASHER.hash(password)


def rate_limit(key, limit=6, window=300):
    with connect() as db:
        now = time.time()
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM attempts WHERE timestamp<?", (now-3600,))
        if db.execute("SELECT count(*) FROM attempts WHERE key=? AND timestamp>?", (key, now-window)).fetchone()[0] >= limit:
            return False
        db.execute("INSERT INTO attempts VALUES (?,?)", (key, now))
        return True


def session_json(user, session):
    return {"user": user_json(user), "issuedAt": utc(session["issued_at"]), "expiresAt": utc(session["expires_at"]),
            "simulatedSessionId": session["id"], "csrfToken": session["csrf"]}


def new_session(user_id, db=None, mfa_verified=False):
    if db is None:
        with connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return new_session(user_id, connection, mfa_verified=mfa_verified)
    user = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not active_user(user) or user["mfa_enrollment_required"]:
        raise ValueError("Account requires authentication")
    token, sid, csrf = secrets.token_urlsafe(48), secrets.token_hex(16), secrets.token_urlsafe(32)
    now = time.time()
    db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
    db.execute("INSERT INTO sessions(id,token_hash,user_id,csrf,issued_at,expires_at,mfa_verified) VALUES (?,?,?,?,?,?,?)", (sid, hashlib.sha256(token.encode()).hexdigest(), user_id, csrf, now, now+SESSION_TTL,int(mfa_verified)))
    db.execute("UPDATE users SET last_login=? WHERE id=?", (now, user_id))
    user = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    session = db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
    return token, session_json(user, session)


def resolve(token):
    if not token or len(token)>200:
        return None
    with connect() as db:
        session = db.execute("SELECT * FROM sessions WHERE token_hash=? AND expires_at>?", (hashlib.sha256(token.encode()).hexdigest(), time.time())).fetchone()
        user = db.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone() if session else None
    return (user, session) if active_user(user) and not user["mfa_enrollment_required"] else None


def totp_counter(secret, code, minimum=-1):
    if not secret or not code.isascii() or len(code)!=6 or not code.isdigit():
        return None
    key = base64.b32decode(secret)
    now = int(time.time())//30
    for counter in range(now-1, now+2):
        if counter <= minimum:
            continue
        digest = hmac.digest(key, struct.pack(">Q",counter), "sha1")
        offset = digest[-1]&15
        expected = f"{(int.from_bytes(digest[offset:offset+4],'big')&0x7fffffff)%1000000:06d}"
        if hmac.compare_digest(expected,code):
            return counter
    return None


def verify_totp(user, code):
    counter = totp_counter(user["mfa_secret"], code, user["mfa_counter"])
    if counter is None:
        return False
    with connect() as db:
        return db.execute("UPDATE users SET mfa_counter=? WHERE id=? AND mfa_secret=? AND mfa_counter<?",
                          (counter,user["id"],user["mfa_secret"],counter)).rowcount == 1


def revoke_auth(db, user_id):
    db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    db.execute("DELETE FROM challenges WHERE user_id=?", (user_id,))


def start_mfa(db, user, kind, session_id=None):
    identity = secrets.token_urlsafe(32)
    secret = base64.b32encode(secrets.token_bytes(20)).decode() if kind != "login_verify" else None
    expires_at = time.time() + (600 if secret else 300)
    db.execute("DELETE FROM challenges WHERE expires_at<=? OR (user_id=? AND kind=?)", (time.time(),user["id"],kind))
    db.execute("INSERT INTO challenges(id,user_id,expires_at,kind,secret,session_id) VALUES (?,?,?,?,?,?)",
               (identity,user["id"],expires_at,kind,secret,session_id))
    return identity, secret, expires_at


def complete_mfa(identity, code, session_id=None):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        challenge = db.execute("SELECT * FROM challenges WHERE id=? AND expires_at>? AND attempts<5", (identity,time.time())).fetchone()
        if not challenge or challenge["session_id"] != session_id:
            return None
        user = db.execute("SELECT * FROM users WHERE id=?", (challenge["user_id"],)).fetchone()
        if not active_user(user):
            return None
        kind = challenge["kind"]
        if kind == "session_setup":
            if not session_id or user["mfa_enrollment_required"] or not db.execute(
                "SELECT 1 FROM sessions WHERE id=? AND user_id=? AND expires_at>?", (session_id,user["id"],time.time())
            ).fetchone():
                return None
        elif kind not in ("login_verify","login_setup") or bool(user["mfa_enrollment_required"]) != (kind == "login_setup"):
            return None
        db.execute("UPDATE challenges SET attempts=attempts+1 WHERE id=?", (identity,))
        is_setup = kind != "login_verify"
        secret = challenge["secret"] if is_setup else user["mfa_secret"]
        counter = totp_counter(secret, code, -1 if is_setup else user["mfa_counter"])
        if counter is None:
            return None
        if is_setup:
            db.execute("UPDATE users SET mfa_secret=?,mfa_counter=?,mfa_enrollment_required=0 WHERE id=?", (secret,counter,user["id"]))
            revoke_auth(db,user["id"])
        else:
            db.execute("UPDATE users SET mfa_counter=? WHERE id=?", (counter,user["id"]))
            db.execute("DELETE FROM challenges WHERE id=?", (identity,))
        return new_session(user["id"],db,mfa_verified=True), kind


def create_user(name, email, password, role, projects=(), expires_at=None, must_change=False, mfa_secret=None, mfa_enrollment_required=False):
    if not name.strip() or len(name)>100 or not email or len(email)>254 or "@" not in email:
        raise ValueError("Invalid name or email")
    user_id = secrets.token_hex(16)
    with connect() as db:
        db.execute("INSERT INTO users(id,name,email,role,password_hash,assigned_projects,expires_at,must_change,mfa_secret,mfa_enrollment_required) VALUES (?,?,?,?,?,?,?,?,?,?)", (user_id,name.strip(),email.strip().lower(),role,password_hash(password,bool(mfa_secret) or mfa_enrollment_required),json.dumps(list(projects)),expires_at,int(must_change),mfa_secret,int(mfa_enrollment_required)))
        return user_json(db.execute("SELECT * FROM users WHERE id=?",(user_id,)).fetchone())


def remove_project_assignment(project_name):
    """Remove only the deleted or not-yet-created project's developer assignments."""
    changed=0
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        for row in db.execute("SELECT id,assigned_projects FROM users WHERE role='developer'").fetchall():
            projects=json.loads(row["assigned_projects"])
            if project_name in projects:
                db.execute("UPDATE users SET assigned_projects=? WHERE id=?",
                           (json.dumps([name for name in projects if name!=project_name]),row["id"]))
                changed+=1
    return changed
