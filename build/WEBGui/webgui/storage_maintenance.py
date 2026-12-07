"""Explicit, resumable reconciliation of verified shared Artist Art names."""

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
FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
ALBUM_FIELDS = "album_key AS key,cover_path AS path,cover_name AS name,cover_names_json AS names"
VERSION = 1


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
                "strpos(lower(replace(cover_path,chr(92),'/')), '/_shared/art/artist_art/') > 0"
            )
        ]
        # These payloads can hold pinned assets or opaque application state.
        # Leave a file alone if a live record refers to it through these fields.
        opaque = [
            row["body"] for row in db.execute(
                "SELECT payload_json AS body FROM cache_entries "
                "WHERE strpos(lower(payload_json), 'artist_art') > 0 "
                "UNION ALL SELECT CAST(payload AS text) AS body FROM web_jobs"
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


def _artist_directory(storage):
    directory = storage.path("artist_art")
    if directory.resolve() != directory:
        raise ValueError("Managed Artist Art must use the approved directory without an alias")
    return directory


def _changes(rows, corrections, directory, path_type):
    renames = {
        file["name"]: item["destination"]
        for item in corrections for file in item["files"]
        if file["name"] != item["destination"]
    }
    destinations = {item["destination"] for item in corrections}
    changes, blockers = [], []
    for old in rows:
        path = path_type(old["path"])
        if path.name not in renames:
            # Case-insensitive lookup with ambiguous spelling needs review.
            if path.name not in destinations and any(
                path.name.casefold() == candidate.casefold() for candidate in renames
            ):
                blockers.append(path.name)
            continue
        if not path.is_absolute() or ".." in path.parts or path.parent != directory:
            blockers.append(path.name)
            continue
        survivor = renames[path.name]
        names = json.loads(old["names"])
        if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
            blockers.append(path.name)
            continue
        updated = [survivor if name == path.name else name for name in names]
        new = {
            **old, "path": old["path"][:-len(path.name)] + survivor,
            "name": survivor if old["name"] == path.name else old["name"],
            "names": json.dumps(updated, ensure_ascii=False, separators=(",", ":")) if names != updated else old["names"],
        }
        changes.append({"old": old, "new": new})
    return changes, blockers


def preview(storage, windows, database):
    from webgui.storage import artist_art_name_key

    if windows.get("version") != VERSION or not windows.get("windows_root"):
        raise ValueError("Supply a successful native Windows inventory")
    directory = _artist_directory(storage)
    postgres_names, postgres_rows, opaque = _postgres_inventory(database)
    windows_directory = PureWindowsPath(windows["windows_root"]) / PurePosixPath(PATHS["artist_art"])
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
    if directory.is_dir():
        for path in sorted(directory.iterdir(), key=lambda item: item.name):
            match = MANAGED_ART.fullmatch(path.name)
            if not match or path.is_symlink() or not path.is_file():
                unresolved.append({"path": path.name, "reason": "Unrecognized, retained or unsafe Artist Art entry"})
                continue
            role, identity, extension = [item.lower() for item in match.groups()]
            extension = "jpg" if extension == "jpeg" else extension
            if identity.startswith("name-"):
                choices = keys[identity]
                if len(choices) != 1 or any(len(mbids_by_key[key]) > 1 for key in choices):
                    unresolved.append({"path": path.name, "reason": "No unique catalog-backed Artist name identity"})
                    continue
                identity = next(iter(choices))
            destination = f"{role}-{identity}.{extension}"
            by_target[destination].append(path)

    corrections = []
    for destination, files in sorted(by_target.items()):
        if len(files) == 1 and files[0].name == destination:
            continue
        try:
            ordered = sorted((_evidence(file) for file in files), key=lambda item: (
                -item["mtime_ns"], item["name"] != destination, item["name"],
            ))
            if not all(item["mtime_ns"] > 0 for item in ordered):
                raise ValueError("A source has no usable original modification timestamp")
            if len({item["sha256"] for item in ordered if item["mtime_ns"] == ordered[0]["mtime_ns"]}) > 1:
                raise ValueError("Different source bytes have the same newest timestamp")
            if len({_variant(file, destination.rsplit(".", 1)[1]) for file in files}) != 1:
                raise ValueError("The source files have conflicting dimensions, orientation or transparency")
            if any(item["name"].casefold() in str(body).casefold()
                   for item in ordered for body in opaque) or any(
                item["name"] in windows["opaque_references"] for item in ordered
            ):
                raise ValueError("An opaque or pinned database reference requires owner review")
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            unresolved.append({"files": [file.name for file in files], "reason": str(error)})
            continue
        corrections.append({"destination": destination, "winner": ordered[0], "files": ordered})

    sqlite, sqlite_blockers = _changes(windows["sqlite_references"], corrections, windows_directory, PureWindowsPath)
    postgres, postgres_blockers = _changes(postgres_rows, corrections, directory, Path)
    if blockers := {*sqlite_blockers, *postgres_blockers}:
        blocked = {item["destination"] for item in corrections
                   if any(file["name"].casefold() in {name.casefold() for name in blockers} for file in item["files"])}
        unresolved.extend({"path": name, "reason": "Database reference cannot be rewritten within its native root"}
                          for name in sorted(blockers))
        corrections = [item for item in corrections if item["destination"] not in blocked]
        sqlite, _ = _changes(windows["sqlite_references"], corrections, windows_directory, PureWindowsPath)
        postgres, _ = _changes(postgres_rows, corrections, directory, Path)

    # Record the layout without traversing unrelated credentials, archives,
    # database storage, recovery files or the queue payload directories.
    layout = sorted(PATHS.values())
    for purpose in (
        "active_thumbs", "inactive_thumbs", "default_artist_portraits", "navidrome_artist_portraits",
        "default_artist_overview", "navidrome_artist_overview",
    ):
        folder = storage.path(purpose)
        if folder.is_dir():
            for path in sorted(folder.iterdir()):
                if not path.name.casefold().startswith(("circle-v2-", "web-v1-", "source-v1-")):
                    continue
                item = {"path": str(path.relative_to(storage.root)),
                        "reason": "Legacy thumbnail has no proven equivalent unmasked rendition"}
                try:
                    if not path.is_file() or path.is_symlink():
                        raise ValueError("Unsafe legacy thumbnail")
                    item.update(_evidence(path))
                    with Image.open(path) as image:
                        item.update(format=image.format, width=image.width, height=image.height, mode=image.mode)
                        if image.width * image.height > 64 * 1024 * 1024:
                            raise ValueError("Legacy thumbnail exceeds the pixel limit")
                        alpha = image.convert("RGBA").getchannel("A")
                        item["alpha_sha256"] = sha256(alpha.tobytes()).hexdigest()
                except (OSError, ValueError, Image.DecompressionBombError) as error:
                    item["reason"] = str(error)
                unresolved.append(item)
    return {
        "version": VERSION, "windows_root": windows["windows_root"], "webgui_root": str(storage.root),
        "layout": layout, "corrections": corrections,
        "sqlite_references": sqlite, "postgres_references": postgres, "unresolved": unresolved,
    }


def _matches(path, record):
    if path.is_symlink() or not path.is_file():
        return False
    observed = _evidence(path)
    return all(observed[key] == record[key] for key in ("size", "sha256", "mtime_ns"))


def _names(item):
    for name in (item["destination"], *(record["name"] for record in item["files"])):
        if not MANAGED_ART.fullmatch(name):
            raise ValueError("The plan contains an unsupported filename")
    if item["destination"] != item["destination"].lower() or item["winner"] not in item["files"]:
        raise ValueError("The plan contains an invalid canonical filename or winner")


def _paths(directory, item, digest, index):
    prefix = f".splined-names-{digest[:24]}-{index}"
    return (directory / item["destination"], directory / f"{prefix}.displaced",
            directory / f"{prefix}.publishing")


def _stage(directory, item, digest, index):
    _names(item)
    target, displaced, publishing = _paths(directory, item, digest, index)
    entries = {entry.name for entry in directory.iterdir()}
    winner = item["winner"]
    originals = {record["name"]: record for record in item["files"]}
    # Capture exact directory spellings before accessing a filesystem that
    # aliases names differing only by case.
    case_alias = next((name for name in originals if name != target.name
                       and name in entries and name.casefold() == target.name.casefold()
                       and target.name not in entries and target.exists()
                       and os.path.samefile(directory / name, target)), None)
    held_original = originals.get(target.name) or originals.get(case_alias)
    if held_original is None and displaced.exists():
        held_original = next((record for record in item["files"] if _matches(displaced, record)), None)
    if displaced.exists() and (held_original is None or not _matches(displaced, held_original)):
        raise ValueError("The displaced original differs from the approved plan")
    already_published = target.name in entries and _matches(target, winner)
    for name, record in originals.items():
        if name in entries:
            if (name != target.name or not already_published) and not _matches(directory / name, record):
                raise ValueError(f"'{name}' changed after preview")
        elif not already_published and not _matches(displaced, record):
            raise ValueError(f"'{name}' disappeared after preview")
    if already_published:
        return
    if target.name in entries and target.name not in originals:
        raise ValueError("The canonical filename now has an unreviewed occupant")

    source = directory / winner["name"] if winner["name"] in entries else displaced
    if publishing.is_symlink() or displaced.is_symlink():
        raise ValueError("An operation-owned path is a symbolic link")
    if not _matches(source, winner):
        raise ValueError("The approved winner is no longer available")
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
    if target.name in entries or case_alias is not None:
        if displaced.exists():
            raise ValueError("The plan's displaced-file location is occupied")
        os.replace(directory / (case_alias or target.name), displaced)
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
    directory = _artist_directory(storage)
    for index, item in enumerate(corrections):
        _stage(directory, item, digest, index)

    postgres = plan["postgres_references"]
    if postgres:
        if database is None:
            raise ValueError("PostgreSQL is needed for the reviewed references. Staged files are pending.")
        with closing(database.connect()) as db, db:
            for change in postgres:
                old, new = change["old"], change["new"]
                if (new["key"] != old["key"] or Path(old["path"]).parent != directory
                        or Path(new["path"]).parent != directory
                        or not any(Path(new["path"]).name == item["destination"] for item in corrections)):
                    raise ValueError("The plan contains a reference outside the approved artwork directory")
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
    return directory


def apply(storage, plan_bytes, database, *, finish=False, windows_receipt=None):
    plan = json.loads(plan_bytes)
    digest = sha256(plan_bytes).hexdigest()
    if finish and plan["sqlite_references"] and windows_receipt is None:
        raise ValueError("Run the native Windows reference update and supply its receipt")
    directory = _verify_target_paths(storage, plan, database, digest, windows_receipt)
    removed = 0
    if finish:
        for index, item in enumerate(plan["corrections"]):
            target, displaced, publishing = _paths(directory, item, digest, index)
            if not _matches(target, item["winner"]):
                raise ValueError("Canonical artwork changed before redundant-file cleanup")
            entries = {entry.name for entry in directory.iterdir()}
            for record in item["files"]:
                if record["name"] == target.name or record["name"] not in entries:
                    continue
                redundant = directory / record["name"]
                if os.path.samefile(redundant, target):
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
