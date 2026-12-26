"""Validate the protected repository contract independently of the v4 client defaults.

Preserved from the dev WebGUI validator at d4b0192. No runtime or database access.
"""
from __future__ import annotations

import json
from pathlib import Path

DEFAULT_POLICY = Path(__file__).resolve().parents[2] / "schema" / "comp-report-policy.json"
CURRENT_POLICY_ID = "splined-comp-report-v1"


def _integer(value: object, name: str, minimum: int, maximum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be from {minimum} through {maximum}")
    return value


def validate_comp_report_policy(value: object) -> dict:
    if not isinstance(value, dict):
        raise ValueError("COMP report policy must be a JSON object")
    if int(value.get("schema_version", 0)) != 1:
        raise ValueError("unsupported COMP report policy schema_version")
    if str(value.get("policy_id", "")) != CURRENT_POLICY_ID:
        raise ValueError(f"policy_id must be {CURRENT_POLICY_ID}")
    classification = json.loads(DEFAULT_POLICY.read_text(encoding="utf-8"))["classification"]
    previous = {
        **classification,
        "opposing_transitions": [
            rule for rule in classification["opposing_transitions"]
            if (rule["current"], rule["opposing"]) != ("blue", "green")
        ],
    }
    if "classification" not in value or value["classification"] == previous:
        value = {**value, "classification": classification}
    if value["classification"] != classification:
        raise ValueError("COMP classification differs from owner policy")

    artist = value.get("artist_identity")
    if not isinstance(artist, dict) or artist.get("selected_artist_precedence") is not True:
        raise ValueError("selected Artist precedence is required")
    separators = artist.get("credit_separators")
    if not isinstance(separators, list) or not separators or any(
        not isinstance(item, str) or not item for item in separators
    ):
        raise ValueError("artist_identity.credit_separators are required")
    normalization = artist.get("normalization")
    if not isinstance(normalization, dict):
        raise ValueError("artist_identity.normalization is required")
    for flag in ("case_fold", "unicode_nfkd", "collapse_whitespace"):
        if normalization.get(flag) is not True:
            raise ValueError(f"artist_identity.normalization.{flag} must be true")
    local = artist.get("local_artist_alias")
    remote = artist.get("musicbrainz_artist_search")
    if not isinstance(local, dict) or not isinstance(remote, dict):
        raise ValueError("local and MusicBrainz Artist matching rules are required")
    _integer(local.get("minimum_score"), "local Artist minimum_score", 1, 100)
    _integer(local.get("exact_score"), "local Artist exact_score", 1, 100)
    _integer(local.get("limit"), "local Artist limit", 1, 100)
    if remote.get("enabled") is not True:
        raise ValueError("MusicBrainz Artist-name recovery must be enabled")
    _integer(remote.get("minimum_score"), "MusicBrainz Artist minimum_score", 1, 100)
    _integer(remote.get("limit"), "MusicBrainz Artist limit", 1, 25)

    recording = value.get("recording_search")
    if not isinstance(recording, dict):
        raise ValueError("recording_search is required")
    for key in (
        "minimum_score",
        "exact_recording_score",
        "related_work_score",
        "maximum_non_exact_score",
    ):
        _integer(recording.get(key), f"recording_search.{key}", 1, 100)
    _integer(recording.get("limit"), "recording_search.limit", 1, 100)
    _integer(recording.get("detail_lookup_limit"), "recording_search.detail_lookup_limit", 0, 25)

    grouping = value.get("result_grouping")
    if not isinstance(grouping, dict) or grouping.get("official_releases_only") is not True:
        raise ValueError("official release grouping is required")
    bands = grouping.get("percentage_bands")
    if not isinstance(bands, list) or not bands or any(
        not isinstance(item, int) or not 1 <= item <= 100 for item in bands
    ) or bands != sorted(set(bands), reverse=True):
        raise ValueError("result_grouping.percentage_bands must be unique and descending")
    order = grouping.get("release_family_order")
    required_order = {"album", "single", "ep", "soundtrack", "compilation", "broadcast", "other"}
    if not isinstance(order, list) or set(order) != required_order:
        raise ValueError("result_grouping.release_family_order is incomplete")

    existing = value.get("existing_artwork")
    batch = value.get("batch")
    coordination = value.get("coordination")
    synchronization = value.get("synchronization")
    if not isinstance(existing, dict) or not all(
        existing.get(key) is True
        for key in (
            "show_before_remote_search",
            "reuse_if_identity_pending",
            "completion_requires_authoritative_ids",
        )
    ):
        raise ValueError("existing_artwork rules are required")
    if not isinstance(batch, dict) or batch.get("completion_states") != [
        "completed", "unresolved", "failed"
    ] or batch.get("pin_policy_revision") is not True or batch.get(
        "refresh_report_after_each_track"
    ) is not True:
        raise ValueError("batch completion, pinning, and refresh rules are required")
    if not isinstance(coordination, dict) or not all(
        coordination.get(key) is True
        for key in (
            "publish_verified_artwork_write",
            "publish_unresolved_identity_write",
            "completion_requires_authoritative_ids",
        )
    ):
        raise ValueError("coordination publishing rules are required")
    if not isinstance(synchronization, dict) or synchronization != {
        "startup_source": "local_mirror",
        "async_revision_check": True,
        "activate_only_when_idle": True,
    }:
        raise ValueError("deterministic synchronization rules are required")
    return value
