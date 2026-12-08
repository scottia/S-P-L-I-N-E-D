"""Exercise installation path routing with a disposable storage root."""

import json
from pathlib import Path, PurePosixPath
import tempfile
import tomllib
from types import SimpleNamespace
import unittest

from PIL import Image

from webgui import source_root
from webgui.catalog import PreviewApp
from webgui.storage_maintenance import LEGACY_THUMBNAIL_PATHS
from webgui.runtime import Runtime
from webgui.services import Services, _storage_path
from webgui.storage import PATHS, Storage, navidrome_artwork_filename, sample_path
from webgui.tempfiles import TemporaryWorkspaces, mark_conversion_backup


# Owner-approved directory tree, independent from the production registry and guide.
APPROVED_DIRECTORIES = frozenset("""
_backups
_backups/config
_backups/config/webgui
_backups/config/windows
_backups/db_backups
_backups/db_backups/postgres
_backups/db_backups/sqlite
_backups/db_backups/sqlite/diagnostics
_backups/db_backups/sqlite/snapshots
_backups/db_backups/sqlite/schema_upgrades
_cache
_cache/tmp
_cache/tmp/artist_search
_cache/tmp/artist_art_candidates
_cache/tmp/album_art_candidates
_cache/tmp/musicbrainz_cover_previews
_cache/tmp/embedded_previews
_cache/tmp/prepared_previews
_cache/tmp/prepared_comp
_cache/tmp/uploads
_cache/tmp/web_images
_cache/comp
_cache/comp/comp_report
_cache/comp/comp_work
_cache/artwork
_cache/artwork/embedded_originals
_cache/artwork/comp_repair
_cache/samples
_config
_config/windows
_config/webgui
_credentials
_credentials/windows
_credentials/webgui
_db
_db/postgres
_db/postgres/data
_db/sqlite
_logs
_logs/postgres
_logs/postgres/run
_logs/sqlite
_logs/sqlite/run
_logs/history
_logs/history/postgres
_logs/history/sqlite
_shared
_shared/art
_shared/art/artist_art
_shared/default_thumb_cache
_shared/embedding_queue
_shared/embedding_queue/postgres
_shared/embedding_queue/sqlite
_shared/embedding_queue/staged_artwork
_shared/navidrome
_shared/similar_artists
_shared/similar_artists/active_thumbs
_shared/similar_artists/inactive_thumbs
_shared/unknown_artist
_shared/unknown_artist/unknown_biography
_shared/unknown_artist/unknown_banner
_shared/unknown_artist/unknown_portrait
""".split())
FIXED_FILES = {
    "_db/postgres/album-write-coordination-outbox.json",
    "_db/postgres/comp-track-write-coordination-outbox.json",
    "_shared/embedding_queue/sqlite/embed-queue.sqlite",
}


class StoragePathsTests(unittest.TestCase):
    def test_approved_directories_and_file_leaves_match_the_storage_contract(self):
        guide = (source_root() / "docs/storage-architecture-v2.md").read_text(encoding="utf-8")
        tree = guide.split("splined/v2_common/\n", 1)[1].split("```", 1)[0]
        parts = []
        documented_dirs = set()
        documented_files = set()
        for line in tree.splitlines():
            depth = (len(line) - len(line.lstrip())) // 2
            parts = parts[:depth - 1] + [line.strip().rstrip("/")]
            (documented_dirs if line.endswith("/") else documented_files).add("/".join(parts))
        resolved = {part.as_posix() for entry in PATHS.values()
                    for part in [PurePosixPath(entry), *PurePosixPath(entry).parents]
                    if part != PurePosixPath(".")}
        active = resolved - FIXED_FILES
        counts = {
            "approved": len(APPROVED_DIRECTORIES), "active": len(active),
            "missing": len(APPROVED_DIRECTORIES - active), "unexpected": len(active - APPROVED_DIRECTORIES),
        }
        self.assertEqual(counts, {"approved": 62, "active": 62, "missing": 0, "unexpected": 0})
        self.assertSetEqual(active, set(APPROVED_DIRECTORIES))
        self.assertSetEqual(documented_dirs, set(APPROVED_DIRECTORIES))
        self.assertSetEqual(documented_files, FIXED_FILES - {"_shared/embedding_queue/sqlite/embed-queue.sqlite"})
        self.assertTrue(FIXED_FILES.issubset(PATHS.values()))
        self.assertEqual(len(LEGACY_THUMBNAIL_PATHS), 8)
        self.assertTrue(active.isdisjoint(LEGACY_THUMBNAIL_PATHS.values()))
        self.assertEqual(
            sample_path(PurePosixPath("_cache/samples"), " Straße ", "Live\x85 / 2020.", "local", "jpg").as_posix(),
            "_cache/samples/Straße/Live_ _ 2020/local.sample.jpg",
        )

    def test_canonical_config_and_scoped_session_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory)
            storage = Storage(fixture / "v2_common")
            legacy = fixture / "_common"
            with (source_root() / "build/WEBGui/docker/config.example.toml").open("rb") as handle:
                config = tomllib.load(handle)
            config["verbosity"] = "none"
            config["library"]["music_library"] = str(fixture)
            config["scan"].update(cache_dir=str(legacy / "_cache"), log_dir=str(legacy / "_logs"))
            config["credentials"]["credential_dir"] = str(legacy / "credentials")
            runtime = Runtime(storage.config_file, object(), config)
            self.addCleanup(runtime.close)
            self.assertEqual(runtime.cache, storage.path("cache"))
            self.assertEqual(runtime.credentials, storage.path("credentials_webgui"))
            self.assertEqual(runtime.artist_art, storage.path("artist_art"))
            self.assertNotIn("cache_dir", runtime.settings()["scan"])
            self.assertNotIn("log_dir", runtime.settings()["scan"])
            self.assertNotIn("credential_dir", runtime.settings()["credentials"])
            self.assertFalse(legacy.exists())
            self.assertEqual(storage.thumbnail_cache(), storage.path("default_thumb_cache"))
            runtime.credentials.mkdir(parents=True)
            (runtime.credentials / "navidrome.json").write_text("{}", encoding="utf-8")
            self.assertEqual(storage.thumbnail_cache(), storage.path("navidrome"))
            self.assertFalse(storage.path("navidrome").exists())
            recovery = storage.path("embedded_originals") / ("a" * 64 + ".image")
            staged = storage.path("staged_artwork") / "queued.jpg"
            retry = storage.path("comp_outbox")
            for path in (recovery, staged, retry):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"fixture")
            mark_conversion_backup(recovery, committed=False)
            other = TemporaryWorkspaces(storage.path("tmp"), paths=storage.workspaces())
            self.addCleanup(other.close)
            active = other.session_workspace("prepared-comp")
            work = runtime.temporary_files.session_workspace("comp-work")
            self.assertEqual(work.parent, storage.path("comp_work"))
            self.assertEqual(active.parent, storage.path("prepared_comp"))
            runtime.temporary_files.close()
            self.assertFalse(work.exists())
            self.assertTrue(active.exists())
            self.assertTrue(all(path.exists() for path in (recovery, staged, retry)))
            other.close()

    def test_flat_thumbnail_selection_is_client_scoped_and_rejects_legacy_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "v2_common")
            app = object.__new__(PreviewApp)
            app.storage = storage
            app.music = storage.root.parent / "music"
            app.artist_art = storage.path("artist_art")
            app.cache = storage.path("cache")
            app.temporary_cache = storage.path("tmp")
            win = storage.path("credentials_windows") / "navidrome.json"
            web = storage.path("credentials_webgui") / "navidrome.json"
            app.credentials = web.parent
            credential = {"server_url": "https://navidrome.invalid"}
            remote = {"coverArt": "fixture"}
            win.parent.mkdir(parents=True)
            win.write_text("{}", encoding="utf-8")
            default = storage.path("default_thumb_cache") / "thumbnail.png"
            provider = storage.path("navidrome") / navidrome_artwork_filename(credential["server_url"], "fixture", 192)
            self.assertEqual(storage.thumbnail_cache(), default.parent)
            default.parent.mkdir(parents=True)
            default.write_bytes(b"local cache fixture")
            self.assertTrue(app.allowed_image_path(default))
            self.assertFalse(provider.parent.exists())
            web.parent.mkdir(parents=True)
            self.assertIsNone(app._navidrome_similar_thumbnail_path(remote))
            web.write_text(json.dumps(credential), encoding="utf-8")
            self.assertEqual(storage.thumbnail_cache(), provider.parent)
            self.assertFalse(provider.parent.exists())
            provider.parent.mkdir()
            Image.new("RGBA", (32, 32), "blue").save(provider)
            self.assertTrue(app.allowed_image_path(provider))
            self.assertTrue(app._navidrome_similar_thumbnail_path(remote).samefile(provider))
            for purpose, relative in LEGACY_THUMBNAIL_PATHS.items():
                legacy = storage.root / relative
                self.assertFalse(app.allowed_image_path(legacy / "thumbnail.png"))
                self.assertFalse(legacy.exists())
                with self.assertRaises(KeyError):
                    storage.path(purpose)
            # Even files left by a previous installation are maintenance inputs.
            for relative in LEGACY_THUMBNAIL_PATHS.values():
                path = storage.root / relative / "thumbnail.png"
                path.parent.mkdir(parents=True)
                path.write_bytes(b"legacy cache fixture")
                self.assertFalse(app.allowed_image_path(path))
            web.unlink()
            self.assertEqual(storage.thumbnail_cache(), default.parent)
            self.assertIsNone(app._navidrome_similar_thumbnail_path(remote))
            self.assertTrue(provider.is_file())

    def test_splined_dev_keeps_fourteen_scoped_binds(self):
        compose = (source_root() / "build/WEBGui/docker/compose.splined-dev.yaml").read_text(encoding="utf-8")
        volumes = compose.split("    volumes:\n", 1)[1].split("    tmpfs:", 1)[0]
        targets = {line.strip().removeprefix("- ").rsplit(":", 2)[1]
                   for line in volumes.splitlines() if line.strip().startswith("- ")}
        self.assertEqual(len(targets), 14)
        targets.remove("/music")
        root = "/splined/v2_common/"
        self.assertTrue(all(target.startswith(root) for target in targets))
        self.assertTrue({target.removeprefix(root) for target in targets}.issubset(APPROVED_DIRECTORIES))
        self.assertIn(root + "_shared/default_thumb_cache", targets)
        self.assertIn(root + "_shared/navidrome", targets)

    def test_both_retry_paths_hold_notifications_independently_of_pgdata(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "v2_common")
            services = Services.__new__(Services)
            services.runtime = SimpleNamespace(storage=storage, cache=storage.path("cache"))
            services._coordination_guard()
            services._save_coordination_outbox([{"event_id": "album-fixture"}])
            services._save_track_coordination_outbox([{"event_id": "comp-fixture"}])
            for purpose, event in (("album_outbox", "album-fixture"), ("comp_outbox", "comp-fixture")):
                path = _storage_path(services.runtime, purpose, "legacy.json")
                self.assertEqual(path.parent, storage.path("pgdata").parent)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")), [{"event_id": event}])
            self.assertFalse(storage.path("pgdata").exists())
            self.assertFalse(storage.path("cache").exists())
