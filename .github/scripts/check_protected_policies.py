"""Automated canonical-policy diff gate.

The PR workflow executes this script from the trusted base. Protected JSON may
be revised as an ordinary-file modification, but the revision must remain
separate from changes to the validation boundary and must pass the canonical
validators run by the same required job. Additions, deletions, renames, and
file-type changes fail closed. No PR comment, owner identity, token, or
privileged workflow is used.
"""
from __future__ import annotations

import re
import subprocess
import sys

PROTECTED = (
    "schema/media-state-classification.json",
    "schema/comp-report-policy.json",
    "schema/lifecycle-policy.json",
)
TRUST_BOUNDARY = (
    ".github/workflows",
    ".github/scripts",
    "build/WEBGui/webgui/media_state_policy.py",
    "build/WEBGui/webgui/comp_report_policy.py",
    "build/WEBGui/webgui/lifecycle_policy.py",
)


def git_text(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, text=True, capture_output=True
    ).stdout


def require_ordinary_blob(revision: str, path: str) -> None:
    entry = git_text("ls-tree", revision, "--", path).strip()
    if not re.fullmatch(r"100644 blob [0-9a-f]{40}\t" + re.escape(path), entry):
        raise RuntimeError("Protected policy must remain an ordinary JSON file: " + path)


def check_diff(base: str, head: str) -> None:
    for name, sha in (("base", base), ("head", head)):
        if re.fullmatch(r"[0-9a-fA-F]{40}", sha) is None:
            raise ValueError(f"invalid {name} commit SHA")
    output = git_text("diff", "--name-status", "--no-renames", base, head, "--", *PROTECTED)
    if not output.strip():
        print("PASS: all protected behavioural JSON files unchanged")
        return
    changes = [line.split("\t") for line in output.splitlines()]
    if any(len(change) != 2 or change[0] != "M" or change[1] not in PROTECTED for change in changes):
        raise RuntimeError(
            "Protected policy JSON must remain an existing ordinary file; "
            "add/delete/rename/type changes are rejected."
        )
    for _, path in changes:
        require_ordinary_blob(base, path)
        require_ordinary_blob(head, path)
    if git_text("diff", "--name-only", "--no-renames", base, head, "--", *TRUST_BOUNDARY).strip():
        raise RuntimeError("Protected policy and automated validation-boundary changes require separate PRs")
    paths = ", ".join(change[1] for change in changes)
    print(f"PASS: protected policy revisions are eligible for automated validation: {paths}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: check_protected_policies.py BASE_SHA HEAD_SHA")
    try:
        check_diff(sys.argv[1], sys.argv[2])
    except (RuntimeError, ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        raise SystemExit(1) from error
