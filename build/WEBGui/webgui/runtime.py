"""Validated operational configuration and headless processing integration."""

from __future__ import annotations
from webgui import source_root

from contextlib import ExitStack, closing
from copy import deepcopy
from pathlib import Path
import json
import os
import tempfile
import threading
import tomllib

import tomlkit

import splined as core
from splined_artist_separator import parse as parse_artist_separator
import splined_scan as scan
import splined_compilation_authority_policy as compilation
import splined_ranking_policy as ranking

from webgui.workspace_database import Database
from webgui.storage import configured_storage
from webgui.tempfiles import TemporaryWorkspaces, recover_conversion_intermediates


class CatalogReference:
    """A catalog capability for policy code that previously accepted a file."""

    def is_file(self):
        return True

    def exists(self):
        return True

    def __str__(self):
        return "PostgreSQL catalog"


class Runtime:
    def __init__(self, config_file: Path, database: Database, cfg=None):
        self.config_file = config_file.resolve()
        self.database = database
        self.lock = threading.RLock()
        self.processing = threading.RLock()
        # Queued work must keep Settings stable for its full lifetime, including
        # interactive browser prompts.  Actual media writes use ``processing``
        # separately so a waiting scan cannot block unrelated explicit writes.
        self.job_scope = threading.RLock()
        self.index_probe_scope = threading.Lock()
        self.cfg = deepcopy(cfg) if cfg is not None else self.load()
        self.storage = configured_storage(self.config_file, self.cfg)
        if self.storage is not None:
            self.storage.apply_to(self.cfg)
        self.validate(self.cfg)
        self._ensure_cache_directories(self.cfg)
        self.temporary_files = TemporaryWorkspaces(
            self.temporary_cache, paths=self.storage.workspaces() if self.storage else None
        )
        recover_conversion_intermediates(
            self.cache, originals=self.storage.path("embedded_originals") if self.storage else None
        )
        self.log_path = core.init_debug_log(self.config_file, self.cfg)
        core.runtime_log("info", "webgui.runtime started database=postgresql")
        compilation.install(core)
        ranking.install(core, scan)
        self._bindings = (
            compilation.connect_catalog,
            compilation._database_path,
            core._load_cache_state,
            core._save_cache_state,
            core.compilation_prepare_embedded,
        )
        core.compilation_prepare_embedded = self.prepare_comp_artwork
        compilation.connect_catalog = lambda *_args, **_kwargs: self.database.connect()
        compilation._database_path = lambda *_args, **_kwargs: CatalogReference()
        core._load_cache_state = self.load_cache
        core._save_cache_state = self.save_cache

    def load(self):
        if not self.config_file.is_file():
            example = source_root() / "build/WEBGui/docker/config.example.toml"
            return tomllib.loads(example.read_text(encoding="utf-8"))
        cfg = tomllib.loads(self.config_file.read_text(encoding="utf-8"))
        return cfg

    @staticmethod
    def validate(cfg):
        core.validate_config_v5(cfg, allow_incompatible_artist_separator=True)
        side = cfg.get("output", {}).get("embedded_thumbnail_size", 1200)
        if (
            isinstance(side, bool)
            or not isinstance(side, int)
            or not 300 <= side <= 4000
        ):
            raise ValueError(
                "Embedded thumbnail size must be an integer from 300 through 4000"
            )

    @property
    def music(self):
        return core.resolve_path(
            self.config_file, str(self.cfg.get("library", {}).get("music_library", ""))
        ).resolve()

    @property
    def cache(self):
        return core.runtime_cache_dir(self.config_file, self.cfg).resolve()

    @property
    def temporary_cache(self):
        return self._temporary_cache_dir(self.cfg)

    def _temporary_cache_dir(self, cfg):
        if self.storage:
            return self.storage.path("tmp")
        configured = str(cfg.get("scan", {}).get("temporary_cache_dir", "")).strip()
        if configured:
            return core.resolve_path(self.config_file, configured).resolve()
        return core.runtime_cache_dir(self.config_file, cfg).resolve()

    def _ensure_cache_directories(self, cfg):
        persistent = core.runtime_cache_dir(self.config_file, cfg).resolve()
        temporary = self._temporary_cache_dir(cfg)
        try:
            persistent.mkdir(parents=True, exist_ok=True)
            temporary.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ValueError(
                "Unable to create the persistent or temporary cache directory; "
                "check the configured paths and container volume permissions"
            ) from error

    @property
    def artist_art(self):
        return core.runtime_artist_art_dir(self.config_file, self.cfg).resolve()

    @property
    def credentials(self):
        return core.runtime_credential_dir(self.config_file, self.cfg).resolve()

    def require_write(self):
        if self.cfg.get("mode", "read").lower() != "write":
            raise PermissionError(
                "Enable Live Write in Settings before writing artwork"
            )

    def settings(self):
        result = deepcopy(self.cfg)
        for table in ("webgui", "database"):
            if table in result:
                for key in ("token", "password", "url"):
                    if key in result[table]:
                        result[table][key] = ""
        return result

    def save_status_bar(self, preferences):
        choices = {
            "intensity": ("Aggressive", "Full", "Mild", "Off"),
            "position": ("Top", "Middle", "Bottom"),
            "size": ("Small", "Medium", "Large"),
        }
        if set(preferences) != choices.keys() or any(
            preferences[key] not in allowed for key, allowed in choices.items()
        ):
            raise ValueError("Choose a valid Status Bar intensity, position and size")
        with self.lock:
            cfg = deepcopy(self.cfg)
            cfg.setdefault("webgui_ui", {})["status_bar"] = dict(preferences)
            self._write_config(cfg)
            self.cfg = cfg
        return preferences

    def select_artwork_preset(self, index, expected):
        """Select a saved slot during review without accepting a replacement config."""
        from webgui.imaging import effective_details

        with self.lock:
            cfg = deepcopy(self.cfg)
            slots = cfg.get("webgui_ui", {}).get("enhancement", {}).get("adjustment_presets", [])
            if type(index) is not int or not 0 <= index < min(5, len(slots)):
                raise ValueError("Choose a saved artwork preset")
            preset = slots[index]
            if not preset.get("saved") or not isinstance(expected, dict) or any(
                preset.get(key) != expected.get(key) for key in ("name", "values", "filters", "tint_color")
            ):
                raise ValueError("The artwork preset changed. Refresh before choosing it again.")
            values = effective_details(preset["values"])
            output = cfg.setdefault("output", {})
            for (key, *_), value in zip(core.ENHANCEMENT_OUTPUT_FIELDS, values):
                output[key] = value
            output["upscale_tint_color"] = preset.get("tint_color", "#FFB36B")
            core.enhancement_output_values(output)
            for position, slot in enumerate(slots):
                slot["active"] = position == index
            if cfg != self.cfg:
                self._write_config(cfg)
                self.cfg = cfg
            return {"active": index}

    def save_settings(self, cfg, *, persist=None):
        if not isinstance(cfg, dict):
            raise ValueError("Settings must be an object")
        cfg = deepcopy(cfg)
        if self.storage:
            supplied = cfg.get("storage_root")
            if supplied and Path(supplied).resolve() != self.storage.root:
                raise ValueError("Change SPLINED_STORAGE_ROOT in deployment configuration and restart")
            self.storage.apply_to(cfg)
        previous_temporary_cache = self.temporary_cache
        previous_persistent_cache = self.cache
        self.validate(cfg)
        field = "artist_separator_regex"
        selected = str(cfg.get("scan", {}).get(field, core.DEFAULT_ARTIST_SEPARATOR_REGEX))
        previous = str(self.cfg.get("scan", {}).get(field, core.DEFAULT_ARTIST_SEPARATOR_REGEX))
        if selected != previous:
            parse_artist_separator(selected)
        name = str(cfg.get("output", {}).get("file_name", "cover"))
        core.validate_filename(name)
        library = core.resolve_path(
            self.config_file, str(cfg.get("library", {}).get("music_library", ""))
        )
        if not library.is_dir():
            raise ValueError("The music library must be an existing directory")
        self._ensure_cache_directories(cfg)
        with self.lock, ExitStack() as acquired:
            for scope in (self.job_scope, self.index_probe_scope, self.processing):
                if not scope.acquire(blocking=False):
                    raise ValueError(
                        "Wait for active artwork work to finish before changing settings"
                    )
                acquired.callback(scope.release)
            (persist or self._write_config)(cfg)
            self.cfg = cfg
            if self.temporary_cache != previous_temporary_cache:
                self.temporary_files.close()
                self.temporary_files = TemporaryWorkspaces(self.temporary_cache)
            if self.cache != previous_persistent_cache:
                recover_conversion_intermediates(self.cache)
        return self.settings()

    def _write_config(self, cfg):
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".splined-config-", suffix=".toml", dir=self.config_file.parent,
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(tomlkit.dumps(cfg))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.config_file)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def load_cache(self, _path, cache_key):
        with closing(self.database.connect()) as db:
            row = db.execute(
                "SELECT payload_json FROM cache_entries WHERE cache_key=?", (cache_key,)
            ).fetchone()
            return json.loads(row["payload_json"]) if row else None

    def save_cache(self, _path, cache_key, cache_type, state):
        from splined_media_tags import utc_now

        with closing(self.database.connect()) as db, db:
            now = utc_now()
            db.execute(
                "INSERT INTO cache_entries(cache_key,cache_type,payload_json,created_at,updated_at,splined_version) VALUES(?,?,?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json,updated_at=excluded.updated_at,splined_version=excluded.splined_version",
                (cache_key, cache_type, json.dumps(state), now, now, core.VERSION),
            )

    def prepare_comp_artwork(self, candidate, cfg):
        from PIL import Image
        from io import BytesIO
        from webgui.imaging import encode, prepare_embedded_thumbnail

        content, info, target = compilation.prepare_embedded_artwork(
            core, candidate, cfg
        )
        side = int(cfg.get("output", {}).get("embedded_thumbnail_size", 1200))
        with Image.open(BytesIO(content)) as image:
            body = encode(
                prepare_embedded_thumbnail(image, side),
                "jpeg",
            )
        return body, dict(info, width=side, height=side, bytes=len(body)), "jpeg"

    def close(self):
        self.temporary_files.close()
        (
            compilation.connect_catalog,
            compilation._database_path,
            core._load_cache_state,
            core._save_cache_state,
            core.compilation_prepare_embedded,
        ) = self._bindings
        close_database = getattr(self.database, "close", None)
        if callable(close_database):
            close_database()
        core.runtime_log("info", "webgui.runtime stopped")
        core._close_runtime_log()
