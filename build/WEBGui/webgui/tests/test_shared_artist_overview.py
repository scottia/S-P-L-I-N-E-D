"""Disposable coverage of the shared Artist Overview through the WebGUI projection."""

from contextlib import nullcontext
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
import requests

from splined_artist_art import ArtistArtTarget
from webgui.artist_overview import Store, observation, overview, provider_key, resolve_reference
from webgui.catalog import PreviewApp
from webgui.storage import Storage


class SharedArtistOverviewTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.storage = Storage(Path(root.name) / "v2_common")
        self.store = Store(self.storage, "Straße")
        self.server = "https://navidrome.invalid"
        self.key = provider_key(self.server)
        self.app = self.reopen()

    def reopen(self):
        music = self.storage.root.parent / "music"
        music.mkdir(exist_ok=True)
        app = PreviewApp(music, self.storage.root.parent / "fixture.db",
                         self.storage.path("artist_art"), self.storage.path("credentials_webgui"),
                         storage=self.storage, cache=self.storage.path("cache"))
        app.artist = lambda *args, **kwargs: {"id": "current", "name": "Straße", "mbid": "", "genres": ["Rock"]}
        app._stored_artist_profile = lambda *args: None
        app._artist_metadata_commit = lambda *args: nullcontext()
        return app

    def credentials(self):
        self.app.credentials.mkdir(parents=True, exist_ok=True)
        (self.app.credentials / "navidrome.json").write_text(json.dumps(
            {"server_url": self.server, "username": "fixture", "password": "fixture"},
        ), encoding="utf-8")

    def test_complete_profile_shared_images_and_outage_recovery(self):
        seed = self.app.artist_overview_seed(self.app.artist("current"))
        self.assertEqual(seed["artist"]["genres"], ["Rock"])
        self.assertFalse(self.storage.path("navidrome").exists())
        self.assertEqual(self.store.path.parent, self.storage.path("default_thumb_cache"))
        self.assertEqual(Store(self.storage, "STRASSE").path, self.store.path)
        self.credentials()
        buffer = BytesIO()
        Image.new("RGBA", (48, 48), "green").save(buffer, format="PNG")
        image_bytes = buffer.getvalue()
        related = {"id": "peer", "name": "Álfa", "coverArt": "peer-photo"}
        replies = {
            "search3": {"searchResult3": {"artist": [{"name": "STRASSE", "id": "artist", "coverArt": "portrait"}]}},
            "getArtistInfo2": {"artistInfo2": {"biography": "Verified biography", "similarArtist": [related],
                                             "largeImageUrl": self.server + "/banner"}},
            "getArtist": {"artist": {"genres": [{"name": "Jazz"}]}},
            "getTopSongs": {"topSongs": {"song": [
                {"title": "Evidence", "artistId": "artist"}, {"title": "Someone Else", "artistId": "other"},
                {"title": "Evidence", "artistId": "artist"}, {"title": "Second"},
            ]}},
        }

        def request(url, **kwargs):
            method = url.rsplit("/", 1)[-1].removesuffix(".view")
            if method in replies:
                return SimpleNamespace(status_code=200, json=lambda: {
                    "subsonic-response": {"status": "ok", **replies[method]},
                })
            return SimpleNamespace(content=image_bytes, raise_for_status=lambda: None)

        with patch("webgui.catalog.requests.get", side_effect=request) as requests_get:
            result = self.app.artist_metadata("current")
            peer = self.app.similar_artist_thumbnail("peer", "Álfa", "peer-photo")
            self.assertEqual(requests_get.call_count, 7)
        self.assertEqual(result["biography"], "Verified biography")
        self.assertEqual(result["artist"]["genres"], ["Jazz", "Rock"])
        self.assertEqual(result["top_songs"], ["Evidence", "Second"])
        self.assertEqual(result["similar"][0]["name"], "Álfa")
        profile = self.store.read()
        photos = [self.store.artwork(profile["provider"][role]) for role in ("portrait", "banner")]
        self.assertEqual(len({sha256(path.read_bytes()).digest() for path in [*photos, peer]}), 1)
        self.assertTrue(all(path.parent == self.storage.path("navidrome") for path in [*photos, peer]))
        self.assertNotIn(str(self.storage.root), self.store.path.read_text(encoding="utf-8"))
        self.app = self.reopen()
        with patch("webgui.catalog.requests.get", side_effect=AssertionError("offline seed attempted HTTP")):
            offline = self.app.artist_overview_seed(self.app.artist("current"))
        self.assertEqual(offline["top_songs"], ["Evidence", "Second"])
        self.assertTrue(self.app.image_source(offline["artist"]["portrait"]).samefile(photos[0]))
        self.assertTrue(self.app.image_source(offline["similar"][0]["image"]).samefile(peer))
        self.app.eligible_artist_ids = {"álfa": "indexed-artist"}
        active = self.app.artist_overview_seed(self.app.artist("current"))["similar"][0]
        self.assertEqual(active["local_id"], "indexed-artist")
        self.assertEqual(active["image"], self.app.artist_thumbnail_url("indexed-artist"))
        self.assertTrue(self.app.image_source(active["image_fallback"]).samefile(peer))
        with patch("webgui.catalog.requests.get", side_effect=requests.ConnectionError), patch(
            "webgui.catalog.discover_artist_profile", return_value=None,
        ):
            failed = self.app.artist_metadata("current", refresh=True)
        self.assertGreaterEqual(failed["overview_retry_seconds"], 25)
        self.assertEqual(failed["biography"], "Verified biography")
        replies["getArtistInfo2"] = {"artistInfo2": {"biography": "Updated biography"}}
        retry_at = self.store.read()["retry_at"]
        with patch("webgui.catalog.requests.get", side_effect=request), patch(
            "webgui.artist_overview.time.time", return_value=retry_at + 1,
        ):
            recovered = self.app.artist_metadata("current")
        self.assertEqual(recovered["biography"], "Updated biography")
        self.assertEqual(recovered["top_songs"], ["Evidence", "Second"])
        self.assertTrue(self.app.image_source(recovered["artist"]["banner"]).samefile(photos[1]))

    def test_new_local_artwork_and_authoritative_biography_override_cached_fields(self):
        self.credentials()
        revision = self.store.begin(self.key)
        self.store.finish(self.key, revision, overview(biography="Cached provider", genres=["Rock"]))
        photo = self.storage.path("default_thumb_cache") / "artist-local.png"
        photo.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (32, 32), "blue").save(photo)
        selection = {**self.app.artist("current"), "portrait": self.app.image(photo)}
        active = {"active": True, "generated": "Current UNKNOWN content", "original": "Original",
                  "related_artist_id": "other", "related_artist_name": "Other"}
        with patch.object(self.app, "_unknown_artist_biography", return_value=active):
            result = self.app.artist_overview_seed(selection)
        self.assertEqual(result["biography"], "Current UNKNOWN content")
        self.assertNotIn("Current UNKNOWN content", self.store.path.read_text(encoding="utf-8"))
        self.assertTrue(self.store.artwork(self.store.read()["local"]["portrait"]).samefile(photo))
        self.assertTrue(self.app.image_source(result["artist"]["portrait"]).samefile(photo))

    def test_stale_attempt_and_incomplete_metadata_cannot_erase_verified_values(self):
        older = self.store.begin(self.key)
        self.assertIsNone(self.store.begin(self.key, force=True))
        with patch("webgui.artist_overview.time.time", return_value=4_000_000_000):
            newer = self.store.begin(self.key, force=True)
            self.store.finish(self.key, newer, overview(biography="Verified", top_songs=["A"]))
            self.store.finish(self.key, older, overview(biography="Stale"))
        self.store.save_local(observation(), overview(genres=["Jazz"]))
        self.assertEqual(self.store.read()["provider"]["biography"], "Verified")
        self.assertEqual(self.store.read()["provider"]["top_songs"], ["A"])
        self.assertFalse(self.store.artwork("C:/music/art.png"))
        self.assertFalse(self.store.artwork("_shared/navidrome/../banner.png"))

    def test_reuses_native_art_package_then_updates_only_changed_artist(self):
        folder = self.app.music / "Straße"
        folder.mkdir()
        selected = folder / "artist.png"
        Image.new("RGB", (64, 64), "red").save(selected)
        targets = [ArtistArtTarget(folder, "artist")]
        choices, proof = self.app._overview_artwork(targets, None)
        self.assertEqual(choices[0][1], selected)
        with patch("webgui.catalog.local_candidates", side_effect=AssertionError("repeated discovery")), patch(
            "webgui.catalog.image_metadata", side_effect=AssertionError("reopened an unchanged image"),
        ):
            reused, same = self.app._overview_artwork(targets, proof)
            self.assertEqual((reused, same), (choices, proof))
        Image.new("RGB", (100, 100), "green").save(selected)
        changed, newer = self.app._overview_artwork(targets, proof)
        self.assertEqual(changed[0][2]["width"], 100)
        self.assertNotEqual(proof, newer)
        self.assertIsNone(resolve_reference("music/../artist.png", self.app.music, self.storage, artwork=True))

    def test_failed_atomic_publication_leaves_previous_card_readable(self):
        card = dict(version=1, mbid="", roles=["Primary"], genres=[], indexed_tracks=[], albums={}, art=None)
        self.assertTrue(self.store.save_card(0, card, seen=10))
        published = self.store.path.read_bytes()
        modified = {**card, "genres": ["Soul"]}
        with patch("webgui.artist_overview.os.replace", side_effect=OSError("interrupted publication")):
            self.assertFalse(self.store.save_card(1, modified, seen=12))
        self.assertEqual(self.store.path.read_bytes(), published)
        self.assertEqual(list(self.store.path.parent.iterdir()), [self.store.path])
        self.assertTrue(self.store.save_card(1, modified, seen=12))
        self.assertFalse(self.store.save_card(2, card, seen=11))
        self.assertEqual(self.store.read()["card"], modified)
