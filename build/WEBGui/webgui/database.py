"""WebGUI opens only its own PostgreSQL database."""
from contextlib import contextmanager
from pathlib import Path
import os

import psycopg
from psycopg.rows import dict_row

SCHEMA = Path(__file__).with_name("library.sql").read_text(encoding="utf8")


@contextmanager
def connect(storage):
    with psycopg.connect(
        host=os.environ.get("SPLINED_PG_HOST", "postgres"),
        port=int(os.environ.get("SPLINED_PG_PORT", "5432")),
        user="splined_v4", dbname="splined_v4",
        password=storage.credential("postgres").read_text().strip(),
        options="-c search_path=public", connect_timeout=5, row_factory=dict_row,
    ) as db:
        yield db


def initialize(db, owner):
    if db.info.dbname != "splined_v4" or db.info.user != "splined_v4":
        raise ValueError("A dedicated SPLINED v4 database is required")
    if not db.execute("SELECT to_regclass('public.installation') AS id").fetchone()["id"]:
        if db.execute("""
            SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema'
            LIMIT 1
        """).fetchone():
            raise ValueError("Refusing a nonempty database")
        db.execute(SCHEMA)
        db.execute("INSERT INTO installation VALUES (1, %s, 'webgui')", (owner,))
    assert_owner(db, owner)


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
