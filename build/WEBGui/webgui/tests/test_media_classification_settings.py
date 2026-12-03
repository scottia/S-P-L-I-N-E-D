import unittest

from webgui.media_classification_settings import (
    NEUTRAL,
    contract,
    defaults,
    apply_import,
    export_spl,
    import_spl,
    move_rank,
    normalize,
    presentation,
    ranked_choice,
)


def test_rev3_contract_has_exact_surface_and_nonrankable_rules():
    value = defaults()
    assert len(value["enabled"]) == 35
    assert len(value["banners"]) == 6
    assert len(value["disabled"]) == 5
    assert value["ranks"]["comp_complete"] == 4
    assert "comp_override" not in value["ranks"]
    assert not any(key.startswith("dot_") for key in value["ranks"])
    assert contract()["non_rankable_kinds"] == ["banner", "dot", "override"]


def test_comp_green_rank_four_can_move_to_five_and_change_result():
    value = defaults()
    evidence = {"comp_complete", "comp_error"}
    assert ranked_choice(value, evidence, "comp_override") == "comp_complete"
    value = move_rank(value, "comp_complete", 5)
    assert value["ranks"]["comp_complete"] == 5
    assert ranked_choice(value, evidence, "comp_override") == "comp_error"


def test_override_visibility_needs_sharing_and_keeps_saved_evidence_preferences():
    value = defaults()
    evidence = {"album_name_default", "album_name_override"}
    assert ranked_choice(value, evidence, "album_name_override") == "album_name_default"
    value["sharing_enabled"] = True
    assert ranked_choice(value, evidence, "album_name_override") == "album_name_override"
    value["sharing_enabled"] = False
    assert normalize(value)["enabled"]["album_name_override"] is True


def test_disable_color_is_presentation_only_and_theme_aware():
    value = defaults()
    saved = value["colors"]["artist_default"][:]
    value["disabled"]["artist_name"] = True
    assert presentation(value, "artist_default", "artist_name", theme="dark") == [NEUTRAL["dark"]]
    assert presentation(value, "artist_default", "artist_name", theme="light") == [NEUTRAL["light"]]
    assert value["colors"]["artist_default"] == saved


def test_portable_spl_round_trip_is_versioned_non_json_and_secret_free():
    value = defaults()
    value["colors"]["artist_default"] = ["#123456"]
    config = {
        "mode": "read",
        "library": {"music_library": "/private/music", "ignored_subs": ["Booklets"]},
        "database": {"url": "postgresql://secret"},
        "credentials": {"credential_dir": "/secrets"},
        "output": {"embedded_thumbnail_size": 1200},
        "sources": {"cover_sources": ["deezer", "itunes"]},
        "media_classification": value,
        "webgui_ui": {
            "appearance": "Chalk",
            "workspace_mode": 1,
            "library_view": "albums",
            "auto_scan_enabled": True,
            "status_filters": ["complete", "incomplete"],
            "artwork_editing_expanded": False,
            "enhancement": {"wheel_hue_shift_degrees": 42},
            "source_preferences": {"selected_source_name": "deezer"},
            "backup_directory": "/private/backups",
        },
    }
    text = export_spl(config)
    assert text.startswith("SPLINED-SETTINGS/1\n")
    assert not text.lstrip().startswith("{")
    assert "credential" not in text.lower()
    assert "postgresql://secret" not in text
    assert "music_library" not in text
    assert "credential_dir" not in text
    assert "configuration_path" not in text
    assert "/private/backups" not in text
    imported = import_spl(text)
    assert imported["config"]["media_classification"]["colors"]["artist_default"] == ["#123456"]
    assert imported["config"]["sources"]["cover_sources"] == ["deezer", "itunes"]
    assert imported["interface"]["appearance"] == "Chalk"
    assert imported["interface"]["workspace_mode"] == 1
    assert imported["interface"]["library_view"] == "albums"
    assert imported["interface"]["auto_scan_enabled"] is True
    assert imported["interface"]["status_filters"] == ["complete", "incomplete"]
    assert imported["interface"]["artwork_editing_expanded"] is False
    assert imported["interface"]["enhancement"]["wheel_hue_shift_degrees"] == 42
    local = apply_import(config, imported)
    assert local["library"]["music_library"] == "/private/music"
    assert local["database"]["url"] == "postgresql://secret"
    assert local["output"]["embedded_thumbnail_size"] == 1200
    assert local["webgui_ui"]["backup_directory"] == "/private/backups"


def test_portable_spl_rejects_local_interface_fields():
    text = "SPLINED-SETTINGS/1\nconfig_version = 5\n[config]\n[interface]\nbackup_directory = '/private'\n"
    try:
        import_spl(text)
    except ValueError as error:
        assert "unsupported interface field" in str(error)
    else:
        raise AssertionError("local interface path was accepted")


def test_portable_spl_rejects_malformed_or_unknown_classification_values():
    bad_type = "SPLINED-SETTINGS/1\nconfig_version = 5\n[config.media_classification]\nversion = 1\nsharing_enabled = 'false'\n"
    try:
        import_spl(bad_type)
    except ValueError as error:
        assert "must be boolean" in str(error)
    else:
        raise AssertionError("malformed sharing value was accepted")

    unknown = "SPLINED-SETTINGS/1\nconfig_version = 5\n[config.media_classification]\nversion = 1\n[config.media_classification.colors]\ninjected = ['#123456']\n"
    try:
        import_spl(unknown)
    except ValueError as error:
        assert "unknown colors key" in str(error)
    else:
        raise AssertionError("unknown classification key was accepted")


def load_tests(loader, tests, pattern):
    """Register the functional cases with Workflow 20's unittest runner."""
    del loader, tests, pattern
    return unittest.TestSuite(
        unittest.FunctionTestCase(case)
        for case in (
            test_rev3_contract_has_exact_surface_and_nonrankable_rules,
            test_comp_green_rank_four_can_move_to_five_and_change_result,
            test_override_visibility_needs_sharing_and_keeps_saved_evidence_preferences,
            test_disable_color_is_presentation_only_and_theme_aware,
            test_portable_spl_round_trip_is_versioned_non_json_and_secret_free,
            test_portable_spl_rejects_local_interface_fields,
            test_portable_spl_rejects_malformed_or_unknown_classification_values,
        )
    )
