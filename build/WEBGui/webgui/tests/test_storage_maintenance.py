"""Disposable shared artwork filename fixtures."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from threading import Barrier, Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

from webgui.catalog import PreviewApp
from webgui.storage import PATHS, Storage, artist_art_name_key, navidrome_artwork_filename
from webgui import storage_maintenance as maintenance


class StorageMaintenanceTests(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.storage = Storage(Path(fixture.name) / "v2_common")
        self.directory = self.storage.path("artist_art")
        self.directory.mkdir(parents=True)
        self.canonical = self.directory / ("artist-" + artist_art_name_key("Straße") + ".png")
        self.legacy = self.directory / ("artist-name-" + sha256("straße".encode()).hexdigest()[:32] + ".png")
        self.inventory = {
            "version": maintenance.VERSION, "windows_root": r"N:\fixture\v2_common",
            "artists": [{
                "name": "Straße", "keys": [self.legacy.stem.removeprefix("artist-")],
            }],
            "sqlite_references": [], "opaque_references": [],
        }

    def image(self, path, color, second, size=(64, 64)):
        Image.new("RGBA", size, color).save(path, format="PNG")
        os.utime(path, ns=(second * 10**9, second * 10**9))
        return path.read_bytes()

    def plan(self):
        with patch.object(maintenance, "_postgres_inventory", return_value=(
            [("STRASSE", "")], [], [],
        )):
            return maintenance.preview(self.storage, self.inventory, object())

    def test_unicode_artwork_and_provider_identity(self):
        self.assertEqual(artist_art_name_key("Straße"), artist_art_name_key(" STRASSE "))
        self.assertEqual(artist_art_name_key("Ｃafé"), artist_art_name_key("Cafe\u0301"))
        key = navidrome_artwork_filename("https://navidrome.invalid/", " cover-1 ", 192)
        self.assertEqual(
            key, "navidrome-192-" + sha256(b"https://navidrome.invalid\ncover-1\n192").hexdigest() + ".png",
        )
        self.assertNotEqual(key, navidrome_artwork_filename("https://navidrome.invalid", "cover-1", 1500))

    def test_newer_legacy_replaces_canonical_and_survives_interrupted_publication(self):
        old = self.image(self.canonical, "red", 100)
        newest = self.image(self.legacy, "blue", 200)
        archive = self.storage.path("backup_config_webgui") / "Retained.spl"
        archive.parent.mkdir(parents=True)
        archive.write_bytes(b"archive fixture")
        legacy_cache = self.storage.path("active_thumbs") / "circle-v2-fixture.png"
        legacy_cache.parent.mkdir(parents=True)
        self.image(legacy_cache, "white", 100)
        original = set(self.directory.iterdir())
        plan = self.plan()
        self.assertEqual(set(self.directory.iterdir()), original)
        self.assertEqual(plan["corrections"][0]["winner"]["sha256"], sha256(newest).hexdigest())
        approved = json.dumps(plan).encode()
        replace = os.replace

        def interrupt(source, destination):
            if str(source).endswith(".publishing"):
                raise OSError("simulated interruption after displacement")
            return replace(source, destination)

        with patch.object(maintenance.os, "replace", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "simulated interruption"):
                maintenance.apply(self.storage, approved, None)
        self.assertFalse(self.canonical.exists())
        self.assertEqual(self.legacy.read_bytes(), newest)
        displaced, = self.directory.glob("*.displaced")
        self.assertEqual(displaced.read_bytes(), old)
        result = maintenance.apply(self.storage, approved, None, finish=True)
        self.assertEqual(result["redundant_files_removed"], 2)
        self.assertEqual(self.canonical.read_bytes(), newest)
        self.assertEqual(self.canonical.stat().st_mtime_ns, 200 * 10**9)
        self.assertEqual(list(self.directory.iterdir()), [self.canonical])
        self.assertTrue(legacy_cache.exists())
        self.assertEqual(archive.read_bytes(), b"archive fixture")
        self.assertEqual(maintenance.apply(self.storage, approved, None, finish=True)["redundant_files_removed"], 0)

    def test_newer_canonical_wins_and_different_dimensions_are_preserved(self):
        newest = self.image(self.canonical, "red", 200)
        self.image(self.legacy, "blue", 100, size=(64, 48))
        plan = self.plan()
        self.assertEqual(plan["corrections"], [])
        self.assertIn("conflicting dimensions", plan["unresolved"][0]["reason"])
        self.image(self.legacy, "blue", 100)
        result = maintenance.apply(self.storage, json.dumps(self.plan()).encode(), None, finish=True)
        self.assertEqual(result["redundant_files_removed"], 1)
        self.assertEqual(self.canonical.read_bytes(), newest)

    def test_case_only_and_timestamp_tie(self):
        mixed_case = self.canonical.with_name(self.canonical.name.upper())
        body = self.image(mixed_case, "blue", 100)
        plan = self.plan()
        self.assertEqual(len(plan["corrections"]), 1)
        maintenance.apply(self.storage, json.dumps(plan).encode(), None, finish=True)
        self.assertEqual([path.name for path in self.directory.iterdir()], [self.canonical.name])
        self.assertEqual(self.canonical.read_bytes(), body)
        self.image(self.legacy, "red", 100)
        plan = self.plan()
        self.assertEqual(plan["corrections"], [])
        self.assertIn("same newest timestamp", plan["unresolved"][0]["reason"])

    def test_navidrome_consolidates_newest_valid_variant_and_preserves_distinct_or_pinned(self):
        root = self.storage.path("navidrome")
        similar = self.storage.path("active_thumbs")
        portrait = self.storage.root / maintenance.LEGACY_THUMBNAIL_PATHS["navidrome_artist_portraits"]
        for directory in (root, similar, portrait):
            directory.mkdir(parents=True, exist_ok=True)
        filename = navidrome_artwork_filename("https://navidrome.invalid", "fixture-cover", 192)
        original = self.image(root / filename, "red", 100)
        newest = self.image(similar / filename, "blue", 300)
        self.image(portrait / filename, "green", 200)
        for cover in ("conflict", "pinned", "canonical-newest"):
            other_name = navidrome_artwork_filename("https://navidrome.invalid", cover, 192)
            self.image(root / other_name, "white", 300)
            self.image(similar / other_name, "red", 10, size=(64, 48) if cover == "conflict" else (64, 64))
            if cover == "pinned":
                self.inventory["opaque_references"] = [other_name]
            if cover == "canonical-newest":
                already_new = root / other_name
                original_new = already_new.read_bytes()
        plan = self.plan()
        self.assertEqual(len(plan["corrections"]), 2)
        self.assertNotIn("navidrome_artist_portraits", plan["layout"])
        self.assertEqual(plan["legacy_thumbnail_sources"]["navidrome_artist_portraits"]["entries_examined"], 1)
        self.assertEqual(len(plan["legacy_thumbnail_sources"]), 8)
        outcome = maintenance.apply(self.storage, json.dumps(plan).encode(), None, finish=True)
        self.assertEqual(outcome["redundant_files_removed"], 4)
        self.assertEqual((root / filename).read_bytes(), newest)
        self.assertNotEqual((root / filename).read_bytes(), original)
        self.assertEqual(already_new.read_bytes(), original_new)
        self.assertEqual(len(list(similar.iterdir())), 2)
        self.assertEqual(list(portrait.iterdir()), [])
        self.assertFalse((self.storage.root / maintenance.LEGACY_THUMBNAIL_PATHS["default_album_artwork"]).exists())
        self.assertTrue(any("opaque or pinned" in item["reason"] for item in plan["unresolved"]))
        self.assertTrue(any("conflicting dimensions" in item["reason"] for item in plan["unresolved"]))

    def test_preview_audits_entire_layout_and_corrects_other_proven_aliases(self):
        work = self.storage.path("embedded_previews")
        report = self.storage.path("comp_report")
        samples = self.storage.path("samples") / "Straße" / "An Album"
        unknown = self.storage.path("unknown_portrait")
        for directory in (work, report, samples, unknown):
            directory.mkdir(parents=True)
        old_work = work / ("splined-track-preview-" + "a" * 24 + ".png")
        body = self.image(old_work, "blue", 100)
        old_report = report / f"embedded-{sha256(body).hexdigest()}.png"
        self.image(old_report, "blue", 100)
        wrong = work / ("embedded-" + "a" * 64 + ".png")
        self.image(wrong, "red", 200)
        old_sample = samples / "ITUNES.SAMPLE.JPEG"
        Image.new("RGB", (48, 48), "blue").save(old_sample, format="JPEG")
        old_unknown = unknown / "UNKNOWN ARTIST PORTRAIT.PNG"
        self.image(old_unknown, "red", 100, size=(1800, 1800))
        protected = {
            "staged_artwork": "pinned.png", "embedded_originals": "recovery.image",
            "comp_repair": "repair.json", "snapshots": "history.sqlite",
            "backup_config_windows": "Historic.SPL", "credentials_windows": "provider.json",
            "pgdata": "internal.dat", "prepared_comp": "owner.lock",
        }
        retained = []
        for purpose, name in protected.items():
            path = self.storage.path(purpose) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"protected fixture")
            retained.append(path)
        plan = self.plan()
        self.assertEqual({item["purpose"] for item in plan["corrections"]},
                         {"samples", "comp_report", "embedded_previews", "unknown_portrait"})
        self.assertTrue(set(PATHS).issubset(plan["layout"]))
        self.assertIn("directory:_backups", plan["layout"])
        self.assertTrue(any("content digest" in item["reason"] for item in plan["unresolved"]))
        result = maintenance.apply(self.storage, json.dumps(plan).encode(), None, finish=True)
        self.assertEqual(result["redundant_files_removed"], 4)
        self.assertEqual((work / f"front-{sha256(body).hexdigest()}.png").read_bytes(), body)
        self.assertTrue((samples / "itunes.sample.jpg").is_file())
        self.assertIn("Unknown Artist Portrait.png", {path.name for path in unknown.iterdir()})
        self.assertTrue(all(path.read_bytes() == b"protected fixture" for path in retained))
        self.assertTrue(wrong.is_file())

    def test_similar_artist_and_portrait_share_one_creation_and_restart_lookup(self):
        server = "https://navidrome.invalid/"
        credential = {"server_url": server}
        remote = {"coverArt": "fixture-cover"}
        filename = navidrome_artwork_filename(server, remote["coverArt"], 192)
        started = Event()
        release = Event()
        calls = Barrier(2)
        original = self.image(self.directory / "response.png", "blue", 100)

        def request(*args, **kwargs):
            started.set()
            if not release.wait(5):
                raise AssertionError("the second client never requested a shared lookup")
            return SimpleNamespace(content=original, raise_for_status=lambda: None)

        def restart():
            app = object.__new__(PreviewApp)
            app.storage = self.storage
            app.cache = self.storage.path("cache")
            app.temporary_cache = self.storage.path("tmp")
            app.artist_art = self.directory
            app.music = self.storage.root.parent / "music"
            app.image_key = b"fixture"
            app._navidrome_auth_query = lambda value: {}
            app._read_thumbnail_credential = lambda: credential
            return app

        def similar():
            calls.wait(timeout=5)
            return restart()._cache_navidrome_similar_thumbnail(remote, credential)

        with patch("webgui.catalog.requests.get", side_effect=request) as download:
            with ThreadPoolExecutor(2) as pool:
                owner = pool.submit(restart()._cache_shared_navidrome_thumbnail, credential, remote, 192)
                self.assertTrue(started.wait(5))
                competitor = pool.submit(similar)
                calls.wait(timeout=5)
                release.set()
                self.assertTrue(owner.result(timeout=5).samefile(competitor.result(timeout=5)))
            self.assertEqual(download.call_count, 1)
        expected = self.storage.path("navidrome") / filename
        with patch("webgui.catalog.requests.get", side_effect=AssertionError("unexpected download")):
            self.assertTrue(expected.samefile(restart()._navidrome_similar_thumbnail_path(remote)))
            self.assertTrue(expected.samefile(restart()._cache_navidrome_similar_thumbnail(remote, credential)))
            app = restart()
            self.assertTrue(expected.samefile(app.similar_artist_thumbnail("id", "Artist", remote["coverArt"])))
            self.assertTrue(app.image(expected).startswith("/api/image/p."))
        self.assertEqual(list(expected.parent.iterdir()), [expected])
        self.assertFalse(self.storage.path("active_thumbs").exists())
        self.assertFalse(self.storage.path("inactive_thumbs").exists())

    def test_track_previews_share_raw_filename_without_recreating_web_legacy_name(self):
        from webgui.backend import splined

        first = self.directory / "first.png"
        artwork = self.image(first, "red", 100)
        cache = self.storage.path("embedded_previews")
        cache.mkdir(parents=True)
        canonical = cache / f"front-{sha256(artwork).hexdigest()}.png"
        canonical.write_bytes(artwork)
        os.utime(canonical, ns=(100 * 10**9, 100 * 10**9))
        with patch.object(splined, "embedded_artwork_bytes", return_value=artwork):
            for media in ("first.flac", "second.flac"):
                observed = splined.embedded_artwork_preview(Path(media), cache)
                self.assertTrue(canonical.samefile(observed["path"]))
        self.assertEqual(list(cache.iterdir()), [canonical])
        self.assertEqual(canonical.stat().st_mtime_ns, 100 * 10**9)
