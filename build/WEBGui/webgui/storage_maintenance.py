"""Explicit, resumable reconciliation of verified Storage v2 filenames."""

import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import sys
import tomllib

from PIL import Image

from webgui.database import Database, deployment_database_url
from webgui.storage import PATHS, configured_storage, installation_storage


MANAGED_ART = re.compile(
    r"(artist|banner)-(mbid-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|name-[0-9a-f]{32})\.(png|jpg|jpeg|webp)",
    re.ASCII | re.IGNORECASE,
)
OVERVIEW_PROFILE = re.compile(r"artist-name-[0-9a-f]{32}-overview\.json")
FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
ALBUM_FIELDS = "album_key AS key,cover_path AS path,cover_name AS name,cover_names_json AS names"
VERSION = 2
NAVIDROME = re.compile(r"navidrome-(?:url-)?(0|[1-9][0-9]{0,9})-([0-9a-f]{64})\.png", re.ASCII | re.I)
OLD_NAVIDROME = re.compile(r"([0-9a-f]{64})\.(?:png|img)", re.ASCII | re.I)
EMBEDDED = re.compile(r"(?:front|embedded)-([0-9a-f]{64})\.(png|jpg|jpeg|webp)", re.ASCII | re.I)
OLD_WEB_PREVIEW = re.compile(r"splined-track-preview-[0-9a-f]{24}\.(png|jpg|jpeg|webp)", re.ASCII | re.I)
SAMPLE = re.compile(r"(.+)\.sample\.(png|jpg|jpeg|webp)", re.ASCII | re.I)
LEGACY_THUMBNAIL_PATHS = json.loads(
    Path(__file__).with_name("storage-legacy-thumbnail-paths.json").read_text(encoding="utf-8")
)
NAVIDROME_SOURCES = (
    "navidrome", "default_thumb_cache", "active_thumbs", "inactive_thumbs", "artist_search",
    *LEGACY_THUMBNAIL_PATHS,
)
PREVIEW_SOURCES = ("comp_report", "embedded_previews")
UNKNOWN_ASSETS = {
    "unknown_portrait": ("Unknown Artist Portrait.png", (1800, 1800)),
    "unknown_banner": ("Unknown Artist Banner.png", (1920, 1080)),
}
SAMPLE_PROVIDERS = {name.casefold(): name for name in (
    "local", "embedded", "navidrome", "musicbrainz", "coverartarchive",
    "fanarttv", "itunes", "deezer", "discogs", "lastfm", "amazon",
)}
CORRECTABLE = {"artist_art", "samples", *NAVIDROME_SOURCES, *PREVIEW_SOURCES, *UNKNOWN_ASSETS}
FILE_PURPOSES = {"album_outbox", "comp_outbox", "queue_sqlite"}
ENGINE_PURPOSES = {"pgdata", "sqlite", "queue_sqlite"}


def _object(path):
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON report or plan")
    return value


def _database_for_config(config):
    url = deployment_database_url() or str(config.get("database", {}).get("url") or "")
    return Database(url) if url else None


def _postgres_inventory(database):
    if database is None:
        raise ValueError("Supply WebGUI's configured PostgreSQL connection to establish reference scope")
    with closing(database.connect()) as db, db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        names = [
            (row["artist_name"], row["mbid"])
            for row in db.execute("SELECT DISTINCT artist_name, COALESCE(musicbrainz_artistid,'') AS mbid FROM artists")
        ]
        rows = [
            dict(row) for row in db.execute(
                f"SELECT {ALBUM_FIELDS} FROM albums WHERE "
                "('/' || lower(replace(cover_path,chr(92),'/'))) ~ '/(_shared|_cache)/'"
            )
        ]
        # These payloads can hold pinned assets or opaque application state.
        # Leave a file alone if a live record refers to it through these fields.
        opaque = [
            row["body"] for row in db.execute(
                "SELECT payload_json AS body FROM cache_entries "
                "UNION ALL SELECT concat_ws(' ', payload, progress, decision, result) AS body FROM web_jobs"
            )
        ]
        return names, rows, opaque


def _evidence(path):
    before = path.stat()
    with path.open("rb") as stream:
        digest = sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("File changed while it was being read")
    return {
        "name": path.name,
        "mtime_ns": before.st_mtime_ns,
        "mtime_utc": datetime.fromtimestamp(before.st_mtime_ns / 1_000_000_000, timezone.utc).isoformat(),
        "size": before.st_size,
        "sha256": digest.hexdigest(),
    }


def _variant(path, extension):
    with Image.open(path) as image:
        if FORMATS.get(image.format) != extension or getattr(image, "n_frames", 1) != 1:
            raise ValueError("File encoding does not match its expected static artwork format")
        if image.width * image.height > 64 * 1024 * 1024:
            raise ValueError("Artwork dimensions exceed the supported limit")
        orientation = image.getexif().get(274, 1)
        alpha = image.convert("RGBA").getchannel("A")
        # The alpha footprint distinguishes circles, padded banners, and square
        # art with genuine transparency even if role and dimensions match.
        fingerprint = sha256(alpha.tobytes()).hexdigest()
        return (image.width, image.height, orientation, fingerprint)


def _source_relative(purpose):
    return LEGACY_THUMBNAIL_PATHS[purpose] if purpose in LEGACY_THUMBNAIL_PATHS else PATHS[purpose]


def _source_directory(storage, purpose):
    return storage.root / _source_relative(purpose)


def _approved_path(root, purpose, subdirectories, name, path_type=Path, *, source=False):
    if purpose not in CORRECTABLE or (subdirectories and (purpose != "samples" or len(subdirectories) != 2)):
        raise ValueError("The filename is outside the supported storage purposes")
    parts = [*subdirectories, name]
    if not isinstance(subdirectories, (tuple, list)) or any(
           not isinstance(part, str) or not part or part in (".", "..")
           or re.search(r'[\\/:*?"<>|\x00-\x1f]', part) or part.endswith((".", " ")) for part in parts):
        raise ValueError("The plan contains an unsafe path component")
    if not source and purpose in LEGACY_THUMBNAIL_PATHS:
        raise ValueError("A retired thumbnail directory cannot be a destination")
    path = path_type(root).joinpath(*PurePosixPath(_source_relative(purpose)).parts, *parts)
    if path_type is Path and path.resolve() != path:
        raise ValueError("The plan contains a filesystem alias")
    return path


def _record_path(root, record, path_type=Path):
    return _approved_path(root, record["purpose"], record["subdirectories"], record["name"], path_type, source=True)


def _target_path(root, item, path_type=Path):
    return _approved_path(root, item["purpose"], item["subdirectories"], item["destination"], path_type)


def _changes(rows, corrections, root, path_type):
    renames = {}
    destinations = set()
    for item in corrections:
        target = _target_path(root, item, path_type)
        destinations.add(str(target))
        for file in item["files"]:
            source = _record_path(root, file, path_type)
            if str(source) != str(target):
                renames[str(source)] = (source, target)

    changes, blockers = [], []
    for old in rows:
        path = path_type(old["path"])
        pair = renames.get(str(path))
        if pair is None:
            if str(path) in destinations:
                continue
            # A reference written with an alias or unreviewed spelling cannot be
            # used as evidence that this file is unreferenced.
            for source, _ in renames.values():
                if (path.name.casefold() == source.name.casefold() and
                        (not path.is_absolute() or path.parent == source.parent or
                         path.as_posix().casefold().endswith("/" + source.relative_to(root).as_posix().casefold()))):
                    blockers.append(source.name)
            continue
        source, target = pair
        names = json.loads(old["names"])
        if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
            blockers.append(source.name)
            continue
        updated = [target.name if name == source.name else name for name in names]
        new = {
            **old, "path": str(target),
            "name": target.name if old["name"] == source.name else old["name"],
            "names": json.dumps(updated, ensure_ascii=False, separators=(",", ":")) if names != updated else old["names"],
        }
        changes.append({"old": old, "new": new})
    return changes, blockers


def _storage_files(storage, purpose):
    folder = _source_directory(storage, purpose)
    if folder.resolve() != folder:
        raise ValueError(f"Cannot audit aliased storage directory: {purpose}")
    if not folder.is_dir():
        return []
    if purpose != "samples":
        directory_boundaries = set(PATHS.values()) | set(LEGACY_THUMBNAIL_PATHS.values())
        return sorted(path for path in folder.iterdir()
                      if path.relative_to(storage.root).as_posix() not in directory_boundaries)

    # Samples have exactly two owner-selected Artist/Album directory levels.
    def entries(path, depth):
        for entry in path.iterdir():
            if depth and entry.is_dir() and not entry.is_symlink() and entry.resolve() == entry:
                yield from entries(entry, depth - 1)
            else:
                yield entry
    return sorted(entries(folder, 2))


def _navidrome_name(name):
    match = NAVIDROME.fullmatch(name)
    return match if match and int(match[1]) <= 0xFFFFFFFF else None


def _canonical_name(purpose, name, navidrome_labels):
    if purpose in NAVIDROME_SOURCES:
        if _navidrome_name(name):
            return "navidrome", name.lower()
        if match := OLD_NAVIDROME.fullmatch(name):
            candidates = navidrome_labels.get(match[1].lower(), set())
            if len(candidates) == 1:
                return "navidrome", next(iter(candidates))
    elif purpose in PREVIEW_SOURCES:
        if match := EMBEDDED.fullmatch(name):
            digest, extension = map(str.lower, match.groups())
            return purpose, f"front-{digest}.{'jpg' if extension == 'jpeg' else extension}"
    elif purpose == "samples":
        if (match := SAMPLE.fullmatch(name)) and (provider := SAMPLE_PROVIDERS.get(match[1].casefold())):
            extension = match[2].lower()
            return purpose, f"{provider}.sample.{'jpg' if extension == 'jpeg' else extension}"
    elif purpose in UNKNOWN_ASSETS and name.casefold() == UNKNOWN_ASSETS[purpose][0].casefold():
        return purpose, UNKNOWN_ASSETS[purpose][0]
    return None


def _storage_audit(storage, inspected, windows):
    audit = {}
    for purpose, relative in sorted(PATHS.items()):
        path = storage.root / relative
        if purpose in ENGINE_PURPOSES:
            policy = "database-engine-owned, never traversed"
        elif purpose in CORRECTABLE:
            policy = "validated naming candidates reviewed"
        elif purpose.startswith(("credentials_", "config_")):
            policy = "client-specific, contents outside filename reconciliation"
        elif purpose in ("staged_artwork", "queue_postgres", "embedded_originals", "comp_repair"):
            policy = "protected job payloads or recovery evidence"
        elif purpose in FILE_PURPOSES:
            policy = "fixed filename, not a rename candidate"
        else:
            policy = "retained or operation-owned naming, no proven legacy alias"
        audit[purpose] = {
            "path": relative, "policy": policy,
            "webgui": "present" if path.exists() else "absent or not mounted",
            "windows": windows.get("layout", {}).get(purpose, "unverified"),
            **({"entries_examined": len(inspected[purpose])} if purpose in inspected else {}),
        }
    known = set(PATHS.values())
    for parent in sorted({part.as_posix() for relative in known for part in PurePosixPath(relative).parents}
                         - known - {"."}):
        purpose = f"directory:{parent}"
        audit[purpose] = {
            "path": parent, "policy": "approved directory parent",
            "webgui": "present" if (storage.root / parent).is_dir() else "absent or not mounted",
            "windows": windows.get("layout", {}).get(purpose, "unverified"),
        }
    return audit


def preview(storage, windows, database):
    from webgui.storage import artist_art_name_key

    if windows.get("version") != VERSION or not windows.get("windows_root"):
        raise ValueError("Supply a successful native Windows inventory")
    postgres_names, postgres_rows, opaque = _postgres_inventory(database)
    keys = defaultdict(set)
    mbids_by_key = defaultdict(set)
    for artist in windows["artists"]:
        canonical = artist_art_name_key(artist["name"])
        keys[canonical].add(canonical)
        if artist.get("mbid"):
            mbids_by_key[canonical].add(artist["mbid"].strip().casefold())
        for key in artist["keys"]:
            keys[key].add(canonical)
    for name, mbid in postgres_names:
        canonical = artist_art_name_key(name)
        if mbid:
            mbids_by_key[canonical].add(mbid.strip().casefold())
        for spelling in (name.strip().lower(), name.strip().casefold()):
            keys["name-" + sha256(spelling.encode()).hexdigest()[:32]].add(canonical)
        keys[canonical].add(canonical)

    unresolved, by_target = [], defaultdict(list)
    inspected = {purpose: _storage_files(storage, purpose) for purpose in sorted(CORRECTABLE)}
    for purpose in inspected:
        if ((windows.get("legacy_thumbnail_sources", {}).get(purpose)
             or windows.get("layout", {}).get(purpose)) in ("present", "unavailable", "aliased")
                and not _source_directory(storage, purpose).is_dir()):
            unresolved.append({"path": _source_relative(purpose),
                               "reason": "The Windows location could not be verified through the WebGUI mounts"})
    navidrome_labels = defaultdict(set)
    for purpose in NAVIDROME_SOURCES:
        for file in inspected[purpose]:
            if (match := _navidrome_name(file.name)) and not file.is_symlink() and file.is_file():
                navidrome_labels[match[2].lower()].add(file.name.lower())

    for purpose, files in inspected.items():
        for path in files:
            if purpose == "default_thumb_cache" and OVERVIEW_PROFILE.fullmatch(path.name):
                continue
            subdirectories = list(path.parent.relative_to(_source_directory(storage, purpose)).parts)
            relative = path.relative_to(storage.root).as_posix()
            if purpose == "artist_art" and (match := MANAGED_ART.fullmatch(path.name)):
                role, identity, extension = [part.lower() for part in match.groups()]
                if identity.startswith("name-"):
                    choices = keys[identity]
                    if len(choices) != 1 or any(len(mbids_by_key[key]) > 1 for key in choices):
                        unresolved.append({"path": relative, "reason": "No unique catalog-backed Artist name identity"})
                        continue
                    identity = next(iter(choices))
                canonical = purpose, f"{role}-{identity}.{'jpg' if extension == 'jpeg' else extension}"
            else:
                canonical = _canonical_name(purpose, path.name, navidrome_labels)
                if purpose == "samples" and len(subdirectories) != 2:
                    canonical = None
                if purpose in PREVIEW_SOURCES and (preview_name := OLD_WEB_PREVIEW.fullmatch(path.name)):
                    try:
                        if not path.is_file() or path.is_symlink():
                            raise ValueError("The legacy embedded preview is unsafe or unavailable")
                        extension = preview_name[1].lower()
                        canonical = purpose, f"front-{_evidence(path)['sha256']}.{'jpg' if extension == 'jpeg' else extension}"
                    except (OSError, ValueError) as error:
                        unresolved.append({"path": relative, "reason": str(error)})
                        continue
            if canonical is None:
                reason = "No verified canonical filename for this retained entry"
                if path.name.casefold().startswith(("circle-v2-", "web-v1-", "source-v1-")):
                    reason = "Legacy thumbnail has no proven equivalent unmasked rendition"
                elif purpose == "navidrome" and path.name.startswith(".navidrome-") and path.name.endswith(".pending"):
                    reason = "A publication claim is present. Only clear an abandoned claim with all writers stopped"
                unresolved.append({"path": relative, "reason": reason})
                continue
            target_purpose, destination = canonical
            by_target[(target_purpose, tuple(subdirectories), destination)].append((purpose, path))

    corrections = []
    protected = {name.casefold() for name in windows["opaque_references"]}
    opaque_text = "\n".join(str(body).casefold() for body in opaque)
    for (purpose, parts, destination), sources in sorted(by_target.items()):
        unproven = []
        try:
            target = _approved_path(storage.root, purpose, parts, destination)
            if len(sources) == 1 and str(sources[0][1]) == str(target):
                continue
            records, variants = [], set()
            for source_purpose, path in sources:
                if _approved_path(storage.root, source_purpose, parts, path.name, source=True) != path or not path.is_file():
                    raise ValueError("The reviewed source is unsafe or unavailable")
                evidence = _evidence(path)
                if OLD_NAVIDROME.fullmatch(path.name) and purpose == "navidrome":
                    # An unlabelled matching SHA may be a legacy Windows
                    # request digest, but it must still be the same PNG variant.
                    unproven.append(evidence)
                with Image.open(path) as image:
                    if purpose == "navidrome" and (image.mode != "RGBA" or image.get_format_mimetype() == "image/apng"):
                        raise ValueError("Navidrome source differs from the shared RGBA rendition")
                    if purpose in UNKNOWN_ASSETS and image.size != UNKNOWN_ASSETS[purpose][1]:
                        raise ValueError("UNKNOWN Artist asset dimensions differ from the supported variant")
                if purpose in PREVIEW_SOURCES:
                    digest = EMBEDDED.fullmatch(destination)[1]
                    if evidence["sha256"] != digest:
                        raise ValueError("Embedded preview filename does not match the content digest")
                variants.add(_variant(path, destination.rsplit(".", 1)[1]))
                records.append({**evidence, "purpose": source_purpose, "subdirectories": list(parts)})
            if len(unproven) == len(records):
                raise ValueError("The provider rendition has no labelled source")
            ordered = sorted(records, key=lambda item: (
                -item["mtime_ns"], item["purpose"] != purpose, item["name"] != destination, item["name"],
            ))
            if not all(item["mtime_ns"] > 0 for item in ordered):
                raise ValueError("A source has no usable original modification timestamp")
            if len({item["sha256"] for item in ordered if item["mtime_ns"] == ordered[0]["mtime_ns"]}) > 1:
                raise ValueError("Different source bytes have the same newest timestamp")
            if len(variants) != 1:
                raise ValueError("The source files have conflicting dimensions, orientation or transparency")
            if any(item["name"].casefold() in opaque_text or item["name"].casefold() in protected
                   for item in ordered):
                raise ValueError("An opaque or pinned database reference requires owner review")
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            unresolved.append({"files": [file.relative_to(storage.root).as_posix() for _, file in sources],
                               "reason": str(error)})
            continue
        corrections.append({"purpose": purpose, "subdirectories": list(parts), "destination": destination,
                            "winner": ordered[0], "files": ordered})

    windows_root = PureWindowsPath(windows["windows_root"])
    sqlite, sqlite_blockers = _changes(windows["sqlite_references"], corrections, windows_root, PureWindowsPath)
    postgres, postgres_blockers = _changes(postgres_rows, corrections, storage.root, Path)
    if blockers := {*sqlite_blockers, *postgres_blockers}:
        blocked_names = {name.casefold() for name in blockers}
        unresolved.extend({"path": name, "reason": "Database reference cannot be rewritten within its native root"}
                          for name in sorted(blockers))
        corrections = [item for item in corrections
                       if not any(file["name"].casefold() in blocked_names for file in item["files"])]
        sqlite, _ = _changes(windows["sqlite_references"], corrections, windows_root, PureWindowsPath)
        postgres, _ = _changes(postgres_rows, corrections, storage.root, Path)

    return {
        "version": VERSION, "windows_root": windows["windows_root"], "webgui_root": str(storage.root),
        "layout": _storage_audit(storage, inspected, windows),
        "legacy_thumbnail_sources": {
            purpose: {
                "path": relative,
                "windows": windows.get("legacy_thumbnail_sources", {}).get(
                    purpose, windows.get("layout", {}).get(purpose, "unverified"),
                ),
                "webgui": "present" if _source_directory(storage, purpose).is_dir() else "absent or not mounted",
                "entries_examined": len(inspected[purpose]),
            }
            for purpose, relative in LEGACY_THUMBNAIL_PATHS.items()
        },
        "corrections": corrections,
        "sqlite_references": sqlite, "postgres_references": postgres, "unresolved": unresolved,
    }


def _matches(path, record):
    if path.is_symlink() or not path.is_file():
        return False
    observed = _evidence(path)
    return all(observed[key] == record[key] for key in ("size", "sha256", "mtime_ns"))


def _validate_correction(item):
    purpose, destination = item["purpose"], item["destination"]
    if item["winner"] not in item["files"]:
        raise ValueError("The reviewed winner is absent from the original files")
    for record in item["files"]:
        name, source_purpose = record["name"], record["purpose"]
        if record["subdirectories"] != item["subdirectories"]:
            raise ValueError("The plan would change a resource's owner directory")
        if purpose == "artist_art":
            before, after = MANAGED_ART.fullmatch(name), MANAGED_ART.fullmatch(destination)
            valid = (before and after and destination == destination.lower()
                     and not destination.endswith(".jpeg") and source_purpose == purpose
                     and before[1].lower() == after[1]
                     and before[3].lower().replace("jpeg", "jpg") == after[3]
                     and (not before[2].lower().startswith("mbid-") or before[2].lower() == after[2]))
        elif purpose == "navidrome":
            after = _navidrome_name(destination)
            valid = (after and source_purpose in NAVIDROME_SOURCES and destination == destination.lower()
                     and (name.lower() == destination or
                          (OLD_NAVIDROME.fullmatch(name) and OLD_NAVIDROME.fullmatch(name)[1].lower() == after[2])))
        elif purpose in PREVIEW_SOURCES:
            after = EMBEDDED.fullmatch(destination)
            valid = (after and source_purpose == purpose and destination.startswith(f"front-{record['sha256']}.")
                     and (EMBEDDED.fullmatch(name) or OLD_WEB_PREVIEW.fullmatch(name)))
        else:
            valid = source_purpose == purpose and _canonical_name(purpose, name, {}) == (purpose, destination)
        if not valid:
            raise ValueError("The plan contains an unsupported filename correction")


def _paths(root, item, digest, index):
    target = _target_path(root, item)
    prefix = f".splined-names-{digest[:24]}-{index}"
    return target, target.with_name(f"{prefix}.displaced"), target.with_name(f"{prefix}.publishing")


def _present(path):
    # Exact enumeration is needed on a case-insensitive SMB or Windows share.
    return any(entry.name == path.name for entry in path.parent.iterdir()) if path.parent.is_dir() else False


def _stage(root, item, digest, index):
    target, displaced, publishing = _paths(root, item, digest, index)
    winner = item["winner"]
    originals = [(record, _record_path(root, record)) for record in item["files"]]
    source = _record_path(root, winner)
    target_present = _present(target)
    case_alias = next((path for _, path in originals
                       if path.parent == target.parent and path.name != target.name
                       and path.name.casefold() == target.name.casefold()
                       and not target_present and _present(path)
                       and target.exists() and os.path.samefile(path, target)), None)
    if publishing.is_symlink() or displaced.is_symlink():
        raise ValueError("An operation-owned path is a symbolic link")
    held_original = next((record for record, path in originals
                          if str(path) in (str(target), str(case_alias))), None)
    if displaced.exists() and held_original is None:
        held_original = next((record for record, path in originals if
                              path.parent == target.parent and path.name.casefold() == target.name.casefold()
                              and _matches(displaced, record)), None)
    if displaced.exists() and (held_original is None or not _matches(displaced, held_original)):
        raise ValueError("The displaced original differs from the approved plan")
    already_published = target_present and _matches(target, winner)
    for record, path in originals:
        if _present(path):
            if (str(path) != str(target) or not already_published) and not _matches(path, record):
                raise ValueError(f"'{path.name}' changed after preview")
        elif not already_published and (record != held_original or not _matches(displaced, record)):
            raise ValueError(f"'{path.name}' disappeared after preview")
    if already_published:
        return
    if target_present and held_original is None:
        raise ValueError("The canonical filename now has an unreviewed occupant")

    source = source if _present(source) else displaced
    if not _matches(source, winner):
        raise ValueError("The approved winner is no longer available")
    target.parent.mkdir(parents=True, exist_ok=True)
    if publishing.exists() and not _matches(publishing, winner):
        # An interrupted copy owns this exact plan-specific intermediate.
        publishing.unlink()
    if not publishing.exists():
        with source.open("rb") as incoming, publishing.open("xb") as outgoing:
            shutil.copyfileobj(incoming, outgoing)
            outgoing.flush()
            os.fsync(outgoing.fileno())
        os.utime(publishing, ns=(source.stat().st_atime_ns, winner["mtime_ns"]))
    if not _matches(publishing, winner):
        raise ValueError("Staging did not preserve the file and its original timestamp")
    if target_present or case_alias is not None:
        if displaced.exists():
            raise ValueError("The plan's displaced-file location is occupied")
        os.replace(case_alias if case_alias is not None else target, displaced)
    if target.exists():
        raise ValueError("The canonical filename now has an unreviewed occupant")
    os.replace(publishing, target)
    if not _matches(target, winner):
        raise ValueError("Canonical artwork failed readback")


def _verify_target_paths(storage, plan, database, digest, receipt=None):
    if plan.get("version") != VERSION or plan.get("webgui_root") != str(storage.root):
        raise ValueError("The reviewed plan does not match WebGUI's configured Storage Root")
    corrections = plan["corrections"]
    sqlite = plan["sqlite_references"]
    if receipt is not None and sqlite and (
        receipt.get("version") != VERSION or receipt.get("plan_sha256") != digest
        or receipt.get("references_verified") != len(sqlite)
    ):
        raise ValueError("A successful Windows receipt for this exact reviewed plan is required")
    for item in corrections:
        _validate_correction(item)
    destinations = [_target_path(storage.root, item) for item in corrections]
    originals = [_record_path(storage.root, record) for item in corrections for record in item["files"]]
    if len(set(destinations)) != len(destinations) or len(set(originals)) != len(originals):
        raise ValueError("The reviewed plan contains overlapping corrections")
    postgres = plan["postgres_references"]
    derived, blockers = _changes([item["old"] for item in postgres], corrections, storage.root, Path)
    if derived != postgres or blockers:
        raise ValueError("The PostgreSQL references do not match the reviewed filenames")
    for index, item in enumerate(corrections):
        _stage(storage.root, item, digest, index)


    if postgres:
        if database is None:
            raise ValueError("PostgreSQL is needed for the reviewed references. Staged files are pending.")
        with closing(database.connect()) as db, db:
            for change in postgres:
                old, new = change["old"], change["new"]
                live = db.execute(f"SELECT {ALBUM_FIELDS} FROM albums WHERE album_key=? FOR UPDATE",
                                  (old["key"],)).fetchone()
                if live == new:
                    continue
                if live != old:
                    raise ValueError("A reviewed PostgreSQL reference changed. Files remain pending.")
                db.execute("UPDATE albums SET cover_path=?,cover_name=?,cover_names_json=? WHERE album_key=?",
                           (new["path"], new["name"], new["names"], new["key"]))
        with closing(database.connect()) as db, db:
            for change in postgres:
                new = change["new"]
                if db.execute(f"SELECT {ALBUM_FIELDS} FROM albums WHERE album_key=?",
                              (new["key"],)).fetchone() != new:
                    raise ValueError("PostgreSQL reference readback failed. Files remain pending.")


def apply(storage, plan_bytes, database, *, finish=False, windows_receipt=None):
    plan = json.loads(plan_bytes)
    digest = sha256(plan_bytes).hexdigest()
    if finish and plan["sqlite_references"] and windows_receipt is None:
        raise ValueError("Run the native Windows reference update and supply its receipt")
    _verify_target_paths(storage, plan, database, digest, windows_receipt)
    removed = 0
    if finish:
        for index, item in enumerate(plan["corrections"]):
            target, displaced, publishing = _paths(storage.root, item, digest, index)
            if not _matches(target, item["winner"]):
                raise ValueError("Canonical artwork changed before redundant-file cleanup")
            for record in item["files"]:
                redundant = _record_path(storage.root, record)
                if str(redundant) == str(target) or not _present(redundant):
                    continue
                if not _matches(redundant, record):
                    raise ValueError("A redundant file changed before cleanup")
                redundant.unlink()
                removed += 1
            if displaced.exists():
                if not any(_matches(displaced, record) for record in item["files"]):
                    raise ValueError("The displaced file changed before cleanup")
                displaced.unlink()
                removed += 1
            if publishing.exists() and _matches(publishing, item["winner"]):
                publishing.unlink()
    return {
        "plan_sha256": digest, "staged_canonical_files": len(plan["corrections"]),
        "redundant_files_removed": removed, "postgres_references_verified": len(plan["postgres_references"]),
        "sqlite_references_verified": len(plan["sqlite_references"]) if finish else 0,
        "unresolved": len(plan["unresolved"]), "state": "complete" if finish else "pending_cleanup",
    }


def main(arguments):
    parser = argparse.ArgumentParser(prog="python -m webgui storage-names")
    steps = parser.add_subparsers(dest="step", required=True)
    check = steps.add_parser("preview")
    check.add_argument("--windows-report", required=True, type=Path)
    for name in ("apply", "resume"):
        step = steps.add_parser(name)
        step.add_argument("--plan", required=True, type=Path)
        step.add_argument("--writers-stopped", action="store_true", required=True)
        if name == "resume":
            step.add_argument("--windows-receipt", type=Path)
    args = parser.parse_args(arguments)
    try:
        storage = installation_storage()
        with storage.config_file.open("rb") as handle:
            config = tomllib.load(handle)
        configured_storage(storage.config_file, config)
        database = _database_for_config(config)
        if args.step == "preview":
            result = preview(storage, _object(args.windows_report), database)
        else:
            receipt = _object(args.windows_receipt) if getattr(args, "windows_receipt", None) else None
            result = apply(storage, args.plan.read_bytes(), database, finish=args.step == "resume",
                           windows_receipt=receipt)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError) as error:
        print(f"Storage maintenance pending: {error}", file=sys.stderr)
        return 2
    except Exception as error:
        # Do not emit a connection string or provider credentials.
        print(f"Storage maintenance pending ({type(error).__name__}). Check the configured database and keep the staged files.",
              file=sys.stderr)
        return 2
    return 0
