"""Focused regressions for the reported WebGUI processing defects."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from io import BytesIO
import json
import os
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from threading import Event, Lock
from unittest.mock import patch
import unittest

from webgui.services import Services, _web_image_signing_key
from webgui.catalog import Catalog, provider_artist_genres
from webgui.imaging import apply_enhancement_defaults, framed
from PIL import Image


class _SqliteDatabase:
    def __init__(self, path: Path):
        self.path = path

    def connect(self):
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection


class ReportedDefectTests(unittest.TestCase):
    def test_release_recovery_matches_complete_lead_and_spelling_variants(self):
        from webgui.comp_report_policy import artist_names_compatible, comp_report_policy, pin_comp_report_policy

        release = "11111111-1111-4111-8111-111111111111"
        with TemporaryDirectory() as directory:
            files = [Path(directory) / name for name in ("1.mp3", "2.mp3")]
            for path in files:
                path.touch()
            row = dict(musicbrainz_albumid="", track_count=2, path=directory,
                       album_name="Test Album")

            def verify(owner, credit, **second):
                tags = dict(album_mbid=release, album="Test Album", track_artist=owner,
                            album_artist=credit, album_artist_credits=credit)
                with patch("webgui.catalog.read_album_tags", side_effect=[tags, {**tags, **second}]):
                    return Catalog.album_release_id(dict(row, artist_name=owner), files)

            lead, group = "Lead Artist", "Group"
            combined = f"{lead} and The {group}"
            for owner, credit in (
                (f"{lead} & The {group}", combined),
                (f"The {group}", group),
                (combined, lead),
                (combined, f"{lead}\x1fHis {group}"),
                (f"{lead} with the {group}", lead),
                (lead, f"{lead} with the {group}"),
            ):
                with self.subTest(owner=owner, credit=credit):
                    self.assertEqual(verify(owner, credit), release)
                    self.assertEqual(verify(owner, credit, album="Other Album"), "")
                    self.assertEqual(verify(owner, credit, album_mbid=""), "")
                    self.assertEqual(verify(owner, credit, album_mbid="invalid"), "")
                    self.assertEqual(verify(owner, credit, album_mbid="2" + release[1:]), "")

            self.assertEqual(verify(group, f"The {group}", album_artist_credits=group), release)
            for credit in (lead[:4], lead[:-1], group, f"{lead} and Another Group", "Unrelated",
                           f"The{lead}", f"{group}\x1f{lead}"):
                self.assertEqual(verify(combined, credit), "", credit)
            self.assertEqual(verify(lead, combined, album_artist_credits=f"{lead} and Another Group"), "")
            self.assertEqual(verify(group, lead), "")
            self.assertEqual(verify(lead, group), "")
            self.assertEqual(verify("A & B", "AB"), "")
            self.assertEqual(verify(f"{lead} with {group}", f"{lead} with Other Group"), "")

            # Change only this test's pinned policy, leaving the active rules intact.
            policy = json.loads(json.dumps(comp_report_policy()))
            rules = policy["artist_identity"]["normalization"]
            rules["remove_leading_articles"] = ["les"]
            rules["word_equivalents"] = {"&": "et"}
            with pin_comp_report_policy(policy):
                for owner, credit in ((f"Les {group}", group), ("A & B", "A et B"),
                                      (f"The {group}", group), ("A & B", "A and B")):
                    self.assertEqual(bool(verify(owner, credit)), artist_names_compatible(owner, credit))
                self.assertEqual(verify(f"{lead} et {group}", lead), release)
                self.assertEqual(verify(combined, lead), "")

    def test_release_verification_accepts_ordered_native_album_artist_credits(self):
        from mutagen.id3 import ID3, TALB, TPE2, TXXX

        names = ["Bing Crosby", "Frank Sinatra", "Nat King Cole"]
        release = "f4baf0d8-6608-449f-af4f-6eb22e6319ac"
        with TemporaryDirectory() as directory:
            album = Path(directory)
            files = [album / "01.mp3", album / "02.mp3"]
            def write(path, artists, release_id=release):
                if not path.exists():
                    path.write_bytes((b"\xff\xfb\x90\x64" + bytes(413)) * 5)
                tags = ID3()
                tags.add(TALB(encoding=3, text=["It's Christmas Time"]))
                tags.add(TPE2(encoding=3, text=artists))
                tags.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=[release_id]))
                tags.save(path, v2_version=4)

            for path in files:
                write(path, names)
            row = {
                "musicbrainz_albumid": "",
                "track_count": len(files),
                "path": str(album),
                "album_name": "It's Christmas Time",
                "artist_name": "Bing Crosby, Frank Sinatra & Nat King Cole",
            }
            self.assertEqual(Catalog.album_release_id(row, files), release)
            self.assertEqual(Catalog.album_release_id(row, files[:1]), "")
            write(files[1], ["Frank Sinatra", "Bing Crosby", "Nat King Cole"])
            self.assertEqual(Catalog.album_release_id(row, files), "")
            write(files[1], names, "00000000-0000-4000-8000-000000000001")
            self.assertEqual(Catalog.album_release_id(row, files), "")

    def test_miscellaneous_curated_uses_the_fallback_comp_catalog(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            various = root / "Various Artists"
            album_folder = various / "Apple Compilation"
            album_folder.mkdir(parents=True)
            other_folder = various / "Other"
            other_folder.mkdir()
            (other_folder / "02.mp3").touch()
            (album_folder / "01.mp3").touch()
            (root / "outside.mp3").touch()
            database = root / "fixture.sqlite"
            with closing(sqlite3.connect(database)) as db, db:
                db.executescript("""
                    CREATE TABLE artists (artist_key TEXT, artist_name TEXT);
                    CREATE TABLE albums (album_key TEXT, artist_key TEXT, path TEXT,
                        album_name TEXT, status TEXT, track_count INTEGER, compilation INTEGER,
                        musicbrainz_albumid TEXT, release_year TEXT, webp_found INTEGER, cover_path TEXT);
                    CREATE TABLE tracks (album_key TEXT, track_key TEXT, path TEXT,
                        title TEXT, artist_name TEXT);
                    INSERT INTO artists VALUES ('owner', 'Various Artists');
                """)
                db.executemany("INSERT INTO albums VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
                    ("apple", "owner", str(album_folder), "Apple Compilation", "unprocessed", 1, 1, "", "2024", 0, ""),
                    ("other", "owner", str(various / "Other"), "Other", "unprocessed", 1, 0, "", "", 0, ""),
                ])
                db.executemany("INSERT INTO tracks VALUES (?,?,?,?,?)", [
                    ("apple", "first", str(album_folder / "01.mp3"), "First track", "First artist"),
                    ("apple", "outside", str(root / "outside.mp3"), "Outside the Album", "Outside"),
                    ("other", "next", str(other_folder / "02.mp3"), "Second track", "Second artist"),
                    ("other", "outside-other", str(root / "outside.mp3"), "Outside the Album", "Outside"),
                ])
            catalog = Catalog(root, database, root, root, various_artist_path=various)
            catalog.category_overrides.update({"apple": "misc-curated", "other": "misc-undefined"})
            with (
                patch.object(catalog, "_album_write_coordination", return_value={}),
                patch.object(catalog, "album_artist_art_status", return_value=[]),
                patch.object(catalog, "album_cover_path", return_value=None),
                patch("webgui.catalog.embedded_album_artwork_summary", return_value=None),
            ):
                self.assertEqual([album["id"] for album in catalog.albums("", "va-ost")], ["other"])
                fallback = catalog.albums("", "fallback")
                self.assertEqual([album["id"] for album in fallback], ["apple"])
                self.assertEqual(fallback[0]["library_group"], "misc-curated")
                self.assertTrue(catalog.album("apple")["fallback"])
                other = catalog.album("other")
                self.assertFalse(other["fallback"])
                self.assertNotIn("overview_tracks", other)
                self.assertEqual([track["file"] for track in catalog.fallback_tracks("apple")], ["01.mp3"])
                with self.assertRaisesRegex(ValueError, "Fallback compilation category"):
                    catalog.fallback_tracks("other")

    def test_artist_genres_include_nested_opensubsonic_album_genres(self):
        self.assertEqual(
            provider_artist_genres(
                {
                    "genre": "Film Score",
                    "genres": [{"name": "World"}],
                    "album": [
                        {"genre": "Soundtrack"},
                        {"genres": [{"name": "Indian Classical"}, "World"]},
                    ],
                }
            ),
            ["Film Score", "Indian Classical", "Soundtrack", "World"],
        )

    def test_signed_library_image_survives_webgui_restart(self):
        with TemporaryDirectory() as directory, patch.dict(
            os.environ, {"SPLINED_WEB_TOKEN": "restart-stable-fixture-token"}
        ):
            root = Path(directory)
            source = root / "artist.png"
            Image.new("RGB", (32, 32), "green").save(source)
            first = Catalog(
                root, root / "catalog.sqlite", root, root,
                image_key=_web_image_signing_key(),
            )
            handle = first.image(source)
            restarted = Catalog(
                root, root / "catalog.sqlite", root, root,
                image_key=_web_image_signing_key(),
            )

            self.assertEqual(restarted.image_source(handle), source)

    def test_artist_metadata_coalesces_concurrent_refreshes(self):
        catalog = Catalog.__new__(Catalog)
        catalog.lock = Lock()
        catalog.metadata_cache = {}
        catalog.metadata_locks = {}
        catalog.appearance_cache = {}
        catalog.artist = lambda artist_id, **_options: {"id": artist_id, "name": "Selected"}
        catalog.artist_comp_albums = lambda _artist_id: []
        started = Event()
        release = Event()
        calls = []

        def load(artist_id, *, prefer_provider=False, selected_artist):
            calls.append(artist_id)
            started.set()
            self.assertTrue(release.wait(2))
            cached = {"source": "fixture"}
            with catalog.lock:
                catalog.metadata_cache[artist_id] = cached
            return {
                **cached,
                "artist": selected_artist,
                "comp_albums": [],
            }

        catalog._load_artist_metadata = load
        with ThreadPoolExecutor(max_workers=2) as readers:
            first = readers.submit(catalog.artist_metadata, "selected")
            self.assertTrue(started.wait(2))
            second = readers.submit(catalog.artist_metadata, "selected")
            release.set()
            results = [first.result(2), second.result(2)]

        self.assertEqual(calls, ["selected"])
        self.assertEqual([result["source"] for result in results], ["fixture", "fixture"])

    def test_container_context_includes_settings_contract(self):
        repository = Path(__file__).parents[4]
        dockerignore = (repository / ".dockerignore").read_text(encoding="utf-8")
        dockerfile = (repository / "build" / "WEBGui" / "Dockerfile").read_text(encoding="utf-8")

        self.assertIn(
            "COPY schema/media.sql schema/settings-ui.json schema/media-classification-settings.json schema/media-state-classification.json schema/comp-report-policy.json schema/lifecycle-policy.json /app/schema/",
            dockerfile,
        )
        self.assertIn("!schema/settings-ui.json", dockerignore.splitlines())
        self.assertIn("!schema/media-classification-settings.json", dockerignore.splitlines())
        self.assertIn("!schema/media-state-classification.json", dockerignore.splitlines())
        self.assertIn("!schema/comp-report-policy.json", dockerignore.splitlines())
        self.assertIn("!schema/lifecycle-policy.json", dockerignore.splitlines())

    def test_artist_metadata_projects_only_genuine_provider_similarity_with_local_image(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            credentials = root / "credentials"
            credentials.mkdir()
            (credentials / "navidrome.json").write_text(
                '{"server_url":"https://navidrome.invalid","auth_method":"api_key","api_key":"secret"}',
                encoding="utf-8",
            )
            database = root / "catalog.sqlite"
            with closing(sqlite3.connect(database)) as db:
                db.execute(
                    "CREATE TABLE artists (artist_key TEXT,artist_name TEXT,musicbrainz_artistid TEXT,primary_path TEXT)"
                )
                db.executemany(
                    "INSERT INTO artists VALUES (?,?,?,?)",
                    [("selected", "Selected Artist", "", str(root)), ("similar", "Real Similar", "", str(root))],
                )
                db.commit()
            portrait = root / "similar.png"
            Image.new("RGB", (16, 16), "green").save(portrait)

            class Response:
                status_code = 200

                def __init__(self, payload):
                    self.payload = payload

                def json(self):
                    return {"subsonic-response": {"status": "ok", **self.payload}}

            requests_seen = []

            def response(url, **_kwargs):
                requests_seen.append(url)
                if "search3" in url:
                    return Response({"searchResult3": {"artist": [{"id": "remote-selected", "name": "Selected Artist"}]}})
                if "getArtistInfo2" in url:
                    return Response({"artistInfo2": {"biography": "Provider biography", "similarArtist": [
                        {"id": "remote-similar", "name": "Real Similar"},
                        {"id": "remote-only", "name": "Remote Only", "coverArt": "cover-1"},
                    ]}})
                if "getArtist.view" in url:
                    return Response({"artist": {"genre": "Alternative", "genres": [{"name": "Rock"}]}})
                return Response({"topSongs": {"song": []}})

            catalog = Catalog.__new__(Catalog)
            catalog.credentials = credentials
            catalog.metadata_cache = {}
            catalog.appearance_cache = {}
            catalog.lock = Lock()
            catalog.artist = lambda _artist_id, **_options: {"id": "selected", "name": "Selected Artist", "mbid": "", "top_tracks": []}
            catalog.artist_comp_albums = lambda _artist_id: []
            catalog.refresh_artist_appearances = lambda _artist_id: {}
            catalog._stored_artist_profile = lambda _artist_id: None
            catalog.connect = lambda: sqlite3.connect(database)
            original_connect = catalog.connect

            def connect():
                value = original_connect()
                value.row_factory = sqlite3.Row
                return value

            catalog.connect = connect
            catalog.artist_thumbnail_path = lambda row: portrait if row["artist_key"] == "similar" else None
            catalog.image = lambda path: "/api/image/similar" if path else None

            with patch("webgui.catalog.requests.get", side_effect=response):
                result = catalog.artist_metadata("selected")

            self.assertEqual(result["source"], "Navidrome")
            self.assertEqual(
                result["similar"],
                [
                    {"name": "Real Similar", "local_id": "similar", "image": "/api/image/similar", "provider_id": "remote-similar"},
                    {
                        "name": "Remote Only",
                        "local_id": "",
                        "image": "/api/artist/similar-thumbnail?provider_id=remote-only&name=Remote%20Only&cover_art=cover-1",
                        "provider_id": "remote-only",
                    },
                ],
            )
            self.assertEqual(
                [url.rsplit("/", 1)[-1] for url in requests_seen],
                ["search3.view", "getArtistInfo2.view", "getArtist.view"],
                "Artist Overview must not wait for top-song or Similar Artist image requests",
            )
            self.assertEqual(result["artist"]["genres"], ["Alternative", "Rock"])

    def test_artist_biography_does_not_wait_for_library_appearance_traversal(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            credentials = root / "credentials"
            credentials.mkdir()
            (credentials / "navidrome.json").write_text(
                '{"server_url":"https://navidrome.invalid","auth_method":"api_key","api_key":"secret"}',
                encoding="utf-8",
            )
            database = root / "catalog.sqlite"
            with closing(sqlite3.connect(database)) as db:
                db.execute(
                    "CREATE TABLE artists (artist_key TEXT,artist_name TEXT,musicbrainz_artistid TEXT,primary_path TEXT)"
                )
                db.execute("INSERT INTO artists VALUES (?,?,?,?)", ("selected", "Selected Artist", "", str(root)))
                db.commit()

            class Response:
                status_code = 200

                def __init__(self, payload):
                    self.payload = payload

                def json(self):
                    return {"subsonic-response": {"status": "ok", **self.payload}}

            def response(url, **_kwargs):
                if "search3" in url:
                    return Response({"searchResult3": {"artist": [{"id": "remote-selected", "name": "Selected Artist"}]}})
                if "getArtistInfo2" in url:
                    return Response({"artistInfo2": {"biography": "Provider biography", "similarArtist": []}})
                if "getArtist.view" in url:
                    return Response({"artist": {}})
                raise AssertionError(url)

            catalog = Catalog.__new__(Catalog)
            catalog.credentials = credentials
            catalog.metadata_cache = {}
            catalog.appearance_cache = {}
            catalog.lock = Lock()
            catalog.artist = lambda _artist_id, **_options: {"id": "selected", "name": "Selected Artist", "mbid": "", "top_tracks": [], "genres": []}
            catalog.artist_comp_albums = lambda _artist_id: []
            catalog.refresh_artist_appearances = lambda _artist_id: self.fail(
                "biography loading must not launch the song appearance traversal"
            )
            catalog._stored_artist_profile = lambda _artist_id: None
            catalog._save_artist_profile = lambda *_args: None
            catalog.connect = lambda: sqlite3.connect(database)
            original_connect = catalog.connect

            def connect():
                value = original_connect()
                value.row_factory = sqlite3.Row
                return value

            catalog.connect = connect
            catalog.artist_thumbnail_path = lambda _row: None
            catalog.image = lambda _path: None

            with patch("webgui.catalog.requests.get", side_effect=response):
                result = catalog.artist_metadata("selected")

            self.assertEqual(result["biography"], "Provider biography")
            self.assertEqual(result["artist"]["genres"], [])
            self.assertNotIn("comp_albums", result)

    def test_neutral_banner_fit_preserves_the_complete_source(self):
        source = Image.new("RGBA", (600, 600), "red")
        source.paste(Image.new("RGBA", (300, 600), "blue"), (300, 0))

        banner = framed(source, "banner")

        self.assertEqual(banner.size, (600, 257))
        self.assertEqual(banner.getpixel((0, 128))[3], 0)
        self.assertEqual(banner.getpixel((171, 128))[3], 0)
        self.assertEqual(banner.getpixel((172, 128))[:3], (255, 0, 0))
        self.assertEqual(banner.getpixel((428, 128))[:3], (0, 0, 255))
        self.assertEqual(banner.getpixel((599, 128))[3], 0)

    def test_upscale_preview_enhances_banner_before_fitting_once(self):
        source = Image.new("RGBA", (1920, 1080), "red")
        source.paste("blue", (960, 0, 1920, 1080))
        encoded_source = BytesIO()
        source.save(encoded_source, format="PNG")
        output = {"upscale_below_ideal": True, "upscale_max_percent": 200}
        service = SimpleNamespace(
            runtime=SimpleNamespace(cfg={"output": output, "range": {"ideal": 1800}}),
            catalog=SimpleNamespace(image_source=lambda _: encoded_source.getvalue()),
        )

        preview = Services.preview(service, {"kind": "banner", "upscale": True}, publish=False)

        self.assertEqual((preview["source_width"], preview["source_height"]), (1920, 1080))
        self.assertEqual((preview["width"], preview["height"]), (3840, 1646))
        self.assertTrue(preview["upscaled"])
        self.assertFalse(preview["upscale_limited"])
        self.assertAlmostEqual(preview["upscale_percent"], 100 * 1646 / 1080)
        self.assertIn("3840 × 1646", preview["reason"])
        expected = Image.new("RGBA", (3840, 1646))
        enhanced = apply_enhancement_defaults(source, output)
        expected.paste(enhanced.resize((2926, 1646), Image.Resampling.LANCZOS), (457, 0))
        with Image.open(BytesIO(preview["_body"])) as rendered:
            self.assertEqual(rendered.getbbox(), (457, 0, 3383, 1646))
            self.assertEqual(rendered.tobytes(), expected.tobytes())

        service.catalog.image_source = lambda _: preview["_body"]
        prepared = Services.preview(service, {"kind": "banner"}, publish=False)
        with Image.open(BytesIO(prepared["_body"])) as rendered:
            self.assertEqual(rendered.tobytes(), expected.tobytes())

    def test_upscale_preview_keeps_banner_fit_when_native_pixels_limit_output(self):
        image = Image.new("RGBA", (1400, 600), "red")
        image.paste("blue", (700, 0, 1400, 600))
        source = BytesIO()
        image.save(source, format="PNG")
        output = {"upscale_below_ideal": True, "upscale_max_percent": 200}
        service = SimpleNamespace(
            runtime=SimpleNamespace(cfg={"output": output, "range": {"ideal": 1800}}),
            catalog=SimpleNamespace(image_source=lambda _: source.getvalue()),
        )
        preview = Services.preview(service, {
            "kind": "banner", "upscale": True, "fit": {"zoom": 8, "x": 20, "y": -25},
            "package_adjustments": {"Brightness": -12},
        }, publish=False)
        self.assertEqual((preview["width"], preview["height"]), (2800, 1200))
        self.assertEqual(preview["upscale_percent"], 200)
        self.assertTrue(preview["upscale_limited"])
        with Image.open(BytesIO(preview["_body"])) as rendered:
            self.assertEqual(rendered.getbbox(), (0, 0, 2800, 1200))
            self.assertGreater(rendered.getpixel((1500, 650))[0], rendered.getpixel((1500, 650))[2])

    def test_themed_banner_fills_its_panel_independently_of_album_settings(self):
        source = BytesIO()
        Image.new("RGB", (1920, 1080), "teal").save(source, format="PNG")
        service = SimpleNamespace(
            runtime=SimpleNamespace(cfg={
                "output": {"upscale_below_ideal": False, "upscale_max_percent": 125},
                "range": {"ideal": 1000},
            }),
            catalog=SimpleNamespace(image_source=lambda _: source.getvalue()),
        )
        preview = Services.preview(service, {
            "kind": "banner", "upscale": True, "fit": {"fill": True},
        }, publish=False)
        self.assertEqual((preview["width"], preview["height"]), (3840, 1646))
        self.assertEqual(preview["upscale_percent"], 200)
        self.assertFalse(preview["upscale_limited"])
        with Image.open(BytesIO(preview["_body"])) as rendered:
            self.assertEqual(rendered.getbbox(), (0, 0, 3840, 1646))

    def test_webgui_formatting_uses_visible_settings_and_configured_artwork_range(self):
        repository = Path(__file__).parents[4]
        stylesheet = (repository / "build" / "WEBGui" / "webgui" / "static" / "app.css").read_text(encoding="utf-8")
        application = (repository / "build" / "WEBGui" / "webgui" / "static" / "app.js").read_text(encoding="utf-8")
        operations = (repository / "build" / "WEBGui" / "webgui" / "static" / "operations.js").read_text(encoding="utf-8")

        self.assertIn("top:64px", stylesheet)
        self.assertIn("resize:both", stylesheet)
        self.assertIn("text-align:justify", stylesheet)
        self.assertIn("font-size:15px", stylesheet)
        self.assertIn("metric-below-minimum", stylesheet)
        self.assertIn("settings.config.range", operations)
        self.assertIn('document.addEventListener("visibilitychange"', operations)
        self.assertIn("state.libraryChanges?.checking", operations)
        self.assertIn("metric: metadata", application)
        self.assertNotIn('"Artist " + state.artist.portrait_meta.width', application)

    def test_cross_client_override_visual_contract_is_presentation_only(self):
        repository = Path(__file__).parents[4]
        static = repository / "build" / "WEBGui" / "webgui" / "static"
        document = (static / "index.html").read_text(encoding="utf-8")
        application = (static / "app.js").read_text(encoding="utf-8")
        operations = (static / "operations.js").read_text(encoding="utf-8")
        styles = (static / "app.css").read_text(encoding="utf-8")

        self.assertIn('id="overrideNotice" class="override-notice" hidden', document)
        self.assertIn('"Windows override"', application)
        self.assertIn('"album_name_override"', application)
        self.assertIn('albumOverrides: new Map()', application)
        self.assertIn('/api/coordination/album-overrides', operations)
        self.assertIn(
            "async function refreshOpenCompReportAfterCoordination(changedPaths = [])",
            operations,
        )
        self.assertIn(
            "await refreshOpenCompReportAfterCoordination(changedTrackOverrides);",
            operations,
        )
        self.assertIn('/api/coordination/comp-track-overrides', operations)
        self.assertIn('/api/artist/comp-report?id=', operations)
        self.assertIn('/api/fallback/tracks?id=', operations)
        self.assertIn(
            ".album-card.windows-card.opposing-override .album-card-picture "
            ":is(img,.album-placeholder){filter:grayscale(1) saturate(0)}",
            styles,
        )
        self.assertNotIn(".opposing-override{filter:grayscale", styles)
        self.assertIn('frameOverridden && "frame_override"', application)
        self.assertIn('rankedClassification(frameApplicable, "", settings)', application)
        self.assertIn("albumBannerStyle(kind)", application)
        self.assertIn("frameRule?.grayscale_thumbnail", application)
        self.assertNotIn("Validating embedded thumbnails", application)
        contract_path = repository / "schema" / "media-classification-settings.json"
        contract = json.loads(contract_path.read_text(encoding="utf-8"))
        comp = next(group for group in contract["groups"] if group["id"] == "comp_track")
        self.assertEqual(comp["column_label"], "COMP TRACK ROWS")
        self.assertTrue(comp["rows"][0]["sharing_only"])
        self.assertIn("grid-template-columns:repeat(5,minmax(0,1fr))", styles)
        self.assertIn(
            'const nameRule = classifyMediaState("album", conditions, settings);',
            application,
        )
        self.assertIn('embeddedValidation === "checking"', application)
        self.assertIn('cardState.stateKey === "albumsComplete" ? "complete" : cardState.stateKey', application)
        self.assertIn(
            'if (incompleteEvidence) conditions.push("incomplete_tracks");',
            application,
        )
        self.assertIn(
            "for (const row of classificationRows(dotGroup, settings))",
            application,
        )

    def test_comp_report_backfills_only_albums_in_selected_artist_scope(self):
        with TemporaryDirectory() as directory:
            database_path = Path(directory) / "catalog.sqlite"
            with closing(sqlite3.connect(database_path)) as db:
                db.execute("CREATE TABLE albums (album_key TEXT PRIMARY KEY,track_count INTEGER,musicbrainz_albumid TEXT)")
                db.execute("CREATE TABLE tracks (track_key TEXT PRIMARY KEY,album_key TEXT)")
                db.executemany("INSERT INTO albums VALUES (?,?, '')", [("target", 2), ("unrelated", 3)])
                db.commit()

            class Catalog:
                def artist_comp_album_ids(self, artist_id):
                    self.requested = artist_id
                    return ["target"]

                def artist_comp_report(self, artist_id, album_ids=None):
                    self.report_album_ids = album_ids
                    return [{"id": "target", "tracks": []}]

            services = Services.__new__(Services)
            services.runtime = SimpleNamespace(database=_SqliteDatabase(database_path))
            services.catalog = Catalog()
            hydrated = []
            services.hydrate_tracks = hydrated.append

            report = services.comp_report("artist-1")

            self.assertEqual(report, [{"id": "target", "tracks": []}])
            self.assertEqual(hydrated, ["target"])
            self.assertEqual(services.catalog.report_album_ids, ["target"])

    def test_scan_skip_advances_batch_and_reports_progress_without_writing_in_read_mode(self):
        services = Services.__new__(Services)
        services.runtime = SimpleNamespace(cfg={"mode": "read"})
        services.catalog = SimpleNamespace(
            artist_album_review_rows=lambda rows: rows, album_release_id=lambda row, files: "",
        )
        services.album_files = lambda row: []
        rows = {
            "one": {"album_key": "one", "album_name": "One", "artist_name": "Artist",
                    "musicbrainz_albumid": "55555555-5555-4555-8555-555555555555"},
            "unknown": {"album_key": "unknown", "album_name": "Unknown Release", "artist_name": "Artist",
                        "musicbrainz_albumid": ""},
            "two": {"album_key": "two", "album_name": "Two", "artist_name": "Artist",
                    "musicbrainz_albumid": "66666666-6666-4666-8666-666666666666"},
        }
        services.album_row = rows.__getitem__
        services.search_album = lambda album_id, release_id: {
            "candidates": [{"image": album_id, "acceptable": True}], "warnings": []
        }
        writes = []
        services.write_cover = writes.append

        class Adapter:
            def __init__(self):
                self.answers = iter(("k", "s"))
                self.progress_values = []
                self.context = {}

            def cancelled(self):
                return False

            def emit(self, _event, _payload):
                pass

            def read(self, _prompt, _context):
                return next(self.answers)

            def progress(self, value):
                self.progress_values.append(value)

        adapter = Adapter()
        result = services.run_scan({"album_ids": ["one", "unknown", "two"]}, adapter)

        self.assertEqual(result, {"reviewed": 1, "total": 3, "missing_releases": 1, "mode": "read"})
        self.assertEqual(writes, [])
        self.assertEqual(adapter.progress_values[0]["completed"], 0)
        self.assertEqual(adapter.progress_values[0]["total"], 3)
        self.assertIn({"completed": 2, "total": 3, "message": "MusicBrainz release needed · Unknown Release"},
                      adapter.progress_values)
        self.assertEqual(adapter.progress_values[-1]["completed"], 3)

    def test_static_workspace_has_structured_artist_information_and_library_change_notice(self):
        static = Path(__file__).parents[1] / "static"
        document = (static / "index.html").read_text(encoding="utf-8")
        application = (static / "app.js").read_text(encoding="utf-8")
        operations = (static / "operations.js").read_text(encoding="utf-8")
        styles = (static / "app.css").read_text(encoding="utf-8")
        native = (Path(__file__).parents[4] / "build" / "Windows" / "ui" / "app.slint").read_text(
            encoding="utf-8"
        )
        for identity in (
            'id="heroPortrait"',
            'id="artistInfoRows"',
            'id="artistInfoArtist"',
            'id="artistInfoAlbums"',
            'id="artistInfoStatus"',
            'id="artistInfoMbid"',
            'id="artistInfoGenres"',
            'id="artistInfoRoles"',
            'id="artistInfoToggle"',
            'id="refreshArtistInfo"',
            'id="musicbrainzArtistButton"',
        ):
            self.assertIn(identity, document)
        initialize = operations.split("async function initialize", 1)[1].split(
            "function showAuthentication", 1
        )[0]
        self.assertRegex(
            initialize,
            r"(?s)await loadLibrary\(\);.*scheduleLibraryChangeProbe\(LIBRARY_CHANGE_STARTUP_MS\);",
        )
        self.assertNotRegex(initialize, r"\brequestLibraryChangeProbe\s*\(")
        self.assertEqual(document.count('id="applyLibraryChanges"'), 1)
        self.assertNotIn('id="reviewWindowsLibraryChanges"', document)
        self.assertIn("async function checkLibraryChanges", operations)
        self.assertIn(
            ".library-row.album-row .library-thumb,.library-row.album-child "
            ".library-thumb{border-radius:50%}",
            styles,
        )
        self.assertIn(
            "border-radius: self.width / 2; background: root.item.has-artwork || root.item.kind == \"artist\"",
            native,
        )
        self.assertIn("track.thumbnail", application)
        self.assertIn("COMP status", application)
        self.assertIn('id="artistInfoRows" class="artist-info-rows" aria-label="Selected Artist information" hidden', document)
        self.assertIn(
            'id="artistInfoMbid" target="_blank" rel="noopener noreferrer"',
            document,
        )
        self.assertLess(document.index('id="artistBiography"'), document.index('id="artistInfoRows"'))
        self.assertIn(".artist-info-rows{position:absolute", styles)
        self.assertIn(".hero-portrait{width:86px;height:86px;flex:none;border:2px solid var(--cyan);border-radius:50%", styles)
        self.assertIn("grid-template-columns:minmax(0,1fr)", styles)
        self.assertIn("inset:34px auto auto 0", styles)
        self.assertRegex(styles, r"\.artist-info-rows\{[^}]*width:min\(100%,520px\)")
        self.assertRegex(
            styles,
            r"\.artist-info-rows>span\{[^}]*grid-template-columns:minmax\(72px,25%\) minmax\(0,1fr\)",
        )
        self.assertIn("width:16px;height:16px", styles)
        self.assertIn("background:color-mix(in srgb,var(--panel) 88%,transparent)", styles)
        self.assertIn('class="overview-identity"><h1 id="artistName">', document)
        self.assertRegex(styles, r"\.overview-identity\{[^}]*flex-wrap:wrap[^}]*overflow-wrap:anywhere")
        self.assertRegex(styles, r"\.overview-identity h1\{[^}]*color:var\(--yellow\)")
        self.assertIn(
            "state.artistInfoExpanded = !state.artistInfoExpanded;\n"
            "  renderArtistInfoVisibility();",
            application,
        )
        self.assertNotIn(
            "state.artistInfoExpanded = !state.artistInfoExpanded;\n"
            "  renderHero();",
            application,
        )
        self.assertIn(
            'artistMbidLink.href = "https://musicbrainz.org/artist/" + encodeURIComponent(artistMbid)',
            application,
        )
        self.assertIn(".similar-artists{display:flex;justify-content:flex-start;align-items:flex-start;gap:6px", styles)
        self.assertIn(".similar-card{width:72px", styles)
        self.assertIn(".similar-avatar{display:grid;place-items:center;width:58px;height:58px", styles)
        self.assertIn(".similar-status{position:absolute;right:6px;top:43px", styles)
        self.assertIn('id="mediaFilter" class="filter-body" hidden', document)
        self.assertIn('id="mediaFilterToggle" type="button" aria-expanded="false"', document)
        self.assertIn('id="aboutButton"', document)
        self.assertNotIn("state.artists.filter(item => item.id !== artist.id)", application)
        self.assertNotIn("services.hydrate_tracks(id)\n        return services.catalog.album(id)", (Path(__file__).parents[1] / "server.py").read_text(encoding="utf-8"))
        self.assertIn(
            '"similar-artists-unavailable"',
            (Path(__file__).parents[1] / "server.py").read_text(encoding="utf-8"),
        )

    def test_comp_report_live_status_uses_targeted_refresh_and_shared_counts(self):
        static = Path(__file__).parents[1] / "static"
        application = (static / "app.js").read_text(encoding="utf-8")
        operations = (static / "operations.js").read_text(encoding="utf-8")

        self.assertIn("function normalizedCompTrackStatus(track)", application)
        self.assertIn(
            'const status = displayedCompTrackStatus(track);',
            application,
        )
        self.assertIn("async function refreshVisibleCompTrackStatuses(targets)", operations)
        self.assertIn(
            "assignVisibleCompTrackStatus(scope.album_id, scope.track_key, result)",
            operations,
        )
        coordination = operations.split(
            "async function refreshOpenCompReportAfterCoordination", 1
        )[1].split("async function refreshQueuedAlbumAfterSave", 1)[0]
        self.assertIn("refreshVisibleCompTrackStatuses(targets)", coordination)
        self.assertNotIn("/api/artist/comp-report", coordination)
        completed = operations.split(
            "async function refreshQueuedAlbumAfterSave", 1
        )[1].split("let jobsPolling", 1)[0]
        self.assertIn("refreshVisibleCompTrackStatuses", completed)
        self.assertNotIn("/api/artist/comp-report", completed)

    def test_embedding_progress_and_resolved_overrides_publish_without_blocking(self):
        static = Path(__file__).parents[1] / "static"
        application = (static / "app.js").read_text(encoding="utf-8")
        operations = (static / "operations.js").read_text(encoding="utf-8")

        self.assertIn("Embedding ${activeCompleted}/${activeTotal", operations)
        self.assertIn("Embedding ${album} · ${completed}/${total", operations)
        self.assertIn("async function pollSharedState()", operations)
        self.assertIn("void pollSharedState();", operations)
        self.assertIn("libraryLoading: false, libraryReady: false", application)
        self.assertIn("state.libraryReady = true;", application)
        self.assertIn("!state.libraryReady) return;", operations)
        self.assertIn("if (sharedStateInteractiveWorkActive()", operations)
        self.assertIn(
            '["scan", "comp", "embed-album", "index", "index-probe"]',
            operations,
        )
        self.assertIn("state.libraryReady && !jobsPolling", operations)
        self.assertIn('const event = state.albumOverrides.get(albumId);', operations)
        self.assertIn('visible.has(albumId) && (!event || event.writer === "windows")', operations)
        self.assertIn("const groups = state.compReportVisible && state.compGroups.length", operations)
        self.assertIn("const compTrackOverridden = fullyComplete && compTracks.some", application)
        self.assertIn("card.fullyComplete || card.overridden", application)
        self.assertIn(
            'button.classList.toggle("opposing-override", cardState.frameRule?.grayscale_thumbnail === true)',
            application,
        )

    def test_explicit_cover_replacement_preserves_old_file_but_updates_canonical_name(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            Image.new("RGB", (20, 20), "red").save(folder / "cover.jpg")
            output = BytesIO()
            Image.new("RGB", (30, 30), "blue").save(output, format="PNG")
            body = output.getvalue()

            services = Services.__new__(Services)
            services.runtime = SimpleNamespace(
                cfg={"output": {"file_name": "cover", "preserve_file": True}},
                require_write=lambda: None,
            )
            services.album_row = lambda _album_id: {
                "album_key": "album-1",
                "musicbrainz_albumid": "11111111-1111-4111-8111-111111111111",
                "path": str(folder),
            }
            services.preview = lambda _payload, **_kwargs: {
                "image": "/prepared",
                "format": "png",
                "width": 30,
                "height": 30,
                "bytes": len(body),
            }
            services.catalog = SimpleNamespace(
                image_bytes=lambda _image: body,
                is_fallback_album=lambda _row: False,
            )
            services.refresh_album = lambda *_args, **_kwargs: None
            recorded = []
            services.audit = lambda *args, **kwargs: recorded.append((args, kwargs))
            services.record_album_write = lambda *_args: {
                "durable": True,
                "writer": "webgui",
            }

            result = Services.write_cover.__wrapped__(services, {"album_id": "album-1"})

            self.assertEqual((folder / "cover.png").read_bytes(), body)
            self.assertFalse((folder / "cover.jpg").exists())
            self.assertTrue((folder / "cover-(2).jpg").is_file())
            self.assertEqual(result["preserved"], ["cover-(2).jpg"])
            self.assertEqual(result["coordination"]["writer"], "webgui")
            self.assertEqual(recorded[0][1]["request_status"], "verified")


if __name__ == "__main__":
    unittest.main()
