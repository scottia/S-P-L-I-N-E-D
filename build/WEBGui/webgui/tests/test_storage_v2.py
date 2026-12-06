"""Disposable Storage Architecture v2 migration and runtime fixtures."""

from contextlib import closing
from pathlib import Path, PureWindowsPath
import hashlib
import json
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from webgui.storage import PATHS, Storage, relative_reference, staged_artwork_name
from webgui.storage_migration import apply, inventory, MigrationError, main, sqlite_connection
from webgui.tempfiles import TemporaryWorkspaces, mark_conversion_backup, recover_conversion_intermediates


class StorageMigrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.old = self.root / "_common"
        self.new = self.root / "v2_common"
        self.old.mkdir()
        self.destination = Storage(self.new)
        self.config = self.old / "config.toml"
        self.config.write_text(
            "config_version = 5\nmode = 'read'\n"
            "[library]\nmusic_library = 'music'\n"
            "[scan]\ncache_dir = 'db'\nhistory_dir = 'old_history'\nsqlite_shared = true\n"
            "[credentials]\ncredential_dir = 'credentials'\n",
            encoding="utf-8",
        )
        self.config.with_name("ui.toml").write_text(
            "window_width = 1250\nbackup_directory = 'old backup location'\n"
            "settings_restore_path = 'D:/splined/_common/_backup/prior.spl'\n",
            encoding="utf-8",
        )
        db_dir = self.old / "db"
        db_dir.mkdir()
        self.catalog = db_dir / "splined.db"
        with closing(sqlite3.connect(self.catalog)) as catalog:
            catalog.executescript(
                "CREATE TABLE artists (id TEXT PRIMARY KEY);"
                "CREATE TABLE albums (id TEXT PRIMARY KEY);"
                "CREATE TABLE tracks (id TEXT PRIMARY KEY);"
                "CREATE TABLE album_category_overrides (id TEXT PRIMARY KEY, category TEXT);"
                "CREATE TABLE embedding_evidence (id TEXT, writer TEXT, digest TEXT);"
                "INSERT INTO artists VALUES ('stable artist');"
                "INSERT INTO albums VALUES ('stable album');"
                "INSERT INTO tracks VALUES ('stable track');"
                "INSERT INTO album_category_overrides VALUES ('stable album','soundtrack');"
                "INSERT INTO embedding_evidence VALUES ('stable track','windows','verified');"
            )
        legacy_appdata = self.root / "legacy-appdata"
        legacy_appdata.mkdir()
        self.queue = legacy_appdata / "embed-queue.sqlite"
        connection = sqlite3.connect(self.queue)
        self.addCleanup(connection.close)
        self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("CREATE TABLE embed_jobs (id INTEGER PRIMARY KEY, state TEXT, thumbnail BLOB)")
        connection.execute("INSERT INTO embed_jobs VALUES (27,'paused',X'00010203')")
        connection.commit()
        self.assertGreater(self.queue.with_name(self.queue.name+"-wal").stat().st_size, 0)
        backup = self.old / "owner-retained.spl"
        backup.write_bytes(b"fixture backup")
        for directory, file in (
            ("_cache/_tmp", "abandoned-preview.jpg"),
            ("staged-artwork", "unreferenced.jpg"),
            ("obsolete", "old-policy-mirror.json"),
        ):
            item = self.old / directory / file
            item.parent.mkdir(parents=True)
            item.write_bytes(b"exclude this")
        (self.old / "unrelated.bin").write_bytes(b"exclude this too")
        self.plan = {
            "source_root": str(self.old), "destination_root": str(self.new),
            "windows": {"config": str(self.config), "legacy_state_root": str(self.old),
                        "queue": str(self.queue)},
            "retain": [{"source": str(backup), "purpose": "windows_config_backups",
                        "name": backup.name, "client": "windows"}],
        }

    def test_read_only_manifest_and_repeatable_copy_of_committed_wal(self):
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        manifest = inventory(self.plan)
        self.assertFalse(self.new.exists())
        self.assertEqual(before, {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()})
        self.assertEqual({entry["disposition"] for entry in manifest["entries"]},
                         {"COPY", "REINITIALIZE", "EXCLUDE"})
        copied = apply(manifest, "fixture-review")
        self.assertEqual({entry["status"] for entry in copied["results"]}, {"copied"})
        self.assertEqual(
            {path.relative_to(self.new).as_posix() for path in self.new.rglob("*") if path.is_file()},
            {"_config/windows/config.toml", "_config/windows/ui.toml", PATHS["catalog"],
             PATHS["queue_database"], "_backups/config/windows/owner-retained.spl"},
        )
        import tomllib
        config = tomllib.loads(self.destination.path("windows_config").joinpath("config.toml").read_text())
        self.assertEqual(Path(config["storage_root"]), self.new)
        self.assertEqual(config["scan"], {"sqlite_shared": True})
        self.assertEqual(config["library"]["music_library"], str(self.old / "music"))
        ui = tomllib.loads(self.destination.path("windows_config").joinpath("ui.toml").read_text())
        self.assertEqual(ui, {"window_width": 1250})
        with closing(sqlite3.connect(self.destination.path("queue_database"))) as queue:
            self.assertEqual(queue.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            self.assertEqual(queue.execute("SELECT * FROM embed_jobs").fetchall(),
                             [(27, "paused", b"\x00\x01\x02\x03")])
        again = apply(manifest, "fixture-review")
        self.assertEqual({entry["status"] for entry in again["results"]}, {"identical"})
        self.assertEqual(before, {path: path.read_bytes() for path in self.root.rglob("*")
                                  if path.is_file() and not path.is_relative_to(self.new)})

    def test_destination_conflict_blocks_all_copy(self):
        manifest = inventory(self.plan)
        conflict = self.destination.path("windows_config") / "config.toml"
        conflict.parent.mkdir(parents=True)
        conflict.write_text("different", encoding="utf-8")
        with self.assertRaisesRegex(MigrationError, "Existing destination differs"):
            apply(manifest, "fixture-review")
        self.assertEqual(conflict.read_text(), "different")
        self.assertFalse(self.destination.path("catalog").exists())

    def test_stale_review_and_digest_are_rejected(self):
        manifest = inventory(self.plan)
        path = self.root / "reviewed.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(SystemExit):
            main(["--apply", str(path)])
        with self.assertRaises(SystemExit):
            main(["--apply", str(path), "--writers-quiesced", "--reviewed-sha256", "wrong"])
        self.config.write_text(self.config.read_text() + "# edited\n", encoding="utf-8")
        with self.assertRaisesRegex(MigrationError, "Reviewed source changed"):
            apply(manifest, "fixture-review")
        self.assertFalse(self.new.exists())

    def test_interruption_keeps_migration_pending_and_can_resume(self):
        manifest = inventory(self.plan)
        with patch("webgui.storage_migration.publish_file", side_effect=OSError("fixture interruption")):
            with self.assertRaisesRegex(MigrationError, "incomplete after 0 items"):
                apply(manifest, "fixture-review")
        marker = self.destination.path("windows_config") / ".storage-v2-migration-in-progress"
        self.assertTrue(marker.is_file())
        self.assertFalse(marker.with_name("config.toml").is_file())
        self.assertEqual(apply(manifest, "fixture-review")["status"], "complete")
        self.assertFalse(marker.exists())

    def test_unmapped_destination_is_reported_and_blocks_apply(self):
        unrelated = self.new / "obsolete-cache"
        unrelated.mkdir(parents=True)
        manifest = inventory(self.plan)
        self.assertEqual(manifest["destination_conflicts"], [str(unrelated)])
        with self.assertRaisesRegex(MigrationError, "unmapped items"):
            apply(manifest, "fixture-review")
        self.assertFalse(self.destination.path("catalog").exists())

    def test_valid_reconciliation_snapshot_preserves_original_digest_and_provenance(self):
        snapshot = self.old / "authoritative.sqlite"
        shutil.copyfile(self.catalog, snapshot)
        digest = hashlib.sha256(snapshot.read_bytes()).hexdigest()
        provenance = snapshot.with_name(snapshot.name + ".snapshot.json")
        provenance.write_text(json.dumps({
            "format": "SPLINED-WINDOWS-SQLITE-SNAPSHOT",
            "snapshot_filename": snapshot.name, "schema_version": 0,
            "sha256": digest, "size_bytes": snapshot.stat().st_size,
        }), encoding="utf-8")
        self.plan["retain"].append({
            "source": str(snapshot), "name": snapshot.name,
            "purpose": "sqlite_snapshots", "client": "windows",
        })
        manifest = inventory(self.plan)
        snapshot_rows = [entry for entry in manifest["entries"] if entry["purpose"] == "sqlite_snapshots"]
        self.assertEqual(len(snapshot_rows), 2)
        self.assertEqual(apply(manifest, "fixture-review")["status"], "complete")
        folder = self.destination.path("sqlite_snapshots")
        self.assertEqual((folder / snapshot.name).read_bytes(), snapshot.read_bytes())
        self.assertEqual((folder / provenance.name).read_bytes(), provenance.read_bytes())

    def test_explicit_sqlite_restore_backup_stays_outside_snapshot_exchange(self):
        backup = self.old / "restore.sqlite"
        shutil.copyfile(self.catalog, backup)
        self.plan["retain"].append({
            "source": str(backup), "name": backup.name,
            "purpose": "sqlite_backups", "client": "windows",
        })
        manifest = inventory(self.plan)
        restore = next(entry for entry in manifest["entries"] if entry["purpose"] == "sqlite_backups")
        self.assertEqual(restore["database"]["tables"]["artists"]["rows"], 1)
        self.assertEqual(apply(manifest, "fixture-review")["status"], "complete")
        self.assertEqual((self.destination.path("sqlite_backups") / backup.name).read_bytes(), backup.read_bytes())
        self.assertFalse(self.destination.path("sqlite_snapshots").exists())

    def test_unc_read_only_sqlite_uri_places_share_in_path(self):
        with patch("webgui.storage_migration.sqlite3.connect") as connect:
            sqlite_connection(PureWindowsPath(r"\\fileserver\music\a b.sqlite"), immutable=True)
        connect.assert_called_once_with("file:////fileserver/music/a%20b.sqlite?mode=ro&immutable=1",
                                       uri=True, timeout=10)

    def test_copy_recovery_only_with_matching_marker(self):
        from webgui.storage_migration import recovery_entries
        source = self.old / "embedded-backups"
        source.mkdir()
        required = source / ("a" * 64 + ".image")
        required.write_bytes(b"retained")
        mark_conversion_backup(required, committed=False)
        committed = source / ("b" * 64 + ".image")
        committed.write_bytes(b"disposable")
        mark_conversion_backup(committed, committed=True)
        orphan = source / ("c" * 64 + ".image")
        orphan.write_bytes(b"unknown")
        entries = []
        recovery_entries(self.destination, source, entries)
        self.assertEqual([entry["disposition"] for entry in entries],
                         ["COPY", "COPY", "EXCLUDE", "EXCLUDE"])
        self.assertTrue(entries[-1]["requires_owner"])
        self.assertEqual(entries[0]["dependencies"], [entries[1]["source"]])


class StorageResolverTests(unittest.TestCase):
    def test_paths_and_session_cleanup_leave_durable_files_alone(self):
        with tempfile.TemporaryDirectory() as temporary:
            storage = Storage(Path(temporary) / "v2_common")
            self.assertEqual(storage.path("catalog").relative_to(storage.root).as_posix(),
                             "_db/sqlite/splined.db")
            for purpose in ("staged_artwork", "embedded_originals", "postgres"):
                storage.path(purpose).mkdir(parents=True)
            retained = [storage.path("staged_artwork") / "job.jpg",
                        storage.path("embedded_originals") / ("a"*64 + ".image"),
                        storage.path("comp_outbox")]
            for item in retained:
                item.write_bytes(b"keep")
            mark_conversion_backup(retained[1], committed=False)
            first = TemporaryWorkspaces(storage.path("temporary"), purposes=storage.workspaces())
            second = TemporaryWorkspaces(storage.path("temporary"), purposes=storage.workspaces())
            owned_path = second.session_workspace("web-candidates")
            first.session_workspace("uploads")
            first.close()
            self.assertTrue(owned_path.is_dir())
            second.close()
            recover_conversion_intermediates(storage.path("cache"), originals=storage.path("embedded_originals"))
            self.assertTrue(all(item.is_file() for item in retained))
            self.assertFalse(storage.path("navidrome_album_artwork").exists())

    def test_application_references_reject_traversal_and_windows_device_paths(self):
        for invalid in ("", "..", "a/../b", "/etc/passwd", "C:/secret", r"a\b", "a//b", "a:b"):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                relative_reference(invalid)


    def test_queue_reference_accepts_only_its_directory_and_legacy_leaf(self):
        name = "a" * 32 + ".jpg"
        self.assertEqual(staged_artwork_name(name), name)
        self.assertEqual(staged_artwork_name(PATHS["staged_artwork"] + "/" + name), name)
        with self.assertRaises(ValueError):
            staged_artwork_name("_credentials/windows/" + name)

    def test_evaluation_connection_rejects_target_overrides_before_pool_start(self):
        from webgui.database import Database
        from unittest.mock import patch
        import os
        environment = {
            "SPLINED_EVALUATION_PG_SYSTEM_ID": "1234",
            "SPLINED_EVALUATION_PG_DATABASE": "splined_storage_v2_eval",
            "PGHOST": "postgres-evaluation",
            "PGDATABASE": "splined_storage_v2_eval",
        }
        with patch.dict(os.environ, environment, clear=True):
            self.assertEqual(Database("postgresql://").target(), "postgres-evaluation/splined_storage_v2_eval")
            with self.assertRaisesRegex(ValueError, "overridden"):
                Database("postgresql://production.example/media")
        with patch.dict(os.environ, {**environment, "PGHOSTADDR": "192.0.2.1"}, clear=True):
            with self.assertRaisesRegex(ValueError, "overridden"):
                Database("postgresql://")
