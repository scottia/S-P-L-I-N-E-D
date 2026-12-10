"""Enforce functional/presentation separation at both client boundaries."""
import json
import unittest
from copy import deepcopy
from pathlib import Path

from validate_release_policy_contracts import validate_media_state_policy

ROOT = Path(__file__).resolve().parents[2]


class MediaStateRenderingContracts(unittest.TestCase):
    def test_functional_policy_and_settings_contract_ship_to_both_clients(self):
        rust = (ROOT / "build/Windows/src/media_state_policy.rs").read_text(encoding="utf-8")
        python = (ROOT / "build/WEBGui/webgui/media_state_policy.py").read_text(encoding="utf-8")
        manifest = (ROOT / "build/WEBGui/Dockerfile").read_text(encoding="utf-8")
        self.assertIn('include_str!("../../../schema/media-state-classification.json")', rust)
        self.assertRegex(
            (ROOT / "build/Windows/src/media_classification_settings.rs").read_text(encoding="utf-8"),
            r'include_str!\s*\(\s*"(?:\.\./){3}schema/media-classification-settings\.json"\s*,?\s*\)',
        )
        self.assertIn('source_root() / "schema" / "media-state-classification.json"', python)
        self.assertIn(
            "media-classification-settings.json",
            (ROOT / "build/WEBGui/webgui/media_classification_settings.py").read_text(encoding="utf-8"),
        )
        self.assertIn("schema/media-state-classification.json", manifest)
        self.assertIn("schema/media-classification-settings.json", manifest)

    def test_rev5_defaults_are_the_presentation_authority(self):
        contract = json.loads(
            (ROOT / "schema/media-classification-settings.json").read_text(encoding="utf-8")
        )
        defaults = contract["defaults"]
        self.assertEqual(contract["config_version"], 5)
        self.assertEqual(set(contract["non_rankable_kinds"]), {"banner", "dot", "override"})
        self.assertEqual(
            [
                defaults["ranks"][key]
                for key in (
                    "artist_missing_art", "album_name_override", "album_name_missing_art",
                    "album_name_mismatched", "album_name_comp_pending", "album_name_cover_present",
                    "album_name_error", "artist_complete",
                )
            ],
            list(range(1, 9)),
        )
        self.assertEqual(
            [
                defaults["ranks"][key]
                for key in ("comp_default", "comp_mismatched", "comp_error", "comp_complete")
            ],
            [1, 2, 3, 4],
        )
        sharing_only = [
            row["key"]
            for group in contract["groups"]
            for row in group["rows"]
            if row.get("sharing_only")
        ]
        self.assertEqual(
            sharing_only,
            ["override", "dot_override", "frame_override", "comp_override"],
        )
        self.assertEqual(defaults["colors"]["comp_default"], ["#FB46EC"])
        self.assertEqual(defaults["types"]["album_name_comp_pending"], "COMP")
        self.assertTrue(defaults["enabled"]["dot_animated_webp"])
        self.assertFalse(defaults["sharing_enabled"])

    def test_media_state_validator_does_not_hard_code_presentation_order(self):
        policy = json.loads(
            (ROOT / "schema/media-state-classification.json").read_text(encoding="utf-8")
        )
        for scope, key in (
            ("artist", "ranked_states"),
            ("album", "ranked_name_states"),
            ("album", "status_dots"),
        ):
            with self.subTest(scope=scope, rules=key):
                candidate = deepcopy(policy)
                candidate[scope][key].reverse()
                result = validate_media_state_policy(candidate)
                self.assertEqual(result[scope][key], list(reversed(policy[scope][key])))

    def test_no_theme_override_of_library_names(self):
        slint = (ROOT / "build/Windows/ui/app.slint").read_text(encoding="utf-8")
        css = (ROOT / "build/WEBGui/webgui/static/app.css").read_text(encoding="utf-8")
        self.assertRegex(
            slint,
            r'text: root\.item\.primary;\s*color: root\.item\.status-color == transparent\s*'
            r'\? \(root\.item\.kind == "album" \|\| root\.item\.kind == "album-child" '
            r'\|\| root\.item\.kind == "fallback-album" \? AppTheme\.foreground '
            r': AppTheme\.secondary-foreground\) : root\.item\.status-color;',
        )
        self.assertNotIn('root.item.status == "Unprocessed" || root.item.status == "All"', slint)
        self.assertNotIn("data-media-status=unprocessed] .row-copy strong", css)
        self.assertIn("color:var(--status-color)", css)
        self.assertIn("color:var(--status-color-light)", css)


if __name__ == "__main__":
    unittest.main()
