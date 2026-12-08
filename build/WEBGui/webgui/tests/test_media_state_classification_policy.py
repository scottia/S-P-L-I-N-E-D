from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from webgui.media_state_policy import (
    POLICY_FILENAME,
    classify_media_state,
    database_monitor_presentation,
    editable_policy_path,
    media_state_policy,
    validate_media_state_policy,
)


class MediaStateClassificationPolicyTests(unittest.TestCase):
    def test_editable_policy_uses_configured_credential_directory(self) -> None:
        with tempfile.TemporaryDirectory() as raw_root:
            root = Path(raw_root)
            config_file = root / "config.toml"
            config_file.write_text(
                '[credentials]\ncredential_dir = "private-credentials"\n',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"SPLINED_CONFIG": str(config_file)}, clear=False):
                self.assertEqual(
                    editable_policy_path(),
                    root / "private-credentials" / POLICY_FILENAME,
                )

    def test_artist_name_priority_and_forbidden_colors_are_shared_policy(self) -> None:
        policy = media_state_policy()

        self.assertEqual(
            classify_media_state(
                "artist", {"missing_artist_art", "embedding_issues", "albums_remaining"}
            )["color_name"],
            "red",
        )
        self.assertEqual(
            classify_media_state(
                "artist", {"embedding_issues", "albums_remaining", "opposing_override"}
            )["color_name"],
            "red",
        )
        self.assertEqual(
            classify_media_state("artist", {"albums_remaining", "opposing_override"})[
                "color_name"
            ],
            "red",
        )
        self.assertEqual(
            policy["artist"]["forbidden_name_colors"],
            ["white", "dark_grey", "orange", "gold", "blue"],
        )


    def test_album_red_incomplete_error_and_override_presentation_is_complete(self) -> None:
        policy = media_state_policy()

        self.assertEqual(
            classify_media_state("album", {"missing_art"})["color_name"], "yellow"
        )
        self.assertEqual(
            classify_media_state("album", {"incomplete_tracks"})["color_name"], "red"
        )
        self.assertEqual(
            classify_media_state("album", {"missing_art", "opposing_override"})[
                "color_name"
            ],
            "dark_grey",
        )
        self.assertEqual(policy["album"]["red_definition"], "Incomplete / Error")
        self.assertEqual(
            classify_media_state("artist", {"missing_artist_art"})["label"],
            "Missing Artist or Album Art",
        )
        self.assertEqual(
            classify_media_state("album", {"incomplete_tracks"})["label"],
            "Incomplete / Error",
        )
        self.assertNotIn("override_presentation", policy)
        frames = {rule["condition"]: rule for rule in policy["album"]["card_frames"]}
        self.assertEqual(frames["opposing_override"]["banner"], "override")
        self.assertTrue(frames["opposing_override"]["grayscale_thumbnail"])
        self.assertEqual(frames["pending_artwork"]["colors"], ["blue"])
        self.assertEqual(frames["pending_artwork"]["detail"], "Pending Artwork")
        self.assertTrue(all("red" not in rule["colors"] for rule in frames.values()))


    def test_policy_supports_standalone_and_optional_cross_client_evidence(self) -> None:
        self.assertEqual(classify_media_state("artist", set())["ui_status_key"], "")
        self.assertEqual(
            classify_media_state("album", {"processed"})["ui_status_key"], "processed"
        )
        self.assertEqual(
            classify_media_state("artist", {"opposing_override"})["ui_status_key"],
            "",
        )
        self.assertEqual(
            classify_media_state("album", {"opposing_override"})["ui_status_key"],
            "overridden",
        )

    def test_names_never_fall_back_to_white(self) -> None:
        policy = media_state_policy()
        self.assertEqual(policy["policy_id"], "splined-media-state-v2")
        self.assertNotIn("unprocessed", policy["ui_status_colors"])
        self.assertEqual(classify_media_state("artist", set())["color_name"], "")
        self.assertEqual(classify_media_state("album", set())["color_name"], "")
        self.assertIn("white", policy["artist"]["forbidden_name_colors"])
        self.assertIn("white", policy["album"]["forbidden_name_colors"])

    def test_presentation_order_is_configurable_but_functional_inventory_is_not(self) -> None:
        canonical = media_state_policy()
        for scope, key in (
            ("artist", "ranked_states"),
            ("album", "ranked_name_states"),
            ("album", "status_dots"),
        ):
            changed = json.loads(json.dumps(canonical))
            changed[scope][key][0], changed[scope][key][1] = (
                changed[scope][key][1], changed[scope][key][0]
            )
            with self.subTest(scope=scope, key=key):
                validate_media_state_policy(changed)

        customized = json.loads(json.dumps(canonical))
        customized["colors"]["red"] = "#ab1234"
        customized["artist"]["ranked_states"][1]["label"] = "Existing local description"
        self.assertEqual(
            validate_media_state_policy(customized)["colors"]["red"], "#ab1234"
        )

        missing = json.loads(json.dumps(canonical))
        missing["artist"]["ranked_states"].pop()
        with self.assertRaisesRegex(ValueError, "functional condition inventory"):
            validate_media_state_policy(missing)

    def test_blue_dot_is_auxiliary_without_requiring_legacy_metadata(self) -> None:
        canonical = media_state_policy()
        wrong = json.loads(json.dumps(canonical))
        wrong["album"]["status_dots"][-1]["auxiliary"] = False
        with self.assertRaisesRegex(ValueError, "auxiliary"):
            validate_media_state_policy(wrong)

        legacy = json.loads(json.dumps(canonical))
        legacy["album"]["status_dots"][-1].pop("auxiliary", None)
        self.assertEqual(
            validate_media_state_policy(legacy)["album"]["status_dots"][-1]["color"],
            "blue",
        )

    def test_database_monitor_uses_policy_labels_and_colors(self) -> None:
        self.assertEqual(
            database_monitor_presentation("current", "current"),
            {
                "backend": "current",
                "health": "current",
                "text": "Current",
                "description": "Current",
                "color_name": "green",
                "color": "#32dda0",
                "poll_seconds": 180,
            },
        )
        broken = database_monitor_presentation("postgres", "broken")
        self.assertEqual(broken["text"], "Postgres")
        self.assertEqual(broken["color_name"], "red")
        self.assertEqual(broken["poll_seconds"], 180)
