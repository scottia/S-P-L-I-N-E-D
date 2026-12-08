from __future__ import annotations

import os
import tempfile
import time
import tomllib
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import splined
from webgui.runtime import Runtime

REPOSITORY = Path(__file__).resolve().parents[4]


def load_example(relative: str) -> dict:
    with (REPOSITORY / relative).open("rb") as handle:
        return tomllib.load(handle)


class ConfigV5ParityTests(unittest.TestCase):
    def test_webgui_creates_separate_persistent_and_temporary_cache_roots(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_file = root / "config" / "config.toml"
            config = load_example("build/WEBGui/docker/config.example.toml")
            library = root / "music"
            library.mkdir()
            config["library"]["music_library"] = str(library)
            config["scan"]["cache_dir"] = str(root / "persistent")
            config["scan"]["temporary_cache_dir"] = str(root / "temporary")
            config["scan"]["log_dir"] = str(root / "logs")
            runtime = Runtime(config_file, object(), config)
            try:
                self.assertEqual(runtime.cache, root / "persistent")
                self.assertEqual(runtime.temporary_cache, root / "temporary")
                self.assertTrue(runtime.cache.is_dir())
                self.assertTrue(runtime.temporary_cache.is_dir())
            finally:
                runtime.close()

    def test_changing_temporary_cache_closes_old_session_and_rebinds_owner(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_file = root / "config" / "config.toml"
            config = load_example("build/WEBGui/docker/config.example.toml")
            library = root / "music"
            library.mkdir()
            config["library"]["music_library"] = str(library)
            config["scan"]["cache_dir"] = str(root / "persistent")
            config["scan"]["temporary_cache_dir"] = str(root / "temporary-one")
            config["scan"]["log_dir"] = str(root / "logs")
            runtime = Runtime(config_file, object(), config)
            try:
                old_session = runtime.temporary_files.session_workspace("web-images")
                (old_session / ("a" * 64 + ".png")).write_bytes(b"fixture")
                replacement = deepcopy(config)
                replacement["scan"]["temporary_cache_dir"] = str(
                    root / "temporary-two"
                )
                runtime.save_settings(replacement)
                self.assertFalse(old_session.exists())
                self.assertEqual(runtime.temporary_files.root, root / "temporary-two")
                self.assertTrue(
                    runtime.temporary_files.session_workspace("web-images").is_dir()
                )
            finally:
                runtime.close()

    def test_none_verbosity_disables_runtime_log_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_file = root / "config" / "config.toml"
            config = load_example("build/WEBGui/docker/config.example.toml")
            config["verbosity"] = "none"
            config["scan"]["log_dir"] = str(root / "logs")
            splined.validate_config_v5(config)
            self.assertEqual(splined.logging_verbosity(config), "none")
            self.assertIsNone(splined.init_debug_log(config_file, config))
            self.assertFalse((root / "logs").exists())

    def test_runtime_logs_preserve_other_live_invocations(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_file = root / "config" / "config.toml"
            config = load_example("build/WEBGui/docker/config.example.toml")
            config["verbosity"] = "debug"
            config["scan"]["log_dir"] = str(root / "logs")
            config["logging"]["retention_days"] = 14
            with (patch.object(splined.time, "strftime", return_value="same-tick"),
                  patch.object(splined.time, "time_ns", return_value=123)):
                first = splined.init_debug_log(config_file, config)
                second = splined.init_debug_log(config_file, config)
            self.assertIsNotNone(first)
            assert first is not None
            try:
                self.assertIsNotNone(second)
                assert second is not None
                self.assertNotEqual(first, second)
                self.assertTrue(first.is_file())
                self.assertTrue(second.is_file())
                expired = root / "logs" / "run" / "expired.log"
                expired.write_text("expired", encoding="utf-8")
                old = time.time() - 15 * 86_400
                expired.touch()
                os.utime(expired, (old, old))
                third = splined.init_debug_log(config_file, config)
                self.assertIsNotNone(third)
                assert third is not None
                self.assertTrue(first.is_file())
                self.assertTrue(second.is_file())
                self.assertTrue(third.is_file())
                self.assertFalse(expired.exists())
            finally:
                splined._close_runtime_log()

    def test_blank_artist_art_directory_uses_persistent_cache_itself(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_file = root / "config" / "config.toml"
            config = load_example("build/WEBGui/docker/config.example.toml")
            cache = root / "preferred-images"
            config["scan"]["cache_dir"] = str(cache)
            config["scan"]["shared_artist_art_dir"] = ""
            self.assertEqual(
                splined.runtime_artist_art_dir(config_file, config),
                cache,
            )
            selected = root / "my-va-and-ost-images"
            config["scan"]["shared_artist_art_dir"] = str(selected)
            self.assertEqual(
                splined.runtime_artist_art_dir(config_file, config),
                selected,
            )

    def test_optional_scan_folder_falls_back_to_music_library(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config_file = root / "config" / "config.toml"
            config = load_example("build/WEBGui/docker/config.example.toml")
            library = root / "music"
            config["library"]["music_library"] = str(library)
            config["scan"]["scan_library_dir"] = ""
            self.assertEqual(
                splined.resolve_scan_root(config_file, config, None),
                (library, library),
            )
            config["scan"]["scan_library_dir"] = str(root / "narrow-scan")
            config["scan"]["scan_mode"] = False
            self.assertEqual(
                splined.resolve_scan_root(config_file, config, None),
                (library, library),
            )

    def test_runtime_log_redaction_removes_credentials_and_bearer_values(self) -> None:
        secret = "do-not-log-this-token"
        samples = (
            f'Authorization: Bearer {secret}',
            f'{{"access_token": "{secret}"}}',
            f"client_secret={secret}",
            f"client_key={secret}",
            f"oauth_token_secret={secret}",
        )
        for sample in samples:
            with self.subTest(sample=sample.split(":", 1)[0]):
                redacted = splined._redact_log_message(sample)
                self.assertNotIn(secret, redacted)
                self.assertIn("[REDACTED]", redacted)

    def test_active_runtime_examples_validate_as_v5(self) -> None:
        for relative in (
            "build/Windows/config.example.toml",
            "build/WEBGui/docker/config.example.toml",
        ):
            with self.subTest(relative=relative):
                config = load_example(relative)
                self.assertEqual(config["config_version"], 5)
                splined.validate_config_v5(config)

    def test_index_metadata_reader_bound_is_explicit_and_portable(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        self.assertEqual(config["scan"]["index_metadata_readers"], 16)
        for readers in (1, 16, 32):
            with self.subTest(readers=readers):
                config["scan"]["index_metadata_readers"] = readers
                splined.validate_config_v5(config)
        for readers in (0, 33):
            with self.subTest(readers=readers):
                config["scan"]["index_metadata_readers"] = readers
                with self.assertRaisesRegex(
                    splined.SplinedError, "index_metadata_readers"
                ):
                    splined.validate_config_v5(config)

    def test_large_album_deferral_threshold_is_explicit_and_disableable(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        self.assertEqual(config["scan"]["index_large_album_track_threshold"], 100)
        for threshold in (0, 100, 10000):
            with self.subTest(threshold=threshold):
                config["scan"]["index_large_album_track_threshold"] = threshold
                splined.validate_config_v5(config)
        config["scan"]["index_large_album_track_threshold"] = 10001
        with self.assertRaisesRegex(
            splined.SplinedError, "index_large_album_track_threshold"
        ):
            splined.validate_config_v5(config)

    def test_upscale_percentage_is_a_ceiling_not_an_all_or_nothing_gate(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        config["output"]["upscale_below_ideal"] = True
        config["output"]["upscale_max_percent"] = 200
        width, height, operations = splined.project_dimensions(600, 900, config)
        self.assertEqual((width, height), (1200, 1800))
        self.assertTrue(operations["upscaled"])
        self.assertTrue(operations["upscale_limited"])
        self.assertEqual(operations["upscale_percent"], 200)

    def test_fixed_provider_filenames_ignore_legacy_overrides(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        config["credentials"] = {"credential_dir": "private"}
        config["fanarttv"] = {"credential_file": "outside.json"}
        config["lastfm"] = {"credential_file": "outside.json"}
        config["musicbrainz"] = {"token_file": "outside.json"}
        config_file = Path("portable") / "config" / "config.toml"

        self.assertEqual(
            splined.credential_file(config_file, config, "fanarttv"),
            (config_file.parent / "private").resolve() / "fanarttv.json",
        )
        self.assertEqual(
            splined.credential_file(config_file, config, "lastfm"),
            (config_file.parent / "private").resolve() / "lastfm.json",
        )
        self.assertEqual(
            splined.credential_file(config_file, config, "musicbrainz"),
            (config_file.parent / "private").resolve() / "musicbrainz.json",
        )

    def test_source_override_uses_only_adjacent_lower_fallback(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        policy = config["source_policies"]["discogs"]
        policy["source_override"] = True
        policy["minimum_range_type"] = "Ideal"
        policy["allow_below_minimum_fallback"] = True

        self.assertEqual(
            splined.source_policy_decision(config, "discogs", 1500, 1500)[0],
            "fallback",
        )
        self.assertEqual(
            splined.source_policy_decision(config, "discogs", 900, 900)[0],
            "reject",
        )
        self.assertEqual(
            splined.source_policy_decision(config, "discogs", 1800, 1800)[0],
            "accept",
        )

    def test_source_override_applies_advanced_constraints_and_primary_metadata(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        policy = config["source_policies"]["discogs"]
        policy.update(
            {
                "source_override": True,
                "minimum_short_side": 1000,
                "maximum_short_side": 2000,
                "minimum_width": 1200,
                "minimum_height": 1000,
                "primary_image_only": True,
            }
        )

        self.assertEqual(
            splined.source_policy_decision(config, "discogs", 1199, 1500)[0],
            "reject",
        )
        self.assertEqual(
            splined.source_policy_decision(config, "discogs", 1500, 1500)[0],
            "accept",
        )
        self.assertFalse(splined.reference_allowed(config, "discogs", False))
        self.assertTrue(splined.reference_allowed(config, "discogs", True))

    def test_strict_override_supersedes_source_range_authority(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        policy = config["source_policies"]["amazon"]
        policy.update(
            {
                "strict_override": True,
                "source_override": True,
                "minimum_range_type": "Ideal",
                "minimum_short_side": 2000,
            }
        )
        self.assertEqual(
            splined.source_policy_decision(config, "amazon", 1200, 1200)[0],
            "accept",
        )
        self.assertTrue(splined.source_policy(config, "amazon")["strict_override"])

    def test_small_front_references_survive_until_decoded_candidate_policy(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        reference = splined.Ref(
            "discogs",
            "manual-review",
            "https://example.invalid/front.jpg",
            front=True,
            width=500,
            height=500,
        )

        retained, diagnostics = splined.filter_download_references(
            [reference], config
        )

        self.assertEqual(retained, [reference])
        self.assertEqual(diagnostics, [])
        self.assertEqual(
            splined.source_policy_decision(config, "discogs", 500, 500)[0],
            "reject",
        )

    def test_non_front_reference_is_still_rejected_before_download(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        reference = splined.Ref(
            "discogs",
            "back-cover",
            "https://example.invalid/back.jpg",
            front=False,
            width=1800,
            height=1800,
        )

        retained, diagnostics = splined.filter_download_references(
            [reference], config
        )

        self.assertEqual(retained, [])
        self.assertEqual(len(diagnostics), 1)
        self.assertIn("not primary/front", diagnostics[0][1])

    def test_disabled_provider_is_removed_without_erasing_policy(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        config["source_policies"]["fanarttv"]["enabled"] = False
        sources = splined.resolve_sources(config, None, None, [])
        self.assertNotIn("fanarttv", sources)
        self.assertEqual(
            config["source_policies"]["fanarttv"]["minimum_range_type"],
            "LowerRange",
        )

    def test_v4_compatibility_migration_adds_v5_sections(self) -> None:
        config = {
            "config_version": 4,
            "mode": "read",
            "verbosity": "info",
            "credentials": {"credential_dir": "/credentials"},
        }
        migrated = splined.migrate_v4_config(config)
        self.assertEqual(migrated["config_version"], 5)
        self.assertIn("source_policies", migrated)
        self.assertIn("logging", migrated)
        self.assertIn("history", migrated)
        self.assertEqual(
            migrated["aisplined"],
            {
                "enabled": False,
                "endpoint": "",
                "minimum_short_side": 600,
                "allow_below_minimum_override": False,
            },
        )

    def test_aisplined_is_canonical_and_disabled(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        self.assertIn("aisplined", config)
        self.assertNotIn("splineai", config)
        self.assertEqual(
            splined.aisplined_settings(config),
            {
                "enabled": False,
                "endpoint": "",
                "minimum_short_side": 600,
                "allow_below_minimum_override": False,
            },
        )

    def test_legacy_splineai_alias_remains_compatible(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        config["splineai"] = config.pop("aisplined")
        splined.validate_config_v5(config)
        self.assertEqual(
            splined.aisplined_settings(config),
            {
                "enabled": False,
                "endpoint": "",
                "minimum_short_side": 600,
                "allow_below_minimum_override": False,
            },
        )

    def test_matching_canonical_and_legacy_tables_are_not_merged(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        config["splineai"] = dict(config["aisplined"])
        splined.validate_config_v5(config)
        self.assertEqual(splined.aisplined_settings(config), config["aisplined"])

    def test_conflicting_canonical_and_legacy_tables_fail_clearly(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        config["splineai"] = {"enabled": True, "endpoint": ""}
        with self.assertRaisesRegex(splined.SplinedError, "disagree"):
            splined.validate_config_v5(config)

    def test_aisplined_types_are_validated_without_activating_ai(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        config["aisplined"]["endpoint"] = 7
        with self.assertRaisesRegex(splined.SplinedError, "endpoint must be a string"):
            splined.validate_config_v5(config)

    def test_aisplined_floor_and_override_are_validated(self) -> None:
        config = load_example("build/WEBGui/docker/config.example.toml")
        config["aisplined"]["minimum_short_side"] = 0
        with self.assertRaisesRegex(splined.SplinedError, "greater than zero"):
            splined.validate_config_v5(config)
        config["aisplined"]["minimum_short_side"] = 600
        config["aisplined"]["allow_below_minimum_override"] = "yes"
        with self.assertRaisesRegex(splined.SplinedError, "true or false"):
            splined.validate_config_v5(config)

    def test_musicbrainz_options_and_unknown_fields_survive_atomic_update(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "musicbrainz.json"
            original = {
                "client_id": "fixture-client",
                "refresh_token": "fixture-refresh",
                "future_field": {"keep": True},
                "options": {
                    "retry_max": 8,
                    "min_delay": 1.25,
                    "recording_timeout": 11,
                },
            }
            splined.save_json_atomic(path, original)
            loaded = splined.load_json(path, "MusicBrainz")
            loaded["access_token"] = "fixture-access"
            splined.save_json_atomic(path, loaded)
            saved = splined.load_json(path, "MusicBrainz")
            self.assertEqual(saved["refresh_token"], "fixture-refresh")
            self.assertEqual(saved["options"], original["options"])
            self.assertEqual(saved["future_field"], {"keep": True})


if __name__ == "__main__":
    unittest.main()
