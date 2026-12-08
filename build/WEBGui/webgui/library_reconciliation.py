"""Windows SNAP handoff for the existing Apply Library Changes index job."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
from time import monotonic, sleep, time
from uuid import uuid4

from psycopg.types.json import Jsonb

from webgui import index_coordinator
from webgui.audit import sanitize_text
from webgui.reconciliation import _canonical, _digest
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


def _request_snapshot(reconciler, adapter, anchors, *, saved_only=False):
    token = uuid4().hex
    target = sha256(reconciler.database.target().encode()).hexdigest()[:24]
    name = f"SPLINED-catalog-{target}.sqlite"
    adapter.progress({
        "phase": "windows-snapshot",
        "message": "Waiting for Windows to publish the authoritative library changes",
        "catalog_snapshot": {
            "token": token, "state": "requested", "anchors": anchors,
            "name": name, "claim_until": int(time()) + 25,
        },
    })
    deadline = monotonic() + 25
    claimed = False
    while monotonic() < deadline:
        if adapter.cancelled():
            return None, "The catalog synchronization was stopped"
        with closing(reconciler.database.connect()) as db:
            if saved_only and db.raw.execute(
                "SELECT 1 FROM web_jobs WHERE id<>%s AND state IN ('queued','staged') "
                "AND kind<>'index-probe' AND payload->>'deferred_library_review' IS DISTINCT FROM 'true' LIMIT 1",
                (adapter.id,),
            ).fetchone():
                return None, "Saved reviews will retry after queued foreground work"
            row = db.raw.execute(
                "SELECT progress->'catalog_snapshot' AS snapshot FROM web_jobs WHERE id=%s AND state='running'",
                (adapter.id,),
            ).fetchone()
        reply = (row or {}).get("snapshot") or {}
        if reply.get("token") != token:
            return None, "The active Windows snapshot request changed"
        if reply.get("state") == "ready":
            digest = reply.get("sha256")
            if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
                return (name, digest), ""
            return None, "Windows did not provide a valid snapshot digest"
        if reply.get("state") == "failed":
            return None, "Windows could not publish this library snapshot. Check the Windows log"
        if reply.get("state") == "claimed" and not claimed:
            deadline = monotonic() + 300
            claimed = True
            adapter.progress({"message": "Windows is applying its incremental library index"})
        sleep(1)
    return None, (
        "Windows did not publish the library snapshot in time" if claimed
        else "The authorized Windows catalog is offline, busy or could not verify this library"
    )


def apply_windows_library_changes(reconciler, adapter, ignored, *, saved_only=False):
    """Continue the same index job with a fresh native snapshot, if needed."""
    root = reconciler.target_root
    with closing(reconciler.database.connect()) as db, db:
        if saved_only:
            saved = db.raw.execute(
                "SELECT entry.cache_key,a.path FROM cache_entries entry JOIN albums a ON a.album_key=entry.album_key "
                "WHERE entry.cache_type='webgui-library-review' AND entry.payload_json::jsonb->>'saved'='true' "
                "AND entry.payload_json::jsonb->>'path'=a.path",
            )
            paths = {"added": set(), "removed": set()}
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
    healthy = bool(anchors) and any(
        (root / anchor["path"]).is_dir() for anchor in anchors
    )
    if not healthy:
        return {"pending": "The shared music inventory is unavailable or cannot be verified"}
    snapshot, pending = _request_snapshot(reconciler, adapter, anchors, saved_only=saved_only)
    if pending:
        if not adapter.cancelled():
            _record_reviews(reconciler, paths["removed"], set(), ignored)
        return {"pending": pending}
    name, digest = snapshot
    adapter.progress({"message": "Applying the authoritative Windows library changes"})
    # Until comparison completes, a published snapshot may prove any of these
    # paths. A database or comparison failure is not absence of Windows evidence.
    known = set(paths["removed"])
    try:
        source = next(
            (directory / name for directory in reconciler.allowed_roots[1:]
             if (directory / name).is_file()),
            None,
        )
        if source is None:
            known.clear()
            raise ValueError("The published Windows snapshot is unavailable at the configured snapshot mount")
        compared = reconciler.compare(
            source, trigger="library-changes", library_job=adapter.id, library_paths=paths,
            snapshot_digest=digest, ignored=ignored, follow_saved_moves=saved_only,
        )
        known = set(compared["known_removals"])
        if adapter.cancelled():
            return {"pending": "The catalog synchronization was stopped"}
        applied = reconciler.apply(
            compared["run_id"], library_job=adapter.id,
            retirements=compared["retirements"], library_paths=paths, ignored=ignored,
        )
    except index_coordinator.GenerationInterrupted:
        raise
    except (ValueError, OSError, RuntimeError) as error:
        _record_reviews(reconciler, paths["removed"], known, ignored)
        return {"pending": sanitize_text(error, limit=600)}
    _record_reviews(reconciler, paths["removed"], known, ignored)
    with closing(reconciler.database.connect()) as db, db:
        pending = _refresh_summary(db.raw, root) if not saved_only else 0
    if pending:
        applied["pending"] = f"{pending} library changes still need Windows evidence or review"
    return applied


def _refresh_summary(raw, root):
    summary = index_coordinator.windows_inventory_changes(raw, "catalog_change_manifest", root)
    raw.execute("UPDATE catalog_index_state SET change_summary=change_summary||%s,updated_at=now() "
                "WHERE singleton=TRUE", (Jsonb(summary),))
    return summary["windows_added"] + summary["windows_removed"]


def _record_reviews(reconciler, paths, known, ignored):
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
                db.raw.execute(
                    "INSERT INTO cache_entries(cache_key,cache_type,album_key,payload_json,created_at,updated_at) "
                    "VALUES(%s,'webgui-library-review',%s,%s,now()::text,now()::text) "
                    "ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json,updated_at=excluded.updated_at "
                    "WHERE cache_entries.payload_json::jsonb->>'saved' IS DISTINCT FROM 'true'",
                    (key, row["album_key"], _canonical({"path": row["path"], "revision": _review_revision(row), "saved": False, "can_remove": True})),
                )


def _review_revision(row):
    return _digest([row[key] for key in ("album_key", "artist_key", "path", "musicbrainz_albumid", "last_seen_at")])


def has_saved_library_reviews(database):
    with closing(database.connect()) as db:
        return db.raw.execute(
            "SELECT 1 FROM cache_entries entry JOIN albums a ON a.album_key=entry.album_key "
            "WHERE entry.cache_type='webgui-library-review' AND entry.payload_json::jsonb->>'saved'='true' "
            "AND entry.payload_json::jsonb->>'path'=a.path LIMIT 1"
        ).fetchone() is not None


def library_reviews(reconciler, ignored):
    with closing(reconciler.database.connect()) as db:
        rows = db.raw.execute(
            "SELECT a.album_key,a.album_name,a.path,entry.payload_json::jsonb AS review "
            "FROM cache_entries entry JOIN albums a ON a.album_key=entry.album_key "
            "WHERE entry.cache_type='webgui-library-review' AND entry.payload_json::jsonb->>'path'=a.path "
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
        row = reconciler._row_by_key(raw, "albums", {"album_key": album_key})
        if not row or not revision or revision != entry.get("revision") or revision != _review_revision(row):
            raise ValueError("This Album changed since the last Windows check. Apply Library Changes again")
        if entry.get("path") != row["path"] or not reconciler._album_path_unavailable(row["path"], ignored):
            raise ValueError("The Album path is no longer missing or excluded")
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
