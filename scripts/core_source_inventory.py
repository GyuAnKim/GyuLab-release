"""Read-only Core fingerprints and offline comparison; never print file contents."""

import argparse
import hashlib
import json
import stat
from pathlib import Path


NAMES = tuple(sorted((
    "cleanup-project", "create-project", "delete-project", "manage-project",
    "redeploy-project", "restore-project.py", "project-registry.py",
    "database-manager.py", "database_backup.py", "database_restore.py",
    "database_delete.py", "database_delete_confirm.py", "database_network.py",
    "database_operations.py", "database_recover_deleted.py", "database_recovery.py",
    "database_safety.py", "database_console_safety.py", "mysql_live_recovery.py",
    "mongodb_live_recovery.py", "gyulab_settings.py",
)))
MAX_BYTES = 5 * 1024 * 1024


def collect(directory):
    root = Path(directory).absolute()
    rows = []
    for name in NAMES:
        row = {"name": name}
        try:
            if any(parent.is_symlink() for parent in (root, *root.parents)):
                raise ValueError("symlinked directory")
            path = root / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                raise ValueError("unsafe file type or size")
            raw = path.read_bytes()
            # Ignore only Windows/Unix line-ending differences. The raw digest
            # remains available; normalized equality is not byte equality.
            row.update(status="readable", bytes=len(raw),
                       sha256=hashlib.sha256(raw).hexdigest(),
                       lfSha256=hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(),
                       uid=getattr(info, "st_uid", None), mode=oct(stat.S_IMODE(info.st_mode)))
        except FileNotFoundError:
            row["status"] = "missing"
        except (OSError, ValueError):
            row["status"] = "unreadable-or-unsafe"
        rows.append(row)
    return {"schemaVersion": 1, "scope": "fixed Core script names only", "files": rows}


def load_report(path):
    source = Path(path)
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 64 * 1024:
        raise ValueError("Invalid Core report")
    report = json.loads(source.read_text(encoding="utf-8-sig"))
    if report.get("schemaVersion") != 1 or not isinstance(report.get("files"), list):
        raise ValueError("Invalid Core report")
    rows = report["files"]
    if len(rows) != len(NAMES) or {row.get("name") for row in rows} != set(NAMES):
        raise ValueError("Core report names differ from expected set")
    for row in rows:
        if row.get("status") not in ("readable", "missing", "unreadable-or-unsafe"):
            raise ValueError("Invalid Core status")
        if row["status"] == "readable":
            for key in ("sha256", "lfSha256"):
                value = row.get(key)
                if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
                    raise ValueError("Invalid Core digest")
    return report


def compare(server, candidate):
    installed = {row["name"]: row for row in server["files"]}
    results = []
    for local in candidate["files"]:
        remote = installed[local["name"]]
        if local["status"] != "readable" or remote["status"] != "readable":
            state = "unverified"
        elif local["sha256"] == remote["sha256"]:
            state = "identical"
        elif local["lfSha256"] == remote["lfSha256"]:
            state = "line-endings-only"
        else:
            state = "different"
        results.append({"name": local["name"], "comparison": state,
                        "serverStatus": remote["status"], "candidateStatus": local["status"]})
    return {"status": "matched" if all(r["comparison"] == "identical" for r in results) else "review-required",
            "files": results, "note": "Fingerprint comparison is not installation or security validation"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    capture = sub.add_parser("collect")
    capture.add_argument("--directory", default="/srv/scripts")
    diff = sub.add_parser("compare")
    diff.add_argument("server_report")
    diff.add_argument("--candidate", default="phase9-closeout/scripts")
    args = parser.parse_args()
    try:
        result = collect(args.directory) if args.action == "collect" else compare(load_report(args.server_report), collect(args.candidate))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise SystemExit("Core inventory failed: invalid or unreadable report") from None
    print(json.dumps(result, indent=2))
    if args.action == "compare" and result["status"] != "matched":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
