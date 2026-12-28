"""Inspect a narrow source allowlist without creating a publishable release.

Only paths, sizes, hashes, and finding locations are reported. This does not
inspect Git history, excluded archives, installed state, or build output.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from .audit_release_sources import RULES, SENSITIVE_NAMES
from .core_source_inventory import NAMES as CORE_NAMES


ROOT = Path(__file__).resolve().parent.parent
MAX_SOURCE_BYTES = 5 * 1024 * 1024
SKIP_DIRS = frozenset({"__pycache__", ".pytest_cache", ".vitest", "node_modules", "dist", ".venv"})

# Candidate source only. Core, installed service units, and the optional showcase
# need a separate selection and portability review before they can be added.
EXACT_FILES = (
    ".gitignore",
    ".github/workflows/ci.yml",
    "CHANGELOG.md",
    "LICENSE",
    "README.md",
    "README.en.md",
    "SECURITY.md",
    "install.sh",
    "management-api/requirements.txt",
    "frontend/.gitignore",
    "frontend/.oxlintrc.json",
    "frontend/index.html",
    "frontend/package.json",
    "frontend/package-lock.json",
    "frontend/tsconfig.json",
    "frontend/tsconfig.app.json",
    "frontend/tsconfig.node.json",
    "frontend/vite.config.ts",
    "installer/__init__.py",
    "installer/preflight.py",
    "installer/prepare.py",
    "installer/install_engine.py",
    "installer/ops.py",
    "installer/version.py",
    "installer/render_config.py",
    "installer/generate_pki.py",
    "installer/setup_config.py",
    "installer/verify_nginx.py",
    "installer/verify_stage.py",
    "installer/example-config.json",
    "scripts/audit_release_sources.py",
    "scripts/__init__.py",
    "scripts/release_source_inventory.py",
    "scripts/stage_release_candidate.py",
    "scripts/release_finding_reviews.json",
    "scripts/core_source_inventory.py",
) + tuple(f"phase9-closeout/scripts/{name}" for name in CORE_NAMES)
TREE_RULES = {
    "management-api/app": frozenset({".py"}),
    "management-api/tests": frozenset({".py"}),
    "frontend/src": frozenset({".ts", ".tsx", ".css"}),
    "frontend/public": frozenset({".js", ".svg"}),
    "installer/templates": frozenset({".in", ".service"}),
    "installer/tests": frozenset({".py"}),
    "docs": frozenset({".md"}),
}
RELEASE_BLOCKERS = ()


def _inspect_file(root, path, files, findings, issues):
    relative = path.relative_to(root).as_posix()
    if path.is_symlink() or not path.is_file():
        issues.append({"file": relative, "reason": "not a regular non-symlink file"})
        return
    if SENSITIVE_NAMES.search(path.name):
        issues.append({"file": relative, "reason": "sensitive filename"})
        return
    if path.stat().st_size > MAX_SOURCE_BYTES:
        issues.append({"file": relative, "reason": "source file exceeds size limit"})
        return
    raw = path.read_bytes()
    if b"\0" in raw:
        issues.append({"file": relative, "reason": "binary content"})
        return
    try:
        body = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        issues.append({"file": relative, "reason": "not UTF-8 text"})
        return
    for number, line in enumerate(body.splitlines(), 1):
        for rule, severity, expression in RULES:
            if expression.search(line):
                findings.append({"file": relative, "line": number, "rule": rule, "severity": severity})
    files.append({"path": relative, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})


def _read_reviews(root):
    path = root / "scripts/release_finding_reviews.json"
    if not path.exists():
        return [], []
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024:
        return [], [{"file": "scripts/release_finding_reviews.json", "reason": "invalid review file"}]
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        if document["schemaVersion"] != 1 or not isinstance(document["reviews"], list):
            raise ValueError("invalid review schema")
        return document["reviews"], []
    except (OSError, ValueError, KeyError, TypeError):
        return [], [{"file": "scripts/release_finding_reviews.json", "reason": "invalid review file"}]


def _review_findings(files, findings, reviews):
    hashes = {item["path"]: item["sha256"] for item in files}
    approved, issues = set(), []
    for review in reviews:
        try:
            name, digest, entries = review["file"], review["sha256"], review["findings"]
            if (not isinstance(name, str) or not isinstance(digest, str)
                    or not re.fullmatch(r"[a-f0-9]{64}", digest) or not isinstance(entries, list)):
                raise ValueError("invalid review entry")
            for entry in entries:
                line, rule, reason = entry["line"], entry["rule"], entry["reason"]
                if (type(line) is not int or line < 1 or not isinstance(rule, str)
                        or not isinstance(reason, str) or not reason.strip()):
                    raise ValueError("invalid review entry")
                approved.add((name, digest, line, rule))
        except (KeyError, TypeError, ValueError):
            issues.append({"file": "scripts/release_finding_reviews.json", "reason": "invalid review entry"})
    matched = set()
    reviewed, unreviewed = [], []
    for finding in findings:
        key = (finding["file"], hashes[finding["file"]], finding["line"], finding["rule"])
        if key in approved:
            reviewed.append(finding)
            matched.add(key)
        else:
            unreviewed.append(finding)
    for name, _, line, rule in sorted(approved - matched):
        issues.append({"file": name, "line": line, "rule": rule, "reason": "stale review entry"})
    return reviewed, unreviewed, issues


def inventory(root=ROOT, *, exact_files=EXACT_FILES, tree_rules=TREE_RULES,
              release_blockers=RELEASE_BLOCKERS, reviews=None):
    root = Path(root)
    files, findings, issues = [], [], []
    for relative in exact_files:
        path = root / relative
        if not path.exists() and not path.is_symlink():
            issues.append({"file": relative, "reason": "required file missing"})
        else:
            _inspect_file(root, path, files, findings, issues)
    for relative, suffixes in tree_rules.items():
        base = root / relative
        if base.is_symlink() or not base.is_dir():
            issues.append({"file": relative, "reason": "required source directory missing or symlinked"})
            continue
        for path in sorted(base.rglob("*")):
            if any(part in SKIP_DIRS for part in path.relative_to(base).parts):
                continue
            if path.is_symlink():
                issues.append({"file": path.relative_to(root).as_posix(), "reason": "symlink in source tree"})
            elif path.is_dir():
                continue
            elif path.suffix not in suffixes:
                issues.append({"file": path.relative_to(root).as_posix(), "reason": "unlisted source type"})
            else:
                _inspect_file(root, path, files, findings, issues)
    files.sort(key=lambda item: item["path"])
    if reviews is None:
        reviews, review_issues = _read_reviews(root)
    else:
        review_issues = []
    reviewed, unreviewed, stale_reviews = _review_findings(files, findings, reviews)
    issues.extend(review_issues + stale_reviews)
    return {
        "scope": "candidate source files only; no release archive created",
        "status": "blocked" if issues or unreviewed or release_blockers else "candidate",
        "fileCount": len(files),
        "totalBytes": sum(item["bytes"] for item in files),
        "files": files,
        "reviewedFindings": reviewed,
        "unreviewedFindings": unreviewed,
        "issues": issues,
        "releaseBlockers": list(release_blockers),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="include file paths and hashes")
    parser.add_argument("--strict", action="store_true", help="exit nonzero while release gates remain")
    args = parser.parse_args()
    report = inventory()
    if not args.list:
        report.pop("files")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.strict and report["status"] != "candidate":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
