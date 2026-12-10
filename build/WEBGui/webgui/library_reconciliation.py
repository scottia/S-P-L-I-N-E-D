"""Offline Windows evidence for the existing Apply Library Changes index job."""

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

from psycopg.types.json import Jsonb

from webgui import index_coordinator
from webgui.audit import sanitize_text
from webgui.reconciliation import SharedCatalogUnavailable, _canonical, _digest
from webgui.runtime import core


def _anchors(raw, root):
    # A PostgreSQL credential alone does not identify the Windows library.
    # Require a matching owned Album key and relative path from this catalog.
    prefix = str(root).rstrip("/\\") + os.sep
    return [
        {"album_key": row["album_key"], "path": Path(row["path"]).relative_to(root).as_posix()}
        for row in raw.execute(
            "SELECT albums.album_key,albums.path FROM albums JOIN catalog_sync_authority authority "
            "ON authority.entity_table='albums' AND authority.entity_key=albums.album_key "
            "AND authority.authority='windows' WHERE starts_with(albums.path,%s) "
            "ORDER BY md5(albums.album_key),albums.album_key LIMIT 32",
            (prefix,),
        )
    ]


def _published_source(reconciler, anchors):
    """Use the configured reconciliation source or a verified existing native publication."""
    with closing(reconciler.database.connect()) as db:
        configured = db.raw.execute(
            "SELECT source_path,source_root FROM sqlite_reconciliation_settings WHERE singleton=TRUE"
        ).fetchone()
    configured = configured or {}
    preferred = configured.get("source_path")
    if preferred:
        try:
            source = reconciler._source(preferred)
            root = reconciler.library_anchor_root(source, anchors, configured.get("source_root"))
            if root:
                return source, root, None
        except (OSError, ValueError):
            # Scheduled reconciliation keeps its saved source. A moved or
            # unavailable file can still fall back to a verified publication.
            pass

    sources = sorted(reconciler.sources(), key=lambda entry: entry["modified_at"], reverse=True)
    for entry in sources[:8]:
        try:
            source = reconciler._source(entry["path"])
            sidecar = source.with_name(source.name + ".snapshot.json")
            if sidecar.is_symlink() or sidecar.stat().st_size > 16 * 1024:
                continue
            metadata = json.loads(sidecar.read_text(encoding="utf-8"))
            if not isinstance(metadata, dict):
                continue
            digest = metadata.get("sha256")
            if (metadata.get("format") != "SPLINED-WINDOWS-SQLITE-SNAPSHOT"
                    or metadata.get("version") != 1 or metadata.get("snapshot_filename") != source.name
                    or metadata.get("size_bytes") != entry["bytes"] or metadata.get("quick_check") != "ok"
                    or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                continue
            root = reconciler.library_anchor_root(source, anchors)
            if root:
                return source, root, digest
        except (OSError, ValueError):
            continue
    return None


def apply_windows_library_changes(reconciler, adapter, ignored, *, saved_only=False, background=False):
    """Continue the same index job using durable evidence already available to WebGUI."""
    root = reconciler.target_root
    with closing(reconciler.database.connect()) as db, db:
        if saved_only:
            saved = db.raw.execute(
                "SELECT entry.cache_key,a.path FROM cache_entries entry JOIN albums a ON a.album_key=entry.album_key "
                "WHERE entry.cache_type='webgui-library-review' "
                f"AND {index_coordinator.LIBRARY_REVIEW_JSON}->>'saved'='true' "
                f"AND {index_coordinator.LIBRARY_REVIEW_JSON}->>'path'=a.path",
            )
            paths = {"added": set(), "changed": set(), "removed": set()}
            for row in saved.fetchall():
                if reconciler._album_path_unavailable(row["path"], ignored):
                    paths["removed"].add(row["path"])
                elif Path(row["path"]).is_dir() and Path(row["path"]).is_relative_to(root):
                    db.raw.execute("DELETE FROM cache_entries WHERE cache_key=%s", (row["cache_key"],))
        else:
            paths = index_coordinator.windows_inventory_paths(db.raw, root)
        if not any(paths.values()):
            return None
        anchors = _anchors(db.raw, root)
    def outcome(state, message="", result=None):
        with closing(reconciler.database.connect()) as db, db:
            outstanding, content_pending = _refresh_summary(db.raw, root)
        entries = library_reviews(reconciler, ignored)
        return {**(result or {}), "state": state, "outstanding": outstanding,
                "content_pending": content_pending,
                "review_count": sum(not row["review"].get("saved") for row in entries),
                **({"pending": message} if message else {})}

    healthy = bool(anchors) and any(
        (root / anchor["path"]).is_dir() for anchor in anchors
    )
    if not healthy:
        return outcome("pending", "The shared music inventory is unavailable or cannot be verified")
    known = set(paths["removed"])
    identity_mismatches = ()
    try:
        with reconciler.open_shared_catalog(anchors) as shared:
            live_catalog = None
            if shared is not None:
                live_catalog, source_root = shared
                source, digest = None, None
                evidence = "Shared Windows SQLite catalog"
            else:
                publication = _published_source(reconciler, anchors)
                if publication is None:
                    if not adapter.cancelled() and not background:
                        _record_reviews(reconciler, paths["removed"], set(), ignored)
                    return outcome("pending", "Published Windows evidence is unavailable for these protected changes")
                source, source_root, digest = publication
                evidence = "Published SQLite snapshot"
            if adapter.cancelled():
                return outcome("cancelled", "The catalog synchronization was stopped")
            adapter.progress({"phase": "windows-reconciliation", "message": f"Checking {evidence}"})
            compared = reconciler.compare(
                source, source_root=source_root, trigger="library-changes", library_job=adapter.id,
                library_paths=paths, snapshot_digest=digest, ignored=ignored,
                follow_saved_moves=saved_only, library_anchors=anchors, live_catalog=live_catalog,
            )
            known = set(compared["known_removals"])
            identity_mismatches = compared["identity_mismatches"]
            if not any((root / anchor["path"]).is_dir() for anchor in anchors):
                raise ValueError("The shared music inventory became unavailable")
            if adapter.cancelled():
                return outcome("cancelled", "The catalog synchronization was stopped")
            applied = reconciler.apply(
                compared["run_id"], library_job=adapter.id,
                retirements=compared["retirements"], changed_checks=compared["changed_checks"],
                library_paths=paths, ignored=ignored, live_catalog=live_catalog,
            )
            applied["evidence"] = evidence
    except SharedCatalogUnavailable as error:
        return outcome("pending", str(error))
    except index_coordinator.GenerationInterrupted:
        raise
    except (ValueError, OSError, RuntimeError) as error:
        _record_reviews(reconciler, paths["removed"], known, ignored)
        return outcome("failed", sanitize_text(error, limit=600))
    _record_reviews(reconciler, paths["removed"], known, ignored, identity_mismatches=identity_mismatches)
    result = outcome("completed", result=applied)
    if result["outstanding"] or result["content_pending"]:
        if applied.get("applied") or applied.get("changed_albums"):
            result["state"] = "partial"
        else:
            result["state"] = "review" if result["review_count"] else "pending"
        if result["outstanding"]:
            result["pending"] = f"{result['outstanding']} library changes still need Windows evidence or review"
    return result


def _refresh_summary(raw, root):
    summary = index_coordinator.windows_inventory_changes(raw, "catalog_change_manifest", root)
    summary["windows_tracks"] = index_coordinator.published_windows_track_membership(raw)
    row = raw.execute(
        "SELECT change_summary FROM catalog_index_state WHERE singleton=TRUE FOR UPDATE"
    ).fetchone()
    current = {**row["change_summary"], **summary}
    current["membership"] = index_coordinator.membership_summary(current)
    current["outstanding"] = sum(current["membership"].values())
    raw.execute(
        "UPDATE catalog_index_state SET change_summary=%s,updated_at=now() WHERE singleton=TRUE",
        (Jsonb(current),),
    )
    return sum(index_coordinator.membership_summary(summary).values()), bool(summary["windows_changed"])


def _record_reviews(reconciler, paths, known, ignored, *, identity_mismatches=()):
    """Offer manual review only for checked paths without Windows evidence."""
    if not paths:
        return
    with closing(reconciler.database.connect()) as db, db:
        for row in db.raw.execute(
            "SELECT a.* FROM albums a JOIN catalog_sync_authority authority ON authority.entity_table='albums' "
            "AND authority.entity_key=a.album_key AND authority.authority='windows' WHERE a.path=ANY(%s)",
            (sorted(paths),),
        ).fetchall():
            key = "webgui:library-review:" + row["album_key"]
            if row["path"] in known or not reconciler._album_path_unavailable(row["path"], ignored):
                db.raw.execute("DELETE FROM cache_entries WHERE cache_key=%s "
                               "AND payload_json::jsonb->>'saved' IS DISTINCT FROM 'true'", (key,))
                db.raw.execute("UPDATE cache_entries SET payload_json=(payload_json::jsonb||'{\"can_remove\":false}'::jsonb)::text "
                               "WHERE cache_key=%s", (key,))
            else:
                reason = ("The Windows retirement refers to a different Album at this folder."
                          if row["path"] in identity_mismatches else
                          "Windows did not confirm that this Album can be retired.")
                marker = {"path": row["path"], "revision": _review_revision(row),
                          "saved": False, "can_remove": True, "reason": reason}
                db.raw.execute(
                    "INSERT INTO cache_entries(cache_key,cache_type,album_key,payload_json,created_at,updated_at) "
                    "VALUES(%s,'webgui-library-review',%s,%s,now()::text,now()::text) "
                    "ON CONFLICT(cache_key) DO UPDATE SET payload_json=(excluded.payload_json::jsonb||"
                    "jsonb_build_object('saved',COALESCE((cache_entries.payload_json::jsonb->>'saved')::bool,false)))::text,"
                    "updated_at=excluded.updated_at",
                    (key, row["album_key"], _canonical(marker)),
                )


def _review_revision(row):
    return _digest([row[key] for key in ("album_key", "artist_key", "path", "musicbrainz_albumid", "last_seen_at")])


def has_saved_library_reviews(database):
    with closing(database.connect()) as db:
        return db.raw.execute(
            "SELECT 1 FROM cache_entries entry JOIN albums a ON a.album_key=entry.album_key "
            "WHERE entry.cache_type='webgui-library-review' "
            f"AND {index_coordinator.LIBRARY_REVIEW_JSON}->>'saved'='true' "
            f"AND {index_coordinator.LIBRARY_REVIEW_JSON}->>'path'=a.path LIMIT 1"
        ).fetchone() is not None


def library_reviews(reconciler, ignored):
    with closing(reconciler.database.connect()) as db:
        rows = db.raw.execute(
            f"SELECT a.album_key,a.album_name,a.path,{index_coordinator.LIBRARY_REVIEW_JSON} AS review "
            "FROM cache_entries entry JOIN albums a ON a.album_key=entry.album_key "
            "WHERE entry.cache_type='webgui-library-review' "
            f"AND {index_coordinator.LIBRARY_REVIEW_JSON}->>'path'=a.path "
            "ORDER BY a.path"
        ).fetchall()
    return [row for row in rows if reconciler._album_path_unavailable(row["path"], ignored)]


def review_library_removal(reconciler, ignored, album_key, revision, action):
    if action not in {"remove", "save", "resume"}:
        raise ValueError("Choose Remove, Save for Later Review, or Resume Review")
    with closing(reconciler.database.connect()) as db, db:
        raw = db.raw
        raw.execute("LOCK TABLE web_jobs IN SHARE MODE")
        if raw.execute("SELECT 1 FROM web_jobs WHERE state IN ('staged','queued','running','waiting') LIMIT 1").fetchone():
            raise ValueError("Wait for catalog or Album work to finish before reviewing this removal")
        raw.execute("SELECT pg_advisory_xact_lock(741520213)")
        cache_key = "webgui:library-review:" + str(album_key)
        marker = raw.execute("SELECT payload_json::jsonb AS review FROM cache_entries WHERE cache_key=%s FOR UPDATE",
                             (cache_key,)).fetchone()
        entry = (marker or {}).get("review") or {}
        row = raw.execute("SELECT * FROM albums WHERE album_key=%s FOR UPDATE", (album_key,)).fetchone()
        if not row or not revision or revision != entry.get("revision") or revision != _review_revision(row):
            raise ValueError("This Album changed since the last Windows check. Apply Library Changes again")
        if entry.get("path") != row["path"] or not reconciler._album_path_unavailable(row["path"], ignored):
            raise ValueError("The Album path is no longer missing or excluded")
        if not raw.execute(
            "SELECT 1 FROM catalog_sync_authority WHERE entity_table='albums' AND entity_key=%s AND authority='windows' FOR SHARE",
            (album_key,),
        ).fetchone():
            raise ValueError("The current Album authority does not match this review")
        if action == "remove":
            if not entry.get("can_remove") or not any(
                (reconciler.target_root / anchor["path"]).is_dir() for anchor in _anchors(raw, reconciler.target_root)
            ):
                raise ValueError("Fresh Windows evidence or a verified shared music inventory is required")
            if reconciler._recoverable_album_work(raw, row["album_key"]):
                raise ValueError("Resolve this Album’s recoverable Embedding Center work before removing it")
            reconciler._archive_retirement(raw, row, {"reason": "operator-removed", "retired_at": datetime.now(timezone.utc).isoformat(),
                                                     "splined_version": core.VERSION})
            raw.execute("DELETE FROM cache_entries WHERE cache_key=%s", (cache_key,))
            reconciler._recalculate(db, {row["artist_key"]})
        else:
            entry["saved"] = action == "save"
            raw.execute("UPDATE cache_entries SET payload_json=%s,updated_at=now()::text WHERE cache_key=%s",
                        (_canonical(entry), cache_key))
        _refresh_summary(raw, reconciler.target_root)
    reconciler._event("library-removal-review", {"album_key": album_key, "action": action})
    return {"action": action}
