"""Phase 13 — Git Repository Integration, Isolated Build & Deployment, Auto-Deploy Webhook, and Rollback coordination."""
import base64
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from . import core, host, project_rollback, retention, db_migration, persistent_storage, platform_config

STATE = Path("/var/lib/gyulab/management")
GIT_ROOT = STATE / "git"
KEYS_DIR = GIT_ROOT / "keys"
REPOS_DIR = GIT_ROOT / "repos"
STAGING_DIR = GIT_ROOT / "staging"
VALIDATION_REMOTES = GIT_ROOT / "validation-remotes"
MASTER_KEY_PATH = GIT_ROOT / "master.key"
KNOWN_HOSTS_PATH = GIT_ROOT / "known_hosts"
ROOT_CA_Candidates = (Path("/etc/gyulab/pki/ca/rootCA.crt"), Path("/opt/gyulab-management/rootCA.crt"))

# Official GitHub SSH Ed25519 host keys (verified on github.com:22 and ssh.github.com:443)
GITHUB_KNOWN_HOSTS = (
    "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl\n"
    "[ssh.github.com]:443 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl\n"
    "github.com ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBEmKSENjQEezOmxkZMy7opKgwFB9nkt5YRrYMjNuG5N87uRgg6CLrbo5wAdT/y6v0mKV0U2w0WZ2YB/++Tpockg=\n"
    "[ssh.github.com]:443 ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBEmKSENjQEezOmxkZMy7opKgwFB9nkt5YRrYMjNuG5N87uRgg6CLrbo5wAdT/y6v0mKV0U2w0WZ2YB/++Tpockg=\n"
)

OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")
SHA_RE = re.compile(r"^[a-f0-9]{7,40}$")
DELIVERY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")

IGNORED_REPO_FILES = {
    "compose.yaml",
    "compose.yml",
    "docker-compose.yaml",
    "docker-compose.yml",
    ".env",
}


def _utc_iso(ts):
    if not ts:
        return None
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat()


def _ensure_secure_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.stat().st_uid != 0:
        raise RuntimeError(f"Unsafe Git management directory: {path}")
    os.chmod(path, 0o700)


def initialize(connection_fn):
    for directory in (STATE, GIT_ROOT, KEYS_DIR, REPOS_DIR, STAGING_DIR):
        _ensure_secure_dir(directory)
    # Clean up any interrupted isolated build workspaces left by an abrupt reboot/crash
    for leftover in STAGING_DIR.iterdir():
        if not leftover.is_symlink() and leftover.is_dir():
            shutil.rmtree(leftover, ignore_errors=True)
        elif leftover.exists() or leftover.is_symlink():
            leftover.unlink(missing_ok=True)
    if not MASTER_KEY_PATH.exists():
        fd, tmp = tempfile.mkstemp(prefix=".master-", dir=GIT_ROOT)
        with os.fdopen(fd, "wb") as f:
            f.write(secrets.token_bytes(32))
            os.fchmod(f.fileno(), 0o600)
            os.fchown(f.fileno(), 0, 0)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, MASTER_KEY_PATH)
    elif MASTER_KEY_PATH.is_symlink() or MASTER_KEY_PATH.stat().st_uid != 0:
        raise RuntimeError("Unsafe Git secret master key")
    else:
        os.chmod(MASTER_KEY_PATH, 0o600)

    fd, tmp = tempfile.mkstemp(prefix=".known-hosts-", dir=GIT_ROOT)
    with os.fdopen(fd, "w") as f:
        f.write(GITHUB_KNOWN_HOSTS)
        os.fchmod(f.fileno(), 0o600)
        os.fchown(f.fileno(), 0, 0)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, KNOWN_HOSTS_PATH)

    with connection_fn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS git_configs(
            project_id TEXT PRIMARY KEY,
            project_name TEXT NOT NULL,
            repo_url TEXT NOT NULL DEFAULT '',
            repo_full_name TEXT NOT NULL DEFAULT '',
            auth_mode TEXT NOT NULL DEFAULT 'public',
            branch TEXT NOT NULL DEFAULT 'main',
            app_path TEXT NOT NULL DEFAULT '.',
            auto_deploy INTEGER NOT NULL DEFAULT 0,
            webhook_secret_enc TEXT NOT NULL DEFAULT '',
            webhook_secret_hint TEXT NOT NULL DEFAULT '',
            current_version TEXT NOT NULL DEFAULT '',
            deployed_commit TEXT NOT NULL DEFAULT '',
            deployed_message TEXT NOT NULL DEFAULT '',
            deployed_branch TEXT NOT NULL DEFAULT '',
            deployed_at REAL,
            last_checked_at REAL,
            last_check_ok INTEGER,
            last_check_error TEXT,
            latest_commit TEXT NOT NULL DEFAULT '',
            latest_message TEXT NOT NULL DEFAULT '',
            latest_author TEXT NOT NULL DEFAULT '',
            latest_committed_at TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS deployments(
            id TEXT PRIMARY KEY,
            job_id TEXT,
            project_id TEXT NOT NULL,
            project_name TEXT NOT NULL,
            version TEXT NOT NULL DEFAULT '',
            commit_sha TEXT NOT NULL DEFAULT '',
            commit_message TEXT NOT NULL DEFAULT '',
            branch TEXT NOT NULL DEFAULT '',
            trigger_kind TEXT NOT NULL DEFAULT 'manual',
            triggered_by TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,
            phase TEXT NOT NULL DEFAULT 'queued',
            started_at REAL NOT NULL,
            finished_at REAL,
            image_digest TEXT NOT NULL DEFAULT '',
            rollback_backup_id TEXT NOT NULL DEFAULT '',
            restored_from_version TEXT NOT NULL DEFAULT '',
            logs TEXT NOT NULL DEFAULT '[]',
            error_summary TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_deployments_project_started ON deployments(project_id, started_at DESC);
        CREATE TABLE IF NOT EXISTS webhook_deliveries(
            delivery_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            received_at REAL NOT NULL
        );
        UPDATE deployments
           SET status='failed',
               phase='interrupted',
               error_summary='Management worker restarted during deployment; previous running service preserved',
               finished_at=strftime('%s','now')
         WHERE status='building';
        """)


def _master_key():
    if MASTER_KEY_PATH.is_symlink() or not MASTER_KEY_PATH.is_file() or MASTER_KEY_PATH.stat().st_uid != 0:
        raise core.CoreError("Secret store unavailable", 503)
    raw = MASTER_KEY_PATH.read_bytes()
    if len(raw) != 32:
        raise core.CoreError("Invalid secret store key", 503)
    return raw


def _keystream(enc_key, nonce, length):
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext):
    master = _master_key()
    enc_key = hmac.new(master, b"gyulab-git-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"gyulab-git-mac-v1", hashlib.sha256).digest()
    nonce = secrets.token_bytes(16)
    raw = plaintext.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(raw))
    ciphertext = bytes(a ^ b for a, b in zip(raw, stream))
    tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + ciphertext).decode("ascii")


def decrypt_secret(token):
    if not token:
        return ""
    master = _master_key()
    enc_key = hmac.new(master, b"gyulab-git-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"gyulab-git-mac-v1", hashlib.sha256).digest()
    try:
        blob = base64.urlsafe_b64decode(token.encode("ascii"))
    except (ValueError, TypeError):
        raise core.CoreError("Stored webhook secret could not be decoded", 503) from None
    if len(blob) < 49:
        raise core.CoreError("Stored webhook secret is invalid", 503)
    nonce, tag, ciphertext = blob[:16], blob[16:48], blob[48:]
    expected = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise core.CoreError("Stored webhook secret integrity check failed", 503)
    stream = _keystream(enc_key, nonce, len(ciphertext))
    return bytes(a ^ b for a, b in zip(ciphertext, stream)).decode("utf-8")


def parse_github_url(raw_url):
    if not isinstance(raw_url, str):
        raise core.CoreError("Enter a valid GitHub repository URL", 422)
    value = raw_url.strip()
    if not value or len(value) > 300 or any(ch.isspace() for ch in value) or value.startswith("-"):
        raise core.CoreError("Enter a valid GitHub repository URL", 422)
    match = (
        re.fullmatch(r"https://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?", value)
        or re.fullmatch(r"git@github\.com:([^/]+)/([^/]+?)(?:\.git)?", value)
        or re.fullmatch(r"ssh://git@github\.com(?::(?:22|443))?/([^/]+)/([^/]+?)(?:\.git)?/?", value)
    )
    if not match:
        raise core.CoreError("Only GitHub repositories (https://github.com/owner/repo or git@github.com:owner/repo.git) are supported", 422)
    owner, repo = match.group(1), match.group(2)
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not OWNER_RE.fullmatch(owner) or not REPO_RE.fullmatch(repo) or repo in (".", ".."):
        raise core.CoreError("Invalid GitHub repository owner or name", 422)
    full_name = f"{owner}/{repo}"
    return f"https://github.com/{full_name}", full_name, owner, repo


def validate_branch(branch):
    if not isinstance(branch, str):
        raise core.CoreError("Invalid branch name", 422)
    b = branch.strip()
    if (
        not b
        or not BRANCH_RE.fullmatch(b)
        or b.startswith(("-", "/", "."))
        or b.endswith(("/", ".", ".lock"))
        or ".." in b
        or "//" in b
        or "@{" in b
    ):
        raise core.CoreError("Invalid Git branch name", 422)
    return b


def validate_app_path(app_path):
    if app_path is None or app_path == "":
        return "."
    if not isinstance(app_path, str) or len(app_path) > 160:
        raise core.CoreError("Invalid application subdirectory", 422)
    cleaned = app_path.strip().strip("/")
    if not cleaned or cleaned == ".":
        return "."
    parts = cleaned.split("/")
    if any(not p or p in (".", "..") or p.startswith("-") or not re.fullmatch(r"[A-Za-z0-9._-]+", p) for p in parts):
        raise core.CoreError("Application path must be a safe relative subdirectory", 422)
    return "/".join(parts)


def _key_paths(project_id):
    pid = str(project_id)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", pid):
        raise core.CoreError("Invalid project identifier", 422)
    return KEYS_DIR / pid, KEYS_DIR / f"{pid}.pub"


def _repo_cache_path(project_id):
    pid = str(project_id)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", pid):
        raise core.CoreError("Invalid project identifier", 422)
    return REPOS_DIR / f"{pid}.git"


def deploy_key_info(project_id):
    priv, pub = _key_paths(project_id)
    if not priv.is_file() or priv.is_symlink() or not pub.is_file() or pub.is_symlink():
        return {"hasDeployKey": False, "deployPublicKey": None, "deployKeyFingerprint": None}
    public_key = pub.read_text().strip()
    fp = core.command(["ssh-keygen", "-lf", str(pub)], required=False)
    fingerprint = fp.stdout.strip().split()[1] if fp.returncode == 0 and len(fp.stdout.strip().split()) >= 2 else ""
    return {
        "hasDeployKey": True,
        "deployPublicKey": public_key,
        "deployKeyFingerprint": fingerprint,
    }


def generate_deploy_key(project):
    _ensure_secure_dir(KEYS_DIR)
    priv, pub = _key_paths(project["id"])
    name = core.valid_project(project["name"])
    tmp_base = Path(tempfile.mktemp(prefix=f".key-{project['id']}-", dir=KEYS_DIR))
    tmp_pub = Path(str(tmp_base) + ".pub")
    try:
        core.command(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"gyulab-{name}", "-f", str(tmp_base)])
        os.chown(tmp_base, 0, 0)
        os.chmod(tmp_base, 0o600)
        os.chown(tmp_pub, 0, 0)
        os.chmod(tmp_pub, 0o600)
        os.replace(tmp_base, priv)
        os.replace(tmp_pub, pub)
    finally:
        tmp_base.unlink(missing_ok=True)
        tmp_pub.unlink(missing_ok=True)
    return deploy_key_info(project["id"])


def delete_deploy_key(db, project):
    cfg = _config_row(db, project["id"])
    if cfg and cfg["repo_url"] and cfg["auth_mode"] == "ssh":
        raise core.CoreError("Switch repository authentication to Public or disconnect before deleting the active SSH deploy key", 409)
    priv, pub = _key_paths(project["id"])
    priv.unlink(missing_ok=True)
    pub.unlink(missing_ok=True)
    return {"hasDeployKey": False, "deployPublicKey": None, "deployKeyFingerprint": None}


def _git_transport(project_id, full_name, auth_mode):
    # Support root-only validation fixture remote ONLY if root created it under /var/lib/gyulab/management/git/validation-remotes
    fixture = VALIDATION_REMOTES / f"{full_name}.git"
    if VALIDATION_REMOTES.is_dir() and not VALIDATION_REMOTES.is_symlink() and VALIDATION_REMOTES.stat().st_uid == 0:
        if fixture.is_dir() and not fixture.is_symlink() and fixture.stat().st_uid == 0:
            if auth_mode == "ssh":
                priv, _ = _key_paths(project_id)
                if not priv.is_file():
                    raise core.CoreError("Generate an SSH Deploy Key before using Private SSH mode", 409)
            return str(fixture), {
                "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                "HOME": "/root",
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_CONFIG_NOSYSTEM": "1",
            }

    env = {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": "/root",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "LC_ALL": "C.UTF-8",
    }
    if auth_mode == "ssh":
        priv, _ = _key_paths(project_id)
        if not priv.is_file() or priv.is_symlink() or priv.stat().st_uid != 0:
            raise core.CoreError("SSH Deploy Key is missing; generate a Deploy Key first", 409)
        env["GIT_SSH_COMMAND"] = (
            f"ssh -i {priv} -o IdentitiesOnly=yes -o BatchMode=yes "
            f"-o StrictHostKeyChecking=yes -o UserKnownHostsFile={KNOWN_HOSTS_PATH} "
            f"-o ConnectTimeout=12 -o ServerAliveInterval=10"
        )
        return f"git@github.com:{full_name}.git", env
    return f"https://github.com/{full_name}.git", env


def _run_git(args, env, cwd=None, timeout=45):
    cmd = ["git", "-c", "credential.helper=", "-c", "protocol.file.allow=always" if str(VALIDATION_REMOTES) in " ".join(str(a) for a in args) else "protocol.file.allow=never", *args]
    try:
        res = subprocess.run(
            [str(a) for a in cmd],
            cwd=str(cwd) if cwd else None,
            env=env,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise core.CoreError("Git remote operation timed out; verify network and repository access", 504) from None
    return res


def _friendly_git_error(stderr, auth_mode):
    clean = core.redact((stderr or "").strip())
    lower = clean.lower()
    if "permission denied (publickey)" in lower or "could not read from remote repository" in lower:
        if auth_mode == "ssh":
            return "Repository access denied. Add the project's SSH Deploy Public Key to GitHub → Settings → Deploy keys."
        return "Repository is private or unreachable. Switch to Private (SSH Deploy Key) or check the repository URL."
    if "repository not found" in lower or "authentication failed" in lower or "terminal prompts disabled" in lower:
        if auth_mode == "public":
            return "Repository not found or requires authentication. If this is a private repository, use Private (SSH Deploy Key)."
        return "Repository not found on GitHub or Deploy Key is not authorized."
    line = next((ln.strip() for ln in clean.splitlines() if ln.strip()), "Git remote verification failed")
    return line[:240]


def _ls_remote(project_id, full_name, auth_mode):
    remote_url, env = _git_transport(project_id, full_name, auth_mode)
    res = _run_git(["ls-remote", "--heads", "--symref", remote_url], env=env, timeout=25)
    if res.returncode != 0:
        raise core.CoreError(_friendly_git_error(res.stderr or res.stdout, auth_mode), 409)
    default_branch = ""
    branches = []
    for line in res.stdout.splitlines():
        if line.startswith("ref: refs/heads/") and "\tHEAD" in line:
            default_branch = line.split("\t")[0].removeprefix("ref: refs/heads/").strip()
            continue
        parts = line.split("\t")
        if len(parts) == 2 and parts[1].startswith("refs/heads/"):
            sha = parts[0].strip()
            bname = parts[1].removeprefix("refs/heads/").strip()
            if re.fullmatch(r"[a-f0-9]{40}", sha) and bname:
                branches.append({"name": bname, "commitSha": sha, "shortSha": sha[:7]})
    branches.sort(key=lambda item: (item["name"] != default_branch, item["name"] not in ("main", "master"), item["name"]))
    if not default_branch and branches:
        default_branch = branches[0]["name"]
    return default_branch, branches


def _ensure_bare_repo(project_id):
    _ensure_secure_dir(REPOS_DIR)
    repo_dir = _repo_cache_path(project_id)
    if not (repo_dir / "HEAD").is_file():
        if repo_dir.exists():
            shutil.rmtree(repo_dir, ignore_errors=True)
        repo_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        subprocess.run(["git", "init", "--bare", "--quiet", str(repo_dir)], check=True)
        os.chmod(repo_dir, 0o700)
    return repo_dir


def _fetch_branch_commits(project_id, full_name, auth_mode, branch, limit=20):
    branch = validate_branch(branch)
    repo_dir = _ensure_bare_repo(project_id)
    remote_url, env = _git_transport(project_id, full_name, auth_mode)
    refspec = f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
    res = _run_git(
        ["fetch", "--prune", "--no-tags", "--filter=blob:none", f"--depth={max(limit + 5, 30)}", remote_url, refspec],
        env=env,
        cwd=repo_dir,
        timeout=45,
    )
    if res.returncode != 0:
        raise core.CoreError(_friendly_git_error(res.stderr or res.stdout, auth_mode), 409)
    log = _run_git(
        ["log", f"-n{int(limit)}", "--format=%H%x1f%h%x1f%s%x1f%an%x1f%cI", f"refs/remotes/origin/{branch}"],
        env=env,
        cwd=repo_dir,
        timeout=15,
    )
    if log.returncode != 0:
        return []
    commits = []
    for line in log.stdout.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 5:
            sha, short_sha, subject, author, committed_at = parts
            commits.append({
                "sha": sha.strip(),
                "shortSha": short_sha.strip(),
                "message": subject.strip()[:240],
                "author": author.strip()[:120],
                "committedAt": core.iso(committed_at.strip()),
            })
    return commits


def _config_row(db, project_id):
    row = db.execute("SELECT * FROM git_configs WHERE project_id=?", (str(project_id),)).fetchone()
    return dict(row) if row else None


def ensure_config_from_metadata(db, project, meta=None):
    existing = _config_row(db, project["id"])
    if existing:
        return existing
    meta = meta or {}
    raw_url = (meta.get("repoUrl") or "").strip()
    branch = (meta.get("gitBranch") or "main").strip() or "main"
    canonical, full_name = "", ""
    if raw_url:
        try:
            canonical, full_name, _, _ = parse_github_url(raw_url)
        except core.CoreError:
            canonical, full_name = "", ""
    try:
        branch = validate_branch(branch)
    except core.CoreError:
        branch = "main"
    if not canonical:
        return None
    now = time.time()
    db.execute(
        """INSERT OR IGNORE INTO git_configs(project_id, project_name, repo_url, repo_full_name, auth_mode, branch, app_path, updated_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (str(project["id"]), project["name"], canonical, full_name, "public", branch, ".", now),
    )
    return _config_row(db, project["id"])


def root_ca_pem():
    for candidate_path in ROOT_CA_Candidates:
        if candidate_path.is_file() and not candidate_path.is_symlink():
            try:
                return candidate_path.read_text().strip()
            except OSError:
                continue
    return ""


def workflow_yaml(project, cfg):
    name = project["name"]
    branch = (cfg or {}).get("branch") or "main"
    ts_ip = ""
    try:
        ts_ip = host.server().get("tailscaleIp") or ""
    except Exception:
        ts_ip = ""
    resolve_flag = f' \\\n            --resolve "{platform_config.ADMIN_HOST}:443:{ts_ip}"' if re.fullmatch(r"[0-9.]{7,15}", ts_ip) else ""
    return f"""name: Deploy to GyuLab ({name})

on:
  push:
    branches:
      - "{branch}"
  workflow_dispatch:

concurrency:
  group: gyulab-deploy-{name}
  cancel-in-progress: false

jobs:
  deploy:
    name: Trigger GyuLab Deployment
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - name: Connect to Tailscale Private Mesh
        uses: tailscale/github-action@v3
        with:
          oauth-client-id: ${{{{ secrets.TS_OAUTH_CLIENT_ID }}}}
          oauth-secret: ${{{{ secrets.TS_OAUTH_SECRET }}}}
          tags: tag:ci

      - name: Send Signed Deployment Request to GyuLab
        env:
          GYULAB_WEBHOOK_SECRET: ${{{{ secrets.GYULAB_WEBHOOK_SECRET }}}}
          GYULAB_ROOT_CA: ${{{{ secrets.GYULAB_ROOT_CA }}}}
        run: |
          set -euo pipefail
          if [[ -z "${{GYULAB_WEBHOOK_SECRET}}" || -z "${{GYULAB_ROOT_CA}}" ]]; then
            echo "Missing GYULAB_WEBHOOK_SECRET or GYULAB_ROOT_CA repository secret" >&2
            exit 1
          fi
          CA_FILE="$(mktemp)"
          trap 'rm -f "${{CA_FILE}}"' EXIT
          chmod 600 "${{CA_FILE}}"
          printf '%s\\n' "${{GYULAB_ROOT_CA}}" > "${{CA_FILE}}"

          TIMESTAMP="$(date +%s)"
          DELIVERY="${{GITHUB_RUN_ID}}-${{GITHUB_RUN_ATTEMPT}}-${{RANDOM}}"
          BODY="$(jq -nc \\
            --arg ref "${{GITHUB_REF}}" \\
            --arg branch "${{GITHUB_REF_NAME}}" \\
            --arg sha "${{GITHUB_SHA}}" \\
            --arg actor "${{GITHUB_ACTOR}}" \\
            --arg repo "${{GITHUB_REPOSITORY}}" \\
            --arg runId "${{GITHUB_RUN_ID}}" \\
            '{{ref:$ref, branch:$branch, commitSha:$sha, actor:$actor, repository:$repo, workflowRunId:$runId}}')"

          SIGNATURE="sha256=$(printf '%s.%s.%s' "${{TIMESTAMP}}" "${{DELIVERY}}" "${{BODY}}" \\
            | openssl dgst -sha256 -hmac "${{GYULAB_WEBHOOK_SECRET}}" -r | awk '{{print $1}}')"

          curl --fail-with-body -sS --max-time 30 \\
            --cacert "${{CA_FILE}}"{resolve_flag} \\
            -X POST "{platform_config.ADMIN_ORIGIN}/api/v1/hooks/github/deploy" \\
            -H "Content-Type: application/json" \\
            -H "X-GyuLab-Project: {name}" \\
            -H "X-GyuLab-Timestamp: ${{TIMESTAMP}}" \\
            -H "X-GyuLab-Delivery: ${{DELIVERY}}" \\
            -H "X-GyuLab-Signature-256: ${{SIGNATURE}}" \\
            --data-binary "${{BODY}}"
"""


def rollback_targets(db, project):
    valid = project_rollback.candidates(project, include_rolled_back=True, verify_docker=True, exclude_current=True)
    results = []
    for item in valid[:2]:
        rel = item["release"] or {}
        sha = str(rel.get("commitSha") or "")
        results.append({
            "backupId": item["backupId"],
            "deploymentId": str(rel.get("deploymentId") or ""),
            "version": str(rel.get("version") or "v0"),
            "commitSha": sha[:7] if sha else "initial",
            "fullCommitSha": sha,
            "commitMessage": str(rel.get("commitMessage") or "Initial provisioned application image"),
            "branch": str(rel.get("branch") or ""),
            "imageDigest": item["imageId"][:19],
            "createdAt": core.iso(rel.get("deployedAt")) or _utc_iso(item["createdAt"]),
        })
    return results


def overview(db, actor, project, meta=None):
    cfg = ensure_config_from_metadata(db, project, meta)
    is_admin = actor["role"] == "admin"
    key_info = deploy_key_info(project["id"]) if is_admin else {"hasDeployKey": False, "deployPublicKey": None, "deployKeyFingerprint": None}
    connected = bool(cfg and cfg["repo_url"])
    if not connected:
        conn_status = "disconnected"
    elif cfg["last_check_ok"] == 1:
        conn_status = "connected"
    elif cfg["last_check_ok"] == 0:
        conn_status = "error"
    else:
        conn_status = "untested"

    deployed_commit = None
    if cfg and cfg["deployed_commit"]:
        deployed_commit = {
            "sha": cfg["deployed_commit"],
            "shortSha": cfg["deployed_commit"][:7],
            "message": cfg["deployed_message"] or "Git deployment",
            "branch": cfg["deployed_branch"] or cfg["branch"],
            "deployedAt": _utc_iso(cfg["deployed_at"]),
        }

    latest_commit = None
    if cfg and cfg["latest_commit"]:
        latest_commit = {
            "sha": cfg["latest_commit"],
            "shortSha": cfg["latest_commit"][:7],
            "message": cfg["latest_message"] or "",
            "author": cfg["latest_author"] or "",
            "committedAt": cfg["latest_committed_at"] or None,
            "branch": cfg["branch"],
        }

    update_available = bool(
        connected
        and latest_commit
        and (not deployed_commit or deployed_commit["sha"] != latest_commit["sha"])
    )
    compare_url = None
    if connected and deployed_commit and latest_commit and deployed_commit["sha"] != latest_commit["sha"]:
        compare_url = f"{cfg['repo_url']}/compare/{deployed_commit['sha'][:12]}...{latest_commit['sha'][:12]}"

    active_row = db.execute(
        "SELECT * FROM deployments WHERE project_id=? AND status='building' ORDER BY started_at DESC LIMIT 1",
        (str(project["id"]),),
    ).fetchone()
    active_dep = _deployment_dict(dict(active_row), set(), "") if active_row else None

    ts_ip = ""
    if is_admin:
        try:
            ts_ip = host.server().get("tailscaleIp") or ""
        except Exception:
            ts_ip = ""

    return {
        "projectId": str(project["id"]),
        "projectName": project["name"],
        "connected": connected,
        "repoUrl": cfg["repo_url"] if connected else "",
        "repoFullName": cfg["repo_full_name"] if connected else "",
        "authMode": cfg["auth_mode"] if cfg else "public",
        "branch": cfg["branch"] if cfg else "main",
        "appPath": cfg["app_path"] if cfg else ".",
        "connectionStatus": conn_status,
        "lastCheckedAt": _utc_iso(cfg["last_checked_at"]) if cfg else None,
        "lastCheckError": cfg["last_check_error"] if (cfg and cfg["last_check_error"]) else None,
        "hasDeployKey": key_info["hasDeployKey"],
        "deployPublicKey": key_info["deployPublicKey"] if is_admin else None,
        "deployKeyFingerprint": key_info["deployKeyFingerprint"] if is_admin else None,
        "autoDeploy": bool(cfg and cfg["auto_deploy"]),
        "hasWebhookSecret": bool(cfg and cfg["webhook_secret_enc"]),
        "webhookSecretMasked": cfg["webhook_secret_hint"] if (is_admin and cfg and cfg["webhook_secret_enc"]) else "",
        "webhookUrl": f"{platform_config.ADMIN_ORIGIN}/api/v1/hooks/github/deploy",
        "tailscaleIp": ts_ip,
        "workflowYaml": workflow_yaml(project, cfg) if is_admin else "",
        "rootCaCert": root_ca_pem() if is_admin else "",
        "currentVersion": (cfg["current_version"] if cfg and cfg["current_version"] else "v0"),
        "deployedCommit": deployed_commit,
        "latestCommit": latest_commit,
        "updateAvailable": update_available,
        "compareUrl": compare_url,
        "activeDeployment": active_dep,
        "rollbackTargets": rollback_targets(db, project),
    }


def save_config(db, actor, project, params):
    if not isinstance(params, dict) or set(params) - {"repoUrl", "authMode", "branch", "appPath", "verify"}:
        raise core.CoreError("Unexpected Git configuration fields", 422)
    canonical, full_name, _, _ = parse_github_url(params.get("repoUrl", ""))
    auth_mode = params.get("authMode", "public")
    if auth_mode not in ("public", "ssh"):
        raise core.CoreError("Select public or ssh repository authentication", 422)
    raw_branch = (params.get("branch") or "").strip()
    branch = validate_branch(raw_branch) if raw_branch else "main"
    app_path = validate_app_path(params.get("appPath", "."))
    verify = params.get("verify", True)
    if not isinstance(verify, bool):
        raise core.CoreError("Invalid verify option", 422)

    if auth_mode == "ssh" and not deploy_key_info(project["id"])["hasDeployKey"]:
        generate_deploy_key(project)

    existing = _config_row(db, project["id"])
    repo_changed = bool(existing and existing["repo_full_name"] and existing["repo_full_name"].lower() != full_name.lower())
    if repo_changed:
        shutil.rmtree(_repo_cache_path(project["id"]), ignore_errors=True)

    now = time.time()
    check_ok = None
    check_err = None
    latest_sha = existing["latest_commit"] if (existing and not repo_changed) else ""
    latest_msg = existing["latest_message"] if (existing and not repo_changed) else ""
    latest_author = existing["latest_author"] if (existing and not repo_changed) else ""
    latest_time = existing["latest_committed_at"] if (existing and not repo_changed) else ""
    checked_at = existing["last_checked_at"] if (existing and not repo_changed) else None

    if verify:
        checked_at = now
        default_branch, branches = _ls_remote(project["id"], full_name, auth_mode)
        if not raw_branch and default_branch:
            branch = validate_branch(default_branch)
        branch_names = {b["name"] for b in branches}
        if branches and branch not in branch_names:
            if not raw_branch and default_branch in branch_names:
                branch = default_branch
            else:
                raise core.CoreError(f"Branch '{branch}' was not found on remote repository ({', '.join(sorted(branch_names)[:6])})", 409)
        check_ok = 1
        check_err = None
        commits = _fetch_branch_commits(project["id"], full_name, auth_mode, branch, limit=10)
        if commits:
            latest_sha = commits[0]["sha"]
            latest_msg = commits[0]["message"]
            latest_author = commits[0]["author"]
            latest_time = commits[0]["committedAt"]
        else:
            latest_sha = latest_msg = latest_author = latest_time = ""

    db.execute(
        """INSERT INTO git_configs(
               project_id, project_name, repo_url, repo_full_name, auth_mode, branch, app_path,
               auto_deploy, webhook_secret_enc, webhook_secret_hint, current_version,
               deployed_commit, deployed_message, deployed_branch, deployed_at,
               last_checked_at, last_check_ok, last_check_error,
               latest_commit, latest_message, latest_author, latest_committed_at, updated_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(project_id) DO UPDATE SET
               project_name=excluded.project_name,
               repo_url=excluded.repo_url,
               repo_full_name=excluded.repo_full_name,
               auth_mode=excluded.auth_mode,
               branch=excluded.branch,
               app_path=excluded.app_path,
               last_checked_at=excluded.last_checked_at,
               last_check_ok=excluded.last_check_ok,
               last_check_error=excluded.last_check_error,
               latest_commit=excluded.latest_commit,
               latest_message=excluded.latest_message,
               latest_author=excluded.latest_author,
               latest_committed_at=excluded.latest_committed_at,
               updated_at=excluded.updated_at
        """,
        (
            str(project["id"]),
            project["name"],
            canonical,
            full_name,
            auth_mode,
            branch,
            app_path,
            existing["auto_deploy"] if existing else 0,
            existing["webhook_secret_enc"] if existing else "",
            existing["webhook_secret_hint"] if existing else "",
            existing["current_version"] if existing else "",
            existing["deployed_commit"] if existing else "",
            existing["deployed_message"] if existing else "",
            existing["deployed_branch"] if existing else "",
            existing["deployed_at"] if existing else None,
            checked_at,
            check_ok,
            check_err,
            latest_sha,
            latest_msg,
            latest_author,
            latest_time,
            now,
        ),
    )
    _sync_project_metadata(db, project["id"], canonical, branch)
    return overview(db, actor, project)


def _sync_project_metadata(db, project_id, repo_url, branch):
    row = db.execute("SELECT data FROM project_metadata WHERE project_id=?", (str(project_id),)).fetchone()
    data = json.loads(row["data"]) if row else {}
    if repo_url:
        data["repoUrl"] = repo_url
        data["gitBranch"] = branch
    else:
        data.pop("repoUrl", None)
        data.pop("gitBranch", None)
    db.execute("INSERT OR REPLACE INTO project_metadata(project_id, data) VALUES (?,?)", (str(project_id), json.dumps(data)))


def disconnect_config(db, actor, project):
    existing = _config_row(db, project["id"])
    now = time.time()
    if existing:
        db.execute(
            """UPDATE git_configs
                  SET repo_url='', repo_full_name='', auto_deploy=0,
                      webhook_secret_enc='', webhook_secret_hint='',
                      last_checked_at=?, last_check_ok=NULL, last_check_error=NULL,
                      latest_commit='', latest_message='', latest_author='', latest_committed_at='',
                      updated_at=?
                WHERE project_id=?""",
            (now, now, str(project["id"])),
        )
    shutil.rmtree(_repo_cache_path(project["id"]), ignore_errors=True)
    _sync_project_metadata(db, project["id"], "", "")
    return overview(db, actor, project)


def cleanup_project(db, project_id):
    priv, pub = _key_paths(project_id)
    priv.unlink(missing_ok=True)
    pub.unlink(missing_ok=True)
    shutil.rmtree(_repo_cache_path(project_id), ignore_errors=True)
    db.execute("DELETE FROM git_configs WHERE project_id=?", (str(project_id),))
    db.execute("DELETE FROM webhook_deliveries WHERE project_id=?", (str(project_id),))


def test_connection(db, actor, project, params=None):
    params = params or {}
    if set(params) - {"repoUrl", "authMode", "branch"}:
        raise core.CoreError("Unexpected connection test fields", 422)
    cfg = _config_row(db, project["id"])
    raw_url = params.get("repoUrl") or (cfg["repo_url"] if cfg else "")
    if not raw_url:
        raise core.CoreError("Configure a GitHub repository URL first", 409)
    canonical, full_name, _, _ = parse_github_url(raw_url)
    auth_mode = params.get("authMode") or (cfg["auth_mode"] if cfg else "public")
    if auth_mode not in ("public", "ssh"):
        raise core.CoreError("Invalid repository authentication mode", 422)
    now = time.time()
    try:
        default_branch, branches = _ls_remote(project["id"], full_name, auth_mode)
    except core.CoreError as exc:
        if cfg and cfg["repo_full_name"].lower() == full_name.lower():
            db.execute(
                "UPDATE git_configs SET last_checked_at=?, last_check_ok=0, last_check_error=?, updated_at=? WHERE project_id=?",
                (now, str(exc), now, str(project["id"])),
            )
        raise

    target_branch = params.get("branch") or (cfg["branch"] if cfg else "") or default_branch or "main"
    target_branch = validate_branch(target_branch)
    if branches and target_branch not in {b["name"] for b in branches} and default_branch:
        target_branch = default_branch

    commits = _fetch_branch_commits(project["id"], full_name, auth_mode, target_branch, limit=10) if branches else []
    if cfg and cfg["repo_full_name"].lower() == full_name.lower():
        latest = commits[0] if commits else {}
        db.execute(
            """UPDATE git_configs
                  SET last_checked_at=?, last_check_ok=1, last_check_error=NULL,
                      branch=?, latest_commit=?, latest_message=?, latest_author=?, latest_committed_at=?, updated_at=?
                WHERE project_id=?""",
            (
                now,
                target_branch,
                latest.get("sha", ""),
                latest.get("message", ""),
                latest.get("author", ""),
                latest.get("committedAt", ""),
                now,
                str(project["id"]),
            ),
        )
    return {
        "ok": True,
        "repoUrl": canonical,
        "defaultBranch": default_branch,
        "branches": branches,
        "git": overview(db, actor, project),
    }


def list_branches(db, actor, project):
    cfg = _config_row(db, project["id"])
    if not cfg or not cfg["repo_url"]:
        return {"defaultBranch": "", "currentBranch": "main", "branches": []}
    default_branch, branches = _ls_remote(project["id"], cfg["repo_full_name"], cfg["auth_mode"])
    now = time.time()
    db.execute(
        "UPDATE git_configs SET last_checked_at=?, last_check_ok=1, last_check_error=NULL, updated_at=? WHERE project_id=?",
        (now, now, str(project["id"])),
    )
    for item in branches:
        item["isDefault"] = item["name"] == default_branch
        item["isSelected"] = item["name"] == cfg["branch"]
    return {"defaultBranch": default_branch, "currentBranch": cfg["branch"], "branches": branches}


def list_commits(db, actor, project, branch=None, limit=20):
    cfg = _config_row(db, project["id"])
    if not cfg or not cfg["repo_url"]:
        return {"branch": "main", "commits": []}
    selected_branch = validate_branch(branch) if branch else cfg["branch"]
    try:
        limit_num = int(limit)
    except (TypeError, ValueError):
        limit_num = 20
    limit_num = max(1, min(limit_num, 50))
    commits = _fetch_branch_commits(project["id"], cfg["repo_full_name"], cfg["auth_mode"], selected_branch, limit=limit_num)
    if selected_branch == cfg["branch"] and commits:
        top = commits[0]
        db.execute(
            """UPDATE git_configs
                  SET latest_commit=?, latest_message=?, latest_author=?, latest_committed_at=?,
                      last_checked_at=?, last_check_ok=1, last_check_error=NULL, updated_at=?
                WHERE project_id=?""",
            (top["sha"], top["message"], top["author"], top["committedAt"], time.time(), time.time(), str(project["id"])),
        )
    deployed_sha = cfg["deployed_commit"] or ""
    for item in commits:
        item["isDeployed"] = bool(deployed_sha and item["sha"] == deployed_sha)
    return {"branch": selected_branch, "commits": commits}


def _generate_raw_webhook_secret():
    raw = "whsec_" + secrets.token_hex(24)
    hint = f"whsec_••••••••{raw[-6:]}"
    return raw, encrypt_secret(raw), hint


def rotate_webhook_secret(db, actor, project):
    cfg = _config_row(db, project["id"])
    if not cfg or not cfg["repo_url"]:
        raise core.CoreError("Connect a GitHub repository before generating a webhook secret", 409)
    raw, enc, hint = _generate_raw_webhook_secret()
    db.execute(
        "UPDATE git_configs SET webhook_secret_enc=?, webhook_secret_hint=?, updated_at=? WHERE project_id=?",
        (enc, hint, time.time(), str(project["id"])),
    )
    return {"webhookSecret": raw, "git": overview(db, actor, project)}


def set_auto_deploy(db, actor, project, enabled):
    if not isinstance(enabled, bool):
        raise core.CoreError("Expected boolean enabled state", 422)
    cfg = _config_row(db, project["id"])
    if not cfg or not cfg["repo_url"]:
        raise core.CoreError("Connect a GitHub repository before enabling Auto Deploy", 409)
    generated_secret = None
    enc = cfg["webhook_secret_enc"]
    hint = cfg["webhook_secret_hint"]
    if enabled and not enc:
        generated_secret, enc, hint = _generate_raw_webhook_secret()
    db.execute(
        "UPDATE git_configs SET auto_deploy=?, webhook_secret_enc=?, webhook_secret_hint=?, updated_at=? WHERE project_id=?",
        (1 if enabled else 0, enc, hint, time.time(), str(project["id"])),
    )
    res = {"git": overview(db, actor, project)}
    if generated_secret:
        res["webhookSecret"] = generated_secret
    return res


def prepare_deployment_record(db, project, branch, commit_sha, trigger_kind, actor_label, job_id=None):
    busy = db.execute(
        "SELECT id FROM deployments WHERE project_id=? AND status='building' LIMIT 1",
        (str(project["id"]),),
    ).fetchone()
    if busy:
        raise core.CoreError("A deployment is already in progress for this project", 409)
    cfg = _config_row(db, project["id"])
    if not cfg or not cfg["repo_url"]:
        raise core.CoreError("Connect a GitHub repository to this project before deploying", 409)
    selected_branch = validate_branch(branch) if branch else cfg["branch"]
    if commit_sha:
        commit_sha = str(commit_sha).strip().lower()
        if not SHA_RE.fullmatch(commit_sha):
            raise core.CoreError("Invalid Git commit SHA", 422)
    dep_id = secrets.token_hex(16)
    now = time.time()
    initial_log = [f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] Queued {trigger_kind} deployment for {project['name']} ({selected_branch})"]
    db.execute(
        """INSERT INTO deployments(
               id, job_id, project_id, project_name, version, commit_sha, commit_message,
               branch, trigger_kind, triggered_by, status, phase, started_at, logs
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            dep_id,
            job_id or "",
            str(project["id"]),
            project["name"],
            "",
            commit_sha or "",
            "Queued for deployment",
            selected_branch,
            trigger_kind,
            actor_label,
            "building",
            "queued",
            now,
            json.dumps(initial_log),
        ),
    )
    return dep_id, selected_branch


def _append_log(connection_fn, dep_id, message, passwords=(), phase=None):
    stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
    redacted = core.redact(str(message), passwords)
    new_lines = [f"[{stamp}] {ln[:1000]}" for ln in redacted.splitlines() if ln.strip()]
    if not new_lines and not phase:
        return
    with connection_fn() as db:
        row = db.execute("SELECT logs FROM deployments WHERE id=?", (dep_id,)).fetchone()
        if not row:
            return
        lines = json.loads(row["logs"] or "[]")
        lines.extend(new_lines)
        if len(lines) > 400:
            lines = lines[:40] + ["[... intermediate build lines truncated ...]"] + lines[-350:]
        if phase:
            db.execute("UPDATE deployments SET logs=?, phase=? WHERE id=?", (json.dumps(lines), phase, dep_id))
        else:
            db.execute("UPDATE deployments SET logs=? WHERE id=?", (json.dumps(lines), dep_id))


def _next_version(db, project_id):
    rows = db.execute(
        "SELECT version FROM deployments WHERE project_id=? AND status IN ('succeeded','rolled_back') AND version LIKE 'v%'",
        (str(project_id),),
    ).fetchall()
    highest = 0
    for r in rows:
        m = re.fullmatch(r"v([0-9]+)", r["version"] or "")
        if m:
            highest = max(highest, int(m.group(1)))
    return f"v{highest + 1}"


def _extract_git_archive_to_staging(repo_dir, env, commit_sha, app_path, project_dir, log_fn):
    _ensure_secure_dir(STAGING_DIR)
    stage = Path(tempfile.mkdtemp(prefix=".build-", dir=STAGING_DIR))
    os.chown(stage, 0, 0)
    os.chmod(stage, 0o700)
    treeish = commit_sha if app_path == "." else f"{commit_sha}:{app_path}"
    archive_file = stage.parent / f".archive-{stage.name}.tar"
    try:
        res = _run_git(["archive", "--format=tar", "-o", str(archive_file), treeish], env=env, cwd=repo_dir, timeout=45)
        if res.returncode != 0:
            if app_path != ".":
                raise core.CoreError(f"Application subdirectory '{app_path}' was not found in commit {commit_sha[:7]}", 409)
            raise core.CoreError("Failed to export repository archive for selected commit", 409)

        skipped_protected = []
        total_bytes = 0
        count = 0
        with tarfile.open(archive_file, "r:") as tar:
            for member in tar:
                raw_name = member.name
                while raw_name.startswith("./"):
                    raw_name = raw_name[2:]
                if not raw_name or raw_name == ".":
                    continue
                rel = Path(raw_name)
                if rel.is_absolute() or ".." in rel.parts or ".git" in rel.parts:
                    raise core.CoreError(f"Rejected unsafe repository path: {raw_name}", 422)
                if len(rel.parts) == 1 and (rel.name in IGNORED_REPO_FILES or rel.name.startswith(".env.")):
                    skipped_protected.append(rel.name)
                    continue
                if not (member.isfile() or member.isdir()) or member.issym() or member.islnk():
                    raise core.CoreError(f"Rejected symlink or special file in repository: {raw_name}", 422)
                count += 1
                if count > 10000:
                    raise core.CoreError("Repository exceeds maximum allowed file count (10,000)", 422)
                dest = (stage / rel).resolve()
                if stage.resolve() not in (dest, *dest.parents):
                    raise core.CoreError("Repository archive escaped staging directory", 422)
                if member.isdir():
                    dest.mkdir(mode=0o755, parents=True, exist_ok=True)
                    os.chown(dest, 0, 0)
                    os.chmod(dest, 0o755)
                else:
                    total_bytes += member.size
                    if total_bytes > 250 * 1024 * 1024:
                        raise core.CoreError("Repository exceeds maximum allowed extracted size (250 MiB)", 422)
                    dest.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                    for parent in dest.parents:
                        if parent in (stage, stage.parent):
                            break
                        os.chown(parent, 0, 0)
                        os.chmod(parent, 0o755)
                    with tar.extractfile(member) as src:
                        if src is None:
                            raise core.CoreError("Corrupt file entry in repository archive", 422)
                        data = src.read()
                    mode = 0o755 if (member.mode & 0o100) else 0o644
                    fd, tmp = tempfile.mkstemp(prefix=".src-", dir=dest.parent)
                    with os.fdopen(fd, "wb") as out:
                        out.write(data)
                        os.fchmod(out.fileno(), mode)
                        os.fchown(out.fileno(), 0, 0)
                        out.flush()
                        os.fsync(out.fileno())
                    os.replace(tmp, dest)
        if count == 0:
            raise core.CoreError("Selected repository path contains no deployable files", 422)
        if skipped_protected:
            log_fn(f"Preserved platform-managed files (ignored repo {', '.join(sorted(set(skipped_protected)))})")
        if not (stage / "Dockerfile").is_file():
            existing_df = project_dir / "Dockerfile"
            if not existing_df.is_file() or not project_rollback.trusted(existing_df):
                raise core.CoreError("No Dockerfile in repository and project has no trusted fallback Dockerfile", 422)
            shutil.copy2(existing_df, stage / "Dockerfile")
            os.chown(stage / "Dockerfile", 0, 0)
            os.chmod(stage / "Dockerfile", 0o644)
            log_fn("No Dockerfile in repository; using existing project Dockerfile")
        return stage
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    finally:
        archive_file.unlink(missing_ok=True)


def preview_migration(connection_fn, project, branch=None, commit_sha=None):
    db_migration.ensure_ready(project["name"])
    with connection_fn() as db:
        cfg = _config_row(db, project["id"])
        if not cfg or not cfg["repo_url"]:raise core.CoreError("Connect a GitHub repository first",409)
        selected = validate_branch(branch) if branch else cfg["branch"]
        full_name, auth_mode, app_path = cfg["repo_full_name"],cfg["auth_mode"],cfg["app_path"] or "."
    commits = _fetch_branch_commits(project["id"], full_name, auth_mode, selected, limit=50)
    if not commits: raise core.CoreError("No commits found",409)
    chosen = next((c for c in commits if c["sha"]==commit_sha),None) if commit_sha else commits[0]
    if not chosen: raise core.CoreError("Select a full commit SHA from the branch",422)
    repo_dir = _ensure_bare_repo(project["id"])
    _, env = _git_transport(project["id"],full_name,auth_mode)
    stage = _extract_git_archive_to_staging(repo_dir,env,chosen["sha"],app_path,Path(project["path"]),lambda *a:None)
    try:
        result = db_migration.plan(project,stage,chosen["sha"])
        result["branch"] = selected
        return result
    finally:
        shutil.rmtree(stage,ignore_errors=True)


def execute_deploy(connection_fn, project, dep_id, branch=None, commit_sha=None, trigger_kind="manual", actor="system", migration_plan_id=None):
    name = core.valid_project(project["name"])
    project = core.project_row(project["id"])
    project_dir = Path(project["path"])
    passwords = tuple(core.secrets_for(name))

    def log(msg, phase=None):
        _append_log(connection_fn, dep_id, msg, passwords=passwords, phase=phase)

    stage_dir = None
    candidate_tag = f"gyulab-candidate/{name}:{dep_id[:12]}"
    candidate_image_id = ""
    switched_live = False
    migration_run = None

    try:
        db_migration.ensure_ready(name)
        retention.capacity_guard("git.deploy", {"id": str(project["id"])})
        if project_dir != Path("/srv/projects") / name or not 8100 <= int(project["port"]) <= 8999:
            raise core.CoreError("Project registry state is not ready for deployment", 409)
        if not project_rollback.trusted(project_dir):
            raise core.CoreError("Unsafe project directory permissions", 409)

        with connection_fn() as db:
            cfg = _config_row(db, project["id"])
            if not cfg or not cfg["repo_url"]:
                raise core.CoreError("No GitHub repository connected to this project", 409)
            if trigger_kind == "auto" and not cfg["auto_deploy"]:
                raise core.CoreError("Auto Deploy was disabled before queued webhook job started", 409)
            full_name = cfg["repo_full_name"]
            auth_mode = cfg["auth_mode"]
            selected_branch = validate_branch(branch) if branch else cfg["branch"]
            app_path = cfg["app_path"] or "."
            prev_release = {
                "version": cfg["current_version"] or "v0",
                "commitSha": cfg["deployed_commit"] or "",
                "commitMessage": cfg["deployed_message"] or "Initial provisioned application image",
                "branch": cfg["deployed_branch"] or "",
                "deployedAt": _utc_iso(cfg["deployed_at"]) or core.iso(project["updated_at"]),
            }

        # Stage 1: Fetch branch & resolve commit
        log(f"[1/6] Fetching branch '{selected_branch}' from github.com/{full_name}...", phase="fetching")
        repo_dir = _ensure_bare_repo(project["id"])
        remote_url, env = _git_transport(project["id"], full_name, auth_mode)
        commits = _fetch_branch_commits(project["id"], full_name, auth_mode, selected_branch, limit=40)
        if not commits:
            raise core.CoreError(f"No commits found on branch '{selected_branch}'", 409)

        resolved_commit = None
        if commit_sha:
            wanted = commit_sha.strip().lower()
            resolved_commit = next((c for c in commits if c["sha"].startswith(wanted)), None)
            if not resolved_commit:
                if len(wanted) == 40:
                    fetch_one = _run_git(["fetch", "--no-tags", "--filter=blob:none", "--depth=1", remote_url, wanted], env=env, cwd=repo_dir, timeout=35)
                    if fetch_one.returncode == 0:
                        info = _run_git(["log", "-n1", "--format=%H%x1f%h%x1f%s%x1f%an%x1f%cI", wanted], env=env, cwd=repo_dir, timeout=15)
                        if info.returncode == 0 and len(info.stdout.strip().split("\x1f")) == 5:
                            p = info.stdout.strip().split("\x1f")
                            resolved_commit = {"sha": p[0], "shortSha": p[1], "message": p[2][:240], "author": p[3][:120], "committedAt": core.iso(p[4])}
                if not resolved_commit:
                    raise core.CoreError(f"Commit '{wanted[:12]}' was not found on branch '{selected_branch}'", 409)
        else:
            resolved_commit = commits[0]

        full_sha = resolved_commit["sha"]
        commit_msg = resolved_commit["message"] or "Git deployment"
        with connection_fn() as db:
            version = _next_version(db, project["id"])
            db.execute(
                "UPDATE deployments SET version=?, commit_sha=?, commit_message=?, branch=? WHERE id=?",
                (version, full_sha, commit_msg, selected_branch, dep_id),
            )
        log(f"Resolved {version} -> commit {full_sha[:7]} ({commit_msg}) by {resolved_commit['author']}")

        # Stage 2: Isolated workspace extraction & safety checks
        log(f"[2/6] Exporting commit into isolated build workspace (appPath='{app_path}')...", phase="preparing")
        stage_dir = _extract_git_archive_to_staging(repo_dir, env, full_sha, app_path, project_dir, log)
        log("Source files validated (no symlinks, root ownership normalized, platform compose/.env isolated)")

        migration_plan = db_migration.plan(project,stage_dir,full_sha)
        if migration_plan["pending"] and (trigger_kind!="manual" or migration_plan_id!=migration_plan["planId"]):
            raise core.CoreError("Pending schema migrations require explicit administrator approval of this commit and plan",409)
        if migration_plan_id and migration_plan_id!=migration_plan["planId"]:raise core.CoreError("Migration plan changed; preview and approve again",409)

        # Stage 3: Build Docker image in isolation BEFORE touching running container
        log("[3/6] Building candidate container image in isolated workspace (live service unaffected)...", phase="building")
        build_proc = subprocess.run(
            ["docker", "build", "--rm", "-t", candidate_tag, str(stage_dir)],
            text=True,
            capture_output=True,
            timeout=900,
        )
        combined_build = (build_proc.stdout or "") + "\n" + (build_proc.stderr or "")
        for chunk_line in combined_build.splitlines()[-80:]:
            if chunk_line.strip():
                log("  " + chunk_line)
        if build_proc.returncode != 0:
            core.command(["docker", "image", "rm", "-f", candidate_tag], required=False)
            raise core.CoreError("Docker image build failed; existing running service was kept online untouched", 409)

        inspected_candidate = core.command(["docker", "image", "inspect", "--format", "{{.Id}}", candidate_tag])
        candidate_image_id = inspected_candidate.stdout.strip()
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", candidate_image_id):
            raise core.CoreError("Candidate Docker image digest could not be verified", 503)
        log(f"Candidate image built: {candidate_image_id[:19]}")

        # Stage 4 & 5: Acquire provisioning lock, snapshot current state, switch container, verify dual health checks
        log("[4/6] Acquiring provisioning lock and creating verified rollback snapshot...", phase="snapshotting")
        with open("/run/lock/gyulab-provision.lock", "a") as lock:
            project_rollback.acquire_provision_lock(lock, wait_seconds=15.0)
            project = core.project_row(project["id"])
            db_migration.ensure_ready(name)
            persistent_storage.before_deploy(project)
            locked_plan = db_migration.plan(project,stage_dir,full_sha)
            if locked_plan["planId"]!=migration_plan["planId"]:raise core.CoreError("Migration plan changed during build; preview again",409)
            for filename in ("compose.yaml", "Dockerfile", ".env"):
                if not project_rollback.trusted(project_dir / filename) or not (project_dir / filename).is_file():
                    raise core.CoreError("Required managed project files are missing or unsafe", 409)
            for directory, dirs, files in os.walk(project_dir, followlinks=False):
                if not all(project_rollback.trusted(Path(directory) / part) for part in (*dirs, *files)):
                    raise core.CoreError("Unsafe project directory contents", 409)

            core.command(["python3", "/srv/scripts/database_network.py", "ready", name])
            compose = ["docker", "compose", "--project-directory", str(project_dir), "-f", str(project_dir / "compose.yaml"), "-p", f"gyulab-{name}"]
            if core.command([*compose, "config", "--services"]).stdout.strip() != "app":
                raise core.CoreError("Only single-app projects are supported", 409)

            container = core.command([*compose, "ps", "-a", "-q", "app"]).stdout.strip()
            old_image_id = ""
            target_image_name = f"gyulab-{name}-app"
            was_running = False
            if re.fullmatch(r"[a-f0-9]{12,64}", container):
                was_running = core.command(["docker", "inspect", "--format", "{{.State.Running}}", container]).stdout.strip() == "true"
                old_image_id = core.command(["docker", "inspect", "--format", "{{.Image}}", container]).stdout.strip()
                cfg_img = core.command(["docker", "inspect", "--format", "{{.Config.Image}}", container]).stdout.strip()
                if cfg_img in (f"gyulab-{name}-app", f"gyulab-{name}-app:latest"):
                    target_image_name = cfg_img

            backup_dir = None
            backup_tag = ""
            if re.fullmatch(r"sha256:[a-f0-9]{64}", old_image_id):
                backup_dir, backup_tag, _ = project_rollback.create_snapshot(
                    project,
                    old_image_id,
                    prefix="redeploy",
                    release_meta=prev_release,
                )
                log(f"Saved pre-deployment snapshot {backup_dir.name} ({prev_release['version']})")

            log("[5/6] Switching application container and verifying HTTP + HTTPS /health...", phase="health_checking")
            try:
                if locked_plan["pending"]:
                    if not backup_dir or not was_running:raise core.CoreError("Migration requires a healthy existing running application and recovery snapshot",409)
                    migration_run=db_migration.MigrationRun(project,locked_plan,compose,log,backup_dir.name)
                    migration_run.record.update({"oldImage":old_image_id,"targetImage":target_image_name,"wasRunning":was_running,"backupTag":backup_tag,"previousRelease":prev_release,"deploymentId":dep_id})
                    migration_run.prepare()
                project_rollback.sync_staged_files(stage_dir, project_dir)
                core.command(["docker", "image", "tag", candidate_image_id, target_image_name])
                core.command(["docker", "image", "rm", candidate_tag], required=False)
                switched_live = True
                core.command([*compose, "up", "-d", "--no-build", "--force-recreate", "app"], timeout=180)
                if not project_rollback.health(project):
                    crash = core.command(["docker", "logs", "--tail", "40", f"gyulab-{name}-app-1"], required=False)
                    crash_text = (crash.stdout or "") + "\n" + (crash.stderr or "")
                    if crash_text.strip():
                        log("Container startup logs from failed release:")
                        for ln in crash_text.splitlines()[-25:]:
                            if ln.strip():
                                log("  " + ln)
                    raise core.CoreError("New release failed HTTP/HTTPS /health verification")
                core.cli("registry", "set-status", name, "deployed")
            except Exception as switch_exc:
                log(f"[RECOVERY] Deployment failed during switch ({switch_exc}); restoring previous service...")
                recovered = False
                if backup_dir and old_image_id:
                    try:
                        if migration_run:migration_run.recover_databases()
                        project_rollback.restore_project_source(backup_dir / "project.tar.gz", project_dir)
                        core.command(["docker", "image", "tag", old_image_id, target_image_name])
                        if was_running:
                            core.command([*compose, "up", "-d", "--no-build", "--force-recreate", "app"], timeout=180)
                            recovered = project_rollback.health(project)
                        else:
                            core.command([*compose, "stop", "app"], timeout=60, required=False)
                            recovered = True
                        if recovered:
                            core.cli("registry", "set-status", name, "deployed")
                            if migration_run:migration_run.finish()
                            log("[RECOVERY] Previous application image and files restored; existing service verified healthy")
                            core.command(["docker", "image", "rm", backup_tag], required=False)
                            shutil.rmtree(backup_dir, ignore_errors=True)
                        if candidate_image_id and candidate_image_id != old_image_id:
                            core.command(["docker", "image", "rm", candidate_image_id], required=False)
                    except Exception:
                        recovered = False
                if not recovered:
                    if migration_run and migration_run.path.exists():
                        core.command([*compose,"stop","app"],timeout=60,required=False)
                    core.cli("registry", "set-status", name, "failed")
                    raise core.CoreError("Deployment failed and automatic recovery requires administrator inspection", 503) from None
                raise core.CoreError("New deployment failed health verification; previous running version remained online", 409) from None

            log("[6/6] Enforcing rollback version retention (current + 2 previous versions)...", phase="finalizing")
            pruned = project_rollback.prune_excess_rollbacks(project, keep=2)
            if pruned:
                log(f"Pruned {len(pruned)} older rollback snapshot(s): {', '.join(pruned)}")

        # Register retained snapshot in retention catalog after releasing provision.lock
        backup_id = backup_dir.name if backup_dir else ""
        if backup_id and (core.PROJECT_BACKUPS / backup_id).exists():
            retention.mark_new(["deployment:" + backup_id], "preDeployment")

        now = time.time()
        top_commit = commits[0]
        with connection_fn() as db:
            db.execute(
                """UPDATE git_configs
                      SET current_version=?, deployed_commit=?, deployed_message=?, deployed_branch=?, deployed_at=?,
                          latest_commit=?, latest_message=?, latest_author=?, latest_committed_at=?,
                          last_checked_at=?, last_check_ok=1, last_check_error=NULL, updated_at=?
                    WHERE project_id=?""",
                (
                    version,
                    full_sha,
                    commit_msg,
                    selected_branch,
                    now,
                    top_commit["sha"],
                    top_commit["message"],
                    top_commit["author"],
                    top_commit["committedAt"],
                    now,
                    now,
                    str(project["id"]),
                ),
            )
            db.execute(
                """UPDATE deployments
                      SET status='succeeded', phase='completed', finished_at=?, image_digest=?, rollback_backup_id=?, error_summary=NULL
                    WHERE id=?""",
                (now, candidate_image_id, backup_id, dep_id),
            )
        if migration_run:migration_run.finish()
        log(f"Deployment {version} ({full_sha[:7]}) succeeded and passed HTTP + HTTPS health checks")
        core.clear_cache()
        return {
            "deploymentId": dep_id,
            "version": version,
            "commitSha": full_sha[:7],
            "branch": selected_branch,
            "imageDigest": candidate_image_id[:19],
            "rollbackBackupId": backup_id,
            "message": f"Deployed {version} ({full_sha[:7]}) to {name}",
        }
    except core.CoreError as exc:
        log(f"[ERROR] {exc}", phase="failed")
        if not switched_live:
            core.command(["docker", "image", "rm", "-f", candidate_tag], required=False)
        with connection_fn() as db:
            db.execute(
                "UPDATE deployments SET status='failed', phase='failed', finished_at=?, error_summary=? WHERE id=?",
                (time.time(), str(exc)[:300], dep_id),
            )
        raise
    except subprocess.TimeoutExpired:
        msg = "Docker build timed out; existing service kept online"
        log(f"[ERROR] {msg}", phase="failed")
        if not switched_live:
            core.command(["docker", "image", "rm", "-f", candidate_tag], required=False)
        with connection_fn() as db:
            db.execute(
                "UPDATE deployments SET status='failed', phase='failed', finished_at=?, error_summary=? WHERE id=?",
                (time.time(), msg, dep_id),
            )
        raise core.CoreError(msg, 504) from None
    except Exception:
        msg = "Unexpected deployment failure; inspect logs"
        log(f"[ERROR] {msg}", phase="failed")
        if not switched_live:
            core.command(["docker", "image", "rm", "-f", candidate_tag], required=False)
        with connection_fn() as db:
            db.execute(
                "UPDATE deployments SET status='failed', phase='failed', finished_at=?, error_summary=? WHERE id=?",
                (time.time(), msg, dep_id),
            )
        raise
    finally:
        if migration_run and migration_run.record["backups"]:
            retention.mark_new(list(migration_run.record["backups"].values()),"preDeployment")
        if stage_dir and stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)


def execute_rollback(connection_fn, project, backup_id=None, deployment_id=None, actor="system"):
    db_migration.ensure_ready(project["name"])
    project = core.project_row(project["id"])
    with connection_fn() as db:
        cfg = _config_row(db, project["id"])
        current_release = {
            "version": (cfg["current_version"] if cfg and cfg["current_version"] else "v0"),
            "commitSha": (cfg["deployed_commit"] if cfg else ""),
            "commitMessage": (cfg["deployed_message"] if cfg and cfg["deployed_message"] else "Previous running image"),
            "branch": (cfg["deployed_branch"] if cfg else ""),
            "deployedAt": (_utc_iso(cfg["deployed_at"]) if cfg and cfg["deployed_at"] else core.iso(project["updated_at"])),
        }
        selected_backup = backup_id
        if not selected_backup and deployment_id:
            valid = project_rollback.candidates(project, include_rolled_back=True, verify_docker=True, exclude_current=True)
            row = db.execute("SELECT * FROM deployments WHERE id=? AND project_id=?", (deployment_id, str(project["id"]))).fetchone()
            if row:
                # Match snapshot whose stored release matches the clicked deployment version/commit,
                # or fallback to the pre-deploy snapshot created by that deployment if rolling back a single release.
                matched = next(
                    (
                        c for c in valid
                        if (c["release"].get("version") and c["release"].get("version") == row["version"])
                        or (row["commit_sha"] and c["release"].get("commitSha") == row["commit_sha"])
                    ),
                    None,
                )
                if not matched and row["rollback_backup_id"]:
                    matched = next((c for c in valid if c["backupId"] == row["rollback_backup_id"]), None)
                if not matched:
                    raise core.CoreError("Selected deployment version is no longer retained for rollback", 409)
                selected_backup = matched["backupId"]

    started = time.time()
    details = project_rollback.rollback(
        project,
        expected_backup=selected_backup,
        current_release=current_release,
        return_details=True,
    )
    if details.get("safetyBackupId") and (core.PROJECT_BACKUPS / details["safetyBackupId"]).exists():
        retention.mark_new(["deployment:" + details["safetyBackupId"]], "preDeployment")

    restored = details.get("restoredRelease") or {}
    restored_ver = str(restored.get("version") or "v0")
    restored_sha = str(restored.get("commitSha") or "")
    restored_msg = str(restored.get("commitMessage") or "Initial provisioned application image")
    restored_branch = str(restored.get("branch") or (cfg["branch"] if cfg else ""))
    now = time.time()

    with connection_fn() as db:
        if cfg:
            db.execute(
                """UPDATE git_configs
                      SET current_version=?, deployed_commit=?, deployed_message=?, deployed_branch=?, deployed_at=?, updated_at=?
                    WHERE project_id=?""",
                (restored_ver, restored_sha, restored_msg, restored_branch, now, now, str(project["id"])),
            )
        # Mark the superseded deployment as rolled_back and insert an explicit rollback history entry
        if current_release.get("version") and current_release["version"] != "v0":
            db.execute(
                "UPDATE deployments SET status='rolled_back' WHERE project_id=? AND version=? AND status='succeeded'",
                (str(project["id"]), current_release["version"]),
            )
        rb_id = secrets.token_hex(16)
        logs = [
            f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] Verified rollback snapshot {details['backupId']}",
            f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] Restored {restored_ver} ({restored_sha[:7] or 'initial'}) and passed HTTP + HTTPS /health checks",
        ]
        db.execute(
            """INSERT INTO deployments(
                   id, job_id, project_id, project_name, version, commit_sha, commit_message,
                   branch, trigger_kind, triggered_by, status, phase, started_at, finished_at,
                   image_digest, rollback_backup_id, restored_from_version, logs
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                rb_id,
                "",
                str(project["id"]),
                project["name"],
                restored_ver,
                restored_sha,
                f"Rollback to {restored_ver}: {restored_msg}"[:240],
                restored_branch,
                "rollback",
                actor,
                "succeeded",
                "completed",
                started,
                now,
                details["imageId"],
                details.get("safetyBackupId", ""),
                current_release.get("version", ""),
                json.dumps(logs),
            ),
        )
    core.clear_cache()
    return {"message": f"Rolled back {project['name']} to {restored_ver} and verified health", "version": restored_ver}


def verify_and_enqueue_webhook(connection_fn, params):
    project_name = str(params.get("project") or "").strip()
    timestamp_raw = str(params.get("timestamp") or "").strip()
    delivery = str(params.get("delivery") or "").strip()
    signature = str(params.get("signature") or "").strip()
    raw_body = params.get("rawBody")

    if not project_name or not timestamp_raw or not delivery or not signature or not isinstance(raw_body, str):
        raise core.CoreError("Missing required GyuLab webhook authentication headers", 401)
    core.valid_project(project_name)
    if not DELIVERY_RE.fullmatch(delivery):
        raise core.CoreError("Invalid webhook delivery identifier", 422)
    try:
        ts = int(timestamp_raw)
    except ValueError:
        raise core.CoreError("Invalid webhook timestamp", 401) from None
    now = time.time()
    if abs(now - ts) > 300:
        raise core.CoreError("Webhook timestamp is outside the 5-minute replay window", 401)

    project = core.project_row(project_name)
    try:
        payload = json.loads(raw_body)
        if not isinstance(payload, dict):
            raise ValueError()
    except ValueError:
        raise core.CoreError("Invalid webhook JSON payload", 422) from None

    with connection_fn() as db:
        db.execute("BEGIN IMMEDIATE")
        cfg = _config_row(db, project["id"])
        if not cfg or not cfg["repo_url"] or not cfg["webhook_secret_enc"]:
            raise core.CoreError("Webhook deployment is not configured for this project", 403)
        secret = decrypt_secret(cfg["webhook_secret_enc"])
        signed_payload = f"{timestamp_raw}.{delivery}.{raw_body}".encode("utf-8")
        expected = "sha256=" + hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise core.CoreError("Invalid webhook HMAC-SHA256 signature", 401)
        if not cfg["auto_deploy"]:
            raise core.CoreError("Auto Deploy is disabled for this project", 409)

        if db.execute("SELECT 1 FROM webhook_deliveries WHERE delivery_id=?", (delivery,)).fetchone():
            raise core.CoreError("Duplicate webhook delivery rejected (replay protection)", 409)

        repo_claim = str(payload.get("repository") or "").strip()
        if repo_claim and repo_claim.lower() != cfg["repo_full_name"].lower():
            raise core.CoreError("Webhook repository does not match linked project repository", 403)

        push_branch = str(payload.get("branch") or "").strip()
        ref = str(payload.get("ref") or "").strip()
        if not push_branch and ref.startswith("refs/heads/"):
            push_branch = ref.removeprefix("refs/heads/")
        if push_branch and push_branch != cfg["branch"]:
            db.execute("INSERT INTO webhook_deliveries(delivery_id, project_id, received_at) VALUES (?,?,?)", (delivery, str(project["id"]), now))
            return {"ignored": True, "reason": f"Push branch '{push_branch}' does not match configured branch '{cfg['branch']}'"}

        retention.capacity_guard("git.deploy", {"id": str(project["id"])})
        if db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0] >= 32:
            raise core.CoreError("Management queue is full", 429)

        commit_sha = str(payload.get("commitSha") or "").strip().lower()
        if commit_sha and not SHA_RE.fullmatch(commit_sha):
            raise core.CoreError("Invalid commitSha in webhook payload", 422)
        gh_actor = re.sub(r"[^A-Za-z0-9._@-]", "", str(payload.get("actor") or "github-actions"))[:64] or "github-actions"
        actor_label = f"github-actions ({gh_actor})"

        job_id = secrets.token_hex(16)
        dep_id, selected_branch = prepare_deployment_record(db, project, cfg["branch"], commit_sha, "auto", actor_label, job_id=job_id)
        job_payload = json.dumps(
            {
                "id": str(project["id"]),
                "deploymentId": dep_id,
                "branch": selected_branch,
                "commitSha": commit_sha,
                "trigger": "auto",
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        fingerprint = hashlib.sha256(("git.deploy" + job_payload).encode()).hexdigest()
        db.execute("INSERT INTO webhook_deliveries(delivery_id, project_id, received_at) VALUES (?,?,?)", (delivery, str(project["id"]), now))
        db.execute(
            """INSERT INTO jobs(id, actor_id, actor, session_id, operation, payload, fingerprint, idempotency_key, status, created)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (job_id, "system:github-webhook", actor_label, "webhook", "git.deploy", job_payload, fingerprint, f"wh:{delivery}", "queued", now),
        )
    return {"queued": True, "jobId": job_id, "deploymentId": dep_id, "project": project["name"], "branch": cfg["branch"]}


def _deployment_dict(r, rollback_versions, current_version):
    started = r["started_at"]
    finished = r["finished_at"]
    sha = r["commit_sha"] or ""
    ver = r["version"] or "—"
    target_type = r.get("target_type") or "gyulab_private"
    target_name = r.get("target_name") or platform_config.SERVER_ID
    is_external = target_type in ("personal_cloud", "school_server")
    is_current = bool(not is_external and r["status"] == "succeeded" and current_version and ver == current_version)
    can_rb = bool(not is_external and r["status"] in ("succeeded", "rolled_back") and ver in rollback_versions and not is_current)
    return {
        "id": r["id"],
        "projectId": str(r["project_id"]),
        "projectName": r["project_name"],
        "profileId": r.get("profile_id") or "",
        "profileName": r.get("profile_name") or ((platform_config.SERVER_NAME or "Home Server") if not is_external else ""),
        "targetType": target_type,
        "targetName": target_name,
        "version": ver,
        "commitSha": sha[:7] if sha else "—",
        "fullCommitSha": sha,
        "commitMessage": r["commit_message"] or "Deployment",
        "branch": r["branch"] or "main",
        "trigger": r["trigger_kind"] or "manual",
        "status": r["status"],
        "phase": r["phase"] or ("completed" if r["status"] == "succeeded" else r["status"]),
        "triggeredBy": r["triggered_by"],
        "startedAt": _utc_iso(started),
        "finishedAt": _utc_iso(finished) if finished else None,
        "durationSeconds": max(0, round((finished or time.time()) - started)),
        "imageDigest": (r["image_digest"] or "")[:19],
        "artifactSha256": (r.get("artifact_sha256") or "")[:16],
        "restoredFromVersion": r.get("restored_from_version") or "",
        "isCurrent": is_current,
        "canRollback": can_rb,
        "rollbackBackupId": rollback_versions.get(ver, ""),
        "logs": json.loads(r["logs"] or "[]"),
        "errorSummary": r["error_summary"],
    }


def list_deployments(db, actor, project_filter=None, target_filter=None, profile_filter=None):
    allowed_projects = None if actor["role"] == "admin" else set(json.loads(actor["assigned_projects"]))
    projects_by_id = {}
    projects_by_name = {}
    for row in core.registry("SELECT * FROM projects"):
        if row["name"] in core.PROTECTED:
            continue
        if allowed_projects is not None and row["name"] not in allowed_projects:
            continue
        if project_filter and row["name"] != project_filter and str(row["id"]) != str(project_filter):
            continue
        projects_by_id[str(row["id"])] = row
        projects_by_name[row["name"]] = row

    configs = {
        r["project_id"]: dict(r)
        for r in db.execute("SELECT * FROM git_configs").fetchall()
    }
    rb_by_project = {}
    for pid, proj in projects_by_id.items():
        targets = rollback_targets(db, proj)
        rb_by_project[pid] = {t["version"]: t["backupId"] for t in targets}

    results = []
    seen_Initial = set()
    dep_rows = db.execute("SELECT * FROM deployments ORDER BY started_at DESC LIMIT 300").fetchall()
    latest_succeeded_id_for_ver = {}
    for r in dep_rows:
        pid = str(r["project_id"])
        if pid not in projects_by_id:
            continue
        if r["status"] == "succeeded" and r["version"]:
            latest_succeeded_id_for_ver.setdefault((pid, r["version"]), r["id"])

    for r in dep_rows:
        pid = str(r["project_id"])
        if pid not in projects_by_id:
            continue
        cfg = configs.get(pid)
        cur_ver = (cfg["current_version"] if cfg and cfg["current_version"] else "")
        item = _deployment_dict(dict(r), rb_by_project.get(pid, {}), cur_ver)
        if item["isCurrent"] and latest_succeeded_id_for_ver.get((pid, item["version"])) != r["id"]:
            item["isCurrent"] = False
        if item["canRollback"] and latest_succeeded_id_for_ver.get((pid, item["version"])) != r["id"]:
            item["canRollback"] = False
        results.append(item)
        if item["version"] == "v0":
            seen_Initial.add(pid)

    # Include legacy provisioning / core redeployment records so pre-Phase13 history and v0 initial rollback remain visible
    legacy_rows = db.execute("SELECT * FROM jobs WHERE operation IN ('project.create','project.action') ORDER BY created DESC LIMIT 200").fetchall()
    for r in legacy_rows:
        p = json.loads(r["payload"])
        if r["operation"] == "project.action" and p.get("action") != "redeploy":
            continue
        proj = projects_by_name.get(str(p.get("name", ""))) or projects_by_id.get(str(p.get("id", "")))
        if not proj:
            continue
        pid = str(proj["id"])
        cfg = configs.get(pid)
        cur_ver = cfg["current_version"] if cfg and cfg["current_version"] else "v0"
        rb_map = rb_by_project.get(pid, {})
        if r["operation"] == "project.create":
            ver = "v0"
            if pid in seen_Initial:
                continue
            seen_Initial.add(pid)
            can_rb = bool("v0" in rb_map and cur_ver != "v0")
            backup_id = rb_map.get("v0", "")
        else:
            stored = json.loads(r["result"] or "{}")
            selected = project_rollback.candidate(proj)
            backup_id = stored.get("rollbackBackupId") or ""
            ver = "core"
            can_rb = bool(r["status"] == "succeeded" and backup_id and selected and selected[0].name == backup_id)
        results.append({
            "id": r["id"],
            "projectId": pid,
            "projectName": proj["name"],
            "profileId": "",
            "profileName": platform_config.SERVER_NAME or "Home Server",
            "targetType": "gyulab_private",
            "targetName": platform_config.SERVER_ID,
            "version": ver,
            "commitSha": "initial" if ver == "v0" else "local",
            "fullCommitSha": "",
            "commitMessage": "Core initial template provisioning" if r["operation"] == "project.create" else "Core container redeployment",
            "branch": (cfg["branch"] if cfg else "main"),
            "trigger": "system",
            "status": "succeeded" if r["status"] == "succeeded" else "building" if r["status"] in ("queued", "running") else "failed",
            "phase": "completed" if r["status"] == "succeeded" else r["status"],
            "triggeredBy": r["actor"],
            "startedAt": _utc_iso(r["started"] or r["created"]),
            "finishedAt": _utc_iso(r["finished"]) if r["finished"] else None,
            "durationSeconds": max(0, round((r["finished"] or time.time()) - (r["started"] or r["created"]))),
            "imageDigest": "",
            "artifactSha256": "",
            "restoredFromVersion": "",
            "isCurrent": bool(ver == "v0" and cur_ver == "v0" and r["status"] == "succeeded"),
            "canRollback": can_rb,
            "rollbackBackupId": backup_id,
            "logs": [f"Core operation '{r['operation']}' ({r['status']})"],
            "errorSummary": r["error"],
        })

    # If a project created via CLI (without a project.create job in jobs.db) has a v0 rollback snapshot, expose v0 so it can be rolled back too
    for pid, proj in projects_by_id.items():
        rb_map = rb_by_project.get(pid, {})
        cfg = configs.get(pid)
        cur_ver = cfg["current_version"] if cfg and cfg["current_version"] else "v0"
        if "v0" in rb_map and pid not in seen_Initial:
            results.append({
                "id": f"v0:{pid}",
                "projectId": pid,
                "projectName": proj["name"],
                "profileId": "",
                "profileName": platform_config.SERVER_NAME or "Home Server",
                "targetType": "gyulab_private",
                "targetName": platform_config.SERVER_ID,
                "version": "v0",
                "commitSha": "initial",
                "fullCommitSha": "",
                "commitMessage": "Initial provisioned application image",
                "branch": (cfg["branch"] if cfg else "main"),
                "trigger": "system",
                "status": "succeeded",
                "phase": "completed",
                "triggeredBy": "core",
                "startedAt": core.iso(proj["created_at"]),
                "finishedAt": core.iso(proj["created_at"]),
                "durationSeconds": 0,
                "imageDigest": "",
                "isCurrent": cur_ver == "v0",
                "canRollback": cur_ver != "v0",
                "rollbackBackupId": rb_map["v0"],
                "logs": ["Verified pre-Git initial template snapshot available for rollback"],
                "errorSummary": None,
            })

    if target_filter:
        results = [item for item in results if item.get("targetType") == target_filter]
    if profile_filter:
        results = [item for item in results if item.get("profileId") == profile_filter]
    results.sort(key=lambda item: item["startedAt"] or "", reverse=True)
    return results
