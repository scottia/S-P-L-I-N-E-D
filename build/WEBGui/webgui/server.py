"""SPLINED HTTP application: browser setup, operations, and PostgreSQL jobs."""

from __future__ import annotations
from webgui import source_root

from contextlib import asynccontextmanager, contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4
from io import BytesIO
from PIL import Image
import base64
import json
import os
import secrets
import threading
import time
import tomllib

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

import splined as core
from interaction.status import use_adapter
from splined_artist_separator import parse as parse_artist_separator, warning as separator_warning
from webgui.catalog import ASSETS, AlbumThumbnailMissing, ArtistProjectionPending, comp_preview_jpeg
from webgui.workspace_database import Database, deployment_database_url
from webgui.runtime import Runtime
from webgui.settings_archive import export_archive, reset_archive, restore_archive
from webgui.services import Services, _web_image_signing_key
from webgui.jobs import AlbumSearchActivity, JobQueue, ScanPreview
from webgui.credentials import Credentials
from webgui.auth import AdminAuth
from webgui.browser_sessions import BrowserSessionStore, SESSION_MAX_AGE_SECONDS
from webgui.audit import sanitize, sanitize_text, utc_now
from webgui.storage import configured_storage, installation_storage
from webgui import imaging, provider_requests
from webgui import index_coordinator as indexer
from webgui.media_state_policy import (
    database_media_state_policy,
    database_monitor_presentation,
    media_state_policy,
    media_state_policy_editor_text,
    save_database_media_state_policy,
)
from webgui.comp_report_policy import (
    comp_report_policy,
    database_comp_report_policy,
    save_database_comp_report_policy,
)
from webgui.media_classification_settings import (
    contract as media_classification_contract,
    status_key as album_status_key,
    apply_import as apply_portable_settings_import,
    export_spl as export_media_classification_spl,
    import_spl as import_media_classification_spl,
    from_config as media_classification_from_config,
    normalize as normalize_media_classification,
)


from .settings_ui import SETTINGS_UI



class Context:
    def __init__(
        self,
        config_file,
        database_url=None,
        *,
        start_worker=True,
        navidrome_connected=False,
        image_signing_key=None,
    ):
        self.config_file = Path(config_file).resolve()
        self.explicit_url = database_url or deployment_database_url()
        self.start_worker = start_worker
        self.image_signing_key = image_signing_key
        self.runtime = None
        self.services = None
        self.jobs = None
        self.url = ""
        self.error = ""
        self.database_migration = {"current": 0, "applied": [], "automatic": True}
        self.media_state_policy_revision = 0
        self.comp_report_policy_revision = 0
        self._database_monitor_lock = threading.Lock()
        self._database_monitor_checked_at = 0.0
        self._database_monitor_result: dict[str, object] | None = None
        self.navidrome_connected = navidrome_connected
        self.navidrome_imports = None
        self.lifecycle_lock = threading.RLock()
        self.open(self.explicit_url)

    def open(self, url):
        self.invalidate_database_monitor()
        database = Database(url, storage=configured_storage(self.config_file, {}))
        self.database_migration = database.migrate()
        self.database_migration.update(database.upgrade_status(
            core.VERSION, navidrome_connected=self.navidrome_connected
        ))
        policy_record = database_media_state_policy(database)
        self.media_state_policy_revision = int(policy_record["revision"])
        comp_policy_record = database_comp_report_policy(database)
        self.comp_report_policy_revision = int(comp_policy_record["revision"])
        self.runtime = Runtime(self.config_file, database)
        self.services = Services(
            self.runtime, image_signing_key=self.image_signing_key
        )
        self.services.catalog.navidrome_connected = self.navidrome_connected
        self.services.start_audit_session()
        if self.start_worker:
            self.jobs = JobQueue(self.services)
            self._start_artist_projection_warmup()
        self.url = url
        self.error = ""

    def _start_artist_projection_warmup(self):
        if self.navidrome_connected or not self.start_worker or self.services is None:
            return
        threading.Thread(
            target=self.services.catalog.warm_artist_projection,
            name="splined-artist-projection-warmup",
            daemon=True,
        ).start()

    def database_monitor(self) -> dict[str, object]:
        with self._database_monitor_lock:
            now = time.monotonic()
            poll_seconds = float(
                media_state_policy()["database_monitor"]["poll_seconds"]
            )
            if (
                self._database_monitor_result is not None
                and now - self._database_monitor_checked_at < poll_seconds
            ):
                return dict(self._database_monitor_result)
            if not self.url:
                result = database_monitor_presentation("postgres", "available")
            elif self.runtime is None or self.services is None:
                result = database_monitor_presentation("postgres", "broken")
            else:
                try:
                    with self.runtime.database.connect() as db:
                        db.raw.execute("SELECT 1").fetchone()
                except Exception:
                    result = database_monitor_presentation("postgres", "broken")
                else:
                    result = database_monitor_presentation("postgres", "good")
            self._database_monitor_checked_at = now
            self._database_monitor_result = dict(result)
            return result

    def invalidate_database_monitor(self) -> None:
        with self._database_monitor_lock:
            self._database_monitor_checked_at = 0.0
            self._database_monitor_result = None

    def require(self):
        if not self.services:
            raise ValueError("Complete database and library setup in Settings")
        return self.services

    def classification_settings(self, cfg=None):
        return media_classification_from_config(self.runtime.cfg if cfg is None else cfg)

    def setup_required(self):
        runtime = self.runtime
        return not (runtime and self.config_file.is_file() and runtime.music.is_dir())

    def settings(self):
        if self.runtime:
            cfg = self.runtime.settings()
        elif self.config_file.is_file():
            cfg = tomllib.loads(self.config_file.read_text(encoding="utf-8"))
        else:
            cfg = tomllib.loads(
                (
                    source_root() / "config.example.toml"
                ).read_text(encoding="utf-8")
            )
        if storage := configured_storage(self.config_file, cfg):
            storage.apply_to(cfg)
        cfg.setdefault("output", {}).setdefault("embedded_thumbnail_size", 1200)
        cfg["media_classification"] = self.classification_settings(cfg)
        cfg.pop("media_classification_local", None)
        cfg.setdefault("database", {})["url"] = ""
        saved_separator = str(cfg.get("scan", {}).get(
            "artist_separator_regex", core.DEFAULT_ARTIST_SEPARATOR_REGEX,
        ))
        return {
            "config": cfg,
            "artwork_directories": {
                "artist_art": str(core.runtime_artist_art_dir(self.config_file, cfg).resolve()),
                "samples": str(core.runtime_sample_dir(self.config_file, cfg).resolve()),
            },
            "runtime_directories": {
                "credentials": str(core.runtime_credential_dir(self.config_file, cfg).resolve()),
                "logging": str(core.runtime_log_dir(self.config_file, cfg).resolve()),
            },
            "setup_required": self.setup_required(),
            "database_configured": bool(self.runtime),
            "database_managed": bool(self.explicit_url),
            "error": self.error,
            "artist_separator_warning": (
                self.services.artist_separator_warning() if self.services else separator_warning(saved_separator)
            ),
        }

    def configure_portable(self, cfg, text):
        if not isinstance(cfg, dict) or not isinstance(text, str):
            raise ValueError("Choose a valid .SPL Settings file")
        imported = import_media_classification_spl(text)
        return self.configure(
            apply_portable_settings_import(cfg, imported),
            save_classification=False,
            importing=True,
        )

    def restore_settings_archive(self, archive, password):
        with self.lifecycle_lock:
            self.require()
            snapshots, browser = restore_archive(self.runtime, archive, password, self.url)
            self.media_state_policy_revision = snapshots["media"]["revision"]
            self.comp_report_policy_revision = snapshots["comp"]["revision"]
            self.invalidate_database_monitor()
            self._reload_runtime_settings()
            return {"browser": browser}

    def configure(self, cfg, *, save_classification=True, importing=False):
        with self.lifecycle_lock:
            return self._configure(cfg, save_classification, importing)

    def _configure(self, cfg, save_classification, importing):
        self.invalidate_database_monitor()
        if not isinstance(cfg, dict):
            raise ValueError("Settings must be an object")
        cfg = dict(cfg)
        if storage := configured_storage(self.config_file, cfg):
            storage.apply_to(cfg)
        prior_config = self.runtime.cfg if self.runtime else {}
        prior = media_classification_from_config(prior_config)
        cfg.pop("media_classification_local", None)
        cfg["media_classification"] = (
            normalize_media_classification(cfg.get("media_classification"))
            if save_classification and "media_classification" in cfg else prior
        )
        cfg.pop("database", None)
        self.runtime.save_settings(cfg)
        self._reload_runtime_settings()
        return self.settings()

    def _reload_runtime_settings(self):
        self.services.reload_settings()

    def _rebuild_services(self):
        runtime = self.runtime
        if runtime is None:
            raise ValueError("Complete PostgreSQL setup before resetting the database")
        self.services = Services(
            runtime, image_signing_key=self.image_signing_key
        )
        self.services.navidrome_imports = self.navidrome_imports
        self.services.catalog.navidrome_connected = self.navidrome_connected
        self.jobs = JobQueue(self.services) if self.start_worker else None
        self._start_artist_projection_warmup()

    def reset_database(self, target: str, confirmation: str):
        with self.lifecycle_lock:
            runtime = self.runtime
            if runtime is None or self.services is None:
                raise ValueError("Complete PostgreSQL setup before resetting the database")
            expected = runtime.database.target()
            if target != expected or confirmation != f"RESET {expected}":
                raise ValueError("Database reset confirmation does not match the active target")

            jobs = self.jobs
            self.jobs = None
            if jobs is not None:
                jobs.close()
                if jobs.thread.is_alive():
                    self.jobs = jobs
                    raise ValueError("Database reset stopped because active work did not finish")
            try:
                with runtime.job_scope, runtime.processing:
                    result = runtime.database.reset_application_data()
                self._rebuild_services()
                result["ready_for_full_index"] = True
                return result
            except Exception:
                self._rebuild_services()
                raise


def create_app(storage=None, *, token=None, start_worker=True):
    from . import database, local_review
    from .setup import settings as installation_settings
    storage = storage or installation_storage()
    access_token = (
        token if token is not None else os.environ.get("SPLINED_WEB_TOKEN", "")
    )
    if not access_token.strip():
        raise RuntimeError("Set SPLINED_WEB_TOKEN for WebGUI administrator setup and recovery")
    installation = installation_settings(storage)
    with database.connect(storage) as db:
        database.initialize(db, installation["installation"])
        db.execute("CREATE SCHEMA IF NOT EXISTS splined_workspace")
    config_file = storage.path("config_webgui") / "workspace.toml"
    if not config_file.exists():
        import tomlkit
        cfg = tomlkit.parse((source_root() / "config.example.toml").read_text(encoding="utf8"))
        cfg["library"]["music_library"] = installation["music"]
        cfg["library"]["curated_compilations_path"] = str(Path(installation["music"]) / installation["comp_folder"])
        cfg["output"]["embedded_thumbnail_size"] = max(300, min(4000, installation["side"]))
        storage.apply_to(cfg)
        with config_file.open("x", encoding="utf8") as handle:
            handle.write(tomlkit.dumps(cfg))
    context = Context(
        config_file,
        deployment_database_url(),
        start_worker=start_worker,
        navidrome_connected=installation.get("navidrome_api", False),
        image_signing_key=_web_image_signing_key(access_token),
    )
    sessions = {}
    sessions_lock = threading.Lock()
    login_attempts = {}
    album_searches = {}
    album_searches_lock = threading.Lock()

    @contextmanager
    def observe_album_search(request, payload, preview=None):
        search_id = str(payload.get("search_id") or uuid4().hex)[:100]
        activity = AlbumSearchActivity(preview)
        key = (request.state.session["csrf"], search_id)
        with album_searches_lock:
            if key in album_searches:
                raise ValueError("This Album search is already running")
            album_searches[key] = activity
        try:
            with use_adapter(activity), provider_requests.musicbrainz_lookup(payload.get("musicbrainz_retry")) as lookup:
                try:
                    yield lookup
                    if activity.cancelled():
                        raise core.InteractionCancelled()
                except (core.MusicBrainzUnavailable, ValueError):
                    request.state.musicbrainz_retry = lookup.retry_info()
                    raise
        except core.InteractionCancelled:
            raise HTTPException(status_code=409, detail="Search stopped") from None
        finally:
            with album_searches_lock:
                album_searches.pop(key)

    def durable_sessions() -> BrowserSessionStore | None:
        runtime = context.runtime
        return BrowserSessionStore(runtime.database) if runtime is not None else None

    def account_auth() -> AdminAuth:
        if not context.runtime:
            raise ValueError("PostgreSQL must be available before creating the WebGUI administrator")
        return AdminAuth(context.runtime.database)

    def admin_setup_required() -> bool:
        if not access_token:
            return False
        try:
            return not account_auth().account_exists()
        except Exception:
            return True

    def auth_rate_key(request: Request, purpose: str) -> str:
        host = request.client.host if request.client else "unknown"
        return f"{purpose}:{host}"

    def require_auth_rate(key: str) -> tuple[int, float]:
        with sessions_lock:
            failures, blocked_until = login_attempts.get(key, (0, 0.0))
        if time.monotonic() < blocked_until:
            raise PermissionError("Too many sign-in attempts; wait briefly before retrying")
        return failures, blocked_until

    def record_auth_failure(key: str, failures: int) -> None:
        failures += 1
        with sessions_lock:
            login_attempts[key] = (
                0,
                time.monotonic() + 30,
            ) if failures >= 5 else (failures, 0.0)
            if len(login_attempts) > 1000:
                login_attempts.clear()

    def clear_auth_failures(key: str) -> None:
        with sessions_lock:
            login_attempts.pop(key, None)

    from .navidrome_library import Imports
    imports = Imports(storage, context)
    if installation.get("navidrome_api"):
        context.navidrome_imports = imports
        context.require().navidrome_imports = imports

    @asynccontextmanager
    async def lifespan(_app):
        worker = None
        if start_worker and installation.get("navidrome_api"):
            worker = threading.Thread(target=imports.run, daemon=True, name="Navidrome import")
            worker.start()
        try:
            yield
        finally:
            imports.stop.set()
            imports.wake.set()
            if worker:
                worker.join(timeout=5)
        if context.jobs:
            context.jobs.close()
        if context.runtime:
            context.runtime.close()

    app = FastAPI(title="SPLINED", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.context = context

    @app.middleware("http")
    async def browser_session(request, call_next):
        started = time.perf_counter()
        supplied_trace = sanitize_text(request.headers.get("x-splined-trace", ""), limit=100)
        request.state.trace_id = supplied_trace or uuid4().hex
        request.state.action_id = sanitize_text(
            request.headers.get("x-splined-action", ""), limit=100
        )
        path = request.url.path
        # Container liveness must not allocate a browser session or wait for
        # PostgreSQL. Readiness remains the authenticated /api/status contract.
        if path == "/api/health":
            return await call_next(request)
        noisy = (
            path
            in {
                "/api/status",
                "/api/jobs",
                "/api/jobs/control-state",
                "/api/search/album/progress",
                "/api/login",
                "/api/admin/setup",
                "/api/admin/recover",
                "/api/database/reset",
                "/api/database/reset-target",
            }
            or path.startswith(
                (
                    "/api/image/",
                    "/api/artist/thumbnail",
                    "/api/album/thumbnail",
                    "/api/fallback/thumbnail",
                    "/api/audit",
                )
            )
        )
        auditable = path.startswith("/api/") and not noisy
        scope = {
            "artist_id": request.query_params.get("artist_id")
            or (request.query_params.get("id") if "/artist" in path else ""),
            "album_id": request.query_params.get("album_id")
            or (
                request.query_params.get("id")
                if "/album" in path or "/fallback" in path
                else ""
            ),
            "track_key": request.query_params.get("key", ""),
        }
        scope = {key: value for key, value in scope.items() if value}

        def audit_http(action, stage, request_status, *, status_code=None):
            audit_session = getattr(request.state, "session", None)
            if (
                not context.services
                or not auditable
                or not audit_session
                or not audit_session.get("authenticated")
            ):
                return
            try:
                context.services.audit(
                    action,
                    f"{request.method} {path}",
                    {"http_status": status_code} if status_code is not None else {},
                    severity=(
                        "error"
                        if status_code is not None and status_code >= 500
                        else "warning"
                        if status_code is not None and status_code >= 400
                        else "debug"
                    ),
                    action_id=request.state.action_id,
                    trace_id=request.state.trace_id,
                    scope=scope,
                    stage=stage,
                    request_status=request_status,
                    elapsed_ms=(time.perf_counter() - started) * 1000,
                )
            except Exception as audit_error:
                core.runtime_log(
                    "warning",
                    "webgui.audit request event unavailable "
                    + core._redact_log_message(str(audit_error)),
                )

        def audit_response(response):
            audit_http(
                "api-response",
                "response",
                "failed" if response.status_code >= 400 else "completed",
                status_code=response.status_code,
            )
            return response

        origin = request.headers.get("origin")
        if (
            origin
            and urlsplit(origin).netloc.lower()
            != request.headers.get("host", "").lower()
        ):
            return audit_response(
                JSONResponse(
                    {"error": "Cross-origin requests are not allowed"}, status_code=403
                )
            )
        host = (request.url.hostname or "").lower()
        if not access_token and host not in {
            "127.0.0.1",
            "localhost",
            "::1",
            "testserver",
        }:
            return audit_response(
                JSONResponse(
                    {"error": "Set a WebGUI access token before enabling network access"},
                    status_code=403,
                )
            )
        sid = request.cookies.get("splined_v4_session", "")
        restored = None
        if sid:
            with sessions_lock:
                known = sid in sessions
            if not known:
                store = durable_sessions()
                if store is not None:
                    try:
                        restored = store.load(sid)
                    except Exception as session_error:
                        core.runtime_log(
                            "warning",
                            "webgui.browser session restore unavailable "
                            + core._redact_log_message(str(session_error)),
                        )
        with sessions_lock:
            if sid not in sessions:
                if len(sessions) > 1000:
                    sessions.clear()
                if restored is not None:
                    sessions[sid] = restored
                else:
                    sid = secrets.token_urlsafe(32)
                    sessions[sid] = {
                        "csrf": secrets.token_urlsafe(32),
                        "authenticated": not bool(access_token),
                        "username": "Local administrator" if not access_token else "",
                    }
            session = sessions[sid]
            session_before = json.dumps(session, sort_keys=True, default=str)
        request.state.session = session
        public = request.url.path in {
            "/api/status",
            "/api/login",
            "/api/admin/setup",
            "/api/admin/recover",
        } or (not path.startswith("/api/") and path not in {
            "/tracks", "/refresh", "/preview", "/embed", "/local-matches"
        })
        if not public and not session["authenticated"]:
            return audit_response(
                JSONResponse({"error": "Sign in to SPLINED"}, status_code=401)
            )
        audit_http("api-request", "request", "started")
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if request.headers.get("x-splined-csrf") != session["csrf"]:
                return audit_response(
                    JSONResponse(
                        {"error": "Refresh the page before retrying this operation"},
                        status_code=403,
                    )
                )
            content_length = int(request.headers.get("content-length", "0") or 0)
            if content_length > 40 * 1024 * 1024:
                return audit_response(
                    JSONResponse({"error": "Request is too large"}, status_code=413)
                )
        response = await call_next(request)
        with sessions_lock:
            session_after = json.dumps(session, sort_keys=True, default=str)
            session_data = dict(session)
        if session_after != session_before:
            store = durable_sessions()
            if store is not None:
                try:
                    store.save(sid, session_data)
                except Exception as session_error:
                    core.runtime_log(
                        "warning",
                        "webgui.browser session save unavailable "
                        + core._redact_log_message(str(session_error)),
                    )
        response.set_cookie(
            "splined_v4_session",
            sid,
            max_age=SESSION_MAX_AGE_SECONDS,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-SPLINED-Trace"] = request.state.trace_id
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        return audit_response(response)

    @app.exception_handler(PermissionError)
    @app.exception_handler(KeyError)
    @app.exception_handler(ValueError)
    @app.exception_handler(core.SplinedError)
    @app.exception_handler(Exception)
    async def operation_error(request, error):
        status = (
            403
            if isinstance(error, PermissionError)
            else 404
            if isinstance(error, KeyError)
            else 409 if request.url.path in {"/embed", "/preview", "/refresh", "/tracks"} else 400
        )
        message = core._redact_log_message(str(error))[:2000]
        if "postgresql://" in message or "postgres://" in message:
            message = "Database operation failed; check the connection in Settings"
        if context.services:
            try:
                context.services.audit(
                    "api-error",
                    f"{request.method} {request.url.path}",
                    severity="error",
                    action_id=getattr(request.state, "action_id", ""),
                    trace_id=getattr(request.state, "trace_id", ""),
                    stage="exception",
                    request_status="failed",
                    error=message,
                )
            except Exception:
                pass
        body = {"error": message or "Operation failed"}
        if retry := getattr(request.state, "musicbrainz_retry", None):
            body["musicbrainz_retry"] = retry
        return JSONResponse(body, status_code=status)

    @app.get("/api/health")
    async def health():
        # Docker health is process liveness. Readiness and database state stay
        # available from /api/status without letting a busy PostgreSQL pool
        # cause an external auto-healer to replace a healthy WebGUI process.
        return {"ok": True, "service": "SPLINED WebGUI"}

    @app.get("/api/status")
    def status(request: Request):
        if request.query_params.get("refresh_database_monitor") == "1":
            context.invalidate_database_monitor()
        session = request.state.session
        r = context.runtime
        classification = context.classification_settings()
        result = {
            "version": core.VERSION,
            "csrf": session["csrf"],
            "authenticated": session["authenticated"],
            "auth_required": bool(access_token),
            "admin_setup_required": admin_setup_required(),
            "username": session.get("username", "") if session["authenticated"] else "",
            "setup_required": context.setup_required(),
            "database": "PostgreSQL",
            "database_ready": bool(context.services),
            "database_monitor": context.database_monitor(),
            "database_migration": context.database_migration,
            "media_state_policy": media_state_policy(),
            "comp_report_policy": comp_report_policy(),
            "media_classification": classification,
            "album_status_key": album_status_key(),
        }
        if session["authenticated"]:
            result.update(
                {
                    "mode": r.cfg.get("mode", "read") if r else "read",
                    "revision": context.services.application_revision if context.services else "unknown",
                    "audit_session_id": context.services.audit_session_id if context.services else "",
                    "music": str(r.music) if r else "",
                    "artist_art": str(r.artist_art) if r else "",
                    "embedded_thumbnail_size": int(
                        r.cfg.get("output", {}).get(
                            "embedded_thumbnail_size", 1200
                        )
                    )
                    if r
                    else 1200,
                    "navidrome_ratings": bool(context.services and
                                               (context.services.catalog.credentials / "navidrome.json").is_file()),
                    "comp_repair": bool(r and r.cfg.get("mode") == "write"),
                    "skip_save_comp_identity_verification": bool(
                        r and r.cfg.get("output", {}).get("skip_save_comp_identity_verification")
                    ),
                    "animate_webp_preview": bool(
                        r and r.cfg.get("webgui_ui", {}).get("animate_webp_preview", False)
                    ),
                    "capabilities": {
                        "cover_write": True,
                        "artist_write": True,
                        "embedding": True,
                        "musicbrainz": True,
                        "configuration": True,
                    },
                    "error": context.error,
                    "artist_separator_warning": context.services.artist_separator_warning() if context.services else "",
                    "album_category_revision": (
                        context.services.catalog.album_category_revision() if context.services else None
                    ),
                }
            )
        return result

    @app.post("/api/login")
    async def login(request: Request):
        value = await request.json()
        session = request.state.session
        if not access_token:
            session.update(authenticated=True, username="Local administrator")
            return {"ok": True, "username": session["username"]}
        if admin_setup_required():
            raise PermissionError("Create the WebGUI administrator before signing in")
        rate_key = auth_rate_key(request, "login")
        failures, _ = require_auth_rate(rate_key)
        username = account_auth().authenticate(
            str(value.get("username", "")), str(value.get("password", ""))
        )
        if not username:
            record_auth_failure(rate_key, failures)
            raise PermissionError("Incorrect username or password")
        clear_auth_failures(rate_key)
        session.update(
            authenticated=True,
            username=username,
        )
        return {"ok": True, "username": username}

    @app.post("/api/admin/setup")
    async def setup_admin(request: Request):
        value = await request.json()
        rate_key = auth_rate_key(request, "setup")
        failures, _ = require_auth_rate(rate_key)
        try:
            username = account_auth().setup(
                str(value.get("username", "")),
                str(value.get("password", "")),
                str(value.get("confirmation", "")),
                str(value.get("token", "")),
                access_token,
            )
        except PermissionError:
            record_auth_failure(rate_key, failures)
            raise
        clear_auth_failures(rate_key)
        request.state.session.update(authenticated=True, username=username)
        return {"ok": True, "username": username}

    @app.post("/api/admin/recover")
    async def recover_admin(request: Request):
        if admin_setup_required():
            raise ValueError("Create the WebGUI administrator before using password recovery")
        value = await request.json()
        rate_key = auth_rate_key(request, "recovery")
        failures, _ = require_auth_rate(rate_key)
        try:
            username = account_auth().reset_password(
                str(value.get("username", "")),
                str(value.get("password", "")),
                str(value.get("confirmation", "")),
                str(value.get("token", "")),
                access_token,
            )
        except PermissionError:
            record_auth_failure(rate_key, failures)
            raise
        context.services.audit("reset-admin-password", username)
        store = durable_sessions()
        if store is not None:
            store.delete_all()
        with sessions_lock:
            sessions.clear()
            login_attempts.clear()
        request.state.session.update(authenticated=False, username="")
        return {"ok": True, "username": username}

    @app.post("/api/logout")
    def logout(request: Request):
        request.state.session.update(authenticated=not bool(access_token), username="")
        return {"ok": True}

    @app.get("/api/settings/contract")
    def settings_contract():
        contract = dict(SETTINGS_UI)
        contract["media_state_policy"] = media_state_policy()
        contract["comp_report_policy"] = comp_report_policy()
        contract["media_classification"] = media_classification_contract()
        return contract

    @app.get("/api/settings")
    def settings():
        return context.settings()

    @app.post("/api/settings")
    def save_settings(payload: dict):
        if "portable_settings" in payload:
            if not context.setup_required():
                raise ValueError("Use Import Settings to load a .SPL after setup")
            return context.configure_portable(
                payload.get("config"), payload["portable_settings"],
            )
        return context.configure(
            payload.get("config"),
            save_classification=payload.get("save_media_classification", True) is True,
        )

    @app.post("/api/settings/status-bar")
    def save_status_bar(payload: dict):
        with context.lifecycle_lock:
            return context.require().runtime.save_status_bar(payload)

    @app.post("/api/settings/artwork-preset")
    def select_artwork_preset(payload: dict):
        with context.lifecycle_lock:
            return context.require().runtime.select_artwork_preset(
                payload.get("index"), payload.get("preset")
            )

    @app.post("/api/settings/enhancement-preview")
    def enhancement_preview(output: dict):
        with Image.open(ASSETS / "assets/enhancement-band.jpg") as sample:
            sample.thumbnail((800, 400), Image.Resampling.LANCZOS)
            image = imaging.apply_enhancement_defaults(sample, output, output.get("filters"))
        preview = BytesIO()
        image.save(preview, format="PNG")
        return {"image": "data:image/png;base64," + base64.b64encode(preview.getvalue()).decode("ascii")}

    @app.get("/api/settings/media-classification")
    def classification_settings():
        return {"media_classification": context.classification_settings()}


    @app.get("/api/settings/export")
    def export_settings():
        body = export_media_classification_spl(context.settings()["config"])
        return Response(
            content=body,
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="SPLINED-Settings-v{core.VERSION}.SPL"'},
        )

    @app.post("/api/settings/import")
    async def import_settings(request: Request):
        raw = await request.body()
        if len(raw) > 1_000_000:
            raise ValueError("Portable Settings file is too large")
        saved = context.settings()
        return context.configure_portable(
            saved["config"], raw.decode("utf-8"),
        )

    @app.post("/api/settings/backup")
    def backup_settings(payload: dict):
        with context.lifecycle_lock:
            context.require()
            name, archive = export_archive(
                context.runtime, payload.get("browser", {}), payload.get("password", ""),
            )
        return Response(
            content=archive, media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.post("/api/settings/restore")
    def restore_settings(payload: dict):
        return context.restore_settings_archive(payload.get("archive"), payload.get("password", ""))

    @app.post("/api/settings/backup/reset")
    def reset_settings_backup(payload: dict):
        if payload.get("confirm_delete") is not True:
            raise ValueError("Confirm deleting the selected backup")
        with context.lifecycle_lock:
            context.require()
            return {"deleted": reset_archive(context.runtime, payload.get("filename"), payload.get("archive"))}

    @app.get("/api/settings/media-state-policy")
    def get_media_state_policy(editor: bool = False):
        context.require()
        record = database_media_state_policy(context.runtime.database, seed_if_missing=False)
        context.media_state_policy_revision = int(record["revision"])
        policy = record["policy"]
        if editor:
            return {"policy": policy, "editor_json": media_state_policy_editor_text(policy)}
        return policy

    @app.post("/api/settings/media-state-policy")
    def update_media_state_policy(payload: dict, editor: bool = False):
        try:
            context.require()
            record = save_database_media_state_policy(
                context.runtime.database,
                payload.get("policy"),
                updated_by="webgui-settings",
            )
            context.media_state_policy_revision = int(record["revision"])
        except (OSError, ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from error
        context.services and context.services.audit(
            "save-media-state-policy", "postgresql-policy"
        )
        policy = record["policy"]
        if editor:
            return {"policy": policy, "editor_json": media_state_policy_editor_text(policy)}
        return policy

    @app.get("/api/settings/comp-report-policy")
    def get_comp_report_policy():
        context.require()
        record = database_comp_report_policy(
            context.runtime.database, seed_if_missing=False
        )
        context.comp_report_policy_revision = int(record["revision"])
        return record["policy"]

    @app.post("/api/settings/comp-report-policy")
    def update_comp_report_policy(payload: dict):
        try:
            context.require()
            record = save_database_comp_report_policy(
                context.runtime.database,
                payload.get("policy"),
                updated_by="webgui-settings",
            )
            context.comp_report_policy_revision = int(record["revision"])
        except (OSError, ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from error
        context.services and context.services.audit(
            "save-comp-report-policy", "postgresql-policy"
        )
        return record["policy"]

    @app.get("/api/settings/library-directories")
    def library_directories(path: str = "", library: bool = False):
        if context.runtime:
            root = context.runtime.music.resolve()
        else:
            config = context.settings()["config"]
            music = str(config.get("library", {}).get("music_library", "")).strip() or "/music"
            root = core.resolve_path(context.config_file, music).resolve()
        selection = Path(path) if path.strip() else root
        music_mount = Path("/music").resolve()
        if library and music_mount.is_dir() and root.is_relative_to(music_mount):
            root = music_mount
            if not path.strip() and not selection.is_dir():
                selection = root
        if selection.is_symlink():
            raise HTTPException(404, "Library directory is unavailable")
        requested = selection.resolve()
        try:
            requested.relative_to(root)
        except ValueError as error:
            raise HTTPException(400, "Directory must remain inside Music Library") from error
        if not requested.is_dir():
            raise HTTPException(404, "Library directory is unavailable")
        try:
            directories = sorted(
                (
                    child for child in requested.iterdir()
                    if child.is_dir() and not child.is_symlink()
                ),
                key=lambda child: child.name.casefold(),
            )
        except OSError as error:
            raise HTTPException(400, "Library directory cannot be read") from error
        parent = requested.parent if requested != root else None
        return {
            "root": str(root),
            "current": str(requested),
            "parent": str(parent) if parent is not None else "",
            "directories": [
                {"name": child.name, "path": str(child)} for child in directories
            ],
        }

    @app.get("/api/database/reset-target")
    def database_reset_target():
        services = context.require()
        return {
            "backend": "PostgreSQL",
            "target": services.runtime.database.target(),
        }

    @app.post("/api/database/reset")
    def database_reset(payload: dict):
        return context.reset_database(
            str(payload.get("target", "")),
            str(payload.get("confirmation", "")),
        )

    @app.get("/api/diagnostics")
    def diagnostics(
        limit: int = 250,
        severity: str = "",
        action: str = "",
        correlation: str = "",
        since: str = "",
        until: str = "",
    ):
        context.require()
        return context.services.diagnostics(
            limit,
            severity=severity,
            action=action,
            correlation=correlation,
            since=since,
            until=until,
        )

    @app.post("/api/audit/events")
    def browser_audit(request: Request, payload: dict):
        services = context.require()
        value = sanitize(payload)
        return {
            "sequence": services.audit(
                str(value.get("action") or "browser-event"),
                str(value.get("subject") or "browser"),
                value.get("details") if isinstance(value.get("details"), dict) else {},
                severity=str(value.get("severity") or "info"),
                action_id=str(value.get("action_id") or request.state.action_id),
                trace_id=str(value.get("trace_id") or request.state.trace_id),
                job_id=str(value.get("job_id") or ""),
                scope=value.get("scope") if isinstance(value.get("scope"), dict) else {},
                stage=str(value.get("stage") or "browser"),
                request_status=str(value.get("request_status") or "emitted"),
                elapsed_ms=value.get("elapsed_ms"),
                state_from=str(value.get("state_from") or ""),
                state_to=str(value.get("state_to") or ""),
                error=str(value.get("error") or ""),
            )
        }

    @app.get("/api/audit/export")
    def export_audit(
        severity: str = "",
        action: str = "",
        correlation: str = "",
        since: str = "",
        until: str = "",
    ):
        services = context.require()
        events = services.diagnostics(
            50001,
            severity=severity,
            action=action,
            correlation=correlation,
            since=since,
            until=until,
            maximum=50001,
        )
        truncated = len(events) > 50000
        if truncated:
            events = events[-50000:]
        bounds = services.audit_bounds()
        body = json.dumps(
            {
                "format": "splined-web-audit-v2",
                "generated_at": utc_now(),
                "export": {
                    **bounds,
                    "selected_records": len(events),
                    "selected_records_truncated": truncated,
                    "complete_for_retained_window": (
                        not truncated
                        and bounds["fallback_records_pending_recovery"] == 0
                    ),
                    "truncation_reason": (
                        "selected period exceeds the 50000-record export limit"
                        if truncated
                        else ""
                    ),
                },
                "filters": sanitize(
                    {
                        "severity": severity,
                        "action": action,
                        "correlation": correlation,
                        "since": since,
                        "until": until,
                    }
                ),
                "events": events,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
        return Response(
            body,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="audit.json"'},
        )

    @app.get("/api/storage")
    def storage_settings():
        context.require()
        return context.services.storage_summary()

    @app.get("/api/credentials/{provider}")
    def credentials(provider: str):
        context.require()
        return Credentials(context.runtime).describe(provider)

    @app.post("/api/credentials/{provider}")
    def save_credentials(provider: str, payload: dict):
        with context.lifecycle_lock:
            runtime = context.require()
            result = Credentials(runtime).save(provider, payload)
            context.services.audit("save-credentials", provider)
            return result

    @app.post("/api/credentials/{provider}/test")
    def test_credentials(provider: str):
        context.require()
        return Credentials(context.runtime).test(provider)

    @app.post("/api/credentials/musicbrainz/authorize")
    def authorize_musicbrainz(request: Request):
        context.require()
        return Credentials(context.runtime).authorize_musicbrainz(request.state.session)

    @app.post("/api/credentials/musicbrainz/complete")
    def complete_musicbrainz(request: Request, payload: dict):
        with context.lifecycle_lock:
            return Credentials(context.require()).complete_musicbrainz(request.state.session, payload)

    @app.get("/api/artists")
    def artists(q: str = "", include_total: bool = False):
        runtime = context.require()
        try:
            rows, total = runtime.catalog.artist_list(q, nonblocking_projection=context.start_worker)
            return {"artists": rows, "artist_total": total} if include_total else rows
        except ArtistProjectionPending:
            return JSONResponse({"projection_pending": True}, status_code=202)

    @app.get("/api/artists/thumbnails")
    def artist_thumbnails():
        return context.require().catalog.artist_thumbnails()

    @app.get("/api/albums")
    def albums(q: str = "", view: str = "albums"):
        return context.require().catalog.albums(q, view)

    @app.get("/api/albums/artist-art-status")
    def album_artist_art_status(id: list[str] = Query(default=[])):
        return context.require().catalog.album_artist_art_status(id)

    preview_slots = threading.BoundedSemaphore(2)

    @lru_cache(maxsize=128)
    def cached_tile(path, mtime_ns, length, side):
        # Only cache small JPEGs. Each request still resolves an authorized
        # catalog handle first, and a replacement invalidates the entry.
        return comp_preview_jpeg(path, side)

    def tile_response(source, side, *, cache=True):
        with preview_slots:
            if cache and isinstance(source, Path):
                stat = source.stat()
                data = cached_tile(source, stat.st_mtime_ns, stat.st_size, side)
            else:
                data = comp_preview_jpeg(source, side)
        if not data:
            raise HTTPException(status_code=404, detail="Artwork preview unavailable")
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})

    @app.get("/api/album/thumbnail")
    def album_thumbnail(id: str, tile: Literal["card", "small"] | None = None):
        catalog = context.require().catalog
        try:
            cover = catalog.album_thumbnail(id)
        except AlbumThumbnailMissing as missing:
            # A stale card or a COMP album with no static cover is an
            # expected miss. Keep the browser's placeholder and allow a
            # subsequent refresh to fetch a newly indexed or saved cover.
            core.debug_log(
                f"album.thumbnail.missing album={sanitize_text(id, limit=150)!r} "
                f"reason={missing.args[0]!r}"
            )
            return JSONResponse({"error": missing.args[0]}, status_code=404,
                                headers={"Cache-Control": "no-store"})
        if tile:
            return tile_response(cover, 400 if tile == "card" else 160)
        return FileResponse(cover, headers={"Cache-Control": "private, max-age=300"})

    @app.get("/api/library/changes")
    def library_changes():
        services = context.require()
        result = services.index_changes(refresh=False)
        probe = context.jobs.index_probe_state() if context.jobs else None
        result["checking"] = bool(probe and probe["state"] in {"queued", "running", "waiting"})
        result["probe_incomplete"] = bool(probe and probe["state"] in {"failed", "paused", "cancelled"})
        result["probe_job_id"] = probe.get("id", "") if probe else ""
        return result

    @app.post("/api/library/check-changes")
    def check_library_changes():
        context.require()
        if context.jobs is None:
            raise HTTPException(503, "The background worker is unavailable")
        return context.jobs.enqueue("index-probe", {})

    @app.get("/api/library/index-status")
    def library_index_status():
        # Bypass the media-processing mutex so progress remains responsive.
        services = context.require()
        return {
            **indexer.status(services.runtime.database),
            "album_category_revision": services.catalog.album_category_revision(),
            "navidrome_revision": getattr(services.catalog.navidrome_directory, "updated", ""),
        }

    @app.get("/api/artist")
    def artist(id: str):
        return context.require().catalog.artist(id, require_eligible=True, observe_classification=True)

    @app.get("/api/artist/overview")
    def artist_overview(id: str):
        catalog = context.require().catalog
        seen = time.time_ns() // 1_000_000
        artist = catalog.artist(id, require_eligible=True, materialize=True)
        artist_id = str(artist["id"])
        return {
            "artist": artist,
            "comp_albums": catalog.artist_comp_albums(artist_id, overview=catalog.storage is not None),
            "metadata": catalog.artist_overview_seed(artist, seen=seen),
        }

    @app.post("/api/artist/classification")
    def remember_artist_classification(payload: dict):
        try:
            saved = context.require().catalog.remember_artist_presentation(payload)
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        if not saved:
            return JSONResponse({"error": "Artist classification could not be saved"}, status_code=503)
        return {"saved": True}

    @app.get("/api/artist/thumbnail")
    def artist_thumbnail(id: str, evidence: bool = False):
        catalog = context.require().catalog
        if evidence:
            try:
                portrait, missing = catalog.artist_thumbnail(id, include_evidence=True)
            except KeyError:
                portrait, missing = None, None
            return JSONResponse(
                {"portrait": catalog.image(portrait) if portrait else "", "missing_artist_art": missing},
                headers={"Cache-Control": "no-store"},
            )
        portrait = catalog.artist_thumbnail(id)
        return FileResponse(portrait, headers={"Cache-Control": "private, max-age=300"})

    @app.post("/api/artist/unknown-profile")
    def unknown_artist_profile(payload: dict):
        catalog = context.require().catalog
        replace = payload.get("replace") is True
        artwork = []
        if not replace:
            assets = Path(__file__).with_name("static") / "assets"
            for kind, name, width, height in (
                ("artist", "Unknown Artist Portrait.png", 1800, 1800),
                ("banner", "Unknown Artist Banner.png", 1920, 1080),
            ):
                original = assets / name
                if catalog.storage:
                    destination = catalog.storage.path(
                        "unknown_portrait" if kind == "artist" else "unknown_banner"
                    ) / name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if not destination.exists():
                        try:
                            with destination.open("xb") as file:
                                file.write(original.read_bytes())
                        except FileExistsError:
                            pass
                    original = destination
                content = original.read_bytes()
                artwork.append({
                    "kind": kind, "name": name, "source": "Local", "acceptable": True,
                    "width": width, "height": height, "bytes": len(content), "image": catalog.image(content),
                })
        result = catalog.unknown_artist_profile(str(payload.get("artist_id", "")), replace=replace)
        if not replace:
            result["artwork"] = artwork
        return result

    @app.get("/api/artist/similar-thumbnail")
    def similar_artist_thumbnail(provider_id: str, name: str, cover_art: str):
        return FileResponse(
            context.require().catalog.similar_artist_thumbnail(
                provider_id, name, cover_art
            ),
            headers={"Cache-Control": "private, max-age=86400"},
        )

    def artist_metadata_response(id: str, *, refresh: bool):
        services = context.require()
        result = services.catalog.artist_metadata(id, refresh=refresh)
        if result.get("reason"):
            services.audit(
                "artist-metadata-unavailable",
                id,
                {"artist_id": id, "reason": result["reason"]},
                severity="warning",
                stage="provider",
                request_status="unavailable",
            )
        if not result.get("similar") and result.get("similar_reason"):
            services.audit(
                "similar-artists-unavailable",
                id,
                {"artist_id": id, "reason": result["similar_reason"]},
                severity="warning",
                stage="similar-artists",
                request_status="unavailable",
            )
        return result

    @app.get("/api/artist/metadata")
    def artist_metadata(id: str):
        return artist_metadata_response(id, refresh=False)

    @app.post("/api/artist/metadata/refresh")
    def refresh_artist_metadata(payload: dict):
        return artist_metadata_response(str(payload.get("id", "")), refresh=True)

    @app.get("/api/artist/comp-report")
    def comp_report(id: str):
        return context.require().comp_report(id)

    @app.get("/api/artist/comp-albums")
    def comp_albums(id: str):
        return context.require().catalog.artist_comp_albums(id)

    @app.get("/api/album")
    def album(id: str, part: Literal["full", "preview", "embedded"] = "full"):
        services = context.require()
        started = time.perf_counter()
        result = services.catalog.album(id, part=part)
        core.debug_log(f"album.open part={part} elapsed_ms={round((time.perf_counter() - started) * 1000)}")
        return result

    @app.get("/api/album/rating")
    def read_album_rating(id: str):
        services = context.require()
        return services.catalog.album_rating(services.album_row(id))

    @app.post("/api/album/rating")
    def save_album_rating(payload: dict):
        services = context.require()
        services.runtime.require_write()
        row = services.album_row(str(payload.get("id") or ""))
        return services.catalog.album_rating(row, change=payload)

    @app.post("/api/album/category")
    def set_album_category(payload: dict):
        services = context.require()
        album_id = str(payload.get("id", ""))
        category = str(payload.get("category", ""))
        result = services.catalog.set_album_category(album_id, category)
        services.audit(
            "album-category-choice",
            album_id,
            {"category": result["manual_category"] or "automatic"},
            scope={"album_id": album_id},
            stage="catalog",
            request_status="completed",
        )
        return result

    @app.post("/api/album/save-existing-artwork")
    def save_existing_album_artwork(payload: dict):
        album_id = payload.get("album_id")
        signature = payload.get("sha256")
        if not isinstance(album_id, str) or not album_id or not isinstance(signature, str) or len(signature) != 64:
            raise ValueError("Select an album with existing artwork")
        if context.jobs and context.jobs.find_live_album_job(album_id):
            raise ValueError("This album is already queued for embedding. Review Staging first.")
        return context.require().save_existing_album_artwork(album_id, signature)

    @app.get("/api/album/embedded-status")
    def album_embedded_status(id: str):
        return context.require().validate_album_embedding(id)


    @app.get("/api/fallback/tracks")
    def tracks(id: str):
        services = context.require()
        services.ensure_tracks(id)
        return services.catalog.fallback_tracks(id)

    def comp_artwork_selection(payload):
        artist_id = payload.get("artist_id", "")
        tracks = payload.get("tracks")
        if not isinstance(artist_id, str) or not isinstance(tracks, list) or not tracks or any(
            not isinstance(track, dict)
            or any(not isinstance(track.get(key), str) or not track[key] for key in ("album_id", "track_key", "sha256"))
            or len(track["sha256"]) != 64
            or any(value not in "0123456789abcdef" for value in track["sha256"])
            for track in tracks
        ):
            raise ValueError("Choose verified embedded artwork from the COMP report")
        return artist_id, tracks

    @app.post("/api/comp/local-matches")
    def comp_local_matches(payload: dict):
        artist_id = payload.get("artist_id", "")
        tracks = payload.get("tracks")
        if (not isinstance(artist_id, str) or not isinstance(tracks, list) or not tracks
                or any(not isinstance(t, dict) or any(not isinstance(t.get(k), str) or not t[k]
                       for k in ("album_id", "track_key")) for t in tracks)
                or (not artist_id and len({t["album_id"] for t in tracks}) != 1)):
            raise ValueError("Choose indexed tracks from one COMP report")
        return context.require().comp_local_matches(artist_id, tracks, count_only=payload.get("count_only") is True)

    @app.post("/api/fallback/save-existing-artwork")
    def save_existing_comp_artwork(payload: dict):
        return context.require().save_existing_comp_artwork(
            *comp_artwork_selection(payload), retry=payload.get("musicbrainz_retry") is True,
            accept_existing=payload.get("accept_existing") is True,
        )

    @app.post("/api/fallback/reset-cover-matches")
    def reset_cover_matches(payload: dict):
        if payload.get("confirmed") is not True:
            raise ValueError("Confirm the Cover Match reset first")
        artist_id, tracks = comp_artwork_selection(payload)
        if not artist_id and len({t["album_id"] for t in tracks}) != 1:
            raise ValueError("Choose tracks from one COMP album")
        services = context.require()
        if not services.runtime.processing.acquire(blocking=False):
            raise ValueError("Finish active processing before resetting cover matches")
        try:
            return services.reset_cover_matches(artist_id, tracks)
        finally:
            services.runtime.processing.release()

    @app.get("/api/fallback/track")
    def track(id: str, key: str):
        return context.require().catalog.fallback_track_preview(id, key)

    @app.get("/api/fallback/track-status")
    def track_status(id: str, key: str):
        return context.require().catalog.comp_track_status(id, key)

    @app.get("/api/fallback/thumbnail")
    def fallback_thumbnail(id: str, key: str):
        return Response(
            context.require().catalog.fallback_thumbnail(id, key),
            media_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=300"},
        )

    # Limit simultaneous full-size decodes as a large COMP review scrolls.
    @app.get("/api/image/{image_id}")
    def image(image_id: str, still: bool = False, comp_preview: Literal["thumb", "large"] | None = None,
              tile: Literal["card", "small"] | None = None):
        source = context.require().catalog.image_source("/api/image/" + image_id)
        if tile:
            return tile_response(source, 400 if tile == "card" else 160)
        if comp_preview:
            return tile_response(source, 160 if comp_preview == "thumb" else 1200, cache=False)
        if still:
            try:
                with Image.open(source if isinstance(source, Path) else BytesIO(source)) as opened:
                    if str(opened.format or "").casefold() == "webp" and int(getattr(opened, "n_frames", 1)) > 1:
                        opened.seek(0)
                        output = BytesIO()
                        opened.convert("RGBA").save(output, format="PNG")
                        return Response(output.getvalue(), media_type="image/png")
            except (OSError, ValueError):
                pass
        if isinstance(source, Path):
            if not source.is_file():
                raise KeyError("Artwork is unavailable")
            return FileResponse(source, headers={"Cache-Control": "private, no-cache, must-revalidate"})
        with Image.open(BytesIO(source)) as opened:
            media_type = Image.MIME.get(opened.format, "image/png")
        return Response(source, media_type=media_type)

    @app.get("/api/navidrome/schedule")
    def navidrome_schedule():
        context.require()
        return imports.schedule()

    @app.post("/api/navidrome/schedule")
    def save_navidrome_schedule(payload: dict):
        context.require()
        return imports.schedule(payload["minutes"])

    @app.post("/api/artist/navidrome")
    def refresh_artist_from_navidrome(payload: dict):
        return context.require().catalog.refresh_navidrome_artist(str(payload["id"]))

    @app.get("/api/artist/query")
    def artist_query(id: str):
        return context.require().catalog.artist_query(id)

    @app.post("/api/artist/query")
    def save_artist_query(payload: dict):
        return context.require().catalog.artist_query(str(payload["id"]), payload)

    @app.post("/api/search/artist")
    def search_artist(payload: dict):
        services = context.require()
        artist_id = str(payload.get("id", ""))
        result = services.catalog.search_artist(artist_id)
        services.audit(
            "artwork-provider-outcome",
            "Artist search",
            {"candidates": len(result.get("candidates", [])), "warnings": result.get("warnings", [])},
            scope={"artist_id": artist_id},
            stage="provider",
            request_status="completed-with-warnings" if result.get("warnings") else "completed",
        )
        return result

    @app.post("/api/search/album")
    def search_album(request: Request, payload: dict):
        services = context.require()
        album_id = str(payload.get("id", ""))
        release_id = payload.get("release_id")
        # Skip the indexed-release shortcut just as run_scan does, while
        # keeping STOP and previews scoped to the authenticated request.
        # Manual edition choices still need the session's selection cache.
        collection = payload.get("itunes_album_id")
        if collection is not None and (release_id or not isinstance(collection, str) or not collection.isdecimal()):
            raise ValueError("Select one iTunes album edition")
        market = payload.get("itunes_market")
        known = payload.get("known_collections", [])
        if market is not None and (market != "NL" or collection is not None or release_id
                or not isinstance(known, list) or len(known) > 50
                or not all(isinstance(key, str) and key.isdecimal() for key in known)):
            raise ValueError("Invalid iTunes market search")
        single = payload.get("single_album") is True and not release_id and collection is None and market is None
        preview = ScanPreview(None, services) if single else None
        if preview:
            preview.begin(album_id, 0)
        with observe_album_search(request, payload, preview) as lookup:
            if market == "NL":
                result = services.search_itunes_nl(album_id, set(known))
            elif collection is not None:
                result = services.search_itunes_edition(album_id, collection)
            else:
                result = services.search_album(
                    album_id, release_id, interactive_lookup=None if release_id else lookup,
                    session=None if single else request.state.session["csrf"], retry=lookup.retry,
                )
        services.audit(
            "artwork-provider-outcome",
            "Album search",
            {"candidates": len(result.get("candidates", [])), "warnings": result.get("warnings", [])},
            scope={"album_id": album_id},
            stage="provider",
            request_status="completed-with-warnings" if result.get("warnings") else "completed",
        )
        return result

    @app.post("/api/search/album/cancel")
    async def cancel_album_search(request: Request, payload: dict):
        search_id = str(payload.get("search_id") or "")
        if not search_id or len(search_id) > 100:
            raise ValueError("Choose an active search")
        with album_searches_lock:
            activity = album_searches.get((request.state.session["csrf"], search_id))
            if activity:
                activity.stop_event.set()
            return {"cancelled": activity is not None}

    @app.get("/api/search/album/progress")
    def album_search_progress(request: Request, search_id: str = Query(max_length=100)):
        key = (request.state.session["csrf"], search_id)
        with album_searches_lock:
            activity = album_searches.get(key)
        progress = {"message": activity.message if activity else None}
        if activity and activity.preview and not activity.cancelled():
            progress["scan_preview"] = activity.preview.snapshot(0)
        return progress

    @app.post("/api/musicbrainz")
    def musicbrainz(request: Request, payload: dict):
        value = payload
        services = context.require()
        album_id = str(value.get("album_id", ""))
        advanced = value.get("advanced")
        if advanced is not None and not isinstance(advanced, dict):
            raise ValueError("Enter MusicBrainz search fields as an object.")
        with observe_album_search(request, payload):
            result = services.musicbrainz(
                album_id, value.get("artist"), value.get("title"),
                advanced=advanced, session=request.state.session["csrf"],
            )
        services.audit(
            "musicbrainz-outcome",
            album_id,
            {"results": len(result["candidates"]), "candidate_failover": "releases" not in result,
             "releases": len(result.get("releases", []))}
            if isinstance(result, dict) else {"results": len(result)},
            scope={"album_id": album_id},
            stage="provider",
            request_status="completed" if result else "empty",
        )
        return result

    @app.post("/api/musicbrainz/artwork-preview")
    def musicbrainz_artwork_preview(request: Request, payload: dict):
        with observe_album_search(request, payload):
            return context.require().musicbrainz_artwork_preview(payload)

    @app.post("/api/preview/render")
    def preview(payload: dict):
        return context.require().preview(payload)

    @app.post("/api/preview/upscale")
    def upscale(payload: dict):
        value = payload
        value["upscale"] = True
        return context.require().preview(value)

    @app.post("/api/artwork/cover")
    def write_cover(payload: dict):
        return context.require().write_cover(payload)

    @app.post("/api/artwork/artist")
    def write_artist(payload: dict):
        return context.require().write_artist(payload)

    @app.post("/api/bypass")
    def bypass(payload: dict):
        value = payload
        return context.require().bypass(
            str(value.get("album_id", "")), bool(value.get("enabled", True))
        )

    def repair_comp(payload: dict, *, artist_required: bool):
        services = context.require()
        context.runtime.require_write()
        artist_id = str(payload.get("artist_id", "")).strip()
        if artist_required and not artist_id:
            raise ValueError("Choose the Artist COMP Report before repairing a track")
        with context.runtime.processing:
            return services.repair_comp_track(
                str(payload.get("album_id", "")),
                str(payload.get("track_key", "")),
                artist_id if artist_required else "",
            )

    @app.post("/api/comp/repair")
    def full_comp_repair(payload: dict):
        return repair_comp(payload, artist_required=False)

    @app.post("/api/artist/comp-repair")
    def artist_comp_repair(payload: dict):
        return repair_comp(payload, artist_required=True)

    @app.post("/api/comp/embed")
    def full_comp_embed(payload: dict):
        value = dict(payload)
        value.pop("artist_id", None)
        value.pop("artist_name", None)
        return context.require().embed_comp_track(value)

    @app.post("/api/comp/thumbnail-preview")
    def full_comp_thumbnail_preview(payload: dict):
        value = dict(payload)
        value.pop("artist_id", None)
        value.pop("artist_name", None)
        return context.require().prepare_comp_thumbnail(value)

    @app.post("/api/artist/comp-embed")
    def artist_comp_embed(payload: dict):
        if not str(payload.get("artist_id", "")).strip():
            raise ValueError("Choose the Artist COMP Report before embedding a track")
        return context.require().embed_comp_track(payload)

    @app.post("/api/artist/comp-thumbnail-preview")
    def artist_comp_thumbnail_preview(payload: dict):
        if not str(payload.get("artist_id", "")).strip():
            raise ValueError("Choose the Artist COMP Report before preparing a thumbnail")
        return context.require().prepare_comp_thumbnail(payload)

    @app.get("/api/jobs")
    def jobs():
        context.require()
        # PostgreSQL job payloads are JSONB and JobQueue.list normalizes both
        # timestamps. Encode this snapshot once in the sync worker. Returning
        # a list sends every nested history entry through jsonable_encoder on
        # the event loop, the stack in both fatal crash reports.
        queue = context.jobs
        stage = "snapshot"
        try:
            snapshot = queue.list() if queue else []
            stage = "encode"
            return JSONResponse(snapshot)
        except Exception as exc:
            # No job payload, decision or path belongs in a polling error.
            core.runtime_log("error", f"webgui.jobs.failed stage={stage} error={type(exc).__name__}")
            raise

    @app.get("/api/jobs/control-state")
    def job_control_state():
        context.require()
        return context.jobs.control_state() if context.jobs else {
            "pause_after_album": False,
            "pause_all_albums": False,
        }

    @app.get("/api/jobs/staged-album-diagnostic")
    def staged_album_diagnostic(id: str, revision: str):
        context.require()
        queue = context.jobs
        result = queue.diagnose_staged_album(id, revision) if queue else None
        return {
            "id": id,
            "revision": revision,
            "diagnostic": result if context.jobs is queue else None,
        }

    @app.post("/api/jobs")
    def stage_job(request: Request, payload: dict):
        services = context.require()
        value = payload
        kind = value.get("kind")
        payload = dict(value.get("payload", {}))
        audit_context = {
            "action_id": request.state.action_id,
            "trace_id": request.state.trace_id,
        }
        if not context.jobs:
            raise ValueError("The job worker is unavailable")
        if kind == "embed-album":
            old = context.jobs.find_live_album_job(payload.get("album_id"))
            if old:
                services.audit(
                    "job-deduplicated",
                    str(kind),
                    {"already_queued": True},
                    action_id=request.state.action_id,
                    trace_id=request.state.trace_id,
                    job_id=old["id"],
                    scope={"album_id": payload.get("album_id", "")},
                    stage="queue",
                    request_status="existing",
                )
                return {"id": old["id"], "already_queued": True}
            if "album_choice" in payload:
                payload = services.stage_album(payload, session=request.state.session["csrf"])
            else:
                payload = services.stage_album(payload)
            payload["_audit"] = audit_context
            try:
                # Only an explicit Embed Album click queues this verified snapshot.
                # Never promote a previously staged selection or start the batch.
                immediate = value.get("embed_now") is True
                if immediate:
                    payload["embed_now"] = True
                result = context.jobs.enqueue(str(kind), payload, staged=not immediate)
            except Exception:
                services.remove_staged_artwork(payload)
                raise
            if result.get("already_queued"):
                services.remove_staged_artwork(payload)
            return result
        if kind == "comp":
            context.runtime.require_write()
            payload = services.validate_comp_payload(payload)
        payload["_audit"] = audit_context
        return context.jobs.enqueue(str(kind), payload, staged=kind == "embed-album")

    @app.post("/api/jobs/comp-batch")
    def stage_comp_batch(request: Request, payload: dict):
        services = context.require()
        if not context.jobs:
            raise ValueError("The job worker is unavailable")
        context.runtime.require_write()
        artist_id = str(payload.get("artist_id", "")).strip()
        groups = payload.get("groups")
        if not artist_id or not isinstance(groups, list) or not groups:
            raise ValueError("Choose an Artist COMP Report with explicit albums")
        audit_context = {
            "action_id": request.state.action_id,
            "trace_id": request.state.trace_id,
        }
        jobs = []
        for group in groups:
            if not isinstance(group, dict):
                raise ValueError("Invalid Artist COMP album selection")
            job = services.validate_comp_payload({
                "artist_id": artist_id,
                "album_id": group.get("album_id"),
                "track_keys": group.get("track_keys"),
                **({"local_matches": group["local_matches"]} if "local_matches" in group else {}),
            })
            job["_audit"] = audit_context
            jobs.append(job)
        return context.jobs.enqueue_comp_batch(jobs)

    @app.post("/api/jobs/action")
    def queue_action(payload: dict):
        context.require()
        value = payload
        if not context.jobs:
            raise ValueError("The job worker is unavailable")
        return context.jobs.action(
            str(value.get("action", "")),
            value.get("id"),
            value.get("value"),
            value.get("nonce"),
            value.get("kind"),
        )

    @app.post("/api/artwork/upload")
    def upload(payload: dict):
        services = context.require()
        body = base64.b64decode(str(payload.get("data", "")), validate=True)
        if len(body) > 25 * 1024 * 1024:
            raise ValueError("Image upload exceeds 25 MB")
        from webgui.imaging import adjusted, encode

        image = adjusted(body)
        with context.runtime.temporary_files.workspace("uploads") as directory:
            path = directory / (uuid4().hex + ".png")
            path.write_bytes(encode(image))
            image_handle = services.catalog.image(path)
            size = path.stat().st_size
        return {
            "image": image_handle,
            "name": str(payload.get("name", "Uploaded artwork"))[:200],
            "source": "Local",
            "width": image.width,
            "height": image.height,
            "bytes": size,
            "kind": "cover",
            "acceptable": True,
        }


    @app.get("/guide")
    def guide():
        return FileResponse(ASSETS / "guide.html")

    local_review.install(app, storage, imports)
    app.mount("/", StaticFiles(directory=ASSETS, html=True), name="workspace")
    return app


def application():
    return create_app()
