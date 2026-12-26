"""PostgreSQL catalog access and compatibility for the existing policy queries.

"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
import os
from pathlib import Path
from urllib.parse import urlsplit
import re
import threading
from typing import Any

import psycopg

from psycopg_pool import ConnectionPool
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row


DEFAULT_POOL_MAX_SIZE = 8
DEFAULT_POOL_TIMEOUT_SECONDS = 5.0


def deployment_database_url():
    return "postgresql://"


def earlier_major_patterns(application_version: str) -> list[str]:
    """Match only prior majors. A v4 candidate can precede a 3.x release."""
    current = int(application_version.partition(".")[0])
    return [f"{major}.%" for major in range(current)]


class Row(dict):
    def __getitem__(self, key):
        return (
            list(self.values())[key]
            if isinstance(key, int)
            else super().__getitem__(key)
        )


class Cursor:
    def __init__(self, cursor):
        self.cursor = cursor

    def fetchone(self):
        row = self.cursor.fetchone()
        return Row(row) if row is not None else None

    def fetchall(self):
        return [Row(row) for row in self.cursor.fetchall()]

    def __iter__(self):
        for row in self.cursor:
            yield Row(row)

    @property
    def rowcount(self):
        return self.cursor.rowcount

    @property
    def description(self):
        return self.cursor.description


def policy_sql(statement: str, params: Any = ()) -> tuple[str, Any]:
    """Adapt parameter syntax used by the established Python artwork policies."""
    statement = re.sub(r"\s+COLLATE\s+NOCASE\b", "", statement, flags=re.I)
    statement = re.sub(r"\bLIKE\b", "ILIKE", statement, flags=re.I)
    if isinstance(params, Mapping):
        statement = re.sub(r"(?<!:):([A-Za-z_]\w*)", r"%(\1)s", statement)
    else:
        # Existing policy SQL uses bound parameters and has no question marks
        # in string literals. PostgreSQL percent literals must remain escaped.
        statement = statement.replace("%", "%%").replace("?", "%s")
    return statement, params


class Connection:
    def __init__(self, raw, release=None):
        self.raw = raw
        self._release = release
        self._closed = False

    def execute(self, statement: str, params=()):
        if statement.strip().upper().startswith("PRAGMA"):
            return Cursor(self.raw.execute("SELECT 1 AS ignored"))
        statement, params = policy_sql(statement, params)
        return Cursor(self.raw.execute(statement, params or None))

    @staticmethod
    def comp_album_artist_evidence() -> str:
        """Supply legacy local COMP evidence without using it as Album identity."""
        first_id = "lower(substr(trim(representative.musicbrainz_artistid),1,36))"
        return (
            "COALESCE(NULLIF(trim(ar.musicbrainz_artistid),''),"
            f"(SELECT min({first_id}) FROM tracks representative "
            "WHERE representative.album_key=al.album_key AND representative.path=al.representative_file "
            f"HAVING count(DISTINCT {first_id})=1))"
        )

    def executemany(self, statement: str, rows):
        rows = list(rows)
        if not rows:
            return
        statement, _ = policy_sql(statement, rows[0])
        with self.raw.cursor() as cursor:
            cursor.executemany(statement, rows)

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._release is None:
            self.raw.close()
        else:
            if self.raw.info.transaction_status not in {
                TransactionStatus.IDLE,
                TransactionStatus.UNKNOWN,
            }:
                self.raw.rollback()
            self._release(self.raw)

    def __enter__(self):
        return self

    def __exit__(self, exception_type, exception, traceback):
        try:
            self.rollback() if exception_type else self.commit()
        finally:
            # ``Database.connect()`` is intentionally usable as a normal
            # context manager.  Always return its raw session to the bounded
            # pool here; otherwise periodic health checks permanently consume
            # one slot until WebGUI eventually times out and is restarted.
            self.close()


class Database:
    def __init__(
        self,
        url: str,
        *,
        storage=None,
        pool_max_size: int = DEFAULT_POOL_MAX_SIZE,
        pool_timeout: float = DEFAULT_POOL_TIMEOUT_SECONDS,
    ):
        if not url.startswith(("postgresql://", "postgres://")):
            raise ValueError("SPLINED_DATABASE_URL must be a PostgreSQL connection URL")
        if not 1 <= int(pool_max_size) <= 32:
            raise ValueError("PostgreSQL pool_max_size must be from 1 through 32")
        if float(pool_timeout) <= 0:
            raise ValueError("PostgreSQL pool_timeout must be positive")
        from .database import connection_parameters
        from .storage import installation_storage
        self.storage = storage or installation_storage()
        self.parameters = connection_parameters(self.storage)
        self._url = url
        self._pool_max_size = int(pool_max_size)
        self._pool_timeout = float(pool_timeout)
        self._pool = None
        self._pool_lock = threading.Lock()

    def __repr__(self):
        return "PostgreSQL catalog"

    def connect(self):
        pool = self._connection_pool()
        raw = pool.getconn(timeout=self._pool_timeout)
        # Callers may deliberately use autocommit for read-only lookup work.
        # Never let that session mode leak through the pool into a later
        # generation publication, which must be one atomic transaction.
        if raw.info.transaction_status not in {
            TransactionStatus.IDLE,
            TransactionStatus.UNKNOWN,
        }:
            raw.rollback()
        raw.autocommit = False
        return Connection(
            raw,
            release=pool.putconn,
        )

    def _connection_pool(self):
        if self._pool is not None:
            return self._pool
        with self._pool_lock:
            if self._pool is None:
                # min_size=0 keeps application startup independent of database
                # connection establishment. The finite maximum reserves server
                # capacity for interactive work while an index generation runs.
                pool = ConnectionPool(
                    conninfo="",
                    min_size=0,
                    max_size=self._pool_max_size,
                    timeout=self._pool_timeout,
                    kwargs={**self.parameters, "row_factory": dict_row,
                            "options": "-c search_path=splined_workspace"},
                    open=False,
                    name="splined-webgui",
                )
                pool.open(wait=False)
                self._pool = pool
        return self._pool

    def pool_stats(self) -> dict[str, int]:
        pool = self._pool
        stats = pool.get_stats() if pool is not None else {}
        return {
            "max_size": self._pool_max_size,
            "pool_size": int(stats.get("pool_size", 0)),
            "pool_available": int(stats.get("pool_available", 0)),
            "requests_waiting": int(stats.get("requests_waiting", 0)),
        }

    def close(self):
        with self._pool_lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.close()

    def target(self) -> str:
        """Return a credential-free database identity for destructive confirms."""
        p = self.parameters
        return f"{p['host']}:{p['port']}/{p['dbname']}"

    def reset_application_data(self) -> dict[str, object]:
        """Atomically empty SPLINED data while preserving schema, indexes, and admin login.

        This deliberately names every table owned by the accepted schema. An
        unexpected future/reserved table is never discovered and truncated
        implicitly; a new foreign-key dependency therefore stops the reset
        transaction for explicit review instead of broadening its scope.
        """
        tables = (
            "catalog_generation_albums",
            "catalog_index_events",
            "catalog_change_manifest",
            "catalog_index_state",
            "catalog_generations",
            "artist_album_appearances",
            "album_categories",
            "artist_search_queries",
            "artist_profiles",
            "compilation_track_artwork",
            "compilation_album_progress",
            "recording_release_candidates",
            "recording_release_lookups",
            "album_refresh_review_queue",
            "tracks",
            "albums",
            "artists",
            "cache_entries",
            "cache_history",
            "db_maintenance_state",
            "picker_inventory",
            "retired_album_paths",
            "web_jobs",
            "web_audit",
            "web_audit_sessions",
        )
        with closing(self.connect()) as db, db:
            db.raw.execute("SELECT pg_advisory_xact_lock(741520205)")
            from .setup import settings
            from .database import assert_owner
            if db.raw.info.dbname not in {"splined_v4", "splined_dev4"}:
                raise ValueError("Database reset requires the selected v4 installation")
            db.raw.execute("SET LOCAL search_path=public")
            assert_owner(db.raw, settings(self.storage)["installation"])
            db.raw.execute("TRUNCATE TABLE public.credits, public.tracks, public.verified_art")
            db.raw.execute("DROP TABLE IF EXISTS public.navidrome_import")
            db.raw.execute("SET LOCAL search_path=splined_workspace,public")
            before = {
                name: int(
                    db.raw.execute(f'SELECT count(*) AS n FROM "{name}"').fetchone()["n"]
                )
                for name in ("artists", "albums", "tracks")
            }
            identifiers = psycopg.sql.SQL(", ").join(
                psycopg.sql.Identifier(name) for name in tables
            )
            db.raw.execute(
                psycopg.sql.SQL("TRUNCATE TABLE {} RESTART IDENTITY").format(
                    identifiers
                )
            )
            db.raw.execute(
                "INSERT INTO catalog_index_state(singleton,catalog_state) "
                "VALUES(TRUE,'initializing')"
            )
        return {
            "backend": "PostgreSQL",
            "target": self.target(),
            "removed": before,
            "artists": 0,
            "albums": 0,
            "tracks": 0,
            "schema_preserved": True,
            "admin_preserved": True,
        }

    def migrate(self):
        applied = []
        cleanup = {"pre_v3_audit": 0}
        migrations = sorted(Path(__file__).with_name("migrations").glob("*.sql"))
        target = max(
            (int(migration.name.split("_", 1)[0]) for migration in migrations),
            default=0,
        )
        with closing(self.connect()) as db, db:
            # One schema owner at a time, including simultaneous container starts.
            db.raw.execute("SELECT pg_advisory_xact_lock(741520204)")
            db.raw.execute(
                "CREATE TABLE IF NOT EXISTS web_schema_versions (version INTEGER PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
            for migration in migrations:
                version = int(migration.name.split("_", 1)[0])
                if db.raw.execute(
                    "SELECT 1 FROM web_schema_versions WHERE version=%s", (version,)
                ).fetchone():
                    continue
                db.raw.execute(migration.read_text(encoding="utf-8"))
                db.raw.execute(
                    "INSERT INTO web_schema_versions(version) VALUES(%s)", (version,)
                )
                applied.append(version)
            current = int(
                db.raw.execute(
                    "SELECT coalesce(max(version),0) AS version FROM web_schema_versions"
                ).fetchone()["version"]
            )
        return {
            "current": current,
            "target": target,
            "applied": applied,
            "automatic": True,
            "cleanup": cleanup,
        }

    def upgrade_status(self, application_version: str, *, navidrome_connected=False) -> dict[str, object]:
        """Report older records without changing their original version stamps."""
        earlier = earlier_major_patterns(application_version)
        with closing(self.connect()) as db:
            # 3.0.58 shipped the v4 Navidrome workspace. An unchanged import
            # deliberately retains its original stamps. Only treat that handoff
            # as compatible when the committed directory is the active catalog.
            compatible = ""
            if (navidrome_connected and application_version.startswith("4.")
                    and db.raw.execute("SELECT to_regclass('public.navidrome_import') AS id").fetchone()["id"]
                    and db.raw.execute(
                        "SELECT 1 FROM public.navidrome_import i JOIN catalog_index_state c "
                        "ON c.active_generation_id=i.fingerprint "
                        "WHERE i.singleton AND c.singleton AND c.catalog_state='ready' AND i.fingerprint<>''"
                    ).fetchone()):
                compatible = "3.0.58"
            counts = db.raw.execute(
                " UNION ALL ".join(
                    f"SELECT '{table}' AS source, count(*) AS total, "
                    f"count(*) FILTER (WHERE {column} <> %s) AS actionable "
                    f"FROM {table} WHERE {column} LIKE ANY(%s)"
                    for table, column in (("artists", "splined_version"), ("albums", "splined_version"),
                                          ("tracks", "splined_version"), ("web_audit", "application_version"))
                ), (compatible, earlier) * 4,
            ).fetchall()
            catalog_by_table = {r["source"]: r["total"] for r in counts if r["source"] != "web_audit"}
            audit = next(r for r in counts if r["source"] == "web_audit")
        recommendations = []
        if any(r["actionable"] for r in counts if r["source"] != "web_audit"):
            recommendations.append(
                "Run Full Refresh Library Index to revalidate earlier-major catalog records"
            )
        if audit["actionable"]:
            recommendations.append(
                "Review diagnostic retention because earlier-major audit records remain"
            )
        return {
            "application_version": application_version,
            "catalog_older_major_records": sum(catalog_by_table.values()),
            "catalog_older_major_by_table": catalog_by_table,
            "audit_older_major_records": audit["total"],
            "recommendations": recommendations,
        }
