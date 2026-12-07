"""Exercise installation path routing with a disposable storage root."""

import json
from pathlib import Path
import tempfile
import tomllib
from types import SimpleNamespace
import unittest

from webgui import source_root
from webgui.runtime import Runtime
from webgui.services import Services, _storage_path
from webgui.storage import PATHS, Storage, sample_path
from webgui.tempfiles import TemporaryWorkspaces, mark_conversion_backup


class StoragePathsTests(unittest.TestCase):
    def test_approved_directories_and_file_leaves_match_the_storage_contract(self):
        from pathlib import PurePosixPath

        guide = (source_root() / "docs/storage-architecture-v2.md").read_text(encoding="utf-8")
        tree = guide.split("splined/v2_common/\n", 1)[1].split("```", 1)[0]
        parts = []
        leaves = set()
        for line in tree.splitlines():
            depth = (len(line) - len(line.lstrip())) // 2
            parts = parts[:depth - 1] + [line.strip().rstrip("/")]
            leaves.add("/".join(parts))
        resolved = {part.as_posix() for entry in PATHS.values()
                    for part in [PurePosixPath(entry), *PurePosixPath(entry).parents]
                    if part != PurePosixPath(".")}
        self.assertEqual(resolved, leaves | {"_shared/embedding_queue/sqlite/embed-queue.sqlite"})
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
            self.assertEqual(storage.thumbnails("artist_portraits"), storage.path("default_artist_portraits"))
            runtime.credentials.mkdir(parents=True)
            (runtime.credentials / "navidrome.json").write_text("{}", encoding="utf-8")
            self.assertEqual(storage.thumbnails("artist_portraits"), storage.path("navidrome_artist_portraits"))
            self.assertFalse(storage.path("navidrome_artist_portraits").exists())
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
