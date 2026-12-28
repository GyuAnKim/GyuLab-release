"""Copy audited source candidates to a new review directory, never publish them."""

import hashlib
import json
import sys
from pathlib import Path

from .release_source_inventory import ROOT, inventory


def stage(output, *, source=ROOT, report=None):
    source = Path(source).resolve()
    target = Path(output)
    if target.resolve(strict=False).is_relative_to(source):
        raise ValueError("Review output must be outside the source tree")
    if target.exists() or target.is_symlink() or target.parent.is_symlink() or not target.parent.is_dir():
        raise ValueError("Review output must be a new directory with a regular parent")
    report = inventory(source) if report is None else report
    if report["issues"] or report["unreviewedFindings"]:
        raise ValueError("Source candidate has unresolved file or secret findings")
    target.mkdir(mode=0o700)
    copied = []
    for item in report["files"]:
        relative = Path(item["path"])
        original = source / relative
        if original.is_symlink() or not original.is_file():
            raise ValueError("Source changed during staging")
        raw = original.read_bytes()
        if hashlib.sha256(raw).hexdigest() != item["sha256"]:
            raise ValueError("Source changed during staging")
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
        if hashlib.sha256(destination.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("Staged copy verification failed")
        copied.append(item)
    (target / "CANDIDATE_MANIFEST.json").write_text(json.dumps({
        "status": "NOT_A_RELEASE", "files": copied,
        "releaseBlockers": report["releaseBlockers"],
    }, indent=2) + "\n", encoding="utf-8")
    return len(copied)


def main(argv):
    if len(argv) != 2:
        raise SystemExit("Usage: python -m scripts.stage_release_candidate NEW_REVIEW_DIRECTORY")
    try:
        count = stage(argv[1])
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Candidate staging failed: {type(exc).__name__}") from exc
    print(f"Copied {count} reviewed candidate files. This is not a release.")


if __name__ == "__main__":
    main(sys.argv)
