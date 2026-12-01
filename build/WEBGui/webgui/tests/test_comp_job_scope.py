"""COMP job payloads retain explicit full-album or Artist scope."""

from __future__ import annotations

import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import soundfile as sf
from mutagen.flac import FLAC, Picture
from mutagen.id3 import ID3, TALB, TCMP, TIT2, TPE1, TPE2
from PIL import Image

import splined as core
import splined_media_tags as media_tags
from webgui.catalog import embedded_track_artwork_bytes
from webgui.services import Services


class _Catalog:
    def artist_comp_report(self, artist_id, album_ids=None):
        if artist_id != "artist-1":
            raise KeyError("Artist not found")
        if album_ids != ["comp-1"]:
            raise AssertionError("COMP validation must remain Album-scoped")
        return [{"id": "comp-1", "tracks": [{"key": "artist-track"}]}]

    def artist(self, artist_id):
        if artist_id != "artist-1":
            raise KeyError("Artist not found")
        return {
            "id": artist_id,
            "name": "Selected Artist",
            "mbid": "22222222-2222-4222-8222-222222222222",
        }


class CompJobScopeTests(unittest.TestCase):
    def setUp(self):
        self.services = Services.__new__(Services)
        self.services.runtime = SimpleNamespace(processing=RLock())
        self.services.catalog = _Catalog()
        self.services.album_row = lambda album_id: {
            "album_key": album_id,
            "album_name": "Large Compilation",
            "musicbrainz_albumid": "",
        }
        self.services.hydrate_tracks = lambda _album_id: [
            {"track_key": "artist-track", "path": "artist.flac"},
            {"track_key": "other-track", "path": "other.flac"},
        ]
        self.services.indexed_tracks = lambda _album_id, keys: [
            item for item in self.services.hydrate_tracks(_album_id)
            if item["track_key"] in keys
        ]

    def test_artist_scope_accepts_only_tracks_in_that_artist_report(self):
        normalized = self.services.validate_comp_payload({
            "artist_id": "artist-1",
            "album_id": "comp-1",
            "track_keys": ["artist-track"],
        })

        self.assertEqual(normalized["track_keys"], ["artist-track"])
        self.assertEqual(normalized["artist_id"], "artist-1")
        self.assertEqual(normalized["artist_name"], "Selected Artist")
        self.assertEqual(
            normalized["selected_artist_mbid"],
            "22222222-2222-4222-8222-222222222222",
        )
        with self.assertRaisesRegex(ValueError, "not in this Artist's COMP report"):
            self.services.validate_comp_payload({
                "artist_id": "artist-1",
                "album_id": "comp-1",
                "track_keys": ["other-track"],
            })

    def test_full_album_scope_remains_available_with_explicit_track_keys(self):
        normalized = self.services.validate_comp_payload({
            "album_id": "comp-1",
            "track_keys": ["artist-track", "other-track"],
            "artist_name": "untrusted label",
        })

        self.assertEqual(normalized["track_keys"], ["artist-track", "other-track"])
        self.assertNotIn("artist_id", normalized)
        self.assertNotIn("artist_name", normalized)

    def test_full_refresh_can_republish_unchanged_multivalue_artist_tags(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "track.mp3"
            path.write_bytes(b"fixture")
            stat = path.stat()
            prior = {
                str(path): {
                    "title": "Song",
                    "artist_name": "A Great Big World",
                    "musicbrainz_recordingid": "",
                    "musicbrainz_artistid": "",
                    "file_size": stat.st_size,
                    "file_mtime_ns": stat.st_mtime_ns,
                }
            }
            with patch.object(
                media_tags,
                "read_track_identity_tags",
                return_value={
                    "title": "Song",
                    "artist": "A Great Big World; Christina Aguilera",
                    "recording_mbid": "",
                    "artist_mbid": "",
                },
            ) as read_tags:
                rows, reads, reuses = media_tags.inspect_album_tracks(
                    SimpleNamespace(audio_files=[path]),
                    "album",
                    prior,
                    force_read=True,
                )

            self.assertEqual(rows[0]["artist_name"], "A Great Big World; Christina Aguilera")
            self.assertEqual((reads, reuses), (1, 0))
            read_tags.assert_called_once_with(
                path, media_tags.DEFAULT_ARTIST_SEPARATOR_REGEX
            )

    def test_track_artist_mbids_preserve_credit_order(self):
        rob = "77b5f0ca-5c13-4348-8d4d-d6b15440e3ec"
        aaron = "2f53411b-ec29-4979-aa46-62786a2bb377"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "Stardust.mp3"
            path.write_bytes(b"fixture")
            with patch.object(
                media_tags,
                "read_track_identity_tags",
                return_value={
                    "title": "Stardust",
                    "artist": "Rob Wasserman; Aaron Neville",
                    "recording_mbid": "",
                    "artist_mbid": f"{rob}; {aaron}; {rob}",
                },
            ):
                rows, reads, reuses = media_tags.inspect_album_tracks(
                    SimpleNamespace(audio_files=[path]),
                    "gold",
                    {},
                    force_read=True,
                )

            self.assertEqual(rows[0]["musicbrainz_artistid"], f"{rob},{aaron}")
            self.assertEqual((reads, reuses), (1, 0))

    def test_missing_empty_and_duplicate_track_selections_never_expand(self):
        for track_keys in (None, [], ["artist-track", "artist-track"]):
            with self.subTest(track_keys=track_keys):
                payload = {"album_id": "comp-1"}
                if track_keys is not None:
                    payload["track_keys"] = track_keys
                with self.assertRaisesRegex(ValueError, "explicit indexed COMP tracks"):
                    self.services.validate_comp_payload(payload)

    def test_worker_passes_only_validated_tracks_and_current_identity_to_review(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "artist.flac"
            other = root / "other.flac"
            normalized = {
                "artist_id": "artist-1",
                "artist_name": "Selected Artist",
                "selected_artist_mbid": "22222222-2222-4222-8222-222222222222",
                "album_id": "comp-1",
                "track_keys": ["artist-track"],
                "name": "Large Compilation",
            }
            self.services.runtime = SimpleNamespace(
                processing=RLock(),
                require_write=lambda: None,
                temporary_cache=root / "temporary",
                config_file=root / "config.toml",
                cfg={"mode": "write"},
            )
            self.services.album_row = lambda _album_id: {
                "album_key": "comp-1",
                "album_name": "Large Compilation",
                "artist_name": "Various Artists",
                "path": str(root),
            }
            self.services.hydrate_tracks = lambda _album_id: [
                {"track_key": "artist-track", "path": str(target)},
                {"track_key": "other-track", "path": str(other)},
            ]
            self.services.indexed_tracks = lambda _album_id, keys: [
                item for item in self.services.hydrate_tracks(_album_id)
                if item["track_key"] in keys
            ]
            self.services.refresh_comp_track_baseline = lambda _row: None
            self.services.hydrate_selected_tracks = lambda _album_id, keys: [
                item for item in self.services.hydrate_tracks(_album_id)
                if item["track_key"] in keys
            ]
            published = []
            self.services.record_comp_track_write = (
                lambda *args: published.append(args) or {"durable": True}
            )
            progress = []
            adapter = SimpleNamespace(context={}, progress=progress.append)
            captured = {}

            def manual_scan(album, tracks, **kwargs):
                captured["files"] = list(album.audio_files)
                captured["targets"] = kwargs["target_track_paths"]
                captured["persist_track_authority"] = kwargs[
                    "persist_track_authority"
                ]
                captured["musicbrainz_results_first"] = kwargs[
                    "musicbrainz_results_first"
                ]
                captured["selected_artist_id"] = kwargs["selected_artist_id"]
                captured["discovery_state"] = kwargs["state"]
                kwargs["track_context"](tracks[0])
                kwargs["publish_verified_write"](tracks[0], b"verified-art")
                return True

            track = SimpleNamespace(
                path=target, title="Target Song", artist="Selected Artist",
            )
            with (
                patch.object(self.services, "validate_comp_payload", return_value=normalized),
                patch("webgui.services.core.read_track", return_value=track),
                patch("webgui.services.core.Http", return_value=object()),
                patch("webgui.services.core.resolve_sources", return_value=[]),
                patch("webgui.services.core.formats", return_value=["jpeg"]),
                patch("webgui.services.scan.run_manual_compilation_album", side_effect=manual_scan),
            ):
                self.services.run_comp(normalized, adapter)

            self.assertEqual(captured["files"], [target])
            self.assertEqual(captured["targets"], {str(target)})
            self.assertEqual(adapter.context["scope_artist_id"], "artist-1")
            self.assertEqual(adapter.context["scope_artist"], "Selected Artist")
            self.assertEqual(
                adapter.context["scope_artist_mbid"],
                "22222222-2222-4222-8222-222222222222",
            )
            self.assertEqual(
                captured["selected_artist_id"],
                "22222222-2222-4222-8222-222222222222",
            )
            self.assertEqual(adapter.context["track_key"], "artist-track")
            self.assertEqual(adapter.context["track_title"], "Target Song")
            self.assertIn("1 explicitly selected COMP track", progress[0]["message"])
            self.assertIn("no other compilation tracks", progress[0]["message"])
            self.assertEqual(progress[-1]["completed"], 0)
            self.assertEqual(progress[-1]["total"], 1)
            self.assertIn("Selected Artist — Target Song", progress[-1]["message"])
            self.assertIn("track 1 of 1", progress[-1]["message"])
            self.assertTrue(callable(captured.get("persist_track_authority")))
            self.assertIs(captured["musicbrainz_results_first"], True)
            self.assertIs(
                captured["discovery_state"],
                self.services._compilation_discovery_state,
            )
            self.assertEqual(published[0][1]["track_key"], "artist-track")
            self.assertEqual(
                published[0][3],
                "bb505d8f86dddf3f2a9513df97de84be1a117ec6d1ffd0a6d1c3e02399217098",
            )

    def test_validated_comp_authority_never_writes_media_tags(self):
        with TemporaryDirectory() as directory:
            music = Path(directory) / "music"
            music.mkdir()
            track_path = music / "Because the Night.flac"
            sf.write(track_path, np.zeros((4410, 2)), 44100)
            original_art = BytesIO()
            Image.new("RGB", (32, 32), (8, 16, 24)).save(original_art, "JPEG")
            audio = FLAC(track_path)
            audio["title"] = "Because the Night"
            audio["artist"] = "10,000 Maniacs"
            picture = Picture()
            picture.type = 3
            picture.mime = "image/jpeg"
            picture.width = picture.height = 32
            picture.depth = 24
            picture.data = original_art.getvalue()
            audio.add_picture(picture)
            audio.save()
            service = Services.__new__(Services)
            service.runtime = SimpleNamespace(music=music)
            track = SimpleNamespace(path=track_path)
            recording = "e1efc38f-1f86-4c2c-bd90-df1e0796f789"
            artist = "291dcfb8-b31c-496a-905b-9955509d75b6"

            original_file_bytes = track_path.read_bytes()
            service._persist_comp_track_authority(track, recording, artist)

            verified = FLAC(track_path)
            self.assertEqual(track_path.read_bytes(), original_file_bytes)
            self.assertNotIn("musicbrainz_trackid", verified)
            self.assertNotIn("musicbrainz_artistid", verified)
            self.assertEqual(verified.pictures[0].data, original_art.getvalue())

    def test_multi_value_id3_artist_is_json_safe_and_preserves_each_credit(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "multi-credit.mp3"
            tags = ID3()
            tags.add(TIT2(encoding=3, text=["Say Something"]))
            tags.add(TPE1(encoding=3, text=["A Great Big World", "Christina Aguilera"]))
            tags.add(TALB(encoding=3, text=["Billboard Hot 100 Singles of 2014"]))
            tags.add(TPE2(encoding=3, text=["Various Artists"]))
            tags.add(TCMP(encoding=3, text=["1"]))
            tags.save(path, v2_version=4)

            track = core.read_track(path)

            self.assertEqual(track.artist, "A Great Big World; Christina Aguilera")
            self.assertNotIn("\0", track.artist)

    def test_artist_and_full_embed_prepare_exact_square_and_write_only_selected_file(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            album = root / "music" / "Various Artists" / "Billboard 1994"
            album.mkdir(parents=True)
            target = album / "10,000 Maniacs - Because the Night.flac"
            other = album / "Other Performer.flac"
            for path in (target, other):
                sf.write(path, np.zeros((4410, 2)), 44100)
                audio = FLAC(path)
                audio["title"] = path.stem
                audio["artist"] = "10,000 Maniacs" if path == target else "Other Performer"
                audio["albumartist"] = "Various Artists"
                audio["album"] = "Billboard Hot 100 Singles of 1994"
                audio.save()
            source = root / "candidate.png"
            Image.new("RGB", (1800, 900), (90, 30, 120)).save(source)

            class Images:
                rendered = b""

                def image_source(self, value):
                    if value != "/candidate":
                        raise KeyError(value)
                    return source

                def image(self, body):
                    self.rendered = body
                    return "/rendered"

                def image_bytes(self, value):
                    if value != "/rendered":
                        raise KeyError(value)
                    return self.rendered

            service = Services.__new__(Services)
            service.runtime = SimpleNamespace(
                processing=RLock(), require_write=lambda: None,
                music=root / "music", cache=root / "cache",
                cfg={
                    "output": {
                        "embedded_thumbnail_size": 1200,
                        "upscale_below_ideal": True,
                        "upscale_max_percent": 200,
                    },
                    "range": {"ideal": 1800},
                },
            )
            service.catalog = Images()
            service._validate_comp_payload = lambda payload: dict(payload)
            service.album_row = lambda _album_id: {
                "album_key": "billboard-1994", "path": str(album),
            }
            records = [
                {
                    "track_key": "because-the-night", "path": str(target),
                    "musicbrainz_recordingid": "recording", "musicbrainz_artistid": "artist",
                },
                {"track_key": "other", "path": str(other)},
            ]
            service.hydrate_tracks = lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AssertionError("COMP work must not hydrate the full album")
            )
            service.indexed_tracks = lambda _album_id, keys: [
                item for item in records if item["track_key"] in keys
            ]
            service.hydrate_selected_tracks = lambda _album_id, keys: [
                item for item in records if item["track_key"] in keys
            ]
            recorded = []
            service._comp_track_authority_validated = lambda _path: True
            service._record_comp_track_artwork = (
                lambda *args, **_kwargs: recorded.append(args) or True
            )
            service.refresh_embedding_stats = lambda _row: 1
            service.audit = lambda *_args, **_kwargs: None
            album_events = []
            track_events = []
            service.record_album_write = lambda *args, **_kwargs: album_events.append(args)
            service.record_comp_track_write = (
                lambda *args, **_kwargs: track_events.append(args) or {"durable": True}
            )

            prepared = service.prepare_comp_thumbnail({
                "artist_id": "10k-maniacs", "album_id": "billboard-1994",
                "track_key": "because-the-night", "image": "/candidate",
                "adjustments": {"Brightness": 12}, "upscale": True,
            })
            self.assertFalse(prepared["audio_written"])
            self.assertEqual((prepared["width"], prepared["height"]), (1200, 1200))
            self.assertIsNone(embedded_track_artwork_bytes(target))
            with self.assertRaisesRegex(ValueError, "different track"):
                service.embed_comp_track({
                    "album_id": "billboard-1994", "track_key": "other",
                    "image": "/candidate", "prepared_id": prepared["prepared_id"],
                    "prepared_sha256": prepared["sha256"],
                })
            self.assertIsNone(embedded_track_artwork_bytes(other))

            result = service.embed_comp_track({
                "artist_id": "10k-maniacs", "album_id": "billboard-1994",
                "track_key": "because-the-night", "image": "/candidate",
                "adjustments": {"Brightness": 12}, "upscale": True,
                "prepared_id": prepared["prepared_id"],
                "prepared_sha256": prepared["sha256"],
            })

            with Image.open(BytesIO(embedded_track_artwork_bytes(target))) as embedded:
                self.assertEqual(embedded.size, (1200, 1200))
                self.assertLess(max(embedded.getpixel((600, 50))), 12)
                self.assertGreater(max(embedded.getpixel((600, 600))), 60)
            self.assertIsNone(embedded_track_artwork_bytes(other))
            self.assertEqual((result["width"], result["height"]), (1200, 1200))
            self.assertTrue(result["upscaled"])
            self.assertEqual(result["artwork_sha256"], prepared["sha256"])
            self.assertEqual(result["image"], "/rendered")
            self.assertFalse((root / "cache" / "prepared-comp" / (prepared["prepared_id"] + ".jpg")).exists())
            self.assertEqual(recorded[0][1]["track_key"], "because-the-night")
            self.assertFalse(album_events)
            self.assertEqual(track_events[0][1]["track_key"], "because-the-night")

            target_art = embedded_track_artwork_bytes(target)
            full_result = service.embed_comp_track({
                "album_id": "billboard-1994", "track_key": "other",
                "image": "/candidate", "adjustments": {}, "upscale": False,
            })
            self.assertEqual((full_result["width"], full_result["height"]), (1200, 1200))
            self.assertEqual(embedded_track_artwork_bytes(target), target_art)
            with Image.open(BytesIO(embedded_track_artwork_bytes(other))) as embedded:
                self.assertEqual(embedded.size, (1200, 1200))
            self.assertEqual(recorded[1][1]["track_key"], "other")
            self.assertFalse(album_events)
            self.assertEqual(track_events[1][1]["track_key"], "other")

    def test_embed_track_keeps_write_permission_guard(self):
        service = Services.__new__(Services)
        service.runtime = SimpleNamespace(
            processing=RLock(),
            require_write=lambda: (_ for _ in ()).throw(PermissionError("read mode")),
        )
        with self.assertRaisesRegex(PermissionError, "read mode"):
            service.embed_comp_track({})


if __name__ == "__main__":
    unittest.main()
