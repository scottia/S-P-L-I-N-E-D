"""WebGUI classification from local evidence."""

from __future__ import annotations
from webgui import source_root

from contextlib import closing
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
import tomllib
from typing import Iterable


from .media_rules import MEDIA_RULES
CURRENT_POLICY_ID = "splined-media-state-v2"
_DATABASE_POLICY: dict | None = None
_DATABASE_POLICY_LOCK = threading.RLock()


def validate_media_state_policy(value: object) -> dict:
    if not isinstance(value, dict):
        raise ValueError("Media-state policy must be a JSON object")
    if set(value) != set(MEDIA_RULES):
        raise ValueError("Unknown or missing media settings")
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
            "all_albums_complete",
        },
        "album": {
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
        for name in ("current", "postgres")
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
    animated_dot = next(dot for dot in dots if dot["condition"] == "animated_webp")
    if animated_dot.get("auxiliary", True) is not True:
        raise ValueError("animated cover.webp must be an auxiliary Album dot")
    frames = value["album"].get("card_frames")
    if not isinstance(frames, list) or not frames:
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


def media_state_policy_editor_text(value: dict) -> str:
    """Show the packaged source verbatim when the active definition is the default."""
    source = json.dumps(MEDIA_RULES, indent=2)
    canonical = json.loads(source)
    comparable = deepcopy(value)
    for dot, default in zip(comparable["album"]["status_dots"], canonical["album"]["status_dots"]):
        if "auxiliary" not in default and dot.get("auxiliary") is False:
            del dot["auxiliary"]
    if comparable == canonical:
        return source
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def activate_media_state_policy(value: object) -> dict:
    """Activate a validated PostgreSQL policy without reading it per render."""
    policy = validate_media_state_policy(value)
    with _DATABASE_POLICY_LOCK:
        global _DATABASE_POLICY
        _DATABASE_POLICY = policy
        media_state_policy.cache_clear()
    return policy


def database_media_state_policy(database, *, seed_if_missing: bool = True) -> dict:
    """Load the PostgreSQL authority and persist any recognized normalization."""
    with closing(database.connect()) as db, db:
        db.raw.execute("SELECT pg_advisory_xact_lock(741520214)")
        row = db.raw.execute(
            "SELECT policy,revision,updated_at,updated_by "
            "FROM media_state_classification_policy WHERE singleton=TRUE FOR UPDATE"
        ).fetchone()
        if row is None:
            if not seed_if_missing:
                raise RuntimeError("PostgreSQL media-state policy has not been initialized")
            seed = _file_media_state_policy()
            row = db.raw.execute(
                "INSERT INTO media_state_classification_policy"
                "(singleton,policy,revision,updated_by) VALUES(TRUE,%s::jsonb,1,'webgui-seed') "
                "RETURNING policy,revision,updated_at,updated_by",
                (json.dumps(seed),),
            ).fetchone()
    policy = activate_media_state_policy(row["policy"])
    return {
        "policy": policy,
        "revision": int(row["revision"]),
        "updated_at": str(row["updated_at"]),
        "updated_by": str(row["updated_by"]),
    }


def save_database_media_state_policy(database, value: object, *, updated_by: str) -> dict:
    """Transactionally replace the PostgreSQL authority and activate it."""
    with closing(database.connect()) as db, db:
        row = write_media_state_policy(db, value, updated_by=updated_by)
    active = activate_media_state_policy(row["policy"])
    return {
        "policy": active,
        "revision": int(row["revision"]),
        "updated_at": str(row["updated_at"]),
        "updated_by": str(row["updated_by"]),
    }


def write_media_state_policy(db, value: object, *, updated_by: str) -> dict:
    """Write a validated revision using the caller's transaction."""
    policy = validate_media_state_policy(value)
    db.raw.execute("SELECT pg_advisory_xact_lock(741520214)")
    return db.raw.execute(
        "INSERT INTO media_state_classification_policy"
        "(singleton,policy,revision,updated_by) VALUES(TRUE,%s::jsonb,1,%s) "
        "ON CONFLICT(singleton) DO UPDATE SET "
        "policy=excluded.policy,revision=media_state_classification_policy.revision+1,"
        "updated_at=now(),updated_by=excluded.updated_by "
        "RETURNING policy,revision,updated_at,updated_by",
        (json.dumps(policy), updated_by),
    ).fetchone()


def database_monitor_presentation(backend: str, health: str) -> dict[str, object]:
    policy = media_state_policy()
    monitor = policy["database_monitor"]
    backend_key = backend if backend in monitor["backends"] else "current"
    health_key = health if health in monitor["states"] else "available"
    state = monitor["states"][health_key]
    color_name = str(state["color"])
    return {
        "backend": backend_key,
        "health": health_key,
        "text": str(monitor["backends"][backend_key]),
        "description": str(state["label"]),
        "color_name": color_name,
        "color": str(policy["colors"][color_name]),
        "poll_seconds": int(monitor["poll_seconds"]),
    }


@lru_cache(maxsize=1)
def media_state_policy() -> dict:
    with _DATABASE_POLICY_LOCK:
        if _DATABASE_POLICY is not None:
            return _DATABASE_POLICY
    return _file_media_state_policy()


def _file_media_state_policy() -> dict:
    return validate_media_state_policy(MEDIA_RULES)



def classify_media_state(scope: str, conditions: Iterable[str]) -> dict[str, str]:
    policy = media_state_policy()
    section = policy[scope]
    rules = section["ranked_states" if scope == "artist" else "ranked_name_states"]
    evidence = {str(value) for value in conditions}
    selected = next(
        (rule for rule in rules if rule["condition"] in evidence),
        None,
    )
    if selected is None:
        return {"key": "", "ui_status_key": "", "label": "", "color_name": "", "color": ""}
    color_name = str(selected["color"])
    if color_name in set(section.get("forbidden_name_colors", [])):
        raise RuntimeError(f"{scope} classification selected forbidden color {color_name}")
    return {
        "key": str(selected["key"]),
        "ui_status_key": str(selected["ui_status_key"]),
        "label": str(selected["label"]),
        "color_name": color_name,
        "color": str(policy["colors"][color_name]),
    }


def status_color(status_key: str) -> str:
    policy = media_state_policy()
    color_name = policy["ui_status_colors"].get(status_key, "")
    return str(policy["colors"].get(color_name, ""))
