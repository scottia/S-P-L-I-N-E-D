"""Focused owner-review regressions; no live GitHub calls or production writes."""
from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import check_protected_policies as gate

ROOT = Path(__file__).resolve().parents[2]
HEAD = "a" * 40
BASE = "b" * 40
REPO = "owner/example"
OWNER = {"login": "owner", "id": 42, "type": "User"}
APPROVE = "SPLINED-POLICY-APPROVE #123 " + HEAD + " " + "c" * 64
REVOKE = APPROVE.replace("APPROVE", "REVOKE")
STAMP = "2026-11-29T20:00:00Z"


def comment(body=APPROVE, **changes):
    value = {
        "id": 1, "user": dict(OWNER), "author_association": "OWNER",
        "body": body, "created_at": STAMP, "updated_at": STAMP,
    }
    value.update(changes)
    return value


class OwnerReviewTests(unittest.TestCase):
    def test_exact_authenticated_owner_approval(self):
        value = comment()
        self.assertEqual(gate.owner_decision([value], OWNER, APPROVE, REVOKE), value)

    def test_missing_forged_stale_and_mismatched_approvals_fail_closed(self):
        cases = [
            [],
            [comment(user={"login": "owner", "id": 43, "type": "User"})],
            [comment(user={"login": "owner", "id": 42, "type": "Bot"})],
            [comment(author_association="MEMBER")],
            [comment(body=APPROVE.replace(HEAD, BASE))],
            [comment(body=APPROVE.replace("#123", "#124"))],
            [comment(body=APPROVE.replace("c" * 64, "d" * 64))],
            [comment(body="I approve\n" + APPROVE)],
            [comment(updated_at="2026-11-29T21:00:00Z")],
        ]
        for values in cases:
            with self.subTest(values=values), self.assertRaises(RuntimeError):
                gate.owner_decision(values, OWNER, APPROVE, REVOKE)

    def test_latest_owner_revocation_blocks_until_new_exact_approval(self):
        values = [comment(), comment(REVOKE, id=2)]
        with self.assertRaises(RuntimeError):
            gate.owner_decision(values, OWNER, APPROVE, REVOKE)
        values.append(comment(id=3))
        self.assertEqual(gate.owner_decision(values, OWNER, APPROVE, REVOKE)["id"], 3)

    def test_digest_binds_pr_target_head_and_exact_old_new_files(self):
        changes = [{"path": gate.PROTECTED[0], "before": "1" * 64, "after": "2" * 64}]
        expected = gate.revision_digest(REPO, 123, "dev", HEAD, changes)
        self.assertEqual(len(expected), 64)
        for repository, number, target, head, revised in (
            ("other/example", 123, "dev", HEAD, changes),
            (REPO, 124, "dev", HEAD, changes),
            (REPO, 123, "main", HEAD, changes),
            (REPO, 123, "dev", BASE, changes),
            (REPO, 123, "dev", HEAD, [{**changes[0], "before": "3" * 64}]),
            (REPO, 123, "dev", HEAD, [{**changes[0], "after": "3" * 64}]),
        ):
            self.assertNotEqual(gate.revision_digest(repository, number, target, head, revised), expected)

    def test_live_pr_must_match_repository_base_and_head(self):
        pull = {"number": 123, "state": "open", "base": {
            "repo": {"full_name": REPO}, "ref": "dev", "sha": BASE},
            "head": {"sha": HEAD}}
        self.assertEqual(gate.verify_live_pull(pull, REPO, 123, BASE, HEAD), "dev")
        for key, value in (("number", 124), ("state", "closed")):
            wrong = {**pull, key: value}
            with self.assertRaises(RuntimeError):
                gate.verify_live_pull(wrong, REPO, 123, BASE, HEAD)
        for side in ("base", "head"):
            wrong = copy.deepcopy(pull)
            wrong[side]["sha"] = "c" * 40
            with self.assertRaises(RuntimeError):
                gate.verify_live_pull(wrong, REPO, 123, BASE, HEAD)

    def test_protected_modification_delegates_only_to_authorization(self):
        auth = Mock()
        with patch.object(gate, "git_text", side_effect=["M\t" + gate.PROTECTED[0] + "\n", ""]):
            gate.check_diff(BASE, HEAD, authorize=auth)
        auth.assert_called_once_with(BASE, HEAD, [gate.PROTECTED[0]])

    def test_policy_and_gate_changes_cannot_share_a_pr(self):
        auth = Mock()
        with patch.object(gate, "git_text", side_effect=[
            "M\t" + gate.PROTECTED[0] + "\n", ".github/workflows/validate.yml\n"
        ]), self.assertRaisesRegex(RuntimeError, "separate PRs"):
            gate.check_diff(BASE, HEAD, authorize=auth)
        auth.assert_not_called()

    def test_add_delete_rename_and_type_change_rejected_even_with_approval(self):
        for status in ("A", "D", "R100", "T"):
            auth = Mock()
            with self.subTest(status=status), patch.object(gate, "git_text", return_value=(
                status + "\t" + gate.PROTECTED[0] + "\n"
            )), self.assertRaises(RuntimeError):
                gate.check_diff(BASE, HEAD, authorize=auth)
            auth.assert_not_called()

    def test_missing_trusted_context_fails_closed(self):
        with patch.dict(gate.os.environ, {}, clear=True), self.assertRaises(RuntimeError):
            gate.authorize_from_github(BASE, HEAD, [gate.PROTECTED[0]])

    def test_github_approval_verifies_live_pr_and_exact_owner_comment(self):
        pull = {"number": 123, "state": "open", "base": {
            "repo": {"full_name": REPO}, "ref": "dev", "sha": BASE},
            "head": {"sha": HEAD}}
        paths = [gate.PROTECTED[0]]
        changes = [{"path": paths[0], "before": "1" * 64, "after": "2" * 64}]
        digest = gate.revision_digest(REPO, 123, "dev", HEAD, changes)
        command = f"SPLINED-POLICY-APPROVE #123 {HEAD} {digest}"
        with tempfile.TemporaryDirectory() as folder:
            event_path = Path(folder) / "event.json"
            event_path.write_text(json.dumps({
                "number": 123, "repository": {"full_name": REPO}, "pull_request": pull
            }), encoding="utf-8")
            env = {
                "GITHUB_REPOSITORY": REPO, "GITHUB_EVENT_NAME": "pull_request_target",
                "GITHUB_EVENT_PATH": str(event_path), "SPLINED_POLICY_REVIEW_TOKEN": "synthetic",
            }
            with patch.dict(gate.os.environ, env, clear=True), patch.object(
                gate, "blob_digest", side_effect=["1" * 64, "2" * 64]
            ), patch.object(gate, "api_json", side_effect=[
                pull, {"full_name": REPO, "owner": OWNER}, [comment(command)], pull
            ]) as api:
                gate.authorize_from_github(BASE, HEAD, paths)
                self.assertEqual(api.call_count, 4)
                self.assertEqual(api.call_args_list[2].args[0],
                                 f"/repos/{REPO}/issues/123/comments?per_page=100&page=1")
            with patch.dict(gate.os.environ, env, clear=True), patch.object(
                gate, "blob_digest", side_effect=["1" * 64, "2" * 64]
            ), patch.object(gate, "api_json", side_effect=[
                pull, {"full_name": REPO, "owner": OWNER}, [comment(APPROVE)]
            ]), self.assertRaises(RuntimeError):
                gate.authorize_from_github(BASE, HEAD, paths)

    def test_trusted_workflow_never_checks_out_or_executes_head(self):
        content = (ROOT / ".github/workflows/canonical-policy-owner-review.yml").read_text(encoding="utf-8")
        self.assertIn("pull_request_target:", content)
        self.assertIn("ref: " + "$" + "{{ github.event.pull_request.base.sha }}", content)
        self.assertNotIn("ref: " + "$" + "{{ github.event.pull_request.head.sha }}", content)
        self.assertIn("persist-credentials: false", content)
        self.assertIn('test "$(git rev-parse FETCH_HEAD)" = "$HEAD_SHA"', content)
        self.assertNotIn("contents: write", content)
        self.assertNotIn("checks: write", content)
        self.assertNotIn("git checkout", content)
        self.assertNotIn("pip install", content)


if __name__ == "__main__":
    unittest.main()
