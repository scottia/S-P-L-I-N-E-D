"""Durable, bounded catalog-index generation coordination.

Filesystem and tag work happens outside long database transactions.  Each
completed Album is checkpointed in a short transaction.  Reader-facing catalog
tables are changed only by the final publication transaction owned by the
generation lease holder.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable, Mapping
from uuid import uuid4
import json
import os

from psycopg import sql
from psycopg.types.json import Jsonb


ACTIVE_STATES = ("building", "validating", "publishing")
TERMINAL_STATES = ("published", "cancelled", "failed", "abandoned")
LEASE_SECONDS = 90


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class GenerationLease:
    generation_id: str
    owner_token: str
    mode: str
    library_root: str
    base_generation_id: str
    resumed: bool = False


class GenerationBusy(RuntimeError):
    def __init__(self, generation_id: str):
        super().__init__(f"Catalog indexing is already active ({generation_id})")
        self.generation_id = generation_id


class GenerationLeaseLost(RuntimeError):
    pass


class GenerationInterrupted(RuntimeError):
    """Process shutdown interrupted work that the next worker may reclaim."""


def _lease_deadline() -> datetime:
    return utc_now() + timedelta(seconds=LEASE_SECONDS)


def _mode(mode: str, has_published: bool) -> str:
    if not has_published:
        return "initial"
    if mode not in {"full", "incremental"}:
        raise ValueError("Library index mode must be full or incremental")
    return mode


def claim(database, requested_mode: str, library_root: str) -> GenerationLease:
    """Claim or recover one PostgreSQL generation under an advisory lock."""
    owner = str(uuid4())
    with closing(database.connect()) as db, db:
        db.raw.execute("SELECT pg_advisory_xact_lock(741520206)")
        state = db.raw.execute(
            "SELECT active_generation_id,catalog_state "
            "FROM catalog_index_state WHERE singleton=TRUE FOR UPDATE"
        ).fetchone()
        if state is None:
            db.raw.execute(
                "INSERT INTO catalog_index_state(singleton,catalog_state) "
                "VALUES(TRUE,'initializing')"
            )
            active_generation = ""
        else:
            active_generation = str(state["active_generation_id"] or "")
        mode = _mode(requested_mode, bool(active_generation))
        active = db.raw.execute(
            "SELECT * FROM catalog_generations "
            "WHERE backend='postgresql' "
            "AND state IN ('building','validating','publishing') "
            "ORDER BY created_at DESC LIMIT 1 FOR UPDATE"
        ).fetchone()
        now = utc_now()
        if active is not None:
            expired = active["lease_expires_at"] <= now
            same_work = (
                str(active["library_root"]) == library_root
                and str(active["mode"]) == mode
            )
            if not expired:
                raise GenerationBusy(str(active["generation_id"]))
            if same_work:
                generation_id = str(active["generation_id"])
                db.raw.execute(
                    "UPDATE catalog_generations SET owner_token=%s,"
                    "lease_expires_at=%s,state='building',phase='recovering',"
                    "discovered_albums=0,completed_albums=0,changed_albums=0,"
                    "unchanged_albums=0,removed_albums=0,error_count=0,"
                    "current_path='',updated_at=now(),error='' WHERE generation_id=%s",
                    (owner, _lease_deadline(), generation_id),
                )
                db.raw.execute(
                    "UPDATE catalog_index_state SET maintenance_generation_id=%s,"
                    "catalog_state=CASE WHEN active_generation_id='' "
                    "THEN 'initializing' ELSE 'maintenance' END,updated_at=now() "
                    "WHERE singleton=TRUE",
                    (generation_id,),
                )
                return GenerationLease(
                    generation_id,
                    owner,
                    mode,
                    library_root,
                    active_generation,
                    True,
                )
            db.raw.execute(
                "UPDATE catalog_generations SET state='abandoned',"
                "error='Lease expired before different index work was claimed',"
                "updated_at=now() WHERE generation_id=%s",
                (active["generation_id"],),
            )
        generation_id = str(uuid4())
        db.raw.execute(
            "INSERT INTO catalog_generations("
            "generation_id,backend,mode,state,base_generation_id,library_root,"
            "owner_token,lease_expires_at) "
            "VALUES(%s,'postgresql',%s,'building',%s,%s,%s,%s)",
            (
                generation_id,
                mode,
                active_generation,
                library_root,
                owner,
                _lease_deadline(),
            ),
        )
        db.raw.execute(
            "UPDATE catalog_index_state SET maintenance_generation_id=%s,"
            "catalog_state=CASE WHEN active_generation_id='' "
            "THEN 'initializing' ELSE 'maintenance' END,updated_at=now() "
            "WHERE singleton=TRUE",
            (generation_id,),
        )
    return GenerationLease(
        generation_id, owner, mode, library_root, active_generation, False
    )


def heartbeat(database, lease: GenerationLease, *, phase: str, current_path: str = ""):
    with closing(database.connect()) as db, db:
        updated = db.raw.execute(
            "UPDATE catalog_generations SET lease_expires_at=%s,phase=%s,"
            "current_path=%s,updated_at=now() WHERE generation_id=%s "
            "AND owner_token=%s AND state='building' AND lease_expires_at>now()",
            (
                _lease_deadline(),
                phase,
                current_path,
                lease.generation_id,
                lease.owner_token,
            ),
        ).rowcount
    if updated != 1:
        raise GenerationLeaseLost("Catalog index generation lease was lost")


def completed_paths(database, lease: GenerationLease) -> dict[str, str]:
    with closing(database.connect()) as db:
        return {
            str(row["album_path"]): str(row["inventory_signature"])
            for row in db.execute(
                "SELECT album_path,inventory_signature "
                "FROM catalog_generation_albums WHERE generation_id=? "
                "AND disposition<>'error'",
                (lease.generation_id,),
            )
        }


def completed_checkpoints(
    database, lease: GenerationLease
) -> dict[str, tuple[str, str]]:
    """Load recovered checkpoint identity once instead of querying per Album."""
    with closing(database.connect()) as db:
        return {
            str(row["album_path"]): (
                str(row["inventory_signature"]),
                str(row["disposition"]),
            )
            for row in db.execute(
                "SELECT album_path,inventory_signature,disposition "
                "FROM catalog_generation_albums WHERE generation_id=? "
                "AND disposition<>'error'",
                (lease.generation_id,),
            )
        }


def checkpoint_counts(database, lease: GenerationLease) -> dict[str, int]:
    with closing(database.connect()) as db:
        row = db.raw.execute(
            "SELECT count(*) AS completed,"
            "count(*) FILTER (WHERE disposition='changed') AS changed,"
            "count(*) FILTER (WHERE disposition='unchanged') AS unchanged,"
            "count(*) FILTER (WHERE disposition='error') AS errors "
            "FROM catalog_generation_albums WHERE generation_id=%s",
            (lease.generation_id,),
        ).fetchone()
    return {
        "completed": int(row["completed"] or 0),
        "changed": int(row["changed"] or 0),
        "unchanged": int(row["unchanged"] or 0),
        "errors": int(row["errors"] or 0),
    }


def touch_completed(
    database,
    lease: GenerationLease,
    album_path: str,
    inventory_signature: str,
) -> str | None:
    """Attach a recovered checkpoint to the current enumeration pass."""
    with closing(database.connect()) as db, db:
        row = db.raw.execute(
            "UPDATE catalog_generation_albums SET scan_token=%s,"
            "completed_at=now() WHERE generation_id=%s AND album_path=%s "
            "AND inventory_signature=%s AND disposition<>'error' "
            "AND EXISTS(SELECT 1 FROM catalog_generations generation "
            "WHERE generation.generation_id=catalog_generation_albums.generation_id "
            "AND generation.owner_token=%s AND generation.state='building' "
            "AND generation.lease_expires_at>now()) "
            "RETURNING disposition",
            (
                lease.owner_token,
                lease.generation_id,
                album_path,
                inventory_signature,
                lease.owner_token,
            ),
        ).fetchone()
    return str(row["disposition"]) if row is not None else None


def touch_completed_batch(
    database,
    lease: GenerationLease,
    checkpoints: Iterable[tuple[str, str]],
    *,
    discovered: int,
    completed: int,
    changed: int,
    unchanged: int,
    current_path: str,
) -> None:
    """Attach recovered checkpoints with one transaction and one update round trip."""
    rows = list(checkpoints)
    if not rows:
        return
    paths = [row[0] for row in rows]
    signatures = [row[1] for row in rows]
    with closing(database.connect()) as db, db:
        recovered = db.raw.execute(
            "WITH candidates(album_path,inventory_signature) AS ("
            "SELECT * FROM unnest(%s::text[],%s::text[])) "
            "UPDATE catalog_generation_albums checkpoint SET scan_token=%s,"
            "completed_at=now() FROM candidates "
            "WHERE checkpoint.generation_id=%s "
            "AND checkpoint.album_path=candidates.album_path "
            "AND checkpoint.inventory_signature=candidates.inventory_signature "
            "AND checkpoint.disposition<>'error' "
            "AND EXISTS(SELECT 1 FROM catalog_generations generation "
            "WHERE generation.generation_id=checkpoint.generation_id "
            "AND generation.owner_token=%s AND generation.state='building' "
            "AND generation.lease_expires_at>now()) "
            "RETURNING checkpoint.album_path",
            (
                paths,
                signatures,
                lease.owner_token,
                lease.generation_id,
                lease.owner_token,
            ),
        ).fetchall()
        if len(recovered) != len(rows):
            raise GenerationLeaseLost(
                "Catalog index generation lease was lost while recovering checkpoints"
            )
        owned = db.raw.execute(
            "UPDATE catalog_generations SET lease_expires_at=%s,"
            "discovered_albums=%s,completed_albums=%s,changed_albums=%s,"
            "unchanged_albums=%s,current_path=%s,phase='recovering',"
            "updated_at=now() WHERE generation_id=%s AND owner_token=%s "
            "AND state='building' AND lease_expires_at>now()",
            (
                _lease_deadline(),
                discovered,
                completed,
                changed,
                unchanged,
                current_path,
                lease.generation_id,
                lease.owner_token,
            ),
        ).rowcount
        if owned != 1:
            raise GenerationLeaseLost("Catalog index generation lease was lost")


def stage_batch(
    database,
    lease: GenerationLease,
    rows: Iterable[Mapping[str, Any]],
    *,
    discovered: int,
    completed: int,
    changed: int,
    unchanged: int,
    current_path: str,
):
    rows = list(rows)
    with closing(database.connect()) as db, db:
        owned = db.raw.execute(
            "UPDATE catalog_generations SET lease_expires_at=%s,"
            "discovered_albums=%s,completed_albums=%s,changed_albums=%s,"
            "unchanged_albums=%s,current_path=%s,phase='indexing',"
            "updated_at=now() WHERE generation_id=%s AND owner_token=%s "
            "AND state='building' AND lease_expires_at>now()",
            (
                _lease_deadline(),
                discovered,
                completed,
                changed,
                unchanged,
                current_path,
                lease.generation_id,
                lease.owner_token,
            ),
        ).rowcount
        if owned != 1:
            raise GenerationLeaseLost("Catalog index generation lease was lost")
        for row in rows:
            db.raw.execute(
                "INSERT INTO catalog_generation_albums("
                "generation_id,album_path,scan_token,album_key,artist_key,"
                "inventory_signature,artwork_signature,tag_signature,"
                "track_count,total_size,newest_mtime_ns,"
                "disposition,artist_payload,album_payload,tracks_payload,"
                "review_payload,error,completed_at) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) "
                "ON CONFLICT(generation_id,album_path) DO UPDATE SET "
                "scan_token=excluded.scan_token,"
                "album_key=excluded.album_key,artist_key=excluded.artist_key,"
                "inventory_signature=excluded.inventory_signature,"
                "artwork_signature=excluded.artwork_signature,"
                "tag_signature=excluded.tag_signature,"
                "track_count=excluded.track_count,"
                "total_size=excluded.total_size,"
                "newest_mtime_ns=excluded.newest_mtime_ns,"
                "disposition=excluded.disposition,"
                "artist_payload=excluded.artist_payload,"
                "album_payload=excluded.album_payload,"
                "tracks_payload=excluded.tracks_payload,"
                "review_payload=excluded.review_payload,error=excluded.error,"
                "completed_at=now()",
                (
                    lease.generation_id,
                    row["album_path"],
                    lease.owner_token,
                    row.get("album_key", ""),
                    row.get("artist_key", ""),
                    row["inventory_signature"],
                    row.get("artwork_signature", ""),
                    row.get("tag_signature", ""),
                    int(row.get("track_count", 0)),
                    int(row.get("total_size", 0)),
                    int(row.get("newest_mtime_ns", 0)),
                    row["disposition"],
                    Jsonb(row.get("artist_payload"))
                    if row.get("artist_payload") is not None
                    else None,
                    Jsonb(row.get("album_payload"))
                    if row.get("album_payload") is not None
                    else None,
                    Jsonb(row.get("tracks_payload"))
                    if row.get("tracks_payload") is not None
                    else None,
                    Jsonb(row.get("review_payload"))
                    if row.get("review_payload") is not None
                    else None,
                    row.get("error", ""),
                ),
            )


def observed_album_membership(album):
    return {
        str(path): tuple(album.audio_metadata.get(str(path), (0, 0)))
        for path in album.audio_files
    }


def _membership_moves(added, removed, evidence):
    """Use metadata only to pair uniquely identified paths already added or removed."""
    def candidates(items):
        matches = {}
        for path, facts in items.items():
            identity = evidence(facts)
            if identity is not None:
                matches[identity] = None if identity in matches else path
        return matches

    prior = candidates(removed)
    moves = []
    for identity, path in candidates(added).items():
        if path is not None and (old_path := prior.get(identity)) is not None:
            moves.append(path)
            del added[path]
            del removed[old_path]
    return moves


def _track_move_evidence(facts):
    size, modified = facts
    return (size, modified) if size > 0 and modified > 0 else None


def _album_move_evidence(tracks):
    if not tracks or not all(_track_move_evidence(facts) for facts in tracks.values()):
        return None
    return tuple(sorted((Path(path).name.casefold(), *facts) for path, facts in tracks.items()))


def _membership_changes(published, observed):
    album_added = {path: observed[path] for path in observed.keys() - published.keys()}
    album_removed = {path: published[path] for path in published.keys() - observed.keys()}
    moved = _membership_moves(album_added, album_removed, _album_move_evidence)
    track_added, track_removed = {}, {}
    for path in observed.keys() & published.keys():
        current, prior = observed[path], published[path]
        track_added.update((p, current[p]) for p in current.keys() - prior.keys())
        track_removed.update((p, prior[p]) for p in prior.keys() - current.keys())
    moved.extend(_membership_moves(track_added, track_removed, _track_move_evidence))
    added = len(album_added) + len(track_added)
    removed = len(album_removed) + len(track_removed)
    return {
        "count": added + len(moved) + removed,
        "added": added,
        "moved": len(moved),
        "removed": removed,
        "examples": sorted([*album_added, *track_added, *moved, *album_removed, *track_removed])[:10],
    }


def media_membership_summary(raw, root: Path, observed, *, pending_only=False, scoped=False):
    # The same inventory walk feeds internal manifest validation and this
    # path-only projection. Keep only unresolved Album observations for
    # reconciliation and saved-review updates, including after a restart.
    published, owned, saved = {}, set(), set()
    root_path = str(root)
    prefix = root_path.rstrip(os.sep) + os.sep
    observed = {
        path: tracks for path, tracks in observed.items()
        if path == root_path or path.startswith(prefix)
    }
    if scoped and not observed:
        return {"membership_version": 1, "outstanding": 0, "membership_observations": {},
                "membership": _membership_changes({}, {})}
    for row in raw.execute(
        "SELECT a.path AS album_path,t.path AS track_path,t.file_size,t.file_mtime_ns,"
        " authority.authority AS owner,review.payload_json::jsonb->>'saved' AS review_saved "
        "FROM albums a LEFT JOIN tracks t ON t.album_key=a.album_key "
        "LEFT JOIN catalog_sync_authority authority ON authority.entity_table='albums' "
        " AND authority.entity_key=a.album_key AND authority.authority='windows' "
        "LEFT JOIN cache_entries review ON review.cache_key='webgui:library-review:'||a.album_key "
        " AND review.payload_json::jsonb->>'path'=a.path "
        "WHERE (a.path=%s OR starts_with(a.path,%s)) AND (%s OR a.path=ANY(%s))",
        (root_path, prefix, not scoped, list(observed) if scoped else []),
    ):
        path = row["album_path"]
        members = published.setdefault(path, {})
        if row["track_path"] is not None:
            members[row["track_path"]] = (row["file_size"], row["file_mtime_ns"])
        if row["owner"] == "windows":
            owned.add(path)
        if row["review_saved"] == "true" and observed.get(path) is None:
            saved.add(path)

    physical = {path: tracks for path, tracks in observed.items() if tracks is not None}
    unresolved = {
        path: physical.get(path)
        for path in published.keys() | physical.keys()
        if path not in published or path not in physical
        or published[path].keys() != physical[path].keys()
    }
    visible = _membership_changes(
        {path: tracks for path, tracks in published.items() if path not in saved},
        physical,
    )
    result = {
        "membership_version": 1,
        "outstanding": visible["count"],
        "membership": visible,
        "membership_observations": unresolved,
    }
    if not pending_only:
        local_published = {path: tracks for path, tracks in published.items() if path not in owned}
        local_observed = {
            path: tracks for path, tracks in physical.items()
            if path not in owned and (not owned or path in published)
        }
        result["count"] = _membership_changes(local_published, local_observed)["count"]
        result["examples"] = visible["examples"]
    return result


def _windows_inventory_difference(raw, inventory: str, root: Path, projection, *, include_saved=False, generation=None):
    configured = raw.execute(
        "SELECT 1 FROM catalog_sync_authority WHERE authority='windows' "
        "AND entity_table IN ('artists','albums') LIMIT 1"
    ).fetchone() is not None
    if not configured:
        return ()
    if inventory == "catalog_change_manifest" and generation is None:
        current = raw.execute("SELECT active_generation_id FROM catalog_index_state WHERE singleton=TRUE").fetchone()
        generation = (current or {}).get("active_generation_id")
    if generation:
        observed = sql.SQL(
            "SELECT a.* FROM catalog_generation_albums a JOIN catalog_generations g "
            "ON g.generation_id=a.generation_id AND g.owner_token=a.scan_token "
            "WHERE a.generation_id={generation}"
        ).format(
            generation=sql.Literal(generation),
        )
    else:
        observed = sql.SQL("SELECT * FROM {}").format(sql.Identifier(inventory))
    return raw.execute(
        sql.SQL(
            "WITH observed AS ({observed}), owned AS ("
            " SELECT a.path,a.album_key,a.track_count FROM albums a JOIN catalog_sync_authority authority "
            " ON authority.entity_table='albums' AND authority.entity_key=a.album_key AND authority.authority='windows' "
            " WHERE starts_with(a.path,%s)"
            "), differences(kind,path,signature) AS ("
            " SELECT 'added', o.album_path,o.inventory_signature FROM observed o "
            " WHERE NOT EXISTS (SELECT 1 FROM albums WHERE path=o.album_path) "
            " UNION ALL SELECT 'changed', a.path,'' FROM owned a JOIN observed o ON o.album_path=a.path "
            " LEFT JOIN catalog_change_manifest baseline ON baseline.album_path=a.path "
            " WHERE a.track_count<>o.track_count OR "
            " (baseline.inventory_signature<>o.inventory_signature OR baseline.artwork_signature<>o.artwork_signature) "
            " UNION ALL SELECT 'removed', a.path,COALESCE(baseline.inventory_signature,'') FROM owned a "
            " LEFT JOIN catalog_change_manifest baseline ON baseline.album_path=a.path "
            " WHERE NOT EXISTS (SELECT 1 FROM observed o WHERE o.album_path=a.path) "
            " AND (%s OR NOT EXISTS (SELECT 1 FROM cache_entries review "
            " WHERE review.cache_key='webgui:library-review:'||a.album_key "
            " AND review.payload_json::jsonb->>'path'=a.path "
            " AND review.payload_json::jsonb->>'saved'='true'))"
            ") {projection}"
        ).format(observed=observed, projection=projection),
        (str(root).rstrip("/\\") + os.sep, include_saved),
    )


def windows_inventory_changes(raw, inventory: str, root: Path, *, generation=None) -> dict[str, Any]:
    """Summarize outstanding observations without publishing them as Windows catalog records."""
    rows = _windows_inventory_difference(raw, inventory, root, sql.SQL(
        ", moves AS ("
        " SELECT signature FROM differences WHERE signature<>'' GROUP BY signature "
        " HAVING count(*) FILTER(WHERE kind='added')=1 AND count(*) FILTER(WHERE kind='removed')=1"
        "), ranked AS ("
        " SELECT kind,path,count(*) OVER (PARTITION BY kind) AS total,"
        " row_number() OVER (PARTITION BY kind ORDER BY path) AS position FROM differences"
        ") SELECT kind,path,total,(SELECT count(*) FROM moves) AS moves FROM ranked WHERE position<=5 ORDER BY kind,path"
    ), generation=generation)
    summary = {"windows_added": 0, "windows_changed": 0, "windows_removed": 0,
               "windows_move_pairs": 0, "windows_examples": []}
    for row in rows:
        summary["windows_" + row["kind"]] = int(row["total"])
        summary["windows_move_pairs"] = int(row["moves"])
        summary["windows_examples"].append({"kind": row["kind"], "path": row["path"]})
    return summary


def windows_inventory_paths(raw, root: Path) -> dict[str, set[str]]:
    paths: dict[str, set[str]] = {"added": set(), "changed": set(), "removed": set()}
    for row in _windows_inventory_difference(
        raw, "catalog_change_manifest", root, sql.SQL("SELECT kind,path FROM differences"), include_saved=True,
    ):
        if row["kind"] != "changed":
            paths[row["kind"]].add(str(row["path"]))
    # Same-count track renames can occur before an imported Album has a
    # content manifest. The path comparison still supplies its Apply scope.
    for row in raw.execute(
        "SELECT a.path FROM catalog_index_state state "
        "CROSS JOIN LATERAL jsonb_each(state.change_summary->'membership_observations') observed "
        "JOIN albums a ON a.path=observed.key "
        "JOIN catalog_sync_authority authority ON authority.entity_table='albums' "
        " AND authority.entity_key=a.album_key AND authority.authority='windows' "
        "WHERE state.singleton=TRUE AND jsonb_typeof(observed.value)='object' "
        " AND starts_with(a.path,%s)",
        (str(root).rstrip(os.sep) + os.sep,),
    ):
        paths["changed"].add(row["path"])
    return paths


def accept_windows_inventory(raw, paths):
    if paths:
        raw.execute(
            "UPDATE catalog_change_manifest baseline SET inventory_signature=observed.inventory_signature,"
            " artwork_signature=observed.artwork_signature,tag_signature=observed.tag_signature,"
            " track_count=observed.track_count,total_size=observed.total_size,newest_mtime_ns=observed.newest_mtime_ns,"
            " last_seen_generation=observed.generation_id,updated_at=now() "
            " FROM catalog_generation_albums observed JOIN catalog_index_state state "
            " ON state.active_generation_id=observed.generation_id JOIN catalog_generations g "
            " ON g.generation_id=observed.generation_id AND g.owner_token=observed.scan_token "
            " WHERE observed.album_path=baseline.album_path AND observed.album_path=ANY(%s)",
            (sorted(paths),),
        )


def update_change_summary(database, summary: Mapping[str, Any]):
    with closing(database.connect()) as db, db:
        db.raw.execute(
            "UPDATE catalog_index_state SET change_summary=%s,updated_at=now() "
            "WHERE singleton=TRUE",
            (Jsonb(dict(summary)),),
        )


def change_summary(database) -> dict[str, Any]:
    with closing(database.connect()) as db:
        row = db.raw.execute(
            "SELECT change_summary,catalog_state,active_generation_id,"
            "maintenance_generation_id FROM catalog_index_state "
            "WHERE singleton=TRUE"
        ).fetchone()
    if row is None:
        return {
            "count": 0,
            "added": 0,
            "changed": 0,
            "moved": 0,
            "removed": 0,
            "examples": [],
            "catalog_state": "initializing",
        }
    summary = dict(row["change_summary"] or {})
    summary.pop("membership_observations", None)
    if summary.get("membership_version") != 1:
        # Previous versions persisted content deltas in the notification.
        summary["outstanding"] = 0
    summary.update(
        catalog_state=str(row["catalog_state"]),
        active_generation_id=str(row["active_generation_id"] or ""),
        maintenance_generation_id=str(row["maintenance_generation_id"] or ""),
    )
    return summary


def status(database) -> dict[str, Any]:
    summary = change_summary(database)
    generation_id = summary.get("maintenance_generation_id") or summary.get(
        "active_generation_id"
    )
    if not generation_id:
        return summary
    with closing(database.connect()) as db:
        row = db.raw.execute(
            "SELECT generation_id,mode,state,phase,discovered_albums,"
            "completed_albums,changed_albums,unchanged_albums,removed_albums,"
            "error_count,current_path,error,timings,created_at,updated_at,published_at "
            "FROM catalog_generations WHERE generation_id=%s",
            (generation_id,),
        ).fetchone()
    if row is not None:
        summary["generation"] = dict(row)
    return summary


def finish(database, lease: GenerationLease, state: str, error: str = ""):
    if state not in {"cancelled", "failed", "abandoned"}:
        raise ValueError("Invalid terminal generation state")
    with closing(database.connect()) as db, db:
        updated = db.raw.execute(
            "UPDATE catalog_generations SET state=%s,phase=%s,current_path='',"
            "error=%s,updated_at=now() "
            "WHERE generation_id=%s AND owner_token=%s "
            "AND state IN ('building','validating','publishing')",
            (state, state, error[:2000], lease.generation_id, lease.owner_token),
        ).rowcount
        if updated:
            db.raw.execute(
                "UPDATE catalog_index_state SET maintenance_generation_id='',"
                "catalog_state=CASE WHEN active_generation_id='' "
                "THEN 'failed' ELSE 'ready' END,updated_at=now() "
                "WHERE singleton=TRUE AND maintenance_generation_id=%s",
                (lease.generation_id,),
            )


def json_text(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))
