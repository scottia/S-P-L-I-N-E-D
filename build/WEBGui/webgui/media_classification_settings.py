"""Config-v5 media presentation settings and portable .SPL transfer.

Media/COMP/Lifecycle evidence remains authoritative.  This module never derives
functional state from a configured color.
"""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
from pathlib import Path
import json
import re
import tomllib

import tomlkit

from webgui import source_root


CONTRACT_FILE = source_root() / "schema/media-classification-settings.json"
SPL_HEADER = "SPLINED-SETTINGS/1"
SETTINGS_VERSION = 2
CONFIG_VERSION = 5
NEUTRAL = {"dark": "#454B52", "light": "#5F6670"}
KEY_TARGETS = {"ARTIST", "ALBUM", "COMP"}
HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
PORTABLE_PATHS = (
    "mode", "verbosity", "library.ignored_subs", "samples.sample_write",
    "scan.scan_mode", "scan.library_scan", "scan.scan_mode_timeout",
    "scan.index_batch_size", "scan.index_batch_adaptive", "scan.index_metadata_readers",
    "scan.index_large_album_track_threshold", "scan.artist_separator_regex",
    "scan.artist_separator_profile", "output", "range", "sources", "source_policies",
    "logging.retention_days", "logging.database_audit", "history",
    "aisplined.enabled", "aisplined.minimum_short_side",
    "aisplined.allow_below_minimum_override", "media_classification",
)
PORTABLE_INTERFACE_PATHS = (
    "appearance", "status_bar", "display_scale_percent", "animate_webp_preview",
    "workspace_mode", "library_view", "status_filter", "status_filters",
    "include_bypassed", "auto_scan_enabled", "auto_scan_scope", "show_tracks",
    "media_selector_expanded", "media_filter_expanded", "candidate_filter_expanded",
    "media_filter_locked", "candidate_filter_locked", "artwork_editing_expanded",
    "hover_enabled", "show_artwork", "upscale_preview_only",
    "disable_intro_message", "disable_confirmation_messages",
    "artist_filter", "album_filter", "musicbrainz_id_editor_expanded",
    "enhancement.primary_adjustments", "enhancement.adjustment_presets",
    "enhancement.wheel_hue_shift_degrees", "enhancement.wheel_brightness_percent",
    "source_preferences.selected_source_name",
    "source_preferences.candidate_included_sources",
    "source_preferences.candidate_included_types",
    "source_preferences.candidate_included_policies",
    "source_preferences.candidate_included_ranges",
    "source_preferences.candidate_excluded_sources",
    "source_preferences.candidate_excluded_types",
    "source_preferences.candidate_excluded_policies",
    "source_preferences.candidate_excluded_ranges",
)


@lru_cache(maxsize=1)
def _read_contract() -> dict:
    return json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))


def contract() -> dict:
    return deepcopy(_read_contract())


def status_key() -> dict:
    definition = _read_contract()
    return deepcopy(definition["status_key"] | {
        "groups": definition["groups"],
        "baseline_colors": definition["defaults"]["colors"],
    })


def defaults() -> dict:
    return deepcopy(_read_contract()["defaults"])


def rank_groups():
    ranks = _read_contract()["defaults"]["ranks"]
    return [tuple(row["key"] for row in group["rows"] if row["key"] in ranks)
            for group in _read_contract()["groups"] if group["rankable"]]


def normalize(value: object) -> dict:
    baseline = defaults()
    source = value if isinstance(value, dict) else {}
    result = deepcopy(baseline)
    for key in ("sharing_enabled", "banner_sync_frame_letters", "banner_random_harmony"):
        if key in source:
            result[key] = bool(source[key])
    tables = ("disabled", "webp", "banners") if source.get("version", 1) == 1 else (
        "disabled", "enabled", "ranks", "colors", "webp", "banners", "types",
    )
    for table in tables:
        if isinstance(source.get(table), dict):
            result[table].update({key: deepcopy(item) for key, item in source[table].items() if key in baseline[table]})
    if source.get("version", 1) == 1 and isinstance(old := source.get("disabled"), dict):
        result["disabled"]["key_name"] = bool(old.get("artist_name") and old.get("album_name"))
    for key, default in baseline["types"].items():
        target = str(result["types"][key]).strip().upper()
        result["types"][key] = target if target in KEY_TARGETS else default
    result["version"] = SETTINGS_VERSION

    for key, fallback in baseline["colors"].items():
        colors = result["colors"].get(key)
        if not valid_color_components(colors, fallback):
            result["colors"][key] = deepcopy(fallback)
        else:
            result["colors"][key] = [color.upper() for color in colors[:len(fallback)]]
    for key, fallback in baseline["banners"].items():
        banner = result["banners"].get(key)
        if not isinstance(banner, dict):
            banner = {}
        name = "".join(str(banner.get("name", fallback["name"])).upper())[:12].strip()
        result["banners"][key] = {"name": name or fallback["name"]}
        for color_key in ("background", "frame", "letters"):
            color = str(banner.get(color_key, fallback[color_key]))
            result["banners"][key][color_key] = color.upper() if HEX_COLOR.fullmatch(color) else fallback[color_key]
    for group in rank_groups():
        order = sorted(group, key=lambda key: (integer_rank(result["ranks"].get(key), baseline["ranks"][key]), baseline["ranks"][key]))
        result["ranks"].update({key: position for position, key in enumerate(order, 1)})
    return result


def valid_color_components(colors: object, baseline: list[str]) -> bool:
    return (
        isinstance(colors, list)
        and len(colors) == len(baseline)
        and all(isinstance(color, str) and HEX_COLOR.fullmatch(color) for color in colors)
    )


def validate_portable_settings(value: object) -> dict:
    """Fail closed on malformed or expanded portable presentation data."""
    baseline = defaults()
    if not isinstance(value, dict):
        raise ValueError("Portable Media Classification must be a table")
    allowed_top = set(baseline)
    unknown_top = set(value) - allowed_top
    if unknown_top:
        raise ValueError(f"Portable Media Classification contains unknown field: {sorted(unknown_top)[0]}")
    version = value.get("version", 1)
    if type(version) is not int or version not in (1, SETTINGS_VERSION):
        raise ValueError(f"Portable Media Classification requires settings version {SETTINGS_VERSION}")
    for key in ("sharing_enabled", "banner_sync_frame_letters", "banner_random_harmony"):
        if key in value and not isinstance(value[key], bool):
            raise ValueError(f"Portable Media Classification field {key} must be boolean")
    for table in ("disabled", "enabled", "ranks", "colors", "webp", "banners", "types"):
        if table in value and not isinstance(value[table], dict):
            raise ValueError(f"Portable Media Classification field {table} must be a table")
        if version == 1 and table in ("disabled", "enabled", "ranks", "colors"):
            continue
        unknown = set(value.get(table, {})) - set(baseline[table])
        if unknown:
            raise ValueError(f"Portable Media Classification contains unknown {table} key: {sorted(unknown)[0]}")
    for table in ("disabled", "enabled", "webp"):
        if any(not isinstance(item, bool) for item in value.get(table, {}).values()):
            raise ValueError(f"Portable Media Classification {table} values must be boolean")
    if any(not isinstance(item, int) or isinstance(item, bool) or item < 1 for item in value.get("ranks", {}).values()):
        raise ValueError("Portable Media Classification ranks must be positive integers")
    if any(not isinstance(item, str) or item not in KEY_TARGETS for item in value.get("types", {}).values()):
        raise ValueError("Indicator Type must be ARTIST, ALBUM or COMP")
    for key, colors in value.get("colors", {}).items():
        expected = baseline["colors"][key] if version == SETTINGS_VERSION else colors
        if not isinstance(expected, list) or not 1 <= len(expected) <= 2 or not valid_color_components(colors, expected):
            raise ValueError(f"Portable Media Classification has invalid color components for {key}")
    for key, banner in value.get("banners", {}).items():
        if not isinstance(banner, dict) or set(banner) - set(baseline["banners"][key]):
            raise ValueError(f"Portable Media Classification has an invalid banner: {key}")
        name = banner.get("name", baseline["banners"][key]["name"])
        colors = [banner.get(part, baseline["banners"][key][part]) for part in ("background", "frame", "letters")]
        if not isinstance(name, str) or not name.strip() or len(name) > 12 or not all(isinstance(color, str) and HEX_COLOR.fullmatch(color) for color in colors):
            raise ValueError(f"Portable Media Classification has an invalid banner: {key}")
    return normalize(value)


def shared_snapshot(database, seed=None, revision=None):
    """Read, join, or update the shared presentation record in one transaction."""
    with database.connect() as db:
        return shared_snapshot_in_transaction(db, seed, revision)


def shared_snapshot_in_transaction(db, seed=None, revision=None):
    db.raw.execute("SET LOCAL statement_timeout = '3s'")
    if seed is not None:
        payload = json.dumps(validate_portable_settings(seed) | {"sharing_enabled": True})
        if revision is None:
            db.raw.execute(
                "INSERT INTO media_classification_settings (settings) VALUES (%s::jsonb) "
                "ON CONFLICT (singleton) DO NOTHING", (payload,),
            )
        else:
            updated = db.raw.execute(
                "UPDATE media_classification_settings "
                "SET settings = %s::jsonb, revision = revision + 1 "
                "WHERE singleton AND revision = %s RETURNING revision",
                (payload, revision),
            ).fetchone()
            if updated is None:
                raise ValueError("Shared Media Classification changed. Reopen Settings and try again.")
    row = db.raw.execute(
        "SELECT settings, revision FROM media_classification_settings WHERE singleton"
    ).fetchone()
    if row is None:
        return None
    settings = validate_portable_settings(row["settings"])
    if not settings["sharing_enabled"]:
        raise ValueError("Invalid shared Media Classification record")
    if row["settings"].get("version", 1) == 1:
        upgraded = db.raw.execute(
            "UPDATE media_classification_settings SET settings=%s::jsonb, revision=revision+1 "
            "WHERE singleton AND revision=%s RETURNING revision",
            (json.dumps(settings), row["revision"]),
        ).fetchone()
        if upgraded is None:
            row = db.raw.execute("SELECT settings, revision FROM media_classification_settings WHERE singleton").fetchone()
            if row is None:
                return None
            settings = validate_portable_settings(row["settings"])
            if not settings["sharing_enabled"]:
                raise ValueError("Invalid shared Media Classification record")
            return int(row["revision"]), settings
        return int(upgraded["revision"]), settings
    return int(row["revision"]), settings


def from_config(config: dict) -> dict:
    """Normalize Config v5 and migrate the prior palette without duplication."""
    existing = config.get("media_classification")
    if isinstance(existing, dict) and existing:
        return normalize(existing)
    result = defaults()
    legacy = config.get("webgui_ui", {}).get("enhancement", {})
    banners = legacy.get("banner_styles", {}) if isinstance(legacy, dict) else {}
    for key in result["banners"]:
        saved = banners.get("featuring" if key == "featured_on" else key)
        if isinstance(saved, dict):
            result["banners"][key].update({name: saved[name] for name in ("name", "background", "frame", "letters") if name in saved})
    frames = legacy.get("frame_styles", {}) if isinstance(legacy, dict) else {}
    for old, new in (("complete", "frame_complete"), ("thumbnail", "frame_mismatched")):
        color = frames.get(old, {}).get("color") if isinstance(frames.get(old), dict) else None
        if isinstance(color, str):
            result["colors"][new] = [color]
    for key in ("banner_sync_frame_letters", "banner_random_harmony"):
        if key in legacy:
            result[key] = bool(legacy[key])
    return normalize(result)


def integer_rank(value: object, fallback: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else fallback


def move_rank(settings: dict, key: str, target: int) -> dict:
    result = normalize(settings)
    group = next((group for group in rank_groups() if key in group), None)
    if group is None:
        raise ValueError(f"{key} is not rankable")
    ordered = sorted(group, key=lambda candidate: result["ranks"][candidate])
    ordered.remove(key)
    ordered.insert(max(0, min(len(ordered), int(target) - 1)), key)
    result["ranks"].update({candidate: index for index, candidate in enumerate(ordered, 1)})
    return result


def ranked_choice(settings: dict, applicable: set[str], override_key: str | None = None) -> str | None:
    value = normalize(settings)
    if value["sharing_enabled"] and override_key in applicable and value["enabled"].get(override_key, True):
        return override_key
    candidates = [key for key in applicable if key in value["ranks"] and value["enabled"].get(key, True)]
    return min(candidates, key=lambda key: value["ranks"].get(key, 255), default=None)


def presentation(settings: dict, key: str, group: str, *, theme: str = "dark") -> list[str]:
    value = normalize(settings)
    if value["disabled"].get(group, False):
        return [NEUTRAL["light" if theme == "light" else "dark"]]
    return deepcopy(value["colors"].get(key, []))


def export_spl(config: dict) -> str:
    source = deepcopy(config if isinstance(config, dict) else {})
    source["media_classification"] = from_config(source)
    portable: dict = {}
    for path in PORTABLE_PATHS:
        found, value = get_path(source, path)
        if found:
            set_path(portable, path, deepcopy(value))
    interface: dict = {}
    webgui_ui = source.get("webgui_ui", {})
    for path in PORTABLE_INTERFACE_PATHS:
        found, value = get_path(webgui_ui, path)
        if found:
            set_path(interface, path, deepcopy(value))
    payload = {"config_version": CONFIG_VERSION, "config": portable, "interface": interface}
    return SPL_HEADER + "\n" + tomlkit.dumps(payload)


def import_spl(text: str) -> dict:
    value = str(text).lstrip("\ufeff")
    if len(value.encode("utf-8")) > 1_000_000:
        raise ValueError("Portable Settings files may not exceed 1 MiB")
    header, separator, body = value.partition("\n")
    if not separator or header.rstrip("\r") != SPL_HEADER:
        raise ValueError("Unsupported or missing SPLINED Portable Settings header")
    try:
        payload = tomllib.loads(body)
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"Unable to parse Portable Settings: {error}") from error
    if payload.get("config_version") != CONFIG_VERSION:
        raise ValueError(f"Portable Settings require Config v{CONFIG_VERSION}")
    portable, interface = payload.get("config"), payload.get("interface", {})
    if not isinstance(portable, dict):
        raise ValueError("Portable Settings do not contain a Config v5 settings table")
    if not isinstance(interface, dict):
        raise ValueError("Portable Settings interface table must be an object")
    leaves = set(iter_leaf_paths(portable))
    for leaf in leaves:
        if not any(leaf == allowed or leaf.startswith(allowed + ".") for allowed in PORTABLE_PATHS):
            raise ValueError(f"Portable Settings contain unsupported or local-only field: {leaf}")
    if "media_classification" in portable:
        portable["media_classification"] = validate_portable_settings(portable["media_classification"])
    for leaf in iter_leaf_paths(interface):
        if not any(leaf == allowed or leaf.startswith(allowed + ".") for allowed in PORTABLE_INTERFACE_PATHS):
            raise ValueError(f"Portable Settings contain unsupported interface field: {leaf}")
    validate_portable_interface(interface)
    return {"config": portable, "interface": interface}


def validate_portable_interface(value: dict) -> None:
    for key in ("appearance", "library_view", "status_filter", "auto_scan_scope", "artist_filter", "album_filter"):
        if key in value and not isinstance(value[key], str):
            raise ValueError(f"Portable interface field {key} must be text")
    for key in ("display_scale_percent", "workspace_mode"):
        if key in value and (not isinstance(value[key], int) or isinstance(value[key], bool)):
            raise ValueError(f"Portable interface {key} must be an integer")
    if "status_filters" in value and not _text_list(value["status_filters"]):
        raise ValueError("Portable interface status_filters must contain text values")
    for key in (
        "include_bypassed", "auto_scan_enabled", "show_tracks", "media_selector_expanded",
        "media_filter_expanded", "candidate_filter_expanded", "media_filter_locked",
        "candidate_filter_locked", "animate_webp_preview", "artwork_editing_expanded",
        "hover_enabled", "show_artwork", "upscale_preview_only", "disable_intro_message",
        "disable_confirmation_messages", "musicbrainz_id_editor_expanded",
    ):
        if key in value and not isinstance(value[key], bool):
            raise ValueError(f"Portable interface field {key} must be boolean")
    status = value.get("status_bar")
    if status is not None and (not isinstance(status, dict) or any(not isinstance(item, str) for item in status.values())):
        raise ValueError("Portable interface status_bar values must be text")
    enhancement = value.get("enhancement")
    if enhancement is not None:
        if not isinstance(enhancement, dict):
            raise ValueError("Portable interface enhancement must be a table")
        for key in ("wheel_hue_shift_degrees", "wheel_brightness_percent"):
            if key in enhancement and (not isinstance(enhancement[key], int) or isinstance(enhancement[key], bool)):
                raise ValueError(f"Portable interface enhancement.{key} must be an integer")
        if "primary_adjustments" in enhancement and not _text_list(enhancement["primary_adjustments"]):
            raise ValueError("Portable interface enhancement.primary_adjustments must be text values")
        if "adjustment_presets" in enhancement and (not isinstance(enhancement["adjustment_presets"], list) or len(enhancement["adjustment_presets"]) != 5):
            raise ValueError("Portable interface enhancement requires exactly five adjustment presets")
    source = value.get("source_preferences")
    if source is not None:
        if not isinstance(source, dict):
            raise ValueError("Portable interface source_preferences must be a table")
        if "selected_source_name" in source and not isinstance(source["selected_source_name"], str):
            raise ValueError("Portable interface selected_source_name must be text")
        for key, item in source.items():
            if key != "selected_source_name" and not _text_list(item):
                raise ValueError(f"Portable interface source_preferences.{key} must be text values")


def _text_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def apply_import(config: dict, imported: dict) -> dict:
    """Merge only explicitly portable fields into an existing local Config v5."""
    result = deepcopy(config)
    portable = imported.get("config", {})
    for path in PORTABLE_PATHS:
        found, value = get_path(portable, path)
        if found:
            set_path(result, path, deepcopy(value))
    result["media_classification"] = from_config(result)
    webgui_ui = result.setdefault("webgui_ui", {})
    for path in PORTABLE_INTERFACE_PATHS:
        found, value = get_path(imported.get("interface", {}), path)
        if found:
            set_path(webgui_ui, path, deepcopy(value))
    return result


def get_path(value: dict, path: str) -> tuple[bool, object]:
    current: object = value
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def set_path(value: dict, path: str, selected: object) -> None:
    current = value
    parts = path.split(".")
    for part in parts[:-1]:
        current = current.setdefault(part, {})
    current[parts[-1]] = selected


def iter_leaf_paths(value: object, prefix: str = ""):
    if isinstance(value, dict):
        if not value and prefix:
            yield prefix
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            yield from iter_leaf_paths(child, path)
    else:
        yield prefix
