"""Report possible secrets in source files without printing their values.

This scans loose files in the current worktree. It does not inspect archives,
Git history, an installed server, or built output. Review findings manually.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {
    ".git", ".storage-review", ".venv", ".vitest", "__pycache__",
    "dist", "memory-bank", "node_modules",
}
SKIP_SUFFIXES = {".gz", ".jpg", ".jpeg", ".png", ".webp", ".ico", ".woff", ".woff2"}
SENSITIVE_NAMES = re.compile(
    r"^(?:\.env(?:\..*)?|id_(?:rsa|ed25519|ecdsa)|rootCA\.key)$|\.(?:key|pem|p12|pfx|db|sqlite|sqlite3)$",
    re.IGNORECASE,
)
RULES = (
    ("private-key-block", "block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("aws-access-key", "block", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("github-token", "block", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b")),
    ("slack-token", "block", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{12,}\b")),
    ("slack-webhook", "block", re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/]+")),
    ("url-credentials", "review", re.compile(r"https?://[^\s/@:]+:[^\s/@]+@", re.IGNORECASE)),
    (
        "possible-literal-secret", "review",
        re.compile(
            r"\b(?:password|passwd|token|secret|api[_-]?key|private[_-]?key)\b\s*[:=]\s*[\"']([^\"']{8,})[\"']",
            re.IGNORECASE,
        ),
    ),
)


def source_files():
    for path in sorted(ROOT.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        yield path, rel.as_posix()


def scan():
    findings = []
    scanned = 0
    skipped_binary = 0
    for path, rel in source_files():
        if SENSITIVE_NAMES.search(path.name):
            findings.append({"file": rel, "line": None, "rule": "sensitive-filename", "severity": "block"})
            continue
        raw = path.read_bytes()
        if b"\0" in raw:
            skipped_binary += 1
            continue
        try:
            body = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            skipped_binary += 1
            continue
        scanned += 1
        for number, line in enumerate(body.splitlines(), 1):
            for rule, severity, expression in RULES:
                if expression.search(line):
                    findings.append({"file": rel, "line": number, "rule": rule, "severity": severity})
    return {"scope": "loose worktree files only", "scanned_text_files": scanned,
            "skipped_binary_files": skipped_binary, "findings": findings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true", help="fail if any findings need review")
    args = parser.parse_args()
    result = scan()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.strict and result["findings"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
