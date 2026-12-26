"""Validate the protected repository contract independently of the v4 client defaults.

Preserved from the dev WebGUI validator at d4b0192. No runtime or database access.
"""
from __future__ import annotations

import json
from pathlib import Path

DEFAULT_POLICY = Path(__file__).resolve().parents[2] / "schema" / "media-state-classification.json"
CURRENT_POLICY_ID = "splined-media-state-v2"
LEGACY_POLICY_IDS = {"splined-media-state-v1"}


def _upgrade_media_state_policy(value: dict) -> dict:
    """Read the previous presentation format without changing saved palettes or settings."""
    legacy_id = str(value.get("policy_id", "")) in LEGACY_POLICY_IDS
    album = value.get("album")
    old_presentation = (
        isinstance(album, dict) and "card_frames" not in album
        and "override_presentation" in value and value.get("policy_id") == CURRENT_POLICY_ID
    )
    if not legacy_id and not old_presentation:
        return value
    current = json.loads(DEFAULT_POLICY.read_text(encoding="utf-8"))
    upgraded = json.loads(json.dumps(value))
    upgraded["policy_id"] = CURRENT_POLICY_ID
    upgraded["artist"] = current["artist"]
    upgraded["album"] = current["album"]
    upgraded.pop("override_presentation", None)
    statuses = upgraded.get("ui_status_colors")
    if isinstance(statuses, dict):
        statuses.pop("unprocessed", None)
    return upgraded


def validate_media_state_policy(value: object) -> dict:
    if not isinstance(value, dict):
        raise ValueError("Media-state policy must be a JSON object")
    value = _upgrade_media_state_policy(value)
    if int(value.get("schema_version", 0)) != 1:
        raise ValueError("unsupported schema_version")
    if value.get("policy_id") != CURRENT_POLICY_ID:
        raise ValueError("unsupported media-state policy_id")
    colors = value.get("colors")
    if not isinstance(colors, dict) or not colors:
        raise ValueError("colors are required")
    for name, color in colors.items():
        if not isinstance(name, str) or not isinstance(color, str) or len(color) != 7 or not color.startswith("#"):
            raise ValueError("every color must be a named #RRGGBB value")
        try:
            int(color[1:], 16)
        except ValueError as error:
            raise ValueError(f"invalid color {name}: {color}") from error
    # Media State owns functional definitions. Config v5 Media Classification
    # Settings owns presentation colors and precedence, so neither is fixed by
    # this policy validator.
    required_conditions = {
        "artist": {
            "albums_remaining",
            "missing_artist_art",
            "embedding_issues",
            "all_albums_complete_or_overridden",
        },
        "album": {
            "opposing_override",
            "incomplete_tracks",
            "missing_art",
            "embedding_issues",
            "processed",
            "tracks_complete",
        },
    }
    for scope, rule_name in (("artist", "ranked_states"), ("album", "ranked_name_states")):
        section = value.get(scope)
        rules = section.get(rule_name) if isinstance(section, dict) else None
        if not isinstance(rules, list) or not rules:
            raise ValueError(f"{scope} {rule_name} are required")
        for rule in rules:
            if not isinstance(rule, dict) or not all(rule.get(key) for key in ("condition", "key", "ui_status_key", "label", "color")):
                raise ValueError(f"{scope} contains an incomplete state rule")
            if rule["color"] not in colors:
                raise ValueError(f"{scope} rule references unknown color {rule['color']}")
        conditions = [rule["condition"] for rule in rules]
        if len(conditions) != len(set(conditions)) or set(conditions) != required_conditions[scope]:
            raise ValueError(f"{scope} functional condition inventory is invalid")
    status_colors = value.get("ui_status_colors")
    if (not isinstance(status_colors, dict) or "unprocessed" in status_colors
            or any(color not in colors for color in status_colors.values())):
        raise ValueError("ui_status_colors must reference named colors")
    monitor = value.get("database_monitor")
    backends = monitor.get("backends") if isinstance(monitor, dict) else None
    states = monitor.get("states") if isinstance(monitor, dict) else None
    if not isinstance(backends, dict) or not all(
        isinstance(backends.get(name), str) and backends[name].strip()
        for name in ("current", "sqlite", "postgres")
    ):
        raise ValueError("database_monitor backends are required")
    poll_seconds = monitor.get("poll_seconds")
    if not isinstance(poll_seconds, int) or not 30 <= poll_seconds <= 3600:
        raise ValueError("database_monitor poll_seconds must be from 30 through 3600")
    if not isinstance(states, dict):
        raise ValueError("database_monitor states are required")
    for name in ("current", "good", "available", "broken"):
        state = states.get(name)
        if (
            not isinstance(state, dict)
            or not isinstance(state.get("label"), str)
            or not state["label"].strip()
            or state.get("color") not in colors
        ):
            raise ValueError(f"database_monitor state {name} is invalid")
    dots = value.get("album", {}).get("status_dots")
    if not isinstance(dots, list) or not dots:
        raise ValueError("album status_dots are required")
    for dot in dots:
        if not isinstance(dot, dict) or not dot.get("condition") or not dot.get("label") or dot.get("color") not in colors:
            raise ValueError("album contains an invalid status dot")
    required_dot_conditions = {
        "opposing_override",
        "incomplete_tracks",
        "missing_art",
        "embedding_issues",
        "processed",
        "tracks_complete",
        "animated_webp",
    }
    dot_conditions = [dot["condition"] for dot in dots]
    if len(dot_conditions) != len(set(dot_conditions)) or set(dot_conditions) != required_dot_conditions:
        raise ValueError("Album status-dot functional condition inventory is invalid")
    # The blue dot is auxiliary. Accept absent legacy metadata so an older
    # PostgreSQL/local mirror does not fail startup solely on that omission.
    animated_dot = next(dot for dot in dots if dot["condition"] == "animated_webp")
    if animated_dot.get("auxiliary", True) is not True:
        raise ValueError("animated cover.webp must be an auxiliary Album dot")
    frames = value["album"].get("card_frames")
    if "override_presentation" in value or not isinstance(frames, list) or not frames:
        raise ValueError("functional Album card-frame rules are required")
    frame_conditions: set[str] = set()
    for frame in frames:
        if (
            not isinstance(frame, dict)
            or not isinstance(frame.get("condition"), str)
            or not frame["condition"].strip()
            or frame["condition"] in frame_conditions
            or not isinstance(frame.get("label"), str)
            or not frame["label"].strip()
            or not isinstance(frame.get("colors"), list)
            or not frame["colors"]
            or any(color not in colors for color in frame["colors"])
        ):
            raise ValueError("album contains an invalid functional card-frame rule")
        frame_conditions.add(frame["condition"])
    return value
