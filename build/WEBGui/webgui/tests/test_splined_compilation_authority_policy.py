from __future__ import annotations

from pathlib import Path
from io import BytesIO
import sqlite3
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from mutagen.id3 import APIC, ID3, TALB, TCMP, TIT2, TPE1, TPE2, TXXX, UFID
from PIL import Image

import splined
import splined_compilation_authority_policy as policy
from splined_media_database import schema_path
import splined_media_tags


RECORDING_ID = "59a0c68f-ec68-418d-a29a-fa54a7d9aea9"
ARTIST_ID = "291dcfb8-b31c-496a-905b-9955509d75b6"
OTHER_ARTIST_ID = "11111111-1111-4111-8111-111111111111"
RELEASE_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
WORK_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
WORK_RECORDING_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
OTHER_RECORDING_ID = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None) -> None:
        self.status_code = status_code
        self._payload = payload or {}

    def json(self) -> dict:
        return self._payload


class CompilationAuthorityPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        policy._INSTALLED = False

    def test_advanced_caps_a_large_search_and_keeps_the_third_credited_artist(self) -> None:
        names = ("Thriller", "Bad", "Off the Wall", "Dangerous", "History", "Invincible")
        credit = [{"artist": {"id": ARTIST_ID, "name": "Michael Jackson"}}]
        recordings = []
        for family, name in enumerate(names):
            recordings.append({
                "id": f"{family:08x}-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "title": "Fixture Track", "score": 100 if family == 0 else 94 - family * 2,
                "artist-credit": credit,
                "releases": [{
                    "id": f"{family * 25 + index:08x}-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                    "title": name, "status": "Official", "artist-credit": credit,
                    "release-group": {"id": f"{family:08x}-cccc-4ccc-8ccc-cccccccccccc",
                                      "title": name, "primary-type": "Album"},
                } for index in range(25)],
            })
        orchestra = {
            "id": OTHER_RECORDING_ID, "title": "Fixture Track", "score": 67,
            "artist-credit": [
                {"artist": {"id": OTHER_ARTIST_ID, "name": "Fixture Orchestra"}, "joinphrase": " · "},
                {"artist": {"id": WORK_ID, "name": "Fixture Conductor"}, "joinphrase": " · "},
                *credit,
            ],
            "releases": [{"id": RELEASE_ID, "title": "Orchestra Edition", "status": "Official",
                          "release-group": {"id": WORK_RECORDING_ID, "title": "Orchestra Edition",
                                            "primary-type": "Album"}}],
        }
        recordings.append(orchestra)
        core = SimpleNamespace(mb_headers=lambda *_: ({}, "oauth"), MB_BASE="https://musicbrainz.test/ws/2")
        http = SimpleNamespace(last_mb_request=None, get=Mock(side_effect=[
            FakeResponse(200, {"id": ARTIST_ID, "name": "Michael Jackson"}),
            FakeResponse(200, {"recordings": recordings}),
            FakeResponse(200, {"recordings": recordings}),
        ]))
        options = policy.MusicBrainzOptions(1, 0, 7)
        track = SimpleNamespace(artist="Michael Jackson", title="Fixture Track",
                                artist_mbid=ARTIST_ID, recording_mbid="")
        ordinary = policy.resolve_interactive_identity_matches(core, http, Path("config.toml"), {}, track, options)
        advanced = policy.resolve_advanced_interactive_matches(
            core, http, Path("config.toml"), {}, track, options,
            {"track": track.title}, focused_artist_id=ARTIST_ID,
        )
        self.assertEqual(len(ordinary.candidates), 151)
        self.assertEqual(len(advanced.candidates), 100)
        self.assertEqual(max(item.score for item in ordinary.candidates), 94)
        self.assertEqual(max(item.score for item in advanced.candidates), 100)
        self.assertTrue(all(item.match_basis == "same-artist-title" for item in advanced.candidates))
        self.assertEqual([sum(item.release_title == name for item in advanced.candidates) for name in names],
                         [20, 20, 20, 20, 18, 1])
        alternate = next(item for item in advanced.candidates if item.release_mbid == RELEASE_ID)
        self.assertEqual(alternate.score, 67)
        self.assertEqual(alternate.recording_artist, "Fixture Orchestra · Fixture Conductor · Michael Jackson")
        self.assertEqual(policy.limit_advanced_results(range(10), score=int, family=lambda _: "album"),
                         [9, 8, 7, 6, 5, 4, 3, 2])
        self.assertEqual(policy.limit_advanced_results([1], score=int, family=lambda _: "album"), [1])

    def test_comp_alias_and_lazy_search_find_the_original_and_incubus_release(self) -> None:
        artist = "609e7afd-3552-4102-9501-7611858ea320"
        release = "104b7812-5e6d-4b9d-a26d-33c110482537"
        loud_rocks = "2b106b64-2447-49cf-bd0c-8c94cf9de314"
        credit = [{"name": "Big Punisher", "artist": {"id": artist, "name": "Big Pun"}}]
        album = {
            "id": release, "title": "Capital Punishment", "status": "Official",
            "artist-credit": credit,
            "release-group": {"id": RELEASE_ID, "title": "Capital Punishment", "primary-type": "Album"},
        }
        recording = {
            "id": RECORDING_ID, "title": "Still Not a Player", "score": 100,
            "artist-credit": credit, "releases": [album],
        }
        remix = recording | {
            "id": "090a74ac-ed48-41a2-973d-5a19c0f6eddc", "title": "Still Not a Player",
            "artist-credit": [
                {"artist": {"id": OTHER_ARTIST_ID, "name": "Incubus"}, "joinphrase": " feat. "},
                credit[0] | {"name": "Big Pun"},
            ],
            "releases": [album | {
                "id": loud_rocks, "title": "Loud Rocks",
                "release-group": {"id": WORK_ID, "title": "Loud Rocks", "primary-type": "Album",
                                  "secondary-types": ["Compilation"]},
            }],
        }
        core = SimpleNamespace(mb_headers=lambda *_: ({}, "oauth"), MB_BASE="https://musicbrainz.test/ws/2")
        http = SimpleNamespace(last_mb_request=None, get=Mock(side_effect=[
            FakeResponse(200, {"id": artist, "name": "Big Pun", "aliases": [{"name": "Big Punisher"}]}),
            FakeResponse(200, {"recordings": []}),
            FakeResponse(200, {"recordings": [recording, remix]}),
        ]))
        track = SimpleNamespace(artist="Big Punisher & Joe", title="Still Not a Player",
                                artist_mbid=artist, recording_mbid="")
        result = policy.resolve_interactive_identity_matches(
            core, http, Path("config.toml"), {}, track, policy.MusicBrainzOptions(1, 0, 7),
        )
        self.assertEqual(result.focused_artist_mbid, artist)
        self.assertEqual({item.release_mbid for item in result.candidates}, {release, loud_rocks})
        self.assertEqual(result.recording_status, "missing")
        self.assertEqual(http.get.call_args_list[0].kwargs["params"]["inc"], "aliases")
        self.assertIn('recording:"Still Not a Player"', http.get.call_args_list[1].kwargs["params"]["query"])
        self.assertIn('recording:("Still" AND "Not" AND "a" AND "Player")', http.get.call_args.kwargs["params"]["query"])
        self.assertIn('alias:("Still" AND "Not" AND "a" AND "Player")', http.get.call_args.kwargs["params"]["query"])
        http.get.reset_mock(side_effect=True)
        http.get.side_effect = [
            FakeResponse(200, remix["releases"][0] | {"media": [{"tracks": [{"recording": remix}]}]}),
        ]
        advanced = policy.resolve_advanced_interactive_matches(
            core, http, Path("config.toml"), {}, track, policy.MusicBrainzOptions(1, 0, 7),
            {"link": f"https://musicbrainz.org/release/{loud_rocks}", "artist": "Previous artist",
             "album": "Previous album", "track": "Previous track", "recording_id": RECORDING_ID},
        )
        self.assertEqual(advanced.candidates[0].release_mbid, loud_rocks)
        self.assertEqual(advanced.candidates[0].match_basis, "linked-artwork")
        self.assertEqual(advanced.candidates[0].recording_mbid, "")
        self.assertEqual(advanced.identity_status, "pending")
        self.assertEqual(track.recording_mbid, "")
        self.assertTrue(http.get.call_args.args[0].endswith(f"/release/{loud_rocks}"))
        http.get.reset_mock(side_effect=True)
        http.get.side_effect = [FakeResponse(200, {"releases": [album, remix["releases"][0]]})]
        linked_family = policy.resolve_advanced_interactive_matches(
            core, http, Path("config.toml"), {}, track, policy.MusicBrainzOptions(1, 0, 7),
            {"link": f"https://musicbrainz.org/release-group/{WORK_ID}", "track": "Previous track"},
        )
        self.assertEqual([(item.release_mbid, item.recording_mbid) for item in linked_family.candidates],
                         [(loud_rocks, "")])
        for name in ("Big Punisher", "Big Pun"):
            http.get.reset_mock(side_effect=True)
            http.get.side_effect = [
                FakeResponse(200, {"artists": [{"id": artist, "name": "Big Pun", "score": 100,
                                               "aliases": [{"name": "Big Punisher"}]}]}),
                FakeResponse(200, {"recordings": [remix]}),
            ]
            advanced = policy.resolve_advanced_interactive_matches(
                core, http, Path("config.toml"), {}, track, policy.MusicBrainzOptions(1, 0, 7),
                {"artist": name},
            )
            self.assertEqual(advanced.focused_artist_mbid, artist)
            self.assertEqual(advanced.candidates[0].release_mbid, loud_rocks)
            self.assertEqual(advanced.candidates[0].score, 100)
            self.assertEqual(f'"{name}"', http.get.call_args_list[0].kwargs["params"]["query"])
        http.get.reset_mock(side_effect=True)
        http.get.side_effect = [
            FakeResponse(200, {"recordings": []}),
            FakeResponse(200, {"recordings": [remix]}),
        ]
        title_only = policy.resolve_advanced_interactive_matches(
            core, http, Path("config.toml"), {}, track, policy.MusicBrainzOptions(1, 0, 7),
            {"track": "Alternate Track Title"}, focused_artist_id=artist,
        )
        self.assertEqual(title_only.candidates[0].recording_mbid, remix["id"])
        self.assertEqual(title_only.candidates[0].match_basis, "same-artist-title")
        self.assertEqual(title_only.friendly_title, "Alternate Track Title")
        self.assertEqual(track.title, "Still Not a Player")
        for call in http.get.call_args_list:
            self.assertTrue(call.args[0].endswith("/recording/"))
            self.assertIn(f"arid:{artist}", call.kwargs["params"]["query"])
        self.assertIn("alias:(Alternate~1 AND Track~1 AND Title~1)", http.get.call_args.kwargs["params"]["query"])
        http.get.reset_mock(side_effect=True)
        http.get.side_effect = [FakeResponse(200, remix)]
        exact_id = policy.resolve_advanced_interactive_matches(
            core, http, Path("config.toml"), {}, track, policy.MusicBrainzOptions(1, 0, 7),
            {"recording_id": remix["id"]},
        )
        self.assertEqual(exact_id.candidates[0].match_basis, "exact-recording")
        self.assertEqual(exact_id.candidates[0].recording_mbid, remix["id"])
        self.assertEqual(exact_id.identity_status, "pending")
        self.assertEqual(policy.advanced_musicbrainz_fields({
            "link": f'https://musicbrainz.org/recording/{remix["id"]}/aliases',
        })["recording_id"], remix["id"])
        with self.assertRaisesRegex(ValueError, "MusicBrainz"):
            policy.advanced_musicbrainz_fields({"link": f"https://musicbrainz.org.example/release/{release}"})

    def test_bill_cosby_typed_title_retries_when_strict_results_have_no_official_edition(self) -> None:
        artist = "0646d80c-7ee1-46e9-a169-2979dee41bc6"
        recording = "2b29b072-af4a-4678-ada7-0fa9d7f92440"
        release = "cb180d70-4074-4b70-bc28-71c1997fa6fc"
        title = "Little Ole Man (Uptight, Everything's Alright)"
        credit = [{"artist": {"id": artist, "name": "Bill Cosby"}}]
        group = {"primary-type": "Album", "secondary-types": ["Compilation"]}
        unofficial = {
            "id": OTHER_RECORDING_ID, "title": "Little Old Man", "score": 100,
            "artist-credit": credit,
            "releases": [{"id": RELEASE_ID, "title": "Wow (At Last), Volume 2", "release-group": group}],
        }
        official = {
            "id": recording, "title": title, "score": 80, "artist-credit": credit,
            "releases": [{"id": release, "title": "One Hit Wonders: A Novelty Experience",
                          "status": "Official", "release-group": group}],
        }
        core = SimpleNamespace(mb_headers=lambda *_: ({}, "oauth"), MB_BASE="https://musicbrainz.test/ws/2")
        http = SimpleNamespace(last_mb_request=None, get=Mock(side_effect=[
            FakeResponse(200, {"recordings": [unofficial]}),
            FakeResponse(200, {"recordings": [unofficial, official]}),
        ]))
        result = policy.resolve_advanced_interactive_matches(
            core, http, Path("config.toml"), {}, SimpleNamespace(artist="Bill Cosby", title=title),
            policy.MusicBrainzOptions(1, 0, 7), {"track": "little old man"},
            focused_artist_id=artist, verified_artist_name="Bill Cosby",
        )
        self.assertEqual([(item.release_mbid, item.score) for item in result.candidates], [(release, 80)])
        self.assertEqual(http.get.call_args_list[0].kwargs["params"]["query"], f'recording:"little old man" AND arid:{artist}')
        self.assertIn("recording:(little~1 AND old~1 AND man~1)", http.get.call_args.kwargs["params"]["query"])

    def test_track_write_survives_network_filesystem_metadata_denial(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            track = Path(directory) / "selected.mp3"
            untouched = Path(directory) / "other.mp3"
            ID3().save(track)
            ID3().save(untouched)
            before = untouched.read_bytes()
            artwork = BytesIO()
            Image.new("RGB", (32, 32), "blue").save(artwork, "PNG")
            with patch.object(
                policy.shutil,
                "copymode",
                side_effect=PermissionError("Operation not permitted"),
            ):
                policy.replace_embedded_artwork(
                    track,
                    artwork.getvalue(),
                    "png",
                    {"width": 32, "height": 32},
                )
            frames = ID3(track).getall("APIC")
            self.assertEqual(len(frames), 1)
            self.assertEqual(frames[0].data, artwork.getvalue())
            self.assertEqual(untouched.read_bytes(), before)

    def test_track_write_retries_transient_windows_publication_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            track = Path(directory) / "selected.mp3"
            ID3().save(track)
            artwork = BytesIO()
            Image.new("RGB", (32, 32), "green").save(artwork, "PNG")
            replace = policy.os.replace
            attempts = 0

            def transient_lock(source, destination):
                nonlocal attempts
                attempts += 1
                if attempts < 3:
                    raise PermissionError("Windows reader still holds the audio file")
                return replace(source, destination)

            with (
                patch.object(policy.os, "replace", side_effect=transient_lock),
                patch.object(policy.time, "sleep"),
            ):
                policy.replace_embedded_artwork(
                    track,
                    artwork.getvalue(),
                    "png",
                    {"width": 32, "height": 32},
                )

            self.assertEqual(attempts, 3)
            self.assertEqual(ID3(track).getall("APIC")[0].data, artwork.getvalue())

    def test_real_mp3_writer_preserves_id3v24_multivalue_and_musicbrainz(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            track = Path(directory) / "tagged.mp3"
            tags = ID3()
            tags.add(TIT2(encoding=3, text=["Fooey"]))
            tags.add(TPE1(encoding=3, text=["Sammy Hagar", "Taj Mahal"]))
            tags.add(TPE2(encoding=3, text=["Sammy Hagar", "Sammy Hagar & Friends"]))
            tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[ARTIST_ID]))
            tags.add(TXXX(encoding=3, desc="CUSTOM MULTIVALUE", text=["One", "Two"]))
            tags.save(track, v2_version=4)
            before = ID3(track)
            picture = BytesIO()
            Image.new("RGB", (32, 32), "red").save(picture, "PNG")

            policy.replace_embedded_artwork(
                track, picture.getvalue(), "png", {"width": 32, "height": 32}
            )

            after = ID3(track)
            self.assertEqual(after.version, before.version)
            for key in ("TIT2", "TPE1", "TPE2", "TXXX:MusicBrainz Artist Id", "TXXX:CUSTOM MULTIVALUE"):
                self.assertEqual(repr(after[key]), repr(before[key]), key)
            self.assertEqual(after["TPE1"].text, ["Sammy Hagar", "Taj Mahal"])
            self.assertEqual(after["TXXX:CUSTOM MULTIVALUE"].text, ["One", "Two"])
            self.assertEqual(after.getall("APIC")[0].data, picture.getvalue())

    def test_integrity_rejects_mutated_artist_before_original_is_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            track = Path(directory) / "tagged.mp3"
            tags = ID3()
            tags.add(TPE1(encoding=3, text=["Sammy Hagar", "Taj Mahal"]))
            tags.save(track, v2_version=4)
            original = track.read_bytes()
            picture = BytesIO()
            Image.new("RGB", (32, 32), "blue").save(picture, "PNG")
            real_writer = policy._replace_id3_front

            def injected_mutation(path, content, mime):
                real_writer(path, content, mime)
                edited = ID3(path)
                edited["TPE1"].text = ["Corrupted Artist"]
                edited.save(path, v2_version=4)

            with patch.object(policy, "_replace_id3_front", side_effect=injected_mutation):
                with self.assertRaisesRegex(ValueError, "INTEGRITY VIOLATION"):
                    policy.replace_embedded_artwork(
                        track, picture.getvalue(), "png", {"width": 32, "height": 32}
                    )
            self.assertEqual(track.read_bytes(), original)

    def test_integrity_rejects_musicbrainz_tag_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            track = Path(directory) / "original.mp3"
            tags = ID3()
            tags.add(TPE1(encoding=3, text=["Sammy Hagar", "Taj Mahal"]))
            tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[ARTIST_ID]))
            tags.save(track, v2_version=4)
            original = track.read_bytes()
            picture = BytesIO()
            Image.new("RGB", (32, 32), "green").save(picture, "PNG")
            valid = policy._replace_id3_front

            def corrupt_mbids(path, content, mime):
                valid(path, content, mime)
                mutated = ID3(path)
                mutated["TXXX:MusicBrainz Artist Id"].text = [OTHER_ARTIST_ID]
                mutated.save(path, v2_version=4)

            with patch.object(policy, "_replace_id3_front", side_effect=corrupt_mbids):
                with self.assertRaisesRegex(ValueError, "INTEGRITY VIOLATION"):
                    policy.replace_embedded_artwork(
                        track, picture.getvalue(), "png", {"width": 32, "height": 32}
                    )
            self.assertEqual(track.read_bytes(), original)

    def test_integrity_rejects_id3_version_downgrade(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            track = Path(directory) / "v24.mp3"
            tags = ID3()
            tags.add(TPE1(encoding=3, text=["Sammy Hagar", "Taj Mahal"]))
            tags.save(track, v2_version=4)
            original = track.read_bytes()
            picture = BytesIO()
            Image.new("RGB", (32, 32), "green").save(picture, "PNG")
            valid = policy._replace_id3_front

            def downgrade(path, content, mime):
                valid(path, content, mime)
                ID3(path).save(path, v2_version=3)

            with patch.object(policy, "_replace_id3_front", side_effect=downgrade):
                with self.assertRaisesRegex(ValueError, "INTEGRITY VIOLATION"):
                    policy.replace_embedded_artwork(
                        track, picture.getvalue(), "png", {"width": 32, "height": 32}
                    )
            self.assertEqual(track.read_bytes(), original)

    def test_integrity_rejects_modified_mp3_audio_payload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            track = Path(directory) / "audio.mp3"
            tags = ID3()
            tags.add(TPE1(encoding=3, text=["Artist"]))
            tags.save(track, v2_version=4)
            original = track.read_bytes()
            picture = BytesIO()
            Image.new("RGB", (32, 32), "green").save(picture, "PNG")
            valid = policy._replace_id3_front

            def corrupt_audio(path, content, mime):
                valid(path, content, mime)
                with path.open("ab") as writer:
                    writer.write(b"MODIFIED MPEG FRAME DATA")

            with patch.object(policy, "_replace_id3_front", side_effect=corrupt_audio):
                with self.assertRaisesRegex(ValueError, "INTEGRITY VIOLATION"):
                    policy.replace_embedded_artwork(
                        track, picture.getvalue(), "png", {"width": 32, "height": 32}
                    )
            self.assertEqual(track.read_bytes(), original)

    def test_real_mp3_writer_never_converts_id3v23_to_v24(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            track = Path(directory) / "v23.mp3"
            tags = ID3()
            tags.add(TPE1(encoding=1, text=["Sammy Hagar"]))
            tags.save(track, v2_version=3)
            original = ID3(track)
            picture = BytesIO()
            Image.new("RGB", (32, 32), "green").save(picture, "PNG")
            policy.replace_embedded_artwork(
                track, picture.getvalue(), "png", {"width": 32, "height": 32}
            )
            self.assertEqual(ID3(track).version, original.version)

    def test_album_and_track_eligibility_use_local_tags_only(self) -> None:
        missing_album = SimpleNamespace(
            compilation="1",
            album_mbid=None,
            recording_mbid=RECORDING_ID,
            artist_mbid=ARTIST_ID,
        )
        normal = SimpleNamespace(
            compilation="1",
            album_mbid="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            recording_mbid=RECORDING_ID,
            artist_mbid=ARTIST_ID,
        )
        self.assertTrue(policy.manual_album_eligible([missing_album]))
        self.assertFalse(policy.manual_album_eligible([normal]))
        self.assertEqual(policy.manual_track_eligible(missing_album), (True, ""))

        missing_album.compilation = "0"
        self.assertTrue(policy.manual_album_eligible([missing_album]))
        self.assertEqual(policy.manual_track_eligible(missing_album), (True, ""))

        missing_album.artist_mbid = f"{ARTIST_ID}; {OTHER_ARTIST_ID}"
        self.assertEqual(policy.manual_track_eligible(missing_album), (True, ""))

        missing_album.recording_mbid = None
        eligible, reason = policy.manual_track_eligible(missing_album)
        self.assertTrue(eligible)
        self.assertEqual(reason, "")

    def test_manual_text_discovery_uses_artist_and_track_but_never_album(self) -> None:
        response = FakeResponse(
            200,
            {
                "recordings": [
                    {
                        "id": RECORDING_ID,
                        "score": 98,
                        "title": "Theme From A Summer Place",
                        "artist-credit": [
                            {"artist": {"id": ARTIST_ID, "name": "Percy Faith"}}
                        ],
                        "releases": [
                            {
                                "id": RELEASE_ID,
                                "title": "A Summer Place",
                                "status": "Official",
                                "date": "1960-01-01",
                                "country": "US",
                                "release-group": {
                                    "id": "99999999-9999-4999-8999-999999999999",
                                    "primary-type": "Album",
                                    "secondary-types": [],
                                },
                            }
                        ],
                    }
                ]
            },
        )
        http = SimpleNamespace(last_mb_request=None, get=Mock(return_value=response))
        core = SimpleNamespace(
            mb_headers=lambda *_args: ({"User-Agent": "test"}, "oauth"),
            MB_BASE="https://musicbrainz.test/ws/2",
        )
        track = SimpleNamespace(
            artist="Percy Faith",
            title="Theme From A Summer Place",
            album="Billboard Hot 100 Singles of 1960",
        )
        results, error = policy.discover_recording_releases(
            core,
            http,
            Path("config.toml"),
            {},
            track,
            policy.MusicBrainzOptions(1, 0.001, 7.0),
        )
        self.assertEqual(error, "")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].release_class, "album")
        params = http.get.call_args.kwargs["params"]
        self.assertIn('recording:"Theme From A Summer Place"', params["query"])
        self.assertIn('artist:"Percy Faith"', params["query"])
        self.assertNotIn("Billboard Hot 100", params["query"])
        self.assertNotIn("limit", params)

    def test_interactive_identity_results_validate_ids_and_group_release_families(self) -> None:
        artist = {"id": ARTIST_ID, "name": "10,000 Maniacs"}
        artist_credit = [{"artist": artist}]
        exact_group = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
        alternate_group = "ffffffff-ffff-4fff-8fff-ffffffffffff"
        exact = {
            "id": RECORDING_ID,
            "title": "Because the Night",
            "artist-credit": artist_credit,
            "relations": [],
            "releases": [{
                "id": RELEASE_ID,
                "title": "Billboard Hot 100 Singles of 1994",
                "status": "Official",
                "date": "1994",
                "country": "US",
                "artist-credit": [{"artist": {"id": OTHER_ARTIST_ID, "name": "Various Artists"}}],
                "release-group": {
                    "id": exact_group,
                    "title": "Billboard Hot 100 Singles of 1994",
                    "primary-type": "Album",
                    "secondary-types": ["Compilation"],
                },
            }, {
                "id": "cdcdcdcd-cdcd-4dcd-8dcd-cdcdcdcdcdcd",
                "title": "Billboard Hot 100 Singles of 1994",
                "status": "Official",
                "date": "1995",
                "country": "CA",
                "artist-credit": [{"artist": {"id": OTHER_ARTIST_ID, "name": "Various Artists"}}],
                "release-group": {
                    "id": exact_group,
                    "title": "Billboard Hot 100 Singles of 1994",
                    "primary-type": "Album",
                    "secondary-types": ["Compilation"],
                },
            }],
        }
        alternate = {
            "id": OTHER_RECORDING_ID,
            "score": 99,
            "title": "Because the Night (Unplugged)",
            "artist-credit": artist_credit,
            "releases": [{
                "id": "abababab-abab-4bab-8bab-abababababab",
                "title": "Campfire Songs",
                "status": "Official",
                "date": "2004-02-17",
                "country": "US",
                "artist-credit": artist_credit,
                "release-group": {
                    "id": alternate_group,
                    "title": "Campfire Songs: The Popular, Obscure & Unknown Recordings of 10,000 Maniacs",
                    "primary-type": "Album",
                    "secondary-types": ["Compilation"],
                },
            }],
        }
        http = SimpleNamespace(
            last_mb_request=None,
            get=Mock(side_effect=[
                FakeResponse(200, artist),
                FakeResponse(200, exact),
                FakeResponse(200, {"recordings": [alternate]}),
            ]),
        )
        core = SimpleNamespace(
            mb_headers=lambda *_args: ({"User-Agent": "test"}, "oauth"),
            MB_BASE="https://musicbrainz.test/ws/2",
        )
        result = policy.resolve_interactive_identity_matches(
            core,
            http,
            Path("config.toml"),
            {},
            SimpleNamespace(
                artist="10,000 Maniacs",
                title="Because the Night",
                album="Billboard Hot 100 Singles of 1994",
                artist_mbid=ARTIST_ID,
                recording_mbid=RECORDING_ID,
            ),
            policy.MusicBrainzOptions(1, 0.001, 7.0),
        )

        self.assertEqual(result.identity_status, "valid")
        self.assertEqual(result.recording_status, "valid")
        self.assertEqual(result.artist_status, "valid")
        self.assertEqual(result.focused_artist_mbid, ARTIST_ID)
        self.assertTrue(result.used_fuzzy_search)
        self.assertEqual([item.score for item in result.candidates], [100, 100, 94])
        self.assertEqual(
            [item.match_basis for item in result.candidates],
            ["exact-recording", "exact-recording", "same-artist-title"],
        )
        self.assertEqual(
            len({item.release_group_mbid for item in result.candidates[:2]}), 1
        )
        self.assertEqual(result.candidates[0].release_group_title, "Billboard Hot 100 Singles of 1994")
        self.assertEqual(result.candidates[2].release_group_title, "Campfire Songs: The Popular, Obscure & Unknown Recordings of 10,000 Maniacs")
        search = http.get.call_args_list[-1].kwargs["params"]["query"]
        self.assertIn(f"arid:{ARTIST_ID}", search)
        self.assertIn('recording:"Because the Night"', search)
        self.assertNotIn("Billboard Hot 100 Singles of 1994", search)

    def test_interactive_identity_keeps_missing_recording_distinct_from_artist_authority(self) -> None:
        credit = [{"artist": {"id": ARTIST_ID, "name": "10,000 Maniacs"}}]
        suggestion = {
            "id": OTHER_RECORDING_ID,
            "score": 91,
            "title": "Because the Night",
            "artist-credit": credit,
            "releases": [{
                "id": RELEASE_ID,
                "title": "Campfire Songs",
                "status": "Official",
                "artist-credit": credit,
                "release-group": {
                    "id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
                    "title": "Campfire Songs",
                    "primary-type": "Album",
                    "secondary-types": ["Compilation"],
                },
            }],
        }
        http = SimpleNamespace(last_mb_request=None, get=Mock(side_effect=[
            FakeResponse(200, {"id": ARTIST_ID, "name": "10,000 Maniacs"}),
            FakeResponse(200, {"recordings": [suggestion]}),
        ]))
        result = policy.resolve_interactive_identity_matches(
            SimpleNamespace(
                mb_headers=lambda *_args: ({}, "oauth"),
                MB_BASE="https://musicbrainz.test/ws/2",
            ),
            http, Path("config.toml"), {},
            SimpleNamespace(
                artist="10,000 Maniacs", title="Because the Night",
                artist_mbid=ARTIST_ID, recording_mbid="",
            ),
            policy.MusicBrainzOptions(1, 0.001, 7.0),
        )
        self.assertEqual(result.artist_status, "valid")
        self.assertEqual(result.recording_status, "missing")
        self.assertEqual(result.identity_status, "missing")
        self.assertEqual(result.candidates[0].score, 91)
        self.assertEqual(result.candidates[0].match_basis, "same-artist-title")
        self.assertIn(f"arid:{ARTIST_ID}", http.get.call_args.kwargs["params"]["query"])

    def test_interactive_identity_rejects_mismatch_after_artist_name_recovery(self) -> None:
        http = SimpleNamespace(
            last_mb_request=None,
            get=Mock(return_value=FakeResponse(200, {
                "id": ARTIST_ID, "name": "Different Artist",
            })),
        )
        result = policy.resolve_interactive_identity_matches(
            SimpleNamespace(
                mb_headers=lambda *_args: ({}, "oauth"),
                MB_BASE="https://musicbrainz.test/ws/2",
            ),
            http, Path("config.toml"), {},
            SimpleNamespace(
                artist="10,000 Maniacs", title="Because the Night",
                artist_mbid=ARTIST_ID, recording_mbid=RECORDING_ID,
            ),
            policy.MusicBrainzOptions(1, 0.001, 7.0),
        )
        self.assertEqual(result.artist_status, "invalid")
        self.assertEqual(result.recording_status, "unresolved")
        self.assertEqual(result.candidates, ())
        self.assertEqual(http.get.call_count, 2)
        self.assertTrue(http.get.call_args_list[-1].args[0].endswith("/artist/"))

    def test_interactive_identity_recovers_missing_artist_id_by_name(self) -> None:
        credit = [{"artist": {"id": ARTIST_ID, "name": "10,000 Maniacs"}}]
        suggestion = {
            "id": OTHER_RECORDING_ID,
            "score": 91,
            "title": "Because the Night",
            "artist-credit": credit,
            "releases": [{
                "id": RELEASE_ID,
                "title": "Campfire Songs",
                "status": "Official",
                "artist-credit": credit,
                "release-group": {
                    "id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
                    "title": "Campfire Songs",
                    "primary-type": "Album",
                    "secondary-types": ["Compilation"],
                },
            }],
        }
        http = SimpleNamespace(last_mb_request=None, get=Mock(side_effect=[
            FakeResponse(200, {"artists": [{
                "id": ARTIST_ID, "name": "10,000 Maniacs", "score": 100,
            }]}),
            FakeResponse(200, {"recordings": [suggestion]}),
        ]))
        result = policy.resolve_interactive_identity_matches(
            SimpleNamespace(
                mb_headers=lambda *_args: ({}, "oauth"),
                MB_BASE="https://musicbrainz.test/ws/2",
            ),
            http, Path("config.toml"), {},
            SimpleNamespace(
                artist="10,000 Maniacs", title="Because the Night",
                artist_mbid="", recording_mbid="",
            ),
            policy.MusicBrainzOptions(1, 0.001, 7.0),
        )
        self.assertEqual(result.artist_status, "valid")
        self.assertEqual(result.focused_artist_mbid, ARTIST_ID)
        self.assertEqual(result.candidates[0].release_group_title, "Campfire Songs")
        self.assertTrue(any("recovered" in warning for warning in result.warnings))

    def test_interactive_identity_accepts_focused_id_from_multi_artist_credit(self) -> None:
        artist_credit = [
            {"artist": {"id": ARTIST_ID, "name": "A Great Big World"}},
            {"joinphrase": " & ", "artist": {
                "id": OTHER_ARTIST_ID, "name": "Christina Aguilera",
            }},
        ]
        exact = {
            "id": RECORDING_ID,
            "title": "Say Something",
            "artist-credit": artist_credit,
            "releases": [{
                "id": RELEASE_ID,
                "title": "Is There Anybody Out There?",
                "status": "Official",
                "artist-credit": artist_credit,
                "release-group": {
                    "id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
                    "title": "Is There Anybody Out There?",
                    "primary-type": "Album",
                    "secondary-types": [],
                },
            }],
            "relations": [],
        }
        http = SimpleNamespace(last_mb_request=None, get=Mock(side_effect=[
            FakeResponse(200, {"id": ARTIST_ID, "name": "A Great Big World"}),
            FakeResponse(200, exact),
            FakeResponse(200, {"recordings": []}),
        ]))

        result = policy.resolve_interactive_identity_matches(
            SimpleNamespace(
                mb_headers=lambda *_args: ({}, "oauth"),
                MB_BASE="https://musicbrainz.test/ws/2",
            ),
            http, Path("config.toml"), {},
            SimpleNamespace(
                artist="A Great Big World; Christina Aguilera",
                title="Say Something",
                artist_mbid=ARTIST_ID,
                recording_mbid=RECORDING_ID,
            ),
            policy.MusicBrainzOptions(1, 0.001, 7.0),
        )

        self.assertEqual(result.artist_status, "valid")
        self.assertEqual(result.recording_status, "valid")
        self.assertEqual(result.identity_status, "valid")
        self.assertEqual(result.focused_artist_mbid, ARTIST_ID)
        self.assertTrue(result.candidates)

    def test_interactive_work_matches_exclude_other_artist_recordings(self) -> None:
        credit = [{"artist": {"id": ARTIST_ID, "name": "10,000 Maniacs"}}]
        exact = {
            "id": RECORDING_ID,
            "title": "Because the Night",
            "artist-credit": credit,
            "releases": [],
            "relations": [{"work": {"id": WORK_ID}}],
        }
        work = {"id": WORK_ID, "relations": [
            {"recording": {
                "id": OTHER_RECORDING_ID, "title": "Because the Night",
                "artist-credit": [{"artist": {
                    "id": OTHER_ARTIST_ID, "name": "Other Artist",
                }}],
            }},
            {"recording": {
                "id": WORK_RECORDING_ID, "title": "Because the Night",
                "artist-credit": credit,
            }},
        ]}
        related = {
            "id": WORK_RECORDING_ID,
            "title": "Because the Night",
            "artist-credit": credit,
            "releases": [{
                "id": RELEASE_ID, "title": "Campfire Songs",
                "status": "Official", "artist-credit": credit,
                "release-group": {
                    "id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
                    "title": "Campfire Songs", "primary-type": "Album",
                    "secondary-types": ["Compilation"],
                },
            }],
        }
        http = SimpleNamespace(last_mb_request=None, get=Mock(side_effect=[
            FakeResponse(200, {"id": ARTIST_ID, "name": "10,000 Maniacs"}),
            FakeResponse(200, exact), FakeResponse(200, work),
            FakeResponse(200, related), FakeResponse(200, {"recordings": []}),
        ]))
        result = policy.resolve_interactive_identity_matches(
            SimpleNamespace(
                mb_headers=lambda *_args: ({}, "oauth"),
                MB_BASE="https://musicbrainz.test/ws/2",
            ),
            http, Path("config.toml"), {},
            SimpleNamespace(
                artist="10,000 Maniacs", title="Because the Night",
                artist_mbid=ARTIST_ID, recording_mbid=RECORDING_ID,
            ),
            policy.MusicBrainzOptions(1, 0.001, 7.0),
        )
        self.assertEqual(result.recording_status, "valid")
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(result.candidates[0].recording_mbid, WORK_RECORDING_ID)
        self.assertEqual(result.candidates[0].score, 95)
        self.assertEqual(result.candidates[0].match_basis, "related-work")
        urls = [call.args[0] for call in http.get.call_args_list]
        self.assertFalse(any(OTHER_RECORDING_ID in url for url in urls))

    def test_interactive_identity_reports_zero_results_and_provider_failure(self) -> None:
        http = SimpleNamespace(last_mb_request=None, get=Mock(side_effect=[
            FakeResponse(200, {"id": ARTIST_ID, "name": "10,000 Maniacs"}),
            FakeResponse(503),
        ]))
        result = policy.resolve_interactive_identity_matches(
            SimpleNamespace(
                mb_headers=lambda *_args: ({}, "oauth"),
                MB_BASE="https://musicbrainz.test/ws/2",
            ),
            http, Path("config.toml"), {},
            SimpleNamespace(
                artist="10,000 Maniacs", title="Because the Night",
                artist_mbid=ARTIST_ID, recording_mbid="",
            ),
            policy.MusicBrainzOptions(1, 0.001, 7.0),
        )
        self.assertEqual(result.candidates, ())
        self.assertEqual(result.recording_status, "missing")
        self.assertIn("no MusicBrainz Recording ID", result.error)
        self.assertTrue(any("HTTP 503" in warning for warning in result.warnings))

    def test_completed_track_ledger_resumes_and_finishes_album(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "splined.db"
            connection = sqlite3.connect(database)
            connection.executescript(
                schema_path().read_text(encoding="utf-8")
            )
            connection.close()
            first = SimpleNamespace(
                path=root / "01.flac",
                recording_mbid=RECORDING_ID,
                artist_mbid=ARTIST_ID,
            )
            second = SimpleNamespace(
                path=root / "02.flac",
                recording_mbid="22222222-2222-4222-8222-222222222222",
                artist_mbid=ARTIST_ID,
            )
            core = SimpleNamespace(
                runtime_cache_dir=lambda *_args: root,
                display_version=lambda: "test",
            )

            policy.record_application(
                core,
                root / "config.toml",
                {},
                first,
                source_kind="local-library",
                source_locator=str(root / "cover.jpg"),
                release_mbid="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                artwork=b"first",
                outcome="embedded-replaced",
                authority_validated=True,
                album_path=str(root / "Compilation"),
                total_tracks=2,
                completed_tracks=1,
            )
            completed = policy.completed_track_paths(
                core,
                root / "config.toml",
                {},
                str(root / "Compilation"),
                [first, second],
            )
            self.assertEqual(completed, {str(first.path)})

            policy.record_application(
                core,
                root / "config.toml",
                {},
                second,
                source_kind="coverartarchive",
                source_locator="https://example.test/cover.jpg",
                release_mbid="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                artwork=b"second",
                outcome="embedded-replaced",
                authority_validated=True,
                album_path=str(root / "Compilation"),
                total_tracks=2,
                completed_tracks=2,
            )
            connection = sqlite3.connect(database)
            row = connection.execute(
                "SELECT total_tracks, completed_tracks, status "
                "FROM compilation_album_progress"
            ).fetchone()
            connection.close()
            self.assertEqual(row, (2, 2, "complete"))

    def test_zero_completed_progress_is_persisted_as_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            connection = sqlite3.connect(root / "splined.db")
            connection.executescript(
                schema_path().read_text(encoding="utf-8")
            )
            connection.close()
            core = SimpleNamespace(
                runtime_cache_dir=lambda *_args: root,
                display_version=lambda: "test",
            )
            policy.record_progress(
                core,
                root / "config.toml",
                {},
                str(root / "Compilation"),
                100,
                0,
            )
            connection = sqlite3.connect(root / "splined.db")
            row = connection.execute(
                "SELECT total_tracks, completed_tracks, status "
                "FROM compilation_album_progress"
            ).fetchone()
            connection.close()
            self.assertEqual(row, (100, 0, "incomplete"))

    def test_standard_musicbrainz_ufid_is_the_recording_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "track.mp3"
            tags = ID3()
            tags.add(TIT2(encoding=3, text=["Theme From A Summer Place"]))
            tags.add(TPE1(encoding=3, text=["Percy Faith"]))
            tags.add(TALB(encoding=3, text=["Curated Compilation"]))
            tags.add(TPE2(encoding=3, text=["Various Artists"]))
            tags.add(TCMP(encoding=3, text=["1"]))
            tags.add(
                TXXX(
                    encoding=3,
                    desc="MusicBrainz Artist Id",
                    text=[f"{ARTIST_ID}; {OTHER_ARTIST_ID}"],
                )
            )
            tags.add(
                UFID(
                    owner="http://musicbrainz.org",
                    data=RECORDING_ID.encode("ascii"),
                )
            )
            tags.save(path, v2_version=4)

            runtime_track = splined.read_track(path)
            self.assertEqual(runtime_track.recording_mbid, RECORDING_ID)
            self.assertEqual(
                policy._mbids(runtime_track.artist_mbid),
                {ARTIST_ID, OTHER_ARTIST_ID},
            )

            parsed = SimpleNamespace(tags=ID3(path))
            with patch.object(
                splined_media_tags,
                "MutagenFile",
                return_value=parsed,
            ):
                identity = splined_media_tags.read_track_identity_tags(path)
            self.assertEqual(identity["recording_mbid"], RECORDING_ID)
            self.assertEqual(
                policy._mbids(identity["artist_mbid"]),
                {ARTIST_ID, OTHER_ARTIST_ID},
            )

    def test_track_identity_preserves_every_multivalue_artist_credit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "track.mp3"
            tags = ID3()
            tags.add(TIT2(encoding=3, text=["Song"]))
            tags.add(TPE1(encoding=3, text=["Rob Wasserman", "Aaron Neville"]))
            tags.add(TALB(encoding=3, text=["Gold"]))
            tags.add(TPE2(encoding=3, text=["Aaron Neville"]))
            tags.save(path, v2_version=4)

            parsed = SimpleNamespace(tags={
                "title": ["Song"],
                "artist": ["Rob Wasserman", "Aaron Neville"],
            })
            with patch.object(splined_media_tags, "MutagenFile", return_value=parsed):
                identity = splined_media_tags.read_track_identity_tags(path)

            self.assertEqual(
                identity["artist"],
                "Rob Wasserman"
                + splined_media_tags.ARTIST_CREDIT_SEPARATOR
                + "Aaron Neville",
            )

    def test_representative_album_and_track_identity_share_one_tag_view(self) -> None:
        parsed = SimpleNamespace(tags={
            "title": ["Song"],
            "artist": ["Track Artist"],
            "album": ["Album"],
            "albumartist": ["Album Artist"],
            "musicbrainz_trackid": [RECORDING_ID],
            "musicbrainz_artistid": [ARTIST_ID],
            "musicbrainz_albumid": [RELEASE_ID],
        })
        with patch.object(
            splined_media_tags, "MutagenFile", return_value=parsed
        ) as opened:
            album, track = (
                splined_media_tags.read_album_and_track_identity_tags(
                    Path("representative.mp3")
                )
            )
            rows, reads, reuses = splined_media_tags.inspect_album_tracks(
                SimpleNamespace(
                    audio_files=[Path("representative.mp3")],
                    audio_metadata={"representative.mp3": (0, 0)},
                ),
                "album",
                {},
                force_read=True,
                preloaded={"representative.mp3": track},
            )
        # Mutagen's easy/raw views may each open the tag block once, but the
        # bounded all-track pass must not open the representative again.
        self.assertEqual(opened.call_count, 2)
        self.assertEqual(album["album"], "Album")
        self.assertEqual(album["album_mbid"], RELEASE_ID)
        self.assertEqual(track["title"], "Song")
        self.assertEqual(track["recording_mbid"], RECORDING_ID)
        self.assertEqual((len(rows), reads, reuses), (1, 1, 0))

    def test_credential_options_use_exact_json_names(self) -> None:
        core = SimpleNamespace(
            credential_file=lambda *_args: Path("musicbrainz.json"),
            load_json=lambda *_args: {
                "options": {
                    "min_delay": 1.05,
                    "recording_timeout": 7,
                    "retry_max": 4,
                }
            },
            SplinedError=ValueError,
        )
        result = policy.credential_options(core, Path("config.toml"), {})
        self.assertEqual(result, policy.MusicBrainzOptions(4, 1.05, 7.0))

        core.load_json = lambda *_args: {"options": {"retry_max": 4}}
        with self.assertRaisesRegex(ValueError, "min_delay"):
            policy.credential_options(core, Path("config.toml"), {})

    def test_release_order_is_album_soundtrack_compilation(self) -> None:
        def release(
            release_id: str,
            title: str,
            primary: str,
            secondary: list[str],
            date: str,
        ) -> dict:
            return {
                "id": release_id,
                "title": title,
                "date": date,
                "status": "Official",
                "artist-credit": [
                    {"artist": {"id": ARTIST_ID, "name": "Artist"}}
                ],
                "release-group": {
                    "id": "99999999-9999-4999-8999-999999999999",
                    "primary-type": primary,
                    "secondary-types": secondary,
                },
            }

        payload = {
            "releases": [
                release("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "OST", "Album", ["Soundtrack"], "1970"),
                release("cccccccc-cccc-4ccc-8ccc-cccccccccccc", "Comp", "Album", ["Compilation"], "1980"),
                release("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "Original", "Album", [], "1960"),
                release("dddddddd-dddd-4ddd-8ddd-dddddddddddd", "Single", "Single", [], "1959"),
                release("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee", "Live", "Album", ["Live"], "1961"),
            ]
        }
        result = policy._rank_releases(payload, RECORDING_ID, ARTIST_ID)
        self.assertEqual(
            [item.release_class for item in result],
            ["album", "soundtrack", "compilation"],
        )
        self.assertEqual(result[0].release_title, "Original")

    def test_retry_max_is_total_attempt_count(self) -> None:
        http = SimpleNamespace(
            last_mb_request=None,
            get=Mock(return_value=FakeResponse(503)),
        )
        core = SimpleNamespace(
            MB_BASE="https://musicbrainz.invalid/ws/2",
            mb_headers=lambda *_args: ({"Authorization": "Bearer secret"}, "OAuthBearer"),
        )
        track = SimpleNamespace(
            recording_mbid=RECORDING_ID,
            artist_mbid=ARTIST_ID,
        )
        with (
            patch.object(policy, "_cached_releases", return_value=()),
            patch.object(policy.time, "sleep"),
        ):
            result = policy.resolve_release_candidates(
                core,
                http,
                Path("config.toml"),
                {},
                track,
                policy.MusicBrainzOptions(4, 1.05, 7.0),
            )
        self.assertEqual(http.get.call_count, 4)
        self.assertEqual(result.source, "musicbrainz")
        self.assertIn("503", result.error)
        self.assertTrue(
            all(call.kwargs["timeout"] == 7.0 for call in http.get.call_args_list)
        )

    def test_work_fallback_only_looks_up_recordings_for_local_artist_id(self) -> None:
        artist_credit = [
            {"artist": {"id": ARTIST_ID, "name": "10cc"}}
        ]
        tagged_recording = {
            "id": RECORDING_ID,
            "title": "I'm Not in Love",
            "artist-credit": artist_credit,
            "releases": [],
            "relations": [{"work": {"id": WORK_ID}}],
        }
        work = {
            "id": WORK_ID,
            "relations": [
                {
                    "recording": {
                        "id": OTHER_RECORDING_ID,
                        "title": "I'm Not in Love",
                        "artist-credit": [
                            {
                                "artist": {
                                    "id": OTHER_ARTIST_ID,
                                    "name": "Other Artist",
                                }
                            }
                        ],
                    }
                },
                {
                    "recording": {
                        "id": WORK_RECORDING_ID,
                        "title": "I'm Not in Love",
                        "artist-credit": artist_credit,
                    }
                },
            ],
        }
        matching_recording = {
            "id": WORK_RECORDING_ID,
            "title": "I'm Not in Love",
            "artist-credit": artist_credit,
            "releases": [
                {
                    "id": RELEASE_ID,
                    "title": "The Original Soundtrack",
                    "status": "Official",
                    "date": "1975",
                    "country": "US",
                    "artist-credit": artist_credit,
                    "release-group": {
                        "id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
                        "primary-type": "Album",
                        "secondary-types": [],
                    },
                }
            ],
        }
        http = SimpleNamespace(
            last_mb_request=None,
            get=Mock(
                side_effect=[
                    FakeResponse(200, tagged_recording),
                    FakeResponse(200, work),
                    FakeResponse(200, matching_recording),
                ]
            ),
        )
        core = SimpleNamespace(
            MB_BASE="https://musicbrainz.invalid/ws/2",
            mb_headers=lambda *_args: (
                {"Authorization": "Bearer secret"},
                "OAuthBearer",
            ),
        )
        track = SimpleNamespace(
            recording_mbid=RECORDING_ID,
            artist_mbid=ARTIST_ID,
        )
        with (
            patch.object(policy, "_cached_releases", return_value=()),
            patch.object(policy, "_cache_releases"),
        ):
            result = policy.resolve_release_candidates(
                core,
                http,
                Path("config.toml"),
                {},
                track,
                policy.MusicBrainzOptions(1, 0.001, 7.0),
            )

        self.assertEqual(result.source, "musicbrainz-work")
        self.assertEqual(result.candidates[0].recording_mbid, WORK_RECORDING_ID)
        urls = [call.args[0] for call in http.get.call_args_list]
        self.assertEqual(len(urls), 3)
        self.assertIn(f"/work/{WORK_ID}", urls[1])
        self.assertIn(f"/recording/{WORK_RECORDING_ID}", urls[2])
        self.assertTrue(all(OTHER_RECORDING_ID not in url for url in urls))

    def test_oauth_setup_failure_is_reported_without_http(self) -> None:
        http = SimpleNamespace(
            last_mb_request=None,
            get=Mock(side_effect=AssertionError("HTTP must not run")),
        )
        core = SimpleNamespace(
            MB_BASE="https://musicbrainz.invalid/ws/2",
            mb_headers=Mock(side_effect=ValueError("private detail")),
        )
        track = SimpleNamespace(
            recording_mbid=RECORDING_ID,
            artist_mbid=ARTIST_ID,
        )
        with patch.object(policy, "_cached_releases", return_value=()):
            result = policy.resolve_release_candidates(
                core,
                http,
                Path("config.toml"),
                {},
                track,
                policy.MusicBrainzOptions(4, 1.05, 7.0),
            )
        self.assertEqual(result.candidates, ())
        self.assertEqual(result.source, "musicbrainz")
        self.assertIn("authentication/refresh failed", result.error)
        self.assertNotIn("private detail", result.error)
        http.get.assert_not_called()

    def test_positive_recording_release_cache_avoids_http(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            connection = sqlite3.connect(root / "splined.db")
            connection.executescript(
                "CREATE TABLE recording_release_lookups ("
                "recording_mbid TEXT PRIMARY KEY, artist_mbids_key TEXT, "
                "fetched_at TEXT, splined_version TEXT);"
                "CREATE TABLE recording_release_candidates ("
                "recording_mbid TEXT, release_mbid TEXT, "
                "release_group_mbid TEXT, release_class TEXT, "
                "class_rank INTEGER, candidate_rank INTEGER, "
                "release_title TEXT, release_artist TEXT, "
                "artist_mbids_key TEXT, release_date TEXT, "
                "PRIMARY KEY(recording_mbid, release_mbid));"
            )
            connection.close()
            core = SimpleNamespace(
                runtime_cache_dir=lambda *_args: root,
                display_version=lambda: "test",
            )
            candidate = policy.ReleaseCandidate(
                RECORDING_ID,
                "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "99999999-9999-4999-8999-999999999999",
                "album",
                0,
                0,
                "Original",
                "Artist",
                ARTIST_ID,
                "1960",
            )
            policy._cache_releases(
                core,
                root / "config.toml",
                {},
                (candidate,),
            )
            http = SimpleNamespace(
                get=Mock(side_effect=AssertionError("HTTP must not run"))
            )
            result = policy.resolve_release_candidates(
                core,
                http,
                root / "config.toml",
                {},
                SimpleNamespace(
                    recording_mbid=RECORDING_ID,
                    artist_mbid=ARTIST_ID,
                ),
                policy.MusicBrainzOptions(4, 1.05, 7.0),
            )
            self.assertEqual(result.source, "sql-cache")
            self.assertEqual(result.candidates, (candidate,))
            http.get.assert_not_called()

    def test_force_refresh_bypasses_positive_release_cache(self) -> None:
        cached = policy.ReleaseCandidate(
            RECORDING_ID,
            RELEASE_ID,
            "",
            "album",
            0,
            0,
            "Cached",
            "Percy Faith",
            ARTIST_ID,
            "1960",
        )
        payload = {
            "id": RECORDING_ID,
            "title": "Theme From A Summer Place",
            "artist-credit": [
                {"artist": {"id": ARTIST_ID, "name": "Percy Faith"}}
            ],
            "releases": [
                {
                    "id": RELEASE_ID,
                    "title": "A Summer Place",
                    "status": "Official",
                    "date": "1960",
                    "artist-credit": [
                        {"artist": {"id": ARTIST_ID, "name": "Percy Faith"}}
                    ],
                    "release-group": {
                        "id": "99999999-9999-4999-8999-999999999999",
                        "primary-type": "Album",
                        "secondary-types": [],
                    },
                }
            ],
        }
        http = SimpleNamespace(
            last_mb_request=None,
            get=Mock(return_value=FakeResponse(200, payload)),
        )
        core = SimpleNamespace(
            MB_BASE="https://musicbrainz.invalid/ws/2",
            mb_headers=lambda *_args: ({}, "OAuthBearer"),
        )
        with (
            patch.object(policy, "_cached_releases", return_value=(cached,)),
            patch.object(policy, "_cache_releases"),
        ):
            result = policy.resolve_release_candidates(
                core,
                http,
                Path("config.toml"),
                {},
                SimpleNamespace(
                    recording_mbid=RECORDING_ID,
                    artist_mbid=ARTIST_ID,
                ),
                policy.MusicBrainzOptions(1, 1.05, 7.0),
                force_refresh=True,
            )
        self.assertEqual(result.source, "musicbrainz")
        self.assertEqual(result.candidates[0].release_title, "A Summer Place")
        http.get.assert_called_once()

    def test_exact_single_release_override_validates_recording_and_artist(self) -> None:
        payload = {
            "id": RELEASE_ID,
            "title": "Go, Jimmy, Go",
            "status": "Official",
            "date": "1960",
            "artist-credit": [
                {"artist": {"id": ARTIST_ID, "name": "Percy Faith"}}
            ],
            "release-group": {
                "id": "99999999-9999-4999-8999-999999999999",
                "primary-type": "Single",
                "secondary-types": [],
            },
            "media": [
                {
                    "tracks": [
                        {
                            "recording": {
                                "id": RECORDING_ID,
                                "title": "Theme From A Summer Place",
                                "artist-credit": [
                                    {
                                        "artist": {
                                            "id": ARTIST_ID,
                                            "name": "Percy Faith",
                                        }
                                    }
                                ],
                            }
                        }
                    ]
                }
            ],
        }
        http = SimpleNamespace(
            last_mb_request=None,
            get=Mock(return_value=FakeResponse(200, payload)),
        )
        core = SimpleNamespace(
            MB_BASE="https://musicbrainz.invalid/ws/2",
            mb_headers=lambda *_args: ({}, "OAuthBearer"),
        )
        result = policy.resolve_release_by_id(
            core,
            http,
            Path("config.toml"),
            {},
            SimpleNamespace(
                recording_mbid=RECORDING_ID,
                artist_mbid=ARTIST_ID,
            ),
            RELEASE_ID,
            policy.MusicBrainzOptions(1, 1.05, 7.0),
        )
        self.assertEqual(result.source, "musicbrainz-manual-release")
        self.assertEqual(result.candidates[0].release_mbid, RELEASE_ID)
        self.assertEqual(result.candidates[0].release_class, "single")
        self.assertEqual(result.recording_artist, "Percy Faith")
        self.assertIn(f"/release/{RELEASE_ID}", http.get.call_args.args[0])

    def test_exact_release_override_rejects_non_official_release(self) -> None:
        payload = {
            "id": RELEASE_ID,
            "title": "Unofficial release",
            "status": "Bootleg",
            "release-group": {
                "id": "99999999-9999-4999-8999-999999999999",
                "primary-type": "Album",
                "secondary-types": [],
            },
        }
        http = SimpleNamespace(
            last_mb_request=None,
            get=Mock(return_value=FakeResponse(200, payload)),
        )
        core = SimpleNamespace(
            MB_BASE="https://musicbrainz.invalid/ws/2",
            mb_headers=lambda *_args: ({}, "OAuthBearer"),
        )
        result = policy.resolve_release_by_id(
            core,
            http,
            Path("config.toml"),
            {},
            SimpleNamespace(
                recording_mbid=RECORDING_ID,
                artist_mbid=ARTIST_ID,
            ),
            RELEASE_ID,
            policy.MusicBrainzOptions(1, 1.05, 7.0),
        )
        self.assertEqual(result.candidates, ())
        self.assertEqual(result.source, "musicbrainz")
        self.assertEqual(result.error, "Release is not Official")

    def test_embedded_artwork_is_capped_by_configured_ladder(self) -> None:
        captured: dict = {}

        def prepare(_candidate, cfg, target, **kwargs):
            captured.update(cfg=cfg, target=target, kwargs=kwargs)
            return b"image", {"width": 3600, "height": 3600}

        core = SimpleNamespace(
            section=lambda cfg, name: cfg[name],
            formats=lambda _cfg: ["jpeg"],
            prepare_final=prepare,
            SplinedError=ValueError,
        )
        cfg = {
            "range": {"ideal": 1800, "ladder": 3600},
            "output": {
                "upscale_below_ideal": True,
                "evaluate_final_image": False,
            },
        }
        candidate = SimpleNamespace(format="jpeg")
        policy.prepare_embedded_artwork(core, candidate, cfg)
        self.assertEqual(captured["cfg"]["range"]["ideal"], 3600)
        self.assertFalse(captured["cfg"]["output"]["upscale_below_ideal"])
        self.assertTrue(captured["cfg"]["output"]["evaluate_final_image"])
        self.assertEqual(cfg["range"]["ideal"], 1800)

    def test_manual_local_lookup_is_lazy_artist_scoped_and_cached(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "splined.db"
            album_path = root / "Artist" / "Album"
            other_path = root / "Other" / "Album"
            album_path.mkdir(parents=True)
            other_path.mkdir(parents=True)
            track_path = album_path / "01.flac"
            other_track = other_path / "01.flac"
            track_path.write_bytes(b"track")
            other_track.write_bytes(b"other")
            cover_path = album_path / "cover.jpg"
            other_cover = other_path / "cover.jpg"
            cover_path.write_bytes(b"cover")
            other_cover.write_bytes(b"cover")

            connection = sqlite3.connect(database)
            connection.executescript(
                "CREATE TABLE artists (artist_key TEXT PRIMARY KEY, "
                "artist_name TEXT, musicbrainz_artistid TEXT);"
                "CREATE TABLE albums (album_key TEXT PRIMARY KEY, "
                "artist_key TEXT, album_name TEXT, musicbrainz_albumid TEXT, "
                "musicbrainz_releasegroupid TEXT, release_year TEXT, "
                "compilation INTEGER, path TEXT, cover_path TEXT, "
                "cover_format TEXT, cover_width INTEGER, cover_height INTEGER, "
                "cover_found INTEGER);"
                "CREATE TABLE tracks (track_key TEXT PRIMARY KEY, album_key TEXT, "
                "path TEXT, title TEXT, artist_name TEXT, "
                "musicbrainz_recordingid TEXT, musicbrainz_artistid TEXT, "
                "file_size INTEGER, file_mtime_ns INTEGER, updated_at TEXT, "
                "splined_version TEXT);"
            )
            connection.executemany(
                "INSERT INTO artists VALUES(?, ?, ?)",
                [
                    ("artist", "Artist", ARTIST_ID),
                    ("other", "Other", OTHER_ARTIST_ID),
                ],
            )
            connection.executemany(
                "INSERT INTO albums VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    ("album", "artist", "Original", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "", "1960", 0, str(album_path), str(cover_path), "JPEG", 1000, 1000, 1),
                    ("other-album", "other", "Other", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "", "1961", 0, str(other_path), str(other_cover), "JPEG", 1000, 1000, 1),
                ],
            )
            connection.commit()
            connection.close()

            core = SimpleNamespace(
                runtime_cache_dir=lambda *_args: root,
                AUDIO_EXTENSIONS={".flac"},
                display_version=lambda: "test",
            )
            source_track = SimpleNamespace(
                recording_mbid=RECORDING_ID,
                artist_mbid=ARTIST_ID,
                title="Song",
            )
            stat = track_path.stat()
            indexed_rows = [
                {
                    "track_key": str(track_path),
                    "album_key": "album",
                    "path": str(track_path),
                    "title": "Song",
                    "artist_name": "Artist",
                    "musicbrainz_recordingid": RECORDING_ID,
                    "musicbrainz_artistid": ARTIST_ID,
                    "file_size": stat.st_size,
                    "file_mtime_ns": stat.st_mtime_ns,
                    "updated_at": "now",
                }
            ]
            with patch.object(
                policy,
                "inspect_album_tracks",
                return_value=(indexed_rows, 1, 0),
            ) as inspect:
                first = policy.local_artwork_rows(
                    core,
                    root / "config.toml",
                    {},
                    source_track,
                    current_album_path=root / "Compilation",
                )
            self.assertEqual(len(first), 1)
            self.assertEqual(first[0]["album_name"], "Original")
            self.assertEqual(inspect.call_count, 1)
            self.assertEqual(inspect.call_args.args[0].audio_files, [track_path])

            with patch.object(
                policy,
                "inspect_album_tracks",
                side_effect=AssertionError("SQL cache should satisfy lookup"),
            ):
                second = policy.local_artwork_rows(
                    core,
                    root / "config.toml",
                    {},
                    source_track,
                    current_album_path=root / "Compilation",
                )
            self.assertEqual(len(second), 1)
            self.assertTrue(second[0]["recording_match"])

            with patch.object(
                policy,
                "inspect_album_tracks",
                side_effect=AssertionError("safe title lookup should use the SQL cache"),
            ):
                title_match = policy.local_artwork_rows(
                    core,
                    root / "config.toml",
                    {},
                    SimpleNamespace(
                        recording_mbid=OTHER_RECORDING_ID,
                        artist_mbid=ARTIST_ID,
                        title="Song",
                    ),
                    current_album_path=root / "Compilation",
                )
            self.assertEqual(len(title_match), 1)
            self.assertFalse(title_match[0]["recording_match"])
            self.assertEqual(title_match[0]["album_name"], "Original")

            blocked_variant = policy.local_artwork_rows(
                core,
                root / "config.toml",
                {},
                SimpleNamespace(
                    recording_mbid=OTHER_RECORDING_ID,
                    artist_mbid=ARTIST_ID,
                    title="Song (Live)",
                ),
                current_album_path=root / "Compilation",
            )
            self.assertEqual(blocked_variant, [])

    def test_manual_local_cache_accepts_multi_artist_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "splined.db"
            album_path = root / "Artist" / "Album"
            album_path.mkdir(parents=True)
            track_path = album_path / "01.flac"
            cover_path = album_path / "cover.jpg"
            track_path.write_bytes(b"track")
            cover_path.write_bytes(b"cover")
            stat = track_path.stat()
            artist_key = policy._artist_key({ARTIST_ID, OTHER_ARTIST_ID})

            connection = sqlite3.connect(database)
            connection.executescript(
                "CREATE TABLE artists (artist_key TEXT PRIMARY KEY, "
                "artist_name TEXT, musicbrainz_artistid TEXT);"
                "CREATE TABLE albums (album_key TEXT PRIMARY KEY, "
                "artist_key TEXT, album_name TEXT, musicbrainz_albumid TEXT, "
                "musicbrainz_releasegroupid TEXT, release_year TEXT, "
                "compilation INTEGER, path TEXT, cover_path TEXT, "
                "cover_format TEXT, cover_width INTEGER, cover_height INTEGER, "
                "cover_found INTEGER);"
                "CREATE TABLE tracks (track_key TEXT PRIMARY KEY, album_key TEXT, "
                "path TEXT, title TEXT, artist_name TEXT, "
                "musicbrainz_recordingid TEXT, musicbrainz_artistid TEXT, "
                "file_size INTEGER, file_mtime_ns INTEGER, updated_at TEXT, "
                "splined_version TEXT);"
            )
            connection.execute(
                "INSERT INTO artists VALUES(?, ?, ?)",
                ("artist", "Artist", ARTIST_ID),
            )
            connection.execute(
                "INSERT INTO albums VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "album", "artist", "Original",
                    "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "", "1960", 0,
                    str(album_path), str(cover_path), "JPEG", 1000, 1000, 1,
                ),
            )
            connection.execute(
                "INSERT INTO tracks VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(track_path), "album", str(track_path), "Duet", "Artists",
                    RECORDING_ID, artist_key, stat.st_size, stat.st_mtime_ns,
                    "now", "test",
                ),
            )
            connection.commit()
            connection.close()

            core = SimpleNamespace(
                runtime_cache_dir=lambda *_args: root,
                AUDIO_EXTENSIONS={".flac"},
                display_version=lambda: "test",
            )
            rows = policy.local_artwork_rows(
                core,
                root / "config.toml",
                {},
                SimpleNamespace(
                    recording_mbid=RECORDING_ID,
                    artist_mbid=f"{ARTIST_ID}; {OTHER_ARTIST_ID}",
                ),
                current_album_path=root / "Compilation",
            )
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["album_name"], "Original")

    def test_install_does_not_wrap_normal_track_reader(self) -> None:
        reader = lambda _album: ["normal"]
        core = SimpleNamespace(read_album_tracks=reader)
        policy.install(core)
        self.assertIs(core.read_album_tracks, reader)
        self.assertTrue(callable(core.compilation_local_artwork_rows))
        self.assertTrue(callable(core.compilation_resolve_releases))
        self.assertTrue(callable(core.compilation_resolve_release_id))
        self.assertTrue(callable(core.compilation_record_progress))


if __name__ == "__main__":
    unittest.main()
