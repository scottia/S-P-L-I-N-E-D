"""Manual, local-first artwork recovery for curated compilation tracks.

The policy is inert during normal scans. A caller must explicitly select
Compilation track-art recovery after the representative track has no Album MBID and is tagged as
a compilation. Curated Album identity is never inferred or changed; only an
approved embedded front image may be replaced.
"""

from __future__ import annotations

import base64
from collections import Counter
import copy
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from functools import partial
import hashlib
import itertools
import os
from pathlib import Path
import re
import shutil
import psycopg
import tempfile
import time
from typing import Any, Iterable
from unicodedata import normalize
from urllib.parse import urlsplit

from mutagen import File as MutagenFile
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover
import requests
from webgui import provider_requests
from webgui.provider_requests import MusicBrainzOptions
from catalog_access import connect_catalog

from splined_audio_integrity import assert_artwork_only
from webgui.comp_report_policy import (
    artist_names_compatible as shared_artist_names_compatible,
    comp_report_policy,
    focused_artist_name,
    normalize_artist_name,
)


_MBID_PATTERN = re.compile(
    r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
    r"[0-9a-f]{4}-[0-9a-f]{12}\b"
)
_EXCLUDED_SECONDARY = {"dj-mix", "live", "mixtape/street", "remix"}
_MAX_WORK_RECORDING_LOOKUPS = 8
_MUSICBRAINZ_EMBEDDED_RELEASE_LIMIT = 25
_COMP_BROWSE_PAGES_PER_LINK = 2
_ADVANCED_EDITIONS_PER_FAMILY = 20
_ADVANCED_EDITION_LIMIT = 100
_INSTALLED = False


@dataclass(frozen=True)
class ReleaseCandidate:
    recording_mbid: str
    release_mbid: str
    release_group_mbid: str
    release_class: str
    class_rank: int
    candidate_rank: int
    release_title: str
    release_artist: str
    artist_mbids_key: str
    release_date: str


@dataclass(frozen=True)
class ReleaseResolution:
    candidates: tuple[ReleaseCandidate, ...]
    source: str
    error: str = ""
    recording_title: str = ""
    recording_artist: str = ""


@dataclass(frozen=True)
class DiscoveryCandidate:
    """One operator-reviewable Recording search result and its release."""

    recording_mbid: str
    recording_title: str
    recording_artist: str
    artist_mbids_key: str
    release_mbid: str
    release_group_mbid: str
    release_class: str
    class_rank: int
    release_title: str
    release_artist: str
    release_date: str
    country: str
    score: int
    release_group_title: str = ""
    match_basis: str = "exact-recording"
    artist_album: bool | None = None


@dataclass
class _AlbumBrowseProgress:
    """Only the current track's immediate Retry may resume these pages."""

    recording: str
    artist: str
    page: int = 0
    offset: int = 0
    choices: tuple[DiscoveryCandidate, ...] = ()


@dataclass(frozen=True)
class DiscoveryResolution:
    """Windows-equivalent identity result for the COMP release workspace."""

    candidates: tuple[DiscoveryCandidate, ...]
    error: str = ""
    warnings: tuple[str, ...] = ()
    identity_status: str = "pending"
    identity_message: str = ""
    recording_status: str = "pending"
    artist_status: str = "pending"
    friendly_artist: str = ""
    friendly_title: str = ""
    focused_artist_mbid: str = ""
    used_fuzzy_search: bool = False
    recording_busy: bool = False
    # Only incomplete discovery carries these inputs into the next Retry.
    # They never become authority for an artwork write.
    retry_artists: tuple[tuple[str, str, int], ...] = field(default=(), repr=False)
    retry_recording: dict[str, Any] | None = field(default=None, repr=False, compare=False)
    retry_browse: _AlbumBrowseProgress | None = field(default=None, repr=False, compare=False)


def _truthy(value: Any) -> bool:
    return str(value or "").strip().casefold() in {
        "1", "true", "yes", "y", "on"
    }


def _mbids(value: Any) -> set[str]:
    return {
        match.group(0).casefold()
        for match in _MBID_PATTERN.finditer(str(value or ""))
    }


def _artist_key(values: Iterable[str]) -> str:
    return ",".join(sorted({value.casefold() for value in values if value}))


def manual_album_eligible(tracks: list[Any]) -> bool:
    """Eligibility is decided from the representative track only."""
    if not tracks:
        return False
    track = tracks[0]
    return not str(getattr(track, "album_mbid", "") or "").strip()


def manual_track_eligible(track: Any) -> tuple[bool, str]:
    if str(getattr(track, "album_mbid", "") or "").strip():
        return False, "Track has an Album MBID and belongs in normal scan mode"
    return True, ""


def _lucene_phrase(value: Any) -> str:
    """Quote local text for a MusicBrainz/Lucene phrase query."""
    return str(value or "").replace("\\", "\\\\").replace('"', '\\"').strip()


def credential_options(
    core: Any,
    config_file: Path,
    cfg: dict[str, Any],
) -> MusicBrainzOptions:
    """Read the exact credential JSON option names without fallback aliases."""
    options = core.musicbrainz_settings(config_file, cfg)
    if options is None:
        raise core.SplinedError("MusicBrainz is disabled by [source_policies.musicbrainz].")
    return options


def _database_path(core: Any, config_file: Path, cfg: dict[str, Any]) -> Path:
    return core.runtime_cache_dir(config_file, cfg) / "workspace"



def _artist_album_artwork_rows(
    core, connection, cfg, track, current_album_path, recording, artist_ids, release,
    album_tracks=None, *, curated_root=None, catalog=None,
):
    """Read current matching tracks from other indexed Artist Albums."""
    artist = focused_artist_name(track.artist)
    artist_key = normalize_artist_name(artist)
    title = normalize("NFKC", str(track.title)).strip().casefold()
    if not artist_key or not title:
        return []
    has_overrides = connection.execute(
        "SELECT 1 FROM (SELECT table_name AS name, 'table' AS type FROM information_schema.tables WHERE table_schema=current_schema()) AS local_tables WHERE type='table' AND name='album_categories'"
    ).fetchone()
    overrides = {
        row["album_key"]: row["category"] for row in connection.execute(
            "SELECT album_key,category FROM album_categories"
        )
    } if has_overrides else {}
    albums = connection.execute(
        "SELECT al.album_key, al.path, al.album_name, al.cover_path, al.musicbrainz_albumid, "
        "ar.artist_name, ar.musicbrainz_artistid, "
        "EXISTS(SELECT 1 FROM tracks t WHERE t.album_key=al.album_key "
        "AND lower(trim(t.title))=lower(?)) AS indexed_title "
        "FROM albums al JOIN artists ar ON ar.artist_key=al.artist_key "
        "WHERE lower(al.path)<>lower(?) AND lower(ar.artist_name)<>'various artists' "
        "ORDER BY al.release_year, al.album_name, al.path",
        (str(track.title).strip(), str(current_album_path)),
    )
    matches = []
    album_tracks = {} if album_tracks is None else album_tracks
    cover_name = str(cfg.get("output", {}).get("file_name", "cover"))
    current_folder = current_album_path.resolve()
    library_root = catalog.music.resolve() if catalog is not None else None
    for album in albums:
        if (not album["indexed_title"] and not (artist_ids & _mbids(album["musicbrainz_artistid"]))
                and not shared_artist_names_compatible(album["artist_name"], artist)):
            continue
        if core.ui_cancelled():
            raise core.InteractionCancelled()
        folder = Path(album["path"])
        resolved_folder = folder.resolve()
        if resolved_folder == current_folder or folder.is_symlink() or (
            library_root is not None and not resolved_folder.is_relative_to(library_root)
        ):
            continue
        category = overrides.get(album["album_key"], "")
        if catalog is not None:
            curated = catalog.is_fallback_album({**dict(album), "art004_manual_category": category})
        else:
            curated = category in {"fallback", "misc-curated"} or (
                not category and curated_root is not None and resolved_folder.is_relative_to(curated_root)
            )
        indexed_cover = Path(album["cover_path"] or "")
        try:
            covers = core.canonical_cover_files(folder, cover_name, include_numbered=False)
            if (indexed_cover.parent == folder and indexed_cover.is_file()
                    and not indexed_cover.is_symlink() and indexed_cover in covers):
                covers.remove(indexed_cover)
                covers.insert(0, indexed_cover)
            if folder not in album_tracks:
                tracks = sorted(
                    path for path in folder.iterdir()
                    if path.suffix.casefold() in core.AUDIO_EXTENSIONS and path.is_file() and not path.is_symlink()
                )
                album_tracks[folder] = []
                for path in tracks:
                    try:
                        album_tracks[folder].append(core.read_track(path))
                    except (OSError, core.SplinedError):
                        continue
        except OSError:
            continue
        match = None
        for local in album_tracks[folder]:
            if normalize("NFKC", local.title).strip().casefold() != title:
                continue
            local_artists = _mbids(local.artist_mbid)
            artist_id_match = bool(artist_ids & local_artists)
            if not artist_id_match and (
                (artist_ids and local_artists) or not shared_artist_names_compatible(local.artist, artist)
            ):
                continue
            source_release = core.valid_mbid(album["musicbrainz_albumid"]) or core.valid_mbid(local.album_mbid) or ""
            if release and source_release.casefold() != release:
                continue
            exact = artist_id_match and recording and recording in _mbids(local.recording_mbid)
            match = {
                "track_path": str(local.path),
                "track_title": local.title,
                "track_artist": local.artist,
                "album_path": str(folder),
                "album_name": album["album_name"],
                "album_artist": album["artist_name"],
                "musicbrainz_albumid": source_release,
                "cover_path": str(covers[0]) if covers and not curated else "",
                "embedded_track": curated or not covers,
                "kind": "embedded-track" if curated else ("artist-album-cover" if exact else "artist-album-cover-title"),
            }
            if exact:
                break
        if match:
            matches.append(match)
    return sorted(matches, key=lambda item: item["kind"] != "artist-album-cover")


def _track_isrc(track: Any) -> str:
    value = re.sub(r"[-\s]", "", str(getattr(track, "isrc", "") or "")).upper()
    return value if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}", value) else ""


def local_artwork_rows(
    core: Any,
    config_file: Path,
    cfg: dict[str, Any],
    track: Any,
    *,
    current_album_path: Path,
    release_mbid: str = "",
    include_artist_albums: bool = False,
    original_track: Any | None = None,
    album_tracks: dict[Path, list[Any]] | None = None,
    catalog=None,
    match_directory=None,
) -> list[dict[str, Any]]:
    """Offer matching local Artist Albums and verified embedded front art."""
    current_track = Path(str(getattr(track, "path", "") or ""))
    title = str(getattr(track, "title", "") or "")
    artist = str(getattr(track, "artist", "") or "")
    recording = next(iter(_mbids(getattr(track, "recording_mbid", None))), "")
    artist_ids = _mbids(getattr(track, "artist_mbid", None))
    linked_release = next(iter(_mbids(release_mbid)), "")

    def row(path: Path, release: str = "", digest: str = "") -> dict[str, Any]:
        return {
            "track_path": str(path),
            "track_title": title,
            "track_artist": artist,
            "album_path": str(path.parent),
            "album_name": path.parent.name,
            "album_artist": artist,
            "musicbrainz_albumid": release,
            "embedded_track": True,
            "artwork_sha256": digest,
        }

    found = []
    if not linked_release and current_track.parent == current_album_path and current_track.is_file():
        found.append(row(current_track))
    if catalog is None:
        database = _database_path(core, config_file, cfg)
        if not database.is_file():
            return found
        connection = connect_catalog(database, timeout=10.0)
    else:
        connection = catalog.connect()
    seen = {item["track_path"].casefold() for item in found}
    try:
        if include_artist_albums and (directory := match_directory or getattr(catalog, "navidrome_directory", None)):
            matches = directory.song_matches(connection, original_track or track, review=True)
            if matches is not None or match_directory is None:
                found[:0] = directory.local_covers(connection, current_track, recording, linked_release, matches=matches)
            if matches is not None:
                return found
        elif include_artist_albums:
            library = cfg.get("library", {})
            curated_root = library.get("curated_compilations_path")
            if curated_root and catalog is None:
                curated_root = core.resolve_path(config_file, curated_root).resolve()
                music = core.resolve_path(config_file, library.get("music_library", "")).resolve()
                if curated_root == music:
                    curated_root = None
            found[:0] = _artist_album_artwork_rows(
                core, connection, cfg, track, current_album_path, recording, artist_ids, linked_release,
                album_tracks, curated_root=curated_root or None, catalog=catalog,
            )
        if not (recording and artist_ids):
            return found
        library_root = catalog.music.resolve() if catalog is not None else None
        # Limit additional tag reads to previously completed tracks with the
        # same indexed title. An ISRC links artwork, never Recording IDs.
        isrc = _track_isrc(track)
        matches = []
        if match_directory is not None:
            events = match_directory.saved_fronts(connection, track, recording,
                                                  title if isrc and not linked_release else "")
        else:
            events = connection.execute("""
                SELECT a.track_path, a.recording_mbid, a.artist_mbid, a.release_mbid,
                       a.artwork_sha256, a.source_kind
                FROM compilation_track_artwork a
                WHERE a.outcome IN ('embedded-replaced','embedded-existing')
                  AND (lower(a.recording_mbid)=? OR (? AND a.track_path IN
                       (SELECT path FROM tracks WHERE lower(title)=lower(?))))
                ORDER BY (lower(a.recording_mbid)=?) DESC, a.applied_at DESC, a.track_path
            """, (recording, bool(isrc and title.strip() and not linked_release), title, recording))
        for event in events:
            path = Path(str(event["track_path"] or ""))
            release = str(event["release_mbid"] or "").casefold()
            digest = str(event["artwork_sha256"] or "")
            key = str(path).casefold()
            credits = _mbids(event["artist_mbid"])
            exact = event["recording_mbid"].casefold() == recording
            verified = credits == artist_ids and event["source_kind"] != "operator-accepted-existing-artwork"
            if (
                key in seen or not digest or not (credits & artist_ids) or (not exact and not verified)
                or (linked_release and release != linked_release)
                or (library_root is not None and not path.resolve().is_relative_to(library_root))
                or not path.is_file()
            ):
                continue
            if verified:
                try:
                    source = core.read_track(path)
                except (OSError, core.SplinedError):
                    continue
                if (_mbids(source.artist_mbid) != artist_ids or
                        core.valid_mbid(source.recording_mbid) != event["recording_mbid"].casefold()):
                    continue
                if not exact and (_track_isrc(source) != isrc or source.title.casefold() != title.casefold()):
                    continue
            seen.add(key)
            item = row(path, release if exact else "", digest)
            if verified:
                item["comp_match"] = "recording" if exact else "isrc"
                matches.append(item)
            else:
                found.append(item)
        # Keep artist albums first, followed by finished COMP covers ahead
        # of the current file's own embedded image.
        if matches:
            position = next((i for i, item in enumerate(found) if item.get("embedded_track")), len(found))
            found[position:position] = matches
    except psycopg.Error:
        # Older catalog snapshots may omit the COMP artwork ledger.
        pass
    finally:
        connection.close()
    return found


def _cached_releases(
    core: Any,
    config_file: Path,
    cfg: dict[str, Any],
    recording_mbid: str,
    artist_mbids_key: str,
) -> tuple[ReleaseCandidate, ...]:
    database = _database_path(core, config_file, cfg)
    if not database.is_file():
        return ()
    connection: Any | None = None
    try:
        connection = connect_catalog(database, timeout=3.0)
        rows = connection.execute(
            "SELECT c.* FROM recording_release_candidates c "
            "JOIN recording_release_lookups l "
            "ON l.recording_mbid=c.recording_mbid "
            "WHERE lower(c.recording_mbid)=lower(?) "
            "AND c.artist_mbids_key=? AND l.artist_mbids_key=? "
            "ORDER BY c.class_rank, c.candidate_rank",
            (recording_mbid, artist_mbids_key, artist_mbids_key),
        )
        return tuple(
            ReleaseCandidate(
                str(row["recording_mbid"]),
                str(row["release_mbid"]),
                str(row["release_group_mbid"] or ""),
                str(row["release_class"]),
                int(row["class_rank"]),
                int(row["candidate_rank"]),
                str(row["release_title"]),
                str(row["release_artist"]),
                str(row["artist_mbids_key"]),
                str(row["release_date"] or ""),
            )
            for row in rows
        )
    except psycopg.Error:
        return ()
    finally:
        if connection is not None:
            connection.close()


def _cache_releases(
    core: Any,
    config_file: Path,
    cfg: dict[str, Any],
    candidates: tuple[ReleaseCandidate, ...],
) -> None:
    if not candidates:
        return
    database = _database_path(core, config_file, cfg)
    connection = connect_catalog(database, timeout=10.0)
    try:
        first = candidates[0]
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with connection:
            connection.execute(
                "INSERT INTO recording_release_lookups"
                "(recording_mbid, artist_mbids_key, fetched_at, splined_version) "
                "VALUES(?, ?, ?, ?) "
                "ON CONFLICT(recording_mbid) DO UPDATE SET "
                "artist_mbids_key=excluded.artist_mbids_key, "
                "fetched_at=excluded.fetched_at, "
                "splined_version=excluded.splined_version",
                (
                    first.recording_mbid,
                    first.artist_mbids_key,
                    now,
                    str(core.display_version()),
                ),
            )
            connection.execute(
                "DELETE FROM recording_release_candidates "
                "WHERE lower(recording_mbid)=lower(?)",
                (first.recording_mbid,),
            )
            connection.executemany(
                "INSERT INTO recording_release_candidates"
                "(recording_mbid, release_mbid, release_group_mbid, "
                "release_class, class_rank, candidate_rank, release_title, "
                "release_artist, artist_mbids_key, release_date) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        item.recording_mbid,
                        item.release_mbid,
                        item.release_group_mbid,
                        item.release_class,
                        item.class_rank,
                        item.candidate_rank,
                        item.release_title,
                        item.release_artist,
                        item.artist_mbids_key,
                        item.release_date,
                    )
                    for item in candidates
                ],
            )
    finally:
        connection.close()


def _credit_text(raw: Any) -> str:
    parts: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            artist = item.get("artist")
            parts.append(
                str(
                    item.get("name")
                    or (artist.get("name") if isinstance(artist, dict) else "")
                    or ""
                )
            )
            parts.append(str(item.get("joinphrase") or ""))
    return "".join(parts).strip()


def _credit_mbids(raw: Any) -> set[str]:
    result: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict) and isinstance(item.get("artist"), dict):
            result.update(_mbids(item["artist"].get("id")))
    return result


def _release_class(release: dict[str, Any]) -> tuple[str, int] | None:
    group = release.get("release-group")
    group = group if isinstance(group, dict) else {}
    primary = str(group.get("primary-type") or "").strip().casefold()
    secondary = {
        str(value).strip().casefold()
        for value in group.get("secondary-types", [])
        if str(value).strip()
    }
    if secondary & _EXCLUDED_SECONDARY:
        return None
    family = (
        "soundtrack" if "soundtrack" in secondary
        else "compilation" if "compilation" in secondary
        else "album" if primary == "album" and not secondary
        else ""
    )
    if family:
        order = comp_report_policy()["result_grouping"]["release_family_order"]
        return family, order.index(family)
    return None


def _rank_releases(
    payload: dict[str, Any],
    recording_mbid: str,
    artist_mbids_key: str,
) -> tuple[ReleaseCandidate, ...]:
    ranked: list[tuple[tuple[Any, ...], dict[str, Any], str, int]] = []
    for release in payload.get("releases", []):
        if not isinstance(release, dict):
            continue
        release_ids = _mbids(release.get("id"))
        classification = _release_class(release)
        if (
            len(release_ids) != 1
            or classification is None
            or str(release.get("status") or "").strip().casefold() != "official"
        ):
            continue
        release_class, class_rank = classification
        title = str(release.get("title") or "").strip()
        date = str(release.get("date") or "")
        release_id = next(iter(release_ids))
        ranked.append(
            (
                (class_rank, date or "9999-99-99", title.casefold(), release_id),
                release,
                release_class,
                class_rank,
            )
        )
    ranked.sort(key=lambda value: value[0])
    selected: list[ReleaseCandidate] = []
    seen_classes: set[str] = set()
    for _score, release, release_class, class_rank in ranked:
        if release_class in seen_classes:
            continue
        seen_classes.add(release_class)
        group = release.get("release-group")
        group = group if isinstance(group, dict) else {}
        selected.append(
            ReleaseCandidate(
                recording_mbid,
                next(iter(_mbids(release.get("id")))),
                next(iter(_mbids(group.get("id"))), ""),
                release_class,
                class_rank,
                len(selected),
                str(release.get("title") or "").strip(),
                _credit_text(release.get("artist-credit")),
                artist_mbids_key,
                str(release.get("date") or ""),
            )
        )
    return tuple(selected)


def _related_work_mbids(payload: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for relation in payload.get("relations", []):
        if not isinstance(relation, dict):
            continue
        work = relation.get("work")
        if not isinstance(work, dict):
            continue
        for work_mbid in sorted(_mbids(work.get("id"))):
            if work_mbid not in result:
                result.append(work_mbid)
    return result


def _matching_work_recordings(
    payload: dict[str, Any],
    tagged_recording_mbid: str,
    artist_mbids: set[str],
) -> list[dict[str, Any]]:
    result: list[tuple[bool, int, dict[str, Any]]] = []
    for index, relation in enumerate(payload.get("relations", [])):
        if not isinstance(relation, dict):
            continue
        recording = relation.get("recording")
        if not isinstance(recording, dict):
            continue
        recording_ids = _mbids(recording.get("id"))
        if len(recording_ids) != 1:
            continue
        recording_mbid = next(iter(recording_ids))
        if recording_mbid == tagged_recording_mbid.casefold():
            continue
        if not artist_mbids.issubset(
            _credit_mbids(recording.get("artist-credit"))
        ):
            continue
        attributes = relation.get("attributes")
        qualified = bool(attributes) if isinstance(attributes, list) else False
        result.append((qualified, index, recording))
    result.sort(key=lambda item: (item[0], item[1]))
    return [recording for _qualified, _index, recording in result]


def _request_musicbrainz_entity(
    http: Any,
    url: str,
    params: dict[str, str],
    headers: dict[str, str],
    options: MusicBrainzOptions,
    entity: str,
) -> tuple[dict[str, Any] | None, str]:
    from splined import musicbrainz_request

    try:
        response = musicbrainz_request(
            http, url, params=params, headers=headers, options=options,
        )
    except provider_requests.ProviderDeferred as exc:
        return None, str(exc)
    except requests.RequestException as exc:
        return None, f"MusicBrainz transport failure: {type(exc).__name__}"
    status = int(response.status_code)
    if status == 404:
        return None, f"MusicBrainz {entity} ID was not found"
    if status in {401, 403}:
        return None, "MusicBrainz authentication was rejected"
    if status != 200:
        return None, f"MusicBrainz returned HTTP {status}"
    try:
        payload = response.json()
    except ValueError:
        return None, "MusicBrainz returned invalid JSON"
    if not isinstance(payload, dict):
        return None, f"MusicBrainz returned invalid {entity} data"
    requested = provider_requests.recording_url_id(url)
    if requested:
        # Bind the JSON to the actual endpoint. A different ID in a 200
        # response alone is never proof that MusicBrainz merged a recording.
        history = getattr(response, "history", None)
        endpoint = requested
        if isinstance(history, list) and history:
            endpoint = provider_requests.recording_url_id(response.url)
        if not endpoint or str(payload.get("id") or "").casefold() != endpoint:
            return None, "MusicBrainz returned a different Recording ID"
    return payload, ""


def lookup_recording_artist_ids(
    core: Any,
    http: Any,
    headers: dict[str, str],
    options: MusicBrainzOptions,
    recording_mbid: str,
) -> set[str]:
    """Read direct recording credits for an already selected embedded cover."""
    if not _MBID_PATTERN.fullmatch(recording_mbid):
        return set()
    recording, _ = _request_musicbrainz_entity(
        http, f"{core.MB_BASE}/recording/{recording_mbid}",
        {"fmt": "json", "inc": "artist-credits"}, headers, options, "Recording",
    )
    if not recording:
        return set()
    return _credit_mbids(recording.get("artist-credit"))


def _resolve_work_release_candidates(
    core: Any,
    http: Any,
    headers: dict[str, str],
    options: MusicBrainzOptions,
    tagged_recording_mbid: str,
    artist_mbids: set[str],
    artist_mbids_key: str,
    work_mbids: list[str],
) -> ReleaseResolution:
    last_error = ""
    best: tuple[ReleaseCandidate, ...] = ()
    best_title = ""
    best_artist = ""
    for work_mbid in work_mbids:
        work_payload, error = _request_musicbrainz_entity(
            http,
            f"{core.MB_BASE}/work/{work_mbid}",
            {"inc": "recording-rels+artist-credits", "fmt": "json"},
            headers,
            options,
            "Work",
        )
        if work_payload is None:
            last_error = error
            continue
        recordings = _matching_work_recordings(
            work_payload, tagged_recording_mbid, artist_mbids
        )
        for recording in recordings[:_MAX_WORK_RECORDING_LOOKUPS]:
            recording_mbid = next(iter(_mbids(recording.get("id"))))
            payload, error = _request_musicbrainz_entity(
                http,
                f"{core.MB_BASE}/recording/{recording_mbid}",
                {
                    "inc": "artist-credits+releases+release-groups",
                    "fmt": "json",
                },
                headers,
                options,
                "Recording",
            )
            if payload is None:
                last_error = error
                continue
            if not artist_mbids.issubset(
                _credit_mbids(payload.get("artist-credit"))
            ):
                continue
            candidates = _rank_releases(
                payload, recording_mbid, artist_mbids_key
            )
            if len(candidates) > len(best):
                best = candidates
                best_title = str(payload.get("title") or "").strip()
                best_artist = _credit_text(payload.get("artist-credit"))
            raw_releases = payload.get("releases")
            if (
                isinstance(raw_releases, list)
                and len(raw_releases) >= _MUSICBRAINZ_EMBEDDED_RELEASE_LIMIT
                and best
            ):
                return ReleaseResolution(
                    best,
                    "musicbrainz-work",
                    recording_title=best_title,
                    recording_artist=best_artist,
                )
        if best:
            return ReleaseResolution(
                best,
                "musicbrainz-work",
                recording_title=best_title,
                recording_artist=best_artist,
            )
    return ReleaseResolution(
        (),
        "musicbrainz-work",
        last_error or "The related Work has no Recording for the local Artist ID",
    )


def resolve_release_candidates(
    core: Any,
    http: Any,
    config_file: Path,
    cfg: dict[str, Any],
    track: Any,
    options: MusicBrainzOptions,
    *,
    force_refresh: bool = False,
) -> ReleaseResolution:
    recordings = _mbids(getattr(track, "recording_mbid", None))
    artists = _mbids(getattr(track, "artist_mbid", None))
    if len(recordings) != 1 or not artists:
        return ReleaseResolution((), "none", "Missing authoritative local IDs")
    recording_mbid = next(iter(recordings))
    artist_mbids_key = _artist_key(artists)
    if not force_refresh:
        cached = _cached_releases(
            core, config_file, cfg, recording_mbid, artist_mbids_key
        )
        if cached:
            return ReleaseResolution(cached, "sql-cache")
    if options.retry_max == 0:
        return ReleaseResolution(
            (), "musicbrainz", "MusicBrainz attempt budget is zero"
        )

    try:
        headers, _mode = core.mb_headers(config_file, cfg)
    except Exception as exc:
        return ReleaseResolution(
            (),
            "musicbrainz",
            "MusicBrainz authentication/refresh failed: "
            f"{type(exc).__name__}",
        )
    payload, error = _request_musicbrainz_entity(
        http,
        f"{core.MB_BASE}/recording/{recording_mbid}",
        {
            "inc": "artist-credits+releases+release-groups+work-rels",
            "fmt": "json",
        },
        headers,
        options,
        "Recording",
    )
    if payload is None:
        return ReleaseResolution((), "musicbrainz", error)
    direct_artist_matches = artists.issubset(
        _credit_mbids(payload.get("artist-credit"))
    )
    candidates = (
        _rank_releases(payload, recording_mbid, artist_mbids_key)
        if direct_artist_matches
        else ()
    )
    if candidates:
        try:
            _cache_releases(core, config_file, cfg, candidates)
        except psycopg.Error:
            # A busy or unavailable cache must not discard an otherwise valid
            # bounded lookup. The next compilation scan may perform it again.
            pass
        return ReleaseResolution(
            candidates,
            "musicbrainz",
            recording_title=str(payload.get("title") or "").strip(),
            recording_artist=_credit_text(payload.get("artist-credit")),
        )
    work_mbids = _related_work_mbids(payload)
    if work_mbids:
        fallback = _resolve_work_release_candidates(
            core,
            http,
            headers,
            options,
            recording_mbid,
            artists,
            artist_mbids_key,
            work_mbids,
        )
        if fallback.candidates:
            try:
                _cache_releases(core, config_file, cfg, fallback.candidates)
            except psycopg.Error:
                pass
            return fallback
        return fallback
    if not direct_artist_matches:
        return ReleaseResolution(
            (),
            "musicbrainz",
            "Recording Artist ID does not match the local Artist ID",
        )
    return ReleaseResolution(
        (),
        "musicbrainz",
        "No Album, Soundtrack, or Compilation release was found",
    )


def discover_recording_releases(
    core: Any,
    http: Any,
    config_file: Path,
    cfg: dict[str, Any],
    track: Any,
    options: MusicBrainzOptions,
) -> tuple[tuple[DiscoveryCandidate, ...], str]:
    """Search by local Artist/Title for an explicit Manual-mode decision.

    The curated compilation Album is deliberately excluded from the query.
    MusicBrainz's default result limit keeps this single request bounded; the
    caller caches the returned choices for back-navigation within the run.
    """
    artist = _lucene_phrase(getattr(track, "artist", ""))
    title = _lucene_phrase(getattr(track, "title", ""))
    tagged_recordings = _mbids(getattr(track, "recording_mbid", None))
    if not artist or not title:
        return (), "Manual MusicBrainz search requires local Artist and Title"
    if options.retry_max == 0:
        return (), "MusicBrainz attempt budget is zero"
    try:
        headers, _mode = core.mb_headers(config_file, cfg)
    except Exception as exc:
        return (), (
            "MusicBrainz authentication/refresh failed: "
            f"{type(exc).__name__}"
        )

    query = f'recording:"{title}" AND artist:"{artist}" AND status:official'
    url = f"{core.MB_BASE}/recording/"
    payload, error = _request_musicbrainz_entity(
        http, url, {"query": query, "fmt": "json"}, headers, options, "Recording search",
    )
    if payload is None:
        return (), error

    found: list[DiscoveryCandidate] = []
    seen: set[tuple[str, str]] = set()
    for recording in payload.get("recordings", []):
        if not isinstance(recording, dict):
            continue
        recording_ids = _mbids(recording.get("id"))
        artist_ids = _credit_mbids(recording.get("artist-credit"))
        if len(recording_ids) != 1 or not artist_ids:
            continue
        recording_id = next(iter(recording_ids))
        recording_artist = _credit_text(recording.get("artist-credit"))
        artist_key = _artist_key(artist_ids)
        try:
            score = int(recording.get("score") or 0)
        except (TypeError, ValueError):
            score = 0
        for release in recording.get("releases", []):
            if not isinstance(release, dict):
                continue
            release_ids = _mbids(release.get("id"))
            classification = _release_class(release)
            if (
                len(release_ids) != 1
                or classification is None
                or str(release.get("status") or "").strip().casefold()
                != "official"
            ):
                continue
            release_id = next(iter(release_ids))
            identity = (recording_id, release_id)
            if identity in seen:
                continue
            seen.add(identity)
            release_class, class_rank = classification
            group = release.get("release-group")
            group = group if isinstance(group, dict) else {}
            release_artist = _credit_text(release.get("artist-credit"))
            found.append(
                DiscoveryCandidate(
                    recording_id,
                    str(recording.get("title") or "").strip(),
                    recording_artist,
                    artist_key,
                    release_id,
                    next(iter(_mbids(group.get("id"))), ""),
                    release_class,
                    class_rank,
                    str(release.get("title") or "").strip(),
                    release_artist or recording_artist,
                    str(release.get("date") or "").strip(),
                    str(release.get("country") or "").strip(),
                    score,
                    str(group.get("title") or "").strip(),
                    (
                        "exact-recording"
                        if recording_id in tagged_recordings
                        else "same-artist-title"
                    ),
                )
            )
    found.sort(
        key=lambda item: (
            item.recording_artist.casefold(),
            (item.release_date[:3] + "0s")
            if len(item.release_date) >= 4 and item.release_date[:4].isdigit()
            else "Unknown",
            item.class_rank,
            item.release_date or "9999-99-99",
            -item.score,
            item.release_title.casefold(),
            item.release_mbid,
        )
    )
    if not found:
        return (), (
            "No Official Album, Soundtrack, or Compilation match was found"
        )
    return tuple(found), ""


def _artist_name_key(value: Any) -> str:
    return normalize_artist_name(value)


def _artist_names_compatible(local: Any, musicbrainz: Any) -> bool:
    return shared_artist_names_compatible(local, musicbrainz)


def _artist_similarity(left: Any, right: Any) -> int:
    local_policy = comp_report_policy()["artist_identity"]["local_artist_alias"]
    left_key = _artist_name_key(left)
    right_key = _artist_name_key(right)
    if not left_key or not right_key:
        return 0
    if left_key == right_key:
        return int(local_policy["exact_score"])
    return round(SequenceMatcher(None, left_key, right_key).ratio() * 100)


def _primary_comp_credit(credit: str) -> str:
    return credit.partition(" & ")[0].strip() if " & " in credit else ""


def _musicbrainz_artist_names(artist: dict) -> tuple[str, ...]:
    return (
        str(artist.get("name") or ""),
        *(str(alias.get("name") or "") for alias in artist.get("aliases") or []
          if isinstance(alias, dict)),
    )


def _search_artist_candidates(
    core: Any,
    http: Any,
    headers: dict[str, str],
    options: MusicBrainzOptions,
    artist_name: str,
) -> tuple[list[tuple[str, str, int]], str]:
    """Recover Artist IDs by name instead of failing on stale embedded IDs."""
    policy = comp_report_policy()["artist_identity"]
    remote = policy["musicbrainz_artist_search"]
    if not remote["enabled"] or not artist_name.strip():
        return [], "MusicBrainz Artist-name recovery is unavailable"
    payload, error = _request_musicbrainz_entity(
        http,
        f"{core.MB_BASE}/artist/",
        {
            "query": " OR ".join(
                f'"{_lucene_phrase(name)}"'
                for name in (artist_name, _primary_comp_credit(artist_name)) if name
            ),
            "fmt": "json",
            "limit": str(remote["limit"]),
        },
        headers,
        options,
        "Artist search",
    )
    if payload is None:
        return [], error
    local_minimum = int(policy["local_artist_alias"]["minimum_score"])
    found = []
    for artist in payload.get("artists", []):
        if not isinstance(artist, dict):
            continue
        artist_mbid = next(iter(_mbids(artist.get("id"))), "")
        name = str(artist.get("name") or "").strip()
        try:
            provider_score = int(artist.get("score") or 0)
        except (TypeError, ValueError):
            provider_score = 0
        names = _musicbrainz_artist_names(artist)
        similarity = max(_artist_similarity(artist_name, alias) for alias in names)
        primary = _primary_comp_credit(artist_name)
        primary_score = max((_artist_similarity(primary, alias) for alias in names), default=0) if primary else 0
        score = max(similarity, primary_score)
        if (
            artist_mbid
            and name
            and provider_score >= int(remote["minimum_score"])
            and score >= local_minimum
        ):
            found.append((similarity >= local_minimum, score, provider_score, artist_mbid, name))
    found.sort(key=lambda item: (-item[0], -item[1], -item[2], item[4].casefold(), item[3]))
    limit = min(int(remote["limit"]), int(policy["local_artist_alias"]["limit"]))
    return [(mbid, name, score) for _, score, _, mbid, name in found[:limit]], error


def _browser_release_class(
    release: dict[str, Any],
) -> tuple[str, int] | None:
    """Project every Official edition shown by the native MB workspace."""
    if str(release.get("status") or "").strip().casefold() != "official":
        return None
    group = release.get("release-group")
    group = group if isinstance(group, dict) else {}
    secondary = {
        str(value).strip().casefold()
        for value in group.get("secondary-types", [])
        if str(value).strip()
    }
    order = comp_report_policy()["result_grouping"]["release_family_order"]
    if "soundtrack" in secondary:
        return "soundtrack", order.index("soundtrack")
    if "compilation" in secondary:
        return "compilation", order.index("compilation")
    primary = str(group.get("primary-type") or "").strip().casefold()
    family = primary if primary in {"album", "single", "ep", "broadcast"} else "other"
    return family, order.index(family)


def _project_discovery_candidates(
    recording: dict[str, Any],
    *,
    score: int,
    focused_artist_mbid: str = "",
    match_basis: str = "exact-recording",
    comp_release_only: bool = False,
    artist_releases_only: bool = False,
) -> list[DiscoveryCandidate]:
    recording_ids = _mbids(recording.get("id"))
    artist_ids = _credit_mbids(recording.get("artist-credit"))
    if len(recording_ids) != 1 or not artist_ids:
        return []
    recording_mbid = next(iter(recording_ids))
    recording_artist = _credit_text(recording.get("artist-credit"))
    recording_title = str(recording.get("title") or "").strip()
    artist_key = _artist_key(artist_ids)
    projected: list[DiscoveryCandidate] = []
    for release in recording.get("releases", []):
        if not isinstance(release, dict):
            continue
        release_ids = _mbids(release.get("id"))
        classification = _browser_release_class(release)
        if comp_release_only and classification is not None:
            classification = _release_class(release)
        if len(release_ids) != 1 or classification is None:
            continue
        release_class, class_rank = classification
        group = release.get("release-group")
        group = group if isinstance(group, dict) else {}
        credit = release.get("artist-credit") or group.get("artist-credit")
        credited_name = _credit_text(credit)
        release_artist = credited_name or recording_artist
        release_artists = _credit_mbids(credit)
        # A recording credit alone does not make a compilation an artist
        # album. Prefer release IDs when present, including for aliases.
        same_artist = (
            focused_artist_mbid in release_artists
            if focused_artist_mbid and release_artists
            else _artist_names_compatible(recording_artist, release_artist)
        )
        artist_album = release_class == "album" and same_artist
        # A compilation needs its own Artist credit. Keep its classification
        # and leave the preferred Album rank exclusively for actual albums.
        if artist_releases_only and not artist_album:
            if not same_artist or not (release_artists or credited_name):
                continue
        projected.append(
            DiscoveryCandidate(
                recording_mbid=recording_mbid,
                recording_title=recording_title,
                recording_artist=recording_artist,
                artist_mbids_key=artist_key,
                release_mbid=next(iter(release_ids)),
                release_group_mbid=next(iter(_mbids(group.get("id"))), ""),
                release_class=release_class,
                class_rank=class_rank,
                release_title=str(release.get("title") or "").strip(),
                release_artist=release_artist,
                artist_album=artist_album,
                release_date=str(release.get("date") or "").strip(),
                country=str(release.get("country") or "").strip(),
                score=max(0, min(100, int(score))),
                release_group_title=str(group.get("title") or "").strip(),
                match_basis=match_basis,
            )
        )
    return projected


def _discovery_family_id(item: DiscoveryCandidate) -> str:
    return (item.release_group_mbid or item.release_mbid).casefold()


def _discovery_family_title(item: DiscoveryCandidate) -> str:
    return (item.release_group_title or item.release_title).strip().casefold()


def _discovery_preferred_artist_album(item: DiscoveryCandidate) -> bool:
    return item.release_class in {"album", "compilation"} and (
        _artist_names_compatible(item.release_artist, item.recording_artist)
    )


def _finalize_discovery_candidates(
    candidates: Iterable[DiscoveryCandidate],
) -> tuple[DiscoveryCandidate, ...]:
    by_release: dict[str, DiscoveryCandidate] = {}
    for item in candidates:
        key = item.release_mbid.casefold()
        current = by_release.get(key)
        if current is None or item.score > current.score:
            by_release[key] = item
    rows = list(by_release.values())
    family_rank: dict[str, tuple[int, bool, int]] = {}
    for item in rows:
        family = _discovery_family_id(item)
        score, preferred, class_rank = family_rank.get(
            family, (0, False, 255)
        )
        family_rank[family] = (
            max(score, item.score),
            preferred or _discovery_preferred_artist_album(item),
            min(class_rank, item.class_rank),
        )

    def section(rank: tuple[int, bool, int]) -> int:
        return 0 if rank[0] >= 90 else 1 if rank[1] else 2

    def country_rank(value: str) -> int:
        country = value.strip().casefold()
        return 0 if country == "us" else 1 if country == "xw" else 3 if not country else 2

    rows.sort(
        key=lambda item: (
            section(family_rank[_discovery_family_id(item)]),
            -family_rank[_discovery_family_id(item)][0],
            -int(family_rank[_discovery_family_id(item)][1]),
            family_rank[_discovery_family_id(item)][2],
            _discovery_family_title(item),
            _discovery_family_id(item),
            -item.score,
            country_rank(item.country),
            item.release_date or "9999-99-99",
            item.release_mbid,
        )
    )
    return tuple(rows)


def _discovery_family_count(
    candidates: Iterable[DiscoveryCandidate],
) -> int:
    return len({_discovery_family_id(item) for item in candidates})


def limit_advanced_results(items, *, score, family):
    """Give each release family a place before including additional editions."""
    ranked = sorted(items, key=score, reverse=True)
    limit = min(_ADVANCED_EDITION_LIMIT, (len(ranked) * 4 + 4) // 5)
    counts = Counter()
    representatives = []
    additional_editions = []
    for item in ranked:
        key = family(item)
        if not counts[key]:
            representatives.append(item)
        elif counts[key] < _ADVANCED_EDITIONS_PER_FAMILY:
            additional_editions.append(item)
        counts[key] += 1
    return (representatives + additional_editions)[:limit]


def _advanced_discovery_candidates(candidates):
    # Preserve an exact result for an explicit recording ID. Give artist
    # albums first choice of the remaining slots before the edition limit.
    ranked = _finalize_discovery_candidates(candidates)
    exact = next((item for item in ranked if item.match_basis == "exact-recording"), None)
    return _finalize_discovery_candidates(limit_advanced_results(
        ranked, score=lambda item: (item is exact, bool(item.artist_album), item.score),
        family=_discovery_family_id,
    ))


def _album_track_recordings(release, tagged_id, artist_id, title):
    """An Artist's discography is not evidence that an album contains this song."""
    wanted = normalize("NFKC", title).strip().casefold()
    for medium in release.get("media") or []:
        if not isinstance(medium, dict):
            continue
        for track in medium.get("tracks") or []:
            if not isinstance(track, dict) or not isinstance(track.get("recording"), dict):
                continue
            recording = track["recording"]
            recording_id = str(recording.get("id") or "").casefold()
            if not _MBID_PATTERN.fullmatch(recording_id):
                continue
            if artist_id not in _credit_mbids(recording.get("artist-credit")):
                continue
            if track.get("artist-credit") and artist_id not in _credit_mbids(track["artist-credit"]):
                continue
            if recording_id == tagged_id or (
                wanted and normalize("NFKC", str(recording.get("title") or "")).strip().casefold() == wanted
            ):
                yield recording


def _browse_comp_albums(core, http, headers, options, tagged, artist_id, progress):
    """Recover release IDs without another indexed search or an HTML scrape."""
    policy = comp_report_policy()["recording_search"]
    tagged_id = tagged["id"].casefold()
    title = str(tagged.get("title") or "")
    # Keep projected choices and a cursor, never the full track lists. An
    # empty successful page also counts. A failed page never advances.
    found = list(progress.choices)
    for index, (link, mbid) in enumerate((("recording", tagged_id), ("artist", artist_id))):
        end = (index + 1) * _COMP_BROWSE_PAGES_PER_LINK
        while progress.page < end:
            page, error = _request_musicbrainz_entity(
                http, f"{core.MB_BASE}/release",
                {link: mbid, "status": "official", "type": "album", "fmt": "json",
                 "inc": "artist-credits+release-groups" + ("+recordings" if link == "artist" else ""),
                 "limit": "100", "offset": str(progress.offset)},
                headers, options, "Album releases",
            )
            if page is None:
                return found, error
            releases = page.get("releases")
            if not isinstance(releases, list):
                return found, "MusicBrainz returned invalid Album releases"
            for release in releases:
                if not isinstance(release, dict) or not isinstance(release.get("release-group"), dict):
                    continue
                group = release["release-group"]
                credit = release.get("artist-credit") or group.get("artist-credit")
                if artist_id not in _credit_mbids(credit):
                    continue
                recordings = (tagged,) if link == "recording" else _album_track_recordings(
                    release, tagged_id, artist_id, title)
                for recording in recordings:
                    exact = recording["id"].casefold() == tagged_id
                    found.extend(_project_discovery_candidates(
                        dict(recording, releases=[release]),
                        score=policy["exact_recording_score" if exact else "maximum_non_exact_score"],
                        focused_artist_mbid=artist_id, comp_release_only=True, artist_releases_only=True,
                        match_basis="exact-recording" if exact else "same-artist-title",
                    ))
            if any(item.artist_album for item in found):
                return found, ""
            # MusicBrainz caps the number of tracks per page, so a short
            # release list need not be the last page.
            progress.choices = tuple(found)
            progress.page += 1
            progress.offset += len(releases)
            count = page.get("release-count")
            if (progress.page == end or not releases or not isinstance(count, int)
                    or progress.offset >= count):
                progress.page = end
                progress.offset = 0
    return found, ""


def _search_recording_candidates(
    core: Any,
    http: Any,
    headers: dict[str, str],
    options: MusicBrainzOptions,
    query: str,
    *,
    artist_mbid: str,
    tagged_recording_mbid: str,
    rank_by_search_score: bool = False,
    has_tagged_releases: bool = False,
    automatic_artist_search: bool = False,
    checked_details: dict[tuple[str, str], dict[str, Any] | None] | None = None,
    tagged_details: dict[str, Any] | None = None,
    browse: _AlbumBrowseProgress | None = None,
) -> tuple[list[DiscoveryCandidate], str]:
    lookup = provider_requests.current_musicbrainz_lookup()
    previous_failure = lookup.failure if lookup else ""
    payload, error = _request_musicbrainz_entity(
        http,
        f"{core.MB_BASE}/recording/",
        {
            "query": query,
            "fmt": "json",
            "limit": str(comp_report_policy()["recording_search"]["limit"]),
        },
        headers,
        options,
        "Recording search",
    )
    if payload is None:
        if (automatic_artist_search and tagged_details and error == "MusicBrainz returned HTTP 503"
                and not provider_requests.musicbrainz.failures.remaining("server")):
            choices, browse_error = _browse_comp_albums(
                core, http, headers, options, tagged_details, artist_mbid,
                browse or _AlbumBrowseProgress(tagged_details["id"].casefold(), artist_mbid),
            )
            recovered = any(item.artist_album for item in choices)
            core.debug_log(
                f"compilation.manual.browse search_status=503 artist_album={recovered} "
                f"families={_discovery_family_count(choices)}"
            )
            if recovered:
                # Preserve any earlier, unrelated failure and all attempt counts.
                if lookup:
                    lookup.failure = previous_failure
                return choices, ""
            return choices, browse_error or error
        return [], error
    found: list[DiscoveryCandidate] = []
    detailed = 0
    if checked_details is None:
        checked_details = {}
    recording_policy = comp_report_policy()["recording_search"]
    # Inspect all supplied releases before requesting any missing details.
    hits = (hit for hit in payload.get("recordings", []) if isinstance(hit, dict))
    for hit in sorted(hits, key=lambda item: not item.get("releases")):
        if artist_mbid and artist_mbid not in _credit_mbids(hit.get("artist-credit")):
            continue
        try:
            score = int(hit.get("score") or 0)
        except (TypeError, ValueError):
            score = 0
        if score < int(recording_policy["minimum_score"]):
            continue
        recording_id = next(iter(_mbids(hit.get("id"))), "")
        if not recording_id:
            continue
        if not rank_by_search_score and recording_id != tagged_recording_mbid:
            score = min(score, int(recording_policy["maximum_non_exact_score"]))
        recording = hit
        if not hit.get("releases"):
            if detailed >= int(recording_policy["detail_lookup_limit"]):
                continue
            if automatic_artist_search:
                # The tagged Recording was just read in full. Other sparse
                # hits can still supply an Album even after a compilation hit.
                if has_tagged_releases and recording_id == tagged_recording_mbid:
                    continue
                if any(item.artist_album for item in found):
                    continue
            elif has_tagged_releases or found:
                continue
            # Each variant already projects complete hits. A sparse hit
            # with the same credit cannot add another edition by rereading it.
            key = (artist_mbid, recording_id)
            if key in checked_details:
                continue
            checked_details[key] = None
            if tagged_details and recording_id == tagged_details["id"].casefold():
                # Re-project the tagged data under the search's release rules
                # (e.g. an Official Single can still be an artwork suggestion).
                details = tagged_details
            else:
                detailed += 1
                details, lookup_error = _request_musicbrainz_entity(
                    http, f"{core.MB_BASE}/recording/{recording_id}",
                    {"inc": "artist-credits+releases+release-groups", "fmt": "json"},
                    headers, options, "Recording",
                )
                if details is None:
                    error = lookup_error or error
                    continue
            if automatic_artist_search and artist_mbid not in _credit_mbids(details.get("artist-credit")):
                continue
            checked_details[key] = details
            recording = dict(details, releases=details.get("releases") or [])
        found.extend(_project_discovery_candidates(
            recording,
            score=score,
            focused_artist_mbid=artist_mbid,
            artist_releases_only=automatic_artist_search and has_tagged_releases,
            match_basis=(
                "exact-recording"
                if recording_id == tagged_recording_mbid
                else "same-artist-title"
            ),
        ))
    return found, error


def _compilation_artist_albums(
    core, http, headers, options, candidates, artist_id, recording_id, title,
    *, automatic=False, checked_details=None, tagged_details=None, browse=None,
) -> tuple[list[DiscoveryCandidate], str]:
    """Run the artist/title search before spending retries on related recordings."""
    if not (artist_id and recording_id and title):
        return [], ""
    if any(item.artist_album for item in candidates):
        return [], ""
    matches, error = _search_recording_candidates(
        core, http, headers, options,
        f"{_recording_title_clause(title)} AND arid:{artist_id}",
        artist_mbid=artist_id, tagged_recording_mbid=recording_id,
        has_tagged_releases=bool(candidates), automatic_artist_search=automatic,
        checked_details=checked_details, tagged_details=tagged_details, browse=browse,
    )
    # Explicit Recording-ID searches retain their existing Album-only supplement.
    if candidates and not automatic:
        matches = [item for item in matches if item.artist_album]
    return matches, error


def advanced_musicbrainz_fields(payload: dict[str, Any]) -> dict[str, str]:
    values = {
        key: str(payload.get(key) or "").strip()
        for key in ("link", "artist", "album", "track", "recording_id", "artist_id")
    }
    if not any(values.values()):
        raise ValueError("Enter at least one MusicBrainz search field.")
    if any(len(value) > 512 for value in values.values()):
        raise ValueError("MusicBrainz search fields must be at most 512 characters.")
    if values["link"]:
        url = urlsplit(values["link"])
        parts = url.path.strip("/").split("/")
        fields = {
            "artist": "artist_id", "recording": "recording_id",
            "release": "release_id", "release-group": "group_id",
        }
        if (
            url.scheme not in {"https", "http"}
            or url.netloc.casefold() not in {"musicbrainz.org", "www.musicbrainz.org"}
            or len(parts) < 2 or parts[0] not in fields
            or not _MBID_PATTERN.fullmatch(parts[1])
        ):
            raise ValueError("Use a MusicBrainz Artist, Recording, Release, or Release Group link.")
        key, value = fields[parts[0]], parts[1].casefold()
        if values.get(key) and values[key].casefold() != value:
            raise ValueError("The MusicBrainz link and ID identify different entries.")
        values[key] = value
        if key in {"release_id", "group_id"}:
            # An explicitly linked release supplies artwork, independent of track discovery.
            return dict.fromkeys(values, "") | {key: value}
    for key, label in (("recording_id", "Recording ID"), ("artist_id", "Artist ID")):
        if values[key] and not _MBID_PATTERN.fullmatch(values[key]):
            raise ValueError(f"{label} must be a MusicBrainz UUID.")
        values[key] = values[key].casefold()
    return values


def _lazy_recording_clause(title: str, *, allow_typos: bool = False) -> str:
    words = re.findall(r"[^\W_]+", title, re.UNICODE)[:12]
    if len(words) == 1 and not allow_typos:
        return f'alias:"{_lucene_phrase(title)}"'
    if not words:
        return ""
    terms = " AND ".join(
        f"{word}~1" if allow_typos and len(word) >= 3 else f'"{_lucene_phrase(word)}"'
        for word in words
    )
    return f"(recording:({terms}) OR alias:({terms}))"


def _recording_title_clause(title: str) -> str:
    return f'recording:"{_lucene_phrase(title)}"'


def advanced_album_query(fields: dict[str, str]) -> str:
    clauses = [
        f'{term}:{fields[key]}'
        for term, key in (("arid", "artist_id"), ("reid", "release_id"), ("rgid", "group_id"))
        if fields.get(key)
    ]
    if fields["artist"]:
        phrase = _lucene_phrase(fields["artist"])
        clauses.append(f'(artistname:"{phrase}" OR creditname:"{phrase}")')
    if fields["album"]:
        clauses.append(f'release:"{_lucene_phrase(fields["album"])}"')
    return " AND ".join(clauses)


def _linked_artwork_candidates(core, http, headers, options, release_id, group_id):
    if release_id:
        release, error = _request_musicbrainz_entity(
            http, f"{core.MB_BASE}/release/{release_id}",
            {"inc": "artist-credits+release-groups", "fmt": "json"}, headers, options, "Release",
        )
        releases = [release] if release and release.get("id") == release_id else []
    else:
        payload, error = _request_musicbrainz_entity(
            http, f"{core.MB_BASE}/release/",
            {"query": f"rgid:{group_id}", "fmt": "json", "limit": "100"}, headers, options,
            "Release group search",
        )
        releases = (payload or {}).get("releases") or []
    candidates = []
    for release in releases:
        edition = next(iter(_mbids(release.get("id"))), "")
        group = release.get("release-group") or {}
        family = next(iter(_mbids(group.get("id"))), "")
        if not edition or (group_id and family != group_id):
            continue
        release_class, rank = _browser_release_class(release) or ("other", 6)
        candidates.append(DiscoveryCandidate(
            "", "", "", "", edition, family, release_class, rank,
            release.get("title", ""), _credit_text(release.get("artist-credit") or []),
            release.get("date", ""), release.get("country", ""), 0,
            group.get("title", ""), "linked-artwork",
        ))
    return _advanced_discovery_candidates(candidates), error


def resolve_advanced_interactive_matches(
    core: Any,
    http: Any,
    config_file: Path,
    cfg: dict[str, Any],
    track: Any,
    options: MusicBrainzOptions,
    payload: dict[str, Any],
    *,
    focused_artist_id: str = "",
    verified_artist_name: str = "",
    resume: DiscoveryResolution | None = None,
) -> DiscoveryResolution:
    """Search for artwork release families without assigning track authority."""
    name = focused_artist_name(str(getattr(track, "artist", "") or ""))
    title = str(getattr(track, "title", "") or "").strip()
    message = "Advanced MusicBrainz search · review the matching release families."
    try:
        fields = advanced_musicbrainz_fields(payload)
        headers, _mode = core.mb_headers(config_file, cfg)
    except ValueError as exc:
        return DiscoveryResolution((), str(exc), identity_message=str(exc),
                                   friendly_artist=name, friendly_title=title)
    name = fields["artist"] or name
    title = fields["track"] or title
    artist_id = fields["artist_id"] or (
        focused_artist_id if fields["track"] and not fields["artist"] else ""
    )
    if artist_id and artist_id == focused_artist_id and verified_artist_name and not fields["artist"]:
        name = verified_artist_name
    recording_id = fields["recording_id"]
    release_id, group_id = fields.get("release_id", ""), fields.get("group_id", "")
    if release_id or group_id:
        candidates, error = _linked_artwork_candidates(core, http, headers, options, release_id, group_id)
        return DiscoveryResolution(
            candidates, error,
            identity_message="MusicBrainz link selected as the artwork source",
        )
    artists = resume.retry_artists if resume else ()
    if not artist_id and name and (fields["artist"] or not recording_id):
        if not artists:
            artists, _ = _search_artist_candidates(core, http, headers, options, name)
        if artists:
            artist_id, name, _ = artists[0]

    clauses = []
    if artist_id:
        clauses.append(f"arid:{artist_id}")
    elif name and (fields["artist"] or not recording_id):
        phrase = _lucene_phrase(name)
        clauses.append(f'(artistname:"{phrase}" OR creditname:"{phrase}")')
    if fields["album"]:
        clauses.append(f'release:"{_lucene_phrase(fields["album"])}"')
    recording_clause = (
        f"rid:{recording_id}" if recording_id
        else _recording_title_clause(title) if title else ""
    )

    checked_details = {}
    recording = resume.retry_recording if resume else None

    def search(clause: str) -> tuple[list[DiscoveryCandidate], str]:
        nonlocal recording
        candidates = []
        error = ""
        resolved_id = recording_id
        if recording_id and not fields["artist"]:
            if recording is None:
                recording, error = _request_musicbrainz_entity(
                    http, f"{core.MB_BASE}/recording/{recording_id}",
                    {"inc": "artist-credits+releases+release-groups", "fmt": "json"},
                    headers, options, "Recording",
                )
            if recording and (not artist_id or artist_id in _credit_mbids(recording.get("artist-credit"))):
                for key in (recording_id, recording["id"].casefold()):
                    checked_details[artist_id, key] = recording
                resolved_id = recording["id"].casefold()
                candidates = _project_discovery_candidates(
                    recording, score=100, focused_artist_mbid=artist_id,
                )
        if not candidates or fields["album"]:
            indexed, lookup_error = _search_recording_candidates(
                core, http, headers, options, " AND ".join(filter(None, (clause, *clauses))),
                artist_mbid=artist_id, tagged_recording_mbid=recording_id,
                rank_by_search_score=True, checked_details=checked_details,
            )
            candidates.extend(indexed)
            error = lookup_error or error
        album = fields["album"].casefold()
        return [
            item for item in candidates
            if (not resolved_id or item.recording_mbid == resolved_id)
            and (not album or album in item.release_title.casefold()
                 or album in item.release_group_title.casefold())
        ], error

    found, error = search(recording_clause)
    warnings = []
    if recording_id and found and not fields["album"]:
        # A name/title search already retrieved the indexed releases. Only
        # a recording-specific lookup needs the additional title search.
        credits = _mbids(found[0].artist_mbids_key)
        focus = artist_id or focused_artist_id
        if not focus and len(credits) == 1:
            focus = next(iter(credits))
        if focus in credits:
            albums, warning = _compilation_artist_albums(
                core, http, headers, options, found, focus, found[0].recording_mbid,
                fields["track"] or found[0].recording_title or title,
                checked_details=checked_details,
            )
            found.extend(albums)
            if warning:
                warnings.append(warning)
    if not found and not error and not recording_id and (lazy := _lazy_recording_clause(title, allow_typos=bool(fields["track"]))):
        found, error = search(lazy)
    return DiscoveryResolution(
        _advanced_discovery_candidates(found), error, warnings=tuple(warnings),
        identity_message=message, friendly_artist=name, friendly_title=title,
        focused_artist_mbid=artist_id, used_fuzzy_search=True,
        retry_artists=tuple(artists) if error or warnings else (),
        retry_recording=recording if error or warnings else None,
    )


def _interactive_work_candidates(
    core: Any,
    http: Any,
    headers: dict[str, str],
    options: MusicBrainzOptions,
    tagged_recording_mbid: str,
    artist_mbid: str,
    work_mbids: Iterable[str],
    checked_details: dict[tuple[str, str], dict[str, Any] | None],
) -> tuple[list[DiscoveryCandidate], str]:
    last_error = ""
    for work_mbid in work_mbids:
        work, error = _request_musicbrainz_entity(
            http,
            f"{core.MB_BASE}/work/{work_mbid}",
            {"inc": "recording-rels+artist-credits", "fmt": "json"},
            headers,
            options,
            "Work",
        )
        if work is None:
            last_error = error
            continue
        found: list[DiscoveryCandidate] = []
        for recording in _matching_work_recordings(
            work, tagged_recording_mbid, {artist_mbid}
        )[:_MAX_WORK_RECORDING_LOOKUPS]:
            recording_mbid = next(iter(_mbids(recording.get("id"))), "")
            if not recording_mbid:
                continue
            # The Work route asks for the same Recording detail as a sparse
            # title hit. Reapply its credit checks and Work score to that data.
            key = (artist_mbid, recording_mbid)
            lookup = checked_details.get(key)
            if lookup is None:
                lookup, error = _request_musicbrainz_entity(
                    http,
                    f"{core.MB_BASE}/recording/{recording_mbid}",
                    {
                        "inc": "artist-credits+releases+release-groups",
                        "fmt": "json",
                    },
                    headers,
                    options,
                    "Recording",
                )
                if lookup is None:
                    last_error = error
                    continue
                checked_details[key] = lookup
            if artist_mbid not in _credit_mbids(lookup.get("artist-credit")):
                continue
            found.extend(_project_discovery_candidates(
                lookup,
                score=int(comp_report_policy()["recording_search"]["related_work_score"]),
                match_basis="related-work",
                comp_release_only=True,
            ))
            if found:
                return found, ""
    return [], last_error


def _same_title_artist_album_candidates(core, http, headers, options, artist_mbid, artist_name, title):
    """Browse same-title Artist albums that the Recording search truncates."""
    query = f'{_recording_title_clause(title)} AND arid:{artist_mbid} AND release:"{_lucene_phrase(title)}"'
    payload, error = _request_musicbrainz_entity(
        http, f"{core.MB_BASE}/recording/",
        {"query": query, "fmt": "json", "limit": "25"}, headers, options, "Artist Album search",
    )
    if payload is None:
        return [], error
    policy = comp_report_policy()["recording_search"]
    matches = []
    hits = (
        hit for hit in payload.get("recordings") or []
        if int(hit.get("score") or 0) >= policy["minimum_score"]
        and artist_mbid in _credit_mbids(hit.get("artist-credit"))
    )
    for hit in itertools.islice(hits, 4):
        recording_id = next(iter(_mbids(hit.get("id"))), "")
        if not recording_id:
            continue
        for offset in range(0, 500, 100):
            page, error = _request_musicbrainz_entity(
                http, f"{core.MB_BASE}/release",
                {"recording": recording_id, "inc": "artist-credits+release-groups",
                 "fmt": "json", "limit": "100", "offset": str(offset)},
                headers, options, "Recording releases",
            )
            if page is None:
                return matches, error
            rows = page.get("releases") or []
            releases = [release for release in rows if
                str((release.get("release-group") or {}).get("primary-type") or "").casefold() == "album"
                and artist_mbid in _credit_mbids(release.get("artist-credit"))]
            matches.extend(item for item in _project_discovery_candidates(
                hit | {"releases": releases},
                score=min(int(hit["score"]), policy["maximum_non_exact_score"]),
                match_basis="same-artist-title", comp_release_only=True,
            ) if _artist_names_compatible(artist_name, item.release_artist))
            if matches:
                return matches, ""
            if not rows or offset + len(rows) >= int(page.get("release-count", offset + len(rows))):
                break
    return matches, ""


def resolve_interactive_identity_matches(
    core: Any,
    http: Any,
    config_file: Path,
    cfg: dict[str, Any],
    track: Any,
    options: MusicBrainzOptions,
    *,
    include_artist_albums: bool = True,
    selected_artist_mbid: str = "",
    resume: DiscoveryResolution | None = None,
) -> DiscoveryResolution:
    """Mirror the native Recording/Artist authority and release-family page."""
    tagged_artist_credit = str(getattr(track, "artist", "") or "").strip()
    local_artist = focused_artist_name(tagged_artist_credit)
    local_title = str(getattr(track, "title", "") or "").strip()
    raw_artist_ids = str(getattr(track, "artist_mbid", "") or "").strip()
    raw_recording_ids = str(
        getattr(track, "recording_mbid", "") or ""
    ).strip()
    artist_mbids = sorted(_mbids(raw_artist_ids))
    recording_mbids = sorted(_mbids(raw_recording_ids))
    artist_input_status = (
        "missing" if not raw_artist_ids else "invalid" if not artist_mbids
        else "pending"
    )
    recording_input_status = (
        "missing" if not raw_recording_ids
        else "invalid" if len(recording_mbids) != 1
        else "pending"
    )
    try:
        headers, _mode = core.mb_headers(config_file, cfg)
    except Exception as exc:
        message = (
            "MusicBrainz authentication/refresh failed: "
            f"{type(exc).__name__}"
        )
        return DiscoveryResolution(
            (), message, identity_status="unresolved", identity_message=message,
            recording_status=(
                "unresolved" if recording_input_status == "pending"
                else recording_input_status
            ),
            artist_status="unresolved", friendly_artist=local_artist,
            friendly_title=local_title,
        )

    focused_artist_mbid = ""
    friendly_artist = local_artist
    last_error = ""
    artist_resolved_but_mismatched = False
    resolved_artists = list(resume.retry_artists) if resume else []
    if resolved_artists:
        focused_artist_mbid, friendly_artist, _ = resolved_artists[0]
    warnings: list[str] = []
    tagged_recording_mbid = recording_mbids[0] if len(recording_mbids) == 1 else ""

    def read_recording():
        return _request_musicbrainz_entity(
            http, f"{core.MB_BASE}/recording/{tagged_recording_mbid}",
            {"inc": "artist-credits+releases+release-groups+work-rels", "fmt": "json"},
            headers, options, "Recording",
        )

    # The recording already includes canonical artist IDs and names. Reuse
    # that response only for an unambiguous credit. Keep the alias lookup
    # for incomplete credits, name changes and multi-artist decisions.
    fetched = (resume.retry_recording, "") if resume and resume.retry_recording else None
    credited_artist = None
    catalog_focus_only = False
    if not resolved_artists and tagged_recording_mbid and len(artist_mbids) == 1:
        fetched = read_recording()
        # A transient failure does not invalidate an independently selected
        # catalog Artist corroborated by this track's sole Artist tag. Use
        # that focus for the normal title search, never as recording proof.
        if (include_artist_albums and selected_artist_mbid == artist_mbids[0]
                and local_artist and local_title and fetched[1] == "MusicBrainz returned HTTP 503"):
            catalog_focus_only = True
            focused_artist_mbid = selected_artist_mbid
            resolved_artists.append((focused_artist_mbid, local_artist, 100))
        credits = (fetched[0] or {}).get("artist-credit") or []
        expected_name = _artist_name_key(tagged_artist_credit)
        for credit in credits:
            artist = credit.get("artist") if isinstance(credit, dict) else None
            if (isinstance(artist, dict) and str(artist.get("id") or "").casefold() == artist_mbids[0]
                    and expected_name and _artist_name_key(artist.get("name")) == expected_name):
                credited_artist = artist
                break
    for artist_mbid in artist_mbids:
        if resolved_artists:
            break
        artist = credited_artist
        if artist is None:
            artist, error = _request_musicbrainz_entity(
                http, f"{core.MB_BASE}/artist/{artist_mbid}",
                {"inc": "aliases", "fmt": "json"}, headers, options, "Artist",
            )
            if artist is None:
                last_error = error
                continue
        artist_name = str(artist.get("name") or "").strip()
        # A single verified Artist can own the whole credit, even when its
        # name contains a collaboration separator (for example, AC/DC).
        artist_key = _artist_name_key(artist_name)
        whole_credit_matches = (
            len(artist_mbids) == 1
            and artist_key
            and _artist_name_key(tagged_artist_credit) == artist_key
        )
        if whole_credit_matches or any(
            _artist_names_compatible(credit, name)
            for credit in (local_artist, _primary_comp_credit(local_artist)) if credit
            for name in _musicbrainz_artist_names(artist)
        ):
            focused_artist_mbid = artist_mbid
            friendly_artist = artist_name or local_artist
            resolved_artists.append((artist_mbid, friendly_artist, 100))
            break
        artist_resolved_but_mismatched = True
    if not focused_artist_mbid:
        recovered_artists, search_error = _search_artist_candidates(
            core, http, headers, options, local_artist
        )
        if recovered_artists:
            resolved_artists = recovered_artists
            focused_artist_mbid, friendly_artist, _artist_score = recovered_artists[0]
            warnings.append(
                "Tagged Artist identity was missing or mismatched; "
                f"recovered {friendly_artist} by selected-Artist name search."
            )
        else:
            message = search_error or last_error or (
                "No MusicBrainz Artist name matched the selected artist " + local_artist
            )
            artist_status = (
                "invalid" if artist_resolved_but_mismatched
                or "not found" in message.casefold() else "unresolved"
            )
            return DiscoveryResolution(
                (), message, identity_status=artist_status,
                identity_message=message,
                recording_status=(
                    "unresolved" if recording_input_status == "pending"
                    else recording_input_status
                ),
                artist_status=artist_status, friendly_artist=local_artist,
                friendly_title=local_title,
            )

    candidates: list[DiscoveryCandidate] = []
    exact_valid = False
    searched_title = False
    artist_search_error = ""
    friendly_title = local_title
    recording_status = recording_input_status
    exact_error = (
        "The track has no MusicBrainz Recording ID."
        if recording_status == "missing"
        else "The track has an invalid MusicBrainz Recording ID."
    )
    recording = None
    browse = None
    checked_details = {}
    if tagged_recording_mbid:
        recording, error = fetched if fetched is not None else read_recording()
        if recording is None:
            exact_error = error
            recording_status = (
                "invalid" if "not found" in error.casefold()
                else "unresolved"
            )
        elif focused_artist_mbid not in _credit_mbids(
            recording.get("artist-credit")
        ):
            exact_error = (
                "Recording Artist ID does not match the local Artist ID"
            )
            recording_status = "invalid"
        else:
            exact_valid = True
            canonical = recording["id"].casefold()
            prior = resume.retry_browse if resume else None
            if prior and prior.recording == canonical and prior.artist == focused_artist_mbid:
                browse = replace(prior)
            else:
                browse = _AlbumBrowseProgress(canonical, focused_artist_mbid)
            if canonical != tagged_recording_mbid:
                checked_details[focused_artist_mbid, tagged_recording_mbid] = recording
            recording_status = "valid"
            friendly_title = str(recording.get("title") or local_title).strip()
            candidates.extend(
                _project_discovery_candidates(
                    recording, score=comp_report_policy()["recording_search"]["exact_recording_score"],
                    focused_artist_mbid=focused_artist_mbid,
                    comp_release_only=True,
                )
            )
            exact_error = (
                "The Recording and Artist IDs are valid, but no eligible "
                "official release was found."
            )

        if recording is not None and include_artist_albums:
            # An ineligible edition or a featured credit used to go straight
            # to Work. The first related compilation could then end the search.
            direct = bool(candidates)
            if not any(item.artist_album for item in candidates):
                searched_title = bool(local_title or friendly_title)
                albums, artist_search_error = _compilation_artist_albums(
                    core, http, headers, options, candidates, focused_artist_mbid,
                    str(recording.get("id") or tagged_recording_mbid).casefold(), local_title or friendly_title,
                    automatic=True, checked_details=checked_details, browse=browse,
                    tagged_details=recording if exact_valid else None,
                )
                candidates.extend(albums)
                if artist_search_error:
                    warnings.append(artist_search_error)
            if not direct and not any(item.artist_album for item in candidates):
                work_candidates, work_error = _interactive_work_candidates(
                    core,
                    http,
                    headers,
                    options,
                    tagged_recording_mbid,
                    focused_artist_mbid,
                    _related_work_mbids(recording),
                    checked_details,
                )
                candidates.extend(work_candidates)
                if work_error and not work_candidates:
                    warnings.append(work_error)

    # Direct embed verification needs the identity, never release suggestions.
    if include_artist_albums and not candidates and local_title:
        for candidate_artist_mbid, candidate_artist_name, _artist_score in resolved_artists:
            query = (
                f"{_recording_title_clause(local_title)} "
                f"AND arid:{candidate_artist_mbid}"
            )
            suggestions, search_error = [], ""
            if not searched_title or candidate_artist_mbid != focused_artist_mbid:
                suggestions, search_error = _search_recording_candidates(
                    core, http, headers, options, query,
                    artist_mbid=candidate_artist_mbid, tagged_recording_mbid="",
                    checked_details=checked_details, tagged_details=recording if exact_valid else None,
                )
            if not candidates and not suggestions and not search_error and (lazy := _lazy_recording_clause(local_title)):
                suggestions, search_error = _search_recording_candidates(
                    core, http, headers, options, f"{lazy} AND arid:{candidate_artist_mbid}",
                    artist_mbid=candidate_artist_mbid, tagged_recording_mbid="",
                    checked_details=checked_details, tagged_details=recording if exact_valid else None,
                )
            candidates.extend(suggestions)
            if search_error:
                warnings.append(
                    "Additional Artist/title suggestions were unavailable for "
                    f"{candidate_artist_name}: {search_error}"
                )

            if candidates:
                break

    if include_artist_albums and exact_valid and not candidates and local_title:
        albums, search_error = _same_title_artist_album_candidates(
            core, http, headers, options, focused_artist_mbid, friendly_artist, local_title,
        )
        candidates.extend(albums)
        if search_error:
            warnings.append(search_error)
    finalized = _finalize_discovery_candidates(candidates)
    used_fuzzy = any(item.score < 95 for item in finalized)
    if exact_valid:
        identity_message = (
            f"Validated Recording and Artist identity: {friendly_artist} — "
            f"{friendly_title}"
        )
        if used_fuzzy:
            identity_message += (
                ". Lower-percentage results are same-artist title "
                "suggestions, not the tagged Recording ID."
            )
        error = "" if finalized else exact_error
        status = "valid"
        recording_status = "valid"
    else:
        identity_message = (
            exact_error
            + (
                " Artist-restricted title recovery is shown below; choose a "
                "release or correct Advanced IDs."
                if finalized
                else ""
            )
        )
        error = "" if finalized else exact_error
        status = recording_status
    if artist_search_error:
        identity_message += " · Artist album search incomplete."
    return DiscoveryResolution(
        candidates=finalized,
        error=error,
        warnings=tuple(dict.fromkeys(value for value in warnings if value)),
        identity_status=status,
        identity_message=identity_message,
        recording_status=recording_status,
        artist_status="unresolved" if catalog_focus_only else "valid",
        friendly_artist=friendly_artist,
        friendly_title=friendly_title,
        focused_artist_mbid=focused_artist_mbid,
        used_fuzzy_search=used_fuzzy,
        retry_artists=tuple(resolved_artists) if not catalog_focus_only and (artist_search_error or error) else (),
        retry_recording=recording if exact_valid and (artist_search_error or error) else None,
        recording_busy=recording is None and exact_error == "MusicBrainz returned HTTP 503",
        retry_browse=browse if artist_search_error else None,
    )


def release_candidate_from_discovery(
    item: DiscoveryCandidate,
) -> ReleaseCandidate:
    return ReleaseCandidate(
        item.recording_mbid,
        item.release_mbid,
        item.release_group_mbid,
        item.release_class,
        item.class_rank,
        0,
        item.release_title,
        item.release_artist,
        item.artist_mbids_key,
        item.release_date,
    )


def resolve_release_by_id(
    core: Any,
    http: Any,
    config_file: Path,
    cfg: dict[str, Any],
    track: Any,
    release_mbid: str,
    options: MusicBrainzOptions,
) -> ReleaseResolution:
    """Resolve one operator-supplied Release MBID without changing tags."""
    releases = _mbids(release_mbid)
    recordings = _mbids(getattr(track, "recording_mbid", None))
    artists = _mbids(getattr(track, "artist_mbid", None))
    if len(releases) != 1 or len(recordings) != 1 or not artists:
        return ReleaseResolution((), "none", "Missing authoritative compilation IDs")
    if options.retry_max == 0:
        return ReleaseResolution(
            (), "musicbrainz", "MusicBrainz attempt budget is zero"
        )
    release_id = next(iter(releases))
    recording_id = next(iter(recordings))
    artist_mbids_key = _artist_key(artists)
    try:
        headers, _mode = core.mb_headers(config_file, cfg)
    except Exception as exc:
        return ReleaseResolution(
            (),
            "musicbrainz",
            "MusicBrainz authentication/refresh failed: "
            f"{type(exc).__name__}",
        )
    url = f"{core.MB_BASE}/release/{release_id}"
    payload, error = _request_musicbrainz_entity(
        http, url, {"inc": "artist-credits+recordings+release-groups", "fmt": "json"},
        headers, options, "Release",
    )
    if payload is None:
        return ReleaseResolution((), "musicbrainz", error)
    if str(payload.get("status") or "").strip().casefold() != "official":
        return ReleaseResolution(
            (),
            "musicbrainz",
            "Release is not Official",
        )
    release_recordings = {}
    for medium in payload.get("media", []):
        if not isinstance(medium, dict):
            continue
        for item in medium.get("tracks", []):
            if not isinstance(item, dict):
                continue
            recording = item.get("recording")
            if isinstance(recording, dict):
                release_recordings[str(recording.get("id") or "").casefold()] = recording
    matched_recording = release_recordings.get(recording_id)
    if matched_recording is None and release_recordings:
        # Only a confirmed move of the tagged recording can prove that its
        # successor on this release is the same recording. Check both credits.
        canonical, error = _request_musicbrainz_entity(
            http, f"{core.MB_BASE}/recording/{recording_id}",
            {"fmt": "json", "inc": "artist-credits"}, headers, options, "Recording",
        )
        if error:
            return ReleaseResolution((), "musicbrainz", error)
        if canonical and artists.issubset(_credit_mbids(canonical.get("artist-credit"))):
            matched_recording = release_recordings.get(canonical["id"].casefold())
    if matched_recording is None:
        return ReleaseResolution(
            (),
            "musicbrainz",
            "Release does not contain the selected Recording ID",
        )
    if not artists.issubset(
        _credit_mbids(matched_recording.get("artist-credit"))
    ):
        return ReleaseResolution(
            (),
            "musicbrainz",
            "Release recording Artist ID does not match the selected Artist ID",
        )
    group = payload.get("release-group")
    group = group if isinstance(group, dict) else {}
    classification = _release_class(payload)
    if classification is not None:
        release_class, class_rank = classification
    else:
        primary_type = (
            str(group.get("primary-type") or "release")
            .strip()
            .casefold()
        )
        release_class = primary_type or "release"
        class_rank = 3
    candidate = ReleaseCandidate(
        recording_id,
        release_id,
        next(iter(_mbids(group.get("id"))), ""),
        release_class,
        class_rank,
        0,
        str(payload.get("title") or "").strip(),
        _credit_text(payload.get("artist-credit")),
        artist_mbids_key,
        str(payload.get("date") or ""),
    )
    return ReleaseResolution(
        (candidate,),
        "musicbrainz-manual-release",
        recording_title=str(matched_recording.get("title") or "").strip(),
        recording_artist=_credit_text(
            matched_recording.get("artist-credit")
        ),
    )


def release_from_local_row(core: Any, row: dict[str, Any]) -> Any:
    return core.Release(
        str(row.get("musicbrainz_albumid") or ""),
        str(row.get("album_name") or ""),
        str(row.get("album_artist") or ""),
        str(row.get("musicbrainz_releasegroupid") or "") or None,
        str(row.get("album_name") or "") or None,
        None,
    )


def release_from_candidate(core: Any, item: ReleaseCandidate) -> Any:
    return core.Release(
        item.release_mbid,
        item.release_title,
        item.release_artist,
        item.release_group_mbid or None,
        item.release_title or None,
        None,
    )


def prepare_embedded_artwork(
    core: Any,
    candidate: Any,
    cfg: dict[str, Any],
) -> tuple[bytes, dict[str, Any], str]:
    """Apply normal image policy while capping output at configured ladder."""
    range_cfg = core.section(cfg, "range")
    if "ladder" not in range_cfg:
        raise core.SplinedError(
            "Config v5 [range].ladder is required for compilation track art."
        )
    try:
        ladder = int(range_cfg["ladder"])
    except (TypeError, ValueError) as exc:
        raise core.SplinedError(
            "Config v5 [range].ladder must be an integer."
        ) from exc
    if ladder <= 0:
        raise core.SplinedError(
            "Config v5 [range].ladder must be greater than 0."
        )
    manual_cfg = copy.deepcopy(cfg)
    manual_cfg.setdefault("range", {})["ideal"] = ladder
    manual_cfg.setdefault("output", {})["upscale_below_ideal"] = False
    manual_cfg["output"]["evaluate_final_image"] = True
    target = (
        str(candidate.format).casefold()
        if str(candidate.format).casefold() in {"jpeg", "png"}
        else core.formats(cfg)[0]
    )
    content, info = core.prepare_final(
        candidate, manual_cfg, target, allow_out_of_range=True
    )
    return content, info, target


def _replace_id3_front(path: Path, data: bytes, mime: str) -> None:
    """Replace only the front APIC frame, preserving other ID3v2 bytes.

    Mutagen's full ID3.save() serializes *every* frame and previously forced
    v2.4 multi-value fields into slash-packed v2.3. No full tag writer is
    permitted for a picture-only operation.
    """
    content = path.read_bytes()

    def synchsafe_size(raw: bytes) -> int:
        if len(raw) != 4 or any(byte & 0x80 for byte in raw):
            raise ValueError("Invalid ID3v2 synchsafe size")
        return (
            (raw[0] << 21) | (raw[1] << 14) | (raw[2] << 7) | raw[3]
        )

    def encode_synchsafe(value: int) -> bytes:
        if value < 0 or value > 0x0FFFFFFF:
            raise ValueError("ID3 tag is too large")
        return bytes((
            (value >> 21) & 0x7F, (value >> 14) & 0x7F,
            (value >> 7) & 0x7F, value & 0x7F,
        ))

    if content.startswith(b"ID3"):
        if len(content) < 10:
            raise ValueError("Truncated original ID3v2 header")
        version, revision, flags = content[3:6]
        if version not in (3, 4):
            raise ValueError(
                f"ID3v2.{version} cannot be safely edited without conversion"
            )
        if flags:
            raise ValueError(
                "ID3 unsynchronization/extended-header/footer requires "
                "a verified lossless writer; original audio was not changed"
            )
        original_size = synchsafe_size(content[6:10])
        if 10 + original_size > len(content):
            raise ValueError("Invalid original ID3v2 tag size")
        tag_bytes = content[10:10 + original_size]
        audio_bytes = content[10 + original_size:]
    else:
        version, revision, flags = 4, 0, 0
        tag_bytes, audio_bytes = b"", content

    preserved = bytearray()
    cursor = 0
    while cursor + 10 <= len(tag_bytes):
        header = tag_bytes[cursor:cursor + 10]
        if header == b"\0" * 10:
            break
        frame_id = header[:4]
        if not all(
            65 <= char <= 90 or 48 <= char <= 57 for char in frame_id
        ):
            raise ValueError("Unsafe or malformed original ID3 frame")
        frame_length = (
            synchsafe_size(header[4:8])
            if version == 4 else int.from_bytes(header[4:8], "big")
        )
        frame_end = cursor + 10 + frame_length
        if frame_length == 0 or frame_end > len(tag_bytes):
            raise ValueError("Invalid original ID3 frame length")
        original_frame = tag_bytes[cursor:frame_end]
        is_front = False
        if frame_id == b"APIC":
            if header[8:10] != b"\0\0":
                raise ValueError("Unsupported protected APIC flags")
            payload = original_frame[10:]
            mime_end = payload.find(b"\0", 1)
            if mime_end < 0 or mime_end + 1 >= len(payload):
                raise ValueError("Malformed existing APIC frame")
            is_front = payload[mime_end + 1] == 3
        if not is_front:
            preserved.extend(original_frame)
        cursor = frame_end
    if any(byte != 0 for byte in tag_bytes[cursor:]):
        raise ValueError("Invalid ID3 frame padding or trailing data")

    # The APIC description is Latin-1 for v2.3, UTF-8 for v2.4.
    # This adds only the approved front picture; every other frame remains
    # *byte-identical* to its original representation and ordering.
    text_encoding = 0 if version == 3 else 3
    picture_body = (
        bytes([text_encoding]) + mime.encode("ascii") + b"\0"
        + b"\x03Cover\0" + data
    )
    frame_size = (
        len(picture_body).to_bytes(4, "big")
        if version == 3 else encode_synchsafe(len(picture_body))
    )
    preserved.extend(b"APIC" + frame_size + b"\0\0" + picture_body)
    tag_size = len(preserved)
    header = b"ID3" + bytes((version, revision, flags))
    header += encode_synchsafe(tag_size)
    path.write_bytes(header + preserved + audio_bytes)


def _replace_flac_front(
    path: Path,
    data: bytes,
    mime: str,
    info: dict[str, Any],
) -> None:
    audio = FLAC(path)
    preserved = [
        value for value in audio.pictures
        if int(getattr(value, "type", 0) or 0) != 3
    ]
    picture = Picture()
    picture.type = 3
    picture.mime = mime
    picture.desc = "Cover"
    picture.width = int(info.get("width", 0) or 0)
    picture.height = int(info.get("height", 0) or 0)
    picture.depth = 24
    picture.data = data
    audio.clear_pictures()
    for value in preserved:
        audio.add_picture(value)
    audio.add_picture(picture)
    audio.save()


def _replace_mp4_front(path: Path, data: bytes, image_format: str) -> None:
    audio = MP4(path)
    if audio.tags is None:
        audio.add_tags()
    assert audio.tags is not None
    kind = (
        MP4Cover.FORMAT_PNG
        if image_format == "png"
        else MP4Cover.FORMAT_JPEG
    )
    audio.tags["covr"] = [MP4Cover(data, imageformat=kind)]
    audio.save()


def _replace_vorbis_front(
    path: Path,
    data: bytes,
    mime: str,
    info: dict[str, Any],
) -> None:
    audio = MutagenFile(path)
    if audio is None:
        raise ValueError("unsupported Vorbis-family file")
    if audio.tags is None:
        audio.add_tags()
    picture = Picture()
    picture.type = 3
    picture.mime = mime
    picture.desc = "Cover"
    picture.width = int(info.get("width", 0) or 0)
    picture.height = int(info.get("height", 0) or 0)
    picture.depth = 24
    picture.data = data
    preserved: list[str] = []
    for encoded in list(audio.tags.get("metadata_block_picture", [])):
        try:
            existing = Picture(base64.b64decode(encoded))
        except Exception:
            continue
        if int(existing.type or 0) != 3:
            preserved.append(encoded)
    preserved.append(base64.b64encode(picture.write()).decode("ascii"))
    audio.tags["metadata_block_picture"] = preserved
    for key in ("coverart", "coverartmime"):
        if key in audio.tags:
            del audio.tags[key]
    audio.save()


def replace_embedded_artwork(
    track_path: Path,
    data: bytes,
    image_format: str,
    info: dict[str, Any],
) -> None:
    """Mutate a staged copy and atomically replace the complete audio file."""
    path = Path(track_path)
    suffix = path.suffix.casefold()
    descriptor, staged_name = tempfile.mkstemp(
        prefix=f".{path.name}.splined-",
        suffix=suffix,
        dir=path.parent,
    )
    os.close(descriptor)
    staged = Path(staged_name)
    mime = "image/png" if image_format == "png" else "image/jpeg"
    try:
        # NAS/CIFS/FUSE libraries can allow file replacement while rejecting
        # chmod/utime operations.  copy2() makes those metadata calls part of
        # the copy and turns an otherwise valid artwork write into EPERM.
        # Copy the complete audio bytes first, then preserve the source mode
        # only when the mounted filesystem supports it.
        shutil.copyfile(path, staged)
        try:
            shutil.copymode(path, staged)
        except OSError:
            pass
        if suffix == ".mp3":
            _replace_id3_front(staged, data, mime)
        elif suffix in {".wav", ".aiff", ".aif"}:
            # Container-aware writers preserve RIFF/AIFF audio headers.
            audio=MutagenFile(staged)
            if audio is None: raise ValueError('Unsupported audio container')
            if audio.tags is None: audio.add_tags()
            preserved=[frame for frame in audio.tags.getall('APIC') if int(frame.type)!=3]
            audio.tags.delall('APIC')
            for frame in preserved: audio.tags.add(frame)
            audio.tags.add(APIC(encoding=3,mime=mime,type=3,desc='Cover',data=data))
            audio.save()
        elif suffix == ".flac":
            _replace_flac_front(staged, data, mime, info)
        elif suffix in {".m4a", ".mp4"}:
            _replace_mp4_front(staged, data, image_format)
        elif suffix in {".ogg", ".opus"}:
            _replace_vorbis_front(staged, data, mime, info)
        else:
            raise ValueError(f"unsupported embedded-artwork format: {suffix}")
        # Compare source and staged metadata/stream before publication. Any
        # changed ID3 version, Artist/MB/custom frame, non-front image, or
        # altered audio leaves the original source file untouched.
        assert_artwork_only(path, staged)
        # Windows, SMB, and antivirus readers can briefly retain a handle after
        # preview/readback. The staged audio is already complete at this point,
        # so retry only the atomic publication step; never rewrite the source in
        # place or weaken the verified-copy behavior.
        for attempt in range(12):
            try:
                os.replace(staged, path)
                break
            except PermissionError:
                if attempt == 11:
                    raise
                time.sleep(min(0.05 * (2**attempt), 0.4))
    finally:
        staged.unlink(missing_ok=True)


def record_application(
    core: Any,
    config_file: Path,
    cfg: dict[str, Any],
    track: Any,
    *,
    source_kind: str,
    source_locator: str,
    release_mbid: str,
    artwork: bytes,
    outcome: str,
    authority_validated: bool,
    operator_accepted: bool = False,
    album_path: str = "",
    total_tracks: int = 0,
    completed_tracks: int = 0,
) -> bool:
    recording = next(iter(_mbids(getattr(track, "recording_mbid", None))), "")
    artist = _artist_key(_mbids(getattr(track, "artist_mbid", None)))
    connection = connect_catalog(
        _database_path(core, config_file, cfg), timeout=10.0
    )
    try:
        verified = authority_validated and recording and artist
        if not verified and operator_accepted:
            # Same completion semantics as Save COMP. A read-back image is
            # accepted without certifying a recording, credit or edition.
            source_kind = "operator-accepted-existing-artwork"
            recording = artist = release_mbid = ""
        elif not verified:
            with connection:
                # A prior authority row must not keep a now-unresolved track
                # green after a verified artwork-only write.
                connection.execute(
                    "DELETE FROM compilation_track_artwork WHERE track_path=?",
                    (str(track.path),),
                )
            return False
        with connection:
            _ensure_progress_table(connection)
            connection.execute(
                "INSERT INTO compilation_track_artwork"
                "(track_path, recording_mbid, artist_mbid, source_kind, "
                "source_locator, release_mbid, artwork_sha256, outcome, "
                "applied_at, splined_version) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(track_path) DO UPDATE SET "
                "recording_mbid=excluded.recording_mbid, "
                "artist_mbid=excluded.artist_mbid, "
                "source_kind=excluded.source_kind, "
                "source_locator=excluded.source_locator, "
                "release_mbid=excluded.release_mbid, "
                "artwork_sha256=excluded.artwork_sha256, "
                "outcome=excluded.outcome, "
                "applied_at=excluded.applied_at, "
                "splined_version=excluded.splined_version",
                (
                    str(track.path),
                    recording,
                    artist,
                    source_kind,
                    source_locator,
                    release_mbid or None,
                    hashlib.sha256(artwork).hexdigest(),
                    outcome,
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    str(core.display_version()),
                ),
            )
            if album_path and total_tracks > 0 and completed_tracks > 0:
                _write_progress(
                    connection,
                    album_path,
                    total_tracks,
                    completed_tracks,
                    str(core.display_version()),
                )
        saved = connection.execute(
            "SELECT recording_mbid, artist_mbid, artwork_sha256, outcome "
            "FROM compilation_track_artwork WHERE track_path=?",
            (str(track.path),),
        ).fetchone()
        if not saved:
            return False
        value = lambda key, index: (
            saved[key] if hasattr(saved, "keys") else saved[index]
        )
        return bool(
            str(value("recording_mbid", 0)).casefold() == recording
            and str(value("artist_mbid", 1)).casefold() == artist.casefold()
            and str(value("artwork_sha256", 2)) == hashlib.sha256(artwork).hexdigest()
            and str(value("outcome", 3)) == outcome
        )
    finally:
        connection.close()


def _ensure_progress_table(connection: Any) -> None:
    connection.execute(
        "CREATE TABLE IF NOT EXISTS compilation_album_progress ("
        "album_path TEXT PRIMARY KEY COLLATE NOCASE, "
        "total_tracks INTEGER NOT NULL, "
        "completed_tracks INTEGER NOT NULL, "
        "status TEXT NOT NULL CHECK(status IN ('incomplete', 'complete')), "
        "updated_at TEXT NOT NULL, "
        "splined_version TEXT NOT NULL)"
    )


def _write_progress(
    connection: Any,
    album_path: str,
    total_tracks: int,
    completed_tracks: int,
    version: str,
) -> None:
    total = max(0, int(total_tracks))
    completed = min(total, max(0, int(completed_tracks)))
    if not album_path or total <= 0:
        return
    status = "complete" if completed >= total else "incomplete"
    connection.execute(
        "INSERT INTO compilation_album_progress"
        "(album_path, total_tracks, completed_tracks, status, updated_at, "
        "splined_version) VALUES(?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(album_path) DO UPDATE SET "
        "total_tracks=excluded.total_tracks, "
        "completed_tracks=excluded.completed_tracks, "
        "status=excluded.status, updated_at=excluded.updated_at, "
        "splined_version=excluded.splined_version",
        (
            album_path,
            total,
            completed,
            status,
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            version,
        ),
    )


def record_progress(
    core: Any,
    config_file: Path,
    cfg: dict[str, Any],
    album_path: str,
    total_tracks: int,
    completed_tracks: int,
) -> None:
    """Persist compilation progress independently of an artwork write."""
    connection = connect_catalog(
        _database_path(core, config_file, cfg), timeout=10.0
    )
    try:
        with connection:
            _ensure_progress_table(connection)
            _write_progress(
                connection,
                album_path,
                total_tracks,
                completed_tracks,
                str(core.display_version()),
            )
    finally:
        connection.close()


def completed_track_paths(
    core: Any,
    config_file: Path,
    cfg: dict[str, Any],
    album_path: str,
    tracks: list[Any],
) -> set[str]:
    """Return only prior successful writes whose authoritative IDs still match.

    Compilation resume is deliberately lazy. It reads the small write
    ledger only when compilation work starts; the fast Album index remains one
    representative-track inspection per album.
    """
    database = _database_path(core, config_file, cfg)
    if not database.exists() or not tracks:
        return set()
    connection = connect_catalog(database, timeout=10.0)
    try:
        _ensure_progress_table(connection)
        saved = {
            str(row["track_path"]): row
            for row in connection.execute(
                "SELECT track_path, recording_mbid, artist_mbid, outcome "
                "FROM compilation_track_artwork "
                "WHERE outcome='embedded-replaced'"
            )
        }
        completed: set[str] = set()
        for track in tracks:
            path = str(track.path)
            row = saved.get(path)
            if row is None:
                continue
            recording = next(
                iter(_mbids(getattr(track, "recording_mbid", None))), ""
            )
            artists = _artist_key(
                _mbids(getattr(track, "artist_mbid", None))
            )
            if (
                recording
                and artists
                and str(row["recording_mbid"]).casefold() == recording
                and str(row["artist_mbid"]).casefold() == artists
            ):
                completed.add(path)
        with connection:
            if completed:
                _write_progress(
                    connection,
                    album_path,
                    len(tracks),
                    len(completed),
                    str(core.display_version()),
                )
            else:
                connection.execute(
                    "DELETE FROM compilation_album_progress "
                    "WHERE album_path=?",
                    (album_path,),
                )
        return completed
    finally:
        connection.close()


def install(core: Any) -> None:
    """Expose compilation track-art APIs without wrapping Album scan functions."""
    global _INSTALLED
    if _INSTALLED or getattr(
        core, "_splined_compilation_authority_policy_installed", False
    ):
        return
    _INSTALLED = True
    core.compilation_manual_album_eligible = manual_album_eligible
    core.compilation_manual_track_eligible = manual_track_eligible
    core.compilation_credential_options = partial(credential_options, core)
    core.compilation_local_artwork_rows = partial(local_artwork_rows, core)
    core.compilation_resolve_releases = partial(
        resolve_release_candidates, core
    )
    core.compilation_resolve_release_id = partial(
        resolve_release_by_id, core
    )
    core.compilation_discover_releases = partial(
        discover_recording_releases, core
    )
    core.compilation_resolve_interactive_identity = partial(
        resolve_interactive_identity_matches, core
    )
    core.compilation_resolve_advanced_interactive = partial(
        resolve_advanced_interactive_matches, core
    )
    core.compilation_release_candidate_from_discovery = (
        release_candidate_from_discovery
    )
    core.compilation_release_from_local = partial(
        release_from_local_row, core
    )
    core.compilation_release_from_candidate = partial(
        release_from_candidate, core
    )
    core.compilation_prepare_embedded = partial(
        prepare_embedded_artwork, core
    )
    core.compilation_replace_embedded = replace_embedded_artwork
    core.compilation_record_application = partial(record_application, core)
    core.compilation_record_progress = partial(record_progress, core)
    core.compilation_completed_track_paths = partial(
        completed_track_paths, core
    )
    core.compilation_mbids = _mbids
    core._splined_compilation_authority_policy_installed = True
