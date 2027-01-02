"""Review local cover sources in one report. Never accept a path or image from a decision."""
from contextlib import closing
import hashlib
import json
from pathlib import Path

import splined as core
import splined_scan as scan

from .catalog import inside
from .navidrome_library import comp_directory


def sources(service, keys, cache, *, include_reviews=False, directory=None):
    directory = directory or comp_directory(service.catalog, keys)
    if not directory:
        return {}
    with closing(service.catalog.connect()) as db:
        rows = list(directory.report_sources(db, set(keys), check_targets=include_reviews))
    # A folder cover can match several songs. Embedded art belongs to a
    # specific recording and must never be spread across its whole album.
    offers = {}
    folders = {}
    stem = str(service.runtime.cfg.get("output", {}).get("file_name") or "cover")
    for row, matches in rows:
        album = row["album_key"]
        # Only describe() includes title suggestions. Apply Results can never
        # resolve their references, even for an album with other exact matches.
        review = bool(row.get("related"))
        if review and not include_reviews:
            continue
        source = None if row["compilation"] or review else folders.get(album)
        if source is None:
            try:
                local = directory.local_covers(None, service.runtime.music, "", "", matches=[row])
                eligible, items = scan.local_artwork_choices(local, cache, stem)
            except (OSError, ValueError, core.SplinedError) as exc:
                core.debug_log(f"comp.local.unavailable reason={type(exc).__name__}")
                continue
            if not eligible:
                continue
            source = eligible[0]
            if review:
                ref = "review-" + row["source_track"]
                offers[ref] = dict(source, ref=ref, album_ref="", match_keys=matches, originals={})
                continue
            if not source.get("cover_sha256"):
                continue
            identity = [album, row["source_track"] if source.get("embedded_track") else "",
                        source["cover_sha256"]]
            ref = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
            source.update(ref=ref, album_ref=items[0]["album_ref"], match_keys=set(), originals={})
            offers[ref] = source
            if not source.get("embedded_track"):
                folders[album] = source
        source["match_keys"].update(matches)
        if (not row["compilation"] and core.valid_mbid(row["release_id"] or "")
                and service.catalog.navidrome_directory.contains_track(
                    album, row["source_track"], str(service.runtime.music / row["path"]))):
            source["originals"][row["source_track"]] = (row, matches)
    return offers


def describe(service, artist_id, targets, cache, *, count_only=False):
    selected = service._comp_artwork_selection(artist_id, targets)
    keys = set()
    directory = service.catalog.navidrome_directory
    if not directory:
        return []
    for album, group, indexed in selected:
        for target in group:
            key = target["track_key"]
            if key not in indexed or not directory.contains_track(album["album_key"], key, indexed[key]["path"]):
                raise ValueError("This COMP report changed. Reload it before matching.")
            keys.add(key)
    result = []
    if not keys:
        return []
    directory = comp_directory(service.catalog, keys)
    for ref, source in sources(service, keys, cache, include_reviews=True, directory=directory).items():
        if count_only:
            result.append(dict(keys=sorted(source["match_keys"])))
            continue
        album = source["source_album_key"]
        # Only saved tracks have a recorded-thumbnail endpoint. Pending
        # matches use the actual checked image for both the still and zoom.
        verified = None if source.get("corroborated") else source.get("source_track_key")
        if verified:
            image = service.catalog.fallback_thumbnail_url(album, verified)
        elif source.get("embedded_track"):
            image = service.catalog.image(Path(source["cover_path"]).read_bytes())
        else:
            # Use the exact matched file. The browser requests a bounded still
            # from this versioned handle instead of loading the raw album cover.
            image = service.catalog.image(Path(source["cover_path"]))
        # A verified COMP source credits the individual song. Group its card
        # under the imported album owner, retaining each song's own reference.
        owner, _, _ = directory.albums[album]
        album_artist = directory.artists[owner]["name"]
        result.append(dict(ref=ref, album_ref=source["album_ref"], title=source["album_name"], artist=source["album_artist"],
                           album_artist=album_artist,
                           preview_track=dict(album_id=album, key=verified) if verified else None,
                           year=source.get("year"), verified_comp=bool(verified),
                           corroborated=bool(source.get("corroborated")), related=source.get("related", ""), image=image,
                           width=source["cover_width"], height=source["cover_height"],
                           side=service.catalog.comp_thumbnail_side,
                           keys=sorted(source["match_keys"]), originals=[
                               dict(key=k, title=row["title"], artist=row["artist"], keys=sorted(matches))
                               for k, (row, matches) in source["originals"].items()]))
    return result


def original_files(service, source, choice):
    keys = choice.get("original_keys", [])
    if not keys:
        return None
    if (choice.get("confirm_originals") is not True or not isinstance(keys, list)
            or not all(isinstance(k, str) for k in keys) or len(set(keys)) != len(keys)
            or not set(keys).issubset(source["originals"])):
        raise ValueError("Confirm the matching original album tracks separately")
    album = service.album_row(source["source_album_key"])
    if service.catalog.is_fallback_album(album) or not core.valid_mbid(album["musicbrainz_albumid"] or ""):
        raise ValueError("The original artist album is no longer eligible")
    selected = set(choice["track_keys"])
    indexed = {r["track_key"]: r for r in service.indexed_tracks(album["album_key"], keys)}
    files = []
    directory = service.catalog.navidrome_directory
    for key in keys:
        row, matches = source["originals"][key]
        path = Path(indexed[key]["path"]) if key in indexed else None
        if (not selected.intersection(matches) or row["release_id"] != album["musicbrainz_albumid"]
                or not path or not directory.contains_track(album["album_key"], key, str(path))
                or not inside(path, Path(album["path"])) or not inside(path, service.runtime.music)
                or path.is_symlink() or not path.is_file()):
            raise ValueError("An original album track changed. Scan local matches again.")
        track = core.read_track(path)
        if (not directory.matches_import(track, row)
                or (track.album_mbid and str(track.album_mbid).lower() != row["release_id"].lower())):
            raise ValueError("An original album track no longer matches the imported song")
        files.append(path)
    return album, files


def apply(service, payload, adapter, cache):
    keys = payload["track_keys"]
    choices = payload["local_matches"]
    if not isinstance(choices, list) or not choices:
        raise ValueError("Choose at least one local match")
    batch = getattr(adapter, "local_batch", None)
    if not (payload.get("artist_id") and payload.get("comp_review_id") and isinstance(batch, dict)):
        batch = None
    directory = comp_directory(service.catalog, keys, batch=batch)
    available = sources(service, keys, cache, directory=directory)
    selected, verified = set(), set()
    plans = []
    for choice in choices:
        if not isinstance(choice, dict):
            raise ValueError("Invalid COMP match selection")
        source = available.get(str(choice.get("ref")))
        chosen = choice.get("track_keys")
        if (not source or not isinstance(chosen, list) or not chosen
                or not all(isinstance(k, str) for k in chosen) or len(set(chosen)) != len(chosen)
                or selected.intersection(chosen) or not set(chosen).issubset(source["match_keys"])):
            raise ValueError("The selected cover or song changed. Scan local matches again.")
        opted_in = choice.get("verified_keys", [])
        if not isinstance(opted_in, list) or not all(isinstance(k, str) and k in chosen for k in opted_in):
            raise ValueError("Choose verified tracks explicitly")
        verified.update(opted_in)
        selected.update(chosen)
        plans.append((source, choice, original_files(service, source, choice)))
    if selected != set(keys):
        raise ValueError("Choose one preferred source for each selected track")
    scope = service._confirmed_report_scope(payload["album_id"], keys, verified)
    if selected != set(scope):
        raise ValueError("The COMP report changed. Review the selected tracks again")
    results, applied, originals = [], set(), 0
    try:
        for source, choice, original in plans:
            written = service._embed_comp_matches(
                payload.get("artist_id", ""), choice["track_keys"][0], source, choice, adapter, applied, results,
                report_album_id=payload["album_id"], original=original, batch_scope=scope, match_directory=directory)
            if original and len(written) == len(choice["track_keys"]):
                originals += len(original[1])
    finally:
        # A stop, failure or rejected target can fall between progress checkpoints.
        # Publish all successful writes so the next selection excludes them.
        if results and len(results) < len(scope):
            adapter.progress({"comp_album_matches": list(results), "completed": len(results), "total": len(scope),
                              "message": f"Applied {len(results)} of {len(scope)} local matches"})
    result = dict(installed=len(results), originals=originals, verified=sum(r["completed"] for r in results))
    if unresolved := len(scope) - len(results):
        result["unresolved"] = unresolved
    return result
