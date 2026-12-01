from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from webgui.media_state_policy import (
    DEFAULT_RED_STATUS,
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
        default = DEFAULT_RED_STATUS if "unprocessed" in media_state_policy()["ui_status_colors"] else ""
        self.assertEqual(classify_media_state("artist", set())["ui_status_key"], default)
        self.assertEqual(
            classify_media_state("album", {"processed"})["ui_status_key"], "processed"
        )
        self.assertEqual(
            classify_media_state("artist", {"opposing_override"})["ui_status_key"],
            default,
        )
        self.assertEqual(
            classify_media_state("album", {"opposing_override"})["ui_status_key"],
            "overridden",
        )

    def test_names_never_fall_back_to_white(self) -> None:
        policy = media_state_policy()
        self.assertEqual(policy["policy_id"], "splined-media-state-v2")
        color = policy["ui_status_colors"].get("unprocessed", "")
        self.assertIn(color, ("", "red"))
        self.assertEqual(classify_media_state("artist", set())["color_name"], color)
        self.assertEqual(classify_media_state("album", set())["color_name"], color)
        self.assertIn("white", policy["artist"]["forbidden_name_colors"])
        self.assertIn("white", policy["album"]["forbidden_name_colors"])

    def test_staged_default_red_policy_executes_each_rank_without_default_dots(self) -> None:
        fixture = json.loads(json.dumps(media_state_policy()))
        if DEFAULT_RED_STATUS not in fixture["ui_status_colors"]:
            fixture["ui_status_colors"].update(unprocessed="red", defaultRed="red")
            for scope, key in (("artist", "ranked_states"), ("album", "ranked_name_states")):
                fixture[scope][key].append({
                    "condition": "default", "key": "default", "ui_status_key": DEFAULT_RED_STATUS,
                    "color": "red", "label": "Default Red",
                })
        validated = validate_media_state_policy(fixture)
        with patch("webgui.media_state_policy.media_state_policy", return_value=validated):
            for scope, ranks in (
                ("artist", ("albums_remaining", "missing_artist_art", "embedding_issues",
                            "all_albums_complete_or_overridden")),
                ("album", ("opposing_override", "incomplete_tracks", "missing_art",
                           "embedding_issues", "processed", "tracks_complete")),
            ):
                for i, condition in enumerate(ranks):
                    result = classify_media_state(scope, ranks[i:])
                    self.assertEqual(result, classify_media_state(scope, [condition]))
                    self.assertNotEqual(result["key"], "default")
                default = classify_media_state(scope, ["unprocessed", "animated_webp"])
                self.assertEqual(default["ui_status_key"], DEFAULT_RED_STATUS)
                self.assertEqual(default["color_name"], "red")
        self.assertNotIn("default", [dot["condition"] for dot in validated["album"]["status_dots"]])
        del fixture["album"]["ranked_name_states"][-1]
        with self.assertRaisesRegex(ValueError, "ranking"):
            validate_media_state_policy(fixture)

    def test_saved_policy_rank_and_dot_order_cannot_silently_drift(self) -> None:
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
            error = "status-dot order" if key == "status_dots" else "ranking"
            with self.subTest(scope=scope, key=key):
                with self.assertRaisesRegex(ValueError, error):
                    validate_media_state_policy(changed)

        customized = json.loads(json.dumps(canonical))
        customized["colors"]["red"] = "#ab1234"
        customized["artist"]["ranked_states"][1]["label"] = "Existing local description"
        self.assertEqual(
            validate_media_state_policy(customized)["colors"]["red"], "#ab1234"
        )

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
