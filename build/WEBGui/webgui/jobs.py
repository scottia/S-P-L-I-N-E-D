"""PostgreSQL-backed staged work and recoverable browser decisions."""

from __future__ import annotations

from contextlib import closing
from contextvars import Context
from pathlib import Path
from uuid import uuid4
import json
import threading

from psycopg.types.json import Jsonb
import splined as core
from interaction.status import use_adapter
from webgui import index_coordinator as indexer
from webgui.comp_report_policy import active_policy_revision, comp_report_policy


TERMINAL_STATES = {"done", "failed", "cancelled"}


def album_search_retry_notice(event, payload):
    if event == "activity" and payload.get("category") == "authority" and payload.get("source") == "musicbrainz":
        if payload.get("state") in ("retry", "recovered"):
            return payload["message"]
        if payload.get("state") in ("searching", "renewed"):
            return "Searching MusicBrainz…"
        if payload.get("state") == "done":
            return ""
    return None


class AlbumSearchActivity:
    """Progress and cooperative cancellation for one session's direct request."""

    def __init__(self, preview=None):
        self.message = None
        self.preview = preview
        self.stop_event = threading.Event()

    def emit(self, event, payload):
        notice = album_search_retry_notice(event, payload)
        if notice is not None:
            self.message = notice

    def cancelled(self):
        return self.stop_event.is_set()


class ScanPreview:
    """In-flight display only. Do not write preview items to jobs or prompts."""

    def __init__(self, job_id, services):
        self.job_id = job_id
        self.services = services
        self.lock = threading.Lock()
        self.album_id = None
        self.position = None
        self.active = []
        self.images = []
        self.available = {}

    def begin(self, album_id, position):
        with self.lock:
            self.album_id = album_id
            self.position = position
            self.active.clear()
            self.images.clear()
            self.available.clear()

    def start(self, source):
        with self.lock:
            self.active.append(source)

    def finish(self, source, path=None, *, candidate=None):
        # Use the same session handle as the final result. A preview failure
        # must never reject a download or affect ordering and eligibility.
        image = None
        if path is not None:
            try:
                image = self.services.catalog.image(path)
            except Exception:
                pass
        with self.lock:
            if source in self.active:
                self.active.remove(source)
            if image and all(item["image"] != image for item in self.images):
                # Download metadata only. Ranking, policy and write authority
                # are supplied exclusively by the completed result or prompt.
                if candidate:
                    if len(self.available) >= 50 and image not in self.available:
                        self.available.pop(next(iter(self.available)))
                    self.available.setdefault(image, dict(
                        source=source, image=image, kind="cover", width=candidate.width,
                        height=candidate.height, format=candidate.format))
                self.images.append({"source": source, "image": image})
                self.images = self.images[-8:]

    def attach(self, row):
        if row["id"] != self.job_id or row["state"] != "running":
            return
        progress = row["progress"]
        snapshot = self.snapshot(progress.get("completed"))
        if snapshot:
            progress["scan_preview"] = snapshot

    def snapshot(self, position):
        with self.lock:
            if self.album_id and self.position == position:
                return {
                    "album_id": self.album_id,
                    "sources": list(dict.fromkeys(self.active)),
                    "images": list(self.images),
                    "available": list(self.available.values()),
                }


class JobAdapter:
    def __init__(self, queue, job_id, kind=""):
        self.queue = queue
        self.id = job_id
        self.kind = kind
        self.events = []
        self.current = {}
        self.context = {}
        self.preview = ScanPreview(job_id, queue.services) if kind == "scan" else None

    def emit(self, event, payload):
        payload = dict(payload)
        if event in {"candidates", "musicbrainz_existing"}:
            for item in payload.get("items", []):
                if item.get("path"):
                    item["image"] = self.queue.services.catalog.image(
                        Path(item["path"])
                    )
        self.current[event] = payload
        self.events.append({"event": event, "data": payload})
        self.events = self.events[-30:]
        progress = {"events": self.events, "current": self.current}
        if self.kind in {"scan", "comp"}:
            notice = album_search_retry_notice(event, payload)
            if notice is not None:
                subject = self.context.get("track_title") or self.context.get("album")
                progress["message"] = " · ".join(filter(None, [notice or "Searching artwork sources", subject]))
            elif (self.kind == "comp" and event == "activity" and payload.get("category") == "provider"
                  and payload.get("source") == "candidates" and payload.get("message")):
                progress["message"] = payload["message"]
        self.progress(progress)

    def progress(self, value):
        if self.preview and "completed" in value:
            self.preview.begin(self.context.get("album_id"), value["completed"])
        with closing(self.queue.db.connect()) as db, db:
            db.raw.execute(
                "UPDATE web_jobs SET progress=progress || %s,updated_at=now() WHERE id=%s",
                (Jsonb(value), self.id),
            )
        if value.get("message"):
            self.queue.audit_job(
                self.id,
                "job-progress",
                stage="progress",
                details={
                    key: value[key]
                    for key in ("message", "completed", "total")
                    if key in value
                },
            )

    def cancelled(self):
        # A container shutdown must leave a running catalog generation and its
        # durable job claim recoverable. A distinct interruption unwinds the
        # worker without terminally cancelling the generation or pausing its
        # job; the next process can then reclaim both. Other interactive/write
        # work retains the existing orderly-pause behavior.
        if self.kind == "index" and self.queue.stopped.is_set():
            raise indexer.GenerationInterrupted()
        return self.queue.cancel_requested(self.id)

    def read(self, prompt, context):
        nonce = uuid4().hex
        context = {**self.context, **context}
        if context.get("kind") == "batch-summary":
            return "exit"
        self.progress({"prompt": {"nonce": nonce, "label": prompt, "context": context}})
        with closing(self.queue.db.connect()) as db, db:
            db.execute(
                "UPDATE web_jobs SET state='waiting',decision=NULL,updated_at=now() WHERE id=? AND state='running'",
                (self.id,),
            )
        self.queue.audit_job(
            self.id,
            "job-transition",
            stage=str(context.get("kind") or "decision"),
            state_from="running",
            state_to="waiting",
            request_status="waiting",
        )
        check_embeds = self.kind == "scan"
        while not self.cancelled():
            with closing(self.queue.db.connect()) as db, db:
                row = db.execute(
                    "SELECT decision FROM web_jobs WHERE id=?", (self.id,)
                ).fetchone()
                if row and row["decision"] and row["decision"].get("nonce") == nonce:
                    value = str(row["decision"].get("value", ""))
                    try:
                        selected = json.loads(value)
                    except (TypeError, ValueError):
                        selected = None
                    artwork = selected.get("artwork") if isinstance(selected, dict) else None
                    if isinstance(artwork, dict) and artwork.get("prepared_id"):
                        self.progress(
                            {
                                "prepared_comp": {
                                    "prepared_id": str(artwork.get("prepared_id", "")),
                                    "sha256": str(artwork.get("prepared_sha256", "")),
                                    "album_id": str(self.context.get("album_id", "")),
                                    "track_key": str(self.context.get("track_key", "")),
                                    "artist_id": str(self.context.get("scope_artist_id", "")),
                                }
                            }
                        )
                    db.execute(
                        "UPDATE web_jobs SET state='running',decision=NULL,progress=progress - 'prompt',updated_at=now() WHERE id=?",
                        (self.id,),
                    )
                    self.queue.audit_job(
                        self.id,
                        "job-transition",
                        stage=str(context.get("kind") or "decision"),
                        state_from="waiting",
                        state_to="running",
                        request_status="accepted",
                    )
                    return value
            # The scan owns this worker until the operator answers. Service
            # only explicit single-album embeds while its prompt stays parked.
            if self.kind == "scan" and (check_embeds or self.queue.wake.is_set()):
                check_embeds = False
                self.queue.wake.clear()
                try:
                    album = self.queue.claim(immediate_only=True)
                except Exception:
                    self.queue.wake.set()
                else:
                    if album:
                        # Isolate the adapter, keeping the same worker, lease
                        # and reentrant runtime guards. Never consume the nonce.
                        Context().run(self.queue._execute, album)
                        self.queue.wake.set()
                        continue
            self.queue.stopped.wait(0.25)
        raise core.InteractionCancelled()


class JobQueue:
    def __init__(self, services):
        self.services = services
        self.db = services.runtime.database
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.probe_wake = threading.Event()
        self.control_lock = threading.Lock()
        self.scan_preview = None
        self.active_index_kind = ""
        self.pause_after_album = False
        self.pause_all_albums = False
        self.lease = self.db.connect()
        acquired = self.lease.execute(
            "SELECT pg_try_advisory_lock(hashtextextended(current_schema() || ':splined-web-worker',0))"
        ).fetchone()[0]
        self.lease.commit()
        if not acquired:
            self.lease.close()
            raise ValueError("Another WebGUI worker already owns this catalog")
        with closing(self.db.connect()) as db, db:
            # Owning the process-wide worker lock proves the prior WebGUI
            # worker is gone; expire its generation lease for checkpointed
            # recovery instead of failing or duplicating the index.
            db.raw.execute(
                "UPDATE catalog_generations SET lease_expires_at=now(),"
                "phase='recovering',updated_at=now() WHERE backend='postgresql' "
                "AND state IN ('building','validating','publishing')"
            )
            # COMP review is interactive, track-scoped browser work rather
            # than a durable embedding queue.  Never resume or retain it
            # across a server lifecycle: authority/candidate state must be
            # rebuilt from the current Artist report and selected track.
            comp_rows = list(
                db.execute(
                    "SELECT progress FROM web_jobs WHERE kind='comp'"
                )
            )
            db.execute("DELETE FROM web_jobs WHERE kind='comp'")
            # Durable non-COMP writes resume only after an explicit operator
            # action. Album staging and its prepared snapshots remain intact.
            # A queued scan is also interactive: leaving it queued across a
            # restart can replay an old Artist batch before the operator's
            # next explicit LAUNCH and hide the current review prompt.
            db.execute(
                "UPDATE web_jobs SET state='paused',decision=NULL,error='Interrupted by server restart',updated_at=now() "
                "WHERE kind NOT IN ('comp','index') AND (state IN ('running','waiting') "
                "OR (kind='scan' AND state='queued'))"
            )
            db.execute(
                "UPDATE web_jobs SET state='queued',decision=NULL,progress=progress - 'catalog_snapshot',"
                "error='Recovering interrupted catalog generation',updated_at=now() "
                "WHERE kind='index' AND state IN ('running','waiting')"
            )
            # Reconcile already verified batches left by an earlier worker.
            completed = self._retire_completed_batch(db)
        self._release_snapshots(completed)
        for row in comp_rows:
            prepared = row["progress"].get("prepared_comp", {})
            if isinstance(prepared, dict):
                self.services._remove_prepared_comp(prepared.get("prepared_id", ""))
        self.thread = threading.Thread(
            target=self.run, name="splined-web-worker", daemon=True
        )
        self.thread.start()

    def close(self):
        self.stopped.set()
        self.wake.set()
        self.probe_wake.set()
        self.thread.join(timeout=15)

    def audit_job(
        self,
        job_id,
        action,
        *,
        stage="",
        details=None,
        state_from="",
        state_to="",
        request_status="",
        severity="info",
        error="",
        raw=None,
        job=None,
        defer_fallback=False,
    ):
        try:
            row = job
            if row is None:
                with closing(self.db.connect()) as db:
                    row = db.execute(
                        "SELECT kind,payload FROM web_jobs WHERE id=?", (job_id,)
                    ).fetchone()
            payload = row["payload"] if row else {}
            correlation = payload.get("_audit", {}) if isinstance(payload, dict) else {}
            scope = {
                key: payload.get(key)
                for key in ("artist_id", "album_id", "track_key")
                if payload.get(key)
            }
            if not scope and len(payload.get("track_keys") or []) == 1:
                scope["track_key"] = payload["track_keys"][0]
            audit = (
                self.services.audit_in_transaction
                if raw is not None
                else self.services.audit
            )
            arguments = (
                action,
                row["kind"] if row else "job",
                details or {},
            )
            if raw is not None:
                arguments = (raw, *arguments)
            options = {"defer_fallback": True} if raw is not None and defer_fallback else {}
            return audit(
                *arguments,
                severity=severity,
                action_id=str(correlation.get("action_id") or ""),
                trace_id=str(correlation.get("trace_id") or ""),
                job_id=job_id,
                scope=scope,
                stage=stage,
                request_status=request_status,
                state_from=state_from,
                state_to=state_to,
                error=error,
                **options,
            )
        except Exception as audit_error:
            core.runtime_log(
                "warning",
                "webgui.job audit unavailable "
                + core._redact_log_message(str(audit_error)),
            )

    def list(self):
        with closing(self.db.connect()) as db:
            # Materialize the bounded history while the connection is held.
            # Avoid psycopg's per-row __next__ pipeline check on every poll.
            rows = db.execute(
                "SELECT *, xmin::text AS revision FROM web_jobs WHERE "
                "state NOT IN ('done','failed','cancelled') "
                "OR (kind='embed-album' AND progress->>'exited' IS DISTINCT FROM 'true' "
                "AND (state='failed' OR (state='done' AND payload->>'embed_now' IS DISTINCT FROM 'true'))) "
                "OR id IN (SELECT id FROM web_jobs ORDER BY created_at DESC LIMIT 200) "
                "ORDER BY created_at DESC"
            ).fetchall()
        preview = getattr(self, "scan_preview", None)
        for row in rows:
            if preview is not None and row["kind"] == "scan":
                preview.attach(row)
            if row["kind"] == "embed-album" and not row["progress"].get("exited") and not (
                row["payload"].get("embed_now") and row["state"] == "done"
            ):
                row["payload"] = self.services.staged_album_status(row["payload"])
            row["created_at"] = row["created_at"].isoformat()
            row["updated_at"] = row["updated_at"].isoformat()
        return rows

    def has_unfinished_jobs(self):
        with closing(self.db.connect()) as db:
            return db.execute(
                "SELECT 1 FROM web_jobs WHERE state NOT IN ('done','failed','cancelled') LIMIT 1"
            ).fetchone() is not None

    def find_live_album_job(self, album_id):
        if not isinstance(album_id, str) or not album_id:
            return None
        with closing(self.db.connect()) as db:
            return db.execute(
                "SELECT id FROM web_jobs WHERE kind='embed-album' AND payload->>'album_id'=? "
                "AND state NOT IN ('done','failed','cancelled') ORDER BY created_at DESC LIMIT 1",
                (album_id,),
            ).fetchone()

    def diagnose_staged_album(self, job_id, revision):
        # xmin identifies the committed row version, including progress and
        # payload changes. No lock or database session spans artwork I/O.
        with closing(self.db.connect()) as db:
            row = db.execute(
                "SELECT payload FROM web_jobs WHERE id=? AND kind='embed-album' AND xmin::text=?",
                (job_id, revision),
            ).fetchone()
        if row is None:
            return None
        settings = self.services.runtime.cfg
        result = self.services.staged_album_diagnostic(row["payload"])
        with closing(self.db.connect()) as db:
            current = db.execute(
                "SELECT 1 FROM web_jobs WHERE id=? AND kind='embed-album' AND xmin::text=?",
                (job_id, revision),
            ).fetchone()
        if current is None or self.services.runtime.cfg is not settings:
            return None
        return result

    def control_state(self):
        with self.control_lock:
            return {
                "pause_after_album": self.pause_after_album,
                "pause_all_albums": self.pause_all_albums,
            }

    def index_probe_state(self):
        """Return the most recent manifest probe without starting filesystem work."""
        with closing(self.db.connect()) as db:
            row = db.execute(
                "SELECT id,state FROM web_jobs WHERE kind='index-probe' "
                "ORDER BY created_at DESC,id DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row is not None else None


    def cancel_requested(self, job_id):
        if self.stopped.is_set():
            return True
        with closing(self.db.connect()) as db:
            row = db.execute(
                "SELECT kind,state FROM web_jobs WHERE id=?", (job_id,)
            ).fetchone()
        if not row or row["state"] in {"cancelled", "paused"}:
            return True
        with self.control_lock:
            return row["kind"] == "embed-album" and self.pause_all_albums

    def enqueue(self, kind, payload, *, staged=False):
        if kind not in {"embed-album", "comp", "index", "index-probe", "scan"}:
            raise ValueError("Unknown work type")
        if not isinstance(payload, dict):
            raise ValueError("Invalid work request")
        payload = dict(payload)
        # Only enqueue_comp_batch can assign the scope for shared evidence.
        if kind == "comp":
            payload.pop("comp_review_id", None)
        payload.setdefault("library_root", str(self.services.runtime.music))
        job_id = uuid4().hex
        with closing(self.db.connect()) as db, db:
            if kind in {"index", "index-probe"}:
                db.raw.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    ("index:catalog",),
                )
                active_kinds = ["index", "index-probe"] if kind == "index-probe" else ["index"]
                active = db.raw.execute(
                    "SELECT id,state,payload,kind FROM web_jobs "
                    "WHERE kind=ANY(%s) "
                    "AND state IN ('queued','running','waiting') "
                    "ORDER BY created_at LIMIT 1",
                    (active_kinds,),
                ).fetchone()
                if active:
                    correlation = payload.get("_audit", {})
                    self.services.audit(
                        "job-deduplicated", kind,
                        {
                            "already_queued": True,
                            "requested_mode": payload.get("mode", "incremental"),
                            "active_mode": active["payload"].get("mode", "incremental"),
                            "active_kind": active["kind"],
                        },
                        action_id=str(correlation.get("action_id") or ""),
                        trace_id=str(correlation.get("trace_id") or ""),
                        job_id=active["id"], stage="queue", request_status="existing",
                    )
                    return {
                        "id": active["id"],
                        "already_queued": True,
                        "state": active["state"],
                    }
            if kind == "scan":
                # Browser scans are interactive and the single worker cannot
                # advance a second scan while the current one is waiting for a
                # decision.  Return the active review instead of accumulating
                # an invisible queue and moving the browser away from the only
                # prompt that can unblock it.
                db.raw.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    ("scan:interactive",),
                )
                active = db.raw.execute(
                    "SELECT id,state,payload FROM web_jobs "
                    "WHERE kind='scan' AND state IN ('waiting','running','queued') "
                    "ORDER BY CASE state WHEN 'waiting' THEN 0 WHEN 'running' THEN 1 ELSE 2 END,created_at "
                    "LIMIT 1"
                ).fetchone()
                if active:
                    correlation = payload.get("_audit", {})
                    scope = {"artist_id": payload.get("artist_id", "")}
                    self.services.audit(
                        "job-deduplicated",
                        kind,
                        {
                            "already_queued": True,
                            "blocking_state": active["state"],
                            "requested_albums": len(payload.get("album_ids") or []),
                        },
                        action_id=str(correlation.get("action_id") or ""),
                        trace_id=str(correlation.get("trace_id") or ""),
                        job_id=active["id"],
                        scope={key: value for key, value in scope.items() if value},
                        stage="queue",
                        request_status="existing",
                    )
                    return {
                        "id": active["id"],
                        "already_queued": True,
                        "state": active["state"],
                    }
            if payload.get("album_id"):
                db.raw.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    (kind + ":" + str(payload["album_id"]),),
                )
                active = db.raw.execute(
                    "SELECT id,payload FROM web_jobs WHERE kind=%s AND payload->>'album_id'=%s AND state NOT IN ('done','failed','cancelled') ORDER BY created_at",
                    (kind, str(payload["album_id"])),
                ).fetchall()
                for old in active:
                    if kind != "comp" or (
                        old["payload"].get("artist_id") == payload.get("artist_id")
                        and old["payload"].get("track_keys") == payload.get("track_keys")
                        and old["payload"].get("local_matches") == payload.get("local_matches")
                    ):
                        correlation = payload.get("_audit", {})
                        self.services.audit(
                            "job-deduplicated",
                            kind,
                            {"already_queued": True},
                            action_id=str(correlation.get("action_id") or ""),
                            trace_id=str(correlation.get("trace_id") or ""),
                            job_id=old["id"],
                            scope={"album_id": payload.get("album_id", "")},
                            stage="queue",
                            request_status="existing",
                        )
                        return {"id": old["id"], "already_queued": True}
            db.raw.execute(
                "INSERT INTO web_jobs(id,kind,state,payload) VALUES(%s,%s,%s,%s)",
                (job_id, kind, "staged" if staged else "queued", Jsonb(payload)),
            )
            # Staging is an immutable future embed decision, not cancellation
            # authority for an interactive Artist scan. The scan keeps its
            # current nonce and advances through the remaining selected
            # Albums. Only an explicit single-album embed can run during
            # the wait. Ordinary staged work still needs Start.
            self.audit_job(
                job_id,
                "job-transition",
                stage="queue",
                state_to="staged" if staged else "queued",
                request_status="queued",
                raw=db.raw,
                job={"kind": kind, "payload": payload},
            )
        (self.probe_wake if kind == "index-probe" else self.wake).set()
        return {"id": job_id, "state": "staged" if staged else "queued"}

    def enqueue_comp_batch(self, payloads):
        """Atomically queue every Album in one Artist COMP report launch."""
        if not isinstance(payloads, list) or not payloads:
            raise ValueError("Choose explicit Artist COMP albums")
        prepared = []
        pinned_policy = comp_report_policy()
        pinned_revision = active_policy_revision()
        review_id = uuid4().hex
        for payload in payloads:
            if not isinstance(payload, dict):
                raise ValueError("Invalid Artist COMP work request")
            item = dict(payload)
            item.setdefault("library_root", str(self.services.runtime.music))
            item["comp_report_policy"] = pinned_policy
            item["comp_report_policy_revision"] = pinned_revision
            item["comp_review_id"] = review_id
            prepared.append(item)

        results = []
        with closing(self.db.connect()) as db, db:
            for payload in prepared:
                album_id = str(payload.get("album_id", ""))
                db.raw.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    ("comp:" + album_id,),
                )
                active = db.raw.execute(
                    "SELECT id,state,payload FROM web_jobs WHERE kind='comp' "
                    "AND payload->>'album_id'=%s "
                    "AND state NOT IN ('done','failed','cancelled') "
                    "ORDER BY created_at",
                    (album_id,),
                ).fetchall()
                old = next(
                    (
                        row for row in active
                        if row["payload"].get("artist_id") == payload.get("artist_id")
                        and row["payload"].get("track_keys") == payload.get("track_keys")
                        and row["payload"].get("local_matches") == payload.get("local_matches")
                    ),
                    None,
                )
                if old:
                    results.append({
                        "id": old["id"],
                        "state": old["state"],
                        "already_queued": True,
                        "payload": payload,
                    })
                    continue
                job_id = uuid4().hex
                db.raw.execute(
                    "INSERT INTO web_jobs(id,kind,state,payload,created_at,updated_at) "
                    "VALUES(%s,'comp','queued',%s,clock_timestamp(),clock_timestamp())",
                    (job_id, Jsonb(payload)),
                )
                self.audit_job(
                    job_id,
                    "job-transition",
                    stage="queue",
                    details={"batch": True, "batch_size": len(prepared)},
                    state_to="queued",
                    request_status="queued",
                    raw=db.raw,
                    job={"kind": "comp", "payload": payload},
                )
                results.append({
                    "id": job_id,
                    "state": "queued",
                    "already_queued": False,
                    "payload": payload,
                })

        if any(not result["already_queued"] for result in results):
            self.wake.set()
        for result in results:
            if result["already_queued"]:
                correlation = result["payload"].get("_audit", {})
                self.services.audit(
                    "job-deduplicated",
                    "comp",
                    {"already_queued": True, "batch": True},
                    action_id=str(correlation.get("action_id") or ""),
                    trace_id=str(correlation.get("trace_id") or ""),
                    job_id=result["id"],
                    scope={"album_id": result["payload"].get("album_id", "")},
                    stage="queue",
                    request_status="existing",
                )
        return {
            "id": results[0]["id"],
            "ids": [result["id"] for result in results],
            "jobs": [
                {
                    "id": result["id"],
                    "state": result["state"],
                    "already_queued": result["already_queued"],
                }
                for result in results
            ],
        }

    @staticmethod
    def _retire_completed_batch(db):
        # Serialize the last write with concurrent exits. Keep verification
        # receipts for polling clients, releasing only the prepared snapshots.
        db.raw.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(current_schema() || ':embed-batch',0))"
        )
        rows = db.raw.execute("""
            UPDATE web_jobs SET progress=progress || '{"exited":true}'::jsonb
            WHERE kind='embed-album' AND payload->>'embed_now' IS DISTINCT FROM 'true'
              AND progress->>'exited' IS DISTINCT FROM 'true' AND state='done'
              AND result->'verified'='true'::jsonb AND result->'tracks'=payload->'tracks'
              AND NOT EXISTS (
                SELECT 1 FROM web_jobs pending
                WHERE pending.kind='embed-album' AND pending.payload->>'embed_now' IS DISTINCT FROM 'true'
                  AND pending.progress->>'exited' IS DISTINCT FROM 'true'
                  AND pending.state NOT IN ('done','cancelled')
              )
            RETURNING payload
        """).fetchall()
        return [row["payload"] for row in rows]

    def _release_snapshots(self, payloads):
        for payload in payloads:
            try:
                self.services.remove_staged_artwork(payload)
            except OSError:
                core.runtime_log("warning", "Could not remove staged artwork for Album " + str(payload.get("album_id")))

    def action(self, action, job_id=None, value=None, nonce=None, kind=None):
        kind = str(kind or "").strip()
        if kind and kind not in {
            "embed-album",
            "comp",
            "index",
            "index-probe",
            "scan",
        }:
            raise ValueError("Unknown work type")
        if action in {"pause-after", "resume-queue", "pause-all", "resume-all"}:
            if kind != "embed-album":
                raise ValueError("Album queue controls require embed-album scope")
            if action == "pause-after":
                with self.control_lock:
                    self.pause_after_album = True
            elif action == "resume-queue":
                with self.control_lock:
                    self.pause_after_album = False
            elif action == "pause-all":
                with self.control_lock:
                    self.pause_all_albums = True
            else:
                with self.control_lock:
                    self.pause_all_albums = False
                with closing(self.db.connect()) as db, db:
                    db.execute(
                        "UPDATE web_jobs SET state='queued',decision=NULL,"
                        "progress=progress-'prompt',error='',updated_at=now() "
                        "WHERE state='paused' AND kind='embed-album'"
                    )
            self.wake.set()
            return {"ok": True, **self.control_state()}

        retry_row = None
        if action == "retry" and job_id:
            with closing(self.db.connect()) as db:
                retry_row = db.execute(
                    "SELECT kind,state,payload,progress FROM web_jobs WHERE id=?", (job_id,)
                ).fetchone()
            if retry_row and retry_row["kind"] == "embed-album":
                if retry_row["progress"].get("exited") or retry_row["state"] not in {"paused", "failed"}:
                    raise ValueError("This Album job is no longer awaiting retry")
                try:
                    self.services.validate_staged_album(retry_row["payload"])
                except (OSError, ValueError) as error:
                    with closing(self.db.connect()) as db, db:
                        db.execute(
                            "UPDATE web_jobs SET state='failed',error=?,updated_at=now() "
                            "WHERE id=? AND state IN ('failed','paused') AND progress->>'exited' IS DISTINCT FROM 'true'",
                            (str(error), job_id),
                        )
                    if isinstance(error, OSError):
                        raise ValueError("Cannot read the staged Album. Check the files before retrying.") from error
                    raise

        cleanup_payloads = []
        with closing(self.db.connect()) as db, db:
            if action == "start":
                if kind:
                    if kind == "embed-album":
                        staged = list(
                            db.execute(
                                "SELECT id,payload FROM web_jobs "
                                "WHERE state='staged' AND kind='embed-album' "
                                "ORDER BY created_at"
                            )
                        )
                        for item in staged:
                            try:
                                self.services.validate_staged_album(item["payload"])
                            except (OSError, ValueError) as error:
                                db.execute(
                                    "UPDATE web_jobs SET state='failed',error=?,updated_at=now() WHERE id=? AND state='staged'",
                                    (str(error), item["id"]),
                                )
                            else:
                                db.execute(
                                    "UPDATE web_jobs SET state='queued',decision=NULL,progress=progress-'prompt',"
                                    "error='',updated_at=now() WHERE id=? AND state='staged'",
                                    (item["id"],),
                                )
                    else:
                        db.execute(
                            "UPDATE web_jobs SET state='queued',decision=NULL,progress=progress-'prompt',"
                            "error='',updated_at=now() WHERE state='staged' AND kind=?",
                            (kind,),
                        )
                else:
                    staged = list(
                        db.execute(
                            "SELECT id,payload FROM web_jobs "
                            "WHERE state='staged' AND kind='embed-album' "
                            "ORDER BY created_at"
                        )
                    )
                    for item in staged:
                        try:
                            self.services.validate_staged_album(item["payload"])
                        except (OSError, ValueError) as error:
                            db.execute(
                                "UPDATE web_jobs SET state='failed',error=?,updated_at=now() WHERE id=? AND state='staged'",
                                (str(error), item["id"]),
                            )
                        else:
                            db.execute(
                                "UPDATE web_jobs SET state='queued',decision=NULL,progress=progress-'prompt',"
                                "error='',updated_at=now() WHERE id=? AND state='staged'",
                                (item["id"],),
                            )
                    db.execute(
                        "UPDATE web_jobs SET state='queued',decision=NULL,progress=progress-'prompt',"
                        "error='',updated_at=now() WHERE state='staged' AND kind<>'embed-album'"
                    )
            elif action == "decision":
                result = db.raw.execute(
                    "UPDATE web_jobs SET decision=%s,updated_at=now() "
                    "WHERE id=%s AND state='waiting' AND decision IS NULL "
                    "AND progress->'prompt'->>'nonce'=%s",
                    (Jsonb({"nonce": nonce, "value": str(value)}), job_id, nonce),
                )
                if not result.rowcount:
                    raise ValueError("This decision is no longer current")
            elif action == "retry":
                if retry_row and retry_row["kind"] == "embed-album":
                    # Serialize with enqueue. Never replay an older snapshot
                    # after the owner has staged a new cover for this album.
                    album_id = retry_row["payload"]["album_id"]
                    db.raw.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("embed-album:" + album_id,),
                    )
                    if db.execute(
                        "SELECT 1 FROM web_jobs WHERE kind='embed-album' AND payload->>'album_id'=? "
                        "AND created_at > (SELECT created_at FROM web_jobs WHERE id=?) LIMIT 1",
                        (album_id, job_id),
                    ).fetchone():
                        raise ValueError("A newer Album selection exists. Exit this earlier job.")
                db.execute(
                    "UPDATE web_jobs SET state='queued',decision=NULL,"
                    "progress=CASE WHEN state='failed' THEN progress-'prompt'-'completed'-'message' "
                    "ELSE progress-'prompt'-'manual_pause' END,"
                    "error='',updated_at=now() WHERE id=? AND state IN ('failed','paused') "
                    "AND progress->>'exited' IS DISTINCT FROM 'true'",
                    (job_id,),
                )
            elif action in {"pause", "cancel"}:
                state = "paused" if action == "pause" else "cancelled"
                if job_id and action == "pause":
                    db.execute(
                        "UPDATE web_jobs SET state='paused',updated_at=now(),"
                        "progress=CASE WHEN kind='embed-album' THEN progress || jsonb_build_object('manual_pause',true) "
                        "ELSE progress END WHERE id=? AND state IN ('queued','running','waiting','staged')",
                        (job_id,),
                    )
                elif job_id:
                    db.execute(
                        "UPDATE web_jobs SET state=?,updated_at=now() WHERE id=? AND state NOT IN ('done','failed','cancelled')",
                        (state, job_id),
                    )
                elif kind:
                    db.execute(
                        "UPDATE web_jobs SET state=?,updated_at=now() "
                        "WHERE state NOT IN ('done','failed','cancelled') AND kind=?",
                        (state, kind),
                    )
                else:
                    db.execute(
                        "UPDATE web_jobs SET state=?,updated_at=now() WHERE state NOT IN ('done','failed','cancelled')",
                        (state,),
                    )
            elif action in {"exit-album", "exit-errors", "remove-paused"}:
                # Limit bulk actions to the rows the operator saw. Recheck
                # state atomically so a resumed or retried job keeps its files.
                individual = action == "exit-album"
                ids = [job_id] if individual else value
                if (not individual and kind != "embed-album") or not (
                    isinstance(ids, list) and ids and all(isinstance(i, str) and i for i in ids)
                ):
                    raise ValueError("Choose staged Albums")
                if action == "remove-paused":
                    rows = db.raw.execute(
                        "DELETE FROM web_jobs WHERE id=ANY(%s) AND kind='embed-album' AND state='paused' "
                        "AND payload->>'embed_now' IS DISTINCT FROM 'true' AND progress->>'manual_pause'='true' "
                        "RETURNING payload", (ids,),
                    ).fetchall()
                else:
                    rows = db.raw.execute(
                        "UPDATE web_jobs SET progress=progress || jsonb_build_object('exited',true) "
                        "WHERE id=ANY(%s) AND kind='embed-album' AND state='failed' "
                        "AND (%s OR payload->>'embed_now' IS DISTINCT FROM 'true') "
                        "AND progress->>'exited' IS DISTINCT FROM 'true' RETURNING payload",
                        (ids, individual),
                    ).fetchall()
                if individual and not rows:
                    raise ValueError("This Album is no longer awaiting error review")
                cleanup_payloads.extend(row["payload"] for row in rows)
            elif action == "remove":
                if not job_id:
                    raise ValueError("Choose a job")
                row = db.execute(
                    "SELECT kind,state,payload FROM web_jobs WHERE id=? FOR UPDATE", (job_id,)
                ).fetchone()
                if row and row["state"] in {"running", "waiting"}:
                    raise ValueError("Pause work before removing it")
                if row and row["kind"] == "embed-album":
                    if row["state"] not in {"staged", "paused", "cancelled"}:
                        raise ValueError("This Album has changed. Review its current Staging status.")
                    cleanup_payloads.append(row["payload"])
                db.execute("DELETE FROM web_jobs WHERE id=?", (job_id,))
            elif action == "clear":
                if kind:
                    running = db.execute(
                        "SELECT 1 FROM web_jobs WHERE kind=? AND state IN ('running','waiting') LIMIT 1",
                        (kind,),
                    ).fetchone()
                    if running:
                        raise ValueError(
                            "Pause running Albums and wait for the current track before removing the queue"
                        )
                    if kind == "embed-album":
                        cleanup_payloads.extend(
                            row["payload"]
                            for row in db.execute(
                                "SELECT payload FROM web_jobs WHERE kind='embed-album'"
                            )
                        )
                    db.execute(
                        "DELETE FROM web_jobs WHERE kind=?",
                        (kind,),
                    )
                else:
                    running = db.execute(
                        "SELECT 1 FROM web_jobs WHERE state IN ('running','waiting') LIMIT 1"
                    ).fetchone()
                    if running:
                        raise ValueError(
                            "Pause running work before removing the queue"
                        )
                    cleanup_payloads.extend(
                        row["payload"]
                        for row in db.execute(
                            "SELECT payload FROM web_jobs WHERE kind='embed-album'"
                        )
                    )
                    db.execute(
                        "DELETE FROM web_jobs"
                    )
            else:
                raise ValueError("Unknown queue action")
            if action != "clear" and any(not item.get("embed_now") for item in cleanup_payloads):
                cleanup_payloads.extend(self._retire_completed_batch(db))
        self._release_snapshots(cleanup_payloads)
        self.wake.set()
        self.probe_wake.set()
        if job_id:
            self.audit_job(
                job_id,
                "job-action",
                stage="queue-control",
                details={"action": action, "kind": kind},
                request_status="accepted",
            )
        return {"ok": True, **self.control_state()}

    def claim(self, *, probe=False, immediate_only=False):
        # A manifest check may overlap artwork work. An index refresh and a
        # probe must still take turns comparing or publishing the manifest.
        with self.control_lock:
            if probe and self.active_index_kind == "index":
                return None
            block_albums = self.pause_after_album or self.pause_all_albums
            with closing(self.db.connect()) as db, db:
                job = db.raw.execute(
                    "UPDATE web_jobs SET state='running',updated_at=now() WHERE id=("
                    "SELECT id FROM web_jobs WHERE state='queued' AND (kind='index-probe')=%s "
                    "AND (%s=FALSE OR kind<>'embed-album') "
                    "AND (%s=FALSE OR (kind='embed-album' AND payload->>'embed_now'='true')) "
                    "AND (kind<>'index-probe' OR NOT EXISTS (SELECT 1 FROM web_jobs "
                    "WHERE kind='index' AND state='queued')) "
                    "AND (%s=FALSE OR kind<>'index') "
                    "ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *",
                    (probe, block_albums, immediate_only, self.active_index_kind == "index-probe"),
                ).fetchone()
            if job and job["kind"] in {"index", "index-probe"}:
                self.active_index_kind = job["kind"]
            return job

    def _finish_job(self, job_id, state, *, result=None, error=None):
        completed = state == "done"
        with closing(self.db.connect()) as db, db:
            # A pause followed by Retry leaves the row queued for a new claim.
            # Only the current running or waiting attempt can finish it.
            row = db.raw.execute(
                "WITH active AS (SELECT id,state FROM web_jobs WHERE id=%s "
                "AND state IN ('running','waiting') FOR UPDATE) "
                "UPDATE web_jobs AS job SET state=%s, "
                "result=CASE WHEN %s THEN %s ELSE job.result END, "
                "progress=CASE WHEN %s THEN job.progress-'prompt' ELSE job.progress END, "
                "error=COALESCE(%s,job.error),updated_at=now() "
                "FROM active WHERE job.id=active.id "
                "RETURNING active.state AS previous_state,job.kind,job.payload",
                (job_id, state, completed, Jsonb(result), completed, "" if completed else error),
            ).fetchone()
            if row is None:
                return False
            fallback = self.audit_job(
                job_id, "job-transition", stage="worker",
                state_from=row["previous_state"], state_to=state,
                request_status="completed" if completed else state,
                details={"result": result} if completed else None,
                severity="error" if state == "failed" else "info", error=error or "",
                raw=db.raw, job=row, defer_fallback=True,
            )
            cleanup = []
            if completed and row["kind"] == "embed-album":
                cleanup = [row["payload"]] if row["payload"].get("embed_now") else self._retire_completed_batch(db)
        self._release_snapshots(cleanup)
        if callable(fallback):
            fallback()
        return True

    def run(self, *, probe=False):
        wake = self.probe_wake if probe else self.wake
        if not probe:
            probe_thread = threading.Thread(
                target=self.run, kwargs={"probe": True}, name="splined-web-index-probe", daemon=True
            )
            probe_thread.start()
        try:
            while not self.stopped.is_set():
                try:
                    job = self.claim(probe=probe)
                except Exception:
                    self.stopped.wait(2)
                    continue
                if not job:
                    if not probe:
                        self._local_batch = None
                    wake.wait(15 if probe else 1)
                    wake.clear()
                    continue
                self._execute(job, probe=probe)
        finally:
            if not probe:
                self._local_batch = None
                self.stopped.set()
                self.probe_wake.set()
                probe_thread.join()
                try:
                    self.lease.execute(
                        "SELECT pg_advisory_unlock("
                        "hashtextextended(current_schema() || ':splined-web-worker',0))"
                    )
                    self.lease.commit()
                finally:
                    self.lease.close()

    def _execute(self, job, *, probe=False):
        self.audit_job(
            job["id"],
            "job-transition",
            stage="worker",
            state_from="queued",
            state_to="running",
            request_status="running",
        )
        adapter = JobAdapter(self, job["id"], str(job["kind"]))
        try:
            # Keep configuration stable for the full queued operation,
            # but let an interactive scan release the media-write lock
            # while it waits for a browser decision.  Each mutating
            # service operation still serializes on runtime.processing.
            runtime = self.services.runtime
            scope = runtime.index_probe_scope if probe else runtime.job_scope
            with scope, use_adapter(adapter):
                payload = job["payload"]
                kind = job["kind"]
                if payload.get("library_root") and payload[
                    "library_root"
                ] != str(self.services.runtime.music):
                    raise ValueError(
                        "The queued library has changed; add this work again"
                    )
                if not probe:
                    # Keep short-lived evidence only across consecutive jobs of
                    # one server-created report. Never serialize it to a job.
                    scope = (payload.get("comp_review_id"), payload.get("artist_id"),
                             payload.get("comp_report_policy_revision"))
                    if kind == "comp" and payload.get("local_matches") and scope[0] and scope[1]:
                        previous = getattr(self, "_local_batch", None)
                        if not previous or previous[0] != scope:
                            self._local_batch = (scope, {})
                        adapter.local_batch = self._local_batch[1]
                    else:
                        self._local_batch = None
                if kind == "embed-album":
                    result = self.services.embed_album(
                        payload, adapter.progress, adapter.cancelled
                    )
                elif kind == "index":
                    mode = str(payload.get("mode", "full"))
                    result = self.services.refresh_index(adapter.progress, adapter.cancelled, mode)
                elif kind == "index-probe":
                    result = self.services.detect_index_changes(
                        adapter.progress, adapter.cancelled
                    )
                elif kind == "comp":
                    result = self.services.run_comp(payload, adapter)
                elif kind == "scan":
                    self.scan_preview = adapter.preview
                    try:
                        result = self.services.run_scan(payload, adapter)
                    finally:
                        self.scan_preview = None
            if kind == "embed-album" and not (
                result.get("verified") is True and result.get("tracks") == payload["tracks"]
            ):
                raise ValueError("Album embedding could not be verified for every track")
            self._finish_job(job["id"], "done", result=result)
        except indexer.GenerationInterrupted:
            # Preserve the running job and building generation. The
            # next worker expires the old lease and requeues this exact
            # job before resuming its durable Album checkpoints.
            pass
        except (core.InteractionCancelled, core.InteractionReturn):
            self._finish_job(job["id"], "paused")
        except Exception as error:
            message = core._redact_log_message(str(error))[:2000]
            core.runtime_log(
                "error",
                f"webgui.job failed id={job['id']} kind={job['kind']} error={message}",
            )
            if not self._finish_job(job["id"], "failed", error=message):
                self.audit_job(
                    job["id"], "job-error", stage="worker",
                    request_status="superseded", severity="error", error=message,
                    job=job,
                )
        finally:
            if job["kind"] in {"index", "index-probe"}:
                with self.control_lock:
                    self.active_index_kind = ""
                (self.wake if probe else self.probe_wake).set()
