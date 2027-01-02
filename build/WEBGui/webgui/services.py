"""Web operations use indexed identities, configured paths, and real writes."""

from __future__ import annotations

from collections import OrderedDict
from contextlib import closing, contextmanager
import concurrent.futures
import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import cache, partial, wraps
from io import BytesIO
from itertools import islice
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import hashlib
import hmac
import secrets
import json
import os
import shutil
import tempfile
import threading
import time

import requests
from PIL import Image
from psycopg import sql
from psycopg.errors import SerializationFailure
from psycopg.types.json import Jsonb

import splined as core
import splined_scan as scan
import splined_strict_source_policy as strict_policy
import splined_media_database as media
import splined_media_tags as tags
import splined_compilation_authority_policy as compilation
from splined_artist_art import write_image
from splined_artist_separator import parse as parse_artist_separator, warning as separator_warning

from webgui.catalog import (
    Catalog,
    WEB_COMP_CLASSIFICATION,
    _comp_row_thumbnail,
    WEB_ALBUM_MISMATCH,
    AUDIO_EXTENSIONS,
    inside,
    embedded_album_artwork_summary,
    embedded_track_artwork_bytes,
)
from webgui.runtime import Runtime
from webgui.workspace_database import earlier_major_patterns
from webgui.tempfiles import discard_committed_conversion, mark_conversion_backup
from webgui import comp_matches, comp_songs, imaging, provider_requests
from webgui.navidrome_library import comp_directory
from webgui import index_coordinator as indexer
from webgui import index_batch_policy
from webgui.comp_report_policy import comp_report_policy, pin_comp_report_policy
from webgui.audit import (
    application_revision,
    normalize_severity,
    sanitize,
    sanitize_text,
    utc_now,
)


LOGGER = logging.getLogger("uvicorn.error")

NAME_INVENTORY_PREFIX = "names-v1:"
TRACK_INVENTORY_PREFIX = "tracks-v1:"
_SONG_ALBUM_ID_SOURCES = frozenset({"musicbrainz", "coverartarchive", "fanarttv"})


def _web_image_signing_key(access_token: str | None = None) -> bytes | None:
    """Keep authenticated path handles valid across WebGUI restarts."""
    token = (
        access_token
        if access_token is not None
        else os.environ.get("SPLINED_WEB_TOKEN", "")
    ).encode("utf-8")
    if not token:
        return None
    return hashlib.sha256(b"SPLINED web image handles v1\0" + token).digest()


# Increment when a corrected tag projection requires one deliberate Full
# Refresh to reopen Windows-managed tracks whose size/mtime did not change.
# Version 3 republishes positional Artist-credit MBIDs without the historical
# lexical sort and decodes ID3v2.3 slash-packed multi-value TPE1 frames using
# their ordered MBID cardinality. Both corrections preserve the Windows
# projection instead of manufacturing combined Featured Artist identities.
MANAGED_TRACK_CREDIT_REFRESH_VERSION = 5


def _prioritized_album_inventory(albums, large_album_track_threshold: int):
    """Yield ordinary Albums first and retain only the exceptional tail.

    Inventory already knows every Album's exact audio-file count without
    opening tags.  Deferring the small number of oversized Albums prevents a
    long box set from making an otherwise healthy initial index appear stuck.
    """
    threshold = max(0, int(large_album_track_threshold))
    if threshold == 0:
        yield from albums
        return
    deferred = []
    for album in albums:
        if len(album.audio_files) >= threshold:
            album.deferred_large_album = True
            deferred.append(album)
        else:
            album.deferred_large_album = False
            yield album
    yield from deferred


def _storage_path(runtime, purpose, legacy):
    storage = getattr(runtime, "storage", None)
    return storage.path(purpose) if storage else runtime.cache / legacy


@contextmanager
def _temporary_workspace(runtime, kind: str):
    """Use ownership-aware workspaces, retaining fixture compatibility."""
    manager = getattr(runtime, "temporary_files", None)
    if manager is not None:
        with manager.workspace(kind) as path:
            yield path
        return
    parent = Path(runtime.temporary_cache) / kind
    parent.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="fixture-", dir=parent))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _track_has_preferred_embedded_artwork(path: Path, preferred_side: int) -> bool:
    """Return physical thumbnail compliance while preserving track read failures."""
    artwork = embedded_track_artwork_bytes(path, strict=True)
    if not artwork:
        return False
    try:
        with Image.open(BytesIO(artwork)) as opened:
            width, height = opened.size
            if width == height == preferred_side:
                opened.load()
    except (OSError, ValueError):
        # The track was readable, so corrupt/unreadable artwork is confirmed
        # attention evidence rather than a transient media access failure.
        return False
    return width == height == preferred_side


def _album_inventory_fingerprint(album, fallback=False):
    del fallback
    # Per-track Artist credits now participate in every identified Album's
    # Artist projection. Include size/mtime for all tracks so changing a guest
    # credit on a non-representative track is visible to incremental refresh.
    metadata = _album_audio_metadata(album)
    return TRACK_INVENTORY_PREFIX + core._fingerprint_from_metadata(
        [
            (path, *metadata.get(str(path), (0, 0)))
            for path in album.audio_files
        ]
    )


def _album_audio_metadata(album):
    metadata = dict(getattr(album, "audio_metadata", {}) or {})
    for path in album.audio_files:
        key = str(path)
        if key in metadata:
            continue
        try:
            stat = path.stat()
            metadata[key] = (int(stat.st_size), int(stat.st_mtime_ns))
        except OSError:
            metadata[key] = (0, 0)
    album.audio_metadata = metadata
    return metadata


def _track_membership_observation(album):
    metadata = _album_audio_metadata(album)
    return [
        {"path": str(path), "file_size": metadata[str(path)][0], "file_mtime_ns": metadata[str(path)][1]}
        for path in album.audio_files
    ]


def _album_manifest_facts(album):
    """Return metadata-only manifest facts without opening tags or images."""
    total_size = 0
    newest_mtime_ns = 0
    track_parts = []
    metadata = _album_audio_metadata(album)
    for path in sorted(album.audio_files, key=lambda value: str(value).casefold()):
        size, modified = metadata.get(str(path), (0, 0))
        total_size += size
        newest_mtime_ns = max(newest_mtime_ns, modified)
        track_parts.append(f"{path.name.casefold()}:{size}:{modified}")
    art_parts = []
    for path in sorted(album.local_art_files, key=lambda value: str(value).casefold()):
        try:
            stat = path.stat()
            art_parts.append(
                f"{path.name.casefold()}:{int(stat.st_size)}:{int(stat.st_mtime_ns)}"
            )
        except OSError:
            art_parts.append(f"{path.name.casefold()}:0:0")
    return {
        "track_count": len(album.audio_files),
        "total_size": total_size,
        "newest_mtime_ns": newest_mtime_ns,
        "inventory_signature": hashlib.sha256(
            "\n".join(track_parts).encode("utf-8")
        ).hexdigest(),
        "artwork_signature": hashlib.sha256(
            "\n".join(art_parts).encode("utf-8")
        ).hexdigest(),
    }


def _indexed_album_unchanged(prior, album, fingerprint):
    if int(prior["track_count"] or 0) != len(album.audio_files):
        return False
    representative = sorted(
        album.audio_files, key=lambda value: str(value).casefold()
    )[0]
    size, mtime = _album_audio_metadata(album).get(str(representative), (0, 0))
    if (
        str(prior["representative_file"] or "").casefold()
        != str(representative).casefold()
        or int(prior["representative_size"] or 0) != size
        or int(prior["representative_mtime_ns"] or 0) != mtime
    ):
        return False
    saved = str(prior["inventory_fingerprint"] or "")
    if saved.startswith((NAME_INVENTORY_PREFIX, TRACK_INVENTORY_PREFIX)):
        return saved == fingerprint
    if fingerprint.startswith(TRACK_INVENTORY_PREFIX) and saved:
        return saved == fingerprint.removeprefix(TRACK_INVENTORY_PREFIX)
    return True


def serialized(function):
    @wraps(function)
    def operation(self, *args, **kwargs):
        with self.runtime.processing:
            return function(self, *args, **kwargs)

    return operation


@dataclass(frozen=True)
class _CompResize:
    original: bytes
    stamp: os.stat_result
    image_format: str
    side: int
    repair: bool


class _RecentArtwork:
    """Short-lived provider results. Store handles, never a second copy of the artwork."""

    def __init__(self):
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def remember(self, key, value):
        with self.lock:
            self.entries[key] = (time.monotonic(), value)
            self.entries.move_to_end(key)
            if len(self.entries) > 512:
                self.entries.popitem(last=False)

    def find(self, key):
        with self.lock:
            entry = self.entries.get(key)
            if entry and time.monotonic() - entry[0] < 600:
                return entry[1]


class Services:
    navidrome_imports = None

    def __init__(self, runtime: Runtime, *, image_signing_key: bytes | None = None):
        self.runtime = runtime
        self._album_choice_key = secrets.token_bytes(32)
        self._recent_artwork = _RecentArtwork()
        configured_artist_separator = str(
            runtime.cfg.get("scan", {}).get(
                "artist_separator_regex", core.DEFAULT_ARTIST_SEPARATOR_REGEX
            )
        )
        active_artist_separator = configured_artist_separator
        try:
            with closing(runtime.database.connect()) as db:
                separator_state = db.execute(
                    "SELECT details_json FROM db_maintenance_state "
                    "WHERE action_name=?",
                    ("artist-credit-separator",),
                ).fetchone()
                album_count = int(db.execute("SELECT count(*) FROM albums").fetchone()[0])
            if separator_state is not None:
                indexed = json.loads(str(separator_state["details_json"] or "{}"))
                active_artist_separator = str(
                    indexed.get("artist_separator_regex", "")
                    or core.DEFAULT_ARTIST_SEPARATOR_REGEX
                )
            elif album_count and configured_artist_separator != core.DEFAULT_ARTIST_SEPARATOR_REGEX:
                # A saved rule becomes active only after the reset/full-refresh
                # contract records it. Until then, preserve the rule that built
                # a pre-feature catalog instead of reinterpreting stored rows.
                active_artist_separator = core.DEFAULT_ARTIST_SEPARATOR_REGEX
        except (KeyError, TypeError, ValueError):
            active_artist_separator = configured_artist_separator
        image_key = image_signing_key or _web_image_signing_key()
        self.catalog = Catalog(
            runtime.music,
            runtime.database,
            runtime.artist_art,
            runtime.credentials,
            various_artist_path=self._category_path("various_artist_path"),
            soundtracks_path=self._category_path("soundtracks_path"),
            curated_compilations_path=self._category_path("curated_compilations_path"),
            comp_thumbnail_side=int(
                runtime.cfg.get("output", {}).get("embedded_thumbnail_size", 1200)
            ),
            allow_comp_repairs=runtime.cfg.get("mode") == "write",
            cover_stem=str(runtime.cfg.get("output", {}).get("file_name", "cover")),
            cache=runtime.cache,
            temporary_cache=runtime.temporary_cache,
            preview_cache=runtime.temporary_files.session_workspace("web-images"),
            storage=getattr(runtime, "storage", None),
            musicbrainz_settings=lambda: core.musicbrainz_settings(runtime.config_file, runtime.cfg),
            musicbrainz_headers=lambda: core.mb_headers(runtime.config_file, runtime.cfg)[0],
            artist_separator_regex=active_artist_separator,
            artist_separator_blocked=bool(separator_warning(configured_artist_separator)),
            **({"image_key": image_key} if image_key is not None else {}),
        )
        self.catalog.cache = runtime.cache
        self.catalog.artist_sources = tuple(core.resolve_artist_sources(runtime.cfg))
        self.catalog.artist_art_settings = core.artist_art_result_settings(runtime.cfg)
        self.catalog.reload_categories()
        self.lock = threading.RLock()
        self._audit_events_written = 0
        self.audit_session_id = uuid4().hex
        self.application_revision = application_revision()
        self._audit_lock = threading.RLock()
        self._audit_fallback_counter = 0
        log_path = Path(runtime.log_path) if runtime.log_path else (
            _storage_path(runtime, "postgres_run", "") / "runtime.log"
        )
        self._audit_fallback_path = log_path.with_name("web-audit-fallback.jsonl")
        # MusicBrainz discovery belongs to the service session, not to one
        # queued COMP job.  Keeping this state here lets a second review of the
        # same Recording/Artist identity reuse the validated release metadata
        # while artwork previews continue to load independently.
        self._compilation_discovery_state: dict[str, object] = {}

    def repair_comp_track(self, album_id: str, track_key: str, artist_id: str = "") -> dict:
        def publish(path: Path, digest: str) -> dict[str, object]:
            with closing(self.runtime.database.connect()) as db, db:
                updated = db.execute(
                    "UPDATE compilation_track_artwork SET artwork_sha256=? "
                    "WHERE track_path=? AND outcome IN ('embedded-replaced','embedded-existing')",
                    (digest, str(path)),
                )
                if updated.rowcount != 1:
                    raise ValueError("The repaired COMP thumbnail has no authoritative completion record")

        return self.catalog.repair_comp_track(album_id, track_key, artist_id, on_verified=publish)


    def start_audit_session(self):
        return self.audit(
            "diagnostic-session-start",
            "WebGUI",
            {
                "application_version": core.VERSION,
                "application_revision": self.application_revision,
            },
            stage="startup",
            request_status="started",
        )

    def _category_path(self, name: str) -> Path:
        library = self.runtime.cfg.get("library", {})
        value = str(library.get(name, "") or "").strip() or str(library.get("music_library", ""))
        return core.resolve_path(self.runtime.config_file, value).resolve()

    def _saved_artist_separator(self) -> str:
        return str(self.runtime.cfg.get("scan", {}).get(
            "artist_separator_regex", core.DEFAULT_ARTIST_SEPARATOR_REGEX,
        ))

    def artist_separator_warning(self) -> str:
        return separator_warning(self._saved_artist_separator()) or separator_warning(
            self.catalog.artist_separator_regex
        )

    def reload_settings(self):
        app = self.catalog
        r = self.runtime
        app.music = r.music
        app.various_artist_path = self._category_path("various_artist_path")
        app.soundtracks_path = self._category_path("soundtracks_path")
        app.curated_compilations_path = self._category_path("curated_compilations_path")
        app.artist_separator_blocked = bool(separator_warning(self._saved_artist_separator()))
        app.artist_art = r.artist_art
        app.credentials = r.credentials
        app.cache = r.cache
        app.temporary_cache = r.temporary_cache
        app.preview_cache = r.temporary_files.session_workspace("web-images")
        app.comp_thumbnail_side = int(
            r.cfg.get("output", {}).get("embedded_thumbnail_size", 1200)
        )
        app.allow_comp_repairs = r.cfg.get("mode") == "write"
        app.cover_stem = str(r.cfg.get("output", {}).get("file_name", "cover"))
        app.artist_sources = tuple(core.resolve_artist_sources(r.cfg))
        app.artist_art_settings = core.artist_art_result_settings(r.cfg)
        app.metadata_cache.clear()
        app.appearance_cache.clear()
        app.invalidate_artist_projection()
        app.portrait_cache.clear()

    def _audit_fallback_files(self):
        base = self._audit_fallback_path
        return [base.with_name(base.name + f".{number}") for number in range(4, 0, -1)] + [base]

    def _append_audit_fallback(self, event, insertion_error):
        self._audit_fallback_counter += 1
        fallback = {
            **event,
            "fallback_id": (
                f"{self.audit_session_id}:{self._audit_fallback_counter}:"
                f"{uuid4().hex}"
            ),
            "insertion_error": sanitize_text(insertion_error, limit=1000),
        }
        path = self._audit_fallback_path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file() and path.stat().st_size >= 1024 * 1024:
                oldest = path.with_name(path.name + ".4")
                oldest.unlink(missing_ok=True)
                for number in range(3, 0, -1):
                    source = path.with_name(path.name + f".{number}")
                    if source.is_file():
                        os.replace(source, path.with_name(path.name + f".{number + 1}"))
                os.replace(path, path.with_name(path.name + ".1"))
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(fallback, ensure_ascii=False, sort_keys=True) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as fallback_error:
            core.runtime_log(
                "critical",
                "webgui.audit fallback unavailable "
                + core._redact_log_message(sanitize_text(fallback_error)),
            )
        return -self._audit_fallback_counter

    def _load_audit_fallback(self):
        events = []
        files = []
        for path in self._audit_fallback_files():
            if not path.is_file():
                continue
            files.append(path)
            try:
                with path.open("r", encoding="utf-8") as handle:
                    for line in handle:
                        try:
                            value = json.loads(line)
                        except (TypeError, ValueError):
                            continue
                        if isinstance(value, dict) and value.get("fallback_id"):
                            events.append(sanitize(value))
            except OSError:
                continue
        return events, files

    @staticmethod
    def _insert_audit_event(raw, event, *, recovered=False):
        raw.execute(
            "INSERT INTO web_audit_sessions"
            "(session_id,application_version,application_revision,started_at) "
            "VALUES(%s,%s,%s,%s) ON CONFLICT(session_id) DO NOTHING",
            (
                event["session_id"],
                event["application_version"],
                event["application_revision"],
                event["created_at"],
            ),
        )
        return raw.execute(
            "INSERT INTO web_audit"
            "(action,subject,details,severity,action_id,trace_id,job_id,scope,stage,"
            "request_status,elapsed_ms,state_from,state_to,error,created_at,session_id,"
            "application_version,application_revision,recovered_from_fallback,fallback_id) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT DO NOTHING RETURNING id",
            (
                event["action"],
                event["subject"],
                Jsonb(event["details"]),
                event["severity"],
                event["action_id"],
                event["trace_id"],
                event["job_id"],
                Jsonb(event["scope"]),
                event["stage"],
                event["request_status"],
                event["elapsed_ms"],
                event["state_from"],
                event["state_to"],
                event["error"],
                event["created_at"],
                event["session_id"],
                event["application_version"],
                event["application_revision"],
                recovered,
                str(event.get("fallback_id") or ""),
            ),
        ).fetchone()

    def _audit_event(
        self,
        action,
        subject="",
        details=None,
        *,
        severity="info",
        action_id="",
        trace_id="",
        job_id="",
        scope=None,
        stage="",
        request_status="",
        elapsed_ms=None,
        state_from="",
        state_to="",
        error="",
    ):
        action = sanitize_text(action, limit=120)
        subject = sanitize_text(subject, limit=500)
        details = sanitize(details or {})
        derived_scope = {
            key: details[key]
            for key in ("artist_id", "album_id", "track_key")
            if isinstance(details, dict) and details.get(key)
        }
        clean_scope = sanitize(scope or derived_scope)
        clean_error = sanitize_text(error)
        event = {
            "action": action,
            "subject": subject,
            "details": details,
            "severity": normalize_severity(severity),
            "action_id": sanitize_text(action_id, limit=100),
            "trace_id": sanitize_text(trace_id, limit=100),
            "job_id": sanitize_text(job_id, limit=100),
            "scope": clean_scope,
            "stage": sanitize_text(stage, limit=120),
            "request_status": sanitize_text(request_status, limit=120),
            "elapsed_ms": float(elapsed_ms) if elapsed_ms is not None else None,
            "state_from": sanitize_text(state_from, limit=40),
            "state_to": sanitize_text(state_to, limit=40),
            "error": clean_error,
            "created_at": utc_now(),
            "session_id": self.audit_session_id,
            "application_version": core.VERSION,
            "application_revision": self.application_revision,
            "fallback_id": "",
        }
        core.runtime_log(
            normalize_severity(severity),
            f"webgui.audit action={action} subject={core._redact_log_message(subject)}",
        )
        return event

    def audit_in_transaction(self, raw, action, subject="", details=None, *, defer_fallback=False, **values):
        """Insert an event in the caller's transaction without making work visible first."""
        event = self._audit_event(action, subject, details, **values)
        with self._audit_lock:
            try:
                # psycopg uses a savepoint when the caller already owns a
                # transaction.  A diagnostic failure therefore remains
                # fail-open for the queued job while preserving its fallback.
                with raw.transaction():
                    row = self._insert_audit_event(raw, event)
                self._audit_events_written += 1
            except Exception as insertion_error:
                outcome = "" if defer_fallback else "; event retained locally"
                core.runtime_log(
                    "error",
                    f"webgui.audit postgresql insertion failed{outcome} "
                    + core._redact_log_message(sanitize_text(insertion_error)),
                )
                if defer_fallback:
                    # The caller can publish the local record after its work commits.
                    def retain(error=insertion_error):
                        with self._audit_lock:
                            return self._append_audit_fallback(event, error)

                    return retain
                return self._append_audit_fallback(event, insertion_error)
        return int(row["id"] if isinstance(row, dict) else row[0])

    def audit(
        self,
        action,
        subject="",
        details=None,
        *,
        severity="info",
        action_id="",
        trace_id="",
        job_id="",
        scope=None,
        stage="",
        request_status="",
        elapsed_ms=None,
        state_from="",
        state_to="",
        error="",
    ):
        """Record one ordered, structured event using the existing audit authority."""
        event = self._audit_event(
            action,
            subject,
            details,
            severity=severity,
            action_id=action_id,
            trace_id=trace_id,
            job_id=job_id,
            scope=scope,
            stage=stage,
            request_status=request_status,
            elapsed_ms=elapsed_ms,
            state_from=state_from,
            state_to=state_to,
            error=error,
        )
        with self._audit_lock:
            pending, fallback_files = self._load_audit_fallback()
            try:
                with closing(self.runtime.database.connect()) as db, db:
                    for fallback in pending:
                        self._insert_audit_event(db.raw, fallback, recovered=True)
                    row = self._insert_audit_event(db.raw, event)
                    self._audit_events_written += 1
                    if self._audit_events_written % 256 == 0:
                        retention = max(
                            1,
                            min(
                                int(self.runtime.cfg.get("logging", {}).get("retention_days", 14)),
                                365,
                            ),
                        )
                        db.raw.execute(
                            "DELETE FROM web_audit WHERE created_at < now() - (%s * interval '1 day')",
                            (retention,),
                        )
                        db.raw.execute(
                            "DELETE FROM web_audit WHERE id IN "
                            "(SELECT id FROM web_audit ORDER BY id DESC OFFSET 50000)"
                        )
            except Exception as insertion_error:
                core.runtime_log(
                    "error",
                    "webgui.audit postgresql insertion failed; event retained locally "
                    + core._redact_log_message(sanitize_text(insertion_error)),
                )
                return self._append_audit_fallback(event, insertion_error)
            for path in fallback_files:
                try:
                    path.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    # Recovery is idempotent through fallback_id. A cleanup
                    # failure must not misreport the already committed current
                    # event as lost or append a duplicate fallback record.
                    core.runtime_log(
                        "warning",
                        "webgui.audit recovered fallback cleanup deferred "
                        + core._redact_log_message(sanitize_text(cleanup_error)),
                    )
            return int(row["id"] if isinstance(row, dict) else row[0])

    def diagnostics(
        self,
        limit=250,
        *,
        severity="",
        action="",
        correlation="",
        since="",
        until="",
        maximum=500,
    ):
        """Return bounded, credential-free events in chronological order."""
        limit = max(1, min(int(limit), max(1, min(int(maximum), 50001))))
        clauses = []
        values = []
        if severity:
            clauses.append("severity=?")
            values.append(normalize_severity(severity))
        if action:
            # "Action contains" searches the readable event, not only its
            # action column. ILIKE keeps all text matching case-insensitive.
            clauses.append(
                "(action ILIKE ? OR subject ILIKE ? OR CAST(details AS TEXT) ILIKE ? "
                "OR error ILIKE ? OR action_id ILIKE ? OR trace_id ILIKE ? OR job_id ILIKE ?)"
            )
            value = "%" + sanitize_text(action, limit=100) + "%"
            values.extend((value, value, value, value, value, value, value))
        if correlation:
            clauses.append("(trace_id=? OR job_id=? OR action_id=?)")
            value = sanitize_text(correlation, limit=100)
            values.extend((value, value, value))
        if since:
            clauses.append("created_at>=?")
            values.append(sanitize_text(since, limit=80))
        if until:
            clauses.append("created_at<=?")
            values.append(sanitize_text(until, limit=80))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with closing(self.runtime.database.connect()) as db:
            rows = db.execute(
                "SELECT * FROM (SELECT id,action,subject,details,severity,action_id,"
                "trace_id,job_id,scope,stage,request_status,elapsed_ms,state_from,state_to,"
                "error,created_at,session_id,application_version,application_revision,"
                f"recovered_from_fallback FROM web_audit{where} ORDER BY id DESC LIMIT ?) recent "
                "ORDER BY id",
                (*values, limit),
            ).fetchall()
        return [
            {
                "sequence": int(row["id"]),
                "action": row["action"],
                "subject": row["subject"],
                "details": row["details"],
                "severity": row["severity"],
                "action_id": row["action_id"],
                "trace_id": row["trace_id"],
                "job_id": row["job_id"],
                "scope": row["scope"],
                "stage": row["stage"],
                "request_status": row["request_status"],
                "elapsed_ms": row["elapsed_ms"],
                "state_from": row["state_from"],
                "state_to": row["state_to"],
                "error": row["error"],
                "created_at": row["created_at"].isoformat(),
                "session_id": row["session_id"],
                "application_version": row["application_version"],
                "application_revision": row["application_revision"],
                "recovered_from_fallback": bool(row["recovered_from_fallback"]),
            }
            for row in rows
        ]

    def audit_bounds(self):
        """Describe retention and local fallback gaps for truthful exports."""
        with closing(self.runtime.database.connect()) as db:
            row = db.execute(
                "SELECT min(id) AS first_sequence,max(id) AS last_sequence,"
                "count(*) AS retained_records FROM web_audit"
            ).fetchone()
        with self._audit_lock:
            fallback_records = 0
            fallback_bytes = 0
            for path in self._audit_fallback_files():
                if not path.is_file():
                    continue
                try:
                    fallback_bytes += path.stat().st_size
                    with path.open("r", encoding="utf-8") as handle:
                        fallback_records += sum(1 for line in handle if line.strip())
                except OSError:
                    continue
        first = int(row["first_sequence"] or 0)
        return {
            "retained_first_sequence": first or None,
            "retained_last_sequence": int(row["last_sequence"] or 0) or None,
            "retained_records": int(row["retained_records"] or 0),
            "records_pruned_before_retained_window": max(0, first - 1),
            "fallback_records_pending_recovery": fallback_records,
            "fallback_bytes_pending_recovery": fallback_bytes,
        }

    def storage_summary(self):
        """Describe persistent WebGUI storage without walking network folders."""
        with closing(self.runtime.database.connect()) as db:
            row = db.execute(
                "SELECT pg_database_size(current_database()) AS database_bytes, current_database() AS database_name"
            ).fetchone()
        return {
            "database": f"PostgreSQL · {row['database_name']}",
            "database_bytes": int(row["database_bytes"] or 0),
            "cache": str(self.runtime.cache),
            "artist_art": str(self.runtime.artist_art),
            "credentials": str(self.runtime.credentials),
            "configuration": str(self.runtime.config_file),
            "version": core.VERSION,
            "revision": self.application_revision,
            "audit_session_id": self.audit_session_id,
            "mode": str(self.runtime.cfg.get("mode", "read")),
        }

    def album_row(self, key):
        with closing(self.runtime.database.connect()) as db:
            row = db.execute(
                "SELECT albums.*,artists.artist_name,artists.musicbrainz_artistid FROM albums JOIN artists ON artists.artist_key=albums.artist_key WHERE album_key=?",
                (key,),
            ).fetchone()
        if not row:
            raise KeyError("Album not found")
        if not inside(Path(row["path"]), self.runtime.music):
            raise ValueError("Album is outside the configured music library")
        return row

    def album_files(self, row):
        folder = Path(row["path"])
        return sorted(
            (
                p
                for p in folder.iterdir()
                if p.suffix.lower() in AUDIO_EXTENSIONS
                and p.is_file()
                and not p.is_symlink()
            ),
            key=lambda p: p.name.casefold(),
        )

    @staticmethod
    def _publish_original_artist_credit(db, track, original):
        if original is None:
            return
        now = tags.utc_now()
        db.execute(
            "INSERT INTO cache_entries(cache_key,cache_type,album_key,payload_json,created_at,updated_at) "
            "VALUES(?,'art004-track',?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET "
            "album_key=excluded.album_key,payload_json=excluded.payload_json,updated_at=excluded.updated_at",
            ("art004:track:" + str(track["track_key"]), track["album_key"], json.dumps(original), now, now),
        )

    def _upsert(self, db, table, row, key):
        columns = list(row)
        updates = [column for column in columns if column != key]
        conflict = (
            sql.SQL("DO UPDATE SET {}").format(
                sql.SQL(",").join(
                    sql.SQL("{}=excluded.{}").format(
                        sql.Identifier(column), sql.Identifier(column)
                    )
                    for column in updates
                )
            )
            if updates
            else sql.SQL("DO NOTHING")
        )
        statement = sql.SQL(
            "INSERT INTO {} ({}) VALUES ({}) ON CONFLICT ({}) {}"
        ).format(
            sql.Identifier(table),
            sql.SQL(",").join(map(sql.Identifier, columns)),
            sql.SQL(",").join(sql.Placeholder() for _ in columns),
            sql.Identifier(key),
            conflict,
        )
        db.raw.execute(statement, list(row.values()))

    @staticmethod
    def _update_artist_presentation(db, artist_key):
        media.update_artist_aggregate(db, artist_key)


    def index_changes(self, cancelled=None, *, refresh=True):
        # Direct service callers retain the established immediate detection
        # contract. The HTTP route passes refresh=False and schedules this
        # same detector on the background worker, so a browser status request
        # never walks the NAS or waits for publication.
        if refresh:
            return self.detect_index_changes(cancelled=cancelled)
        return indexer.change_summary(self.runtime.database)

    def detect_index_changes(self, progress=None, cancelled=None):
        """Refresh the stored change summary without opening tags or artwork."""
        if self.navidrome_imports:
            return indexer.change_summary(self.runtime.database)
        r = self.runtime
        root = r.music
        if not root.is_dir():
            raise ValueError("Set an existing music library in Settings")
        cover_name = str(r.cfg.get("output", {}).get("file_name", "cover"))
        ignored = list(r.cfg.get("library", {}).get("ignored_subs", []))
        discovered = 0
        batch = []
        started = time.perf_counter()

        with closing(r.database.connect()) as db:
            db.raw.execute(
                "CREATE TEMP TABLE IF NOT EXISTS catalog_inventory_probe("
                "album_path TEXT PRIMARY KEY,inventory_signature TEXT NOT NULL,"
                "artwork_signature TEXT NOT NULL,track_count BIGINT NOT NULL,"
                "total_size BIGINT NOT NULL,newest_mtime_ns BIGINT NOT NULL,"
                "track_facts JSONB) "
                "ON COMMIT PRESERVE ROWS"
            )
            db.raw.execute("TRUNCATE TABLE catalog_inventory_probe")
            indexed_fingerprints = {
                row["album_path"]: row["inventory_signature"]
                for row in db.raw.execute("SELECT album_path,inventory_signature FROM catalog_change_manifest")
            }
            db.commit()

            def flush_probe():
                nonlocal batch
                if not batch:
                    return
                with db.raw.cursor() as cursor:
                    cursor.executemany(
                        "INSERT INTO catalog_inventory_probe("
                        "album_path,inventory_signature,artwork_signature,track_count,"
                        "total_size,newest_mtime_ns,track_facts) VALUES(%s,%s,%s,%s,%s,%s,%s) "
                        "ON CONFLICT(album_path) DO UPDATE SET "
                        "inventory_signature=excluded.inventory_signature,"
                        "artwork_signature=excluded.artwork_signature,"
                        "track_count=excluded.track_count,"
                        "total_size=excluded.total_size,"
                        "newest_mtime_ns=excluded.newest_mtime_ns,track_facts=excluded.track_facts",
                        batch,
                    )
                db.commit()
                batch = []

            for album in core.iter_inventory(
                root, ignored, cover_name, cancelled=cancelled
            ):
                if cancelled and cancelled():
                    raise core.InteractionCancelled()
                facts = _album_manifest_facts(album)
                album_path = str(album.path)
                fingerprint = _album_inventory_fingerprint(album)
                track_facts = (
                    None if indexed_fingerprints.get(album_path) == fingerprint
                    else Jsonb(_track_membership_observation(album))
                )
                batch.append(
                    (
                        album_path,
                        fingerprint,
                        facts["artwork_signature"],
                        facts["track_count"],
                        facts["total_size"],
                        facts["newest_mtime_ns"],
                        track_facts,
                    )
                )
                discovered += 1
                if len(batch) >= 64:
                    flush_probe()
                if progress and (discovered == 1 or discovered % 64 == 0):
                    progress(
                        {
                            "phase": "inventory",
                            "completed": discovered,
                            "total": 0,
                            "message": album.path.name,
                        }
                    )
            flush_probe()
            if not root.is_dir():
                raise ValueError("The music library became unavailable during the check")

            counts = db.raw.execute(
                "WITH added AS ("
                " SELECT probe.* FROM catalog_inventory_probe probe "
                " LEFT JOIN catalog_change_manifest saved "
                " ON saved.album_path=probe.album_path "
                " WHERE saved.album_path IS NULL AND NOT EXISTS "
                " (SELECT 1 FROM albums WHERE path=probe.album_path)),"
                "removed AS ("
                " SELECT saved.* "
                " FROM catalog_change_manifest saved "
                " LEFT JOIN catalog_inventory_probe probe "
                " ON probe.album_path=saved.album_path "
                " WHERE probe.album_path IS NULL),"
                "changed AS ("
                " SELECT probe.album_path "
                " FROM catalog_inventory_probe probe "
                " JOIN catalog_change_manifest saved "
                " ON saved.album_path=probe.album_path "
                " WHERE saved.inventory_signature<>probe.inventory_signature OR "
                " saved.artwork_signature<>probe.artwork_signature OR "
                " saved.track_count<>probe.track_count OR "
                " saved.total_size<>probe.total_size OR "
                " saved.newest_mtime_ns<>probe.newest_mtime_ns),"
                "moved AS ("
                " SELECT COALESCE(sum(LEAST(current_count,saved_count)),0) AS n "
                " FROM (SELECT inventory_signature,count(*) AS current_count "
                " FROM added GROUP BY inventory_signature) current_items "
                " JOIN (SELECT inventory_signature,count(*) AS saved_count "
                " FROM removed "
                " GROUP BY inventory_signature) saved_items "
                " USING(inventory_signature)) "
                "SELECT (SELECT count(*) FROM added) AS raw_added,"
                "(SELECT count(*) FROM removed) AS raw_removed,"
                "(SELECT n FROM moved) AS moved,"
                "(SELECT count(*) FROM changed) AS changed"
            ).fetchone()
            track_changes = indexer.track_membership_changes(
                db.raw, sql.SQL("SELECT album_path,track_facts FROM catalog_inventory_probe")
            )
            moved = int(counts["moved"] or 0)
            added = max(0, int(counts["raw_added"] or 0) - moved)
            removed = max(0, int(counts["raw_removed"] or 0) - moved)
            changed = int(counts["changed"] or 0)
            examples = [
                str(row["album_path"])
                for row in db.raw.execute(
                    "SELECT album_path FROM ("
                    " SELECT probe.album_path,0 AS ordering "
                    " FROM catalog_inventory_probe probe "
                    " LEFT JOIN catalog_change_manifest saved "
                    " ON saved.album_path=probe.album_path "
                    " WHERE saved.album_path IS NULL OR "
                    "saved.inventory_signature<>probe.inventory_signature OR "
                    "saved.artwork_signature<>probe.artwork_signature "
                    " UNION ALL SELECT saved.album_path,1 "
                    " FROM catalog_change_manifest saved "
                    " LEFT JOIN catalog_inventory_probe probe "
                    " ON probe.album_path=saved.album_path "
                    " WHERE probe.album_path IS NULL) changes "
                    "ORDER BY ordering,album_path LIMIT 10"
                )
            ]

        summary = {
            "count": added + changed + removed + moved,
            "added": added,
            "changed": changed,
            "removed": removed,
            "moved": moved,
            "examples": examples,
            "scanned_albums": discovered,
            "scan_seconds": round(time.perf_counter() - started, 3),
            **track_changes,
        }
        summary["membership"] = indexer.membership_summary(summary)
        summary["outstanding"] = sum(summary["membership"].values())
        if cancelled and cancelled():
            raise core.InteractionCancelled()
        indexer.update_change_summary(r.database, summary)
        return summary

    @serialized
    def refresh_index(self, progress=None, cancelled=None, mode="full"):
        if self.navidrome_imports:
            count = self.navidrome_imports.refresh(manual=True)
            directory = self.catalog.navidrome_directory
            return dict(mode=mode, albums=len(directory.albums), artists=len(directory.primary),
                        tracks=count, generation_id=directory.fingerprint)
        r = self.runtime
        root = r.music
        if not root.is_dir():
            raise ValueError("Set an existing music library in Settings")
        if mode not in {"full", "incremental"}:
            raise ValueError("Library index mode must be full or incremental")
        separator_regex = self._saved_artist_separator()
        parse_artist_separator(separator_regex)
        separator_profile = (
            str(
                r.cfg.get("scan", {}).get(
                    "artist_separator_profile", core.DEFAULT_ARTIST_SEPARATOR_PROFILE
                )
            ).strip()
            or core.DEFAULT_ARTIST_SEPARATOR_PROFILE
        )
        lease = indexer.claim(r.database, mode, str(root))
        started = time.perf_counter()
        with closing(r.database.connect()) as db:
            old_count = int(
                db.execute("SELECT count(*) AS n FROM albums").fetchone()["n"]
            )
            separator_state = db.execute(
                "SELECT details_json FROM db_maintenance_state WHERE action_name=?",
                ("artist-credit-separator",),
            ).fetchone()
            earlier_albums = set()
            if lease.mode == "full":
                earlier = earlier_major_patterns(core.VERSION)
                earlier_albums = {
                    str(row["album_key"])
                    for row in db.execute(
                        "SELECT albums.album_key FROM albums JOIN artists USING(artist_key) "
                        "WHERE albums.splined_version LIKE ANY(?) "
                        "OR artists.splined_version LIKE ANY(?) "
                        "UNION SELECT album_key FROM tracks "
                        "WHERE splined_version LIKE ANY(?)",
                        (earlier, earlier, earlier),
                    )
                }
        indexed_separator = ""
        separator_details = {}
        if separator_state is not None:
            try:
                separator_details = json.loads(
                    str(separator_state["details_json"] or "{}")
                )
                indexed_separator = str(
                    separator_details.get("artist_separator_regex", "")
                )
            except (TypeError, ValueError):
                indexed_separator = ""
                separator_details = {}
        force_track_credit_read = lease.mode == "initial"
        if indexed_separator and indexed_separator != separator_regex:
            message = (
                "Artist separator settings changed. Reset the PostgreSQL Database, "
                "then use Full Refresh Library Index so every Artist identity is "
                "rebuilt with one rule."
            )
            indexer.finish(r.database, lease, "failed", message)
            raise ValueError(message)
        if (
            not indexed_separator
            and old_count
            and separator_regex != core.DEFAULT_ARTIST_SEPARATOR_REGEX
        ):
            message = (
                "This PostgreSQL catalog predates the selected Artist separator. "
                "Reset the PostgreSQL Database, then use Full Refresh Library Index."
            )
            indexer.finish(r.database, lease, "failed", message)
            raise ValueError(message)
        lookup_db = r.database.connect()
        # A single autocommit lookup connection avoids opening hundreds of
        # PostgreSQL sessions during an unchanged incremental generation. It
        # does not hold a long read transaction or participate in publication.
        lookup_db.raw.autocommit = True

        album_lookup = (
            "SELECT albums.*,artists.artist_name,artists.artist_sort,"
            "artists.musicbrainz_artistid,artists.primary_path,"
            "manifest.artwork_signature AS published_artwork_signature "
            "FROM albums JOIN artists ON artists.artist_key=albums.artist_key "
            "LEFT JOIN catalog_change_manifest manifest "
            "ON manifest.album_path=albums.path AND manifest.album_key=albums.album_key "
        )

        def existing_album(column, value):
            if not value:
                return None
            if column not in {"album_key", "path"}:
                raise ValueError("Unsupported catalog lookup")
            row = lookup_db.raw.execute(
                album_lookup + f"WHERE albums.{column}=%s LIMIT 1",
                (value,),
            ).fetchone()
            return dict(row) if row is not None else None

        class ExistingAlbums:
            def __init__(self, column):
                self.column = column
                self.aliases = {}
                self.batch = {}

            def get(self, value, default=None):
                if value in self.aliases:
                    return self.aliases[value]
                if value in self.batch:
                    return self.batch[value] or default
                return existing_album(self.column, value) or default

            def __contains__(self, value):
                return self.get(value) is not None

        old_keys = ExistingAlbums("album_key")
        old_paths = ExistingAlbums("path")
        claimed_moved_keys = set()

        def with_catalog_evidence(inventory):
            # Keep lookups bounded and reuse one database round trip for each
            # block. Keep the inventory's ordering and stream its checkpoints.
            nonlocal catalog_lookup_seconds, catalog_lookup_batches
            while albums := list(islice(inventory, batch_controller.configured_size)):
                lookup_started = time.perf_counter()
                paths = {str(album.path): None for album in albums}
                for row in lookup_db.raw.execute(
                    album_lookup + "WHERE albums.path=ANY(%s)",
                    (list(paths),),
                ):
                    paths[row["path"]] = row
                old_paths.batch = paths
                catalog_lookup_seconds += time.perf_counter() - lookup_started
                catalog_lookup_batches += 1
                for album in albums:
                    yield album

        def existing_moved_album(path, facts):
            """Match a new path to one missing published manifest row."""
            candidates = list(
                lookup_db.raw.execute(
                    "SELECT albums.*,artists.artist_name,artists.artist_sort,"
                    "artists.musicbrainz_artistid,artists.primary_path "
                    "FROM catalog_change_manifest manifest "
                    "JOIN albums ON albums.album_key=manifest.album_key "
                    "JOIN artists ON artists.artist_key=albums.artist_key "
                    "WHERE manifest.inventory_signature=%s "
                    "AND manifest.artwork_signature=%s "
                    "AND manifest.track_count=%s AND manifest.total_size=%s "
                    "AND manifest.newest_mtime_ns=%s "
                    "AND manifest.album_path<>%s ORDER BY manifest.album_path",
                    (
                        facts["inventory_signature"],
                        facts["artwork_signature"],
                        facts["track_count"],
                        facts["total_size"],
                        facts["newest_mtime_ns"],
                        path,
                    ),
                )
            )
            for candidate in candidates:
                key = str(candidate["album_key"])
                if key in claimed_moved_keys:
                    continue
                if Path(str(candidate["path"])).is_dir():
                    continue
                claimed_moved_keys.add(key)
                return dict(candidate)
            return None

        class GenerationKeys:
            def __init__(self):
                self.pending = {}

            def get(self, key, default=None):
                if key in self.pending:
                    return self.pending[key]
                staged = lookup_db.execute(
                    "SELECT album_path FROM catalog_generation_albums "
                    "WHERE generation_id=? AND scan_token=? AND album_key=? LIMIT 1",
                    (lease.generation_id, lease.owner_token, key),
                ).fetchone()
                if staged is not None:
                    return str(staged["album_path"])
                # Reserve a still-present published copy even if its
                # unchanged checkpoint has not been staged yet.
                prior = existing_album("album_key", key)
                if prior is not None and Path(str(prior["path"])).is_dir():
                    return str(prior["path"])
                return default

            def __setitem__(self, key, path):
                self.pending[key] = path

        used = GenerationKeys()
        try:
            batch_controller = (
                index_batch_policy.AdaptiveBatchController.from_database(
                    lookup_db,
                    enabled=bool(
                        r.cfg.get("scan", {}).get("index_batch_adaptive", True)
                    ),
                    configured_size=int(
                        r.cfg.get("scan", {}).get("index_batch_size", 16)
                    ),
                )
            )
        except Exception:
            lookup_db.close()
            raise
        batch = []
        batch_payload_bytes = 0
        batch_started = time.perf_counter()
        discovered = 0
        completed = 0
        changed_albums = 0
        unchanged_albums = 0
        deferred_albums = 0
        tag_reads = 0
        tag_reuses = 0
        track_reads = 0
        track_reuses = 0
        inventory_seconds = 0.0
        catalog_lookup_seconds = 0.0
        catalog_lookup_batches = 0
        progress_seconds = 0.0
        last_progress_at = 0.0
        last_progress_phase = ""
        filesystem_metadata_seconds = 0.0
        checkpoint_seconds = 0.0
        checkpoint_commits = 0
        deferred_large_albums = 0
        cover_name = str(r.cfg.get("output", {}).get("file_name", "cover"))
        recovered_checkpoints = (
            indexer.completed_checkpoints(r.database, lease) if lease.resumed else {}
        )
        recovery_batch = []
        last_heartbeat = started

        def renew_lease(path):
            nonlocal last_heartbeat
            now = time.perf_counter()
            if now - last_heartbeat >= indexer.LEASE_SECONDS / 3:
                indexer.heartbeat(r.database, lease, phase="indexing", current_path=path)
                last_heartbeat = now

        def report_progress(phase, message="", *, published=False):
            nonlocal last_progress_at, last_progress_phase, progress_seconds
            if not progress:
                return
            now = time.perf_counter()
            # Progress commits and audit writes should not scale with the
            # checkpoint count when a generation uses very small batches.
            if phase == last_progress_phase and now - last_progress_at < 2.0:
                return
            total_known = phase in {"validating", "published"}
            remaining_estimate = (
                0 if phase in {"validating", "published"} else batch_controller.current_size
            )
            total = max(old_count, discovered + remaining_estimate, completed, 1)
            percentage = 100 if published else min(99, int(completed * 100 / total))
            progress(
                {
                    "phase": phase,
                    "completed": completed,
                    "total": total,
                    "percentage": percentage,
                    "total_known": total_known,
                    "discovered": discovered,
                    "changed": changed_albums,
                    "unchanged": unchanged_albums,
                    "errors": 0,
                    "message": message,
                }
            )
            last_progress_at = time.perf_counter()
            last_progress_phase = phase
            progress_seconds += last_progress_at - now

        if lease.resumed:
            report_progress("recovering", "Checking saved Album checkpoints")
        else:
            report_progress("starting", "Preparing the PostgreSQL catalog generation")

        def flush():
            nonlocal batch, batch_payload_bytes, batch_started
            nonlocal checkpoint_seconds, checkpoint_commits
            nonlocal last_heartbeat
            if not batch:
                return
            payload_bytes = batch_payload_bytes
            batch_tracks = sum(int(row.get("track_count", 0)) for row in batch)
            processing_seconds = time.perf_counter() - batch_started
            checkpoint_started = time.perf_counter()
            indexer.stage_batch(
                r.database,
                lease,
                batch,
                discovered=discovered,
                completed=completed,
                changed=changed_albums,
                unchanged=unchanged_albums,
                current_path=str(batch[-1]["album_path"]),
            )
            checkpoint_elapsed = time.perf_counter() - checkpoint_started
            last_heartbeat = time.perf_counter()
            checkpoint_seconds += checkpoint_elapsed
            checkpoint_commits += 1
            batch_controller.observe_checkpoint(
                albums=len(batch),
                tracks=batch_tracks,
                payload_bytes=payload_bytes,
                processing_seconds=processing_seconds,
                checkpoint_seconds=checkpoint_elapsed,
                interactive_pressure=index_batch_policy.competing_interactive_activity(
                    lookup_db
                ),
            )
            batch = []
            batch_payload_bytes = 0
            used.pending.clear()
            batch_started = time.perf_counter()

        def flush_recovery():
            nonlocal recovery_batch, checkpoint_seconds, checkpoint_commits
            nonlocal last_heartbeat
            if not recovery_batch:
                return
            checkpoint_started = time.perf_counter()
            indexer.touch_completed_batch(
                r.database,
                lease,
                recovery_batch,
                discovered=discovered,
                completed=completed,
                changed=changed_albums,
                unchanged=unchanged_albums,
                current_path=recovery_batch[-1][0],
            )
            checkpoint_seconds += time.perf_counter() - checkpoint_started
            last_heartbeat = time.perf_counter()
            checkpoint_commits += 1
            recovery_batch = []

        metadata_readers = max(
            1,
            min(32, int(r.cfg.get("scan", {}).get("index_metadata_readers", 16))),
        )
        large_album_track_threshold = max(
            0,
            min(
                10000,
                int(
                    r.cfg.get("scan", {}).get(
                        "index_large_album_track_threshold", 100
                    )
                ),
            ),
        )
        metadata_executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=metadata_readers,
            thread_name_prefix="splined-track-tags",
        )
        try:
            iterator = with_catalog_evidence(_prioritized_album_inventory(
                core.iter_inventory(
                    root,
                    list(r.cfg.get("library", {}).get("ignored_subs", [])),
                    cover_name,
                    cancelled=cancelled,
                ),
                large_album_track_threshold,
            ))
            while True:
                inventory_started = time.perf_counter()
                before_lookup = catalog_lookup_seconds
                try:
                    album = next(iterator)
                except StopIteration:
                    inventory_seconds += time.perf_counter() - inventory_started
                    break
                inventory_seconds += (time.perf_counter() - inventory_started
                                      - (catalog_lookup_seconds - before_lookup))
                if cancelled and cancelled():
                    raise core.InteractionCancelled()
                discovered += 1
                if getattr(album, "deferred_large_album", False):
                    deferred_large_albums += 1
                path = str(album.path)
                renew_lease(path)

                def track_progress(done, total):
                    if cancelled and cancelled():
                        raise core.InteractionCancelled()
                    renew_lease(path)
                    if progress:
                        report_progress(
                            "indexing",
                            f"{album.path.name} · {done}/{total} tracks",
                        )

                large_album_progress = (
                    track_progress
                    if large_album_track_threshold
                    and len(album.audio_files) >= large_album_track_threshold
                    else None
                )
                prior_at_path = old_paths.get(path)
                fallback = (
                    prior_at_path is not None
                    and not str(prior_at_path["musicbrainz_albumid"] or "").strip()
                )
                filesystem_started = time.perf_counter()
                album.inventory_fingerprint = _album_inventory_fingerprint(album, fallback)
                facts = _album_manifest_facts(album)
                filesystem_metadata_seconds += time.perf_counter() - filesystem_started
                facts["inventory_signature"] = str(album.inventory_fingerprint)
                if prior_at_path is None:
                    moved_prior = existing_moved_album(path, facts)
                    if moved_prior is not None:
                        old_paths.aliases[path] = moved_prior
                        prior_at_path = moved_prior
                if lease.resumed:
                    recovered = recovered_checkpoints.get(path)
                    if recovered is not None and recovered[:2] == (
                        facts["inventory_signature"], facts["artwork_signature"]
                    ):
                        disposition = recovered[2]
                        completed += 1
                        if disposition == "changed":
                            changed_albums += 1
                        elif disposition == "unchanged":
                            unchanged_albums += 1
                        elif disposition == "deferred":
                            deferred_albums += 1
                        recovery_batch.append((path, facts["inventory_signature"]))
                        if len(recovery_batch) >= batch_controller.current_size:
                            flush_recovery()
                        if progress:
                            report_progress("recovering", album.path.name)
                        continue

                disposition = "changed"
                artist = row = review = None
                records = None
                same_path = prior_at_path is not None and str(prior_at_path["path"]) == path
                same_tracks = (
                    same_path
                    and _indexed_album_unchanged(
                        prior_at_path, album, str(album.inventory_fingerprint)
                    )
                )
                unchanged = (
                    same_tracks
                    and prior_at_path.get("published_artwork_signature") == facts["artwork_signature"]
                    and (lease.mode == "incremental" or (
                        lease.mode == "full"
                        and not force_track_credit_read
                        and str(prior_at_path["inventory_fingerprint"] or "") == facts["inventory_signature"]
                        and str(prior_at_path["album_key"]) not in earlier_albums
                    ))
                )
                if unchanged:
                    disposition = "unchanged"
                    unchanged_albums += 1
                    used[str(prior_at_path["album_key"])] = path
                else:
                    filesystem_started = time.perf_counter()
                    artist, row, review, reused_tags = tags.inspect_album(
                        album,
                        root,
                        cover_name,
                        old_keys,
                        old_paths,
                        used,
                        include_track_identity=True,
                        artist_separator_regex=separator_regex,
                    )
                    filesystem_metadata_seconds += time.perf_counter() - filesystem_started
                    tag_reuses += int(reused_tags)
                    tag_reads += int(not reused_tags)
                    if disposition == "changed":
                        now = tags.utc_now()
                        artist["splined_version"] = core.VERSION
                        row["splined_version"] = core.VERSION
                        row["last_seen_at"] = now
                        row["inventory_fingerprint"] = str(album.inventory_fingerprint)
                        with closing(r.database.connect()) as db:
                            old_tracks = {
                                str(item["path"]): item
                                for item in db.execute(
                                    "SELECT * FROM tracks WHERE album_key=?",
                                    (row["album_key"],),
                                )
                            }
                        filesystem_started = time.perf_counter()
                        representative = min(
                            album.audio_files,
                            key=lambda value: str(value).casefold(),
                        )
                        representative_tags = getattr(
                            album, "representative_track_tags", None
                        )
                        preloaded = (
                            {str(representative): representative_tags}
                            if representative_tags is not None
                            else None
                        )

                        records, reads, reuses = tags.inspect_album_tracks(
                            album,
                            str(row["album_key"]),
                            old_tracks,
                            force_read=force_track_credit_read,
                            preserve_artist_positions=True,
                            capture_original_artist_credit=True,
                            artist_separator_regex=separator_regex,
                            executor=metadata_executor,
                            preloaded=preloaded,
                            progress=large_album_progress,
                        )
                        filesystem_metadata_seconds += (
                            time.perf_counter() - filesystem_started
                        )
                        track_reads += reads
                        track_reuses += reuses
                        for record in records:
                            record["splined_version"] = core.VERSION
                        changed_albums += 1

                completed += 1
                checkpoint = {
                    "album_path": path,
                    "album_key": str(
                        (row or prior_at_path or {}).get("album_key", "")
                    ),
                    "artist_key": str(
                        (row or prior_at_path or {}).get("artist_key", "")
                    ),
                    **facts,
                    "tag_signature": str(
                        (row or prior_at_path or {}).get("tag_signature", "")
                    ),
                    "disposition": disposition,
                    "artist_payload": artist if disposition == "changed" else None,
                    "album_payload": row if disposition == "changed" else None,
                    "tracks_payload": records,
                    "review_payload": review,
                }
                batch.append(checkpoint)
                batch_payload_bytes += index_batch_policy.checkpoint_payload_bytes(
                    [checkpoint]
                )
                if batch_controller.should_checkpoint(
                    len(batch), batch_payload_bytes
                ):
                    flush()
                if progress and (
                    completed == 1
                    or completed % batch_controller.current_size == 0
                ):
                    report_progress("indexing", album.path.name)
            flush_recovery()
            flush()
            report_progress("validating", "Validating the staged generation")
            publication = self._publish_index_generation(
                lease,
                discovered=discovered,
                separator_regex=separator_regex,
                separator_profile=separator_profile,
                timings={
                    "process_seconds": round(time.perf_counter() - started, 3),
                    "album_tag_reads": tag_reads,
                    "album_tag_reuses": tag_reuses,
                    "track_tag_reads": track_reads,
                    "track_tag_reuses": track_reuses,
                    "inventory_seconds": round(inventory_seconds, 3),
                    "catalog_lookup_seconds": round(catalog_lookup_seconds, 3),
                    "catalog_lookup_batches": catalog_lookup_batches,
                    "progress_seconds": round(progress_seconds, 3),
                    "filesystem_metadata_seconds": round(
                        filesystem_metadata_seconds, 3
                    ),
                    "checkpoint_seconds": round(checkpoint_seconds, 3),
                    "checkpoint_commits": checkpoint_commits,
                    "deferred_large_albums": deferred_large_albums,
                    "large_album_track_threshold": large_album_track_threshold,
                    "batch_size": batch_controller.initial_size,
                    "adaptive_batching": batch_controller.summary(),
                    "resource_budget": {
                        "index_workers": 1,
                        "metadata_readers": metadata_readers,
                        "maximum_batch_albums": 64,
                        "postgresql_connections": r.database.pool_stats()["max_size"],
                        "remote_provider_requests": 0,
                    },
                },
            )
            report_progress("published", "Published the validated generation", published=True)
        except indexer.GenerationInterrupted:
            raise
        except core.InteractionCancelled:
            indexer.finish(r.database, lease, "cancelled", "Cancelled by operator")
            raise
        except Exception as error:
            indexer.finish(r.database, lease, "failed", str(error))
            raise
        finally:
            metadata_executor.shutdown(wait=True, cancel_futures=True)
            lookup_db.close()

        result = {
            "mode": lease.mode,
            "generation_id": lease.generation_id,
            "resumed": lease.resumed,
            "albums": discovered,
            "changed_albums": changed_albums,
            "unchanged_albums": unchanged_albums,
            "removed_albums": publication["removed_albums"],
            "moved_albums": publication["moved_albums"],
            "deferred_albums": deferred_albums,
        }
        # Artist appearances come from the refreshed catalog plus Navidrome.
        # Never retain an empty or partial artist projection across a refresh.
        self.catalog.appearance_cache.clear()
        self.catalog.invalidate_artist_projection()
        self.catalog.metadata_cache.clear()
        self.catalog.portrait_cache.clear()
        result.update(
            artists=len(self.catalog.artists("")),
            identified_albums=len(self.catalog.albums("", False)),
            fallback_albums=len(self.catalog.albums("", True)),
        )
        self.audit("index-refresh", str(root), {**result, "timings": publication["timings"]})
        return result

    def _publish_index_generation(
        self,
        lease,
        *,
        discovered,
        separator_regex,
        separator_profile,
        timings,
    ):
        """Validate and atomically publish one completely enumerated generation."""
        r = self.runtime
        touched_artists = set()
        removed = []
        moved = []
        with closing(r.database.connect()) as db, db:
            db.raw.execute("SELECT pg_advisory_xact_lock(741520206)")
            owner = db.raw.execute(
                "UPDATE catalog_generations SET state='validating',"
                "phase='validating',updated_at=now() WHERE generation_id=%s "
                "AND owner_token=%s AND state='building' "
                "AND lease_expires_at>now() RETURNING generation_id",
                (lease.generation_id, lease.owner_token),
            ).fetchone()
            if owner is None:
                raise indexer.GenerationLeaseLost(
                    "A stale catalog index worker cannot publish"
                )
            staged_count = int(
                db.raw.execute(
                    "SELECT count(*) AS n FROM catalog_generation_albums "
                    "WHERE generation_id=%s AND scan_token=%s "
                    "AND disposition<>'error'",
                    (lease.generation_id, lease.owner_token),
                ).fetchone()["n"]
            )
            error_count = int(
                db.raw.execute(
                    "SELECT count(*) AS n FROM catalog_generation_albums "
                    "WHERE generation_id=%s AND scan_token=%s "
                    "AND disposition='error'",
                    (lease.generation_id, lease.owner_token),
                ).fetchone()["n"]
            )
            if staged_count != discovered or error_count:
                raise ValueError(
                    "Catalog generation validation failed: "
                    f"discovered={discovered} staged={staged_count} errors={error_count}"
                )
            duplicate = db.raw.execute(
                "SELECT album_key FROM catalog_generation_albums "
                "WHERE generation_id=%s AND scan_token=%s "
                "AND disposition='changed' AND album_key<>'' "
                "GROUP BY album_key HAVING count(*)>1 LIMIT 1",
                (lease.generation_id, lease.owner_token),
            ).fetchone()
            if duplicate is not None:
                raise ValueError(
                    f"Catalog generation contains duplicate Album identity {duplicate['album_key']}"
                )
            self._catalog_publication_checkpoint("validated")
            publishing = db.raw.execute(
                "UPDATE catalog_generations SET state='publishing',"
                "phase='publishing',updated_at=now() WHERE generation_id=%s "
                "AND owner_token=%s AND state='validating' "
                "AND lease_expires_at>now() RETURNING generation_id",
                (lease.generation_id, lease.owner_token),
            ).fetchone()
            if publishing is None:
                raise indexer.GenerationLeaseLost(
                    "Catalog publication lease expired during validation"
                )
            stage_rows = db.raw.execute(
                "SELECT * FROM catalog_generation_albums "
                "WHERE generation_id=%s AND scan_token=%s "
                "ORDER BY album_path",
                (lease.generation_id, lease.owner_token),
            )
            for staged in stage_rows:
                disposition = str(staged["disposition"])
                album_key = str(staged["album_key"] or "")
                artist_key = str(staged["artist_key"] or "")
                if disposition == "changed":
                    touched_artists.add(artist_key)
                    artist = dict(staged["artist_payload"] or {})
                    album = dict(staged["album_payload"] or {})
                    tracks_payload = list(staged["tracks_payload"] or [])
                    if not artist or not album:
                        raise ValueError(
                            f"Changed Album checkpoint lacks payload: {staged['album_path']}"
                        )
                    if int(album.get("track_count", -1)) != len(tracks_payload):
                        raise ValueError(
                            f"Track coverage mismatch for {album.get('album_name', album_key)}"
                        )
                    previous_at_path = db.execute(
                        "SELECT album_key,artist_key FROM albums WHERE path=?",
                        (staged["album_path"],),
                    ).fetchone()
                    previous_by_key = db.execute(
                        "SELECT album_key,artist_key,path FROM albums "
                        "WHERE album_key=?",
                        (album_key,),
                    ).fetchone()
                    if previous_by_key is not None:
                        touched_artists.add(str(previous_by_key["artist_key"]))
                    moved_from = (
                        str(previous_by_key["path"])
                        if previous_by_key is not None
                        and str(previous_by_key["path"]) != str(staged["album_path"])
                        else ""
                    )
                    if (
                        previous_at_path is not None
                        and str(previous_at_path["album_key"]) != album_key
                    ):
                        touched_artists.add(str(previous_at_path["artist_key"]))
                        db.execute(
                            "DELETE FROM tracks WHERE album_key=?",
                            (previous_at_path["album_key"],),
                        )
                        db.execute(
                            "DELETE FROM albums WHERE album_key=?",
                            (previous_at_path["album_key"],),
                        )
                    if db.execute(
                        "SELECT 1 FROM artists WHERE artist_key=?",
                        (artist["artist_key"],),
                    ).fetchone():
                        artist.pop("status", None)
                    self._upsert(db, "artists", artist, "artist_key")
                    self._upsert(db, "albums", album, "album_key")
                    db.execute("DELETE FROM tracks WHERE album_key=?", (album_key,))
                    for track in tracks_payload:
                        if str(track.get("album_key", "")) != album_key:
                            raise ValueError(
                                f"Track references the wrong Album: {track.get('path', '')}"
                            )
                        track = dict(track)
                        original = track.pop("original_artist_credit", None)
                        self._upsert(db, "tracks", track, "track_key")
                        self._publish_original_artist_credit(db, track, original)
                    review = staged["review_payload"]
                    db.execute(
                        "DELETE FROM album_refresh_review_queue WHERE album_key=?",
                        (album_key,),
                    )
                    if review:
                        db.execute(
                            "INSERT INTO album_refresh_review_queue"
                            "(album_key,requested_at,source,details_json,splined_version) "
                            "VALUES(?,?,?,?,?) ON CONFLICT(album_key) DO UPDATE SET "
                            "requested_at=excluded.requested_at,source=excluded.source,"
                            "details_json=excluded.details_json,"
                            "splined_version=excluded.splined_version",
                            (
                                album_key,
                                tags.utc_now(),
                                review["source"],
                                json.dumps(review["details"], sort_keys=True),
                                core.VERSION,
                            ),
                        )
                    operation = "move" if moved_from else "upsert"
                    if moved_from:
                        moved.append(
                            {
                                "album_key": album_key,
                                "from": moved_from,
                                "to": str(staged["album_path"]),
                            }
                        )
                    db.raw.execute(
                        "INSERT INTO catalog_index_events("
                        "event_id,generation_id,album_key,album_path,operation,"
                        "inventory_signature) VALUES(%s,%s,%s,%s,%s,%s) "
                        "ON CONFLICT(generation_id,album_path,operation) DO NOTHING",
                        (
                            str(uuid4()),
                            lease.generation_id,
                            album_key,
                            staged["album_path"],
                            operation,
                            staged["inventory_signature"],
                        ),
                    )
            removed = list(
                db.raw.execute(
                    "SELECT albums.album_key,albums.artist_key,albums.path "
                    "FROM albums WHERE NOT EXISTS("
                    "SELECT 1 FROM catalog_generation_albums staged "
                    "WHERE staged.generation_id=%s AND staged.scan_token=%s "
                    "AND staged.album_path=albums.path) AND %s > 0",
                    (lease.generation_id, lease.owner_token, discovered),
                )
            )
            for stale in removed:
                touched_artists.add(str(stale["artist_key"]))
                db.execute(
                    "DELETE FROM tracks WHERE album_key=?", (stale["album_key"],)
                )
                db.execute(
                    "DELETE FROM albums WHERE album_key=?", (stale["album_key"],)
                )
                db.raw.execute(
                    "INSERT INTO catalog_index_events("
                    "event_id,generation_id,album_key,album_path,operation) "
                    "VALUES(%s,%s,%s,%s,'remove') "
                    "ON CONFLICT(generation_id,album_path,operation) DO NOTHING",
                    (
                        str(uuid4()),
                        lease.generation_id,
                        stale["album_key"],
                        stale["path"],
                    ),
                )
            db.execute(
                "DELETE FROM cache_entries WHERE cache_type='art004-track' AND NOT EXISTS ("
                "SELECT 1 FROM tracks WHERE tracks.track_key=substr(cache_entries.cache_key,14))"
            )
            db.raw.execute(
                "DELETE FROM artists WHERE NOT EXISTS "
                "(SELECT 1 FROM albums WHERE albums.artist_key=artists.artist_key) "
            )
            for artist_key in sorted(touched_artists):
                self._update_artist_presentation(
                    db, artist_key
                )
            db.raw.execute(
                "DELETE FROM catalog_change_manifest WHERE NOT EXISTS("
                "SELECT 1 FROM catalog_generation_albums staged "
                "WHERE staged.generation_id=%s AND staged.scan_token=%s "
                    "AND staged.album_path=catalog_change_manifest.album_path)",
                (lease.generation_id, lease.owner_token),
            )
            db.raw.execute(
                "INSERT INTO catalog_change_manifest("
                "album_path,album_key,inventory_signature,artwork_signature,"
                "tag_signature,track_count,total_size,newest_mtime_ns,"
                "last_seen_generation,updated_at) SELECT album_path,album_key,"
                "inventory_signature,artwork_signature,tag_signature,"
                "track_count,total_size,newest_mtime_ns,%s,now() "
                "FROM catalog_generation_albums WHERE generation_id=%s "
                "AND scan_token=%s ON CONFLICT(album_path) DO UPDATE SET "
                "album_key=excluded.album_key,"
                "inventory_signature=excluded.inventory_signature,"
                "artwork_signature=excluded.artwork_signature,"
                "tag_signature=excluded.tag_signature,"
                "track_count=excluded.track_count,total_size=excluded.total_size,"
                "newest_mtime_ns=excluded.newest_mtime_ns,"
                "last_seen_generation=excluded.last_seen_generation,"
                    "updated_at=now()",
                (lease.generation_id, lease.generation_id, lease.owner_token),
            )
            db.execute(
                "INSERT INTO db_maintenance_state"
                "(action_name,completed_at,details_json,splined_version) "
                "VALUES(?,?,?,?) ON CONFLICT(action_name) DO UPDATE SET "
                "completed_at=excluded.completed_at,"
                "details_json=excluded.details_json,"
                "splined_version=excluded.splined_version",
                (
                    "artist-credit-separator",
                    tags.utc_now(),
                    json.dumps(
                        {
                            "artist_separator_regex": separator_regex,
                            "artist_separator_profile": separator_profile,
                        },
                        sort_keys=True,
                    ),
                    core.VERSION,
                ),
            )
            counts = db.raw.execute(
                "SELECT (SELECT count(*) FROM artists) AS artists,"
                "(SELECT count(*) FROM albums) AS albums,"
                "(SELECT count(*) FROM tracks) AS tracks"
            ).fetchone()
            publication_timings = dict(timings)
            generation_seconds = db.raw.execute(
                "SELECT EXTRACT(EPOCH FROM (clock_timestamp()-created_at)) AS seconds "
                "FROM catalog_generations WHERE generation_id=%s",
                (lease.generation_id,),
            ).fetchone()
            publication_timings["total_seconds"] = round(
                float(generation_seconds["seconds"]), 3
            )
            publication_timings["artists"] = int(counts["artists"])
            publication_timings["albums"] = int(counts["albums"])
            publication_timings["tracks"] = int(counts["tracks"])
            publication_timings["moved_albums"] = len(moved)
            published = db.raw.execute(
                "UPDATE catalog_generations SET state='published',"
                "phase='complete',removed_albums=%s,timings=%s,"
                "published_at=now(),updated_at=now() WHERE generation_id=%s "
                "AND owner_token=%s AND state='publishing'",
                (
                    len(removed),
                    Jsonb(publication_timings),
                    lease.generation_id,
                    lease.owner_token,
                ),
            ).rowcount
            if published != 1:
                raise indexer.GenerationLeaseLost(
                    "Catalog publication rejected a stale generation owner"
                )
            activated = db.raw.execute(
                "UPDATE catalog_index_state SET active_generation_id=%s,"
                "maintenance_generation_id='',catalog_state='ready',"
                "change_summary=%s,updated_at=now() WHERE singleton=TRUE "
                "AND maintenance_generation_id=%s",
                (
                    lease.generation_id,
                    Jsonb(
                        {
                            "count": 0,
                            "added": 0,
                            "changed": 0,
                            "moved": 0,
                            "removed": 0,
                            "examples": [],
                        }
                    ),
                    lease.generation_id,
                ),
            ).rowcount
            if activated != 1:
                raise indexer.GenerationLeaseLost(
                    "Catalog generation could not atomically become active"
                )
            self._catalog_publication_checkpoint("before-commit")
        return {
            "removed_albums": len(removed),
            "moved_albums": len(moved),
            "timings": publication_timings,
        }

    def _catalog_publication_checkpoint(self, _phase):
        """Failure-injection seam for atomic publication recovery tests."""

    def _refresh_imported_files(self, album, indexed):
        """After an artwork write only the file stamps belong to the local scan.

        A tag scan keys tracks by filename. Upserting that result would give the
        same song two identities and lose its imported credits on the next read.
        """
        directory = self.catalog.navidrome_directory
        if directory is None:
            raise ValueError("Wait for the Navidrome library to load")
        folder = Path(album["path"])
        if not inside(folder, self.runtime.music):
            raise ValueError("Album is outside the configured music library")
        refreshed = []
        now = tags.utc_now()
        for item in indexed:
            if not directory.contains_track(album["album_key"], item["track_key"], item["path"]):
                continue
            path = Path(item["path"])
            if not inside(path, folder) or path.is_symlink():
                raise ValueError("Track is outside its indexed album")
            stat = path.stat()
            refreshed.append(dict(item, file_size=stat.st_size, file_mtime_ns=stat.st_mtime_ns,
                                  updated_at=now))
        with closing(self.runtime.database.connect()) as db, db:
            for item in refreshed:
                updated = db.execute(
                    "UPDATE tracks SET file_size=?,file_mtime_ns=?,updated_at=? "
                    "WHERE album_key=? AND track_key=? AND path=?",
                    (item["file_size"], item["file_mtime_ns"], item["updated_at"],
                     album["album_key"], item["track_key"], item["path"]),
                )
                if updated.rowcount != 1:
                    raise ValueError("Navidrome track changed. Reopen the report")
        self.catalog.invalidate_artist_projection()
        return refreshed

    def hydrate_tracks(
        self,
        album_id,
        *,
        refresh_embedding_stats=True,
        force_tag_read=False,
    ):
        row = self.album_row(album_id)
        if self.catalog.navidrome_connected:
            with closing(self.runtime.database.connect()) as db:
                indexed = db.execute("SELECT * FROM tracks WHERE album_key=?", (album_id,)).fetchall()
            records = self._refresh_imported_files(row, indexed)
            if refresh_embedding_stats:
                self.refresh_embedding_stats(row)
            return records
        files = self.album_files(row)
        with closing(self.runtime.database.connect()) as db:
            old = {
                item["path"]: item
                for item in db.execute(
                    "SELECT * FROM tracks WHERE album_key=?", (album_id,)
                )
            }
        records, _, _ = tags.inspect_album_tracks(
            core.AlbumDir(Path(row["path"]), files),
            album_id,
            old,
            force_read=force_tag_read,
            preserve_artist_positions=True,
            artist_separator_regex=self.catalog.artist_separator_regex,
        )
        with closing(self.runtime.database.connect()) as db, db:
            for record in records:
                record["splined_version"] = core.VERSION
                self._upsert(db, "tracks", record, "track_key")
            existing = {str(p) for p in files}
            for path in old:
                if path not in existing:
                    db.execute(
                        "DELETE FROM tracks WHERE album_key=? AND path=?",
                        (album_id, path),
                    )
        if refresh_embedding_stats:
            self.refresh_embedding_stats(row)
        self.catalog.invalidate_artist_projection()
        return records

    def ensure_tracks(self, album_id):
        """Hydrate only when the durable catalog lacks indexed album tracks."""
        row = self.album_row(album_id)
        with closing(self.runtime.database.connect()) as db:
            indexed = int(
                db.execute(
                    "SELECT count(*) FROM tracks WHERE album_key=?", (album_id,)
                ).fetchone()[0]
            )
        expected = int(row["track_count"] or 0)
        return self.hydrate_tracks(album_id) if indexed < expected else []

    def indexed_tracks(self, album_id, track_keys):
        """Return only explicitly requested indexed tracks, in request order."""
        requested = [str(key) for key in track_keys]
        if not requested:
            return []
        placeholders = ",".join("?" for _ in requested)
        with closing(self.runtime.database.connect()) as db:
            rows = list(
                db.execute(
                    "SELECT * FROM tracks WHERE album_key=? "
                    f"AND track_key IN ({placeholders})",
                    (album_id, *requested),
                )
            )
        by_key = {str(row["track_key"]): row for row in rows}
        return [by_key[key] for key in requested if key in by_key]

    def hydrate_selected_tracks(self, album_id, track_keys):
        """Refresh tag metadata for selected tracks without scanning the album."""
        row = self.album_row(album_id)
        indexed = self.indexed_tracks(album_id, track_keys)
        if len(indexed) != len(track_keys):
            raise ValueError("Choose indexed COMP tracks")
        if self.catalog.navidrome_connected:
            return self._refresh_imported_files(row, indexed)
        files = [Path(item["path"]) for item in indexed]
        old = {str(item["path"]): item for item in indexed}
        records, _, _ = tags.inspect_album_tracks(
            core.AlbumDir(Path(row["path"]), files),
            album_id,
            old,
            preserve_artist_positions=True,
            artist_separator_regex=self.catalog.artist_separator_regex,
        )
        with closing(self.runtime.database.connect()) as db, db:
            for record in records:
                record["splined_version"] = core.VERSION
                self._upsert(db, "tracks", record, "track_key")
        self.catalog.invalidate_artist_projection()
        refreshed = {str(item["track_key"]): item for item in records}
        return [refreshed[key] for key in track_keys if key in refreshed]

    def reconcile_navidrome_artwork(self, cancelled):
        """Recover missing COMP evidence and stale negative album checks during import, never on artist clicks."""
        catalog = self.catalog
        directory = catalog.navidrome_directory
        with closing(catalog.connect()) as db:
            saved = catalog._saved_comp_classifications(db)
            missing = [
                (row["album_key"], row["track_key"]) for row in db.execute(
                    "SELECT t.album_key,t.track_key,t.path FROM tracks t JOIN compilation_track_artwork a "
                    "ON a.track_path=t.path WHERE a.outcome IN ('embedded-existing','embedded-replaced')"
                ) if row["track_key"] not in saved
                and (not directory or directory.contains_track(row["album_key"], row["track_key"], row["path"]))
            ]
            mismatches = db.execute(
                "SELECT a.*, array_agg(t.path ORDER BY t.path) AS indexed_paths, "
                "(SELECT payload_json FROM cache_entries WHERE cache_key=?||a.album_key) AS last_check "
                "FROM albums a JOIN tracks t USING(album_key) "
                "WHERE a.embedded_validation_status='verified' AND a.embedded_tracks<a.track_count "
                "AND a.bypassed=0 AND a.status NOT IN ('bypassed','timeout','error') "
                "GROUP BY a.album_key", (WEB_ALBUM_MISMATCH + ":",)
            ).fetchall()

        for album_id, key in missing:
            if cancelled():
                return
            try:
                # A ledger entry alone cannot prove the current size or digest.
                with self.runtime.processing:
                    if cancelled():
                        return
                    catalog.comp_track_status(album_id, key)
            except (KeyError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
                LOGGER.debug("Deferred COMP thumbnail validation for %s", key)
        for row in mismatches:
            if cancelled():
                return
            if catalog.is_fallback_album(row):
                continue
            try:
                with self.runtime.processing:
                    self._recheck_album_mismatch(row, cancelled)
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
                LOGGER.debug("Deferred album thumbnail validation for %s", row["album_key"])

    def _recheck_album_mismatch(self, row, cancelled):
        folder = Path(row["path"])
        files = [Path(path) for path in row["indexed_paths"]]
        if (not inside(folder, self.runtime.music) or len(files) != row["track_count"]
                or any(path.is_symlink() or not inside(path, folder) for path in files)):
            return
        side = self.catalog.comp_thumbnail_side

        def signature():
            stamps = []
            for path in files:
                stat = path.stat()
                stamps.append((str(path), stat.st_size, stat.st_mtime_ns))
            return hashlib.sha256(json.dumps([side, stamps]).encode()).hexdigest()

        # Old counts have no trustworthy file stamps or preference. Check
        # those once, then avoid reopening unchanged negative results.
        before = signature()
        if row["last_check"] == json.dumps(before):
            return
        count = 0
        for path in files:
            if cancelled():
                return
            count += _track_has_preferred_embedded_artwork(path, side)
        if cancelled() or side != self.catalog.comp_thumbnail_side or signature() != before:
            return
        key = row["album_key"]
        with closing(self.catalog.connect()) as db, db:
            updated = db.execute(
                "UPDATE albums SET embedded_tracks=?,embedded_validated_at=now() "
                "WHERE album_key=? AND embedded_validated_at IS NOT DISTINCT FROM ? "
                "AND track_count=? AND embedded_validation_status='verified' "
                "AND (SELECT array_agg(path ORDER BY path) FROM tracks WHERE album_key=albums.album_key)=?::text[]",
                (count, key, row["embedded_validated_at"], len(files), row["indexed_paths"]),
            )
            if updated.rowcount == 1 and count < len(files):
                self.catalog._write_classifications(db, WEB_ALBUM_MISMATCH, [(key, before, key)])

    def refresh_embedding_stats(self, row):
        current = int(row["embedded_tracks"] or 0) if "embedded_tracks" in row else 0
        validation = "verified"
        error = ""
        preferred_side = int(self.catalog.comp_thumbnail_side)
        try:
            files = self.album_files(row)
            expected = int(row["track_count"] or 0)
            if expected > 0 and len(files) != expected:
                raise OSError(
                    f"Indexed track count {expected} does not match readable files {len(files)}"
                )
            count = sum(
                _track_has_preferred_embedded_artwork(path, preferred_side)
                for path in files
            )
        except (OSError, ValueError) as exception:
            count = current
            validation = "retry"
            error = sanitize_text(exception, limit=500)
        with closing(self.runtime.database.connect()) as db, db:
            db.execute(
                "UPDATE albums SET embedded_tracks=?,embedded_validation_status=?,"
                "embedded_validated_at=now() WHERE album_key=?",
                (count, validation, row["album_key"]),
            )
        if validation == "retry":
            self.audit(
                "embedded-artwork-validation",
                str(row["album_key"]),
                {
                    "status": validation,
                    "error": error,
                    "preferred_side": preferred_side,
                    "preserved_embedded_tracks": current,
                },
                severity="warning",
                stage="readback",
                request_status="retry",
            )
        else:
            self.catalog.remember_album_classification(row, count)
        return count

    def refresh_comp_track_baseline(self, row):
        """Publish a COMP write without reopening every track in its Album.

        Queued COMP work already verifies and reindexes each selected track at
        the write boundary. A full Album refresh immediately afterwards used
        to reopen every audio file in a large compilation, serializing the
        next interactive decision behind unrelated media reads. Rebuild the
        filesystem-change baseline from indexed stat values and the durable
        per-track completion ledger instead.
        """
        album_id = str(row["album_key"])
        with closing(self.runtime.database.connect()) as db, db:
            tracks = list(
                db.execute(
                    "SELECT track_key,path,file_size,file_mtime_ns FROM tracks "
                    "WHERE album_key=? ORDER BY path COLLATE NOCASE",
                    (album_id,),
                )
            )
            if directory := self.catalog.navidrome_directory:
                tracks = [t for t in tracks if directory.contains_track(album_id, t["track_key"], t["path"])]
            if not tracks:
                return
            paths = [Path(item["path"]) for item in tracks]
            metadata = {
                str(item["path"]): (
                    int(item["file_size"] or 0),
                    int(item["file_mtime_ns"] or 0),
                )
                for item in tracks
            }
            album = core.AlbumDir(Path(row["path"]), paths)
            album.audio_metadata = metadata
            fingerprint = _album_inventory_fingerprint(album)
            total_size = sum(value[0] for value in metadata.values())
            newest_mtime_ns = max(value[1] for value in metadata.values())
            representative = paths[0]
            representative_size, representative_mtime_ns = metadata[
                str(representative)
            ]
            completed = db.execute(
                "SELECT count(DISTINCT tracks.track_key) FROM tracks "
                "JOIN compilation_track_artwork artwork "
                "ON lower(artwork.track_path)=lower(tracks.path) "
                "WHERE tracks.album_key=? AND artwork.outcome IN "
                "('embedded-replaced','embedded-existing')",
                (album_id,),
            ).fetchone()[0]
            now = tags.utc_now()
            db.execute(
                "UPDATE albums SET representative_file=?,representative_size=?,"
                "representative_mtime_ns=?,track_count=?,inventory_fingerprint=?,"
                "embedded_tracks=?,updated_at=? WHERE album_key=?",
                (
                    str(representative), representative_size,
                    representative_mtime_ns, len(paths), fingerprint,
                    int(completed or 0), now, album_id,
                ),
            )
            db.raw.execute(
                "UPDATE catalog_change_manifest SET inventory_signature=%s,"
                "track_count=%s,total_size=%s,newest_mtime_ns=%s,updated_at=now() "
                "WHERE album_path=%s",
                (
                    fingerprint, len(paths), total_size,
                    newest_mtime_ns, str(row["path"]),
                ),
            )

    @serialized
    def save_existing_album_artwork(self, album_id: str, signature: str):
        """Accept the reviewed local album without staging or writing any media."""
        self.catalog.reload_categories()
        row = self.album_row(album_id)
        if self.catalog.is_fallback_album(row):
            raise ValueError("Use the COMP report to save individual compilation tracks")
        cover = self.catalog.album_cover_path(row, static_only=True)
        if not cover:
            raise ValueError("A readable local album cover is required")
        if not signature:
            raise ValueError("Reopen the album to review the current artwork.")
        return self._accept_existing_album(row, cover, signature=signature)

    def _accept_existing_album(self, row, cover, *, signature=None, cancelled=None):
        """Verify the existing files once, then record only the verified album."""
        album_id = row["album_key"]

        def stamp(path):
            stat = path.stat()
            return stat.st_size, stat.st_mtime_ns

        cover_stamp = stamp(cover)
        if signature is None:
            # The batch accepts the actual green cover, never a hypothetical
            # resized or upscaled version of a different source.
            candidate = scan.inspect_candidate_file(cover, "local", -2)
            cfg = self.runtime.cfg
            # A larger, approved local cover needs no conversion to be kept.
            # The exact Ideal tier is for selecting new provider candidates.
            tier = core.classify_range(min(candidate.width, candidate.height), cfg)
            projected = scan.project_candidate(candidate, cfg, core.formats(cfg))
            if (tier not in {"Ideal", "UpperRange", "Ladder"}
                    or not strict_policy.auto_eligible(candidate) or projected["policy_status"] != "accept"
                    or not projected["square"] or projected["upscaled"] or projected["cropped"]):
                core.debug_log(f"album.batch.existing review={album_id!r} "
                               f"cover={candidate.width}x{candidate.height} range={tier} "
                               f"policy={projected['policy_status']} square={projected['square']}")
                return None
        files = self.album_files(row)
        total = len(files)
        if not total or total != row["track_count"]:
            raise ValueError("The album file count changed. Refresh the library and review the album again.")
        file_stamps = [stamp(path) for path in files]
        side = int(self.catalog.comp_thumbnail_side)
        summary = embedded_album_artwork_summary(
            files, side, album_id=album_id, cover=cover, verify_pixels=True,
        )
        if summary["outside_preference"]:
            raise ValueError(f"Every track needs readable {side} × {side} front artwork. Review this album again.")
        if (not summary["save_existing_sha256"]
                or (signature is not None and summary["save_existing_sha256"] != signature)
                or cover_stamp != stamp(cover) or files != self.album_files(row)
                or file_stamps != [stamp(path) for path in files]):
            raise ValueError("The album artwork changed. Reopen the album to review the current artwork.")
        if cancelled and cancelled():
            raise core.InteractionCancelled()
        with Image.open(cover) as picture:
            width, height = picture.size
        now = tags.utc_now()
        with closing(self.runtime.database.connect()) as db, db:
            # Check membership after the physical read, including same-count
            # replacements and a Navidrome refresh during review.
            current = db.execute("SELECT * FROM albums WHERE album_key=? FOR UPDATE", (album_id,)).fetchone()
            if signature is None and current and (
                current["bypassed"] or str(current["status"]).casefold() in {"bypassed", "timeout", "partial", "error"}
                or db.execute("SELECT 1 FROM web_jobs WHERE kind='embed-album' AND payload->>'album_id'=? "
                              "AND state NOT IN ('done','failed','cancelled') LIMIT 1", (album_id,)).fetchone()
            ):
                return None
            indexed = db.execute("SELECT path FROM tracks WHERE album_key=?", (album_id,)).fetchall()
            if (not current or any(current[k] != row[k] for k in ("path", "artist_key", "track_count"))
                    or len(indexed) != total or {Path(t["path"]) for t in indexed} != set(files)):
                raise ValueError("The indexed tracks changed. Refresh the library and review the album again.")
            db.execute(
                "UPDATE albums SET status='processed',processed_at=?,updated_at=?,bypassed=0,timeout_until=NULL,"
                "selected_source='webgui-existing',cover_found=1,cover_path=?,cover_width=?,cover_height=?,"
                "embedded_tracks=?,embedded_validation_status='verified',embedded_validated_at=now() "
                "WHERE album_key=?",
                (now, now, str(cover), width, height, total, album_id),
            )
            media.update_artist_aggregate(db, current["artist_key"])
        self.catalog.remember_album_classification(current, total)
        self.catalog.invalidate_artist_projection()
        self.audit("save-existing-album-artwork", album_id, {"tracks": total, "side": side})
        return {"id": album_id, "status": "processed", "tracks": total, "embedded": total,
                "embedded_validation": "verified", "static_cover_found": True, "cover_found": True}

    @serialized
    def validate_album_embedding(self, album_id: str) -> dict[str, object]:
        """Verify one mapped Album without converting a read failure into missing art."""
        row = self.album_row(album_id)
        self.refresh_embedding_stats(row)
        with closing(self.runtime.database.connect()) as db:
            verified = db.execute(
                "SELECT embedded_tracks,track_count,embedded_validation_status,"
                "embedded_validated_at FROM albums WHERE album_key=?",
                (album_id,),
            ).fetchone()
        return {
            "album_id": album_id,
            "embedded_tracks": int(verified["embedded_tracks"] or 0),
            "track_count": int(verified["track_count"] or 0),
            "status": str(verified["embedded_validation_status"] or "unknown"),
            "validated_at": str(verified["embedded_validated_at"] or ""),
            "preferred_side": int(self.catalog.comp_thumbnail_side),
        }

    def comp_report(self, artist_id):
        album_ids = self.catalog.artist_comp_album_ids(artist_id)
        if not album_ids:
            return self.catalog.artist_comp_report(artist_id)
        placeholders = ",".join("?" for _ in album_ids)
        with closing(self.runtime.database.connect()) as db:
            albums = list(
                db.execute(
                    "SELECT albums.album_key,albums.track_count,count(tracks.track_key) AS indexed_track_count "
                    "FROM albums LEFT JOIN tracks ON tracks.album_key=albums.album_key "
                    "WHERE trim(coalesce(albums.musicbrainz_albumid,''))='' "
                    f"AND albums.album_key IN ({placeholders}) "
                    "GROUP BY albums.album_key,albums.track_count",
                    tuple(album_ids),
                )
            )
        pending = [
            row for row in albums
            if int(row["indexed_track_count"] or 0) < int(row["track_count"] or 0)
        ]
        LOGGER.info(
            "COMP report requested for artist %s; %d of %d fallback albums require track indexing",
            artist_id,
            len(pending),
            len(album_ids),
        )
        for row in pending:
            self.hydrate_tracks(row["album_key"])
        # Reuse the already-resolved Album scope. Repeating the global
        # Artist/title/path discovery query here made every COMP report pay for
        # the same identity search twice before it could render.
        report = self.catalog.artist_comp_report(artist_id, album_ids)
        LOGGER.info(
            "COMP report ready for artist %s: %d albums, %d matching tracks",
            artist_id,
            len(report),
            sum(len(group["tracks"]) for group in report),
        )
        return report

    def _retain_embedded_original_credit(self, db, album_id, path, current_stat):
        stamp = (current_stat.st_size, current_stat.st_mtime_ns)
        indexed = db.execute(
            "SELECT tracks.track_key,tracks.file_size,tracks.file_mtime_ns,cache_entries.payload_json "
            "FROM tracks JOIN cache_entries ON cache_entries.cache_key='art004:track:'||tracks.track_key "
            "AND cache_entries.album_key=tracks.album_key AND cache_entries.cache_type='art004-track' "
            "WHERE tracks.album_key=? AND tracks.path=? AND (tracks.file_size<>? OR tracks.file_mtime_ns<>?)",
            (album_id, str(path), *stamp),
        ).fetchone()
        if indexed is None:
            return
        evidence = self.catalog._matching_file_evidence(
            indexed["payload_json"], indexed["file_size"], indexed["file_mtime_ns"],
        )
        if evidence is None:
            return
        # Also covers verified tracks written before a partial attempt was retried.
        # Keep the stored credit only when the physical credit and stamp agree.
        try:
            current = tags.read_track_identity_tags(path, capture_original_artist_credit=True)
            after_read = path.stat()
        except (OSError, ValueError):
            return
        evidence.update(file_size=stamp[0], file_mtime_ns=stamp[1])
        if (after_read.st_size, after_read.st_mtime_ns) == stamp and evidence == (
            tags.original_artist_credit_payload(current, *stamp)
        ):
            self._publish_original_artist_credit(
                db, {"track_key": indexed["track_key"], "album_key": album_id}, evidence,
            )

    def refresh_album(self, album_id, *, source=None):
        row = self.album_row(album_id)
        folder = Path(row["path"])
        files = self.album_files(row)
        configured_cover = str(
            self.runtime.cfg.get("output", {}).get("file_name", "cover")
        )
        configured_stem = (configured_cover.strip() or "cover").casefold()
        local_art = sorted(
            path
            for path in folder.iterdir()
            if path.is_file()
            and not path.is_symlink()
            and path.suffix.casefold() in {".jpg", ".jpeg", ".png", ".webp"}
            and (
                path.stem.casefold().startswith("cover")
                or path.stem.casefold().startswith(configured_stem)
            )
        )
        album = core.AlbumDir(folder, files, local_art)
        cover = tags.cover_statistics(
            album,
            configured_cover,
        )
        representative = sorted(files, key=lambda value: str(value).casefold())[0]
        representative_stat = representative.stat()
        fingerprint = _album_inventory_fingerprint(
            album, not str(row["musicbrainz_albumid"] or "").strip()
        )
        manifest = _album_manifest_facts(album)
        now = tags.utc_now()
        with closing(self.runtime.database.connect()) as db, db:
            db.execute(
                "UPDATE albums SET cover_found=?,cover_path=?,cover_width=?,cover_height=?,artwork_jpeg=?,artwork_png=?,artwork_webp=?,artwork_other=?,representative_file=?,representative_size=?,representative_mtime_ns=?,track_count=?,inventory_fingerprint=?,updated_at=?,status=CASE WHEN CAST(? AS TEXT) IS NOT NULL THEN 'processed' ELSE status END,processed_at=CASE WHEN CAST(? AS TEXT) IS NOT NULL THEN ? ELSE processed_at END,selected_source=coalesce(?,selected_source) WHERE album_key=?",
                (
                    int(cover["cover_found"]),
                    str(cover["cover_path"]),
                    cover["cover_width"],
                    cover["cover_height"],
                    int(cover["artwork"]["JPEG"]),
                    int(cover["artwork"]["PNG"]),
                    int(cover["artwork"]["WEBP"]),
                    int(cover["artwork"]["OTHER"]),
                    str(representative),
                    int(representative_stat.st_size),
                    int(representative_stat.st_mtime_ns),
                    len(files),
                    fingerprint,
                    now,
                    source,
                    source,
                    now,
                    source,
                    album_id,
                ),
            )
            for path in files:
                stat = path.stat()
                if source == "webgui-embed":
                    self._retain_embedded_original_credit(db, album_id, path, stat)
                db.execute(
                    "UPDATE tracks SET file_size=?,file_mtime_ns=?,updated_at=? "
                    "WHERE album_key=? AND path=?",
                    (
                        int(stat.st_size),
                        int(stat.st_mtime_ns),
                        now,
                        album_id,
                        str(path),
                    ),
                )
            # A verified SPLINED write becomes the new filesystem baseline.
            # Refresh only this Album's existing manifest row so a following
            # change probe does not report our own cover/tag/embed operation.
            # External mutations remain visible because no general-purpose
            # catalog read calls this write-boundary refresh.
            db.raw.execute(
                "UPDATE catalog_change_manifest SET "
                "inventory_signature=%s,artwork_signature=%s,track_count=%s,"
                "total_size=%s,newest_mtime_ns=%s,updated_at=now() "
                "WHERE album_path=%s",
                (
                    fingerprint,
                    manifest["artwork_signature"],
                    manifest["track_count"],
                    manifest["total_size"],
                    manifest["newest_mtime_ns"],
                    str(folder),
                ),
            )
            media.update_artist_aggregate(db, row["artist_key"])
        self.catalog.invalidate_artist_projection()

    def preview(self, payload, *, publish=True, retained_webp: Path | None = None):
        source = self.catalog.image_source(str(payload.get("image", "")))
        kind = str(payload.get("kind", "cover"))
        # A picker click can publish a new settings snapshot during a render.
        cfg = self.runtime.cfg
        output = cfg.get("output", {})
        ranges = cfg.get("range", {})
        upscale_requested = bool(payload.get("upscale"))
        artist_art = kind in {"artist", "banner"}
        upscale_enabled = artist_art or bool(output.get("upscale_below_ideal", False))
        banner_preview = upscale_requested and kind == "banner"
        apply_upscale = upscale_requested and upscale_enabled
        ideal = int(ranges.get("ideal", 1800))
        max_percent = int(output.get("upscale_max_percent", 200))
        if artist_art:
            ideal = (round(imaging.ARTIST_BANNER_WIDTH / imaging.BANNER_ASPECT)
                     if kind == "banner" else imaging.ARTIST_PORTRAIT_IDEAL)
            max_percent = imaging.ARTIST_UPSCALE_MAX_PERCENT
        source_format = ""
        try:
            with Image.open(source if isinstance(source, Path) else BytesIO(source)) as opened:
                source_format = str(opened.format or "").casefold().replace("jpg", "jpeg")
                source_width, source_height = opened.size
                if banner_preview and opened.getexif().get(274) in {5, 6, 7, 8}:
                    source_width, source_height = source_height, source_width
                animated_webp = source_format == "webp" and int(getattr(opened, "n_frames", 1)) > 1
        except (OSError, ValueError):
            source_width = source_height = 0
            animated_webp = False
        adjustments = payload.get("adjustments") or {}
        package_adjustments = payload.get("package_adjustments") or {}
        fit = payload.get("fit") or {}
        edited = any(float(value or 0) for value in adjustments.values() if isinstance(value, (int, float))) \
            or any(float(value or 0) for value in package_adjustments.values() if isinstance(value, (int, float))) \
            or any(float(fit.get(key, default) or default) != default for key, default in (("zoom", 1), ("x", 0), ("y", 0))) \
            or (kind == "banner" and fit.get("fill") is True)
        # A verified, finished COMP JPEG can go into the next track without
        # another lossy encode. Resizing and edits still use the normal renderer.
        if (kind == "comp" and not publish and not edited and not upscale_requested
                and not fit and source_format == "jpeg"
                and source_width == source_height == int(output.get("embedded_thumbnail_size", 1200))):
            body = source.read_bytes() if isinstance(source, Path) else source
            with closing(self.runtime.database.connect()) as db:
                verified = db.execute("""SELECT 1 FROM compilation_track_artwork
                    WHERE artwork_sha256=? AND outcome IN ('embedded-replaced','embedded-existing')
                    AND source_kind <> 'operator-accepted-existing-artwork' LIMIT 1""",
                    (hashlib.sha256(body).hexdigest(),)).fetchone()
            if verified:
                with Image.open(BytesIO(body)) as jpeg:
                    if (jpeg.format == "JPEG" and jpeg.size == (source_width, source_height)
                            and jpeg.mode == "RGB" and jpeg.getexif().get(274, 1) == 1):
                        jpeg.load()
                        return {"_body": body, "_verified_comp_jpeg": True, "upscaled": False}
        bundled_art = {
            "artist": ((1800, 1800), "e4737df5582593b3632d1fbc7f078108aa7d442e26f7fe17117962e226a17be8"),
            "banner": ((1920, 1080), "1aca4587ae5994ed7e2c6502eb4b003753fa8cd6a94f67e8e3037cbe9dedc154"),
        }.get(kind)
        if bundled_art and not edited and not upscale_requested and (source_width, source_height) == bundled_art[0]:
            body = source.read_bytes() if isinstance(source, Path) else source
            if hashlib.sha256(body).hexdigest() == bundled_art[1]:
                return {
                    "image": self.catalog.image(body), "width": source_width, "height": source_height,
                    "bytes": len(body), "kind": kind, "format": "png", "upscaled": False,
                    "reason": "Original Unknown Artist Art preserved",
                }
        # Bind the write to the selected file before rendering can change its
        # bytes. The retained source is only used to render a separate still.
        derive_still = (
            kind == "cover"
            and source_format == "webp"
            and retained_webp is not None
            and isinstance(source, Path)
            and source.name.casefold() == retained_webp.name.casefold()
            and source.parent.resolve() == retained_webp.parent.resolve()
        )
        if (
            kind == "cover" and animated_webp and not derive_still
            and not edited and not upscale_requested
        ):
            body = source.read_bytes() if isinstance(source, Path) else source
            return {
                "image": self.catalog.image(body), "width": source_width,
                "height": source_height, "bytes": len(body), "kind": kind,
                "format": "webp", "upscaled": False,
                "reason": "Original animated WebP preserved",
            }
        # Explicit profile controls have already replaced the defaults. Render
        # them once, even when the same selection is also being upscaled.
        use_defaults = apply_upscale and not any(
            fx.get("_profile") for fx in (adjustments, package_adjustments)
        )
        presets = cfg.get("webgui_ui", {}).get("enhancement", {}).get("adjustment_presets", [])
        filters = next((item.get("filters") for item in presets if isinstance(item, dict) and item.get("active")), None)
        image = imaging.render(
            source,
            values=payload.get("adjustments"),
            package_values=payload.get("package_adjustments"),
            fit=payload.get("fit"),
            kind=kind,
            banner_enhancement=output if banner_preview and use_defaults else None,
            banner_filters=filters,
            upscale=banner_preview and apply_upscale,
        )
        policy_source_width, policy_source_height = (
            (source_width, source_height) if banner_preview else image.size
        )
        if use_defaults and kind in {"cover", "artist", "comp"}:
            image = imaging.apply_enhancement_defaults(image, output, filters)
        upscaled = False
        if apply_upscale and kind not in {"cover", "banner"}:
            image, upscaled, _ = imaging.upscale_to_policy(
                image, ideal, max_percent
            )
        target = "png"
        body = imaging.encode(image)
        if kind == "cover":
            if derive_still:
                target = "jpeg"
            else:
                configured = core.formats(cfg)
                target = source_format if source_format in configured else configured[0]
            with _temporary_workspace(self.runtime, "prepared-previews") as directory:
                path = directory / (uuid4().hex + ".png")
                path.write_bytes(body)
                candidate = core.Candidate(
                    core.Ref("local", "preview", ""),
                    path,
                    image.width,
                    image.height,
                    "png",
                    0,
                )
                body, info = core.prepare_final(
                    candidate, cfg, target, allow_out_of_range=True
                )
                width, height = info["width"], info["height"]
                upscaled = bool(info.get("upscaled"))
        else:
            width, height = image.size
        policy_source_short = min(policy_source_width, policy_source_height)
        output_short = min(width, height)
        applied_percent = (
            output_short / policy_source_short * 100.0
            if policy_source_short > 0
            else 100.0
        )
        requested_percent = (
            ideal / policy_source_short * 100.0
            if 0 < policy_source_short < ideal
            else 100.0
        )
        upscale_limited = bool(upscaled and output_short < ideal)
        if banner_preview:
            if source_width and source_height:
                fit_scale = max if fit.get("fill") is True else min
                applied_percent = max(100.0, fit_scale(width / source_width, height / source_height) * 100)
                requested_percent = max(
                    100.0, fit_scale(imaging.ARTIST_BANNER_WIDTH / source_width, ideal / source_height) * 100
                )
            upscaled = apply_upscale and applied_percent > 100.0
            upscale_limited = upscaled and height < ideal
            verb = "Upscaled" if upscaled else "Fitted"
            reason = f"{verb} {source_width} × {source_height} banner to {width} × {height}"
            if upscale_limited:
                reason += f" ({applied_percent:.0f}% ceiling)"
        elif upscaled:
            if upscale_limited:
                reason = (
                    f"Upscaled {policy_source_width} × {policy_source_height} → "
                    f"{width} × {height} ({applied_percent:.0f}% ceiling; "
                    f"below {ideal}px Ideal)"
                )
            else:
                reason = (
                    f"Upscaled {policy_source_width} × {policy_source_height} → "
                    f"{width} × {height} ({applied_percent:.0f}% to "
                    f"{ideal}px Ideal)"
                )
        elif upscale_requested and not upscale_enabled:
            reason = "Actual source resolution preserved because Upscale Below Ideal is off in Settings"
        elif upscale_requested and policy_source_short >= ideal:
            reason = f"Source already meets or exceeds {ideal}px Ideal; no enlargement applied"
        elif upscale_requested:
            reason = "The configured upscale ceiling prevents enlargement; source resolution preserved"
        else:
            reason = "Prepared preview; original artwork is unchanged until written"
        result = {
            "image": self.catalog.image(body) if publish else None,
            "width": width,
            "height": height,
            "bytes": len(body),
            "kind": kind,
            "format": target,
            "upscaled": upscaled,
            "source_width": policy_source_width,
            "source_height": policy_source_height,
            "ideal": ideal,
            "upscale_percent": applied_percent,
            "upscale_requested_percent": requested_percent,
            "upscale_max_percent": max_percent,
            "upscale_limited": upscale_limited,
            "embedded_thumbnail_size": int(
                output.get("embedded_thumbnail_size", 1200)
            ),
            "reason": reason,
        }
        if not publish:
            # COMP preparation consumes the rendered pixels in-process. Do not
            # first publish an uncompressed, full-size PNG through the browser
            # preview cache: a valid high-resolution candidate can exceed that
            # cache's 25 MB transport guard before it is reduced to the
            # configured embedded-thumbnail size.
            result["_body"] = body
        return result

    def _atomic_artwork(self, destination, body):
        with Image.open(BytesIO(body)) as opened:
            opened.verify()
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".splined-artwork-",
            suffix=destination.suffix,
            dir=destination.parent,
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(body)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, destination)
        finally:
            Path(temporary).unlink(missing_ok=True)

    @serialized
    def write_cover(self, payload):
        self.runtime.require_write()
        row = self.album_row(str(payload.get("album_id", "")))
        if self.catalog.is_fallback_album(row):
            raise ValueError("COMP artwork must be written to individual tracks")
        stem = str(self.runtime.cfg.get("output", {}).get("file_name", "cover"))
        core.validate_filename(stem)
        album_path = Path(row["path"])
        rendered = self.preview(
            dict(payload, kind="cover"),
            retained_webp=album_path / f"{stem}.webp",
        )
        body = self.catalog.image_bytes(rendered["image"])
        fmt = rendered["format"]
        extension = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}[fmt]
        destination = album_path / (stem + extension)
        outputs = core.canonical_cover_outputs(destination, body, stem)
        output_bodies = {
            path.resolve(strict=False): output_body for path, output_body in outputs
        }
        exact_covers = sorted(
            (
                path
                for path in Path(row["path"]).iterdir()
                if path.is_file()
                and not path.is_symlink()
                and path.stem.casefold() == stem.casefold()
                and path.suffix.casefold() in {".jpg", ".jpeg", ".png", ".webp"}
            ),
            key=lambda path: path.name.casefold(),
        )
        preserved = []
        preserve_pairs = []
        preserve = bool(self.runtime.cfg.get("output", {}).get("preserve_file", True))
        removed = []
        if preserve:
            previous = {}
            try:
                for existing in exact_covers:
                    resolved = existing.resolve(strict=False)
                    if resolved in output_bodies and existing.read_bytes() == output_bodies[resolved]:
                        continue
                    # A retained WebP source is independent of a static write.
                    if existing.suffix.casefold() == ".webp" and resolved not in output_bodies:
                        continue
                    number = 2
                    backup = existing.with_name(f"{stem}-({number}){existing.suffix}")
                    while backup.exists():
                        number += 1
                        backup = existing.with_name(f"{stem}-({number}){existing.suffix}")
                    prior = existing.read_bytes()
                    self._atomic_artwork(backup, prior)
                    if backup.read_bytes() != prior:
                        backup.unlink(missing_ok=True)
                        raise scan.QueuedArtworkVerificationError(
                            "Preserved cover did not pass byte-for-byte verification"
                        )
                    preserve_pairs.append((existing, backup))
                    preserved.append(backup.name)

                previous = {
                    path: path.read_bytes() if path.is_file() else None
                    for path, _ in outputs
                }
                for path, output_body in outputs:
                    self._atomic_artwork(path, output_body)
                    if path.read_bytes() != output_body:
                        raise scan.QueuedArtworkVerificationError(
                            "Written cover did not pass byte-for-byte readback verification"
                        )
                    with Image.open(path) as opened:
                        opened.verify()
                for existing, _ in preserve_pairs:
                    if existing.resolve(strict=False) not in output_bodies:
                        existing.unlink()
            except Exception:
                for existing, backup in preserve_pairs:
                    if backup.is_file():
                        self._atomic_artwork(existing, backup.read_bytes())
                for path, prior in previous.items():
                    if prior is None:
                        path.unlink(missing_ok=True)
                    else:
                        self._atomic_artwork(path, prior)
                for _, backup in preserve_pairs:
                    backup.unlink(missing_ok=True)
                raise
        else:
            removed = [path.name for path in core.install_canonical_cover(destination, body, stem)]

        presentation = next(
            (path for path, _ in outputs if path.suffix.casefold() != ".webp"),
            destination,
        )
        written = [path.name for path, _ in outputs if path.is_file()]
        verified = presentation.read_bytes()
        with Image.open(BytesIO(verified)) as opened:
            verified_size = [int(opened.width), int(opened.height)]
        self.refresh_album(row["album_key"], source="webgui")
        self.audit(
            "write-cover",
            row["album_key"],
            {
                "album_id": row["album_key"],
                "file": presentation.name,
                "written": written,
                "preserved": preserved,
                "removed": removed,
                "sha256": hashlib.sha256(verified).hexdigest(),
                "verified_size": verified_size,
            },
            stage="write-readback",
            request_status="verified",
        )
        return {
            "written": written,
            "preserved": preserved,
            "removed": removed,
            **rendered,
            # The verified canonical presentation, not a temporary candidate
            # handle or an arbitrary sibling cover.*, is the source of truth
            # for a following Album Track Embedding stage.
            "file": presentation.name,
            "sha256": hashlib.sha256(verified).hexdigest(),
        }

    @serialized
    def write_artist(self, payload):
        self.runtime.require_write()
        artist_id = str(payload.get("artist_id", ""))
        artist = self.catalog.artist(artist_id, require_eligible=True)
        with closing(self.catalog._connect_artist_catalog()) as db:
            owner_inputs = self.catalog._artist_owner_inputs(db)
            canonical, aliases = self.catalog._artist_identity_rows(
                db, artist_id, require_eligible=True, album_inputs=owner_inputs,
            )
            alias_ids = {artist_id, *(str(row["artist_key"]) for row in aliases)}
            physical_owners = {
                row["art004_album_key"]: row for row in aliases if "art004_album_key" in row
            }
            rows = [
                {**row, "musicbrainz_artistid": physical_owners[row["album_key"]]["musicbrainz_artistid"]}
                for row in owner_inputs if row["album_key"] in physical_owners
            ]
        targets = self.catalog._artist_art_targets_for_identity(
            canonical, aliases, rows,
            allow_managed_without_owned_album=bool(artist.get("albums")),
        )
        if not targets:
            raise ValueError("Artist has no eligible artwork destination")
        prepared = []
        for component in payload.get("components", []):
            kind = str(component.get("kind", ""))
            if kind not in {"artist", "banner"}:
                raise ValueError("Choose an artist image or banner")
            render = self.preview(dict(component, kind=kind))
            prepared.append((kind, self.catalog.image_bytes(render["image"])))
        if not prepared:
            raise ValueError("Choose artwork before writing")
        written = []
        for kind, body in prepared:
            target = targets[0].for_banner() if kind == "banner" else targets[0]
            path = write_image(
                target,
                body,
                # Artist Art is one shared, identity-scoped package. Unlike an
                # Album cover candidate, the last verified Artist Art save
                # must immediately become canonical for both clients.
                preserve_file=False,
            )
            written.append(path.name)
        self.audit("write-artist-art", artist_id, {"files": written})
        with self.catalog.lock:
            for alias_id in alias_ids:
                self.catalog.metadata_cache.pop(alias_id, None)
                self.catalog.portrait_cache.pop(alias_id, None)
        return {"written": written}

    def _persist_comp_track_authority(self, track, recording_mbid, artist_mbids):
        """Validate COMP discovery identity without changing any audio tags.

        A MusicBrainz match informs artwork selection and the current
        in-memory/catalog workflow; it never grants SPLINED tagging authority.
        """
        recording = str(recording_mbid or "").strip().casefold()
        artists = compilation._mbids(artist_mbids)
        if not core.valid_mbid(recording) or not artists:
            raise ValueError("Validated Recording and Artist IDs are required")
        path = Path(track.path).resolve()
        if not inside(path, self.runtime.music):
            raise ValueError("COMP track is outside the configured music library")
        # The COMP runner retains validated IDs in this operation's track
        # authority. No MP3/FLAC/MP4/Vorbis metadata may be saved here.

    def _comp_target(self, payload):
        artist_id = str(payload.get("artist_id", "")).strip()
        album_id = str(payload.get("album_id", "")).strip()
        track_key = str(payload.get("track_key", "")).strip()
        selection = {"album_id": album_id, "track_keys": [track_key]}
        if artist_id:
            selection["artist_id"] = artist_id
        normalized = self._validate_comp_payload(selection)
        row = self.album_row(normalized["album_id"])
        selected = self.indexed_tracks(row["album_key"], [track_key])
        record = selected[0] if selected else None
        if record is None:
            raise KeyError("COMP track not found")
        path, folder = Path(record["path"]), Path(row["path"])
        if (
            not inside(folder, self.runtime.music)
            or not inside(path, folder)
            or not path.is_file()
        ):
            raise ValueError("COMP track is outside the configured music library")
        return normalized, row, record, path

    def _prepared_comp_directory(self):
        manager = getattr(self.runtime, "temporary_files", None)
        if manager is not None:
            return manager.session_workspace("prepared-comp")
        # Compatibility for reduced fixtures which predate Runtime ownership.
        directory = self.runtime.cache / "prepared-comp"
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _prepared_comp_target(self, payload, normalized):
        return {
            "artist_id": str(normalized.get("artist_id", "")),
            "album_id": str(normalized["album_id"]),
            "track_key": str(payload.get("track_key", "")),
        }

    def _load_prepared_comp(self, payload, normalized):
        prepared_id = str(payload.get("prepared_id", "")).strip().casefold()
        if not prepared_id:
            return None
        if len(prepared_id) != 32 or any(c not in "0123456789abcdef" for c in prepared_id):
            raise ValueError("Invalid prepared COMP thumbnail identity")
        directory = self._prepared_comp_directory()
        image_path = directory / (prepared_id + ".jpg")
        manifest_path = directory / (prepared_id + ".json")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            body = image_path.read_bytes()
        except (OSError, ValueError, TypeError) as error:
            raise ValueError("Prepared COMP thumbnail is unavailable; prepare it again") from error
        if manifest.get("target") != self._prepared_comp_target(payload, normalized):
            raise ValueError("Prepared COMP thumbnail belongs to a different track")
        digest = hashlib.sha256(body).hexdigest()
        if digest != str(manifest.get("sha256", "")):
            raise ValueError("Prepared COMP thumbnail failed integrity validation")
        supplied = str(payload.get("prepared_sha256", "")).strip().casefold()
        if supplied and supplied != digest:
            raise ValueError("Prepared COMP thumbnail selection changed; prepare it again")
        try:
            with Image.open(BytesIO(body)) as opened:
                width, height = opened.size
                image_format = str(opened.format or "").casefold()
        except OSError as error:
            raise ValueError("Prepared COMP thumbnail is not a supported image") from error
        side = int(self.runtime.cfg.get("output", {}).get("embedded_thumbnail_size", 1200))
        if (width, height) != (side, side) or image_format != "jpeg":
            raise ValueError("Prepared COMP thumbnail no longer matches the configured size")
        return body, {"width": width, "height": height}, "jpeg", manifest

    def _remove_prepared_comp(self, prepared_id):
        token = str(prepared_id or "").strip().casefold()
        if len(token) != 32 or any(c not in "0123456789abcdef" for c in token):
            return
        directory = self._prepared_comp_directory()
        (directory / (token + ".jpg")).unlink(missing_ok=True)
        (directory / (token + ".json")).unlink(missing_ok=True)

    def _prepare_comp_embedded(self, payload, normalized=None):
        if payload.get("prepared_id"):
            normalized = normalized or self._comp_target(payload)[0]
            prepared = self._load_prepared_comp(payload, normalized)
            if prepared is not None:
                return prepared
        rendered = self.preview(dict(payload, kind="comp"), publish=False)
        source = rendered.pop("_body")
        side = int(
            self.runtime.cfg.get("output", {}).get("embedded_thumbnail_size", 1200)
        )
        if rendered.pop("_verified_comp_jpeg", False):
            return source, {"width": side, "height": side}, "jpeg", rendered
        with Image.open(BytesIO(source)) as opened:
            image = imaging.prepare_embedded_thumbnail(opened, side)
            body = imaging.encode(image, "jpeg")
        return body, {"width": side, "height": side}, "jpeg", rendered

    def prepare_comp_thumbnail(self, payload):
        normalized, row, record, _ = self._comp_target(payload)
        fresh = dict(payload)
        fresh.pop("prepared_id", None)
        fresh.pop("prepared_sha256", None)
        body, info, image_format, rendered = self._prepare_comp_embedded(
            fresh, normalized
        )
        prepared_id = uuid4().hex
        digest = hashlib.sha256(body).hexdigest()
        manifest = {
            "version": 1,
            "prepared_id": prepared_id,
            "sha256": digest,
            "format": image_format,
            "width": info["width"],
            "height": info["height"],
            "bytes": len(body),
            "upscaled": bool(rendered.get("upscaled")),
            "target": self._prepared_comp_target(payload, normalized),
        }
        directory = self._prepared_comp_directory()
        image_path = directory / (prepared_id + ".jpg")
        manifest_path = directory / (prepared_id + ".json")
        descriptor, temporary = tempfile.mkstemp(
            prefix=".prepared-", suffix=".jpg", dir=directory
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(body)
            os.replace(temporary, image_path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".prepared-", suffix=".json", dir=directory
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(manifest, handle, sort_keys=True)
            os.replace(temporary, manifest_path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        self.audit(
            "prepare-comp-thumbnail",
            record["track_key"],
            {"album_id": row["album_key"], "side": info["width"], "sha256": digest},
        )
        return {
            **manifest,
            "image": self.catalog.image(body),
            "upscaled": bool(manifest.get("upscaled")),
            "audio_written": False,
        }

    @staticmethod
    def _verify_comp_embedded(track, body, info):
        """Read back one queued COMP write before completion can be recorded."""
        raw_path = getattr(track, "path", None)
        if raw_path is None and hasattr(track, "get"):
            raw_path = track.get("path")
        path = Path(raw_path)
        verified = embedded_track_artwork_bytes(path)
        if (
            not verified
            or hashlib.sha256(verified).digest() != hashlib.sha256(body).digest()
        ):
            raise scan.QueuedArtworkVerificationError(
                "Embedded COMP artwork verification failed for " + path.name
            )
        expected = (int(info.get("width", 0)), int(info.get("height", 0)))
        if expected[0] <= 0 or expected[0] != expected[1]:
            raise scan.QueuedArtworkVerificationError(
                "Preferred COMP artwork dimensions are not square"
            )
        try:
            with Image.open(BytesIO(verified)) as opened:
                if opened.size != expected:
                    raise scan.QueuedArtworkVerificationError(
                        "Embedded COMP artwork did not verify at the preferred square size"
                    )
        except OSError as error:
            raise scan.QueuedArtworkVerificationError(
                "Embedded COMP artwork readback is not a supported image"
            ) from error
        return True

    def _navidrome_comp_match(self, track):
        try:
            directory = self._live_comp_directory(track)
        except ValueError:
            return False
        if directory is None:
            return False
        with closing(self.catalog.connect()) as db:
            return directory.corroborates(db, track, embedded_track_artwork_bytes)

    def _verified_comp_edit(self, path, original, recording, artists):
        """Only carry independent credits across an edit of the same verified front."""
        if not original:
            return False
        with closing(self.runtime.database.connect()) as db:
            saved = db.execute(
                "SELECT artist_mbid FROM compilation_track_artwork "
                "WHERE track_path=? AND artwork_sha256=? AND lower(recording_mbid)=? "
                "AND outcome IN ('embedded-existing','embedded-replaced') "
                "AND source_kind NOT IN ('operator-accepted-existing-artwork','navidrome-existing-artwork')",
                (str(path), hashlib.sha256(original).hexdigest(), recording),
            ).fetchone()
        return saved is not None and compilation._mbids(saved["artist_mbid"]) == artists

    def _verified_comp_evidence(self, path, record, *, original=None):
        """Keep the IDs we actually checked, without rewriting the Navidrome import."""
        try:
            track = core.read_track(Path(path))
            recording = core.valid_mbid(str(track.recording_mbid or ""))
            artists = compilation._mbids(track.artist_mbid)
            indexed_recording = str(record.get("musicbrainz_recordingid") or "").strip().lower()
            indexed_artists = str(record.get("musicbrainz_artistid") or "").strip()
            if (not recording or not artists or (indexed_recording and indexed_recording != recording.lower())
                    or (indexed_artists and compilation._mbids(indexed_artists) != artists)):
                core.debug_log("comp.direct.identity missing_or_conflicting_ids")
                return None
            directory = self.catalog.navidrome_directory
            if directory and not (indexed_recording and indexed_artists):
                # A blank imported field is not a conflict. Require the same
                # indexed song and check any IDs on its individual credits.
                with closing(self.catalog.connect()) as db:
                    source = db.raw.execute(
                        "SELECT title,artist,recording,participants FROM public.tracks "
                        "WHERE source_track=%s AND album_key=%s",
                        (record["track_key"], record["album_key"]),
                    ).fetchone()
                if not source or not directory.matches_import(track, source):
                    return None
                credits = json.loads(source["participants"])["roles"]["artist"]
                if any(compilation._mbids(c.get("mbzArtistId")) - artists for c in credits):
                    return None
            if not (self._verified_comp_edit(path, original, recording, artists)
                    or self._navidrome_comp_match(track)):
                return None
            return dict(record, musicbrainz_recordingid=recording, musicbrainz_artistid="; ".join(sorted(artists)))
        except Exception as error:
            core.debug_log(
                "compilation.direct.authority_validation_failed "
                f"file={str(path)!r} error={type(error).__name__!r}"
            )
            return None

    def _write_comp_resize(self, db, row, record, body, resize):
        """Write only after the reviewed track and its completion row are locked."""
        self.runtime.require_write()
        path = Path(record["path"])
        directory = self.catalog.navidrome_directory
        if (path.is_symlink() or not inside(path, Path(row["path"])) or
                (directory and not directory.contains_track(row["album_key"], record["track_key"], str(path)))):
            raise ValueError("Track is outside its indexed COMP album")
        self.catalog.backup_comp_artwork(path, resize.original)
        before, current = resize.stamp, path.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (current.st_size, current.st_mtime_ns, current.st_ino):
            raise ValueError("Track changed before resizing")
        info = {"width": resize.side, "height": resize.side}
        compilation.replace_embedded_artwork(path, body, resize.image_format, info)
        self._verify_comp_embedded(record, body, info)
        stamp = path.stat()
        self._retain_embedded_original_credit(db, row["album_key"], path, stamp)
        db.execute(
            "UPDATE tracks SET file_size=?,file_mtime_ns=?,updated_at=? WHERE album_key=? AND track_key=?",
            (stamp.st_size, stamp.st_mtime_ns, tags.utc_now(), row["album_key"], record["track_key"]),
        )
        return dict(record, file_size=stamp.st_size, file_mtime_ns=stamp.st_mtime_ns)

    def _record_comp_track_artwork(
        self, row, record, body, outcome, *, authority_validated, existing_only=False, operator_accepted=False,
        navidrome_match=False, resize=None,
    ):
        now = tags.utc_now()
        track_path = str(record["path"])
        recording = ""
        artists = []
        if authority_validated:
            recording = core.valid_mbid(str(record.get("musicbrainz_recordingid") or ""))
            artists = sorted(compilation._mbids(record.get("musicbrainz_artistid") or ""))
        authoritative = bool(recording and artists)
        repair = resize is not None and resize.repair
        recorded = authoritative or navidrome_match or operator_accepted or (existing_only and repair)
        if existing_only and not recorded:
            return False
        with closing(self.runtime.database.connect()) as db, db:
            if recorded:
                conflict = (
                    "DO UPDATE SET recording_mbid=excluded.recording_mbid,artist_mbid=excluded.artist_mbid,"
                    "source_kind=excluded.source_kind,source_locator=excluded.source_locator,"
                    "release_mbid=excluded.release_mbid,artwork_sha256=excluded.artwork_sha256,"
                    "outcome=excluded.outcome,applied_at=excluded.applied_at,"
                    "splined_version=excluded.splined_version"
                )
                digest = hashlib.sha256(body).hexdigest()
                original_digest = hashlib.sha256(resize.original).hexdigest() if resize else digest
                if resize:
                    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?,0))", ("comp:" + row["album_key"],))
                    if db.execute(
                        "SELECT 1 FROM web_jobs WHERE kind IN ('comp','embed-album') AND payload->>'album_id'=? "
                        "AND state NOT IN ('done','failed','cancelled') LIMIT 1", (row["album_key"],),
                    ).fetchone():
                        return False
                if existing_only and not repair:
                    # Compare the original bytes, before any resize, against the reset.
                    conflict += (
                        " WHERE compilation_track_artwork.outcome='embedded-unresolved' AND ("
                        "compilation_track_artwork.source_locator<>'comp-cover-reset' OR "
                        "compilation_track_artwork.artwork_sha256<>?)"
                    )
                if existing_only and not db.execute(
                    "SELECT 1 FROM tracks JOIN albums USING (album_key) "
                    "WHERE tracks.album_key=? AND tracks.track_key=? AND tracks.path=? AND albums.path=? "
                    "FOR UPDATE OF tracks, albums",
                    (row["album_key"], record["track_key"], track_path, str(row["path"])),
                ).fetchone():
                    return False
                if repair:
                    # A preferred-size change must preserve the verified source and credits.
                    written = db.execute(
                        "UPDATE compilation_track_artwork SET artwork_sha256=?,applied_at=? "
                        "WHERE track_path=? AND artwork_sha256=? AND outcome IN ('embedded-existing','embedded-replaced')",
                        (digest, now, track_path, original_digest),
                    )
                else:
                    source_kind = (
                        "navidrome-existing-artwork" if navidrome_match else
                        "operator-accepted-existing-artwork" if operator_accepted else
                        "existing-embedded-artwork" if existing_only else "webgui-selected-artwork"
                    )
                    written = db.execute(
                        "INSERT INTO compilation_track_artwork"
                        "(track_path,recording_mbid,artist_mbid,source_kind,source_locator,"
                        "release_mbid,artwork_sha256,outcome,applied_at,splined_version) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(track_path) " + conflict,
                        (
                            track_path,
                            (recording or "") if authoritative or navidrome_match else "",
                            "; ".join(artists) if authoritative or navidrome_match else "",
                            source_kind, "comp-report", None, digest, outcome, now, core.VERSION,
                        ) + ((original_digest,) if existing_only else ()),
                    )
                if existing_only and written.rowcount != 1:
                    return False
                if resize:
                    record = self._write_comp_resize(db, row, record, body, resize)
                self.catalog.record_comp_classification(db, row["album_key"], record, body, digest)
            else:
                # A verified artwork write is not authoritative completion.
                # Remove any stale row so refresh cannot leave the track green.
                db.execute(
                    "DELETE FROM compilation_track_artwork WHERE track_path=?",
                    (track_path,),
                )
            self._update_comp_progress(db, row, now)
        self.catalog.invalidate_artist_projection()
        return recorded

    @staticmethod
    def _update_comp_progress(db, row, now):
        total = int(
            db.execute(
                "SELECT count(DISTINCT path) FROM tracks WHERE album_key=?",
                (row["album_key"],),
            ).fetchone()[0]
        )
        completed = int(
            db.execute(
                "SELECT count(DISTINCT tracks.path) FROM tracks JOIN compilation_track_artwork "
                "ON lower(compilation_track_artwork.track_path)=lower(tracks.path) "
                "WHERE tracks.album_key=? AND compilation_track_artwork.outcome "
                "IN ('embedded-replaced','embedded-existing')",
                (row["album_key"],),
            ).fetchone()[0]
        )
        db.execute(
            "INSERT INTO compilation_album_progress"
            "(album_path,total_tracks,completed_tracks,status,updated_at,splined_version) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(album_path) DO UPDATE SET "
            "total_tracks=excluded.total_tracks,completed_tracks=excluded.completed_tracks,"
            "status=excluded.status,updated_at=excluded.updated_at,"
            "splined_version=excluded.splined_version",
            (
                str(row["path"]),
                total,
                completed,
                "complete" if total and completed >= total else "incomplete",
                now,
                core.VERSION,
            ),
        )

    def _comp_identity_verifier(self):
        """Verify each destination recording independently, using local evidence first."""
        saved_identities = {}
        recording_credits = {}
        musicbrainz = None

        def verified_identity(recording, artists, *, lookup=None, local_only=False):
            nonlocal musicbrainz
            if recording not in saved_identities:
                with closing(self.runtime.database.connect()) as db:
                    rows = db.execute(
                        "SELECT artist_mbid, artwork_sha256, '' AS release_mbid FROM compilation_track_artwork "
                        "WHERE lower(recording_mbid)=? AND outcome IN ('embedded-existing','embedded-replaced') "
                        "AND source_kind NOT IN ('operator-accepted-existing-artwork','navidrome-existing-artwork') "
                        "UNION ALL SELECT t.musicbrainz_artistid, '', a.musicbrainz_albumid "
                        "FROM tracks t JOIN albums a USING(album_key) WHERE lower(t.musicbrainz_recordingid)=? "
                        "AND coalesce(a.musicbrainz_albumid,'') <> ''",
                        (recording, recording),
                    ).fetchall()
                saved_identities[recording] = {
                    frozenset(compilation._mbids(row["artist_mbid"]))
                    for row in rows
                    if core.valid_mbid(str(row["release_mbid"] or "")) or (
                        len(str(row["artwork_sha256"] or "")) == 64
                        and all(char in "0123456789abcdef" for char in row["artwork_sha256"].casefold())
                    )
                }
            if frozenset(artists) in saved_identities[recording]:
                return True
            if local_only:
                return recording in recording_credits and recording_credits[recording][0] == artists
            if recording not in recording_credits:
                if musicbrainz is None:
                    try:
                        config, cfg = self.runtime.config_file, self.runtime.cfg
                        headers, _ = core.mb_headers(config, cfg)
                        options = core.compilation_credential_options(config, cfg)
                        musicbrainz = (core.Http(), headers, options)
                    except Exception:
                        musicbrainz = ()
                credits = (compilation.lookup_recording_artist_ids(core, *musicbrainz, recording)
                           if musicbrainz else set())
                # A second copy of this recording shares the same result, including
                # a temporary outage. An unrelated recording gets its own check.
                recording_credits[recording] = credits, lookup.failure if lookup else ""
            credits, failure = recording_credits[recording]
            if lookup:
                lookup.failure = failure
            return artists.issubset(credits)

        return verified_identity

    def _comp_artwork_selection(self, artist_id, tracks):
        groups = {}
        for target in tracks:
            groups.setdefault(target["album_id"], []).append(target)
        scope = {
            group["id"]: {track["key"] for track in group["tracks"]}
            for group in self.catalog.artist_comp_report(artist_id, list(groups), verify_tracks=False)
        } if artist_id else None
        selected = []
        for album_id, targets in groups.items():
            wanted = [target["track_key"] for target in targets]
            if len(set(wanted)) != len(wanted):
                raise ValueError("Choose each indexed COMP track once")
            if scope is not None and not set(wanted).issubset(scope.get(album_id, ())):
                raise ValueError("Track is not in this Artist's COMP report")
            album = self.album_row(album_id)
            if str(album["musicbrainz_albumid"] or "").strip() or not self.catalog.is_fallback_album(album):
                raise ValueError("Choose a COMP album from the report")
            indexed = {record["track_key"]: record for record in self.indexed_tracks(album_id, wanted)}
            selected.append((album, targets, indexed))
        return selected

    @serialized
    def save_existing_comp_artwork(self, artist_id, tracks, *, retry=False, accept_existing=False):
        """Verify track-specific covers and resize only those outside the preferred size."""
        results = []
        selected = self._comp_artwork_selection(artist_id, tracks)
        verified_identity = self._comp_identity_verifier()
        skip_identity = self.runtime.cfg.get("output", {}).get("skip_save_comp_identity_verification") is True

        for album, targets, indexed in selected:
            # Re-scan once per Save, independent of the report's folder cache.
            covers = tuple(self.catalog._comp_cover_entries(Path(album["path"]), fresh=True))

            # Only a resize needs to inspect siblings. A report containing
            # preferred-size fronts can verify them without a second scan.
            @cache
            def shared_fronts():
                try:
                    return self.catalog.shared_comp_fronts(
                        album["album_key"], Path(album["path"]), {item["sha256"] for item in targets}
                    )
                except (OSError, ValueError):
                    return None

            resized_album = False
            for target in targets:
                key = target["track_key"]
                record = indexed.get(key)
                with provider_requests.musicbrainz_lookup(retry) as lookup:
                    try:
                        reason, source, resized = self._save_existing_comp_track(
                            album, record, target["sha256"], partial(verified_identity, lookup=lookup),
                            skip_identity=skip_identity, accept_existing=accept_existing and not retry,
                            allow_resize=not retry, repair=target.get("repair") is True, covers=covers,
                            shared_fronts=shared_fronts,
                        )
                    except scan.QueuedArtworkVerificationError:
                        reason, source, resized = "Resized artwork failed readback verification", "", {}
                    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
                        reason, source, resized = "Unable to verify or resize the embedded artwork", "", {}
                if source == "unverified" and lookup.failure:
                    reason = lookup.failure
                resized_album |= bool(resized)
                cover_match = source == "album-cover"
                result = {"album_id": album["album_key"], "track_key": key, "saved": not reason, "reason": reason,
                          "cover_match_sha256": "", "album_cover_match": cover_match, **resized}
                if source == "shared-front":
                    result["shared_front_sha256"] = target["sha256"]
                if source == "unverified" and lookup.failure:
                    result["musicbrainz_retry"] = lookup.retry_info()
                if source == "operator":
                    result["operator_accepted"] = True
                results.append(result)
                # Keep the browser result and the per-track diagnostic in
                # agreement without a separate PostgreSQL write for each row.
                core.runtime_log("info", (
                    f"comp.save.track album={sanitize_text(album['album_key'], limit=150)!r} "
                    f"key={sanitize_text(key, limit=150)!r} "
                    f"title={sanitize_text((record or {}).get('title'), limit=180)!r} "
                    f"outcome={'skipped' if reason else 'saved'} "
                    f"resized={bool(resized)} cover_match={cover_match} "
                    f"identity={'unchecked' if cover_match else source or 'unchecked'} reason={reason!r}"
                ))
            if resized_album:
                self.refresh_comp_track_baseline(album)
        saved = sum(result["saved"] for result in results)
        skipped = len(results) - saved
        core.runtime_log("info", f"comp.save.done selected={len(results)} saved={saved} skipped={skipped}")
        self.audit("save-existing-comp-artwork", artist_id or "COMP report", {
            "saved": saved,
            "skipped": skipped,
            "reasons": [result["reason"] for result in results if not result["saved"]],
        })
        return results

    def reset_cover_matches(self, artist_id, tracks):
        """Move reviewed cover copies to Needs art without editing media files."""
        self.runtime.require_write()
        selected = self._comp_artwork_selection(artist_id, tracks)
        directory = self.catalog.navidrome_directory
        thumbnails = {}
        stamps = {}
        cover_sets = {}
        stale = "The tracks or album cover changed. Reopen the COMP report and check Cover Match again."
        # Do the slow media reads before taking database locks. Check the bytes
        # again even if the browser just displayed a green thumbnail.
        for album, targets, indexed in selected:
            folder = Path(album["path"])
            entries = tuple(self.catalog._comp_cover_entries(folder, fresh=True))
            cover_sets[folder] = self.catalog.comp_cover_digests(folder, fresh=True)
            requested = {t["sha256"] for t in targets if t.get("shared") is True}
            shared = self.catalog.shared_comp_fronts(album["album_key"], folder, requested)
            if shared != requested:
                raise ValueError(stale)
            checked = set()
            for target in targets:
                key, digest = target["track_key"], target["sha256"]
                if key not in indexed:
                    raise ValueError(stale)
                path = Path(indexed[key]["path"])
                if (not inside(path, folder) or path in stamps or not path.is_file()
                        or (directory and not directory.contains_track(album["album_key"], key, str(path)))):
                    raise ValueError(stale)
                stamps[path] = path.stat()
                body = embedded_track_artwork_bytes(path, strict=True)
                if not body or hashlib.sha256(body).hexdigest() != digest:
                    raise ValueError(stale)
                is_shared = target.get("shared") is True
                if (digest, is_shared) not in checked:
                    # The track can contain a resized or re-encoded copy.
                    # Bind the request to its own bytes, then compare images.
                    with Image.open(BytesIO(body)) as image:
                        image.verify()
                    if not is_shared and not self.catalog.comp_album_front(folder, body, digest, entries=entries):
                        raise ValueError(stale)
                    checked.add((digest, is_shared))
                    thumbnails[digest] = _comp_row_thumbnail(body)
        for path, before in stamps.items():
            after = path.stat()
            if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
                raise ValueError(stale)
        now = tags.utc_now()
        with closing(self.runtime.database.connect()) as db, db:
            for album, targets, indexed in selected:
                db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?,0))", ("comp:" + album["album_key"],))
                if db.execute(
                    "SELECT 1 FROM web_jobs WHERE kind IN ('comp','embed-album') AND payload->>'album_id'=? "
                    "AND state NOT IN ('done','failed','cancelled') LIMIT 1", (album["album_key"],),
                ).fetchone():
                    raise ValueError("Finish queued work for this album before resetting cover matches")
                covers = self.catalog.comp_cover_digests(Path(album["path"]), fresh=True)
                if covers != cover_sets[Path(album["path"])]:
                    raise ValueError(stale)
                # An untouched copy has no verification to clear. Record a
                # digest-bound reset so it stays in Needs art on the next load.
                # Never overwrite a verification made since the report opened.
                pending = [t for t in targets if t.get("pending") is True]
                if pending:
                    marked = db.execute(
                        "INSERT INTO compilation_track_artwork AS art "
                        "(track_path,recording_mbid,artist_mbid,source_kind,source_locator,"
                        "artwork_sha256,outcome,applied_at,splined_version) "
                        "SELECT t.path,'','','comp-cover-reset','comp-cover-reset',wanted.digest,"
                        "'embedded-unresolved',?,? "
                        "FROM unnest(?::text[],?::text[],?::text[]) AS wanted(key,path,digest) "
                        "JOIN tracks t ON t.track_key=wanted.key AND t.path=wanted.path "
                        "JOIN albums a ON a.album_key=t.album_key WHERE a.album_key=? AND a.path=? "
                        "ON CONFLICT(track_path) DO UPDATE SET artwork_sha256=excluded.artwork_sha256,"
                        "source_locator=excluded.source_locator,applied_at=excluded.applied_at,"
                        "splined_version=excluded.splined_version WHERE art.outcome='embedded-unresolved' "
                        "AND (art.source_locator<>'comp-cover-reset' OR art.artwork_sha256<>excluded.artwork_sha256)",
                        (now, core.VERSION, [t["track_key"] for t in pending],
                         [str(indexed[t["track_key"]]["path"]) for t in pending], [t["sha256"] for t in pending],
                         album["album_key"], str(album["path"])),
                    )
                    if marked.rowcount != len(pending):
                        raise ValueError(stale)
                # Saved copies still require the original verification. A
                # stale row in either subset rolls the whole selection back.
                saved = [t for t in targets if t.get("pending") is not True]
                keys = [t["track_key"] for t in targets]
                changed = db.execute(
                    "UPDATE compilation_track_artwork AS art SET outcome='embedded-unresolved',"
                    "source_locator='comp-cover-reset' "
                    "FROM unnest(?::text[],?::text[],?::text[]) AS wanted(key,path,digest) "
                    "JOIN tracks t ON t.track_key=wanted.key AND t.path=wanted.path "
                    "JOIN albums a ON a.album_key=t.album_key "
                    "WHERE a.album_key=? AND a.path=? AND art.track_path=t.path AND art.artwork_sha256=wanted.digest "
                    "AND art.outcome IN ('embedded-existing','embedded-replaced')",
                    ([t["track_key"] for t in saved], [str(indexed[t["track_key"]]["path"]) for t in saved],
                     [t["sha256"] for t in saved],
                     album["album_key"], str(album["path"])),
                )
                if changed.rowcount != len(saved):
                    raise ValueError(stale)
                db.execute(
                    "DELETE FROM cache_entries WHERE album_key=? AND cache_type=? AND cache_key=ANY(?)",
                    (album["album_key"], WEB_COMP_CLASSIFICATION, [WEB_COMP_CLASSIFICATION + ":" + k for k in keys]),
                )
                self._update_comp_progress(db, album, now)
        self.catalog.invalidate_artist_projection()
        self.audit("reset-comp-cover-matches", artist_id or "COMP report", {
            "albums": len(selected), "reopened": len(tracks),
        })
        return {"reopened": len(tracks), "thumbnails": thumbnails}

    def _save_existing_comp_track(self, album, record, expected_sha256, verified_identity, *,
                                  skip_identity, accept_existing, allow_resize, repair, covers, shared_fronts):
        if record is None:
            return "Track is no longer indexed", "", {}
        path, folder = Path(record["path"]), Path(album["path"])
        if not inside(folder, self.runtime.music) or not inside(path, folder):
            return "Track is outside its indexed COMP album", "", {}
        before = path.stat()
        artwork = embedded_track_artwork_bytes(path, strict=True)
        if not artwork or hashlib.sha256(artwork).hexdigest() != expected_sha256:
            return "Artwork changed. Reopen the report to check it again", "", {}
        # A stale report or a direct request must not promote the compilation
        # cover, even when it already has the preferred dimensions.
        if self.catalog.comp_album_front(folder, artwork, expected_sha256, entries=covers):
            return "Embedded artwork matches the COMP album cover. Find track artwork.", "album-cover", {}
        resize = None
        with Image.open(BytesIO(artwork)) as image:
            side = self.catalog.comp_thumbnail_side
            if image.size != (side, side):
                if not allow_resize:
                    return "Use Save COMP to resize the embedded artwork", "", {}
                shared = shared_fronts()
                if shared is None:
                    return "Unable to check this album for shared artwork. Recheck the report.", "unchecked", {}
                if expected_sha256 in shared:
                    return "Shared artwork across artists. Use Local Matches or Launch Review.", "shared-front", {}
                self.runtime.require_write()
                body, image_format = self.catalog.prepare_comp_resize(image, side)
                if self.catalog.comp_album_front(folder, body, hashlib.sha256(body).hexdigest(), entries=covers):
                    return "Resized artwork matches the COMP album cover. Find track artwork.", "album-cover", {}
                resize = _CompResize(artwork, before, image_format, side, repair)
                artwork = body
            elif repair:
                return "Thumbnail size changed. Reopen the report", "", {}
            else:
                image.load()
        evidence = record
        navidrome_match = False
        # Save COMP accepts a picture. Only independently corroborated credits
        # can serve as identity evidence for another track.
        operator_accepted = skip_identity and not repair
        if not skip_identity and not repair:
            track = core.read_track(path)
            recording = core.valid_mbid(str(track.recording_mbid or ""))
            artists = compilation._mbids(track.artist_mbid or "")
            navidrome_match = self._navidrome_comp_match(track)
            if not navidrome_match and (not recording or not artists or not verified_identity(recording, artists)):
                if not accept_existing:
                    return "Recording and Artist IDs could not be verified", "unverified", {}
                operator_accepted = True
            evidence = {**record, "musicbrainz_recordingid": recording, "musicbrainz_artistid": "; ".join(sorted(artists))}
        after = path.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino) or not inside(path, folder):
            return "Track changed. Reopen the report to check it again", "", {}
        if not self._record_comp_track_artwork(
            album, evidence, artwork, "embedded-replaced" if resize else "embedded-existing",
            authority_validated=not operator_accepted and not repair, resize=resize,
            existing_only=True, operator_accepted=operator_accepted, navidrome_match=navidrome_match,
        ):
            return "Another operation recorded or changed this track", "", {}
        source = "repair" if repair else "operator" if operator_accepted else "navidrome" if navidrome_match else "verified"
        return "", source, ({
            "resized": True, "width": side, "height": side, "bytes": len(artwork),
            "artwork_sha256": hashlib.sha256(artwork).hexdigest(),
        } if resize else {})

    @serialized
    def embed_comp_track(self, payload):
        self.runtime.require_write()
        normalized, row, record, path = self._comp_target(payload)
        return self._write_comp_track(payload, row, record, path, *self._prepare_comp_embedded(payload, normalized))

    def _write_comp_track(self, payload, row, record, path, body, info, image_format, rendered, *,
                          matched=False, batch=False):
        artist_id = str(payload.get("artist_id", "")).strip()
        track_key = str(payload["track_key"])
        original = embedded_track_artwork_bytes(path)
        outcome = "embedded-existing" if original == body else "embedded-replaced"
        backup = None
        if original != body:
            backup_root = _storage_path(self.runtime, "embedded_originals", "embedded-backups")
            backup_root.mkdir(parents=True, exist_ok=True)
            if original:
                backup = backup_root / (
                    hashlib.sha256(
                        (str(path) + hashlib.sha256(original).hexdigest()).encode()
                    ).hexdigest()
                    + ".image"
                )
                if not backup.exists():
                    backup.write_bytes(original)
                mark_conversion_backup(backup, committed=False)
            compilation.replace_embedded_artwork(path, body, image_format, info)
        self._verify_comp_embedded(record, body, info)
        verified_body = embedded_track_artwork_bytes(path)
        refreshed_rows = self.hydrate_selected_tracks(
            row["album_key"], [track_key]
        )
        refreshed = refreshed_rows[0] if refreshed_rows else record
        evidence = refreshed if matched else self._verified_comp_evidence(path, refreshed, original=original)
        completed = self._record_comp_track_artwork(
            row,
            evidence or refreshed,
            body,
            outcome,
            authority_validated=evidence is not None,
            navidrome_match=matched,
            operator_accepted=evidence is None,
        )
        core.debug_log(f"comp.direct.result track={track_key!r} outcome={outcome} "
                       f"completion_recorded={completed} local_match={matched}")
        if not matched:
            self.refresh_embedding_stats(row)
        elif not batch:
            self.refresh_comp_track_baseline(row)
        self.audit(
            "embed-comp-track",
            track_key,
            {
                "artist_id": artist_id,
                "album_id": row["album_key"],
                "side": info["width"],
                "outcome": outcome,
                "completion_recorded": completed,
            },
        )
        artwork_sha256 = hashlib.sha256(verified_body).hexdigest()
        if backup is not None:
            mark_conversion_backup(backup, committed=True)
            discard_committed_conversion(backup)
        self._remove_prepared_comp(payload.get("prepared_id"))
        return {
            "album_id": row["album_key"],
            "track_key": track_key,
            "file": path.name,
            "status": "green" if completed else "blue",
            "completed": completed,
            "authority_required": not completed,
            "operator_accepted": evidence is None,
            "width": info["width"],
            "height": info["height"],
            "bytes": len(body),
            "image": self.catalog.image(verified_body),
            "artwork_sha256": artwork_sha256,
            "cover_match_sha256": artwork_sha256 if completed and self.catalog.comp_album_front(
                Path(row["path"]), verified_body, artwork_sha256) else "",
            "upscaled": bool(rendered.get("upscaled")),
            "outcome": outcome,
        }

    @serialized
    def embed_album(self, payload, progress=None, cancelled=None):
        self.runtime.require_write()
        if payload.get("prepared_file"):
            row, files, source = self.validate_staged_album(payload)
        else:
            row = self.album_row(str(payload.get("album_id", "")))
            if self.catalog.is_fallback_album(row):
                raise ValueError(
                    "Curated Compilations use the separate track-scoped EMBED Comp workflow"
                )
            files = self.album_files(row)
            if not self.catalog.album_release_id(row, files):
                raise ValueError(
                    "Album Track Embedding requires a valid MusicBrainz Release ID in the indexed Album"
                )
            if not files:
                raise ValueError("Album has no supported tracks")
            rendered = self.preview(dict(payload, kind="cover"))
            source = self.catalog.image_bytes(rendered["image"])
        side = int(
            payload.get("embedded_side")
            or self.runtime.cfg.get("output", {}).get(
                "embedded_thumbnail_size", 1200
            )
        )
        if payload.get("prepared_kind") == "thumbnail-v1":
            with Image.open(BytesIO(source)) as image:
                if image.size != (side, side):
                    raise ValueError(
                        "Staged artwork does not match its preferred embedded size"
                    )
            body = source
        else:
            # Backward compatibility for jobs staged before thumbnail snapshots
            # were persisted separately from the full-resolution cover.
            with Image.open(BytesIO(source)) as image:
                image = imaging.prepare_embedded_thumbnail(image, side)
                body = imaging.encode(image, "jpeg")
        return self._embed_album_files(row, files, body, side, progress, cancelled)

    def _embed_album_files(self, row, files, body, side, progress, cancelled):
        """Use the same backup, write and readback path for an explicit subset."""
        self.runtime.cache.mkdir(parents=True, exist_ok=True)
        backup_root = _storage_path(self.runtime, "embedded_originals", "embedded-backups")
        backup_root.mkdir(exist_ok=True)
        backups = []
        if progress:
            progress({"completed": 0, "total": len(files), "message": "Embedding track artwork"})
        for index, path in enumerate(files, 1):
            if cancelled and cancelled():
                raise core.InteractionCancelled()
            original = embedded_track_artwork_bytes(path)
            if original == body:
                if progress:
                    progress(
                        {"completed": index, "total": len(files), "message": path.name}
                    )
                continue
            backup = backup_root / (
                hashlib.sha256(
                    (str(path) + hashlib.sha256(original or b"").hexdigest()).encode()
                ).hexdigest()
                + ".image"
            )
            if original and not backup.exists():
                backup.write_bytes(original)
            if original:
                mark_conversion_backup(backup, committed=False)
                backups.append(backup)
            compilation.replace_embedded_artwork(
                path, body, "jpeg", {"width": side, "height": side}
            )
            verified = embedded_track_artwork_bytes(path)
            if (
                not verified
                or hashlib.sha256(verified).digest() != hashlib.sha256(body).digest()
            ):
                raise ValueError(
                    "Embedded artwork verification failed for " + path.name
                )
            if progress:
                progress(
                    {"completed": index, "total": len(files), "message": path.name}
                )
        if progress:
            progress({"completed": len(files), "total": len(files), "message": "Verifying embedded artwork across the Album"})
        for path in files:
            verified = embedded_track_artwork_bytes(path)
            if not verified or hashlib.sha256(verified).digest() != hashlib.sha256(
                body
            ).digest():
                raise ValueError(
                    "Completed Album artwork verification failed for " + path.name
                )
            with Image.open(BytesIO(verified)) as opened:
                if opened.size != (side, side):
                    raise ValueError(
                        "Completed Album artwork has the wrong preferred size for "
                        + path.name
                    )
        self.refresh_album(row["album_key"], source="webgui-embed")
        self.refresh_embedding_stats(row)
        self.audit(
            "embed-album", row["album_key"], {"tracks": len(files), "side": side}
        )
        for backup in backups:
            mark_conversion_backup(backup, committed=True)
            discard_committed_conversion(backup)
        return {
            "tracks": len(files),
            "side": side,
            "verified": True,
        }

    def _album_assist(self, http, release, sources):
        """Query enabled live sources once for this edition, before MusicBrainz."""
        enabled = [s for s in core.ALBUM_ASSISTS if s in sources]
        if not enabled or not release.artist_credit or not release.title:
            return None
        core._check_request_cancelled()
        # Search by name without starting an Apple relationship lookup on
        # MusicBrainz before the other independent sources have had a turn.
        refs, warnings = core.discover_all(http, self.runtime.config_file, self.runtime.cfg, release, enabled,
                                           mb_failover=True)
        core._check_request_cancelled()
        core.debug_log(f"album.assist sources={','.join(enabled)} refs={len(refs)} warnings={len(warnings)}")
        return release, enabled, refs, warnings

    @staticmethod
    def _indexed_release(row):
        return core.Release(core.valid_mbid(row["musicbrainz_albumid"]) or "", row["album_name"],
                            row["artist_name"], core.valid_mbid(row["musicbrainz_releasegroupid"]),
                            None, row["track_count"])

    def search_album(self, album_id, release_id=None, *, interactive_lookup=None, session=None, retry=False):
        row = self.album_row(album_id)
        mbid = release_id or str(row["musicbrainz_albumid"] or "")
        if not mbid.strip() and not self.catalog.is_fallback_album(row):
            mbid = self.catalog.album_release_id(row, self.album_files(row))
        mbid = core.valid_mbid(mbid)
        if not mbid:
            raise ValueError(
                "Choose a MusicBrainz release before searching album artwork"
            )
        http = core.Http()
        r = self.runtime
        sources = core.resolve_sources(r.cfg, None, None, [])
        release = None
        if session and not retry and not self.catalog.is_fallback_album(row):
            if release_id:
                # Only use editions returned by our own search for this session and album.
                release = self._recent_artwork.find(("edition", session, album_id, mbid))
            elif mbid == core.valid_mbid(row["musicbrainz_albumid"]):
                artist = str(row["artist_name"] or "").strip()
                title = str(row["album_name"] or "").strip()
                if artist and title:
                    group = core.valid_mbid(row["musicbrainz_releasegroupid"])
                    release = core.Release(mbid, title, artist, group, None, row["track_count"])
            if release:
                core.debug_log("album.search.metadata source=" + ("selected-release" if release_id else "index"))
        assist = None
        # An explicit metadata retry or an unhydrated manual release ID
        # must still look up that edition before artwork discovery.
        if (not retry and (release or not release_id or interactive_lookup is not None)
                and any(s in sources for s in core.ALBUM_ASSISTS) and not self.catalog.is_fallback_album(row)
                and (release or mbid == core.valid_mbid(row["musicbrainz_albumid"]))):
            assist = self._album_assist(http, release or self._indexed_release(row), sources)
        retry_info = None
        try:
            if not release:
                release = core.lookup_release(http, r.config_file, r.cfg, mbid)
        except core.MusicBrainzUnavailable as exc:
            # The Artist Albums worker may have read the ID before a refresh.
            # Never substitute a different edition's artist or title.
            if core.ui_cancelled():
                raise core.InteractionCancelled() from exc
            lookup = interactive_lookup or provider_requests.current_musicbrainz_lookup()
            if (lookup and lookup.candidate_failover and not self.catalog.is_fallback_album(row)
                    and not isinstance(exc, core.MusicBrainzRefreshUnavailable)):
                edition = (self._recent_artwork.find(("edition", session, album_id, mbid))
                           if release_id and session else None)
                if edition or not release_id or mbid == core.valid_mbid(row["musicbrainz_albumid"]):
                    result = self._album_failover(row, lookup, edition, assist=assist)
                    return self._remember_itunes_editions(album_id, result)
            if (interactive_lookup is None or isinstance(exc, core.MusicBrainzRefreshUnavailable)
                    or (release_id and mbid != core.valid_mbid(row["musicbrainz_albumid"]))
                    or self.catalog.is_fallback_album(row)):
                raise
            retry_info = interactive_lookup.retry_info()
            artist = str(row["artist_name"] or "").strip()
            title = str(row["album_name"] or "").strip()
            if not retry_info or not artist or not title:
                raise
            release = core.Release(mbid=mbid, title=title, artist_credit=artist,
                                   release_group_id=None, release_group_title=None)
            core.debug_log("album.search.indexed reason=musicbrainz-unavailable")
            core.emit_ui("activity", category="authority", state="done", source="musicbrainz",
                         message="Searching artwork sources with indexed album details")
        result = self._album_candidates(http, release, sources, retry_info=retry_info, assist=assist)
        return self._remember_itunes_editions(album_id, result)

    def _remember_itunes_editions(self, album_id, result):
        editions = {c["itunes_album"]["id"]: c["itunes_album"] for c in result["candidates"]
                    if c.get("itunes_album") and c.get("image")}
        if editions:
            known = frozenset((c["source"], c["image"]) for c in result["candidates"] if c.get("image"))
            for key in editions:
                self._recent_artwork.remember(("itunes", album_id, key), (editions, known))
        return result

    def search_itunes_nl(self, album_id, known_ids):
        """Manual market expansion uses the library album, never client-supplied search text."""
        row = self.album_row(album_id)
        sources = core.resolve_sources(self.runtime.cfg, None, None, [])
        if "itunes" not in sources or self.catalog.is_fallback_album(row):
            raise ValueError("Enable iTunes for album artwork searches")
        release = self._indexed_release(row)
        if not release.artist_credit or not release.title:
            raise ValueError("An album and artist are needed for iTunes")
        http = core.Http()
        refs = core.discover_itunes(http, self.runtime.config_file, self.runtime.cfg, release,
                                    allow_siblings=False, market="NL")
        refs = [ref for ref in refs if ref.id not in known_ids][:max(0, 50 - len(known_ids))]
        for ref in refs:
            ref.itunes_album["market"] = "NL"
        result = self._album_candidates(http, release, ["itunes"], song_refs=refs)
        return self._remember_itunes_editions(album_id, result)

    def search_itunes_edition(self, album_id, collection_id):
        """Find more artwork for a displayed edition without assigning it to the library album."""
        row = self.album_row(album_id)
        sources = core.resolve_sources(self.runtime.cfg, None, None, [])
        cached = self._recent_artwork.find(("itunes", album_id, collection_id))
        if not cached or "itunes" not in sources or self.catalog.is_fallback_album(row):
            raise ValueError("Choose an iTunes edition from a fresh search for this album")
        editions, known = cached
        edition = editions[collection_id]
        release = core.Release("", edition["title"], edition["artist"], None, None)
        # Keep the selected iTunes picture. A title search may also turn up
        # other editions, especially for a deluxe or anniversary release.
        assist = self._album_assist(core.Http(), release, sources)
        if assist:
            requested, checked, refs, issues = assist
            assist = (requested, checked, [ref for ref in refs if ref.source != "itunes"
                                           or ref.id not in editions], issues)
        result = self._failover_candidates(release, None, assist=assist,
                                           only_sources=set(sources) - _SONG_ALBUM_ID_SOURCES)
        # Duplicate pictures from the original review must not suppress fallback.
        result["candidates"] = [c for c in result["candidates"] if c.get("itunes_album")
                                or (c["source"], c["image"]) not in known]
        requires_ids = _SONG_ALBUM_ID_SOURCES.intersection(sources)
        if requires_ids and not result["candidates"]:
            result = self._additional_album_sources(release, requires_ids, result, album_review=True)
        return self._remember_itunes_editions(album_id, result)

    def _album_failover(self, row, lookup, edition=None, *, assist=None):
        return self._failover_candidates(edition or self._indexed_release(row), lookup, assist=assist)

    def _failover_candidates(self, release, lookup, *, song_album=False, seed=None, assist=None,
                             only_sources=None):
        core._check_request_cancelled()
        if not (release.title or "").strip() or not (release.artist_credit or "").strip():
            raise ValueError("MusicBrainz unavailable. An album and album artist are needed for candidate search.")
        sources = core.resolve_sources(self.runtime.cfg, None, None, [])
        sources = [s for s in sources if (only_sources is None or s in only_sources)
                   and (s != "coverartarchive" or release.mbid)
                   and (s != "lastfm" or not song_album)
                   and (s != "fanarttv" or release.release_group_id)
                   and (s != "musicbrainz" or release.release_group_id or release.mbid)]
        prefix = "MusicBrainz 503 · " if lookup and lookup.candidate_failover else ""
        core.emit_ui("activity", category="provider", state="start", source="candidates",
                     message=prefix + "Searching artwork sources · " + release.title)
        result = self._album_candidates(core.Http(), release, sources, mb_failover=True, seed=seed, assist=assist)
        result.update(musicbrainz_retry=lookup.retry_info() if lookup else None,
                      artist=release.artist_credit, album=release.title)
        operation = "album" if song_album else "linked" if lookup is None else "failover"
        core.debug_log(f"candidate.{operation} sources={len(sources)} "
                       f"results={len(result['candidates'])}")
        return result

    def _song_previews(self, albums, pictures, sources, offset=0, existing=()):
        """Page over ranked picture URLs. Keep pictureless editions in the album picker."""
        core._check_request_cancelled()
        unique = {}
        for album in albums:
            ref = pictures.get(album["album_key"])
            if ref and ref.url:
                unique.setdefault(ref.url, (ref, album))
        page = list(unique.values())[offset:offset + comp_songs.PREVIEW_SIZE]
        result = dict(candidates=[], warnings=[])
        if not page:
            return result
        end = offset + len(page)
        available = {item["album_key"]: item for item in existing if item.get("album_key")}
        pending = [ref for ref, album in page if album["album_key"] not in available]
        if pending:
            core.emit_ui("activity", category="provider", state="start", source="candidates",
                         message=f"Loading iTunes artwork · {offset + 1}–{end} of {len(unique)}")
            labels = {ref.id: album for ref, album in page}
            result = self._album_candidates(core.Http(), None, sources, song_refs=pending, labels=labels)
            available.update((item["album_key"], item) for item in result["candidates"])
        result["candidates"] = [available[a["album_key"]] for _, a in page if a["album_key"] in available]
        result["preview_range"] = dict(first=offset + 1, last=end, total=len(unique),
                                       album_key=page[0][1]["album_key"])
        return result

    def _song_candidates(self, track, duration, sources, market, pictures, *, retry=False, credits=(), previous=None):
        http = core.Http()
        hits, hint = comp_songs.find(self.runtime, http, track, duration, sources, market,
                                    retry=retry, credits=credits)
        for ref, label in hits:
            if ref.url and (previous is None or label["album_key"] not in pictures):
                pictures[label["album_key"]] = ref
        albums = [label for _, label in hits]
        existing = ()
        if previous:
            # A manual market expansion shares the same 50-edition limit.
            if not albums:
                return None
            albums = comp_songs.album_choices(previous["albums"] + albums)
            existing = previous["candidates"]
        result = self._song_previews(albums, pictures, sources, existing=existing)
        if hint and not hits and set(sources) - _SONG_ALBUM_ID_SOURCES - {"lastfm"}:
            # A single Last.fm album needs no edition choice. Use its names
            # for artwork only. An explicit MB search passes Last.fm alone.
            result = self._selected_song_album(hint, pictures, sources, allow_mb=False)
            result.update(selected_album=hint["album_key"],
                          more_album_sources=bool(_SONG_ALBUM_ID_SOURCES.intersection(sources)))
        result.update(albums=albums + ([hint] if hint else []),
                      lastfm=hint, offer_nl="itunes" in sources and market == "US")
        core.debug_log(f"comp.song market={market} collections={len(hits)} pictures={len(result['candidates'])} "
                       f"lastfm_hint={bool(hint)}")
        return result

    def _selected_song_album(self, album, pictures, sources, *, allow_mb, extend=False):
        # A selection identifies a cover search only. Never assign the
        # selected edition to the COMP recording or change its tags.
        core._check_request_cancelled()
        release = core.Release("", album["title"], album["artist"], None, None)
        requires_ids = _SONG_ALBUM_ID_SOURCES.intersection(sources)
        # Render the name-based providers first. Only a miss or a deliberate
        # request for more sources needs the release/group lookup.
        if not extend:
            assist = self._album_assist(core.Http(), release, [s for s in sources if s == "navidrome"])
            result = self._failover_candidates(release, None, song_album=True,
                                               seed=pictures.get(album["album_key"]), assist=assist)
            if not allow_mb or not requires_ids:
                return result
            if result["candidates"]:
                result["more_album_sources"] = True
                return result
        else:
            result = dict(candidates=[], warnings=[], album=album["title"], artist=album["artist"])
            if not allow_mb or not requires_ids:
                return result
        return self._additional_album_sources(release, requires_ids, result)

    def _additional_album_sources(self, release, requires_ids, result, *, album_review=False):
        current = provider_requests.current_musicbrainz_lookup() if album_review else None
        with provider_requests.musicbrainz_lookup(bool(current and current.retry)) as lookup:
            try:
                rows = core.musicbrainz_search_releases(core.Http(), self.runtime.config_file,
                    self.runtime.cfg, release.artist_credit, release.title)
                for row in rows:
                    if (core.same_text(row["artist"], release.artist_credit)
                            and core.title_match(row["title"], release.title)):
                        release.mbid = row["id"]
                        release.release_group_id = core.valid_mbid(row["release_group_id"])
                        break
            except (core.SplinedError, requests.RequestException, ValueError):
                core.debug_log("album.edition metadata unavailable" if album_review else "comp.song album metadata unavailable")
            if release.mbid or release.release_group_id:
                additional = self._failover_candidates(release, lookup, song_album=not album_review, only_sources=requires_ids)
                result["candidates"].extend(additional["candidates"])
                result["warnings"].extend(additional["warnings"])
            if lookup.failure:
                result["warnings"].insert(0, lookup.failure)
                if album_review:
                    result["musicbrainz_retry"] = lookup.retry_info()
            return result

    def _album_candidates(self, http, release, sources, *, retry_info=None, mb_failover=False,
                          song_refs=None, labels=None, seed=None, assist=None):
        r = self.runtime
        if release and not release.release_group_id and "coverartarchive" in sources:
            # Both archive sources would fetch the same exact edition.
            sources = [source for source in sources if source != "musicbrainz"]
        if core.ui_cancelled():
            raise core.InteractionCancelled()
        if song_refs is not None:
            refs, warnings = song_refs, []
        else:
            refs, warnings, search = [], [], list(sources)
            itunes_searched_title = ""
            if assist:
                requested, checked, earlier, issues = assist
                if (requested.mbid == release.mbid and core.same_text(requested.artist_credit, release.artist_credit)
                        and core.same_text(requested.title, release.title)):
                    # A newly resolved group title can still help Last.fm on a miss.
                    if (release.release_group_title and not requested.release_group_title
                            and not any(ref.source == "lastfm" for ref in earlier)):
                        checked = [s for s in checked if s != "lastfm"]
                    # An exact Apple link or a newly available group can add
                    # editions. Do not repeat the indexed album name search.
                    if "itunes" in checked and not mb_failover and (
                            any(core.apple_album_id_from_url(url) for url in release.external_urls
                                if url not in requested.external_urls)
                            or (not any(ref.source == "itunes" for ref in earlier)
                                and (release.release_group_id or release.release_group_title))):
                        checked = [s for s in checked if s != "itunes"]
                        itunes_searched_title = requested.title
                    search = [s for s in search if s not in checked]
                    refs.extend(ref for ref in earlier if ref.source in sources)
                    warnings.extend(issues)
            if seed and seed.source in sources:
                refs.append(seed)
                search = [s for s in search if s != seed.source]
            if search:
                found, issues = core.discover_all(http, r.config_file, r.cfg, release, search,
                                                   mb_failover=mb_failover, itunes_searched_title=itunes_searched_title)
                refs.extend(found)
                warnings.extend(issues)
            refs.sort(key=lambda ref: sources.index(ref.source))
        if core.ui_cancelled():
            raise core.InteractionCancelled()
        with _temporary_workspace(r, "web-candidates") as cache:
            found, download_warnings = core.download_candidates(
                http, refs, sources, cache, r.cfg, clean_first=False
            )
            if core.ui_cancelled():
                raise core.InteractionCancelled()
            warnings.extend(download_warnings)
            strict_policy.apply(found, r.cfg, core.source_policy)
            format_order = core.formats(r.cfg)
            suggested = core.select_best(found, r.cfg, format_order)
            candidates = []
            for candidate in found:
                if core.ui_cancelled():
                    raise core.InteractionCancelled()
                target_format = core.target_format_for_candidate(candidate, format_order)
                projected = core.project_candidate(candidate, r.cfg, target_format)
                policy = core.source_policy(r.cfg, candidate.source)
                image = self.catalog.image(candidate.path)
                if image and candidate.ref.front and candidate.source in ("coverartarchive", "musicbrainz"):
                    # A release-group representative must never stand in for an exact front.
                    group = candidate.source == "musicbrainz" and release.release_group_id
                    key = ("release-group", group) if group else ("release", release.mbid)
                    self._recent_artwork.remember(key, {
                        "image": image, "width": candidate.width, "height": candidate.height,
                        "bytes": candidate.path.stat().st_size, "source": "MusicBrainz / Cover Art Archive",
                        "entity": key[0], "identity": key[1],
                    })
                edition = candidate.ref.itunes_album if candidate.source == "itunes" and not labels else None
                group = comp_songs.album_group({}, edition["title"], edition["artist"]) if edition else (
                    comp_songs.album_group({}, release.title, release.artist_credit) if release and not labels else None)
                candidates.append(
                    {
                        "name": candidate.path.name,
                        **({"provider": candidate.source} if mb_failover or labels else {}),
                        **(labels[candidate.ref.id] if labels else {}),
                        **({"group": group} if group else {}),
                        **({"itunes_album": {"market": "US", **edition}} if edition else {}),
                        "source": core.provider_label(candidate.source),
                        "kind": "cover",
                        "image": image,
                        "width": candidate.width,
                        "height": candidate.height,
                        "bytes": candidate.path.stat().st_size,
                        "acceptable": projected["acceptable"],
                        "range_class": projected["range_type"],
                        "source_range_class": core.classify_range(
                            candidate.short_side, r.cfg
                        ),
                        "projected_width": projected["width"],
                        "projected_height": projected["height"],
                        "recommended": candidate is suggested,
                        "upscaled": projected["upscaled"],
                        "policy_status": projected["policy_status"],
                        "policy_reason": projected["policy_reason"],
                        "strict_override_active": policy["strict_override"],
                        "strict_status": candidate.strict_status,
                        "strict_reason": candidate.strict_reason,
                    }
                )
        messages = [core._redact_log_message(str(item)) for item in warnings]
        if retry_info:
            messages.insert(0, f"{retry_info['message']} · Using indexed album details")
        return {"candidates": candidates, "warnings": messages,
                **({"musicbrainz_retry": retry_info} if retry_info else {})}

    def _album_choice_token(self, session, row, release_id):
        # Only a result returned by Apply IDs for this session and local Album
        # can authorize a manual match. Never accept a bare ID from the client.
        scope = [session, row["album_key"], row["path"], row["album_name"],
                 row["track_count"], release_id]
        return hmac.digest(self._album_choice_key, json.dumps(scope).encode(), "sha256").hex()

    @staticmethod
    def _manual_album_inventory(row, files, release_id):
        folder = Path(row["path"])
        if (not files or len(files) != row["track_count"]
                or any(file.parent != folder or file.is_symlink() or not file.is_file()
                       for file in files)):
            raise ValueError("The Album track inventory changed. Review the Album and stage it again.")
        scope = [row["album_key"], row["path"], row["album_name"], release_id,
                 sorted(file.name for file in files)]
        return hashlib.sha256(json.dumps(scope).encode()).hexdigest()

    @serialized
    def stage_album(self, payload, *, session=None):
        self.runtime.require_write()
        row = self.album_row(str(payload.get("album_id", "")))
        if self.catalog.is_fallback_album(row):
            raise ValueError(
                "Curated Compilations use the separate track-scoped EMBED Comp workflow"
            )
        files = self.album_files(row)
        manual = {}
        if "album_choice" in payload:
            choice = payload["album_choice"]
            if not session or not isinstance(choice, dict):
                raise ValueError("Select an Album from MusicBrainz Advanced before staging.")
            album_mbid = core.valid_mbid(str(choice.get("id", "")))
            if not album_mbid or not hmac.compare_digest(
                self._album_choice_token(session, row, album_mbid).encode(),
                str(choice.get("token", "")).encode(),
            ):
                raise ValueError("The MusicBrainz Advanced selection expired or changed. Select the Album again.")
            # Persist only validated job authority. The session token never
            # enters the queue, the catalog or the media files.
            manual = {"applied_release": album_mbid,
                      "applied_inventory": self._manual_album_inventory(row, files, album_mbid)}
        else:
            album_mbid = self.catalog.album_release_id(row, files)
        if not album_mbid and payload.get("owner_selected") is True:
            # Explicit EMBED Batch can target a local album without claiming
            # a MusicBrainz identity. Bind it to the files selected at staging.
            manual = {"owner_inventory": self._manual_album_inventory(row, files, "")}
        elif not album_mbid:
            raise ValueError(
                "Album Track Embedding requires a valid MusicBrainz Release ID in the indexed Album"
            )
        if not files:
            raise ValueError("Album has no supported tracks to stage")
        # EMBED Batch uses the same configured canonical-cover transaction as
        # WRITE Cover. Its verified readback—not whichever cover.* happens to
        # be discovered later—is snapshotted for every track in this job.
        result = self.write_cover(payload)
        authoritative_cover = Path(row["path"]) / str(result["file"])
        cover_body = authoritative_cover.read_bytes()
        if hashlib.sha256(cover_body).hexdigest() != result["sha256"]:
            raise ValueError("The written Album cover changed before embedding was staged")
        side = int(
            self.runtime.cfg.get("output", {}).get(
                "embedded_thumbnail_size", 1200
            )
        )
        with Image.open(BytesIO(cover_body)) as opened:
            thumbnail = imaging.prepare_embedded_thumbnail(opened, side)
            prepared_body = imaging.encode(thumbnail, "jpeg")
        directory = _storage_path(self.runtime, "staged_artwork", "staged-artwork")
        directory.mkdir(parents=True, exist_ok=True)
        cover_suffix = authoritative_cover.suffix.casefold()
        if cover_suffix not in {".jpg", ".jpeg", ".png"}:
            raise ValueError("The verified Album presentation is not a static cover")
        cover_name = uuid4().hex + cover_suffix
        prepared_name = uuid4().hex + ".jpg"
        try:
            self._atomic_artwork(directory / cover_name, cover_body)
            self._atomic_artwork(directory / prepared_name, prepared_body)
        except Exception:
            (directory / cover_name).unlink(missing_ok=True)
            (directory / prepared_name).unlink(missing_ok=True)
            raise
        return {
            "album_id": row["album_key"],
            "album_path": row["path"],
            "album_mbid": album_mbid,
            **manual,
            "library_root": str(self.runtime.music),
            "name": row["album_name"],
            "artist": row["artist_name"],
            # Persist filenames and hashes, never a process-signed image URL.
            # Queue reads issue a fresh bounded handle for the current server.
            "cover": None,
            "cover_width": result["width"],
            "cover_height": result["height"],
            "embedded_side": side,
            "embedded_tracks": int(row["embedded_tracks"] or 0),
            "prepared_file": prepared_name,
            "prepared_kind": "thumbnail-v1",
            "sha256": hashlib.sha256(prepared_body).hexdigest(),
            "cover_file": cover_name,
            "cover_sha256": hashlib.sha256(cover_body).hexdigest(),
            "preferred_size": self.album_has_preferred_artwork(files, side),
            "tracks": len(files),
        }

    def _staged_artwork_path(self, payload, file_field):
        name = str(payload.get(file_field, "")).strip()
        directory = _storage_path(self.runtime, "staged_artwork", "staged-artwork")
        path = directory / name
        if not name or path.name != name or not inside(path, directory):
            raise ValueError("Staged artwork is unavailable")
        return path

    def _staged_artwork_bytes(self, payload, file_field, hash_field):
        path = self._staged_artwork_path(payload, file_field)
        try:
            body = path.read_bytes()
        except OSError as error:
            raise ValueError("Staged artwork is unavailable") from error
        expected = str(payload.get(hash_field, "")).strip()
        if not expected or hashlib.sha256(body).hexdigest() != expected:
            raise ValueError("Staged artwork failed verification")
        return path, body

    @staticmethod
    def album_has_preferred_artwork(files, side):
        if not files:
            return False
        for path in files:
            body = embedded_track_artwork_bytes(path)
            if not body:
                return False
            try:
                with Image.open(BytesIO(body)) as opened:
                    if opened.size != (side, side):
                        return False
            except (OSError, ValueError):
                return False
        return True

    def validate_staged_album(self, payload):
        album_id = str(payload.get("album_id", "")).strip()
        if payload.get("library_root") != str(self.runtime.music):
            raise ValueError("The staged music library changed; stage this Album again")
        try:
            row = self.album_row(album_id)
        except KeyError as error:
            raise ValueError(
                "The staged Album is no longer indexed; restore it or remove this job"
            ) from error
        if self.catalog.is_fallback_album(row):
            raise ValueError(
                "The staged Album is now inside Curated Compilations; remove this "
                "Album job and use track-scoped COMP work"
            )
        files = self.album_files(row)
        if "owner_inventory" in payload:
            if (payload.get("album_mbid") != "" or "applied_release" in payload
                    or "applied_inventory" in payload or payload.get("artist") != row["artist_name"]
                    or payload.get("tracks") != len(files)
                    or payload["owner_inventory"] != self._manual_album_inventory(row, files, "")):
                raise ValueError("The selected Album inventory changed. Review the Album and stage it again.")
        else:
            self._validate_staged_release(payload, row, files)
        if payload.get("album_path") != row["path"]:
            raise ValueError(
                "The staged Album location changed; restore it or stage the relocated Album again"
            )
        if not files:
            raise ValueError("The staged Album no longer has supported tracks")
        _, source = self._staged_artwork_bytes(payload, "prepared_file", "sha256")
        side = int(payload.get("embedded_side") or 0)
        if not 300 <= side <= 4000:
            raise ValueError("The staged embedded-thumbnail preference is invalid")
        if payload.get("prepared_kind") == "thumbnail-v1":
            try:
                with Image.open(BytesIO(source)) as opened:
                    if opened.size != (side, side):
                        raise ValueError(
                            "Staged artwork does not match its preferred embedded size"
                        )
            except OSError as error:
                raise ValueError("Staged artwork is unreadable") from error
        return row, files, source

    def _validate_staged_release(self, payload, row, files):
        if "applied_release" in payload or "applied_inventory" in payload:
            current_mbid = core.valid_mbid(str(payload.get("applied_release", "")))
            if (not current_mbid or payload.get("name") != row["album_name"]
                    or payload.get("tracks") != len(files)
                    or payload.get("applied_inventory") != self._manual_album_inventory(row, files, current_mbid)):
                raise ValueError("The staged MusicBrainz Advanced match changed. Review the Album and stage it again.")
        else:
            current_mbid = self.catalog.album_release_id(row, files)
        if not current_mbid:
            raise ValueError(
                "The staged Album no longer has a valid MusicBrainz Release ID; "
                "remove this Album job and stage the current Album after its indexed identity is available"
            )
        staged_mbid = str(payload.get("album_mbid", "")).strip()
        if not core.valid_mbid(staged_mbid):
            raise ValueError(
                "The staged Album identity is invalid; remove it and stage the current Album"
            )
        if current_mbid.casefold() != staged_mbid.casefold():
            raise ValueError(
                "The staged Album identity changed; remove it and stage the current Album"
            )

    def staged_album_status(self, payload):
        projected = dict(payload)
        preview_field = "cover_file" if payload.get("cover_file") else "prepared_file"
        try:
            # Staged previews live with the job, even when the configured
            # temporary and persistent cache roots coincide.
            preview = self._staged_artwork_path(payload, preview_field)
            projected["cover"] = self.catalog.image(preview, snapshot_temporary=False)
        except (OSError, ValueError):
            projected["cover"] = None
        return projected

    def staged_album_diagnostic(self, payload):
        preview_field, digest_field = (
            ("cover_file", "cover_sha256")
            if payload.get("cover_file")
            else ("prepared_file", "sha256")
        )
        preview_error = prepared_error = ""
        try:
            self._staged_artwork_bytes(payload, preview_field, digest_field)
        except (KeyError, OSError, ValueError) as error:
            preview_error = str(error)
        try:
            self.validate_staged_album(payload)
        except (KeyError, OSError, ValueError) as error:
            prepared_error = str(error)
        return {"preview_error": preview_error, "prepared_error": prepared_error}

    def remove_staged_artwork(self, payload):
        directory = _storage_path(self.runtime, "staged_artwork", "staged-artwork")
        for field in ("prepared_file", "cover_file"):
            name = str(payload.get(field, "")).strip()
            path = directory / name
            if name and path.name == name and inside(path, directory):
                path.unlink(missing_ok=True)

    def _validate_comp_payload(self, payload):
        """Resolve an explicit COMP selection without widening its scope."""
        album_id = str(payload.get("album_id", "")).strip()
        row = self.album_row(album_id)
        if str(row["musicbrainz_albumid"] or "").strip():
            raise ValueError("This album is not a COMP fallback album")

        requested = payload.get("track_keys")
        if (
            not isinstance(requested, list)
            or not requested
            or any(not isinstance(key, str) or not key for key in requested)
            or len(set(requested)) != len(requested)
        ):
            raise ValueError("Choose explicit indexed COMP tracks")

        records = self.indexed_tracks(album_id, requested)
        indexed = {item["track_key"] for item in records}
        if any(key not in indexed for key in requested):
            raise ValueError("Choose indexed COMP tracks")

        normalized = dict(payload)
        normalized.update(
            album_id=album_id,
            track_keys=list(requested),
            name=row["album_name"],
        )
        artist_id = str(payload.get("artist_id", "")).strip()
        if artist_id:
            # Validate only the Album carried by this explicit job. Rebuilding
            # the selected Artist's complete COMP report here rechecked every
            # track in every compilation before each queued Album could start.
            report = self.catalog.artist_comp_report(artist_id, [album_id])
            group = next((item for item in report if item["id"] == album_id), None)
            scoped = {track["key"] for track in group["tracks"]} if group else set()
            if any(key not in scoped for key in requested):
                raise ValueError("Track is not in this Artist's COMP report")
            selected_artist = self.catalog.artist(artist_id)
            normalized["artist_id"] = artist_id
            normalized["artist_name"] = selected_artist["name"]
            # Keep the focused catalog Artist's MBID in the session payload.
            # The COMP runner may use it as selected-Artist authority, but no
            # audio metadata is ever changed.
            normalized["selected_artist_mbid"] = str(
                selected_artist.get("mbid") or ""
            ).strip()
        else:
            normalized.pop("artist_id", None)
            normalized.pop("artist_name", None)
            normalized.pop("selected_artist_mbid", None)
        return normalized

    @serialized
    def validate_comp_payload(self, payload):
        return self._validate_comp_payload(payload)

    def _live_comp_directory(self, track):
        directory = getattr(self.catalog, "navidrome_directory", None)
        if not directory or not self.catalog.navidrome_connected:
            return directory
        relative = Path(track.path).relative_to(directory.music).as_posix()
        keys = [key for key, (_, path) in directory.track_locations.items() if path == relative]
        if len(keys) != 1:
            raise ValueError("Refresh the Navidrome library before matching.")
        return comp_directory(self.catalog, keys)

    def _comp_local_artwork_rows(self, config_file, cfg, track, **kwargs):
        if (kwargs.get("include_artist_albums") and self.catalog.navidrome_connected
                and "match_directory" not in kwargs):
            try:
                kwargs["match_directory"] = self._live_comp_directory(track)
            except ValueError:
                # Remote review may proceed, but stale imports cannot supply a local choice.
                core.emit_ui("activity", category="provider", state="done", source="navidrome",
                             message="Navidrome unavailable · local matches could not be checked")
                return []
        return core.compilation_local_artwork_rows(config_file, cfg, track, **kwargs, catalog=self.catalog)

    @serialized
    def run_comp(self, payload, adapter):
        with pin_comp_report_policy(
            payload.get("comp_report_policy"),
            payload.get("comp_report_policy_revision"),
        ):
            return self._run_comp_with_pinned_policy(payload, adapter)

    @serialized
    def comp_local_matches(self, artist_id, targets, *, count_only=False):
        with _temporary_workspace(self.runtime, "comp-work") as cache:
            started = time.perf_counter()
            offers = comp_matches.describe(self, artist_id, targets, cache, count_only=count_only)
            matched = {key for offer in offers for key in offer["keys"]}
            core.debug_log(f"comp.local.scan tracks={len(targets)} sources={len(offers)} "
                           f"matched={len(matched)} elapsed_ms={round((time.perf_counter() - started) * 1000)} "
                           f"count_only={count_only}")
            return {"keys": sorted(matched)} if count_only else offers

    def _confirmed_report_scope(self, album_id, keys, verified):
        # Check saved tracks before the first write, even when the selection
        # spans several preferred covers in the same report.
        if not self.catalog.is_fallback_album(self.album_row(album_id)):
            raise ValueError("This album is no longer a COMP report")
        with closing(self.catalog.connect()) as db:
            rows = db.raw.execute("""
                SELECT t.track_key, t.path, a.outcome FROM splined_workspace.tracks t
                LEFT JOIN splined_workspace.compilation_track_artwork a ON a.track_path=t.path
                WHERE t.album_key=%s AND t.track_key=ANY(%s)
            """, (album_id, keys)).fetchall()
        directory = self.catalog.navidrome_directory
        return {r["track_key"]: album_id for r in rows
                if directory.contains_track(album_id, r["track_key"], r["path"])
                and (r["outcome"] not in ("embedded-existing", "embedded-replaced")
                     or r["track_key"] in verified)}

    def _embed_comp_matches(self, artist_id, current_key, source, choice, adapter, applied, results,
                            *, report_album_id="", original=None, batch_scope=None, match_directory=None):
        """Apply one confirmed local cover only to explicitly selected report tracks."""
        self.runtime.require_write()
        keys = choice.get("track_keys")
        album = source.get("source_album_key")
        source_track = source.get("source_track_key")
        verified_comp = bool(source_track and source.get("embedded_track")
                             and source.get("kind", "embedded-track") == "embedded-track"
                             and source.get("artwork_sha256") == source.get("cover_sha256"))
        artist_album = not source_track and source.get("kind") == "artist-album-cover"
        if (not (artist_id or report_album_id) or not self.catalog.navidrome_directory or not album
                or source.get("comp_match") != "navidrome" or source.get("related")
                or not (verified_comp or artist_album)
                or not isinstance(keys, list) or not all(isinstance(k, str) for k in keys)
                or current_key not in keys or len(set(keys)) != len(keys)
                or not set(keys).issubset(source.get("match_keys", ()))):
            raise ValueError("Choose matching tracks from the current COMP report")
        verified = choice.get("verified_keys", [])
        if not isinstance(verified, list) or not all(isinstance(k, str) and k in keys for k in verified):
            raise ValueError("Choose verified tracks explicitly")
        if batch_scope is not None:
            scope = batch_scope
        elif artist_id:
            report = self.catalog.artist_comp_report(artist_id, verify_tracks=False)
            scope = {t["key"]: g["id"] for g in report for t in g["tracks"]
                     if not t["completed"] or t["key"] in verified}
        else:
            scope = self._confirmed_report_scope(report_album_id, keys, verified)
        if not set(keys).issubset(scope) or (report_album_id and scope.get(current_key) != report_album_id):
            raise ValueError("The COMP report changed. Review the selected tracks again")
        directory = match_directory or comp_directory(self.catalog, keys)
        # No paths or pixels are accepted from the browser. Bind the choice to
        # the local bytes that were offered by this exact queue prompt.
        embedded = source.get("embedded_track")
        cover = Path(source["track_path"] if embedded else source["cover_path"])
        if not inside(cover, self.runtime.music) or cover.is_symlink():
            raise ValueError("The selected cover is outside the music library")
        raw = embedded_track_artwork_bytes(cover) if embedded else cover.read_bytes()
        if not raw or hashlib.sha256(raw).hexdigest() != source.get("cover_sha256"):
            raise ValueError("The selected album cover changed. Review it again")
        side = int(self.runtime.cfg.get("output", {}).get("embedded_thumbnail_size", 1200))
        with Image.open(BytesIO(raw)) as opened:
            if verified_comp and opened.format == "JPEG" and opened.size == (side, side) and opened.mode == "RGB":
                opened.load()
                body = raw
            else:
                body = imaging.encode(imaging.prepare_embedded_thumbnail(opened, side), "jpeg")
        info = {"width": side, "height": side}

        def matches_source(item):
            if item["album_key"] != album or item.get("related"):
                return False
            if verified_comp:
                return (item["compilation"] and item["source_track"] == source_track
                        and item["artwork_sha256"] == source["cover_sha256"]
                        and directory.contains_track(album, source_track, str(cover)))
            return not item["compilation"]

        written = set()
        for key in keys:
            if adapter.cancelled():
                raise core.InteractionCancelled()
            target = {"album_id": scope[key], "track_key": key}
            _, row, record, path = self._comp_target(target)
            track = core.read_track(path)
            with closing(self.catalog.connect()) as db:
                matches = directory.song_matches(db, track, review=True) or []
            eligible = core.compilation_manual_track_eligible(track)[0]
            if not eligible or not any(map(matches_source, matches)):
                reason = "album-id" if not eligible else "source-changed" if matches else "no-song-match"
                core.debug_log(f"comp.local.rejected track={key!r} reason={reason} matches={len(matches)}")
                if batch_scope is not None:
                    # Keep this track pending. Every remaining selection gets its own fresh checks.
                    continue
                raise ValueError(f"Local song match changed for {path.name}. Review this track again")
            if adapter.cancelled():
                raise core.InteractionCancelled()
            result = self._write_comp_track(dict(target, artist_id=artist_id), row, record, path,
                                            body, info, "jpeg", {}, matched=True, batch=batch_scope is not None)
            written.add(str(path))
            applied.add(key)
            results.append({field: result[field] for field in (
                "album_id", "track_key", "status", "completed", "image", "width", "height", "artwork_sha256",
                "cover_match_sha256")})
            if batch_scope is None:
                adapter.progress({"comp_album_matches": list(results),
                                  "message": f"Verified {len(written)} of {len(keys)} · {source['album_name']}"})
            elif len(results) == 1 or len(results) % 10 == 0 or len(results) == len(scope):
                adapter.progress({"comp_album_matches": list(results), "completed": len(results),
                                  "total": len(scope), "message": f"Verified {len(results)} of {len(scope)} COMP tracks"})
        if original and len(written) == len(keys):
            album_row, files = original
            adapter.progress({"message": f"Embedding {len(files)} confirmed original tracks · {source['album_name']}"})
            self._embed_album_files(album_row, files, body, side, None, adapter.cancelled)
        return written

    @contextmanager
    def _comp_review_workspace(self, row):
        # The review runner reports progress for the requested subset. Even
        # after Skip or Stop, the saved album totals must cover every track.
        try:
            with _temporary_workspace(self.runtime, "comp-work") as cache:
                yield cache
        finally:
            with closing(self.runtime.database.connect()) as db, db:
                self._update_comp_progress(db, row, tags.utc_now())

    def _run_comp_with_pinned_policy(self, payload, adapter):
        self.runtime.require_write()
        r = self.runtime
        payload = self.validate_comp_payload(payload)
        row = self.album_row(payload["album_id"])
        scope_artist_id = str(payload.get("artist_id", ""))
        adapter.context = {
            "album_id": row["album_key"],
            "album": row["album_name"],
            "artist": row["artist_name"],
            "scope_artist_id": scope_artist_id,
            "scope_artist": payload.get("artist_name", ""),
            "scope_artist_mbid": payload.get("selected_artist_mbid", ""),
        }
        if "local_matches" in payload:
            try:
                with self._comp_review_workspace(row) as cache:
                    return comp_matches.apply(self, payload, adapter, cache)
            finally:
                self.refresh_comp_track_baseline(row)

        requested = payload["track_keys"]
        records = self.indexed_tracks(row["album_key"], requested)
        allowed = {item["track_key"]: item["path"] for item in records}
        selected_files = [Path(allowed[key]) for key in requested]
        progress = getattr(adapter, "progress", None)
        if callable(progress):
            progress({
                "completed": 0,
                "total": len(requested),
                "message": (
                    f"Loading {len(requested)} explicitly selected COMP "
                    f"track{'s' if len(requested) != 1 else ''} · "
                    "no other compilation tracks are included"
                ),
            })
        tracks = [core.read_track(path) for path in selected_files]
        keys_by_path = {str(Path(allowed[key])): key for key in requested}
        positions_by_path = {
            str(Path(allowed[key])): position
            for position, key in enumerate(requested, 1)
        }

        # One serialized review spans several queued compilation albums.
        # A later explicit launch always gets a new scope.
        review_id = payload.get("comp_review_id") or uuid4().hex
        if getattr(self, "_comp_review_id", None) != review_id:
            self._comp_review_id = review_id
            self._comp_applied = set()
        results = []

        def embed_matching_tracks(source, choice):
            return self._embed_comp_matches(scope_artist_id, adapter.context["track_key"], source,
                                            choice, adapter, self._comp_applied, results,
                                            report_album_id=row["album_key"])

        # Reuse one live response for the credit hint and artwork on this
        # track only. Apply Results independently rechecks the selected songs.
        live = None

        def local_artist_lookup(track):
            directory = live
            if not directory:
                return ""
            return directory.comp_artist_mbid(row["album_key"], keys_by_path[str(track.path)], track)

        def local_artwork(*args, **kwargs):
            if self.catalog.navidrome_connected and kwargs.get("include_artist_albums"):
                if not live:
                    return []
                kwargs["match_directory"] = live
            return self._comp_local_artwork_rows(*args, **kwargs)

        song_pictures = {}

        def song_candidates(track, sources, market, *, retry=False, previous=None):
            if not live or not self.catalog.navidrome_connected:
                return None
            target = live.rows.get(track.path.relative_to(live.music).as_posix())
            if not target or not target["compilation"] or not live.matches_import(track, target):
                return None
            participants = json.loads(target["participants"])
            return self._song_candidates(track, participants.get("duration"), sources, market, song_pictures,
                                         retry=retry, credits=live.song_credit_names(track, participants), previous=previous)

        def update_track_context(track):
            nonlocal live
            song_pictures.clear()
            if keys_by_path.get(str(track.path)) in self._comp_applied:
                return False
            position = positions_by_path.get(str(track.path), 1)
            adapter.context.update(
                track_key=keys_by_path.get(str(track.path), ""),
                track_file=track.path.name,
                track_title=str(track.title or track.path.name),
                track_artist=str(track.artist or ""),
            )
            track_progress = getattr(adapter, "progress", None)
            if callable(track_progress):
                focused_artist = str(
                    payload.get("artist_name") or track.artist or "Unknown Artist"
                )
                source = "live Navidrome" if self.catalog.navidrome_connected else "local library"
                track_progress({
                    "completed": position - 1,
                    "total": len(requested),
                    "message": (
                        f"Checking {source} · "
                        f"{focused_artist} — {track.title or track.path.name} · "
                        f"track {position} of {len(requested)}"
                    ),
                })

            try:
                live = comp_directory(self.catalog, [keys_by_path[str(track.path)]])
            except ValueError:
                live = None
                core.emit_ui("activity", category="provider", state="done", source="navidrome",
                             message="Navidrome unavailable · local matches could not be checked")

        def prepare_selected_artwork(request):
            if callable(progress):
                progress({"message": "Preparing COMP artwork · " + adapter.context.get("track_title", "")})
            request = dict(
                request,
                artist_id=scope_artist_id,
                album_id=row["album_key"],
                track_key=str(adapter.context.get("track_key", "")),
            )
            normalized = {
                "artist_id": scope_artist_id,
                "album_id": row["album_key"],
            }
            try:
                body, info, image_format, _ = self._prepare_comp_embedded(
                    request, normalized
                )
            except ValueError:
                # A prepared thumbnail is integrity-bound to this exact track
                # and digest. Never hide a stale or tampered prepared artifact
                # by silently replacing it with a remote fallback URL.
                if request.get("prepared_id"):
                    raise
                fallback = str(request.get("fallback_image") or "").strip()
                if not fallback or fallback == str(request.get("image") or "").strip():
                    raise
                request["image"] = fallback
                body, info, image_format, _ = self._prepare_comp_embedded(
                    request, normalized
                )
            adapter.context["prepared_id"] = str(request.get("prepared_id", ""))
            if callable(progress):
                progress({"message": "Embedding COMP artwork · " + adapter.context.get("track_title", "")})
            return body, info, image_format

        def verify_selected_artwork(track, body, info):
            if callable(progress):
                progress({"message": "Verifying COMP artwork · " + adapter.context.get("track_title", "")})
            result = self._verify_comp_embedded(track, body, info)
            self._remove_prepared_comp(adapter.context.pop("prepared_id", ""))
            return result

        def persist_track_authority(track, recording_mbid, artist_mbids):
            self._persist_comp_track_authority(
                track, recording_mbid, artist_mbids
            )

        verify_identity = self._comp_identity_verifier()

        def verify_comp_identity(track, *, local_only):
            # The editor already ran discovery. Only reuse independent evidence
            # here. An owner-selected image never supplies recording credits.
            recording = core.valid_mbid(str(track.recording_mbid or ""))
            artists = compilation._mbids(track.artist_mbid or "")
            return bool(recording and artists and verify_identity(recording, artists, local_only=local_only))

        def refresh_verified_track(track, artwork):
            track_key = keys_by_path.get(str(Path(track.path)), "")
            self.hydrate_selected_tracks(
                row["album_key"], [track_key]
            )

        discovery_state = getattr(self, "_compilation_discovery_state", None)
        if discovery_state is None:
            discovery_state = {}
            self._compilation_discovery_state = discovery_state
        summary = core.Summary()
        with self._comp_review_workspace(row) as cache:
            scan.run_manual_compilation_album(
                core.AlbumDir(Path(row["path"]), selected_files),
                tracks,
                http=core.Http(),
                config_file=r.config_file,
                cfg=r.cfg,
                sources=core.resolve_sources(r.cfg, None, None, []),
                cache=cache,
                format_order=core.formats(r.cfg),
                summary=summary,
                api_queried=set(),
                unresolved_items=[],
                state=discovery_state,
                target_track_paths={allowed[key] for key in requested},
                track_context=update_track_context,
                prepare_selected_artwork=prepare_selected_artwork,
                persist_track_authority=persist_track_authority,
                verify_embedded_artwork=verify_selected_artwork,
                refresh_verified_track=refresh_verified_track,
                embed_matching_tracks=embed_matching_tracks,
                local_artwork_lookup=local_artwork,
                local_artist_lookup=local_artist_lookup,
                candidate_failover=self._failover_candidates,
                song_candidates=song_candidates,
                song_previews=lambda albums, offset, sources: self._song_previews(
                    albums, song_pictures, sources, offset),
                search_song_album=lambda item, sources, allow_mb, **kw: self._selected_song_album(
                    item, song_pictures, sources, allow_mb=allow_mb, **kw),
                verify_comp_identity=verify_comp_identity,
                musicbrainz_results_first=True,
                find_artwork=len(requested) == 1 and payload.get("find_artwork") is True,
                selected_artist_name=str(payload.get("artist_name", "")),
                selected_artist_id=str(payload.get("selected_artist_mbid", "")),
            )
        self.refresh_comp_track_baseline(row)
        result = asdict(summary)
        states = comp_report_policy()["batch"]["completion_states"]
        result["batch_state"] = (
            states[2] if summary.failed
            else states[1] if summary.unresolved
            else states[0]
        )
        result["comp_report_policy_revision"] = payload.get(
            "comp_report_policy_revision", 0
        )
        return result

    def run_scan(self, payload, adapter):
        self.catalog.reload_categories()
        album_ids = payload.get("album_ids")
        if not album_ids and payload.get("artist_id"):
            with closing(self.runtime.database.connect()) as db:
                album_ids = [
                    row["album_key"]
                    for row in db.execute(
                        "SELECT album_key FROM albums WHERE artist_key=? "
                        "AND bypassed=0 AND lower(coalesce(status,''))<>'timeout'",
                        (payload["artist_id"],),
                    )
                ]
        if not isinstance(album_ids, list) or not album_ids:
            raise ValueError("Choose albums to process")
        rows = self.catalog.artist_album_review_rows(
            [self.album_row(album_id) for album_id in dict.fromkeys(map(str, album_ids))]
        )
        total = len(rows)
        reviewed = 0
        missing_releases = 0
        deferred_albums = []
        renewal_failed = False
        retry_info = None
        saved_albums = []
        covered_pending = 0
        adapter.progress({"completed": 0, "total": total, "message": "Loading Artist Albums"})
        for position, row in enumerate(rows, 1):
            if adapter.cancelled():
                raise core.InteractionCancelled()
            adapter.context = {
                "album_id": row["album_key"],
                "album": row["album_name"],
                "artist": row["artist_name"],
            }
            # Inspect the current folder before release resolution or provider work.
            # Existing covers that need attention stay available for manual review.
            if payload.get("artist_id"):
                try:
                    cover = self.catalog.album_cover_path(row)
                    existing = cover is not None or self.catalog.has_cover_file(Path(row["path"]).iterdir())
                except (OSError, SyntaxError, Image.DecompressionBombError):
                    # An inaccessible folder is not evidence of missing artwork.
                    covered_pending += 1
                    adapter.progress({"completed": position, "total": total,
                                      "message": "Unable to check cover · " + row["album_name"]})
                    continue
                if existing:
                    saved = None
                    if (cover and cover.suffix.casefold() != ".webp"
                            and self.runtime.cfg.get("mode") == "write"):
                        adapter.progress({"completed": position - 1, "total": total,
                                          "message": "Checking existing artwork · " + row["album_name"]})
                        try:
                            with self.runtime.processing:
                                saved = self._accept_existing_album(row, cover, cancelled=adapter.cancelled)
                        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, core.SplinedError) as exc:
                            core.debug_log(f"album.batch.existing review={row['album_key']!r} reason={exc}")
                    if saved:
                        saved_albums.append(dict(saved, cover=self.catalog.image(cover)))
                    else:
                        covered_pending += 1
                    adapter.progress({"completed": position, "total": total, "saved_albums": list(saved_albums),
                                      "message": ("Existing artwork verified · " if saved else "Review existing cover · ")
                                                 + row["album_name"]})
                    continue
            release_id = str(row["musicbrainz_albumid"] or "").strip()
            if not release_id:
                release_id = self.catalog.album_release_id(row, self.album_files(row))
            if not core.valid_mbid(release_id):
                missing_releases += 1
                adapter.progress({
                    "completed": position, "total": total,
                    "message": "MusicBrainz release needed · " + row["album_name"],
                })
                continue
            if renewal_failed:
                # One sign-in is shared across this artist. Continue checking
                # existing covers, but wait for Retry before more remote work.
                deferred_albums.append(row["album_key"])
                adapter.progress({"completed": position, "total": total,
                                  "message": "MusicBrainz unavailable, retry later · " + row["album_name"]})
                continue
            adapter.progress({
                "completed": position - 1,
                "total": total,
                "message": "Searching artwork sources · " + row["album_name"],
            })
            try:
                with provider_requests.musicbrainz_lookup(payload.get("musicbrainz_retry")) as lookup:
                    result = self.search_album(row["album_key"], release_id=release_id,
                                               interactive_lookup=lookup if payload.get("artist_id") else None)
            except core.MusicBrainzUnavailable as exc:
                if not payload.get("artist_id"):
                    raise
                if adapter.cancelled():
                    raise core.InteractionCancelled()
                deferred_albums.append(row["album_key"])
                renewal_failed = isinstance(exc, core.MusicBrainzRefreshUnavailable)
                retry_info = lookup.retry_info() or {"message": str(exc), "retry_at": 0}
                core.debug_log(f"album.batch.deferred album={row['album_key']!r} reason={exc}")
                adapter.progress({
                    "completed": position, "total": total,
                    "message": "MusicBrainz unavailable, retry later · " + row["album_name"],
                })
                continue
            candidates = result["candidates"]
            retry = result.get("musicbrainz_retry")
            answer = "k"
            if candidates:
                items = [dict(item, index=n) for n, item in enumerate(candidates, 1)]
                adapter.emit("candidates", {"items": items})
                answer = adapter.read(
                    "Choose album artwork · Using indexed album details" if retry else "Choose album artwork",
                    {
                        "kind": "normal-picker",
                        "album": row["album_name"],
                        "artist": row["artist_name"],
                        "options": items,
                    },
                )
            if answer == "b":
                self.bypass(row["album_key"], True)
                adapter.progress({"completed": position, "total": total, "message": row["album_name"]})
                continue
            if answer in {"k", "__batch_return__"}:
                # The editor returns after a successful write or stage. Only
                # unresolved skips and empty searches still need a retry.
                if answer == "k" and retry:
                    deferred_albums.append(row["album_key"])
                    retry_info = retry
                adapter.progress({"completed": position, "total": total, "message": row["album_name"]})
                continue
            if answer == "__cancel__":
                raise core.InteractionCancelled()
            if answer == "s":
                eligible = [item for item in candidates if item.get("acceptable")]
                if not eligible:
                    raise ValueError("No candidate meets the configured policy")
                candidate = eligible[0]
            elif answer.isdigit() and 1 <= int(answer) <= len(candidates):
                candidate = candidates[int(answer) - 1]
            else:
                adapter.progress({"completed": position, "total": total, "message": row["album_name"]})
                continue
            if self.runtime.cfg.get("mode") == "write":
                adapter.progress({"message": "Writing cover artwork · " + row["album_name"]})
                self.write_cover(
                    {"album_id": row["album_key"], "image": candidate["image"]}
                )
            reviewed += 1
            adapter.progress(
                {
                    "completed": position,
                    "total": total,
                    "message": row["album_name"],
                }
            )
        return {
            "reviewed": reviewed,
            "total": total,
            "missing_releases": missing_releases,
            "deferred_albums": deferred_albums,
            "musicbrainz_retry": retry_info,
            "verified_existing": len(saved_albums),
            "covered_pending": covered_pending,
            "mode": self.runtime.cfg.get("mode", "read"),
        }

    def musicbrainz(self, album_id, artist=None, title=None, *, advanced=None, session=None):
        row = self.album_row(album_id)
        assist = None
        if (advanced is None and not self.catalog.is_fallback_album(row)
                and (not artist or artist == row["artist_name"]) and (not title or title == row["album_name"])):
            sources = core.resolve_sources(self.runtime.cfg, None, None, [])
            if any(s in sources for s in core.ALBUM_ASSISTS):
                assist = self._album_assist(core.Http(), self._indexed_release(row), sources)
        try:
            results = self._musicbrainz_results(row, artist, title, advanced)
        except core.MusicBrainzUnavailable as exc:
            lookup = provider_requests.current_musicbrainz_lookup()
            if (not lookup or not lookup.candidate_failover or advanced is not None
                    or isinstance(exc, core.MusicBrainzRefreshUnavailable)
                    or self.catalog.is_fallback_album(row)
                    or artist and artist != row["artist_name"] or title and title != row["album_name"]):
                raise
            return self._remember_itunes_editions(album_id, self._album_failover(row, lookup, assist=assist))
        if results and session and not self.catalog.is_fallback_album(row):
            for result in results:
                release = core.valid_mbid(str(result.get("id", "")))
                if release and result.get("artist") and result.get("title"):
                    self._recent_artwork.remember(("edition", session, album_id, release), core.Release(
                        release, result["title"], result["artist"], core.valid_mbid(result.get("release_group_id")),
                        result.get("release_group_title") or None,
                    ))
                if release and advanced is not None:
                    result["album_choice_token"] = self._album_choice_token(session, row, release)
        if assist and assist[2]:
            pictures = self._album_candidates(core.Http(), assist[0], assist[1], assist=assist)
            if pictures["candidates"]:
                return self._remember_itunes_editions(album_id, dict(pictures, releases=results))
        return results

    def _musicbrainz_results(self, row, artist, title, advanced):
        r = self.runtime
        http = core.Http()
        advanced_query = {}
        if advanced is not None:
            fields = compilation.advanced_musicbrainz_fields(advanced)
            if fields["recording_id"] or fields["track"]:
                resolved = compilation.resolve_advanced_interactive_matches(
                    core, http, r.config_file, r.cfg,
                    SimpleNamespace(artist=row["artist_name"] if fields["track"] else ""),
                    compilation.credential_options(core, r.config_file, r.cfg), advanced,
                )
                if resolved.error and not resolved.candidates:
                    raise ValueError(resolved.error)
                return [
                    {
                        "id": item.release_mbid, "title": item.release_title,
                        "artist": item.release_artist, "date": item.release_date,
                        "country": item.country, "release_class": item.release_class,
                        "release_group_id": item.release_group_mbid,
                        "release_group_title": item.release_group_title, "score": item.score,
                        "musicbrainz_url": f"https://musicbrainz.org/release/{item.release_mbid}",
                    }
                    for item in resolved.candidates
                ]
            advanced_query["query"] = compilation.advanced_album_query(fields)
            artist, title = fields["artist"], fields["album"]
        results = core.decorate_musicbrainz_results(
            core.musicbrainz_search_releases(
                http,
                r.config_file,
                r.cfg,
                artist or row["artist_name"],
                title or row["album_name"],
                **advanced_query,
            ),
            query_artist=artist or row["artist_name"],
            query_album=title or row["album_name"],
        )
        if advanced is not None:
            results = compilation.limit_advanced_results(
                results,
                score=lambda item: int(item["score"]),
                family=lambda item: item.get("release_group_id") or item["id"],
            )
        return results

    def musicbrainz_artwork_preview(self, payload):
        """Import one explicitly identified CAA image into the bounded UI cache."""
        release_id = core.valid_mbid(str(payload.get("release_id") or ""))
        group_id = core.valid_mbid(str(payload.get("release_group_id") or ""))
        if not release_id and not group_id:
            raise ValueError("Choose a valid MusicBrainz release")
        locations = []
        if release_id:
            locations.append(("release", release_id))
        if group_id:
            locations.append(("release-group", group_id))
        http = core.Http()
        for entity, identity in locations:
            if core.ui_cancelled():
                raise core.InteractionCancelled()
            # Many release rows share one release group. A missing front
            # image must neither hammer CAA nor prevent the other lookup.
            key = (entity, identity)
            cached = self._recent_artwork.find(key)
            if cached:
                try:
                    self.catalog.image_source(cached["image"])
                except (KeyError, OSError, ValueError):
                    pass  # The bounded image store has already evicted this cover.
                else:
                    core.debug_log(f"comp.preview.hit {entity}={identity}")
                    return cached
            started = time.perf_counter()
            try:
                provider_requests.cover_failures.check(key)
                with closing(http.get(
                    f"https://coverartarchive.org/{entity}/{identity}/front",
                    headers={"Accept": "image/*"}, stream=True,
                )) as response:
                    if core.ui_cancelled():
                        raise core.InteractionCancelled()
                    status = response.status_code
                    if status == 200:
                        body = core.read_bounded_artwork_response(response, stop=core.search_stop_event())
            except provider_requests.ProviderDeferred:
                continue
            except (requests.RequestException, core.SplinedError) as exc:
                provider_requests.cover_failures.defer(key, 15, type(exc).__name__)
                core.debug_log(f"comp.preview.miss {entity}={identity} reason={type(exc).__name__}")
                continue
            core.debug_log(f"comp.preview.fetch {entity}={identity} status={status} "
                           f"elapsed_ms={round((time.perf_counter() - started) * 1000)}")
            if status != 200:
                core.debug_log(f"comp.preview.miss {entity}={identity} status={status}")
                if status in (404, 429) or status >= 500:
                    delay = provider_requests.retry_after(response) or (60 if status == 404 else 15)
                    provider_requests.cover_failures.defer(key, delay, f"HTTP {status}")
                continue
            if core.ui_cancelled():
                raise core.InteractionCancelled()
            try:
                with Image.open(BytesIO(body)) as opened:
                    width, height = opened.size
                    if width * height > 64 * 1024 * 1024:
                        continue
                    original_format = opened.format
                    # A JPEG may be an MPO containing a second picture.
                    # Send just the main frame to the browser's still image cache.
                    if original_format in {"JPEG", "PNG", "WEBP"}:
                        opened.verify()
                    elif original_format in {"MPO", "GIF", "AVIF", "TIFF", "BMP", "JPEG2000"}:
                        body, (width, height) = core.musicbrainz_still_png(opened)
                        core.debug_log(f"comp.preview.convert {entity}={identity} format={original_format} output=PNG")
                    else:
                        core.debug_log(f"comp.preview.miss {entity}={identity} format={original_format}")
                        continue
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, core.SplinedError) as exc:
                core.debug_log(f"comp.preview.miss {entity}={identity} reason={type(exc).__name__}")
                continue
            result = {
                "image": self.catalog.image(body),
                "width": int(width),
                "height": int(height),
                "bytes": len(body),
                "source": "MusicBrainz / Cover Art Archive",
                "entity": entity,
                "identity": identity,
            }
            self._recent_artwork.remember(key, result)
            return result
        raise ValueError("MusicBrainz artwork is unavailable for this release")

    @serialized
    def bypass(self, album_id, enabled):
        row = self.album_row(album_id)
        with closing(self.runtime.database.connect()) as db, db:
            db.execute(
                "UPDATE albums SET bypassed=?,status=CASE WHEN ?=1 THEN 'bypassed' WHEN processed_at IS NOT NULL THEN 'processed' ELSE 'unprocessed' END,updated_at=? WHERE album_key=?",
                (int(enabled), int(enabled), tags.utc_now(), album_id),
            )
            media.update_artist_aggregate(db, row["artist_key"])
        self.catalog.invalidate_artist_projection()
        self.audit("bypass" if enabled else "unbypass", album_id)
        return {"bypassed": bool(enabled)}
