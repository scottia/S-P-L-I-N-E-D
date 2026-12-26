"""WebGUI opens only its own PostgreSQL database."""
from contextlib import contextmanager
from pathlib import Path
import os

import psycopg
from psycopg.rows import dict_row

SCHEMA = Path(__file__).with_name("library.sql").read_text(encoding="utf8")
DEV_DATABASE = "splined_dev4"
PRODUCTION_DATABASE = "splined_v4"


def dev_connection():
    """The single-service development Compose passes the existing server login."""
    if os.environ.get("PGDATABASE") != DEV_DATABASE:
        raise ValueError(f"Set SPLINEDEV4_POSTGRES_DB={DEV_DATABASE}")
    return external_connection()


def external_connection():
    """Use the server login only for an explicitly selected, dedicated database."""
    name = os.environ.get("PGDATABASE")
    if name not in (PRODUCTION_DATABASE, DEV_DATABASE):
        raise ValueError(f"Set PGDATABASE={PRODUCTION_DATABASE} for the splined service")
    for key in ("PGHOST", "PGUSER", "PGPASSWORD"):
        if not os.environ.get(key):
            raise ValueError(f"Missing {key} for the existing PostgreSQL server")
    return dict(host=os.environ["PGHOST"], port=int(os.getenv("PGPORT", "5432")),
                user=os.environ["PGUSER"], password=os.environ["PGPASSWORD"],
                dbname=name, connect_timeout=5)


def prepare_dev_database():
    """First start only. Existing databases need no cluster-level privileges."""
    _prepare_database(dev_connection())


def prepare_production_database():
    if os.environ.get("PGDATABASE") != PRODUCTION_DATABASE:
        raise ValueError(f"The splined service requires PGDATABASE={PRODUCTION_DATABASE}")
    _prepare_database(external_connection())


def _prepare_database(params):
    name = params["dbname"]
    try:
        with psycopg.connect(**params):
            return
    except psycopg.OperationalError as original:
        # libpq does not always return SQLSTATE for a missing database on connect.
        with psycopg.connect(**dict(params, dbname="postgres"), autocommit=True,
                             options="-c search_path=pg_catalog") as admin:
            if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s",
                             (name,)).fetchone():
                raise original
            try:
                admin.execute(psycopg.sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(
                    psycopg.sql.Identifier(name)))
            except psycopg.errors.InsufficientPrivilege as error:
                raise ValueError(f"Have the server administrator create an empty {name} "
                                 "database owned by the existing PGUSER") from error


def connection_parameters(storage):
    if "PGDATABASE" in os.environ:
        params = external_connection()
    else:
        params = dict(host=os.environ.get("SPLINED_PG_HOST", "postgres"),
                      port=int(os.environ.get("SPLINED_PG_PORT", "5432")),
                      user=PRODUCTION_DATABASE, dbname=PRODUCTION_DATABASE, connect_timeout=5,
                      password=storage.credential("postgres").read_text().strip())
    return params


@contextmanager
def connect(storage):
    with psycopg.connect(**connection_parameters(storage), options="-c search_path=public", row_factory=dict_row) as db:
        yield db


def initialize(db, owner):
    if "PGDATABASE" in os.environ:
        params = external_connection()
        expected = params["dbname"], params["user"]
    else:
        expected = PRODUCTION_DATABASE, PRODUCTION_DATABASE
    if (db.info.dbname, db.info.user) != expected:
        raise ValueError("A dedicated SPLINED v4 database is required")
    if not db.execute("SELECT to_regclass('public.installation') AS id").fetchone()["id"]:
        require_empty(db)
        db.execute(SCHEMA)
        db.execute("INSERT INTO installation VALUES (1, %s, 'webgui')", (owner,))
    assert_owner(db, owner)
    if not db.execute("SELECT to_regclass('public.navidrome_song_title') AS id").fetchone()["id"]:
        # Upgrade either v4 import format once, in the same transaction as the
        # index. Rebuild only derived keys, using the stored Navidrome credits.
        from .library import song_key
        db.execute("ALTER TABLE public.tracks ADD COLUMN IF NOT EXISTS song_key TEXT")
        db.execute("DROP INDEX IF EXISTS public.navidrome_song")
        db.execute("CREATE TEMP TABLE title_keys(path text, value text) ON COMMIT DROP")
        rows = db.execute("""SELECT t.path,t.title,array_agg(c.artist_id) AS credits
            FROM public.tracks t JOIN public.credits c ON c.path=t.path
            WHERE t.source_track<>'' GROUP BY t.path""")
        with db.cursor().copy("COPY title_keys FROM STDIN") as copy:
            for row in rows:
                copy.write_row((row["path"], song_key(row["title"], row["credits"])))
        db.execute("""UPDATE public.tracks t SET song_key=k.value FROM title_keys k
            WHERE t.path=k.path AND t.song_key IS DISTINCT FROM k.value""")
        _, _, lookup = SCHEMA.partition("-- Navidrome song lookup")
        db.execute(lookup.replace("CREATE VIEW ", "CREATE OR REPLACE VIEW "))


def require_empty(db):
    if db.execute("""
        SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema'
        LIMIT 1
    """).fetchone():
        raise ValueError("Refusing a nonempty database")


def assert_owner(db, owner):
    if db.execute("SELECT owner_id, client FROM installation").fetchall() != [
        dict(owner_id=owner, client="webgui")
    ]:
        raise ValueError("This database belongs to another installation")


def refresh(db, tracks):
    # One transaction. A failed or empty read retains the last usable library.
    if not tracks:
        raise ValueError("No readable tracks. Previous library retained.")
    db.execute("DELETE FROM tracks")
    with db.cursor() as cursor:
        with cursor.copy("COPY tracks FROM STDIN") as stream:
            for t in tracks:
                stream.write_row(t.row())
        with cursor.copy("COPY credits FROM STDIN") as stream:
            for t in tracks:
                for i, artist_id in enumerate(t.credits):
                    stream.write_row((t.path, i, artist_id))
