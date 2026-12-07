"""Disposable shared artwork filename fixtures."""

from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from webgui.catalog import PreviewApp
from webgui.storage import Storage, artist_art_name_key, navidrome_artwork_filename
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
            "version": 1, "windows_root": r"N:\fixture\v2_common",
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

    def test_provider_portrait_reuses_an_existing_similar_artist_rendition(self):
        similar = self.storage.path("inactive_thumbs")
        portrait = self.storage.path("navidrome_artist_portraits")
        similar.mkdir(parents=True)
        server = "https://navidrome.invalid/"
        filename = navidrome_artwork_filename(server, "fixture-cover", 192)
        cached = similar / filename
        original = self.image(cached, "blue", 100)
        app = object.__new__(PreviewApp)
        with patch("webgui.catalog.requests.get", side_effect=AssertionError("unexpected download")):
            result = app._cache_shared_navidrome_thumbnail(
                portrait, {"server_url": server}, {"coverArt": "fixture-cover"}, 192,
            )
        self.assertTrue(result.samefile(cached))
        self.assertEqual(result.read_bytes(), original)
        self.assertFalse(portrait.exists())
