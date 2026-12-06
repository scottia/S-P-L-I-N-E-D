"""Logical PostgreSQL migration and independent outbox outage with disposable servers."""

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import hashlib
import os
import shutil
import socket
import tempfile
import unittest
from unittest.mock import patch

import psycopg
from psycopg.types.json import Jsonb
from webgui.coordination import current_rows, current_track_rows
from webgui.database import Database
from webgui.services import Services
from webgui.storage import Storage
from webgui.storage_migration import apply, inventory
from webgui.storage_postgres_migration import SOURCE_ENV, TARGET_ENV, bind_target, review
from webgui.tempfiles import mark_conversion_backup


class UnprovisionedTargetTests(unittest.TestCase):
    def test_source_review_and_explicit_destination_attestation(self):
        source = ["123", "origin", "456"]
        target = ["789", "evaluation", "111"]
        plan = {"target_database": "evaluation", "target_endpoint": "isolated:5432",
                "unprovisioned_target": True}
        connections = {
            SOURCE_ENV: {"host": "original", "port": "5432"},
            TARGET_ENV: {"host": "isolated", "port": "5432"},
        }
        with patch("webgui.storage_postgres_migration.connect") as connect, \
                patch("webgui.storage_postgres_migration.credentials", side_effect=connections.__getitem__), \
                patch("webgui.storage_postgres_migration.inspect_source",
                      return_value=(source, [], [], {}, {})), \
                patch("webgui.storage_postgres_migration.identity", return_value=target):
            entry, _ = review(plan)
            connect.assert_called_once_with(SOURCE_ENV)
            self.assertIsNone(entry["destination_identity"])
            self.assertEqual(entry["destination"], "isolated:5432/evaluation")
            with self.assertRaisesRegex(ValueError, "independently verified"):
                bind_target(entry, None)
            with self.assertRaisesRegex(ValueError, "differs"):
                bind_target(entry, "123")
            self.assertEqual(bind_target(entry, "789")["destination_identity"], target)
            self.assertIsNone(entry["destination_identity"])


@unittest.skipUnless(
    os.environ.get("SPLINED_STORAGE_V2_PG_FIXTURES") == "1"
    and os.environ.get("SPLINED_MIGRATION_SOURCE_PG")
    and os.environ.get("SPLINED_MIGRATION_TARGET_PG")
    and shutil.which("pg_dump") and shutil.which("psql"),
    "Requires independent disposable native PostgreSQL source and target with client utilities",
)
class StoragePostgresMigrationTests(unittest.TestCase):
    def test_logical_migration_and_album_and_comp_outbox_outage(self):
        source_url = os.environ["SPLINED_MIGRATION_SOURCE_PG"]
        target_url = os.environ["SPLINED_MIGRATION_TARGET_PG"]
        with psycopg.connect(source_url) as origin, psycopg.connect(target_url) as target:
            self.assertRegex(origin.info.dbname, r"^splined_storage_v2_fixture_source(?:_[0-9]+)?$")
            self.assertRegex(target.info.dbname, r"^splined_storage_v2_eval(?:_[0-9]+)?$")
            target_database = target.info.dbname
            self.assertEqual(origin.info.host, "127.0.0.1")
            self.assertEqual(target.info.host, "127.0.0.1")
            for connection in (origin, target):
                self.assertIsNone(connection.execute("SELECT to_regclass('public.artists')").fetchone()[0])
        source = Database(source_url)
        try:
            source.migrate()
        finally:
            source.close()
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory)
            legacy = fixture / "_common"
            legacy.mkdir()
            target_root = Storage(fixture / "v2_common")
            music = fixture / "music"
            folder = music / "Artist" / "Album"
            folder.mkdir(parents=True)
            file = folder / "Track.mp3"
            config = legacy / "config.toml"
            config.write_text(
                "config_version = 5\nmode = 'read'\n[scan]\ncache_dir = '/cache'\n"
                "[credentials]\ncredential_dir = '/credentials'\n",
                encoding="utf-8",
            )
            prepared, cover = uuid4().hex + ".jpg", uuid4().hex + ".jpg"
            staged = legacy / "staged-artwork"
            staged.mkdir()
            for name in (cover, prepared, "unreferenced.jpg"):
                (staged / name).write_bytes(name.encode())
            recovery = legacy / "embedded-backups"
            recovery.mkdir()
            image = recovery / ("d" * 64 + ".image")
            image.write_bytes(b"recovery fixture material")
            mark_conversion_backup(image, committed=False)
            album = {"album_key": "fixture-album", "path": str(folder)}
            track = {"track_key": "fixture-track", "path": str(file)}
            with psycopg.connect(source_url) as connection:
                connection.execute(
                    "INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) "
                    "VALUES('fixture-artist','Artist',%s,'now','now','now','fixture')",
                    (str(folder.parent),),
                )
                connection.execute(
                    "INSERT INTO albums(album_key,artist_key,album_name,path,tag_signature,created_at,updated_at,last_seen_at,splined_version) "
                    "VALUES('fixture-album','fixture-artist','Album',%s,'tag-evidence','now','now','now','fixture')",
                    (str(folder),),
                )
                connection.execute(
                    "INSERT INTO tracks(track_key,album_key,path,title,artist_name,file_size,file_mtime_ns,updated_at,splined_version) "
                    "VALUES('fixture-track','fixture-album',%s,'Track','Artist',123,456,'now','fixture')",
                    (str(file),),
                )
                connection.execute(
                    "INSERT INTO web_jobs(id,kind,state,payload) VALUES('fixture-job','embed-album','paused',%s)",
                    (Jsonb({"album_id": "fixture-album", "album_path": str(folder),
                            "prepared_file": prepared, "sha256": hashlib.sha256(prepared.encode()).hexdigest(),
                            "cover_file": cover, "cover_sha256": hashlib.sha256(cover.encode()).hexdigest(),
                            "embedded_side": 300}),),
                )
            with socket.socket() as witness:
                witness.bind(("127.0.0.1", 0))
                unavailable = Database(
                    f"postgresql://unused@127.0.0.1:{witness.getsockname()[1]}/unavailable",
                    pool_timeout=0.15,
                )
                old = Services.__new__(Services)
                old.runtime = SimpleNamespace(cache=legacy, music=music, database=unavailable)
                album_event = old.record_album_write(album, "write-cover")
                track_event = old.record_comp_track_write(album, track, "embed-comp-track", "e" * 64)
                self.assertFalse(album_event["durable"])
                self.assertFalse(track_event["durable"])
                unavailable.close()
            plan = {
                "source_root": str(legacy), "destination_root": str(target_root.root),
                "postgres": {"target_database": target_database},
                "webgui": {
                    "config": str(config), "mounts": {"/cache": str(legacy), "/credentials": str(legacy)},
                    "runtime_root": str(target_root.root),
                },
            }
            manifest = inventory(plan)
            self.assertFalse(target_root.root.exists())
            result = apply(manifest, "postgres-fixture")
            self.assertEqual(result["status"], "complete")
            self.assertEqual({item["status"] for item in apply(manifest, "postgres-fixture")["results"]}, {"identical"})
            for purpose in ("album_outbox", "comp_outbox"):
                self.assertTrue(target_root.path(purpose).is_file())
            self.assertEqual(set(path.name for path in target_root.path("staged_artwork").iterdir()), {cover, prepared})
            self.assertEqual(set(path.name for path in target_root.path("embedded_originals").iterdir()),
                             {image.name, image.name + ".splined-conversion.json"})
            target = Database(target_url)
            self.addCleanup(target.close)
            with closing(target.connect()) as db:
                job = db.execute("SELECT id,state,payload FROM web_jobs").fetchone()
                self.assertEqual((job["id"], job["state"]), ("fixture-job", "paused"))
                self.assertEqual(job["payload"]["embedded_side"], 300)
            replay = Services.__new__(Services)
            replay.runtime = SimpleNamespace(
                cache=target_root.path("cache"), database=target, music=music,
                storage_path=lambda purpose, *_: target_root.path(purpose),
            )
            self.assertEqual(replay.flush_album_write_coordination(), {"applied": 1, "pending": 0})
            self.assertEqual(replay.flush_comp_track_write_coordination(), {"applied": 1, "pending": 0})
            self.assertEqual(current_rows(target)[0]["event_id"], album_event["event_id"])
            self.assertEqual(current_track_rows(target)[0]["event_id"], track_event["event_id"])
            self.assertFalse(target_root.path("album_outbox").exists())
            self.assertFalse(target_root.path("comp_outbox").exists())
            self.assertEqual(replay.flush_comp_track_write_coordination(), {"applied": 0, "pending": 0})
