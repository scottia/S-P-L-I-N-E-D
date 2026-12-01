"""Nonmutating tests of automated PR and pre-release policy gates."""
from __future__ import annotations

import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))

import check_protected_policies as pr_gate
import validate_release_policy_contracts as release_gate


class CanonicalReleaseContractTests(unittest.TestCase):
    def test_current_canonical_contracts_are_valid(self) -> None:
        release_gate.check_all()

    def test_policy_order_drift_is_rejected_by_actual_loader(self) -> None:
        media = release_gate._read_json("media-state-classification.json")
        media["artist"]["ranked_states"][0], media["artist"]["ranked_states"][1] = (
            media["artist"]["ranked_states"][1],
            media["artist"]["ranked_states"][0],
        )
        with self.assertRaisesRegex(ValueError, "ranking"):
            release_gate.validate_media_state_policy(media)

    def test_comp_policy_bad_score_is_rejected(self) -> None:
        comp = release_gate._read_json("comp-report-policy.json")
        comp["recording_search"]["minimum_score"] = -1
        with self.assertRaises(ValueError):
            release_gate.validate_comp_report_policy(comp)

    def test_settings_field_duplicates_rejected(self) -> None:
        value = release_gate._read_json("settings-ui.json")
        # Do not mutate the source: validate the copied test data only.
        value = copy.deepcopy(value)
        first = value["sections"][0]["fields"][0]
        value["sections"][0]["fields"].append(copy.deepcopy(first))
        with patch.object(release_gate, "_read_json", return_value=value):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                release_gate.check_settings_ui_contract()

    def test_valid_policy_revision_needs_no_owner_comment(self) -> None:
        media = release_gate._read_json("media-state-classification.json")
        media["database_monitor"]["poll_seconds"] += 1
        release_gate.validate_media_state_policy(media)
        sha = "a" * 40
        entry = "100644 blob " + "b" * 40 + "\tschema/media-state-classification.json\n"
        with patch.object(pr_gate, "git_text", side_effect=[
            "M\tschema/media-state-classification.json\n", entry, entry, ""
        ]) as git:
            pr_gate.check_diff(sha, sha)
        self.assertEqual(git.call_count, 4)

    def test_policy_add_delete_rename_and_type_change_fail_closed(self) -> None:
        sha = "a" * 40
        cases = {
            "add": "A\tschema/lifecycle-policy.json\n",
            "delete": "D\tschema/lifecycle-policy.json\n",
            # --no-renames reports both sides of a rename independently.
            "rename": (
                "D\tschema/lifecycle-policy.json\n"
                "A\tschema/lifecycle-policy-renamed.json\n"
            ),
            "type": "T\tschema/lifecycle-policy.json\n",
        }
        for operation, output in cases.items():
            with self.subTest(operation=operation), patch.object(
                pr_gate, "git_text", return_value=output
            ) as git:
                with self.assertRaisesRegex(RuntimeError, "ordinary file"):
                    pr_gate.check_diff(sha, sha)
                self.assertIn("--no-renames", git.call_args.args)

    def test_policy_and_validation_boundary_changes_require_separate_prs(self) -> None:
        sha = "a" * 40
        entry = "100644 blob " + "b" * 40 + "\tschema/comp-report-policy.json\n"
        with patch.object(pr_gate, "git_text", side_effect=[
            "M\tschema/comp-report-policy.json\n", entry, entry,
            ".github/scripts/validate_release_policy_contracts.py\n"
        ]), self.assertRaisesRegex(RuntimeError, "separate PRs"):
            pr_gate.check_diff(sha, sha)

    def test_policy_mode_change_fails_closed(self) -> None:
        sha = "a" * 40
        with patch.object(pr_gate, "git_text", side_effect=[
            "M\tschema/comp-report-policy.json\n",
            "100644 blob " + "b" * 40 + "\tschema/comp-report-policy.json\n",
            "100755 blob " + "c" * 40 + "\tschema/comp-report-policy.json\n",
        ]), self.assertRaisesRegex(RuntimeError, "ordinary JSON file"):
            pr_gate.check_diff(sha, sha)

    def test_pr_gate_accepts_unchanged_policies_and_rejects_invalid_sha(self) -> None:
        with patch.object(pr_gate.subprocess, "run") as run:
            run.return_value.stdout = ""
            pr_gate.check_diff("a" * 40, "b" * 40)
            run.assert_called_once()
        with self.assertRaisesRegex(ValueError, "invalid base"):
            pr_gate.check_diff("bad", "b" * 40)

    def test_pr_policy_check_is_required_without_manual_authorization(self) -> None:
        content = (ROOT / ".github/workflows/validate.yml").read_text(encoding="utf-8")
        gate = (ROOT / ".github/scripts/check_protected_policies.py").read_text(encoding="utf-8")
        self.assertIn("Canonical policy JSON — review gate", content)
        self.assertIn('git show "$BASE_SHA:.github/scripts/check_protected_policies.py"', content)
        self.assertIn('python3 "$TRUSTED_GATE"', content)
        self.assertIn("python3 .github/scripts/validate_release_policy_contracts.py", content)
        self.assertNotIn("SPLINED_POLICY_REVIEW_TOKEN", content)
        for retired in (
            "SPLINED-POLICY-APPROVE", "SPLINED-POLICY-REVOKE",
            "pull_request_target", "api.github.com",
        ):
            self.assertNotIn(retired, content + gate)
        self.assertFalse((ROOT / ".github/workflows/canonical-policy-owner-review.yml").exists())
        self.assertNotIn("continue-on-error: true\n    steps:\n      - uses: actions/checkout@", content.split("  policy-review:", 1)[1].split("  webgui:", 1)[0])


if __name__ == "__main__":
    unittest.main()
