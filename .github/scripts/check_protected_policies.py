"""Canonical policy gate: reject unapproved revisions, verify owner evidence from GitHub.

The ordinary PR workflow runs this script from the trusted base. The independent
pull_request_target workflow never checks out or executes proposed PR code.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.request import Request, urlopen

PROTECTED = (
    "schema/media-state-classification.json",
    "schema/comp-report-policy.json",
    "schema/lifecycle-policy.json",
)
TRUST_BOUNDARY = (
    ".github/workflows",
    ".github/scripts/check_protected_policies.py",
    ".github/scripts/test_policy_release_gates.py",
    ".github/scripts/test_policy_owner_review.py",
)


def git_text(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, text=True, capture_output=True
    ).stdout


def blob_digest(revision: str, path: str) -> str:
    entry = git_text("ls-tree", revision, "--", path).strip()
    if not re.fullmatch(r"100644 blob [0-9a-f]{40}\t" + re.escape(path), entry):
        raise RuntimeError("Protected policy must remain an ordinary JSON file: " + path)
    raw = subprocess.run(
        ["git", "show", f"{revision}:{path}"], check=True, capture_output=True
    ).stdout
    return hashlib.sha256(raw).hexdigest()


def revision_digest(repository: str, number: int, target: str, head: str,
                    changes: list[dict[str, str]]) -> str:
    value = {
        "repository": repository,
        "pull_request": number,
        "target": target,
        "head": head,
        "changes": sorted(changes, key=lambda item: item["path"]),
    }
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def owner_decision(comments: list[dict], owner: dict, approve: str, revoke: str) -> dict:
    """Accept only the latest exact, unedited decision from the repository owner."""
    if owner.get("type") != "User" or type(owner.get("id")) is not int or not owner.get("login"):
        raise RuntimeError("Independent owner-policy review requires a personal repository owner")
    decisions = []
    for comment in comments:
        user = comment.get("user") or {}
        if (
            user.get("type") != "User"
            or user.get("id") != owner["id"]
            or user.get("login", "").lower() != owner["login"].lower()
            or comment.get("author_association") != "OWNER"
        ):
            continue
        body = comment.get("body")
        if not isinstance(body, str) or body.strip() not in (approve, revoke):
            continue
        if type(comment.get("id")) is not int:
            raise RuntimeError("Independent owner-policy review: missing comment identity")
        decisions.append(comment)
    if not decisions:
        raise RuntimeError("Independent owner-policy review: no exact owner approval")
    latest = max(decisions, key=lambda item: item["id"])
    if (
        latest["body"].strip() != approve
        or not latest.get("created_at")
        or latest.get("updated_at") != latest.get("created_at")
    ):
        raise RuntimeError("Independent owner-policy review: latest decision revoked or edited")
    return latest


def api_json(path: str, token: str):
    # Fixed API host; never use PR-provided URLs, tokens or authorization files.
    request = Request(
        "https://api.github.com" + path,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "SPLINED-canonical-policy-review",
        },
    )
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def verify_live_pull(pull: dict, repository: str, number: int, base: str, head: str) -> str:
    target = pull.get("base") or {}
    source = pull.get("head") or {}
    if (
        pull.get("number") != number
        or pull.get("state") != "open"
        or (target.get("repo") or {}).get("full_name") != repository
        or target.get("ref") not in ("dev", "main")
        or target.get("sha") != base
        or source.get("sha") != head
    ):
        raise RuntimeError("Independent owner-policy review: stale or mismatched live PR identity")
    return target["ref"]


def authorize_from_github(base: str, head: str, paths: list[str]) -> None:
    token = os.environ.get("SPLINED_POLICY_REVIEW_TOKEN", "")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    if (
        not token or not event_path
        or event_name not in ("pull_request", "pull_request_target")
        or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
    ):
        raise RuntimeError("Independent owner-policy review: trusted PR context unavailable")
    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    number = event.get("number")
    if type(number) is not int or number <= 0 or event.get("repository", {}).get("full_name") != repository:
        raise RuntimeError("Independent owner-policy review: invalid event identity")
    target = verify_live_pull(event["pull_request"], repository, number, base, head)
    prefix = f"/repos/{repository}"
    live = api_json(f"{prefix}/pulls/{number}", token)
    if verify_live_pull(live, repository, number, base, head) != target:
        raise RuntimeError("Independent owner-policy review: target changed")
    repo = api_json(prefix, token)
    if repo.get("full_name") != repository:
        raise RuntimeError("Independent owner-policy review: repository identity mismatch")
    owner = repo.get("owner") or {}
    changes = [
        {"path": path, "before": blob_digest(base, path), "after": blob_digest(head, path)}
        for path in sorted(paths)
    ]
    digest = revision_digest(repository, number, target, head, changes)
    approve = f"SPLINED-POLICY-APPROVE #{number} {head} {digest}"
    revoke = f"SPLINED-POLICY-REVOKE #{number} {head} {digest}"
    print("Exact proposed protected-policy revisions:")
    for change in changes:
        print(f"  {change['path']}: {change['before']} -> {change['after']}")
    print("After independent review, the repository owner must personally post this exact PR comment:")
    print(approve)
    comments = []
    for page in range(1, 21):
        batch = api_json(f"{prefix}/issues/{number}/comments?per_page=100&page={page}", token)
        if not isinstance(batch, list):
            raise RuntimeError("Independent owner-policy review: malformed comment response")
        comments.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise RuntimeError("Independent owner-policy review: complete comment history unavailable")
    approved = owner_decision(comments, owner, approve, revoke)
    verify_live_pull(api_json(f"{prefix}/pulls/{number}", token), repository, number, base, head)
    print(f"PASS: repository owner {owner['login']} authorized exact protected revision {digest}")
    print(f"Evidence: https://github.com/{repository}/pull/{number}#issuecomment-{approved['id']}")


def check_diff(base: str, head: str, *, authorize=None) -> None:
    for name, sha in (("base", base), ("head", head)):
        if re.fullmatch(r"[0-9a-fA-F]{40}", sha) is None:
            raise ValueError(f"invalid {name} commit SHA")
    output = git_text("diff", "--name-status", "--no-renames", base, head, "--", *PROTECTED)
    if not output.strip():
        print("PASS: all protected behavioural JSON files unchanged")
        return
    if authorize is None:
        raise RuntimeError(
            "Protected policy JSON change needs independent owner-policy review.\n"
            + output
            + "\nRead AGENTS.md, docs/POLICY-REGISTER.md and docs/POLICY-INDEX.md."
            + " Do not bypass or change this gate to make the PR pass."
        )
    changes = [line.split("\t") for line in output.splitlines()]
    if any(len(change) != 2 or change[0] != "M" or change[1] not in PROTECTED for change in changes):
        raise RuntimeError("Protected policy add/delete/rename/type change is not an authorized revision")
    if git_text("diff", "--name-only", "--no-renames", base, head, "--", *TRUST_BOUNDARY).strip():
        raise RuntimeError("Protected policy and review-gate changes require separate PRs")
    authorize(base.lower(), head.lower(), [change[1] for change in changes])


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: check_protected_policies.py BASE_SHA HEAD_SHA")
    try:
        check_diff(sys.argv[1], sys.argv[2], authorize=authorize_from_github)
    except (RuntimeError, ValueError, OSError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        raise SystemExit(1) from error
