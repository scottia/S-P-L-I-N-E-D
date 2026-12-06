"""Review and apply selective storage migration without activating either client."""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager, ExitStack
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import tomllib

import tomlkit

from webgui.storage import LEGACY_PATH_KEYS, PATHS, Storage


VERSION = 1
PENDING = ".storage-v2-migration-in-progress"
CONFIG_PURPOSES = {"windows_config", "webgui_config"}
CREDENTIAL_PURPOSES = {"windows_credentials", "webgui_credentials"}
FRESH = set(PATHS) - {
    "cache", "temporary", "postgres", "sqlite", "pgdata", "catalog", "queue_sqlite",
    "queue_database", "queue_postgres", "staged_artwork", "artist_art",
    "album_outbox", "comp_outbox", "embedded_originals", "comp_repair", "samples",
    *CONFIG_PURPOSES, *CREDENTIAL_PURPOSES,
    *(name for name in PATHS if "logs" in name or "run" in name
      or "history" in name or "backup" in name or "snapshots" in name
      or "diagnostics" in name or "upgrades" in name),
}
NAMED = {
    "album_outbox": "album-write-coordination-outbox.json",
    "comp_outbox": "comp-track-write-coordination-outbox.json",
    "catalog": "splined.db",
    "queue_database": "embed-queue.sqlite",
}
OPTIONAL_RETAIN = {
    "samples", "artist_art", "windows_config_backups", "webgui_config_backups",
    "postgres_backups", "sqlite_backups", "sqlite_diagnostics", "sqlite_snapshots", "sqlite_schema_upgrades",
    "sqlite_run", "sqlite_history", "postgres_run", "postgres_history", "comp_repair",
}
CREDENTIALS = {
    "amazon.json", "applemusic.json", "deezer.json", "discogs.json", "fanarttv.json",
    "lastfm.json", "musicbrainz.json", "navidrome.json", "theaudiodb.json",
    "album-coordination.json", "media-state-classification.json", "comp-report-policy.json",
}
IMAGE_NAME = re.compile(r"[0-9a-f]{64}\.image")
MARKER = ".splined-conversion.json"


class MigrationError(ValueError):
    pass


def canonical_json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def plain_path(value):
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise MigrationError(f"Expected an absolute path without symbolic links: {path}")
    for candidate in (path, *path.parents):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise MigrationError(f"Migration path crosses a reparse point: {candidate}")
    return path


def file_state(path):
    path = plain_path(path)
    before = path.stat()
    if not stat.S_ISREG(before.st_mode):
        raise MigrationError(f"Expected a regular source file: {path}")
    digest = checksum(path)
    after = path.stat()
    identity = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
    if identity != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise MigrationError(f"Source changed during review: {path}")
    return {"bytes": before.st_size, "sha256": digest, "identity": list(identity)}


def sqlite_sidecars(path):
    return {
        suffix: file_state(side)
        for suffix in ("-wal", "-journal")
        if (side := path.with_name(path.name + suffix)).exists()
    }


def sqlite_connection(path, *, immutable):
    query = "?mode=ro" + ("&immutable=1" if immutable else "")
    uri = path.as_uri()
    if path.drive.startswith("\\\\"):
        # Put the UNC prefix in the path. SQLite normally rejects remote URI authorities.
        uri = "file:////" + uri.removeprefix("file://")
    return sqlite3.connect(uri + query, uri=True, timeout=10)


def quote_sqlite(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def sqlite_evidence(connection, purpose):
    def scalar(sql):
        return connection.execute(sql).fetchone()[0]

    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise MigrationError(f"SQLite integrity check failed for {purpose}")
    schema = connection.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_schema "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"
    ).fetchall()
    tables = {row[1] for row in schema if row[0] == "table"}
    required = {"embed_jobs"} if purpose == "queue_database" else {"artists", "albums", "tracks"}
    if not required.issubset(tables):
        raise MigrationError(f"SQLite schema is incompatible for {purpose}")
    result = {}
    for name in sorted(tables):
        statement = "SELECT * FROM " + quote_sqlite(name)
        columns = len(connection.execute(statement + " LIMIT 0").description)
        rows = connection.execute(statement + " ORDER BY " + ",".join(map(str, range(1, columns + 1))))
        digest = hashlib.sha256()
        count = 0
        for row in rows:
            encoded = [{"blob_sha256": hashlib.sha256(item).hexdigest()} if isinstance(item, bytes)
                       else item for item in row]
            digest.update(canonical_json(encoded) + b"\n")
            count += 1
        result[name] = {"rows": count, "sha256": digest.hexdigest()}
    return {
        "application_id": scalar("PRAGMA application_id"),
        "user_version": scalar("PRAGMA user_version"),
        "schema_sha256": hashlib.sha256(canonical_json(schema)).hexdigest(),
        "tables": result,
    }


def read_config(path):
    try:
        cfg = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (UnicodeError, tomllib.TOMLDecodeError) as error:
        raise MigrationError(f"Invalid Config v5 TOML in {path}") from None
    if cfg.get("config_version") != 5:
        raise MigrationError(f"Expected Config v5 in {path}")
    return cfg


def normalized_config(path, root, client, media_base):
    cfg = read_config(path)
    scan = cfg.setdefault("scan", {})
    for table, fields in LEGACY_PATH_KEYS.items():
        for field in fields:
            if isinstance(cfg.get(table), dict):
                cfg[table].pop(field, None)
    cfg.pop("configuration_path", None)
    cfg["storage_root"] = root
    if client == "windows":
        # Resolve legacy relative paths against the former executable/state root.
        # Absolute paths and canonical database identities are kept unchanged.
        for table, fields in {
            "library": ("music_library", "various_artist_path", "soundtracks_path", "curated_compilations_path"),
            "scan": ("scan_library_dir",),
        }.items():
            for field in fields:
                value = cfg.get(table, {}).get(field)
                if value and not Path(value).is_absolute():
                    cfg[table][field] = str(Path(media_base) / value)
    else:
        # Existing container-relative paths resolve against the old config mount.
        from pathlib import PurePosixPath
        for name, table in (("library", cfg.get("library", {})), ("scan", scan)):
            paths = ("scan_library_dir",) if name == "scan" else (
                "music_library", "various_artist_path", "soundtracks_path", "curated_compilations_path"
            )
            for field in paths:
                value = table.get(field)
                if value and not PurePosixPath(value).is_absolute():
                    table[field] = str(PurePosixPath(media_base) / value)
        if "database" in cfg:
            # Connection secrets and deployment authority are provided separately
            # through the destination's PostgreSQL configuration.
            cfg["database"].pop("url", None)
    return tomlkit.dumps(cfg).encode("utf-8")


def normalized_ui(path):
    cfg = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    for field in ("backup_directory", "settings_backup_directory", "database_backup_directory",
                  "diagnostics_backup_directory", "snapshot_backup_directory"):
        cfg.pop(field, None)
    for field in ("restore_path", "settings_restore_path", "database_restore_path",
                  "diagnostics_restore_path", "snapshot_restore_path"):
        # A last-selected restore filename in the old storage tree is not a
        # portable preference and must not point the new client at its source.
        previous = cfg.get(field)
        if previous and "_common" in re.split(r"[/\\]", previous.casefold()):
            cfg.pop(field)
    return tomlkit.dumps(cfg).encode("utf-8")


def outbox_count(path):
    events = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(events, list) or any(
        not isinstance(event, dict) or not isinstance(event.get("event_id"), str)
        or not event["event_id"] for event in events
    ) or len({event["event_id"] for event in events}) != len(events):
        raise MigrationError(f"Unrecognized coordination outbox format: {path}")
    return len(events)


def resolve_legacy(value, base):
    path = Path(value)
    return plain_path(path if path.is_absolute() else (base / path).absolute())


def container_host_path(value, web):
    from pathlib import PurePosixPath
    remote = PurePosixPath(value)
    if not remote.is_absolute():
        remote = PurePosixPath(web.get("legacy_config_dir", "/config")) / remote
    if ".." in remote.parts:
        raise MigrationError("Unresolved parent traversal in WebGUI legacy volume mapping")
    for mount, host in sorted(web["mounts"].items(), key=lambda item: -len(item[0])):
        mount = PurePosixPath(mount)
        if remote.is_relative_to(mount):
            return plain_path(Path(host).joinpath(*remote.relative_to(mount).parts))
    raise MigrationError(f"No reviewed Compose host mount covers {remote}")


def config_bytes(entry):
    path = Path(entry["source"])
    if entry["kind"] == "config":
        return normalized_config(path, entry["runtime_root"], entry["client"], entry["media_base"])
    if entry["kind"] == "ui":
        return normalized_ui(path)
    return None


def expected_destination(storage, entry):
    purpose, name = entry["purpose"], entry.get("name")
    target = storage.path(purpose)
    if purpose in NAMED:
        if name is not None:
            raise MigrationError(f"Unexpected path suffix for {purpose}")
        return target
    if purpose in CONFIG_PURPOSES:
        permitted = {"config.toml", "ui.toml"} if purpose == "windows_config" else {"config.toml"}
        if name not in permitted:
            raise MigrationError("Unapproved configuration filename")
    elif purpose in CREDENTIAL_PURPOSES:
        if name not in CREDENTIALS:
            raise MigrationError("Unrecognized credential or active policy filename")
    elif purpose in OPTIONAL_RETAIN | {"embedded_originals", "staged_artwork"}:
        if not name:
            raise MigrationError("A retained file must name its destination")
        if purpose not in {"samples", "artist_art"} and "/" in name:
            raise MigrationError("Only Artist artwork and sample collections support nested filenames")
        if purpose == "staged_artwork" and not re.fullmatch(r"[0-9a-f]{32}\.(?:jpg|jpeg|png)", name):
            raise MigrationError("Invalid queue artwork name")
        if purpose == "embedded_originals" and not IMAGE_NAME.fullmatch(name.removesuffix(MARKER)):
            raise MigrationError("Invalid recovery filename")
        if purpose == "comp_repair" and not re.fullmatch(r"[0-9a-f]{20}\.original-image", name):
            raise MigrationError("Invalid COMP repair recovery filename")
    else:
        raise MigrationError(f"Unapproved copy purpose: {purpose}")
    return storage.reference(PATHS[purpose] + "/" + name)


def file_entry(storage, source, purpose, client, *, kind="file", name=None, **fields):
    source = plain_path(source)
    entry = {
        "disposition": "COPY", "reason": "Explicitly mapped retained storage",
        "source": str(source), "purpose": purpose, "client": client, "kind": kind,
        "name": name, "source_file": file_state(source), **fields,
    }
    destination = expected_destination(storage, entry)
    entry["destination"] = str(destination)
    entry["writers"] = "Close both clients and allow applicable workers and database writers to quiesce"
    if kind == "sqlite":
        entry["engine_group"] = True
        entry["sidecars"] = sqlite_sidecars(source)
        if any(item["bytes"] for item in entry["sidecars"].values()):
            entry["limitation"] = "Committed journal content is validated during apply in an isolated workspace"
        else:
            with closing(sqlite_connection(source, immutable=True)) as connection:
                entry["database"] = sqlite_evidence(connection, purpose)
    elif kind in {"snapshot", "sqlite-backup"}:
        if any(item["bytes"] for item in sqlite_sidecars(source).values()):
            raise MigrationError(f"Published reconciliation snapshot has an active journal: {source}")
        with closing(sqlite_connection(source, immutable=True)) as connection:
            entry["database"] = sqlite_evidence(connection, purpose)
        entry["engine_group"] = True
        entry["reason"] = (
            "Validated immutable SQLite reconciliation snapshot with original provenance"
            if kind == "snapshot" else "Validated immutable SQLite restore backup"
        )
    elif purpose in {"album_outbox", "comp_outbox"}:
        entry["record_count"] = outbox_count(source)
    elif purpose in CREDENTIAL_PURPOSES:
        try:
            if not isinstance(json.loads(source.read_text(encoding="utf-8-sig")), dict):
                raise ValueError("Expected a JSON object")
        except (UnicodeError, ValueError):
            raise MigrationError(f"Unrecognized credential or policy JSON: {source}") from None
    produced = config_bytes(entry)
    if produced is not None:
        entry["destination_sha256"] = hashlib.sha256(produced).hexdigest()
    elif kind != "sqlite":
        entry["destination_sha256"] = entry["source_file"]["sha256"]
    entry["destination_state"] = destination_state(entry, destination)
    return entry


def destination_state(entry, destination):
    if not destination.exists():
        return "absent"
    if not destination.is_file():
        return "conflict"
    if entry["kind"] == "sqlite":
        if sqlite_sidecars(destination):
            return "conflict"
        if "database" not in entry:
            return "verify-on-apply"
        with closing(sqlite_connection(destination, immutable=True)) as connection:
            return "identical" if entry["database"] == sqlite_evidence(connection, entry["purpose"]) else "conflict"
    return "identical" if entry["destination_sha256"] == checksum(destination) else "conflict"


def unresolved(entries, path, purpose, reason):
    entries.append({"disposition": "EXCLUDE", "source": str(path), "purpose": purpose,
                    "client": "webgui", "reason": reason, "requires_owner": True})


def recovery_entries(storage, legacy_root, entries):
    if not legacy_root.is_dir():
        return
    known = set()
    for image in sorted(legacy_root.iterdir()):
        if not IMAGE_NAME.fullmatch(image.name):
            continue
        marker = image.with_name(image.name + MARKER)
        known.update((image, marker))
        try:
            plain_path(marker)
            state = json.loads(marker.read_text(encoding="utf-8"))
            if (state.get("application"), state.get("kind"), state.get("path")) != (
                "SPLINED", "conversion-backup", image.name
            ):
                raise ValueError("Unrecognized marker")
        except (OSError, ValueError, AttributeError):
            unresolved(entries, image, "embedded_originals", "Recovery image has missing or ambiguous metadata")
            continue
        if state["status"] == "committed":
            entries.append({"disposition": "EXCLUDE", "source": str(image), "purpose": "embedded_originals",
                            "client": "webgui", "reason": "Committed intermediate", "dependencies": [str(marker)]})
            continue
        if state["status"] != "recovery-required":
            unresolved(entries, image, "embedded_originals", "Unrecognized recovery status")
            continue
        for source, dependency in ((image, marker), (marker, image)):
            entries.append(file_entry(storage, source, "embedded_originals", "webgui",
                                      name=source.name, dependencies=[str(dependency)]))
    for path in sorted(set(legacy_root.iterdir()) - known):
        unresolved(entries, path, "embedded_originals", "Unmatched marker or unknown recovery artifact")


def copy_release(pg_plan, storage, staged_root, entries):
    from webgui.storage_postgres_migration import review
    pg, required_artwork = review(pg_plan)
    pg["logical_destination"] = str(storage.path("pgdata"))
    entries.append(pg)
    for name, evidence in sorted(required_artwork.items()):
        source = staged_root / name
        entry = file_entry(storage, source, "staged_artwork", "webgui", name=name,
                           dependencies=evidence["jobs"])
        if entry["source_file"]["sha256"] != evidence["sha256"]:
            raise MigrationError(f"Artwork digest disagrees with retained WebGUI jobs: {source}")
        entries.append(entry)


def compose_mounts(settings):
    if not settings.get("compose_config"):
        return settings
    compose = json.loads(plain_path(settings["compose_config"]).read_text(encoding="utf-8"))
    service = compose["services"][settings["compose_service"]]
    mounts = dict(settings.get("mounts", {}))
    for volume in service.get("volumes", []):
        if volume.get("type") != "bind":
            continue
        target = volume["target"]
        if target in mounts:
            continue
        source = Path(volume["source"])
        if source.is_absolute():
            mounts[target] = str(source)
    return {**settings, "mounts": mounts}


def destination_conflicts(storage, entries, owned_stages=()):
    if not storage.root.exists():
        return []
    declared_files = {
        Path(row["destination"]) for row in entries if row["disposition"] == "COPY"
        and row["kind"] != "postgres"
    }
    dirs = {storage.root}
    for value in PATHS.values():
        path = storage.reference(value)
        dirs.update(path.parents)
        if path.name not in NAMED.values():
            dirs.add(path)
    for path in declared_files:
        dirs.update(path.parents)
    conflicts = []
    for root, children, files in os.walk(storage.root, followlinks=False):
        parent = Path(root)
        for name in list(children):
            path = parent / name
            attrs = getattr(path.lstat(), "st_file_attributes", 0)
            if path not in dirs or path.is_symlink() or attrs & 0x400:
                conflicts.append(str(path))
                children.remove(name)
            elif path == storage.path("pgdata"):
                if not any(entry.get("engine_group") and entry["kind"] == "postgres" for entry in entries
                           if entry["disposition"] == "COPY"):
                    conflicts.append(str(path))
                children.remove(name)
        for name in files:
            path = parent / name
            if path in declared_files or path in owned_stages:
                continue
            if name == PENDING and parent in (storage.path("windows_config"), storage.path("webgui_config")):
                continue
            conflicts.append(str(path))
    return sorted(conflicts)


def inventory(plan):
    source_root = plain_path(plan["source_root"])
    storage = Storage(plain_path(plan["destination_root"]))
    if storage.root.is_relative_to(source_root) or source_root.is_relative_to(storage.root):
        raise MigrationError("Source and destination storage trees must be disjoint")
    if not source_root.is_dir():
        raise MigrationError("Legacy storage root is unavailable")
    entries = []
    for client in ("windows", "webgui"):
        if client not in plan:
            continue
        settings = plan[client]
        if client == "webgui":
            settings = compose_mounts(settings)
        config = plain_path(settings["config"])
        raw = read_config(config)
        scan = raw.get("scan", {})
        config_dir = f"{client}_config"
        if client == "windows":
            base = plain_path(settings["legacy_state_root"])
            resolve = lambda value: resolve_legacy(value, base)
            runtime_root, media_base = str(storage.root), str(base)
            queue = settings.get("queue")
            if not queue and os.environ.get("LOCALAPPDATA"):
                queue = str(Path(os.environ["LOCALAPPDATA"]) / "SPLINED/embed-queue.sqlite")
            candidates = [
                (resolve(scan.get("cache_dir") or "_db") / "splined.db", "catalog", "sqlite", True),
                (Path(queue) if queue else None, "queue_database", "sqlite", bool(settings.get("queue"))),
                (config.with_name("ui.toml"), config_dir, "ui", False),
            ]
        else:
            resolve = lambda value: container_host_path(value, settings)
            runtime_root = settings.get("runtime_root", "/splined/v2_common")
            media_base = settings.get("legacy_config_dir", "/config")
            cache = resolve(scan.get("cache_dir") or "/_cache")
            candidates = [(cache / NAMED[purpose], purpose, "file", False)
                          for purpose in ("album_outbox", "comp_outbox")]
            recovery_entries(storage, cache / "embedded-backups", entries)
            repair = cache / "comp-repair-backups"
            if repair.is_dir():
                selected = {plain_path(row["source"]) for row in plan.get("retain", [])
                            if row["purpose"] == "comp_repair"}
                for file in sorted(repair.iterdir()):
                    if file not in selected:
                        unresolved(entries, file, "comp_repair", "Select valid retained COMP repair images explicitly")
            if "postgres" not in plan:
                raise MigrationError("WebGUI migration requires an explicit PostgreSQL migration target")
            copy_release(plan["postgres"], storage, cache / "staged-artwork", entries)
        entries.append(file_entry(storage, config, config_dir, client, kind="config", name="config.toml",
                                  runtime_root=runtime_root, media_base=media_base))
        for path, purpose, kind, required in candidates:
            if path is None or not path.exists():
                if required:
                    raise MigrationError(f"Required {purpose} is missing: {path}")
                entries.append({"disposition": "EXCLUDE", "source": str(path), "purpose": purpose,
                                "client": client, "reason": "No existing source file"})
                continue
            entries.append(file_entry(storage, path, purpose, client, kind=kind,
                                      name=path.name if purpose in CONFIG_PURPOSES else None))
        credentials = resolve(raw.get("credentials", {}).get("credential_dir") or
                              ("credentials" if client == "windows" else "/credentials"))
        for name in settings.get("credentials", []):
            entries.append(file_entry(storage, credentials / name, f"{client}_credentials", client, name=name))

    if not CONFIG_PURPOSES.intersection(entry["purpose"] for entry in entries):
        raise MigrationError("A client Config v5 is required")
    for selected in plan.get("retain", []):
        purpose = selected["purpose"]
        if purpose not in OPTIONAL_RETAIN:
            raise MigrationError(f"Purpose cannot be explicitly retained: {purpose}")
        source = Path(selected["source"])
        name = selected["name"]
        client = selected["client"]
        if purpose == "sqlite_snapshots" and Path(name).suffix.casefold() in {".sqlite", ".sqlite3", ".db"}:
            if name != source.name:
                raise MigrationError("Retain the reconciliation snapshot's published filename")
            provenance = source.with_name(source.name + ".snapshot.json")
            entry = file_entry(storage, source, purpose, client, kind="snapshot", name=name,
                               dependencies=[str(provenance)])
            marker = file_entry(storage, provenance, purpose, client, name=provenance.name,
                                dependencies=[str(source)])
            metadata = json.loads(provenance.read_text(encoding="utf-8"))
            if (
                metadata.get("format") != "SPLINED-WINDOWS-SQLITE-SNAPSHOT"
                or metadata.get("snapshot_filename") != name
                or metadata.get("size_bytes") != entry["source_file"]["bytes"]
                or metadata.get("sha256") != entry["destination_sha256"]
                or metadata.get("schema_version") != entry["database"]["user_version"]
            ):
                raise MigrationError(f"Snapshot provenance does not match its database: {source}")
            entries.extend((entry, marker))
        elif purpose == "sqlite_snapshots":
            raise MigrationError("Select the verified snapshot database; its provenance is retained with it")
        else:
            kind = "sqlite-backup" if purpose == "sqlite_backups" else "file"
            dependencies = {}
            if purpose == "comp_repair" and selected.get("diagnostic_log"):
                log = plain_path(selected["diagnostic_log"])
                if not re.search(r"\b" + re.escape(source.name) + r"\b", log.read_text(encoding="utf-8")):
                    raise MigrationError(f"COMP repair image has no evidence in the selected log: {source}")
                dependencies["dependencies"] = [str(log)]
            entries.append(file_entry(storage, source, purpose, client, kind=kind, name=name, **dependencies))
    owner_exclusions = {str(plain_path(row["source"])): row["reason"] for row in plan.get("exclude", [])}
    for entry in entries:
        if entry["disposition"] == "EXCLUDE" and owner_exclusions.get(entry["source"]):
            entry["requires_owner"] = False
            entry["owner_disposition"] = owner_exclusions.pop(entry["source"])
    destinations = [entry["destination"].casefold() for entry in entries if entry["disposition"] == "COPY"]
    if len(destinations) != len(set(destinations)):
        raise MigrationError("Multiple reviewed items target the same destination")
    examined = {entry["source"] for entry in entries}
    examined.update(item for entry in entries for item in entry.get("dependencies", []))
    def report_unreadable(error):
        unresolved(entries, error.filename, "inventory", "Read-only source inspection was unavailable")

    for root, dirs, files in os.walk(source_root, followlinks=False, onerror=report_unreadable):
        parent = Path(root)
        for name in sorted(dirs):
            item = parent / name
            metadata = item.lstat()
            reparse = item.is_symlink() or getattr(metadata, "st_file_attributes", 0) & 0x400
            engine = not reparse and (item / "PG_VERSION").is_file() and (item / "global/pg_control").is_file()
            if engine or reparse:
                dirs.remove(name)
            entries.append({"disposition": "EXCLUDE", "source": str(item), "client": "shared",
                            "purpose": "legacy_directory", "engine_group": engine,
                            "reason": "PostgreSQL engine-managed files use the logical migration"
                            if engine else "Directory containers are never copied"})
        for name in sorted(files):
            item = parent / name
            if str(item) not in examined:
                entries.append({"disposition": "EXCLUDE", "source": str(item), "client": "shared",
                                "purpose": "unmapped",
                                "reason": owner_exclusions.pop(str(item), "No approved file mapping")})
    for source, reason in sorted(owner_exclusions.items()):
        if source in examined:
            raise MigrationError(f"Exclusion contradicts a reviewed mapping: {source}")
        entries.append({"disposition": "EXCLUDE", "source": source, "client": "shared",
                        "purpose": "reviewed_exclusion", "reason": reason})
    for purpose in sorted(FRESH):
        entries.append({"disposition": "REINITIALIZE", "source": None, "client": "shared",
                        "purpose": purpose, "reason": "Initialize fresh on use",
                        "destination": str(storage.path(purpose))})
    for number, entry in enumerate(entries, start=1):
        entry["id"] = f"storage-{number:05d}"
    return {
        "version": VERSION, "source_root": str(source_root), "destination_root": str(storage.root),
        "entries": entries,
        "destination_conflicts": destination_conflicts(storage, entries),
    }


def check_source(entry):
    path = Path(entry["source"])
    if file_state(path) != entry["source_file"]:
        raise MigrationError(f"Reviewed source changed: {path}")
    if entry["kind"] == "sqlite" and sqlite_sidecars(path) != entry["sidecars"]:
        raise MigrationError(f"Reviewed source journal changed: {path}")
    if entry["kind"] in {"snapshot", "sqlite-backup"} and any(
        item["bytes"] for item in sqlite_sidecars(path).values()
    ):
        raise MigrationError(f"Reviewed SQLite recovery file gained an active journal: {path}")


def sqlite_copy(entry, stage):
    original = Path(entry["source"])
    with ExitStack() as stack:
        if any(item["bytes"] for item in entry["sidecars"].values()):
            # Let SQLite recover committed WAL content from private engine input;
            # SQLite can create and update its index only in this workspace.
            directory = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="splined-sqlite-input-")))
            source = directory / original.name
            shutil.copyfile(original, source)
            for suffix in entry["sidecars"]:
                shutil.copyfile(original.with_name(original.name + suffix), source.with_name(source.name + suffix))
            source_db = stack.enter_context(closing(sqlite3.connect(source, timeout=10)))
        else:
            source_db = stack.enter_context(closing(sqlite_connection(original, immutable=True)))
        source_db.execute("PRAGMA query_only=ON")
        baseline = sqlite_evidence(source_db, entry["purpose"])
        if "database" in entry and baseline != entry["database"]:
            raise MigrationError(f"SQLite evidence changed: {original}")
        target = stack.enter_context(closing(sqlite3.connect(stage, timeout=10)))
        source_db.backup(target)
        effective = target.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
        if effective.casefold() != "delete":
            raise MigrationError("Unable to publish a standalone SQLite destination image")
        if sqlite_evidence(target, entry["purpose"]) != baseline:
            raise MigrationError(f"SQLite destination evidence differs for {original}")
        return baseline


def publish_file(stage, destination):
    # Windows rename fails if the destination already exists. POSIX link
    # provides equivalent atomic no-replace publication.
    if os.name == "nt":
        stage.rename(destination)
    else:
        os.link(stage, destination)
        directory = os.open(destination.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def staging_path(destination, entry, reviewed_sha):
    return destination.with_name(f".splined-migration-{reviewed_sha[:16]}-{entry['id']}.tmp")


def apply_file(entry, destination, stage):
    if destination.exists() and destination_state(entry, destination) == "identical":
        return "identical", entry.get("database")
    destination.parent.mkdir(parents=True, exist_ok=True)
    plain_path(stage)
    os.close(os.open(stage, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    try:
        if entry["kind"] == "sqlite":
            evidence = sqlite_copy(entry, stage)
            if destination.exists():
                with closing(sqlite_connection(destination, immutable=True)) as db:
                    if not sqlite_sidecars(destination) and sqlite_evidence(db, entry["purpose"]) == evidence:
                        return "identical", evidence
                raise MigrationError(f"Existing destination differs: {destination}")
        else:
            evidence = entry.get("database")
            body = config_bytes(entry)
            if body is None:
                shutil.copyfile(entry["source"], stage)
            else:
                stage.write_bytes(body)
            if checksum(stage) != entry["destination_sha256"]:
                raise MigrationError(f"Staged destination failed verification: {destination}")
        check_source(entry)
        with stage.open("r+b") as handle:
            os.fsync(handle.fileno())
        publish_file(stage, destination)
        return "copied", evidence
    finally:
        stage.unlink(missing_ok=True)


@contextmanager
def hold_migration_marker(marker, digest):
    marker.parent.mkdir(parents=True, exist_ok=True)
    if marker.is_symlink():
        raise MigrationError("Unsafe migration marker")
    try:
        with marker.open("x", encoding="ascii") as output:
            output.write(digest)
            output.flush()
            os.fsync(output.fileno())
    except FileExistsError:
        pass
    with marker.open("r+b") as handle:
        if not hmac.compare_digest(handle.read(), digest.encode("ascii")):
            raise MigrationError("Another reviewed migration is pending for this destination")
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise MigrationError("Another migration process has the destination open") from None
        yield


def validate_dependencies(approved):
    retained_logs = {entry["source"] for entry in approved
                     if entry["purpose"] in {"postgres_run", "postgres_history"}}
    for entry in approved:
        if entry["purpose"] == "comp_repair" and not set(entry.get("dependencies", [])) <= retained_logs:
            raise MigrationError(f"Reviewed COMP repair diagnostic log is missing: {entry['source']}")
    recovery = {entry["source"]: entry for entry in approved if entry["purpose"] == "embedded_originals"}
    for source, entry in recovery.items():
        path = Path(source)
        partner = str(path.with_name(path.name.removesuffix(MARKER))) if source.endswith(MARKER) else source + MARKER
        if (partner not in recovery or entry.get("dependencies") != [partner]
                or recovery[partner]["name"] != Path(partner).name):
            raise MigrationError(f"Reviewed recovery pair is incomplete: {source}")
    snapshots = {entry["source"]: entry for entry in approved if entry["purpose"] == "sqlite_snapshots"}
    for entry in snapshots.values():
        dependencies = entry.get("dependencies", [])
        if len(dependencies) != 1 or dependencies[0] not in snapshots:
            raise MigrationError("Reviewed reconciliation snapshot provenance is missing")
        peer = snapshots[dependencies[0]]
        if peer.get("dependencies") != [entry["source"]] or {entry["kind"], peer["kind"]} != {"snapshot", "file"}:
            raise MigrationError("Reviewed reconciliation snapshot and provenance do not match")
    postgres = [entry for entry in approved if entry["kind"] == "postgres"]
    staged = {entry["name"]: entry for entry in approved if entry["purpose"] == "staged_artwork"}
    if len(postgres) > 1:
        raise MigrationError("A manifest can migrate one PostgreSQL authority")
    required = postgres[0]["artwork"] if postgres else {}
    if required.keys() != staged.keys():
        raise MigrationError("Reviewed PostgreSQL queue artwork allowlist is incomplete")
    for name, evidence in required.items():
        if staged[name]["source_file"]["sha256"] != evidence["sha256"] or staged[name]["dependencies"] != evidence["jobs"]:
            raise MigrationError(f"Reviewed PostgreSQL job dependency changed for {name}")


def apply(manifest, reviewed_sha, *, network_verified=False, target_system_id=None):
    storage = Storage(plain_path(manifest["destination_root"]))
    entries = manifest["entries"]
    if manifest["version"] != VERSION:
        raise MigrationError("Unsupported manifest version")
    entry_ids = [entry["id"] for entry in entries]
    if any(not re.fullmatch(r"storage-[0-9]{5,}", item) for item in entry_ids) or len(set(entry_ids)) != len(entry_ids):
        raise MigrationError("Manifest references are invalid or duplicated")
    approved = [entry for entry in entries if entry["disposition"] == "COPY"]
    validate_dependencies(approved)
    if any(entry.get("requires_owner") for entry in entries):
        raise MigrationError("The reviewed manifest contains unresolved owner dispositions")
    statuses = []
    markers = []
    postgres_entry = None
    for entry in approved:
        if entry["kind"] == "postgres":
            from webgui.storage_postgres_migration import bind_target, revalidate
            if entry["logical_destination"] != str(storage.path("pgdata")):
                raise MigrationError("PostgreSQL logical destination differs from the approved layout")
            postgres_entry = bind_target(entry, target_system_id)
            revalidate(postgres_entry)
            continue
        destination = expected_destination(storage, entry)
        if str(destination) != entry["destination"]:
            raise MigrationError("Manifest destination differs from the approved layout")
        check_source(entry)
        if destination_state(entry, destination) == "conflict":
            raise MigrationError(f"Existing destination differs: {destination}")
        if entry["purpose"] in {"queue_database", "catalog"} and network_path(destination) and not network_verified:
            raise MigrationError("Verify target network storage with disposable databases before applying")
        if entry["purpose"] in CONFIG_PURPOSES:
            markers.append(destination.parent / PENDING)
    matching_markers = markers and all(
        marker.is_file() and not marker.is_symlink()
        and marker.read_bytes() == reviewed_sha.encode("ascii")
        for marker in markers
    )
    owned_stages = {
        staging_path(expected_destination(storage, entry), entry, reviewed_sha)
        for entry in approved if entry["kind"] != "postgres"
    } if matching_markers else set()
    conflicts = destination_conflicts(storage, entries, owned_stages)
    if conflicts:
        raise MigrationError(f"Destination contains unmapped items: {conflicts}")
    try:
        with ExitStack() as marker_locks:
            for marker in sorted(set(markers)):
                marker_locks.enter_context(hold_migration_marker(marker, reviewed_sha))
            for entry in sorted(approved, key=lambda item: item["purpose"] in CONFIG_PURPOSES):
                if entry["kind"] == "postgres":
                    from webgui.storage_postgres_migration import apply_postgres
                    status, evidence = apply_postgres(postgres_entry)
                else:
                    destination = expected_destination(storage, entry)
                    stage = staging_path(destination, entry, reviewed_sha)
                    if stage in owned_stages and stage.exists():
                        plain_path(stage).unlink()
                    status, evidence = apply_file(entry, destination, stage)
                statuses.append({"id": entry["id"], "status": status, "database": evidence})
            for entry in approved:
                if entry["kind"] != "postgres":
                    check_source(entry)
            if destination_conflicts(storage, entries):
                raise MigrationError("Unexpected destination files remain after copy")
        for marker in set(markers):
            marker.unlink()
    except (OSError, ValueError, sqlite3.Error) as error:
        raise MigrationError(f"Migration incomplete after {len(statuses)} items: {error}. Resume with the same reviewed manifest.") from error
    return {
        "status": "complete", "results": statuses, "reviewed_sha256": reviewed_sha,
        "reinitialize_on_use": [entry["id"] for entry in entries if entry["disposition"] == "REINITIALIZE"],
        "excluded": [entry["id"] for entry in entries if entry["disposition"] == "EXCLUDE"],
    }


def network_path(path):
    if os.name != "nt":
        return False
    import ctypes
    return path.drive.startswith("\\\\") or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 4


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", type=Path, help="Read-only dry run. Write the JSON report to stdout.")
    mode.add_argument("--apply", type=Path, help="Apply a previously reviewed JSON manifest.")
    parser.add_argument("--reviewed-sha256")
    parser.add_argument("--writers-quiesced", action="store_true")
    parser.add_argument("--target-network-storage-verified", action="store_true")
    parser.add_argument("--target-postgres-system-id", help="Verified system identifier of an unprovisioned review target.")
    args = parser.parse_args(argv)
    try:
        if args.plan:
            result = inventory(tomllib.loads(args.plan.read_text(encoding="utf-8-sig")))
        else:
            if not args.writers_quiesced or not args.reviewed_sha256:
                raise MigrationError("Apply requires the reviewed SHA-256 and explicit writer quiescence")
            raw = args.apply.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if not hmac.compare_digest(args.reviewed_sha256.casefold(), digest):
                raise MigrationError("Reviewed manifest digest does not match")
            result = apply(json.loads(raw), digest, network_verified=args.target_network_storage_verified,
                           target_system_id=args.target_postgres_system_id)
        print(json.dumps(result, indent=2, ensure_ascii=True))
    except (OSError, KeyError, TypeError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"SPLINED storage migration: {error}\n")


if __name__ == "__main__":
    main()
