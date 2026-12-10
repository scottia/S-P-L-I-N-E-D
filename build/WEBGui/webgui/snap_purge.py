"""Preview and explicitly retire PostgreSQL records backed by a complete SNAP."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3

from webgui.reconciliation import _canonical, _catalog_observation, _digest, _identity_text, _timestamp, map_library_path
from webgui.runtime import core


MAX_SNAPSHOT_AGE = timedelta(hours=24)
CREDIT_PREFIX = "art004:track:"


def _publication(reconciler, source, requested_root):
    sidecar = source.with_name(source.name + ".snapshot.json")
    if sidecar.is_symlink() or sidecar.stat().st_size > 16 * 1024:
        raise ValueError("Choose a verified Windows SNAP publication")
    metadata = json.loads(sidecar.read_text(encoding="utf-8"))
    if not isinstance(metadata, dict):
        raise ValueError("The Windows SNAP publication is invalid")
    digest = metadata.get("sha256")
    root = metadata.get("library_root")
    if (metadata.get("format") != "SPLINED-WINDOWS-SQLITE-SNAPSHOT"
            or metadata.get("version") != 1 or metadata.get("producer") != "SPLINED Windows"
            or metadata.get("snapshot_filename") != source.name or metadata.get("quick_check") != "ok"
            or metadata.get("size_bytes") != source.stat().st_size
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or not isinstance(root, str) or not root.strip()):
        raise ValueError("The Windows SNAP publication is invalid")
    if requested_root and reconciler._artist_path_identity(requested_root) != reconciler._artist_path_identity(root):
        raise ValueError("The supplied Windows root does not match this SNAP")
    try:
        captured = datetime.fromtimestamp(int(metadata["created_utc"]), timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError, OSError) as error:
        raise ValueError("The Windows SNAP capture time is invalid") from error
    age = datetime.now(timezone.utc) - captured
    if age < -timedelta(minutes=5) or age > MAX_SNAPSHOT_AGE:
        raise ValueError("Publish a Windows SNAP captured within the last 24 hours")
    return metadata, captured, reconciler._fingerprint(source, digest)


def _snapshot_membership(reconciler, source, metadata, captured):
    """Require the complete published Windows generation and its member records."""
    root, target = metadata["library_root"], str(reconciler.target_root)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        required = {"artists", "albums", "tracks", "picker_inventory", "retired_album_paths",
                    "catalog_index_state", "catalog_generations", "catalog_generation_albums", "cache_entries"}
        available = reconciler._source_tables(db)
        if (not required.issubset(available)
                or db.execute("PRAGMA user_version").fetchone()[0] != 3
                or metadata.get("schema_version") != 3
                or reconciler._artist_path_identity(reconciler._snapshot_library_root(db, available))
                != reconciler._artist_path_identity(root)):
            raise ValueError("Purge requires a current Windows SNAP with its complete catalog generation")
        generation = db.execute(
            "SELECT g.* FROM catalog_index_state s JOIN catalog_generations g ON g.generation_id=s.active_generation_id "
            "WHERE s.singleton=1 AND s.catalog_state='ready' AND s.maintenance_generation_id='' "
            "AND g.state='published' AND g.error_count=0"
        ).fetchone()
        published = _timestamp(generation["published_at"]) if generation else None
        if (not published or published.replace(microsecond=0) > captured
                or reconciler._artist_path_identity(generation["library_root"]) != reconciler._artist_path_identity(root)
                or generation["completed_albums"] != generation["discovered_albums"]):
            raise ValueError("The Windows SNAP does not contain a complete, published library generation")

        albums = {}
        paths = set()
        for row in db.execute("SELECT album_key,artist_key,path,track_count FROM albums"):
            key, artist_key = _identity_text(row["album_key"]), _identity_text(row["artist_key"])
            path = map_library_path(row["path"], root, target)
            identity = reconciler._artist_path_identity(path)
            if not key or not artist_key or not path or key in albums or identity in paths:
                raise ValueError("The Windows SNAP contains ambiguous Album membership")
            albums[key] = (path, artist_key, row["track_count"])
            paths.add(identity)
        checkpoints = db.execute(
            "SELECT album_path,track_count,scan_token FROM catalog_generation_albums "
            "WHERE generation_id=? AND disposition NOT IN ('deferred','error')", (generation["generation_id"],),
        ).fetchall()
        checkpoint = {
            reconciler._artist_path_identity(map_library_path(row["album_path"], root, target)): row["track_count"]
            for row in checkpoints
        }
        expected = {reconciler._artist_path_identity(album[0]): album[2] for album in albums.values()}
        tokens = {row["scan_token"] for row in checkpoints}
        if (not expected or checkpoint != expected or len(checkpoints) != len(expected)
                or len(expected) != generation["discovered_albums"] or len(tokens) != 1 or "" in tokens):
            raise ValueError("The Windows SNAP Album inventory disagrees with its published generation")

        artists = {_identity_text(row["artist_key"]) for row in db.execute("SELECT artist_key FROM artists")}
        track_keys, track_paths = set(), set()
        members = defaultdict(list)
        for row in db.execute("SELECT track_key,album_key,path FROM tracks"):
            key, album = _identity_text(row["track_key"]), albums.get(_identity_text(row["album_key"]))
            path = map_library_path(row["path"], root, target)
            identity = reconciler._artist_path_identity(path)
            if (not album or not key or not path or key in track_keys or identity in track_paths
                    or not Path(path).is_relative_to(Path(album[0])) or path == album[0]):
                raise ValueError("The Windows SNAP contains ambiguous Track membership")
            track_keys.add(key)
            track_paths.add(identity)
            members[_identity_text(row["album_key"])].append(path)
        if any(artist not in artists or not count or len(members[key]) != count
               for key, (_, artist, count) in albums.items()):
            raise ValueError("The Windows SNAP Track inventory is incomplete")
        retirements = {
            row["album_key"]: dict(row) for row in db.execute("SELECT * FROM retired_album_paths WHERE reason='removed'")
        }
        credits = {row[0] for row in db.execute("SELECT cache_key FROM cache_entries WHERE cache_type='art004-track'")}
    return {"albums": albums, "album_paths": paths, "artists": artists, "track_keys": track_keys,
            "track_paths": track_paths, "members": members, "retirements": retirements, "credits": credits,
            "published": published}


def _protected_dependencies(raw, root, albums, tracks, path_identity):
    rows = raw.execute(
        "SELECT album_key, 'manual category' AS reason FROM album_category_overrides "
        "UNION ALL SELECT album_key, 'Artist appearances' FROM artist_album_appearances "
        "UNION ALL SELECT album_key, 'artwork coordination' FROM album_artwork_write_coordination "
        "UNION ALL SELECT album_key, 'track artwork coordination' FROM comp_track_write_coordination "
        "UNION ALL SELECT album_key, 'pending library review' FROM album_refresh_review_queue "
        "UNION ALL SELECT album_key, 'pending library review' FROM cache_entries "
        "WHERE cache_type='webgui-library-review' "
        "UNION ALL SELECT payload->>'album_id', 'recoverable job' FROM web_jobs "
        "WHERE state IN ('paused','failed','staged','queued','running','waiting') "
        "AND payload ? 'album_id' ORDER BY 1,2"
    )
    dependencies = defaultdict(set)
    for row in rows:
        dependencies[row["album_key"]].add(row["reason"])
    albums_by_identity = defaultdict(set)
    for key, album in albums.items():
        path = Path(album["path"])
        if path.is_relative_to(root):
            albums_by_identity[path_identity(path.relative_to(root))].add(key)
        if album.get("musicbrainz_albumid"):
            albums_by_identity["mbid:" + album["musicbrainz_albumid"].strip().casefold()].add(key)
    for row in raw.execute("SELECT musicbrainz_albumid,relative_path FROM album_artwork_write_coordination"):
        identities = {path_identity(row["relative_path"])}
        if row["musicbrainz_albumid"]:
            identities.add("mbid:" + row["musicbrainz_albumid"].strip().casefold())
        for identity in identities:
            for key in albums_by_identity[identity]:
                dependencies[key].add("artwork coordination")
    track_owners = {track["track_key"]: album_key for album_key, rows in tracks.items() for track in rows}
    for row in raw.execute("SELECT track_key,album_identity FROM comp_track_write_coordination"):
        if row["track_key"] in track_owners:
            dependencies[track_owners[row["track_key"]]].add("track artwork coordination")
        for key in albums_by_identity[path_identity(row["album_identity"])]:
            dependencies[key].add("track artwork coordination")
    return dependencies


def _missing_media(reconciler, path, ignored):
    candidate, root = Path(path), reconciler.target_root
    if (not candidate.is_relative_to(root) or candidate == root
            or any(core.should_ignore(part, ignored) for part in candidate.relative_to(root).parts)):
        return False
    try:
        return candidate.resolve() == candidate and reconciler._album_path_unavailable(path, ())
    except (OSError, RuntimeError, ValueError):
        return False


def _catalog_preview(reconciler, raw, native, source_root, captured, ignored):
    root = reconciler.target_root
    def path_identity(path):
        return reconciler._artist_path_identity(path)

    def available_path(path):
        try:
            candidate = Path(path)
            return bool(candidate != root and candidate.is_relative_to(root) and candidate.resolve() == candidate)
        except (RuntimeError, OSError, ValueError):
            return False

    def observed_before(row, timestamp):
        observed = _catalog_observation(row)
        created = _timestamp(row.get("created_at"))
        return observed is not None and observed <= timestamp and (created is None or created <= timestamp)

    owned = defaultdict(set)
    for row in raw.execute("SELECT entity_table,entity_key FROM catalog_sync_authority WHERE authority='windows'"):
        owned[row["entity_table"]].add(row["entity_key"])
    albums = {row["album_key"]: row for row in raw.execute("SELECT * FROM albums")}
    tracks = defaultdict(list)
    track_keys = set()
    for row in raw.execute("SELECT * FROM tracks ORDER BY track_key"):
        tracks[row["album_key"]].append(row)
        track_keys.add(row["track_key"])
    same_albums = {
        key for key in owned["albums"] & native["albums"].keys() & albums.keys()
        if albums[key]["path"] == native["albums"][key][0] and albums[key]["artist_key"] == native["albums"][key][1]
    }
    if not root.is_dir() or not any(available_path(albums[key]["path"]) and Path(albums[key]["path"]).is_dir()
                                   for key in sorted(same_albums)[:32]):
        raise ValueError("The mounted WebGUI library could not be verified against the Windows SNAP")
    dependencies = _protected_dependencies(raw, root, albums, tracks, path_identity)
    target_album_paths = Counter(path_identity(row["path"]) for row in albums.values())
    target_track_paths = Counter(path_identity(row["path"]) for rows in tracks.values() for row in rows)
    comp_tracks = {path_identity(row["track_path"]) for row in raw.execute("SELECT track_path FROM compilation_track_artwork")}
    comp_albums = {path_identity(row["album_path"]) for row in raw.execute("SELECT album_path FROM compilation_album_progress")}
    credit_rows = {row["cache_key"]: row for row in raw.execute(
        "SELECT * FROM cache_entries WHERE cache_type='art004-track' ORDER BY cache_key"
    )}
    summary = Counter()
    groups = {"verified": [], "protected": [], "unresolved": []}

    def report(group, kind, key, path, reason, row=None, evidence=None):
        summary[group] += 1
        summary["orphaned_caches" if kind == "cache" else "excess_records"] += 1
        if group == "verified" or len(groups[group]) < 100:
            item = {"kind": kind, "key": key, "path": path, "reason": reason}
            if group == "verified":
                item["revision"] = _digest([row, evidence])
                item["evidence"] = evidence
                item["row"] = row
                if kind == "album":
                    item["dependent_tracks"] = len(evidence["members"])
            groups[group].append(item)

    for key, row in albums.items():
        path = row["path"]
        if _identity_text(key) in native["albums"] or path_identity(path) in native["album_paths"]:
            continue
        members = tracks[key]
        if key not in owned["albums"]:
            report("protected", "album", key, path, "WebGUI-owned Album")
            continue
        if dependencies[key] or path_identity(path) in comp_albums or any(
            path_identity(track["path"]) in comp_tracks or track["track_key"] not in owned["tracks"] for track in members
        ):
            reason = ", ".join(sorted(dependencies[key])) or "WebGUI-owned Track or compilation evidence"
            report("protected", "album", key, path, reason)
            continue
        evidence = native["retirements"].get(key)
        retired_at = _timestamp(evidence["retired_at"]) if evidence else None
        if (not retired_at or retired_at.replace(microsecond=0) > captured
                or not observed_before(row, retired_at) or not available_path(path)
                or target_album_paths[path_identity(path)] != 1
                or map_library_path(evidence["album_path"], source_root, str(root)) != path
                or not _missing_media(reconciler, path, ignored)
                or any(not available_path(track["path"]) or not Path(track["path"]).is_relative_to(Path(path))
                       or not observed_before(track, retired_at)
                       or target_track_paths[path_identity(track["path"])] != 1
                       or path_identity(track["path"]) in native["track_paths"]
                       or _identity_text(track["track_key"]) in native["track_keys"]
                       for track in members)):
            report("unresolved", "album", key, path, "No current, matching Windows retirement")
            continue
        credits = [credit_rows[CREDIT_PREFIX + track["track_key"]] for track in members
                   if CREDIT_PREFIX + track["track_key"] in credit_rows]
        report("verified", "album", key, path, "Confirmed Windows retirement", row,
               {**evidence, "members": members, "credits": credits})

    for key, entries in tracks.items():
        # Children of an excess Album are reviewed with that Album.
        if key not in native["albums"] and key in albums and path_identity(albums[key]["path"]) not in native["album_paths"]:
            continue
        excess = [row for row in entries if _identity_text(row["track_key"]) not in native["track_keys"]
                  and path_identity(row["path"]) not in native["track_paths"]]
        if not excess:
            continue
        expected_paths = set(native["members"].get(key, ()))
        current_paths = {row["path"] for row in entries}
        verified_parent = key in same_albums and expected_paths <= current_paths
        if verified_parent:
            verified_parent = all(available_path(path) and Path(path).is_file() for path in expected_paths)
        for row in excess:
            track_key, path = row["track_key"], row["path"]
            if track_key not in owned["tracks"] or dependencies[key] or path_identity(path) in comp_tracks:
                report("protected", "track", track_key, path, "WebGUI-owned Track or dependent state")
            elif (not verified_parent or not available_path(path) or target_track_paths[path_identity(path)] != 1
                    or not Path(path).is_relative_to(Path(albums[key]["path"]))
                    or not observed_before(row, native["published"])
                    or not _missing_media(reconciler, path, ignored)):
                report("unresolved", "track", track_key, path, "No current, complete Windows Album membership")
            else:
                report("verified", "track", track_key, path, "Absent from verified Windows Album membership", row,
                       {"album": albums[key], "members": sorted(expected_paths),
                        "credit": credit_rows.get(CREDIT_PREFIX + track_key)})

    for row in raw.execute("SELECT artist_key,primary_path FROM artists"):
        if _identity_text(row["artist_key"]) not in native["artists"]:
            report("protected", "artist", row["artist_key"], row["primary_path"], "Artist has no independent retirement evidence")
    for row in credit_rows.values():
        key, album = row["cache_key"], row["album_key"]
        if not key.startswith(CREDIT_PREFIX) or not key[len(CREDIT_PREFIX):] or key[len(CREDIT_PREFIX):] in track_keys:
            continue
        if (album not in same_albums or dependencies[album] or key in native["credits"]
                or _identity_text(key[len(CREDIT_PREFIX):]) in native["track_keys"]
                or not observed_before(row, native["published"])):
            report("protected", "cache", key, "", "Orphan credit lacks current Windows authority")
        else:
            report("verified", "cache", key, "", "Track-credit cache has no catalog Track", row,
                   {"album": albums[album]})
    for entries in groups.values():
        entries.sort(key=lambda row: (row["kind"], row["key"]))
    return groups, dict(summary)


def preview_postgres_only(reconciler, payload, ignored=(), *, apply=False):
    """Only reviewed candidates with an unchanged revision can be retired."""
    source = reconciler._source(payload.get("source_path", ""))
    root = Path(str(payload.get("target_root") or reconciler.target_root)).resolve()
    if root != reconciler.target_root:
        raise PermissionError("The target mapping must be the configured WebGUI music library")
    try:
        metadata, captured, fingerprint = _publication(reconciler, source, payload.get("source_root"))
        native = _snapshot_membership(reconciler, source, metadata, captured)
    except (OSError, sqlite3.Error) as error:
        raise ValueError("The verified Windows SNAP is unavailable or incomplete") from error
    with reconciler._operation_lock, closing(reconciler.database.connect()) as db, db:
        raw = db.raw
        raw.execute("SET LOCAL lock_timeout='5s'")
        if apply:
            raw.execute("LOCK TABLE web_jobs IN SHARE MODE")
            raw.execute("SELECT pg_advisory_xact_lock(741520213)")
            raw.execute(
                "LOCK TABLE album_artwork_write_coordination, album_category_overrides, album_refresh_review_queue, "
                "albums, artist_album_appearances, artists, cache_entries, catalog_index_state, catalog_sync_authority, "
                "comp_track_write_coordination, compilation_album_progress, compilation_track_artwork, tracks "
                "IN SHARE ROW EXCLUSIVE MODE"
            )
        else:
            raw.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        if raw.execute(
            "SELECT 1 FROM web_jobs WHERE state IN ('staged','queued','running','waiting') AND kind<>'index-probe' LIMIT 1"
        ).fetchone():
            raise ValueError("Finish active WebGUI jobs before reviewing or purging PostgreSQL-only records")
        generation = raw.execute("SELECT * FROM catalog_index_state WHERE singleton=TRUE").fetchone()
        if not generation or generation["catalog_state"] != "ready" or not generation["active_generation_id"]:
            raise ValueError("Purge requires a published WebGUI catalog")
        if reconciler._fingerprint(source, metadata["sha256"]) != fingerprint:
            raise ValueError("The Windows SNAP changed during review")
        groups, summary = _catalog_preview(reconciler, raw, native, metadata["library_root"], captured, ignored)
        verified = groups["verified"]
        revision = _digest([reconciler.database.target(), metadata, fingerprint, str(root), generation, verified])
        if not apply:
            return {"revision": revision, "summary": summary,
                    **{group: [{name: value for name, value in row.items() if name not in {"row", "evidence"}}
                               for row in rows] for group, rows in groups.items()}}
        if not verified or payload.get("revision") != revision:
            raise ValueError("The PostgreSQL purge preview expired or changed. Preview the records again")
        if payload.get("confirmation") != f"PURGE {len(verified)} VERIFIED RECORDS":
            raise ValueError("Confirm the exact number of verified records to purge")
        retired, artists, album_counts = Counter(), set(), set()
        for candidate in verified:
            row, evidence = candidate["row"], candidate["evidence"]
            if candidate["kind"] != "cache" and not _missing_media(reconciler, row["path"], ignored):
                raise ValueError("A verified path changed. Preview the records again")
            if candidate["kind"] == "album":
                retirement = {key: value for key, value in evidence.items() if key not in {"members", "credits"}}
                reconciler._archive_retirement(raw, row, retirement, track_credits=evidence["credits"])
                artists.add(row["artist_key"])
                retired["tracks_with_albums"] += len(evidence["members"])
            elif candidate["kind"] == "track":
                reconciler._archive_catalog_track(raw, row["album_key"], row)
                artists.add(evidence["album"]["artist_key"])
                album_counts.add(row["album_key"])
            else:
                raw.execute(
                    "INSERT INTO cache_history(cache_key,cache_type,album_key,action,payload_json,event_at) "
                    "VALUES(%s,'catalog-retirement',%s,'archive',%s,%s)",
                    ("catalog-orphan-cache:" + row["cache_key"], row["album_key"], _canonical(row),
                     datetime.now(timezone.utc).isoformat()),
                )
                raw.execute("DELETE FROM cache_entries WHERE cache_key=%s", (row["cache_key"],))
            retired[candidate["kind"]] += 1
        for album_key in sorted(album_counts):
            raw.execute("UPDATE albums SET track_count=(SELECT count(*) FROM tracks WHERE album_key=%s) WHERE album_key=%s",
                        (album_key, album_key))
        if artists:
            reconciler._recalculate(db, artists)
        result = {"purged": len(verified), "retired": dict(retired), "source_fingerprint": fingerprint}
    reconciler._event("sqlite-reconciliation-purge", result, stage="purge", request_status="completed")
    return result
