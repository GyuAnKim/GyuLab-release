"""Verified application-image rollback using the Core redeployment artifacts."""
import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tarfile
import tempfile
import time
from contextlib import closing
from pathlib import Path

from . import core

RETENTION_DB = Path("/var/lib/gyulab/management/retention.db")
PROTECTED_PROJECT_FILES = {"compose.yaml", ".env"}
EXCLUDED_TAR_PATTERNS = (
    "--exclude=./node_modules",
    "--exclude=./.venv",
    "--exclude=*/__pycache__",
    "--exclude=*/.pytest_cache",
    "--exclude=*/.mypy_cache",
    "--exclude=*/.ruff_cache",
)


def trusted(path):
    return not path.is_symlink() and path.exists() and path.stat().st_uid == 0 and not path.stat().st_mode & 0o022


def acquire_provision_lock(lock_file, wait_seconds=12.0):
    deadline = time.monotonic() + max(0.0, wait_seconds)
    while True:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise core.CoreError("Another provisioning task is running", 409) from None
            time.sleep(0.25)


def _read_release_meta(folder):
    meta_path = folder / "release.json"
    if not meta_path.exists():
        return {}
    if not trusted(meta_path) or not meta_path.is_file():
        return {}
    try:
        data = json.loads(meta_path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _current_running_image(name, project_dir):
    compose_file = project_dir / "compose.yaml"
    if not compose_file.is_file() or compose_file.is_symlink():
        return ""
    compose = [
        "docker", "compose",
        "--project-directory", str(project_dir),
        "-f", str(compose_file),
        "-p", f"gyulab-{name}",
    ]
    ps = core.command([*compose, "ps", "-q", "app"], required=False)
    container = ps.stdout.strip()
    if not re.fullmatch(r"[a-f0-9]{12,64}", container):
        return ""
    inspected = core.command(["docker", "inspect", "--format", "{{.Image}}", container], required=False)
    digest = inspected.stdout.strip()
    return digest if re.fullmatch(r"sha256:[a-f0-9]{64}", digest) else ""


def candidates(project, include_rolled_back=False, verify_docker=True, exclude_current=False):
    name = core.valid_project(project["name"])
    if not core.PROJECT_BACKUPS.is_dir():
        return []
    folders = [
        f for f in core.PROJECT_BACKUPS.iterdir()
        if f.name.startswith((f"{name}-redeploy-", f"{name}-rollback-safety-"))
    ]
    folders.sort(key=lambda p: (p.stat().st_mtime if p.exists() and not p.is_symlink() else 0, p.name), reverse=True)
    live_image = _current_running_image(name, Path(project["path"])) if exclude_current else ""
    results = []
    for folder in folders:
        files = [
            folder,
            folder / "COMPLETE",
            folder / "registry.json",
            folder / "previous-image.txt",
            folder / "rollback-image.txt",
            folder / "project.tar.gz",
            folder / "project.sha256",
        ]
        if not all(trusted(path) for path in files):
            continue
        is_rolled_back = (folder / "ROLLED_BACK").exists()
        if not include_rolled_back and is_rolled_back:
            continue
        try:
            record = json.loads((folder / "registry.json").read_text())
            if any(str(record.get(key)) != str(project[key]) for key in ("id", "name", "path", "port", "created_at")):
                continue
            previous = (folder / "previous-image.txt").read_text().strip()
            tag = (folder / "rollback-image.txt").read_text().strip()
            if not re.fullmatch(r"sha256:[a-f0-9]{64}", previous) or tag != f"gyulab-rollback/{name}:{folder.name}":
                continue
            if exclude_current and is_rolled_back and live_image and previous == live_image:
                continue
            if verify_docker:
                inspected = core.command(["docker", "image", "inspect", "--format", "{{.Id}}", tag], required=False)
                if inspected.returncode != 0 or inspected.stdout.strip() != previous:
                    continue
            results.append({
                "folder": folder,
                "backupId": folder.name,
                "imageId": previous,
                "tag": tag,
                "createdAt": folder.stat().st_mtime,
                "rolledBack": is_rolled_back,
                "release": _read_release_meta(folder),
            })
        except (OSError, ValueError, KeyError):
            continue
    return results


def candidate(project):
    items = candidates(project, include_rolled_back=False, verify_docker=False)
    if not items:
        return None
    top = items[0]
    return top["folder"], top["imageId"], top["tag"]


def protected_backup_names(project_name, keep=2):
    try:
        project = core.project_row(project_name)
    except core.CoreError:
        return set()
    valid = candidates(project, include_rolled_back=True, verify_docker=False, exclude_current=True)
    return {item["backupId"] for item in valid[:keep]}


def _pinned_deployment_ids():
    if not RETENTION_DB.is_file():
        return set()
    try:
        with closing(sqlite3.connect(f"file:{RETENTION_DB}?mode=ro", uri=True, timeout=5)) as db:
            return {
                r[0].removeprefix("deployment:")
                for r in db.execute("SELECT id FROM artifacts WHERE kind='deployment' AND pinned=1 AND state='available'")
            }
    except sqlite3.Error:
        return set()


def prune_excess_rollbacks(project, keep=2):
    """Retain the current live version plus up to `keep` previous verified versions."""
    name = core.valid_project(project["name"])
    all_items = candidates(project, include_rolled_back=True, verify_docker=False, exclude_current=False)
    live_image = _current_running_image(name, Path(project["path"]))
    non_live = [item for item in all_items if not (item["rolledBack"] and live_image and item["imageId"] == live_image)]
    keep_names = {item["backupId"] for item in non_live[:keep]} | _pinned_deployment_ids()
    kept_images = {live_image} | {
        item["imageId"] for item in all_items if item["backupId"] in keep_names
    }
    removed = []
    for item in all_items:
        if item["backupId"] in keep_names:
            continue
        folder = item["folder"]
        if folder.parent != core.PROJECT_BACKUPS or not trusted(folder):
            continue
        tag = item["tag"]
        inspected = core.command(["docker", "image", "inspect", "--format", "{{.Id}}", tag], required=False)
        if inspected.returncode == 0:
            in_use = core.command(["docker", "ps", "-a", "--filter", "ancestor=" + item["imageId"], "--format", "{{.ID}}"], required=False)
            if in_use.returncode == 0 and (not in_use.stdout.strip() or item["imageId"] in kept_images):
                core.command(["docker", "image", "rm", tag], required=False)
        try:
            shutil.rmtree(folder)
            removed.append(item["backupId"])
        except OSError:
            continue
    if removed and RETENTION_DB.is_file():
        try:
            with closing(sqlite3.connect(RETENTION_DB, timeout=10)) as db, db:
                now = time.time()
                for backup_id in removed:
                    db.execute(
                        "UPDATE artifacts SET state='deleted', deleted_at=?, error=NULL WHERE id=?",
                        (now, "deployment:" + backup_id),
                    )
        except sqlite3.Error:
            pass
    return removed


def restore_project_source(archive_path, project_dir):
    """Extract verified regular files from archive into project_dir while preserving live compose.yaml and .env."""
    if not trusted(project_dir) or not project_dir.is_dir():
        raise core.CoreError("Unsafe project directory")
    stage = Path(tempfile.mkdtemp(prefix=".rollback-src-", dir=core.PROJECT_BACKUPS))
    try:
        os.chmod(stage, 0o700)
        total_bytes = 0
        count = 0
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive:
                raw_name = member.name
                while raw_name.startswith("./"):
                    raw_name = raw_name[2:]
                if not raw_name or raw_name == ".":
                    continue
                rel = Path(raw_name)
                if rel.is_absolute() or ".." in rel.parts or ".git" in rel.parts:
                    raise core.CoreError("Unsafe path inside rollback archive")
                if rel.as_posix() in PROTECTED_PROJECT_FILES:
                    continue
                if not (member.isfile() or member.isdir()) or member.issym() or member.islnk():
                    raise core.CoreError("Unsupported special file inside rollback archive")
                count += 1
                if count > 10000:
                    raise core.CoreError("Rollback archive exceeds allowed file count")
                dest = (stage / rel).resolve()
                if stage.resolve() not in (dest, *dest.parents):
                    raise core.CoreError("Path escape inside rollback archive")
                if member.isdir():
                    dest.mkdir(mode=0o755, parents=True, exist_ok=True)
                    os.chown(dest, 0, 0)
                    os.chmod(dest, 0o755)
                else:
                    total_bytes += member.size
                    if total_bytes > 250 * 1024 * 1024:
                        raise core.CoreError("Rollback archive exceeds allowed size")
                    dest.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                    for parent in dest.parents:
                        if parent in (stage, stage.parent):
                            break
                        os.chown(parent, 0, 0)
                        os.chmod(parent, 0o755)
                    with archive.extractfile(member) as src:
                        if src is None:
                            raise core.CoreError("Corrupt member in rollback archive")
                        data = src.read()
                    mode = 0o755 if (member.mode & 0o100) else 0o644
                    fd, tmp = tempfile.mkstemp(prefix=".restore-", dir=dest.parent)
                    with os.fdopen(fd, "wb") as out:
                        out.write(data)
                        os.fchmod(out.fileno(), mode)
                        os.fchown(out.fileno(), 0, 0)
                        out.flush()
                        os.fsync(out.fileno())
                    os.replace(tmp, dest)
        if not (stage / "Dockerfile").is_file():
            existing_df = project_dir / "Dockerfile"
            if existing_df.is_file() and trusted(existing_df):
                shutil.copy2(existing_df, stage / "Dockerfile")
                os.chown(stage / "Dockerfile", 0, 0)
                os.chmod(stage / "Dockerfile", 0o644)
        sync_staged_files(stage, project_dir)
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def sync_staged_files(stage_dir, project_dir):
    """Replace application files in project_dir with root-owned stage_dir contents, preserving compose.yaml and .env."""
    for entry in list(project_dir.iterdir()):
        if entry.name in PROTECTED_PROJECT_FILES:
            continue
        if entry.is_symlink() or entry.is_file():
            entry.unlink()
        elif entry.is_dir():
            shutil.rmtree(entry)
    for directory, dirs, files in os.walk(stage_dir, followlinks=False):
        rel_dir = Path(directory).relative_to(stage_dir)
        target_dir = project_dir if str(rel_dir) == "." else project_dir / rel_dir
        if target_dir != project_dir:
            target_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
            os.chown(target_dir, 0, 0)
            os.chmod(target_dir, 0o755)
        for dirname in dirs:
            dpath = target_dir / dirname
            dpath.mkdir(mode=0o755, exist_ok=True)
            os.chown(dpath, 0, 0)
            os.chmod(dpath, 0o755)
        for filename in files:
            if target_dir == project_dir and filename in PROTECTED_PROJECT_FILES:
                continue
            src = Path(directory) / filename
            info = src.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise core.CoreError("Unsafe staged file")
            mode = 0o755 if (info.st_mode & 0o100) else 0o644
            dest = target_dir / filename
            fd, tmp = tempfile.mkstemp(prefix=".sync-", dir=target_dir)
            with os.fdopen(fd, "wb") as out:
                out.write(src.read_bytes())
                os.fchmod(out.fileno(), mode)
                os.fchown(out.fileno(), 0, 0)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, dest)


def health(project):
    name = project["name"]
    from . import platform_config
    internal_host = f"{name}.{platform_config.INTERNAL_DOMAIN}"
    url = f"https://{internal_host}/health"
    checks = [
        ["curl", "-fsS", "--max-time", "5", "-o", "/dev/null", f"http://127.0.0.1:{project['port']}/health"],
        [
            "curl", "-fsS", "--max-time", "5", "-o", "/dev/null",
            "--cacert", "/etc/gyulab/pki/ca/rootCA.crt",
            "--resolve", f"{internal_host}:443:127.0.0.1", url,
        ],
    ]
    for _ in range(20):
        if all(core.command(args, required=False).returncode == 0 for args in checks):
            return True
        time.sleep(2)
    return False


def create_snapshot(project, image_id, prefix="redeploy", release_meta=None):
    name = core.valid_project(project["name"])
    path = Path(project["path"])
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    backup = Path(tempfile.mkdtemp(prefix=f"{name}-{prefix}-{stamp}-", dir=core.PROJECT_BACKUPS))
    os.chown(backup, 0, 0)
    os.chmod(backup, 0o700)
    tag = f"gyulab-rollback/{name}:{backup.name}"
    core.command(["docker", "image", "tag", image_id, tag])
    core.command(
        ["tar", "-czf", str(backup / "project.tar.gz"), *EXCLUDED_TAR_PATTERNS, "-C", str(path), "."],
        timeout=300,
    )
    with (backup / "project.tar.gz").open("rb") as archive:
        checksum = hashlib.file_digest(archive, "sha256").hexdigest()
    for fname, content in (
        ("project.sha256", checksum + "  project.tar.gz\n"),
        ("registry.json", json.dumps(dict(project))),
        ("previous-image.txt", image_id + "\n"),
        ("rollback-image.txt", tag + "\n"),
    ):
        fpath = backup / fname
        fpath.write_text(content)
        os.chown(fpath, 0, 0)
        os.chmod(fpath, 0o600)
    if release_meta:
        rpath = backup / "release.json"
        rpath.write_text(json.dumps(release_meta))
        os.chown(rpath, 0, 0)
        os.chmod(rpath, 0o600)
    complete = backup / "COMPLETE"
    complete.touch()
    os.chown(complete, 0, 0)
    os.chmod(complete, 0o600)
    return backup, tag, checksum


def rollback(project, expected_backup=None, current_release=None, return_details=False):
    name = core.valid_project(project["name"])
    with open("/run/lock/gyulab-provision.lock", "a") as lock:
        acquire_provision_lock(lock, wait_seconds=0.0 if expected_backup is None and current_release is None else 12.0)
        project = core.project_row(project["id"])
        from . import persistent_storage
        persistent_storage.before_deploy(project)
        path = Path(project["path"])
        if path != Path("/srv/projects") / name or not 8100 <= int(project["port"]) <= 8999 or project["deployment_status"] != "deployed":
            raise core.CoreError("Project registry state is not ready for rollback")
        if not trusted(path):
            raise core.CoreError("Unsafe project directory")
        for directory, dirs, files in os.walk(path, followlinks=False):
            if not all(trusted(Path(directory) / part) for part in (*dirs, *files)):
                raise core.CoreError("Unsafe project contents")
        for filename in ("compose.yaml", "Dockerfile", ".env"):
            if not trusted(path / filename) or not (path / filename).is_file():
                raise core.CoreError("Required project files are missing or unsafe")
        core.command(["python3", "/srv/scripts/database_network.py", "ready", name])

        if expected_backup:
            all_valid = candidates(project, include_rolled_back=True, verify_docker=True)
            chosen = next((item for item in all_valid if item["backupId"] == expected_backup), None)
            if not chosen:
                raise core.CoreError("Selected rollback version is no longer available; refresh and retry", 409)
            folder, previous, tag, target_release = chosen["folder"], chosen["imageId"], chosen["tag"], chosen["release"]
        else:
            selected = candidate(project)
            if not selected:
                raise core.CoreError("No completed redeployment backup with a previous image is available", 409)
            folder, previous, tag = selected
            target_release = _read_release_meta(folder)

        with (folder / "project.tar.gz").open("rb") as archive:
            actual = hashlib.file_digest(archive, "sha256").hexdigest()
        if actual != (folder / "project.sha256").read_text().split()[0]:
            raise core.CoreError("Redeployment backup checksum mismatch")
        if core.command(["docker", "image", "inspect", "--format", "{{.Id}}", tag]).stdout.strip() != previous:
            raise core.CoreError("Previous deployment image could not be verified")

        compose = ["docker", "compose", "--project-directory", str(path), "-f", str(path / "compose.yaml"), "-p", f"gyulab-{name}"]
        if core.command([*compose, "config", "--services"]).stdout.strip() != "app":
            raise core.CoreError("Only single-app projects are supported")
        container = core.command([*compose, "ps", "-q", "app"]).stdout.strip()
        if not re.fullmatch(r"[a-f0-9]{12,64}", container) or core.command(["docker", "inspect", "--format", "{{.State.Running}}", container]).stdout.strip() != "true":
            raise core.CoreError("Start the project before rolling back")
        current = core.command(["docker", "inspect", "--format", "{{.Image}}", container]).stdout.strip()
        image = core.command(["docker", "inspect", "--format", "{{.Config.Image}}", container]).stdout.strip()
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", current) or image not in (f"gyulab-{name}-app", f"gyulab-{name}-app:latest"):
            raise core.CoreError("Unexpected project image")
        if current == previous and not target_release:
            (folder / "ROLLED_BACK").touch()
            msg = "Current application already uses the verified previous image"
            return {"message": msg, "restoredRelease": target_release, "backupId": folder.name, "imageId": previous} if return_details else msg
        if not health(project):
            raise core.CoreError("Current deployment failed its health check", 409)

        backup, safety_tag, _ = create_snapshot(project, current, prefix="rollback-safety", release_meta=current_release)
        try:
            restore_project_source(folder / "project.tar.gz", path)
            core.command(["docker", "image", "tag", previous, image])
            core.command([*compose, "up", "-d", "--no-build", "--force-recreate", "app"], timeout=180)
            if not health(project):
                raise core.CoreError("Previous image failed its health check")
            core.cli("registry", "set-status", name, "deployed")
            rolled_marker = folder / "ROLLED_BACK"
            rolled_marker.touch()
            os.chown(rolled_marker, 0, 0)
            os.chmod(rolled_marker, 0o600)
        except Exception:
            try:
                restore_project_source(backup / "project.tar.gz", path)
                core.command(["docker", "image", "tag", current, image])
                core.command([*compose, "up", "-d", "--no-build", "--force-recreate", "app"], timeout=180)
                if not health(project):
                    raise core.CoreError("Original image failed recovery health check")
                core.cli("registry", "set-status", name, "deployed")
                core.command(["docker", "image", "rm", safety_tag], required=False)
                shutil.rmtree(backup, ignore_errors=True)
            except Exception:
                core.cli("registry", "set-status", name, "failed")
                raise core.CoreError("Rollback recovery requires administrator attention", 503) from None
            raise core.CoreError("Rollback failed; original application image restored", 409) from None

        prune_excess_rollbacks(project, keep=2)
        message = "Previous application image restored and health verified"
        if return_details:
            return {
                "message": message,
                "restoredRelease": target_release,
                "backupId": folder.name,
                "safetyBackupId": backup.name,
                "imageId": previous,
            }
        return message
