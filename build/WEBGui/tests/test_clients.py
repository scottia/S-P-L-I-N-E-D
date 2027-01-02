import base64
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from mutagen.id3 import APIC, ID3, TPE1, TIT2, TSRC, TXXX, UFID
from PIL import Image
import psycopg

from webgui import database, library
from webgui.backend.artwork import verify_front
from webgui.server import create_app
from webgui.setup import setup, settings
from webgui.storage import Storage

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from navidrome_export import export
from navidrome_inventory import inventory

ARTIST = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
RECORDING = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"


TOKEN = secrets.token_hex(32)
LOGIN = {"username": "owner", "password": "FixturePassword23"}


def enroll(client):
    status = client.get("/api/status").json()
    assert status["admin_setup_required"]
    client.headers["X-SPLINED-CSRF"] = status["csrf"]
    payload = dict(LOGIN, confirmation=LOGIN["password"])
    assert client.post("/api/admin/setup", json=dict(payload, token="bad")).is_error
    reply = client.post("/api/admin/setup", json=dict(payload, token=TOKEN))
    assert reply.status_code == 200, reply.text
    assert client.get("/api/status").json()["authenticated"]


def fixture(music):
    for directory in ("Record", "Compilations"):
        path = music / directory / "track.mp3"
        path.parent.mkdir(parents=True)
        path.write_bytes((b"\xff\xfb\x90\x64" + bytes(413)) * 8)
        tag = ID3()
        tag.add(TPE1(encoding=3, text="Artist"))
        tag.add(TIT2(encoding=3, text="Song"))
        tag.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[ARTIST]))
        tag.add(UFID(owner="http://musicbrainz.org", data=RECORDING.encode()))
        tag.save(path)
    Image.new("RGB", (100, 80), "orange").save(music / "Record/cover.png")


def projection(storage, *, connected=False):
    original = storage.root.parent / "navidrome.db"
    with sqlite3.connect(original) as db:
        db.execute("""CREATE TABLE media_file(id,path,album_id,album,artist,title,compilation,
                      participants,mbz_recording_id,mbz_album_id,track_number,disc_number,library_id,missing)""")
        for folder, artist, lib in [("Record","A",1), ("Compilations","A",1), ("Other","B",2)]:
            roles = {"artist":[{"id":artist},{"id":"Guest"}], "albumartist":[{"id":"Owner"}]}
            db.execute("INSERT INTO media_file VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (folder+"1", folder+"/track.mp3", folder, "Same title", "Artist", "Song",
                        0, json.dumps(roles), RECORDING, "", 1, 1, lib, 0))
        if connected:
            db.execute("ALTER TABLE media_file ADD COLUMN duration REAL DEFAULT 296.1")
            db.execute("ALTER TABLE media_file ADD COLUMN artist_id TEXT DEFAULT 'A'")
            db.execute("ALTER TABLE media_file ADD COLUMN album_artist_id TEXT DEFAULT 'Owner'")
            db.execute("CREATE TABLE library(id,total_songs,full_scan_in_progress)")
            db.execute("INSERT INTO library VALUES (1,2,0)")
            db.execute("CREATE TABLE library_artist(library_id,artist_id)")
            db.executemany("INSERT INTO library_artist VALUES(1,?)", [(a,) for a in ("A","Guest","Owner")])
    db.close()
    artists = {key: dict(name=key, roles=[role]) for key,role in (
        ("A","artist"),("Guest","artist"),("Owner","albumartist"))} if connected else None
    return export(original, "house", 1, storage.config_file.parent, artists=artists)


def navidrome_api(test, store, *, categories=False, artists=None):
    """Generated library with real relative paths and a separate album owner."""
    rows = []
    for key, path, title in [
        ("Record", "Record", "Same title"),
        ("Compilations", "Collections/Charts" if categories else "Compilations", "Chart Hits"),
        ("Sampler", "Collections/Sampler", "Mixed Hits"),
        ("Film", "Scores/Film", "Cinema Hits"),
    ][:4 if categories else 2]:
        rows.append(dict(id=key+"1", libraryId=1, path=path+"/track.mp3", title="Song",
            albumId=key, album=title, artist="Artist", artistId="A", albumArtistId="Owner",
            mbzRecordingID=RECORDING, compilation=key in ("Sampler", "Film"),
            participants={"artist":[{"id":"A"},{"id":"Guest"}],"albumartist":[{"id":"Owner"}]}))
    artists = artists or [dict(id="A",name="Signal & Noise" if categories else "A",sortName="Noise, Signal",roles=["artist"]),
               dict(id="Owner",name="Collection",roles=["albumartist"]),
               dict(id="Guest",name="Guest",roles=["artist"])]

    def call(credential, method, params):
        if method == "search3":
            test.assertEqual(params["musicFolderId"], 1)
            return {"searchResult3":{"artist":artists[params["artistOffset"]:]}}
        return {"ping":{"type":"navidrome"}, "getScanStatus":{"scanStatus":{"scanning":False, "count":len(rows)}},
                "startScan":{"scanStatus":{"scanning":False}},
                "getMusicFolders":{"musicFolders":{"musicFolder":[{"id":1,"name":"Library"}]}}}[method]

    test.enterContext(patch("webgui.catalog.Catalog._read_thumbnail_credential",
        return_value=dict(server_url="https://fixture.invalid", username="test", password="fixture")))
    test.enterContext(patch("webgui.catalog.Catalog._navidrome_call", side_effect=call))
    session = test.enterContext(patch("webgui.navidrome_api.Session")).return_value.__enter__.return_value
    session.post.return_value = Mock(status_code=200, json=lambda: {"token":"fixture"})
    def page(url, *, params, **kwargs):
        test.assertEqual(params["library_id"], 1)
        start = params["_start"]
        result = rows
        if "id" in params:
            result = [r for r in rows if r["id"] in params["id"]]
        if "artists_id" in params:
            result = [r for r in rows if any(c["id"] in params["artists_id"] for c in r["participants"]["artist"])]
        return Mock(status_code=200, headers={"X-Total-Count":str(len(result))}, json=lambda: result[start:start+2])
    session.get.side_effect = page
    cfg = store.config_file
    cfg.write_text(cfg.read_text().replace('navidrome = ""', 'navidrome = "house:1"\nnavidrome_api = true'))
    return rows


def connected_categories(test, root):
    """A soundtrack, a V/A release, and a nested curated folder share credits."""
    music = root / "music"
    fixture(music)
    store = setup(root / "v4_common", music, "Collections/Charts", 64)
    (music / "Collections").mkdir()
    (music / "Compilations").rename(music / "Collections/Charts")
    for folder in ("Collections/Sampler", "Scores/Film"):
        (music / folder).mkdir(parents=True)
        (music / folder / "track.mp3").write_bytes((music / "Record/track.mp3").read_bytes())
    return store, navidrome_api(test, store, categories=True)


class Installation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.music = self.root / "music"
        fixture(self.music)
        self.store = setup(self.root/"v4_common", self.music, "Compilations", 64)

    def test_artwork_preset_selection_persists_only_the_saved_slot_and_output(self):
        import threading
        import tomllib
        from webgui.runtime import Runtime

        runtime = Runtime.__new__(Runtime)
        runtime.lock = threading.RLock()
        runtime.config_file = self.root / "preset.toml"
        default = dict(name="Default", saved=True, active=True, values=[0]*11, tint_color="#FFB36B")
        custom = dict(name="Darkened Contrast", saved=True, active=False, filters={"Clarity":12},
                      values=[5, 1, -2, 13, -4, -2, -6, 5, 0, 0, 0], tint_color="#ACCF00")
        slots = [default, custom] + [dict(saved=False) for _ in range(3)]
        runtime.cfg = {"webgui_ui":{"enhancement":{"adjustment_presets":slots}},
                       "output":{"embedded_thumbnail_size":1200}, "mode":"read"}
        runtime.select_artwork_preset(1, custom)
        saved = tomllib.loads(runtime.config_file.read_text(encoding="utf-8"))
        self.assertEqual(saved, runtime.cfg)
        self.assertEqual(saved["mode"], "read")
        self.assertEqual(saved["webgui_ui"]["enhancement"]["adjustment_presets"][1], dict(custom, active=True))
        self.assertEqual([s["active"] for s in saved["webgui_ui"]["enhancement"]["adjustment_presets"]],
                         [False, True, False, False, False])
        output = saved["output"]
        self.assertEqual(output["embedded_thumbnail_size"], 1200)
        self.assertEqual(output["upscale_tint_color"], "#ACCF00")
        self.assertEqual((output["upscale_sharpen_percent"],output["upscale_softness_percent"]), (3,0))
        for index, invalid in [(2, slots[2]), (-1, default), (True, custom), (1, dict(custom, values=[0]*11))]:
            with self.assertRaises(ValueError):
                runtime.select_artwork_preset(index, invalid)
        with patch.object(runtime, "_write_config", side_effect=OSError("unavailable")), self.assertRaises(OSError):
            runtime.select_artwork_preset(0, default)
        self.assertEqual(runtime.cfg, saved)
        runtime.select_artwork_preset(0, default)
        self.assertEqual(runtime.cfg["output"]["upscale_contrast_percent"], 0)
        self.assertTrue(runtime.cfg["webgui_ui"]["enhancement"]["adjustment_presets"][0]["active"])

    def test_same_root_uses_shared_art_and_private_workspaces(self):
        root = self.store.root
        windows = root / "_config/windows/workspace.toml"
        windows.parent.mkdir(parents=True)
        windows.write_bytes(b"windows")
        self.assertEqual(self.store.path("artist_art"), root / "_shared/art/artist_art")
        self.assertEqual(self.store.path("staged_artwork"), root / "_shared/embedding_queue/staged_artwork")
        self.assertEqual(self.store.path("tmp"), root / "_cache/tmp/webgui")
        self.assertTrue(self.store.path("artist_search").is_relative_to(self.store.path("tmp")))
        self.assertEqual(self.store.path("credentials_webgui"), root / "_credentials/webgui")
        (self.store.path("credentials_webgui") / "navidrome.json").write_text("{}")
        self.assertEqual(self.store.thumbnail_cache(), root / "_shared/navidrome")
        for key in ("sqlite", "credentials_windows", "config_windows"):
            with self.assertRaises(KeyError):
                self.store.path(key)
        self.store.setup()
        self.assertEqual(windows.read_bytes(), b"windows")
        self.assertFalse((root / "_db/sqlite").exists())

    def test_layout_and_rejections(self):
        self.assertFalse((self.store.root / "_db/sqlite").exists())
        with self.assertRaises(KeyError):
            self.store.path("sqlite")
        with self.assertRaises(ValueError):
            Storage(self.root / "v2_common/v4_common")
        with self.assertRaises(ValueError):
            setup(self.store.root, self.music, "", 64)
        for p in ("../secrets","v2_common/a.mp3","/abs.mp3","C:/outside.mp3"):
            with self.assertRaises(ValueError):
                library.media(settings(self.store), p)
        self.assertFalse((self.store.path("credentials_webgui") / "admin.secret").exists())


    def test_artist_inventory(self):
        items = [{"id": "A", "roles":["artist"], "name":"Same"},
                 {"id": "B", "roles":["artist"], "name":"Same"},
                 {"id": "C", "roles":["producer"], "name":"Producer"}]
        def call(method, **params):
            if method == "search3":
                self.assertEqual(params["musicFolderId"], 1)
                start = params["artistOffset"]
                return {"searchResult3":{"artist":items[start:start+params["artistCount"]]}}
            return {"ping":{"type":"navidrome"}, "getScanStatus":{"scanStatus":{"count":2}},
                    "getMusicFolders":{"musicFolders":{"musicFolder":[{"id":1,"name":"Library"}]}}}[method]
        self.assertEqual(list(inventory(call, 1, page_size=2)), ["A","B","C"])
        with self.assertRaises(PermissionError):
            inventory(call, 2)
        items[-1] = items[0]
        with self.assertRaises(ValueError):
            inventory(call, 1, page_size=2)

    def test_offline_export_with_inventory(self):
        self.assertEqual(projection(self.store, connected=True), 2)
        metadata = {}
        cfg = dict(settings(self.store), navidrome="house:1")
        tracks = library.index(self.store, cfg, projection=metadata)
        self.assertEqual(len(tracks), 2)
        self.assertEqual(json.loads(tracks[0].participants)["duration"], 296.1)
        self.assertTrue(tracks[0].song_key)
        self.assertEqual(tracks[0].song_key, tracks[1].song_key)
        self.assertEqual(set(metadata["artists"]), {"A", "Guest", "Owner"})

    def test_song_evidence_requires_all_credits_and_title(self):
        key = library.song_key("What's Up?", ["a", "b"])
        self.assertTrue(key)
        self.assertEqual(key, library.song_key("WHAT’S UP", ["b", "a"]))
        self.assertIsNone(library.song_key("Title", []))
        self.assertIsNone(library.song_key("?!", ["a"]))
        self.assertNotEqual(key, library.song_key("What's Up", ["a"]))
        self.assertNotEqual(key, library.song_key("What's Up (Live)", ["a", "b"]))

    def test_credit_delimiters_do_not_split_single_slashes(self):
        from webgui.navidrome_library import _credit_text
        for separator in (" // ", " • ", "; ", "\\\\"):
            self.assertEqual(_credit_text("A/B" + separator + "Guest"), ("a/b", "guest"))

    def test_projection(self):
        cfg = settings(self.store)
        self.assertEqual(len(library.index(self.store, cfg)), 2)
        self.assertEqual(projection(self.store), 2)
        cfg["navidrome"] = "house:1"
        tracks = library.index(self.store, cfg)
        self.assertEqual({t.album_key for t in tracks}, {"nd:house:1:Record","nd:house:1:Compilations"})
        self.assertEqual(tracks[0].credits, ["A","Guest"])
        self.assertIn("Owner", tracks[0].participants)
        with self.assertRaises(ValueError):
            library.index(self.store, dict(cfg, navidrome="another:1"))
        path = self.store.config_file.with_name("navidrome.jsonl")
        path.write_text(path.read_text().splitlines()[0])
        with self.assertRaises(ValueError):
            library.index(self.store, cfg)


def disposable_postgres(test, store):
    binaries = Path(os.environ["SPLINED_TEST_PG_BIN"])
    data = store.path("pgdata")
    key = store.credential("postgres")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port = sock.getsockname()[1]
    def run(binary, *args):
        result = subprocess.run([binaries / binary, "-D", data, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=60)
        if result.returncode:
            log = data.parent / "test.log"
            detail = log.read_text(errors="replace")[-1400:] if log.exists() else ""
            raise RuntimeError(f"{binary} failed ({result.returncode}) {detail}")

    run("initdb","-U","splined_v4","--auth=scram-sha-256","--pwfile="+str(key),
        "--locale=C","--encoding=UTF8")
    # Ubuntu's default system socket directory belongs to postgres. This test
    # uses only its own loopback port, including when run by an ordinary user.
    options = f"-p {port} -h 127.0.0.1 -F -c unix_socket_directories="
    run("pg_ctl","-l",data.parent/"test.log","-o",options,"-w","start")
    test.addCleanup(run,"pg_ctl","-m","fast","-w","stop")
    with psycopg.connect(host="127.0.0.1",port=port, user="splined_v4", dbname="postgres",
                         password=key.read_text(), autocommit=True) as admin:
        admin.execute("CREATE DATABASE splined_v4")
    test.enterContext(patch.dict(os.environ, SPLINED_PG_HOST="127.0.0.1", SPLINED_PG_PORT=str(port)))


@unittest.skipUnless(os.getenv("SPLINED_TEST_PG_BIN"), "requires disposable PostgreSQL binaries")
class Postgres(unittest.TestCase):
    def test_existing_server_login(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        standalone = setup(root/"standalone"/"v4_common", root, "Compilations", 64)
        disposable_postgres(self, standalone)
        local = setup(root/"v4_common", root, "Compilations", 64, external_postgres=True)
        self.assertFalse(local.credential("postgres").exists())
        owner = settings(local)["installation"]
        login = dict(PGHOST="127.0.0.1", PGPORT=os.environ["SPLINED_PG_PORT"],
                     PGUSER="dev_login", PGPASSWORD=secrets.token_urlsafe(24),
                     PGDATABASE="splined_dev4")
        with database.connect(standalone) as admin:
            admin.execute(psycopg.sql.SQL("CREATE ROLE dev_login LOGIN CREATEDB NOCREATEROLE "
                                          "PASSWORD {}").format(psycopg.sql.Literal(login["PGPASSWORD"])))
        with patch.dict(os.environ, login):
            database.prepare_dev_database()
            with database.connect(local) as db:
                self.assertEqual((db.info.dbname, db.info.user), ("splined_dev4", "dev_login"))
                database.initialize(db, owner)
                with self.assertRaises(ValueError):
                    database.initialize(db, "other-installation")
            with patch.dict(os.environ, PGDATABASE="splined"):
                with self.assertRaises(ValueError):
                    database.prepare_dev_database()
                with self.assertRaises(ValueError):
                    with database.connect(local):
                        self.fail("Unexpected database connection")
        with database.connect(standalone) as admin:
            admin.execute("ALTER ROLE dev_login NOCREATEDB")
        with patch.dict(os.environ, login):
            database.prepare_dev_database()
            with TestClient(create_app(local, token=TOKEN)) as client:
                enroll(client)
                self.assertEqual(client.get("/tracks").status_code, 200)

    def test_album_retry_starts_a_fresh_lookup_without_bypassing_pacing(self):
        from webgui import provider_requests as providers
        from webgui.services import core

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture(root / "music")
        store = setup(root / "v4_common", root / "music", "Compilations", 64)
        disposable_postgres(self, store)
        with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
            enroll(client)
            service = client.app.state.context.require()
            options = {"retry_max": 1, "min_delay": 1.05, "recording_timeout": 7}
            path = service.runtime.credentials / "musicbrainz.json"
            path.write_text(json.dumps({"options": options}), encoding="utf-8")
            http = Mock()
            success = Mock(status_code=200)
            success.json.return_value = {"releases": []}
            http.get.side_effect = [Mock(status_code=503, headers={}), Mock(status_code=503, headers={}), success]
            payload = {"album_id": "A", "artist": "Artist", "title": "Album"}
            row = dict(artist_name="Artist", album_name="Album", musicbrainz_albumid="",
                       musicbrainz_releasegroupid="", track_count=1)
            with patch.object(core, "Http", return_value=http), \
                 patch.object(core, "discover_itunes", return_value=[]), \
                 patch.object(providers, "musicbrainz", providers.MusicBrainzRequests()), \
                 patch.object(service, "album_row", return_value=row), \
                 patch.object(service.catalog, "is_fallback_album", return_value=False), \
                 patch.object(service, "_album_candidates", side_effect=lambda *a, **k: dict(candidates=[], warnings=[])) as find:
                for retry, expected, deferred in ((False, 1, False), (False, 1, True), (True, 2, False)):
                    response = client.post("/api/musicbrainz", json={**payload, "musicbrainz_retry": retry})
                    # Only actual exhausted attempts enter automatic failover.
                    self.assertEqual(find.call_count, expected)
                    self.assertEqual(response.is_error, deferred, response.text)
                    self.assertIn("503", response.json()["musicbrainz_retry"]["message"])
                self.assertEqual(http.get.call_count, 2)
                result = client.post("/api/musicbrainz", json={**payload, "musicbrainz_retry": True})
                self.assertEqual(result.json(), [])
                self.assertEqual(http.get.call_count, 3)
                self.assertEqual(find.call_count, 2)

    def test_album_launch_survives_release_timeout_and_retries_the_same_record(self):
        import requests
        from webgui import provider_requests as providers
        from webgui.services import core

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root / "v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        release = "dddddddd-dddd-4ddd-addd-dddddddddddd"
        rows = navidrome_api(self, store)
        rows[0].update(mbzAlbumId=release)
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        service = app.state.context.require()
        app.state.context.navidrome_imports.refresh(manual=True)
        service.runtime.cfg["sources"]["cover_sources"] = ["itunes", "musicbrainz", "coverartarchive"]
        options = {"retry_max": 2, "min_delay": 1.07, "recording_timeout": 3.25}
        (service.runtime.credentials / "musicbrainz.json").write_text(json.dumps({"options": options}))
        payload = {"id": "nd:house:1:Record"}
        row = service.album_row(payload["id"])
        audio = music / "Record/track.mp3"
        before = audio.read_bytes()
        image = BytesIO()
        Image.new("RGB", (1800, 1800), "navy").save(image, format="JPEG")
        attempts, archives = [], []
        group = "cccccccc-cccc-4ccc-accc-cccccccccccc"

        def get(url, **kwargs):
            if url == f"{core.MB_BASE}/release/{release}":
                attempts.append(kwargs["timeout"])
                if len(attempts) <= options["retry_max"]:
                    raise requests.ReadTimeout("private transport detail")
                return Mock(status_code=200, headers={}, json=lambda: {
                    "artist-credit": [{"name": "Official artist"}], "title": "Official title",
                    "release-group": {"id": group}})
            if url.startswith("https://coverartarchive.org/"):
                archives.append(url)
                return Mock(status_code=200, json=lambda: {
                    "images": [{"id": 1, "image": "https://fixture.invalid/cover.jpg",
                                "front": True, "approved": True, "types": ["Front"]}]})
            if url == "https://fixture.invalid/cover.jpg":
                response = requests.Response()
                response.status_code = 200
                response._content = image.getvalue()
                response._content_consumed = True
                return response
            raise AssertionError(url)

        self.enterContext(patch.object(providers, "musicbrainz", providers.MusicBrainzRequests()))
        self.enterContext(patch.object(core.Http, "get", side_effect=get))
        itunes = self.enterContext(patch.object(core, "discover_itunes", return_value=[]))
        response = client.post("/api/search/album", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(attempts, [])
        self.assertEqual(archives, [f"https://coverartarchive.org/release/{release}/"])
        self.assertEqual(itunes.call_args.args[-1].title, row["album_name"])
        # The downloaded exact front should open immediately and at original size.
        preview = client.post("/api/musicbrainz/artwork-preview", json={"release_id": release})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["width"], 1800)
        self.assertEqual(preview.json()["image"], response.json()["candidates"][0]["image"])
        self.assertEqual(len(archives), 1)
        archives.clear()
        itunes.reset_mock()
        # Explicit retry still honors the entire configured budget and fallback.
        response = client.post("/api/search/album", json={**payload, "musicbrainz_retry": True})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(attempts, [3.25, 3.25])
        self.assertEqual(archives, [f"https://coverartarchive.org/release/{release}/"])
        self.assertEqual(len(data["candidates"]), 1, data["warnings"])
        self.assertIn("ReadTimeout", data["musicbrainz_retry"]["message"])
        self.assertNotIn("private transport detail", response.text)
        self.assertIn("indexed", data["warnings"][0])
        local = itunes.call_args.args[-1]
        self.assertEqual((local.artist_credit, local.title, local.mbid),
                         (row["artist_name"], row["album_name"], release))
        self.assertIsNone(local.release_group_id)
        result = client.post("/api/search/album", json={**payload, "musicbrainz_retry": True})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertNotIn("musicbrainz_retry", result.json())
        self.assertEqual(attempts, [3.25] * 3)
        self.assertIn(f"https://coverartarchive.org/release-group/{group}/", archives)
        self.assertEqual(itunes.call_args.args[-1].title, "Official title")

        # The Artist Albums picker can offer the same indexed artwork while
        # the provider is paused. A manual edition must still wait for MB.
        (music / "Record/cover.png").unlink()
        providers.musicbrainz.failures.defer("server", 60, "MusicBrainz returned HTTP 429", transient=True)
        adapter = Mock()
        adapter.cancelled.return_value = False
        adapter.read.return_value = "k"
        batch = service.run_scan({"artist_id": row["artist_key"], "album_ids": [payload["id"]]}, adapter)
        self.assertEqual(batch["deferred_albums"], [payload["id"]])
        self.assertGreater(batch["musicbrainz_retry"]["retry_at"], 0)
        adapter.read.assert_called_once()
        self.assertIn("indexed", adapter.read.call_args.args[0])
        manual = client.post("/api/search/album", json={**payload, "release_id": release})
        self.assertTrue(manual.is_error)
        self.assertIn("429", manual.json()["musicbrainz_retry"]["message"])
        self.assertEqual(itunes.call_count, 3)
        self.assertEqual(attempts, [3.25] * 3)
        # A manual choice can reuse only the server's own exact search result.
        other = "eeeeeeee-eeee-4eee-aeee-eeeeeeeeeeee"
        with patch.object(service, "_musicbrainz_results", return_value=[
                {"id": other, "artist": "Found", "title": "Other edition", "release_group_id": group}]):
            self.assertTrue(client.post("/api/musicbrainz", json={"album_id": payload["id"]}).is_success)
        found = client.post("/api/search/album", json={**payload, "release_id": other})
        self.assertTrue(found.is_success, found.text)
        self.assertEqual(itunes.call_args.args[-1].title, "Other edition")
        self.assertEqual(itunes.call_args.args[-1].mbid, other)
        self.assertEqual(attempts, [3.25] * 3)
        self.assertEqual(audio.read_bytes(), before)

    def test_single_album_uses_artist_discovery_with_scoped_progress_and_503_recovery(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        import requests
        from webgui import provider_requests as providers
        from webgui.services import core

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root / "v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        release = "dddddddd-dddd-4ddd-addd-dddddddddddd"
        rows = navidrome_api(self, store)
        rows[0].update(mbzAlbumId=release)
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        app.state.context.navidrome_imports.refresh(manual=True)
        service = app.state.context.require()
        service.runtime.cfg["sources"]["cover_sources"] = ["lastfm", "itunes", "navidrome"]
        payload = {"id": "nd:house:1:Record", "search_id": "one", "single_album": True}
        progress = "/api/search/album/progress?search_id="
        started, resume = Event(), Event()
        calls = []
        image = BytesIO()
        Image.new("RGB", (1500, 1500), "teal").save(image, format="JPEG")

        def itunes(*args, **kwargs):
            calls.append("itunes")
            started.set()
            resume.wait(10)
            return [core.Ref("itunes", "123", "https://fixture.invalid/cover.jpg",
                             itunes_album=dict(id="123", title="Record (Deluxe)", artist="Artist"))]

        def unavailable(http, config, cfg, mbid):
            calls.append(mbid)
            lookup = providers.current_musicbrainz_lookup()
            lookup.exhausted_503 = True
            lookup.failure = "MusicBrainz returned HTTP 503"
            raise core.MusicBrainzUnavailable(lookup.failure)

        def get(url, **kwargs):
            self.assertEqual(url, "https://fixture.invalid/cover.jpg")
            response = requests.Response()
            response.status_code = 200
            response._content = image.getvalue()
            response._content_consumed = True
            return response

        self.enterContext(patch.object(core, "discover_navidrome", side_effect=lambda *a: calls.append("navidrome") or []))
        self.enterContext(patch.object(core, "discover_itunes", side_effect=itunes))
        self.enterContext(patch.object(core, "discover_lastfm", side_effect=lambda *a: calls.append("lastfm") or []))
        self.enterContext(patch.object(core, "lookup_release", side_effect=unavailable))
        self.enterContext(patch.object(core.Http, "get", side_effect=get))
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(client.post, "/api/search/album", json=payload)
            try:
                self.assertTrue(started.wait(5))
                self.assertNotIn("scan_preview", client.get(progress + "other").json())
                preview = client.get(progress + "one").json()["scan_preview"]
                self.assertEqual(preview["album_id"], payload["id"])
                self.assertEqual(preview["sources"], ["iTunes"])
            finally:
                resume.set()
            response = future.result(timeout=10)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(calls, ["navidrome", "itunes", "lastfm", release])
        self.assertEqual([c["source"] for c in response.json()["candidates"]], ["iTunes"])
        self.assertIn("503", response.json()["musicbrainz_retry"]["message"])
        self.assertNotIn("scan_preview", client.get(progress + "one").json())
        self.assertFalse(any(job["kind"] == "scan" for job in client.get("/api/jobs").json()))
        self.assertEqual(response.json()["candidates"][0]["itunes_album"]["id"], "123")
        calls.clear()
        edition = {"id": payload["id"], "itunes_album_id": "123", "title": "Ignored"}
        more = client.post("/api/search/album", json=edition)
        self.assertEqual(more.status_code, 200, more.text)
        self.assertEqual(more.json()["album"], "Record (Deluxe)")
        self.assertEqual(more.json()["candidates"], [])
        self.assertEqual(calls, ["navidrome", "itunes", "lastfm"])
        for invalid in (dict(edition, release_id=release), dict(edition, itunes_album_id="999"),
                        dict(edition, itunes_market="NL"), dict(payload, itunes_market="other")):
            self.assertEqual(client.post("/api/search/album", json=invalid).status_code, 400)
        self.assertEqual(calls, ["navidrome", "itunes", "lastfm"])
        nl = client.post("/api/search/album", json={"id": payload["id"], "itunes_market": "NL"})
        self.assertEqual(nl.status_code, 200, nl.text)
        self.assertEqual(nl.json()["candidates"][0]["itunes_album"]["market"], "NL")
        self.assertEqual(calls, ["navidrome", "itunes", "lastfm", "itunes"])

    def test_stop_album_request_cancels_retries_providers_and_downloads(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        import requests
        from webgui import provider_requests as providers
        from webgui.services import core

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root / "v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        rows[0].update(mbzAlbumId="dddddddd-dddd-4ddd-addd-dddddddddddd")
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        app.state.context.navidrome_imports.refresh(manual=True)
        service = app.state.context.require()
        service.runtime.cfg["sources"]["cover_sources"] = ["itunes", "coverartarchive"]
        (service.runtime.credentials / "musicbrainz.json").write_text(json.dumps({
            "options": {"retry_max": 4, "min_delay": 1.07, "recording_timeout": 3.25}}))
        self.enterContext(patch.object(providers, "musicbrainz", providers.MusicBrainzRequests()))
        self.enterContext(patch.object(core, "PROVIDER_DISCOVERY_WORKERS", 1))
        archive = self.enterContext(patch.object(core, "discover_caa"))
        download = self.enterContext(patch.object(core, "download_candidates"))
        cancel = "/api/search/album/cancel"
        for metadata, single in ((True, False), (False, False), (True, True), (False, True)):
            started, release = Event(), Event()
            payload = {"id": "nd:house:1:Record", "search_id": str(metadata),
                       "musicbrainz_retry": metadata, "single_album": single}

            def hold(*args, **kwargs):
                started.set()
                self.assertTrue(release.wait(5))
                if metadata:
                    raise requests.ReadTimeout()
                return [core.Ref("itunes", "fixture", "https://fixture.invalid/cover.jpg")]

            with patch.object(core.Http, "get", side_effect=hold) as get, \
                    patch.object(core, "discover_itunes", side_effect=hold) as provider, ThreadPoolExecutor(1) as pool:
                result = pool.submit(client.post, "/api/search/album", json=payload)
                try:
                    self.assertTrue(started.wait(5))
                    self.assertFalse(client.post(cancel, json={"search_id": "other"}).json()["cancelled"])
                    self.assertTrue(client.post(cancel, json={"search_id": str(metadata)}).json()["cancelled"])
                finally:
                    release.set()
                stopped = result.result(timeout=5)
                self.assertEqual(stopped.status_code, 409, stopped.text)
                self.assertEqual(get.call_count, int(metadata))
                self.assertEqual(provider.call_count, int(not metadata))
                archive.assert_not_called()
                download.assert_not_called()
                self.assertFalse(client.post(cancel, json={"search_id": str(metadata)}).json()["cancelled"])

    def test_embed_album_scoped_retry_exit_and_parked_scan(self):
        from time import monotonic, sleep

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture(root/"music")
        store = setup(root/"v4_common", root/"music", "Compilations", 64)
        disposable_postgres(self, store)
        with TestClient(create_app(store, token=TOKEN)) as client:
            enroll(client)
            context = client.app.state.context
            service, queue = context.require(), context.jobs

            def snapshot(payload):
                return {"album_id": payload["album_id"], "tracks": 2, "prepared_file": "snapshot",
                        "name": "Example", "embedded_side": 1200}

            def scan(payload, adapter):
                return {"choice": adapter.read("Review", {"kind": "candidates", "album_id": "a"})}

            def wait_for(job_id, state):
                deadline = monotonic() + 10
                while monotonic() < deadline:
                    job = next(row for row in queue.list() if row["id"] == job_id)
                    if job["state"] == state:
                        return job
                    sleep(0.05)
                self.fail((job["state"], job["error"]))

            def submit(album, immediate):
                response = client.post("/api/jobs", json={
                    "kind": "embed-album", "payload": {"album_id": album}, "embed_now": immediate,
                })
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()

            with (
                patch.object(service, "run_scan", side_effect=scan),
                patch.object(service, "stage_album", side_effect=snapshot) as stage,
                patch.object(service, "validate_staged_album") as validate,
                patch.object(service, "remove_staged_artwork") as remove,
                patch.object(service, "embed_album", side_effect=[
                    ValueError("Track 2 failed"), {"verified": True, "tracks": 2, "side": 1200},
                    {"verified": True, "tracks": 1, "side": 1200},
                ]) as embed,
            ):
                other = submit("other", False)
                self.assertEqual(other["state"], "staged")
                self.assertTrue(submit("other", True)["already_queued"])
                review = queue.enqueue("scan", {"artist_id": "artist", "album_ids": ["a"]})["id"]
                nonce = wait_for(review, "waiting")["progress"]["prompt"]["nonce"]
                album = submit("a", True)
                self.assertEqual(album["state"], "queued")
                job_id = album["id"]
                failed = wait_for(job_id, "failed")
                self.assertIn("Track 2 failed", failed["error"])
                remove.assert_not_called()
                queue.action("retry", job_id)
                done = wait_for(job_id, "done")
                self.assertTrue(done["result"]["verified"])
                validate.assert_called_once()
                self.assertEqual(embed.call_args_list[0].args[0], embed.call_args_list[1].args[0])
                self.assertEqual(stage.call_count, 2)
                self.assertEqual(wait_for(review, "waiting")["progress"]["prompt"]["nonce"], nonce)
                queue.action("decision", review, "__batch_return__", nonce)
                self.assertEqual(wait_for(review, "done")["result"]["choice"], "__batch_return__")
                remove.assert_called_once_with(done["payload"])
                partial = submit("b", True)["id"]
                self.assertIn("every track", wait_for(partial, "failed")["error"])
                newer = submit("b", False)
                with self.assertRaisesRegex(ValueError, "newer Album"):
                    queue.action("retry", partial)
                queue.action("exit-album", partial)
                wait_for(newer["id"], "staged")
                self.assertTrue(wait_for(partial, "failed")["progress"]["exited"])
                with self.assertRaises(ValueError):
                    queue.action("retry", partial)
                self.assertEqual([call.args[0]["album_id"] for call in remove.call_args_list], ["a", "b"])
                self.assertEqual(embed.call_count, 3)
                wait_for(other["id"], "staged")

    def test_batch_embeds_bypass_failures_and_release_only_resolved_snapshots(self):
        from time import monotonic, sleep

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture(root/"music")
        store = setup(root/"v4_common", root/"music", "Compilations", 64)
        disposable_postgres(self, store)
        with TestClient(create_app(store, token=TOKEN)) as client:
            enroll(client)
            context = client.app.state.context
            service, queue = context.require(), context.jobs
            attempts = []
            removed = []

            def stage(name, immediate=False):
                payload = {"album_id": name, "tracks": 2, "prepared_file": name, "embed_now": immediate}
                return queue.enqueue("embed-album", payload, staged=not immediate)["id"]

            def validate(payload):
                if payload["album_id"] == "unreadable":
                    raise OSError("Cannot read staged file")

            def embed(payload, progress, cancelled):
                name = payload["album_id"]
                attempts.append(name)
                if name == "single" or (name == "retry" and attempts.count(name) == 1):
                    raise ValueError("Write failed")
                return {"verified": True, "tracks": 1 if name == "partial" else 2}

            def jobs():
                return {job["id"]: job for job in queue.list()}

            def wait_for(job_id, expected):
                deadline = monotonic() + 10
                while monotonic() < deadline:
                    job = jobs()[job_id]
                    if job["state"] == expected:
                        return job
                    sleep(.05)
                self.fail((job["state"], job["error"]))

            with (
                patch.object(service, "validate_staged_album", side_effect=validate),
                patch.object(service, "embed_album", side_effect=embed),
                patch.object(service, "remove_staged_artwork", side_effect=lambda p: removed.append(p["album_id"])),
            ):
                single = stage("single", True)
                wait_for(single, "failed")
                unreadable, retry, partial, good, paused = map(stage, ["unreadable", "retry", "partial", "good", "paused"])
                queue.action("pause", paused)
                queue.action("start", kind="embed-album")
                self.assertFalse(wait_for(good, "done")["progress"].get("exited"))
                self.assertEqual(attempts, ["single", "retry", "partial", "good"])
                self.assertIn("Cannot read", jobs()[unreadable]["error"])
                self.assertIn("every track", jobs()[partial]["error"])
                self.assertEqual(removed, [])
                queue.action("retry", retry)
                queue.action("exit-errors", value=[single, retry, good, paused], kind="embed-album")
                self.assertFalse(wait_for(retry, "done")["progress"].get("exited"))
                self.assertEqual(removed, [])
                queue.action("remove-paused", value=[good, partial, paused], kind="embed-album")
                self.assertNotIn(paused, jobs())
                queue.action("exit-album", unreadable)
                self.assertEqual(removed, ["paused", "unreadable"])
                self.assertFalse(jobs()[good]["progress"].get("exited"))
                queue.action("exit-errors", value=[single, unreadable, partial], kind="embed-album")
                receipts = jobs()
                self.assertFalse(receipts[single]["progress"].get("exited"))
                self.assertEqual(receipts[partial]["state"], "failed")
                self.assertTrue(all(receipts[key]["progress"]["exited"] for key in (unreadable, partial, retry, good)))
                with self.assertRaises(ValueError):
                    queue.action("retry", partial)
                self.assertCountEqual(removed, ["paused", "unreadable", "partial", "retry", "good"])
                # All-green batches release automatically even without a browser.
                final = stage("final")
                queue.action("start", kind="embed-album")
                self.assertTrue(wait_for(final, "done")["progress"]["exited"])
                self.assertEqual(attempts[-2:], ["retry", "final"])

    def test_job_history_poll_uses_direct_json(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture(root/"music")
        store = setup(root/"v4_common", root/"music", "Compilations", 64)
        disposable_postgres(self, store)
        with TestClient(create_app(store, token=TOKEN)) as client:
            enroll(client)
            service = client.app.state.context.require()
            # Use a full PostgreSQL history window including nested job JSON,
            # an active decision and non-ASCII names. Polling must bypass the
            # recursive FastAPI encoder even for the active row.
            from contextlib import closing
            with closing(service.runtime.database.connect()) as db, db:
                db.execute("""
                    INSERT INTO web_jobs (id,kind,state,payload,progress,result)
                    SELECT 'history-' || n, 'comp',
                           CASE WHEN n=1 THEN 'waiting' ELSE 'done' END,
                           jsonb_build_object('album_id','Björk','track_keys', jsonb_build_array('track-' || n)),
                           jsonb_build_object('completed',n),
                           jsonb_build_object('items',jsonb_build_array(true,null))
                    FROM generate_series(1,200) n
                """)
            with patch("fastapi.routing.jsonable_encoder", side_effect=AssertionError("recursive encoding")), \
                 patch("webgui.workspace_database.Cursor.__iter__", side_effect=AssertionError("job cursor iteration")):
                for _ in range(3):
                    snapshot = client.get("/api/jobs").json()
                    self.assertEqual(len(snapshot), 200)
                    active = next(item for item in snapshot if item["state"] == "waiting")
                    self.assertEqual(active["payload"], {"album_id": "Björk", "track_keys": ["track-1"]})
                    self.assertEqual(active["result"]["items"], [True, None])
                    self.assertTrue(active["revision"])
                    self.assertIsInstance(active["created_at"], str)

    def test_independent_workspace(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        app = create_app(store, token=TOKEN)
        with TestClient(app) as client:
            enroll(client)
            client.headers["X-SPLINED-CSRF"] = client.get("/api/status").json()["csrf"]
            self.assertIn('id="settingsButton"', client.get("/").text)
            self.assertEqual(client.get("/local-matches").status_code, 200)
            self.assertEqual(client.get("/local-review.js").status_code, 200)
            cfg = client.get("/api/settings").json()["config"]
            rules = cfg["media_classification"]
            self.assertNotIn("sharing_enabled", rules)
            exported = client.get("/api/settings/export")
            self.assertEqual(exported.status_code, 200)
            self.assertNotIn("media_classification", exported.text)
            from webgui.media_classification_settings import import_spl
            with self.assertRaisesRegex(ValueError, "local-only field"):
                import_spl(exported.text + "\n[config.media_classification]\nversion=2\n")
            self.assertFalse(any("override" in key for key in rules["colors"]))
            rules["colors"]["comp_default"] = ["#ABCDEF"]
            reply = client.post("/api/settings", json={"config": cfg})
            self.assertEqual(reply.status_code, 200, reply.text[:160])
            app.state.context.services.refresh_index(mode="full")
            app.state.context.services.refresh_index(mode="full")
            self.assertNotIn("sqlite", str(client.get("/api/settings/contract").json()).lower())
        with TestClient(create_app(store, token=TOKEN)) as client:
            client.headers["X-SPLINED-CSRF"] = client.get("/api/status").json()["csrf"]
            self.assertEqual(client.post("/api/login", json=LOGIN).status_code, 200)
            saved = client.get("/api/settings").json()["config"]
            self.assertEqual(saved["media_classification"]["colors"]["comp_default"], ["#ABCDEF"])
        self.assertFalse((root / "v4_common/_db/sqlite").exists())

    def test_connected_media_categories_and_search(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store, _ = connected_categories(self, root)
        disposable_postgres(self, store)
        app = create_app(store, token=TOKEN, start_worker=False)
        with TestClient(app) as client:
            enroll(client)
            client.headers["X-Splined"] = "review"
            catalog = app.state.context.require().catalog
            catalog.various_artist_path = root / "music/Collections"
            catalog.soundtracks_path = root / "music/Scores"
            self.assertEqual(client.post("/refresh").json(), {"tracks": 4})

            def albums(view, query=""):
                response = client.get("/api/albums", params={"view": view, "q": query})
                self.assertEqual(response.status_code, 200)
                return {item["name"]: item["library_group"] for item in response.json()}

            both = {"Mixed Hits": "various-artists", "Cinema Hits": "soundtracks"}
            self.assertEqual(albums("albums"), both)
            self.assertEqual(albums("va-ost", "  signal and noise "), both)
            self.assertEqual(albums("albums", "cinema"), {"Cinema Hits": "soundtracks"})
            self.assertEqual(albums("fallback", "Guest"), {"Chart Hits": "fallback"})
            self.assertEqual(albums("search", "same TITLE"), {"Same title": "artist"})
            self.assertEqual(albums("albums", "%"), {})
            self.assertEqual(catalog.artist_comp_album_ids("A"), ["nd:house:1:Compilations"])
            self.assertEqual(catalog.artist_comp_report("A", ["nd:house:1:Film"], verify_tracks=False), [])
            for text in ["  signal ", "signal and noise", "Noise, Signal"]:
                response = client.get("/api/artists", params={"q": text, "include_total": True}).json()
                self.assertEqual(response["artist_total"], 1)
                self.assertEqual([row["id"] for row in response["artists"]], ["A"])
                artist = response["artists"][0]
                self.assertTrue(artist["has_albums_remaining"])
                self.assertFalse(artist["has_processing_error"])
                self.assertNotEqual(artist["status"], "incomplete")
            self.assertEqual(client.get("/api/artists?q=unrelated").json(), [])
            with patch("webgui.catalog.read_album_tags", side_effect=AssertionError("read audio tags")), \
                    patch("webgui.catalog.ID3", side_effect=AssertionError("read embedded artwork")), \
                    patch("webgui.catalog.MutagenFile", side_effect=AssertionError("opened a track")):
                overview = client.get("/api/artist/overview?id=A").json()
            self.assertTrue(overview["artist"]["navidrome_connected"])
            self.assertFalse(overview["artist"]["has_processing_error"])
            self.assertTrue(overview["artist"]["has_albums_remaining"])
            self.assertEqual(overview["artist"]["top_tracks"], ["Song"])
            self.assertEqual([album["name"] for album in overview["comp_albums"]], ["Chart Hits"])
            with catalog.connect() as db:
                db.execute("UPDATE albums SET status='error' WHERE album_key=?", ("nd:house:1:Record",))
            self.assertTrue(client.get("/api/artists").json()[0]["has_processing_error"])
            catalog.set_album_category("nd:house:1:Sampler", "fallback")
            self.assertEqual(albums("fallback", "mixed"), {"Mixed Hits": "fallback"})
            self.assertIn("nd:house:1:Sampler", catalog.artist_comp_album_ids("A"))
            catalog.set_album_category("nd:house:1:Sampler", "")
            self.assertEqual(albums("albums"), both)

    def test_animated_album_preview_survives_static_writes(self):
        from webgui.services import core

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        folder = music / "Record"
        (folder / "cover.png").unlink()
        source = folder / "cover.webp"

        def animation(color):
            data = BytesIO()
            Image.new("RGB", (600, 600), color).save(
                data, "WEBP", save_all=True, append_images=[Image.new("RGB", (600, 600), "blue")],
                duration=250, loop=0,
            )
            return data.getvalue()

        original = animation("red")
        source.write_bytes(original)
        store = setup(root / "v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        rows[0].update(albumArtistId="A", mbzAlbumId="dddddddd-dddd-4ddd-addd-dddddddddddd")
        client = self.enterContext(TestClient(create_app(store, token=TOKEN, start_worker=False)))
        enroll(client)
        context = client.app.state.context
        context.navidrome_imports.refresh(manual=True)
        service = context.require()
        service.runtime.cfg["mode"] = "write"
        catalog = service.catalog
        album_id = "nd:house:1:Record"

        def check(still=None):
            detail = catalog.album(album_id, part="preview")
            card = next(a for a in catalog.artist("A", materialize=True)["albums"] if a["id"] == album_id)
            for view in (card, detail):
                self.assertTrue(view["animated_webp"])
                self.assertEqual(view["static_cover_found"], still is not None)
                self.assertEqual(view["animated_cover"], catalog.image(source))
                self.assertEqual(view["cover"], catalog.image(still or source))
            self.assertEqual(client.get(detail["animated_cover"]).content, original)
            self.assertEqual(detail["static_cover"], catalog.image(still))
            self.assertEqual(catalog.album(album_id, part="embedded")["cover"], detail["cover"])

        check()
        first = client.get(catalog.image(source), params={"still": 1})
        self.assertEqual(first.headers["content-type"], "image/png")
        for options, side in [({"tile": "card"}, 400), ({"tile": "small"}, 160), ({"comp_preview": "thumb"}, 160)]:
            tile = client.get(catalog.image(source), params=options)
            self.assertEqual(tile.headers["content-type"], "image/jpeg")
            with Image.open(BytesIO(tile.content)) as scaled:
                self.assertEqual(scaled.size, (side, side))
        self.assertEqual(client.get(catalog.image(source)).content, original)
        self.assertFalse((folder / "cover.jpg").exists())
        still = folder / "cover.jpg"
        other = catalog.image(animation("green"))
        for preserve in (True, False):
            service.runtime.cfg["output"]["preserve_file"] = preserve
            result = service.write_cover(dict(album_id=album_id, image=catalog.image(source),
                                              upscale=True, adjustments={"Brightness": 4 if preserve else -3}))
            self.assertEqual(result["written"], ["cover.jpg"])
            self.assertGreater(result["width"], 600)
            check(still)
            saved = still.read_bytes()
            with self.assertRaisesRegex(core.SplinedError, "immutable"):
                service.write_cover(dict(album_id=album_id, image=other))
            self.assertEqual(still.read_bytes(), saved)
            self.assertEqual(source.read_bytes(), original)
        still.unlink()
        png = folder / "cover.png"
        Image.new("RGB", (900, 900), "orange").save(png)
        check(png)
        source.rename(folder / "cover-(2).webp")
        Image.new("RGB", (600, 600), "blue").save(source)
        self.assertIsNone(catalog.album(album_id)["animated_cover"])
        self.assertIsNone(next(a for a in catalog.artist("A", materialize=True)["albums"]
                               if a["id"] == album_id)["animated_cover"])

    def test_artist_batch_only_searches_missing_covers_and_verifies_green_albums(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root / "v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        release = "dddddddd-dddd-4ddd-addd-dddddddddddd"
        rows[0].update(albumArtistId="A", mbzAlbumId=release)
        first = music / "Record/track.mp3"
        (first.parent / "second.mp3").write_bytes(first.read_bytes())
        rows.append(dict(rows[0], id="Record2", path="Record/second.mp3"))
        for key in ("Lower", "Wrong", "Webp", "Broken", "Missing", "Upper", "Large", "Above", "OffSquare"):
            folder = music / key
            folder.mkdir()
            (folder / "track.mp3").write_bytes(first.read_bytes())
            rows.append(dict(rows[0], id=key+"1", albumId=key, path=key+"/track.mp3", album=key))
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        service = app.state.context.require()
        app.state.context.navidrome_imports.refresh(manual=True)
        service.runtime.cfg["mode"] = "write"
        side = service.catalog.comp_thumbnail_side
        for path in music.rglob("*.mp3"):
            size = side // 2 if path.parent.name == "Wrong" else side
            image = BytesIO()
            Image.new("RGB", (size, size), "orange").save(image, format="JPEG")
            tags = ID3(path)
            tags.setall("APIC", [APIC(mime="image/jpeg", type=3, data=image.getvalue())])
            tags.save(path)
        # Cover changes after indexing must be respected without a rescan.
        (music / "Record/cover.png").unlink()
        for key in ("Record", "Lower", "Wrong"):
            dims = (1200, 1200) if key == "Lower" else (1800, 1804)
            Image.new("RGB", dims, "red").save(music / key / "Cover.JPG")
        for key, dims in (("Upper", (2400, 2400)), ("Large", (3000, 3000)),
                          ("Above", (3800, 3800)), ("OffSquare", (2400, 3300))):
            Image.new("RGB", dims, "red").save(music / key / "cover.jpg")
        Image.new("RGB", (1800, 1800), "red").save(music / "Webp/cover.webp")
        (music / "Broken/cover.png").write_bytes(b"unreadable")

        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in music.rglob("*") if p.is_file()}

        prefix = "nd:house:1:"
        with patch.object(service.catalog, "_artist_groups", side_effect=AssertionError("full artist regroup")), \
             patch.object(service.catalog, "_artist_owner_inputs", wraps=service.catalog._artist_owner_inputs) as inputs:
            preview = service.catalog.album(prefix+"Record", part="preview")
            self.assertTrue(preview["static_cover_found"])
            self.assertIsNone(preview["embedded_meta"])
            self.assertEqual(inputs.call_args.args[1], sorted(service.catalog.navidrome_directory.owned["A"]))
        payload = dict(artist_id="A", album_ids=[prefix+r["albumId"] for r in rows])
        adapter = Mock()
        adapter.cancelled.return_value = False
        before = snapshot()
        with patch.object(service, "search_album", return_value={"candidates":[]}) as search:
            result = service.run_scan(payload, adapter)
            search.assert_called_once_with(prefix+"Missing", release_id=release,
                                           interactive_lookup=unittest.mock.ANY)
            self.assertIsNotNone(search.call_args.kwargs["interactive_lookup"])
        self.assertEqual(result["total"], 10)
        self.assertEqual(result["verified_existing"], 3)
        self.assertEqual(result["covered_pending"], 6)
        for key in ("Upper", "Large"):
            self.assertEqual(service.album_row(prefix+key)["status"], "processed")
        for key in ("Above", "OffSquare"):
            self.assertNotEqual(service.album_row(prefix+key)["status"], "processed")
        self.assertEqual(snapshot(), before)
        record = service.album_row(prefix+"Record")
        self.assertEqual(record["status"], "processed")
        self.assertEqual(record["embedded_tracks"], 2)
        self.assertEqual(record["embedded_validation_status"], "verified")
        for key in ("Lower", "Wrong", "Webp", "Broken", "Missing"):
            self.assertNotEqual(service.album_row(prefix+key)["status"], "processed")
            album = client.get("/api/album", params={"id":prefix+key}).json()
            self.assertEqual(album["cover_file_present"], key != "Missing")

    def test_connected_rechecks_only_stale_thumbnail_mismatches(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root / "v4_common", music, "Compilations", 1200)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        rows[0].update(mbzAlbumId="dddddddd-dddd-4ddd-addd-dddddddddddd")
        source = music / rows[0]["path"]
        second = source.with_name("second.mp3")
        second.write_bytes(source.read_bytes())
        rows.append(dict(rows[0], id="second", path="Record/second.mp3"))
        cover = source.with_name("cover.png")
        Image.new("RGB", (3000, 3000), "red").save(cover)

        def picture(path, size):
            picture = BytesIO()
            Image.new("RGB", size, "orange").save(picture, "JPEG")
            tags = ID3(path)
            tags.setall("APIC", [APIC(mime="image/jpeg", type=3, data=picture.getvalue())])
            tags.save(path)

        key = "nd:house:1:Record"
        with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
            enroll(client)
            imports = client.app.state.context.navidrome_imports
            imports.refresh(manual=True)
            service = client.app.state.context.require()
            self.assertEqual(service.catalog.comp_thumbnail_side, 1200)
            picture(source, (1200, 1200))
            picture(second, (1200, 1199))
            self.assertEqual(service.validate_album_embedding(key)["embedded_tracks"], 1)
            self.assertTrue(imports.restore())
            self.assertEqual(service.album_row(key)["embedded_tracks"], 1)
            with patch("webgui.services.embedded_track_artwork_bytes") as read:
                self.assertTrue(imports.restore())
                read.assert_not_called()
            # The files now agree with the configured size, but the original
            # Navidrome snapshot and its album count have not changed.
            picture(second, (1200, 1200))
            with service.catalog.connect() as db:
                db.execute("UPDATE albums SET embedded_validated_at=now()+interval '1 day' WHERE album_key=?", (key,))
            before = {path: path.read_bytes() for path in (cover, source, second)}
            imports.refresh(manual=True)
            self.assertEqual(service.album_row(key)["embedded_tracks"], 2)
            with patch("webgui.catalog.embedded_track_artwork_bytes", side_effect=AssertionError("reread")):
                self.assertTrue(imports.restore())
                overview = client.get("/api/artist/overview?id=A").json()["artist"]
                record = next(a for a in overview["albums"] if a["id"] == key)
                self.assertEqual((record["embedded"], record["embedded_validation"]), (2, "verified"))
                self.assertFalse(overview["has_embedding_issues"])
            self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_save_album_accepts_existing_front_covers_without_embedding(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store, rows = connected_categories(self, root)
        folder = root / "music/Collections/Sampler"
        cover = folder / "cover.jpg"
        Image.new("RGB", (1800, 1804), "orange").save(cover)
        first, second = folder / "track.mp3", folder / "second.mp3"
        second.write_bytes(first.read_bytes())
        rows.append(dict(rows[2], id="Sampler2", path="Collections/Sampler/second.mp3", title="Song 2"))
        disposable_postgres(self, store)
        app = create_app(store, token=TOKEN, start_worker=False)
        with TestClient(app) as client:
            enroll(client)
            client.headers["X-Splined"] = "review"
            catalog = app.state.context.require().catalog
            catalog.various_artist_path = root / "music/Collections"
            self.assertEqual(client.post("/refresh").json(), {"tracks": 5})
            album_id = "nd:house:1:Sampler"
            url = "/api/album/save-existing-artwork"
            side = catalog.comp_thumbnail_side

            def detail():
                return client.get("/api/album", params={"id": album_id}).json()

            def front(path, size, color="orange"):
                image = BytesIO()
                Image.new("RGB", (size, size), color).save(image, format="JPEG")
                tags = ID3(path)
                tags.setall("APIC", [APIC(mime="image/jpeg", type=3, data=image.getvalue())])
                tags.save(path)

            def snapshot():
                return {f.name: (f.stat().st_mtime_ns, f.read_bytes()) for f in folder.iterdir()}

            front(first, side)
            self.assertFalse(detail()["embedded_meta"]["save_existing_sha256"])
            front(second, side // 2)
            self.assertFalse(detail()["embedded_meta"]["save_existing_sha256"])
            front(second, side)
            with patch("webgui.catalog.embedded_track_artwork_bytes",
                       side_effect=AssertionError("preview read embedded artwork")), \
                 patch.object(catalog, "_artist_owner_inputs",
                              side_effect=AssertionError("unnecessary catalog scan")):
                preview = client.get("/api/album", params={"id": album_id, "part": "preview"}).json()
            self.assertIsNone(preview["embedded_meta"])
            evidence = client.get("/api/album", params={"id": album_id, "part": "embedded"}).json()
            album = detail()
            self.assertEqual(preview["cover"], album["cover"])
            self.assertEqual(evidence, {key: album[key] for key in ("id", "cover", "embedded_meta")})
            self.assertEqual(album["library_group"], "various-artists")
            target = {"album_id": album_id, "sha256": album["embedded_meta"]["save_existing_sha256"]}
            self.assertTrue(target["sha256"])
            front(second, side, "red")
            self.assertEqual(client.post(url, json=target).status_code, 400)
            front(second, side)
            self.assertEqual(client.post(url, json=dict(target, album_id="nd:house:1:Compilations")).status_code, 400)
            self.assertNotEqual(detail()["status"], "processed")
            before = snapshot()
            result = client.post(url, json=target)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["embedded"], 2)
            self.assertEqual(snapshot(), before)
            self.assertFalse(client.get("/api/jobs").json())
            self.assertEqual(client.post("/refresh").json(), {"tracks": 5})
            saved = detail()
            self.assertEqual((saved["status"], saved["embedded_validation"], saved["embedded"]),
                             ("processed", "verified", 2))
            overview = client.get("/api/artist/overview?id=A").json()["artist"]["albums"]
            visible = next(item for item in overview if item["id"] == album_id)
            self.assertEqual((visible["embedded_validation"], visible["embedded"]), ("verified", 2))
            self.assertTrue(visible["static_cover_found"])

    def test_manual_upload_completes_without_mb_or_certifying_credits(self):
        from webgui import provider_requests as providers
        from webgui.services import compilation, core
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store, _ = connected_categories(self, root)
        disposable_postgres(self, store)
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        client.headers["X-Splined"] = "review"
        self.assertEqual(client.post("/refresh").json(), {"tracks": 4})
        service = app.state.context.require()
        group = client.get("/api/artist/comp-report?id=A").json()[0]
        key = group["tracks"][0]["key"]
        payload = dict(artist_id="A", album_id=group["id"], track_keys=[key])
        path = root / "music/Collections/Charts/track.mp3"
        credits = [ARTIST, "cccccccc-cccc-4ccc-accc-cccccccccccc", "dddddddd-dddd-4ddd-addd-dddddddddddd"]
        tags = ID3(path)
        tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=["; ".join(credits)]))
        tags.save()
        original_ids = core.read_track(path).artist_mbid
        with service.catalog.connect() as db:
            db.execute("UPDATE albums SET musicbrainz_albumid=''")
        service.runtime.cfg["mode"] = "write"
        service.runtime.cfg["sources"]["cover_sources"] = ["musicbrainz"]
        http = Mock()
        image = BytesIO()
        Image.new("RGB", (600, 600), "orange").save(image, format="JPEG")
        def choose(*args, **kwargs):
            return json.dumps({"action":"webgui-embed-upload", "artwork":{"image": service.catalog.image(image.getvalue())}})
        with patch.object(service, "_navidrome_comp_match", return_value=False), \
             patch.object(service, "_comp_local_artwork_rows", return_value=[]), \
             patch.object(core, "compilation_resolve_interactive_identity",
                          return_value=compilation.DiscoveryResolution((), "MusicBrainz returned HTTP 503")), \
             patch.object(core, "read_input", side_effect=choose) as ask, \
             patch.object(core, "Http", return_value=http), \
             patch.object(providers, "musicbrainz", providers.MusicBrainzRequests()):
            result = service.run_comp(payload, Mock())
            self.assertEqual((result["installed"], result["unresolved"]), (1, 0))
            self.assertNotIn("upload_retries", result)
            http.get.assert_not_called()
            ask.assert_called_once()
            self.assertTrue(service.catalog.comp_track_status(group["id"], key)["completed"])
            self.assertEqual(core.read_track(path).artist_mbid, original_ids)
            with service.catalog.connect() as db:
                event = db.execute("SELECT * FROM compilation_track_artwork WHERE track_path=?", (str(path),)).fetchone()
                self.assertEqual(event["source_kind"], "operator-accepted-existing-artwork")
                self.assertEqual((event["recording_mbid"], event["artist_mbid"]), ("", ""))

    def test_manual_save_accepts_existing_art_without_certifying_conflicting_credits(self):
        from webgui.services import compilation, core
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store, _ = connected_categories(self, root)
        disposable_postgres(self, store)
        client = self.enterContext(TestClient(create_app(store, token=TOKEN, start_worker=False)))
        enroll(client)
        client.headers["X-Splined"] = "review"
        self.assertEqual(client.post("/refresh").json(), {"tracks": 4})
        service = client.app.state.context.require()
        group = client.get("/api/artist/comp-report?id=A").json()[0]
        key = group["tracks"][0]["key"]
        path = root / "music/Collections/Charts/track.mp3"
        image = BytesIO()
        Image.new("RGB", (service.catalog.comp_thumbnail_side,) * 2, "gold").save(image, format="JPEG")
        tags = ID3(path)
        tags.setall("APIC", [APIC(mime="image/jpeg", type=3, data=image.getvalue())])
        tags.save(path)
        original = path.read_bytes()
        with service.catalog.connect() as db:
            db.execute("UPDATE albums SET musicbrainz_albumid=''")
        target = dict(album_id=group["id"], track_key=key, sha256=hashlib.sha256(image.getvalue()).hexdigest())
        def save(accept, item=target):
            response = client.post("/api/fallback/save-existing-artwork", json={
                "artist_id": "A", "tracks": [item], "accept_existing": accept,
            })
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()[0]
        other = "cccccccc-cccc-4ccc-accc-cccccccccccc"
        with patch.object(service, "_navidrome_comp_match", return_value=False), \
             patch.object(core, "mb_headers", return_value=({}, None)), \
             patch.object(core, "compilation_credential_options", return_value=Mock()), \
             patch.object(compilation, "lookup_recording_artist_ids", return_value={other}) as lookup:
            self.assertFalse(save(True, dict(target, sha256="0"*64))["saved"])
            lookup.assert_not_called()
            self.assertFalse(save(False)["saved"])
            result = save(True)
            self.assertTrue(result["saved"] and result["operator_accepted"])
            self.assertFalse(service._comp_identity_verifier()(RECORDING, {ARTIST}))
        self.assertEqual(service.catalog.comp_track_status(group["id"], key)["status"], "green")
        with service.catalog.connect() as db:
            event = db.execute("SELECT * FROM compilation_track_artwork WHERE track_path=?", (str(path),)).fetchone()
            self.assertEqual(event["source_kind"], "operator-accepted-existing-artwork")
            self.assertFalse(event["recording_mbid"] or event["artist_mbid"])
        self.assertEqual(path.read_bytes(), original)

    def test_manual_comp_link_embeds_without_second_lookup_or_retagging(self):
        from webgui import provider_requests as providers
        from webgui.services import compilation, core
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store, _ = connected_categories(self, root)
        disposable_postgres(self, store)
        client = self.enterContext(TestClient(create_app(store, token=TOKEN, start_worker=False)))
        enroll(client)
        client.headers["X-Splined"] = "review"
        self.assertEqual(client.post("/refresh").json(), {"tracks": 4})
        service = client.app.state.context.require()
        service.runtime.cfg["mode"] = "write"
        group = client.get("/api/artist/comp-report?id=A").json()[0]
        key = group["tracks"][0]["key"]
        path = root / "music/Collections/Charts/track.mp3"
        with service.catalog.connect() as db:
            db.execute("UPDATE albums SET musicbrainz_albumid=''")
        image = BytesIO()
        Image.new("RGB", (service.catalog.comp_thumbnail_side,) * 2, "orange").save(image, format="JPEG")
        release = "cccccccc-cccc-4ccc-accc-cccccccccccc"
        http = Mock()
        edition = Mock(status_code=200)
        edition.json.return_value = {"id": release, "title": "Cover source"}
        # Only the song miss and explicit link lookup should leave the editor.
        service.runtime.cfg["sources"]["cover_sources"] = ["itunes", "musicbrainz"]
        song = Mock(status_code=200, headers={}, json=lambda: {"results": []})
        http.get.side_effect = [song, edition]
        choices = [json.dumps(dict(action="manual-advanced-search", link=f"https://musicbrainz.org/release/{release}")),
                   json.dumps(dict(action="webgui-embed-release", number=1,
                                   artwork={"image": service.catalog.image(image.getvalue())}))]
        with patch.object(service, "_navidrome_comp_match", return_value=False), \
             patch.object(service, "_comp_local_artwork_rows", return_value=[]), \
             patch.object(core, "compilation_resolve_interactive_identity",
                          return_value=compilation.DiscoveryResolution((), "unresolved")), \
             patch.object(core, "read_input", side_effect=choices), patch.object(core, "Http", return_value=http), \
             patch.object(core, "mb_headers", return_value=({}, None)), \
             patch.object(core, "compilation_credential_options", return_value=providers.MusicBrainzOptions(1, .05, 8)), \
             patch.object(providers, "musicbrainz", providers.MusicBrainzRequests()):
            result = service.run_comp(dict(artist_id="A", album_id=group["id"], track_keys=[key]), Mock())
        self.assertEqual((result["installed"], result["unresolved"]), (1, 0))
        song_call, *mb_calls = http.get.call_args_list
        self.assertEqual(song_call.args[0], "https://itunes.apple.com/search")
        self.assertEqual(song_call.kwargs["params"]["entity"], "song")
        self.assertEqual([call.args[0] for call in mb_calls], [
            f"{core.MB_BASE}/release/{release}"])
        self.assertEqual(core.read_track(path).recording_mbid, RECORDING)
        self.assertEqual(core.read_track(path).artist_mbid, ARTIST)
        self.assertEqual(service.catalog.comp_track_status(group["id"], key)["status"], "green")

    def test_save_comp_retries_only_transient_musicbrainz_failures(self):
        from webgui import provider_requests as providers
        from webgui.services import core
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store, _ = connected_categories(self, root)
        disposable_postgres(self, store)
        with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
            enroll(client)
            client.headers["X-Splined"] = "review"
            self.assertEqual(client.post("/refresh").json(), {"tracks": 4})
            service = client.app.state.context.require()
            group = client.get("/api/artist/comp-report?id=A").json()[0]
            path = root / "music/Collections/Charts/track.mp3"
            image = BytesIO()
            side = service.catalog.comp_thumbnail_side
            Image.new("RGB", (side, side), "blue").save(image, format="PNG")
            tags = ID3(path)
            tags.setall("APIC", [APIC(mime="image/png", type=3, data=image.getvalue())])
            tags.save(path)
            original = path.read_bytes()
            target = {"album_id": group["id"], "track_key": group["tracks"][0]["key"],
                      "sha256": hashlib.sha256(image.getvalue()).hexdigest()}
            with service.catalog.connect() as db:
                db.execute("UPDATE albums SET musicbrainz_albumid=''")
            options = {"retry_max": 1, "min_delay": 0.05, "recording_timeout": 8}
            (service.runtime.credentials / "musicbrainz.json").write_text(json.dumps({"options": options}))
            http = Mock()
            def credits(artist):
                response = Mock(status_code=200)
                response.json.return_value = {"id": RECORDING, "artist-credit": [{"artist": {"id": artist}}]}
                return response
            http.get.side_effect = [Mock(status_code=503, headers={}), Mock(status_code=503, headers={}),
                                    credits("cccccccc-cccc-4ccc-accc-cccccccccccc"), credits(ARTIST)]
            def save(retry, item=target):
                result = client.post("/api/fallback/save-existing-artwork", json={
                    "artist_id": "A", "tracks": [item], "musicbrainz_retry": retry,
                })
                self.assertEqual(result.status_code, 200, result.text)
                return result.json()[0]
            with patch.object(service, "_navidrome_comp_match", return_value=False), \
                 patch.object(core, "Http", return_value=http), \
                 patch.object(providers, "musicbrainz", providers.MusicBrainzRequests()):
                for retry in (False, True):
                    result = save(retry)
                    self.assertFalse(result["saved"])
                    self.assertIn("503", result["musicbrainz_retry"]["message"])
                    self.assertIn("503", result["reason"])
                changed = save(True, dict(target, sha256="0" * 64))
                self.assertFalse(changed["saved"])
                self.assertNotIn("musicbrainz_retry", changed)
                self.assertEqual(http.get.call_count, 2)
                mismatch = save(True)
                self.assertFalse(mismatch["saved"])
                self.assertNotIn("musicbrainz_retry", mismatch)
                self.assertTrue(save(False)["saved"])
                self.assertEqual(http.get.call_count, 4)
            self.assertEqual(path.read_bytes(), original)

    def test_comp_report_reads_back_verified_artwork(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store, _ = connected_categories(self, root)
        disposable_postgres(self, store)
        app = create_app(store, token=TOKEN, start_worker=False)
        with TestClient(app) as client:
            enroll(client)
            client.headers["X-Splined"] = "review"
            self.assertEqual(client.post("/refresh").json(), {"tracks": 4})
            catalog = app.state.context.require().catalog
            group = client.get("/api/artist/comp-report?id=A").json()[0]
            key = group["tracks"][0]["key"]
            path = root / "music/Collections/Charts/track.mp3"

            def status():
                response = client.get("/api/fallback/track-status", params={"id": group["id"], "key": key})
                self.assertEqual(response.status_code, 200)
                return response.json()

            def artwork(side, color):
                image = BytesIO()
                Image.new("RGB", (side, side), color).save(image, format="PNG")
                tags = ID3(path)
                tags.setall("APIC", [APIC(mime="image/png", type=3, data=image.getvalue())])
                tags.save(path)
                return hashlib.sha256(image.getvalue()).hexdigest()

            missing = status()
            self.assertEqual(missing["status"], "blue")
            self.assertIsNone(missing["thumbnail"])
            side = catalog.comp_thumbnail_side
            small = artwork(side // 2, "red")
            undersized = status()
            self.assertTrue(undersized["thumbnail"])
            self.assertEqual(undersized["save_existing_sha256"], small)
            digest = artwork(side, "blue")
            original = path.read_bytes()
            pending = status()
            self.assertFalse(pending["completed"])
            self.assertEqual(pending["save_existing_sha256"], digest)
            prefix, data = pending["thumbnail"].split(",", 1)
            self.assertEqual(prefix, "data:image/jpeg;base64")
            thumbnail = base64.b64decode(data)
            with Image.open(BytesIO(thumbnail)) as preview:
                self.assertEqual(preview.size, (80, 80))
                self.assertGreater(preview.getpixel((0, 0))[2], 240)
            self.assertEqual(path.read_bytes(), original)
            # A local album confirms this recording/artist pair. Exercise
            # the real save path, then reopen the report from PostgreSQL.
            with catalog.connect() as db:
                db.execute("UPDATE albums SET musicbrainz_albumid=? WHERE album_key=?",
                           ("cccccccc-cccc-4ccc-accc-cccccccccccc", "nd:house:1:Record"))
                db.execute("UPDATE tracks SET musicbrainz_artistid=? WHERE album_key=?",
                           (ARTIST, "nd:house:1:Record"))
            target = {"album_id": group["id"], "track_key": key, "sha256": digest}
            with patch("webgui.services.compilation.lookup_recording_artist_ids",
                       side_effect=AssertionError("unexpected remote lookup")):
                preview = client.get("/api/fallback/track", params={"id": group["id"], "key": key})
                self.assertTrue(preview.json()["image"])
                # Neither preview can stand in for the original embedded picture.
                wrong = {**target, "sha256": hashlib.sha256(thumbnail).hexdigest()}
                rejected = client.post("/api/fallback/save-existing-artwork",
                                       json={"artist_id": "A", "tracks": [wrong]})
                self.assertFalse(rejected.json()[0]["saved"])
                self.assertEqual(status()["save_existing_sha256"], digest)
                response = client.post("/api/fallback/save-existing-artwork",
                                       json={"artist_id": "A", "tracks": [target]})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()[0]["saved"])
            self.assertEqual(path.read_bytes(), original)
            verified = status()
            self.assertEqual(verified["status"], "green")
            self.assertFalse(verified["save_existing_sha256"])
            icon = client.get(verified["thumbnail"])
            self.assertEqual(icon.status_code, 200)
            self.assertEqual(icon.headers["content-type"], "image/jpeg")
            with Image.open(BytesIO(icon.content)) as opened:
                self.assertEqual(opened.size, (80, 80))
            preview = client.get("/api/fallback/track", params={"id": group["id"], "key": key}).json()
            self.assertEqual((preview["width"], preview["height"]), (side, side))
            self.assertEqual(preview["status"], "green")
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(client.get("/api/artist/comp-report?id=A").json()[0]["tracks"][0]["status"], "green")
            def fallback_evidence():
                albums = client.get("/api/albums?view=fallback").json()
                return next(a for a in albums if a["id"] == group["id"])["last_known_comp"]

            self.assertEqual(fallback_evidence(), {"complete": True, "mismatched": False})
            changed = artwork(side, "red")
            self.assertEqual(status()["status"], "purple")
            self.assertEqual(fallback_evidence(), {"complete": False, "mismatched": True})
            self.assertFalse(status()["repairable"])
            self.assertEqual(catalog.comp_track_status(group["id"], key, expected_artwork_sha256=changed)["status"], "green")
            small = artwork(side // 2, "green")
            with catalog.connect() as db:
                db.execute("UPDATE compilation_track_artwork SET outcome='embedded-replaced',artwork_sha256=? "
                           "WHERE track_path=?", (small, str(path)))
            self.assertTrue(status()["repairable"])
            with catalog.connect() as db:
                db.execute("UPDATE compilation_track_artwork SET outcome='embedded-unresolved' WHERE track_path=?", (str(path),))
            self.assertEqual(status()["status"], "blue")

    def test_save_comp_resizes_only_off_size_embedded_fronts(self):
        from webgui.services import compilation, embedded_track_artwork_bytes
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store, rows = connected_categories(self, root)
        disposable_postgres(self, store)
        original = root / "music/Collections/Charts/track.mp3"
        template = rows[1]
        paths = [original]
        for i in range(1, 4):
            path = original.with_name(f"track-{i}.mp3")
            path.write_bytes(original.read_bytes())
            rows.append(dict(template, id=f"copy-{i}", path=path.relative_to(root / "music").as_posix()))
            paths.append(path)
        keys = [template["id"], "copy-1", "copy-2", "copy-3"]
        pictures = []
        for path, side, fmt in zip(paths, [1024, 1200, 1800, 800], ["JPEG", "PNG", "PNG", "JPEG"]):
            image = BytesIO()
            Image.new("RGB", (side, side), "gold").save(image, fmt)
            pictures.append(image.getvalue())
            tags = ID3(path)
            tags.add(APIC(mime="image/" + fmt.lower(), type=3, data=pictures[-1]))
            tags.add(APIC(mime="image/jpeg", type=4, desc="Back", data=pictures[0]))
            tags.save(path)
        originals = [path.read_bytes() for path in paths]
        client = self.enterContext(TestClient(create_app(store, token=TOKEN, start_worker=False)))
        enroll(client)
        client.headers["X-Splined"] = "review"
        self.assertEqual(client.post("/refresh").json(), {"tracks": 7})
        service = client.app.state.context.require()
        catalog = service.catalog
        service.runtime.cfg["output"]["skip_save_comp_identity_verification"] = True
        album = client.get("/api/artist/comp-report?id=A").json()[0]["id"]

        def status(i):
            return catalog.comp_track_status(album, keys[i])

        def target(i):
            current = status(i)
            return dict(album_id=album, track_key=keys[i], sha256=current["save_existing_sha256"],
                        repair=current["repairable"])

        def save(items, **kwargs):
            response = client.post("/api/fallback/save-existing-artwork", json={
                "tracks": items, "accept_existing": True, **kwargs,
            })
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        service.runtime.cfg["output"]["embedded_thumbnail_size"] = 1200
        service.reload_settings()
        items = [target(i) for i in range(4)]
        self.assertTrue(all(item["sha256"] for item in items))
        service.runtime.cfg["mode"] = "read"
        self.assertFalse(save(items[:1])[0]["saved"])
        service.runtime.cfg["mode"] = "write"
        self.assertFalse(save(items[:1], musicbrainz_retry=True)[0]["saved"])
        self.assertEqual(original.read_bytes(), originals[0])
        stale = dict(items[3], sha256="0"*64)
        with patch.object(compilation, "replace_embedded_artwork", wraps=compilation.replace_embedded_artwork) as write:
            results = save([*items[:3], stale], artist_id="A")
            self.assertEqual([r["saved"] for r in results], [True, True, True, False])
            self.assertEqual([call.args[0] for call in write.call_args_list], [paths[0], paths[2]])
        self.assertEqual(paths[1].read_bytes(), originals[1])
        self.assertEqual(paths[3].read_bytes(), originals[3])
        for i in range(3):
            body = embedded_track_artwork_bytes(paths[i])
            with Image.open(BytesIO(body)) as image:
                self.assertEqual(image.size, (1200, 1200))
            if i != 1:
                self.assertTrue(results[i]["resized"])
                self.assertEqual(results[i]["artwork_sha256"], hashlib.sha256(body).hexdigest())
            self.assertEqual(ID3(paths[i])["APIC:Back"].data, pictures[0])
            self.assertEqual(ID3(paths[i])["UFID:http://musicbrainz.org"].data, RECORDING.encode())
            self.assertEqual(status(i)["status"], "green")
            self.assertFalse(status(i)["save_existing_sha256"])
        with catalog.connect() as db:
            for i in (0, 2):
                row = db.execute("SELECT file_size,file_mtime_ns FROM tracks WHERE track_key=?", (keys[i],)).fetchone()
                self.assertEqual((row["file_size"], row["file_mtime_ns"]),
                                 (paths[i].stat().st_size, paths[i].stat().st_mtime_ns))
        # A settings change makes an already verified picture repairable. Its
        # original provenance survives the resize and stale requests cannot replay it.
        service.runtime.cfg["output"]["embedded_thumbnail_size"] = 900
        service.reload_settings()
        repair = target(0)
        self.assertTrue(repair["repair"])
        self.assertFalse(save([dict(repair, repair=False)])[0]["saved"])
        self.assertEqual(status(0)["width"], 1200)
        self.assertTrue(save([repair])[0]["saved"])
        self.assertEqual((status(0)["status"], status(0)["width"]), ("green", 900))
        self.assertFalse(save([repair])[0]["saved"])
        with catalog.connect() as db:
            self.assertEqual(db.execute("SELECT source_kind FROM compilation_track_artwork WHERE track_path=?",
                                       (str(original),)).fetchone()[0], "operator-accepted-existing-artwork")
        # A writer that silently failed must never produce a green row.
        with patch.object(compilation, "replace_embedded_artwork"):
            failed = save(items[3:])[0]
            self.assertFalse(failed["saved"])
            self.assertIn("readback", failed["reason"])
        self.assertEqual(paths[3].read_bytes(), originals[3])
        self.assertEqual(status(3)["status"], "blue")
        # Changing the target size must not allow a stale Save to undo a Cover Match reset.
        with catalog.connect() as db:
            db.execute("UPDATE compilation_track_artwork SET outcome='embedded-unresolved',"
                       "source_locator='comp-cover-reset' WHERE track_path=?", (str(paths[1]),))
        self.assertTrue(status(1)["reapply_matching"])
        self.assertFalse(status(1)["save_existing_sha256"])
        self.assertFalse(save(items[1:2])[0]["saved"])
        self.assertEqual(paths[1].read_bytes(), originals[1])

    def test_shared_comp_front_cannot_be_saved_from_a_partial_report(self):
        from webgui.services import compilation, embedded_track_artwork_bytes
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store, rows = connected_categories(self, root)
        disposable_postgres(self, store)
        folder = root / "music/Collections/Charts"
        original = folder / "track.mp3"
        sibling = folder / "another.mp3"
        sibling.write_bytes(original.read_bytes())
        rows.append(dict(rows[1], id="other-credit", artist="Guest", artistId="Guest",
                         participants={"artist": [{"id": "Guest"}], "albumartist": [{"id": "Owner"}]},
                         path=sibling.relative_to(root / "music").as_posix()))
        Image.new("RGB", (1254, 1254), "gold").save(folder / "cover.png")

        def put(path, color):
            picture = BytesIO()
            Image.new("RGB", (1024, 1024), color).save(picture, "JPEG")
            tags = ID3(path)
            tags.setall("APIC", [APIC(mime="image/jpeg", type=3, data=picture.getvalue())])
            tags.save(path)
            return hashlib.sha256(picture.getvalue()).hexdigest()

        digest = put(original, "navy")
        self.assertEqual(digest, put(sibling, "navy"))
        before = [p.read_bytes() for p in (original, sibling)]
        client = self.enterContext(TestClient(create_app(store, token=TOKEN, start_worker=False)))
        enroll(client)
        client.headers["X-Splined"] = "review"
        self.assertEqual(client.post("/refresh").json(), {"tracks": 5})
        service = client.app.state.context.require()
        service.runtime.cfg["mode"] = "write"
        service.runtime.cfg["output"]["skip_save_comp_identity_verification"] = True
        service.runtime.cfg["output"]["embedded_thumbnail_size"] = 1200
        service.reload_settings()
        group = client.get("/api/artist/comp-report?id=A").json()[0]
        self.assertEqual([row["key"] for row in group["tracks"]], [rows[1]["id"]])
        target = dict(album_id=group["id"], track_key=rows[1]["id"], sha256=digest)
        other = dict(target, track_key="other-credit")
        catalog = service.catalog
        with patch.object(compilation, "replace_embedded_artwork", side_effect=AssertionError("write")), \
             patch.object(catalog, "prepare_comp_resize", side_effect=AssertionError("resize")):
            # A direct request, a single artist and the whole album must
            # all respect a repeated older cover even without a warm cache.
            for artist, selection in [("A", [target]), ("", [other]), ("", [target, other])]:
                results = service.save_existing_comp_artwork(artist, selection, accept_existing=True)
                self.assertEqual(len(results), len(selection))
                for result in results:
                    self.assertEqual(result["shared_front_sha256"], digest)
                    self.assertFalse(result["saved"] or result["album_cover_match"])
            self.assertEqual(before, [p.read_bytes() for p in (original, sibling)])
            self.assertFalse(catalog.comp_track_status(group["id"], target["track_key"])["completed"])
            # An older common cover can differ from the current physical cover.
            # Confirm the shared image again before recording a scoped reset.
            pending = dict(other, pending=True, shared=True)
            with self.assertRaises(ValueError):
                service.reset_cover_matches("", [dict(pending, shared=False)])
            self.assertEqual(service.reset_cover_matches("", [pending])["reopened"], 1)
            self.assertTrue(catalog.comp_track_status(group["id"], other["track_key"])["reapply_matching"])
            self.assertFalse(catalog.comp_track_status(group["id"], target["track_key"])["reapply_matching"])
            self.assertEqual(before, [p.read_bytes() for p in (original, sibling)])
            with self.assertRaises(ValueError):
                service.reset_cover_matches("", [pending])
        # Once the sibling changes, invalidate its old digest and allow
        # the now individual image to follow the configured resize path.
        put(sibling, "red")
        self.assertFalse(catalog.comp_track_status(group["id"], other["track_key"])["reapply_matching"])
        with self.assertRaises(ValueError):
            service.reset_cover_matches("", [dict(target, pending=True, shared=True)])
        self.assertEqual(catalog.comp_thumbnail_side, 1200)
        result = service.save_existing_comp_artwork("A", [target], accept_existing=True)[0]
        self.assertTrue(result["saved"] and result["resized"])
        front = embedded_track_artwork_bytes(original)
        with Image.open(BytesIO(front)) as saved:
            self.assertEqual(saved.size, (1200, 1200))
        # The same individual image on another artist at the preferred
        # size needs only verification. No resize, tag write or extra scan.
        tags = ID3(sibling)
        tags.setall("APIC", ID3(original).getall("APIC"))
        tags.save(sibling)
        before = sibling.read_bytes()
        other["sha256"] = hashlib.sha256(front).hexdigest()
        with patch.object(compilation, "replace_embedded_artwork", side_effect=AssertionError("write")), \
             patch.object(catalog, "prepare_comp_resize", side_effect=AssertionError("resize")), \
             patch.object(catalog, "shared_comp_fronts", side_effect=AssertionError("extra scan")):
            result = service.save_existing_comp_artwork("", [other], accept_existing=True)[0]
        self.assertTrue(result["saved"])
        self.assertFalse(result.get("resized"))
        self.assertEqual(catalog.comp_track_status(group["id"], other["track_key"])["status"], "green")
        self.assertEqual(sibling.read_bytes(), before)

    def test_comp_placeholder_precedes_saved_size_and_rejects_stale_save(self):
        from webgui.services import compilation
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store, _ = connected_categories(self, root)
        disposable_postgres(self, store)
        client = self.enterContext(TestClient(create_app(store, token=TOKEN, start_worker=False)))
        enroll(client)
        client.headers["X-Splined"] = "review"
        self.assertEqual(client.post("/refresh").json(), {"tracks": 4})
        service = client.app.state.context.require()
        service.runtime.cfg["mode"] = "write"
        service.runtime.cfg["output"]["embedded_thumbnail_size"] = 900
        service.reload_settings()
        group = client.get("/api/artist/comp-report?id=A").json()[0]
        key = group["tracks"][0]["key"]
        path = root / "music/Collections/Charts/track.mp3"
        cover = path.with_name("CoVeR.PNG")
        front = Image.new("RGB", (900, 900), "navy")
        front.paste("yellow", (220, 270, 600, 750))
        front.save(cover)
        original = cover.read_bytes()

        def status():
            return service.catalog.comp_track_status(group["id"], key)

        def embed(body, mime):
            tags = ID3(path)
            tags.setall("APIC", [APIC(mime=mime, type=3, data=body)])
            tags.save(path)
            return dict(album_id=group["id"], track_key=key, sha256=hashlib.sha256(body).hexdigest())

        self.assertFalse(status()["album_cover_match"])
        with patch.object(compilation, "replace_embedded_artwork", side_effect=AssertionError("write")), \
             patch.object(service.catalog, "prepare_comp_resize", side_effect=AssertionError("resize")), \
             patch.object(service, "_navidrome_comp_match", side_effect=AssertionError("identity lookup")):
            for side in (900, 640, 1440):
                with self.subTest(side=side):
                    encoded = BytesIO()
                    front.resize((side, side)).save(encoded, "JPEG", quality=90)
                    target = embed(original, "image/png") if side == 900 else embed(encoded.getvalue(), "image/jpeg")
                    before = path.read_bytes()
                    # A new cover can appear between opening the report and saving.
                    cover.rename(cover.with_name("alternate.png"))
                    self.assertEqual(status()["save_existing_sha256"], target["sha256"])
                    cover.with_name("alternate.png").rename(cover)
                    item = status()
                    self.assertTrue(item["album_cover_match"])
                    self.assertEqual(item["cover_match_sha256"], target["sha256"])
                    self.assertFalse(item["save_existing_sha256"] or item["repairable"] or item["reapply_matching"])
                    result = service.save_existing_comp_artwork("A", [target], accept_existing=True)[0]
                    self.assertTrue(result["album_cover_match"])
                    self.assertFalse(result["saved"] or status()["completed"])
                    self.assertEqual(service.reset_cover_matches("A", [dict(target, pending=True)])["reopened"], 1)
                    self.assertTrue(status()["reapply_matching"])
                    self.assertFalse(status()["cover_match_sha256"] or status()["save_existing_sha256"])
                    self.assertEqual(path.read_bytes(), before)
                    self.assertEqual(cover.read_bytes(), original)
        # Even very similar individual art is eligible if a detail differs.
        front.paste("red", (400, 400, 460, 460))
        other = BytesIO()
        front.save(other, "PNG")
        target = embed(other.getvalue(), "image/png")
        self.assertEqual(status()["save_existing_sha256"], target["sha256"])
        before = path.read_bytes()
        service.runtime.cfg["output"]["skip_save_comp_identity_verification"] = True
        self.assertTrue(service.save_existing_comp_artwork("", [target], accept_existing=True)[0]["saved"])
        self.assertEqual(path.read_bytes(), before)
        # A previously saved front at the old size must not become repairable
        # when it is now the folder cover.
        cover.write_bytes(other.getvalue())
        service.runtime.cfg["output"]["embedded_thumbnail_size"] = 1200
        service.reload_settings()
        item = status()
        self.assertTrue(item["album_cover_match"])
        self.assertEqual(item["cover_match_sha256"], target["sha256"])
        self.assertFalse(item["repairable"] or item["save_existing_sha256"])
        self.assertFalse(service.save_existing_comp_artwork("", [dict(target, repair=True)])[0]["saved"])
        # A different resolution of the same picture is still the album
        # cover. The saved embedded digest must remain identical on reset.
        front.resize((1500, 1500)).save(cover)
        self.assertEqual(status()["cover_match_sha256"], target["sha256"])
        self.assertEqual(service.reset_cover_matches("", [target])["reopened"], 1)
        item = status()
        self.assertTrue(item["reapply_matching"] and item["album_cover_match"])
        self.assertFalse(item["cover_match_sha256"] or item["save_existing_sha256"])
        self.assertEqual(path.read_bytes(), before)

    def test_comp_cover_match_reopens_checked_saved_and_untouched_covers(self):
        from webgui.services import core, compilation
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        template = rows.pop()
        audio = (music/template["path"]).read_bytes()
        folder = music/"Compilations"/"Jaar"
        folder.mkdir(parents=True)
        paths = [folder/f"{i}.mp3" for i in range(4)]
        for i, path in enumerate(paths):
            path.write_bytes(audio)
            rows.append(dict(template, id=f"jaar-{i}", albumId="jaar", album="Jaar",
                             path=path.relative_to(music).as_posix()))
        with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
            enroll(client)
            client.headers["X-Splined"] = "review"
            self.assertEqual(client.post("/refresh").json(), {"tracks": 5})
            service = client.app.state.context.require()
            service.runtime.cfg["output"]["skip_save_comp_identity_verification"] = True
            catalog = service.catalog
            album = "nd:house:1:jaar"
            def picture(color):
                data = BytesIO()
                Image.new("RGB", (catalog.comp_thumbnail_side,) * 2, color).save(data, "JPEG")
                return data.getvalue()

            common, distinct = picture("orange"), picture("green")
            thumb = "/api/album/thumbnail"
            with patch.object(core, "debug_log") as log:
                self.assertEqual(client.get(thumb, params={"id": "absent"}).status_code, 404)
                self.assertEqual(client.get(thumb, params={"id": album}).status_code, 404)
                Image.new("RGB", (80, 80), "red").save(folder/"cover.webp", "WEBP")
                self.assertEqual(client.get(thumb, params={"id": album}).status_code, 404)
                self.assertIn("no longer indexed", str(log.call_args_list))
                self.assertIn("No saved album cover", str(log.call_args_list))
            cover = folder/"Cover.JPG"
            cover.write_bytes(common)
            self.assertEqual(client.get(thumb, params={"id": album}).content, common)
            targets = []
            for i, path in enumerate(paths):
                body = distinct if i == 2 else common
                tags = ID3(path)
                tags.setall("APIC", [APIC(mime="image/jpeg", type=3, data=body)])
                tags.save(path)
                targets.append(dict(album_id=album, track_key=f"jaar-{i}", sha256=hashlib.sha256(body).hexdigest()))
            original = [path.read_bytes() for path in paths]
            digest = targets[0]["sha256"]

            def status(i):
                return catalog.comp_track_status(album, f"jaar-{i}")

            def save(items):
                return client.post("/api/fallback/save-existing-artwork", json={"tracks": items}).json()

            def reset(items, **options):
                return client.post("/api/fallback/reset-cover-matches",
                                   json={"tracks": items, "confirmed": True, **options})

            # Reproduce a previously verified copy by adding the identical
            # album front after the save. New saves reject that placeholder.
            cover.unlink()
            with patch.object(core, "runtime_log") as log:
                result = save(targets[:3] + [dict(targets[3], sha256="0"*64)])
            self.assertEqual([r["saved"] for r in result], [True, True, True, False])
            cover.write_bytes(common)
            self.assertFalse(result[3]["saved"])
            events = [args[1] for args, _ in log.call_args_list if args[1].startswith("comp.save.")]
            self.assertEqual(len(events), 5)
            for i, event in enumerate(events[:4]):
                self.assertIn(f"jaar-{i}", event)
                self.assertIn("outcome=saved" if i < 3 else "outcome=skipped", event)
                self.assertIn("cover_match=False", event)
                self.assertNotIn(digest, event)
                self.assertNotIn(str(folder), event)
            self.assertIn(result[3]["reason"], events[3])
            self.assertEqual(events[-1], "comp.save.done selected=4 saved=3 skipped=1")
            self.assertEqual([status(i)["cover_match_sha256"] for i in range(4)], [digest, digest, "", digest])
            self.assertEqual(reset(targets[:1], confirmed=False).status_code, 400)
            self.assertEqual(reset(targets[:1]).status_code, 403)
            service.runtime.cfg["mode"] = "write"
            # Explicitly review already-green tracks without a reset. Each
            # must reach local discovery. Skipping keeps verification intact.
            with patch.object(core, "read_input", return_value="b") as ask, \
                 patch.object(core, "compilation_resolve_interactive_identity", side_effect=AssertionError("release search")), \
                 patch.object(core, "compilation_credential_options", return_value=Mock()), \
                 patch.object(compilation, "lookup_recording_artist_ids", side_effect=AssertionError("recording lookup")):
                service.run_comp(dict(album_id=album, track_keys=["jaar-0", "jaar-1"]), Mock())
            self.assertEqual(ask.call_count, 2)
            self.assertTrue(all(call.kwargs["local_first"] for call in ask.call_args_list))
            self.assertEqual([status(i)["cover_match_sha256"] for i in range(4)], [digest, digest, "", digest])
            with catalog.connect() as db:
                progress = db.execute("SELECT * FROM compilation_album_progress WHERE album_path=?", (str(folder),)).fetchone()
                self.assertEqual((progress["completed_tracks"], progress["total_tracks"]), (3, 4))
            self.assertEqual(reset([targets[0]] * 2).status_code, 400)
            self.assertEqual(reset(targets[:3]).status_code, 400)  # same dimensions, different cover
            self.assertEqual(reset([targets[0], targets[3]]).status_code, 400)  # pending identical cover
            self.assertEqual(reset([dict(targets[3], pending=True),dict(targets[0], pending=True)]).status_code, 400)
            self.assertFalse(status(3)["reapply_matching"])
            self.assertEqual(status(0)["status"], "green")  # atomic rollback
            cover.write_bytes(distinct)
            self.assertEqual(reset(targets[:2]).status_code, 400)
            cover.write_bytes(common)
            paths[1].write_bytes(original[2])
            self.assertEqual(status(1)["status"], "purple")
            self.assertFalse(status(1)["cover_match_sha256"])
            self.assertEqual(reset(targets[:2]).status_code, 400)
            paths[1].write_bytes(original[1])
            result = reset([*targets[:2], dict(targets[3], pending=True)])
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["reopened"], 3)
            self.assertTrue(result.json()["thumbnails"][digest])
            self.assertEqual([status(i)["status"] for i in range(4)], ["blue", "blue", "green", "blue"])
            self.assertEqual([status(i)["reapply_matching"] for i in range(4)], [True, True, False, True])
            self.assertFalse(status(0)["save_existing_sha256"])
            self.assertFalse(save(targets[:1])[0]["saved"])
            self.assertTrue(status(3)["album_cover_match"])
            self.assertFalse(status(3)["save_existing_sha256"])
            self.assertEqual([path.read_bytes() for path in paths], original)
            self.assertEqual(cover.read_bytes(), common)
            with catalog.connect() as db:
                progress = db.execute("SELECT * FROM compilation_album_progress WHERE album_path=?", (str(folder),)).fetchone()
                self.assertEqual((progress["completed_tracks"], progress["status"]), (1, "incomplete"))
            paths[0].write_bytes(original[2])
            self.assertFalse(status(0)["reapply_matching"])
            self.assertTrue(save([dict(targets[0], sha256=targets[2]["sha256"])])[0]["saved"])
            self.assertEqual(status(0)["status"], "green")
            self.assertFalse(status(0)["cover_match_sha256"])

    def direct_comp_pair(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        for row, folder in zip(rows, ("Billboard", "Jaar")):
            dest = music / "Compilations" / folder / "track.mp3"
            dest.parent.mkdir()
            (music / row["path"]).rename(dest)
            row["path"] = dest.relative_to(music).as_posix()
        second = "dddddddd-dddd-4ddd-addd-dddddddddddd"
        for row, recording in zip(rows, [RECORDING, second]):
            row.update(compilation=True, mbzRecordingID=recording)
            row["participants"]["artist"] = [{"id": "A", "mbzArtistId": ARTIST}]
            # No top-level mbzArtistId on this Navidrome import.
            tags = ID3(music / row["path"])
            tags.add(UFID(owner="http://musicbrainz.org", data=recording.encode()))
            tags.save()
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        app.state.context.navidrome_imports.refresh(manual=True)
        service = app.state.context.require()
        service.runtime.cfg["mode"] = "write"
        targets = [dict(album_id="nd:house:1:Compilations", track_key="Compilations1")]
        self.assertFalse(service.comp_local_matches("", targets))
        image = BytesIO()
        Image.new("RGB", (service.catalog.comp_thumbnail_side,) * 2, "blue").save(image, "JPEG")
        payload = dict(album_id="nd:house:1:Record", track_key="Record1", image=service.catalog.image(image.getvalue()))
        return service, payload, targets, music / rows[0]["path"], music / rows[1]["path"]

    def test_direct_verified_comp_cover_is_available_in_another_report_immediately(self):
        from webgui.services import core, scan
        service, payload, targets, source, target = self.direct_comp_pair()
        original = target.read_bytes()
        prepared = service.prepare_comp_thumbnail(payload)
        with patch.object(service, "_navidrome_comp_match", return_value=True), \
                patch.object(core, "compilation_resolve_interactive_identity") as mb:
            result = service.embed_comp_track(dict(payload, prepared_id=prepared["prepared_id"],
                                                   prepared_sha256=prepared["sha256"]))
            self.assertTrue(result["completed"])
            offer, = service.comp_local_matches("", targets)
            self.assertTrue(offer["verified_comp"])
            self.assertEqual(offer["keys"], ["Compilations1"])
            choices = service._comp_local_artwork_rows(service.runtime.config_file, service.runtime.cfg,
                core.read_track(target), current_album_path=target.parent, include_artist_albums=True)
            cache = Path(self.enterContext(tempfile.TemporaryDirectory()))
            eligible, = scan._manual_emit_existing_artwork(choices, cache)
            self.assertEqual(eligible["comp_match"], "navidrome")
            indexed, = service.indexed_tracks(payload["album_id"], ["Record1"])
            self.assertFalse(indexed["musicbrainz_artistid"])
            conflict = dict(indexed, musicbrainz_artistid="cccccccc-cccc-4ccc-accc-cccccccccccc")
            self.assertIsNone(service._verified_comp_evidence(source, conflict))
            mb.assert_not_called()
        # The file's checked identities and front hash must outlive the first
        # service, even though the directory still lacks the top-level artist ID.
        saved = source.read_bytes()
        reopened = type(service)(service.runtime)
        reopened.catalog.navidrome_directory = service.catalog.navidrome_directory
        with patch.object(core.Http, "get", side_effect=AssertionError("remote check")), \
                patch.object(core, "compilation_replace_embedded", side_effect=AssertionError("rewrite")):
            offer, = reopened.comp_local_matches("", targets)
            self.assertTrue(offer["verified_comp"])
            self.assertEqual(source.read_bytes(), saved)
            with reopened.catalog.connect() as db:
                db.execute("DELETE FROM compilation_track_artwork WHERE track_path=?", (str(source),))
            # Older builds could leave the pixels present without a completion.
            self.assertFalse(reopened.comp_local_matches("", targets))
            record = dict(album_id=payload["album_id"], track_key=payload["track_key"],
                          sha256=prepared["sha256"])
            with patch.object(reopened, "_comp_identity_verifier", return_value=lambda *a, **kw: True):
                result, = reopened.save_existing_comp_artwork("", [record])
            self.assertTrue(result["saved"], result)
            self.assertEqual(source.read_bytes(), saved)
            self.assertTrue(reopened.comp_local_matches("", targets)[0]["verified_comp"])
        self.assertEqual(target.read_bytes(), original)

    def test_direct_comp_edits_keep_verified_identity_and_offer_new_front_offline(self):
        from webgui.services import core, scan
        service, payload, targets, source, target = self.direct_comp_pair()
        original = target.read_bytes()
        with patch.object(service, "_navidrome_comp_match", return_value=True):
            first = service.embed_comp_track(payload)
        self.assertTrue(first["completed"])
        previous = first["artwork_sha256"]
        replacement = BytesIO()
        Image.new("RGB", (640, 640), (125, 65, 80)).save(replacement, "PNG")
        with patch.object(core, "compilation_credential_options") as options, \
             patch.object(core, "compilation_resolve_interactive_identity", side_effect=TimeoutError) as remote, \
             patch.object(core.Http, "get", side_effect=AssertionError("Unexpected remote request")) as http:
            for changes in (dict(image=service.catalog.image(replacement.getvalue())),
                            dict(adjustments={"Exposure": -35, "Vivid Color": -90})):
                edit = dict(payload, **changes)
                prepared = service.prepare_comp_thumbnail(edit)
                result = service.embed_comp_track(dict(edit, prepared_id=prepared["prepared_id"],
                                                       prepared_sha256=prepared["sha256"]))
                self.assertTrue(result["completed"])
                self.assertNotIn("musicbrainz_retry", result)
                body = ID3(source).getall("APIC")[0].data
                digest = hashlib.sha256(body).hexdigest()
                self.assertNotEqual(digest, previous)
                self.assertEqual(digest, prepared["sha256"])
                with service.catalog.connect() as db:
                    saved = db.execute("SELECT * FROM compilation_track_artwork WHERE track_path=?",
                                       (str(source),)).fetchone()
                self.assertEqual((saved["recording_mbid"], saved["artist_mbid"], saved["artwork_sha256"],
                                  saved["outcome"]), (RECORDING, ARTIST, digest, "embedded-replaced"))
                previous = digest
                payload["image"] = service.catalog.image(body)
            reopened = type(service)(service.runtime)
            reopened.catalog.navidrome_directory = service.catalog.navidrome_directory
            offer, = reopened.comp_local_matches("", targets)
            self.assertTrue(offer["verified_comp"])
            self.assertEqual(offer["keys"], ["Compilations1"])

            def choose(results, **context):
                self.assertTrue(context["local_first"])
                item, = context["existing_rows"]
                self.assertEqual(item["comp_match"], "navidrome")
                self.assertEqual(Path(item["cover_path"]).read_bytes(), body)
                return "exit-album", None, {}

            with patch.object(scan, "_manual_choose_release", side_effect=choose) as prompt:
                reopened.run_comp(dict(album_id=targets[0]["album_id"], track_keys=offer["keys"]), Mock())
            prompt.assert_called_once()
            options.assert_not_called()
            remote.assert_not_called()
            http.assert_not_called()
        self.assertEqual(target.read_bytes(), original)

    def test_comp_local_only_credit_check_excludes_operator_and_incomplete_evidence(self):
        from webgui.services import core
        service, payload, _, source, _ = self.direct_comp_pair()
        with patch.object(service, "_navidrome_comp_match", return_value=True):
            self.assertTrue(service.embed_comp_track(payload)["completed"])
        with patch.object(core, "mb_headers") as auth, patch.object(core.Http, "get") as remote:
            def verified():
                return service._comp_identity_verifier()(RECORDING, {ARTIST}, local_only=True)

            self.assertTrue(verified())
            other = "cccccccc-cccc-4ccc-accc-cccccccccccc"
            for kind, credit in (("operator-accepted-existing-artwork", ARTIST),
                                 ("navidrome-existing-artwork", ARTIST),
                                 ("webgui-selected-artwork", other),
                                 ("webgui-selected-artwork", ARTIST + "; " + other)):
                with self.subTest(kind=kind, credit=credit), service.catalog.connect() as db:
                    db.execute("UPDATE compilation_track_artwork SET artist_mbid=?,source_kind=? WHERE track_path=?",
                               (credit, kind, str(source)))
                self.assertFalse(verified())
            auth.assert_not_called()
            remote.assert_not_called()

    def test_direct_comp_edit_requires_same_verified_front_recording_and_complete_credit(self):
        from webgui.services import core
        service, payload, targets, source, _ = self.direct_comp_pair()
        checked = Mock(identity_status="valid", artist_status="valid", recording_status="valid")
        with patch.object(core, "compilation_credential_options"), \
             patch.object(core, "compilation_resolve_interactive_identity", return_value=checked):
            first = service.embed_comp_track(payload)
        original = ID3(source).getall("APIC")[0].data
        indexed, = service.indexed_tracks(payload["album_id"], [payload["track_key"]])
        other = "cccccccc-cccc-4ccc-accc-cccccccccccc"
        with patch.object(core, "compilation_credential_options"), \
             patch.object(core, "compilation_resolve_interactive_identity", side_effect=TimeoutError) as remote:
            for changes in (dict(musicbrainz_artistid=other), dict(musicbrainz_recordingid=other)):
                self.assertIsNone(service._verified_comp_evidence(source, dict(indexed, **changes), original=original))
            remote.assert_not_called()
            for changes in (dict(artist=ARTIST + "; " + other), dict(recording=other), dict(digest="0" * 64),
                            dict(outcome="embedded-unresolved"), dict(kind="navidrome-existing-artwork"),
                            dict(kind="operator-accepted-existing-artwork")):
                with self.subTest(changes=changes):
                    with service.catalog.connect() as db:
                        db.execute("UPDATE compilation_track_artwork SET artist_mbid=?, recording_mbid=?, "
                                   "artwork_sha256=?, outcome=?, source_kind=? WHERE track_path=?",
                                   (changes.get("artist", ARTIST), changes.get("recording", RECORDING),
                                    changes.get("digest", first["artwork_sha256"]),
                                    changes.get("outcome", "embedded-replaced"),
                                    changes.get("kind", "webgui-selected-artwork"), str(source)))
                    remote.reset_mock()
                    self.assertIsNone(service._verified_comp_evidence(source, indexed, original=original))
                    remote.assert_not_called()
            self.assertFalse(service.comp_local_matches("", targets))
            result = service.embed_comp_track(payload)
            self.assertTrue(result["completed"] and result["operator_accepted"])
            self.assertFalse(service.comp_local_matches("", targets))

    def test_comp_reuses_verified_cover_across_compilations(self):
        from webgui.services import core, scan, compilation
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        second = "dddddddd-dddd-4ddd-addd-dddddddddddd"
        guest = "eeeeeeee-eeee-4eee-aeee-eeeeeeeeeeee"
        for row, recording in zip(rows, [RECORDING, second]):
            relative = "Compilations/" + row["id"] + "/track.mp3"
            path = music / relative
            path.parent.mkdir()
            (music / row["path"]).rename(path)
            row.update(path=relative, mbzRecordingID=recording, compilation=True)
            tags = ID3(path)
            tags.add(TSRC(encoding=3, text="US-ABC-20-12345"))
            tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[ARTIST+"; "+guest]))
            tags.add(UFID(owner="http://musicbrainz.org", data=recording.encode()))
            tags.save()
        source, target = [music / row["path"] for row in rows]
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        app.state.context.navidrome_imports.refresh(manual=True)
        services = app.state.context.require()
        catalog = services.catalog
        # A missing imported key no longer overrides a current live song match.
        with database.connect(store) as db:
            db.execute("UPDATE tracks SET song_key=NULL WHERE path=%s", (rows[1]["path"],))
        services.runtime.cfg["mode"] = "write"
        side = catalog.comp_thumbnail_side
        image = BytesIO()
        Image.new("RGB", (side, side), "orange").save(image, format="JPEG", quality=94)
        body = image.getvalue()
        tags = ID3(source)
        tags.add(APIC(mime="image/jpeg", type=3, data=body))
        tags.save()
        first_bytes = source.read_bytes()
        original = target.read_bytes()
        config, cfg = services.runtime.config_file, services.runtime.cfg
        self.assertTrue(core.compilation_record_application(config, cfg, core.read_track(source),
            source_kind="musicbrainz", source_locator="fixture", release_mbid=guest,
            artwork=body, outcome="embedded-replaced", authority_validated=True))

        def matches(track):
            candidates = services._comp_local_artwork_rows(config, cfg, track,
                current_album_path=target.parent, include_artist_albums=True)
            return [item for item in scan._manual_emit_existing_artwork(candidates, root) if item.get("comp_match")]

        track = core.read_track(target)
        track.isrc = "USABC2012345"
        self.assertEqual(matches(track)[0]["comp_match"], "navidrome")
        # Now withhold the live song key too. Require the original complete
        # file credits, ISRC, title and verified artwork checks below.
        rows[1]["participants"]["artist"] = []
        matched, = matches(track)
        self.assertEqual(matched["comp_match"], "isrc")
        self.assertEqual(Path(matched["cover_path"]).read_bytes(), body)
        self.assertEqual(matched["musicbrainz_albumid"], "")
        with patch.object(compilation, "lookup_recording_artist_ids", side_effect=AssertionError("remote check")):
            self.assertTrue(services._comp_identity_verifier()(RECORDING, {ARTIST, guest}))
        track.isrc = "USABC2012346"
        self.assertFalse(matches(track))
        track.isrc = None
        self.assertFalse(matches(track))
        track.recording_mbid = RECORDING
        self.assertEqual(matches(track)[0]["comp_match"], "recording")
        track = core.read_track(target)
        track.artist_mbid = ARTIST
        self.assertFalse(matches(track))
        track = core.read_track(target)
        track.title = "Song (Live)"
        self.assertFalse(matches(track))
        self.assertEqual(target.read_bytes(), original)

        shown = []
        def emit(event, **payload):
            if event == "musicbrainz_existing":
                shown[:] = payload["items"]
        def choose(prompt, **context):
            self.assertTrue(context["local_first"])
            self.assertEqual(context["options"], [])
            self.assertEqual(shown[0]["comp_match"], "isrc")
            self.assertEqual(shown[0]["title"], source.parent.name)
            self.assertEqual(target.read_bytes(), original)
            check.assert_not_called()
            image_id = catalog.image(Path(shown[0]["path"]))
            prepared = services.prepare_comp_thumbnail(dict(artist_id="A", album_id=payload["album_id"],
                track_key=rows[1]["id"], image=image_id))
            self.assertEqual(prepared["sha256"], hashlib.sha256(body).hexdigest())
            return json.dumps(dict(action="webgui-embed-existing", number=1,
                artwork={"image":image_id, "prepared_id":prepared["prepared_id"], "prepared_sha256":prepared["sha256"]}))

        payload = dict(artist_id="A", album_id="nd:house:1:Compilations", track_keys=[rows[1]["id"]])
        with patch.object(core, "emit_ui", side_effect=emit), patch.object(core, "read_input", side_effect=choose), \
             patch.object(core, "compilation_resolve_interactive_identity", side_effect=AssertionError("release search")), \
             patch.object(core, "mb_headers", return_value=({}, None)), \
             patch.object(core, "compilation_credential_options", return_value=Mock(retry_max=1, min_delay=1, recording_timeout=1)), \
             patch.object(compilation, "lookup_recording_artist_ids", return_value={ARTIST, guest}) as check:
            result = services.run_comp(payload, Mock())
        self.assertEqual(result["unresolved"], 0)
        self.assertEqual(result["installed"], 1)
        check.assert_not_called()
        self.assertEqual(source.read_bytes(), first_bytes)
        self.assertEqual(core.read_track(target).recording_mbid, second)
        self.assertEqual(ID3(target).getall("APIC")[0].data, body)
        with catalog.connect() as db:
            saved = db.execute("SELECT * FROM compilation_track_artwork WHERE track_path=?", (str(target),)).fetchone()
        # The ISRC made this a reviewable picture. The destination has a
        # different Recording ID and has not independently verified its credits.
        self.assertEqual(saved["source_kind"], "operator-accepted-existing-artwork")
        self.assertEqual((saved["recording_mbid"], saved["artist_mbid"]), ("", ""))
        self.assertFalse(saved["release_mbid"])
        self.assertEqual(saved["artwork_sha256"], hashlib.sha256(ID3(target).getall("APIC")[0].data).hexdigest())
        tags = ID3(source)
        changed = BytesIO()
        Image.new("RGB", (side, side), "blue").save(changed, format="JPEG")
        tags.setall("APIC", [APIC(mime="image/jpeg", type=3, data=changed.getvalue())])
        tags.save()
        self.assertFalse(matches(core.read_track(target)))

    def test_scheduled_scan_and_artist_queries(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store, rows = connected_categories(self, root)
        disposable_postgres(self, store)
        app = create_app(store, token=TOKEN, start_worker=False)
        with TestClient(app) as client:
            enroll(client)
            imports = app.state.context.navidrome_imports
            catalog = app.state.context.require().catalog
            self.assertEqual(imports.refresh(manual=True), 4)
            schedule = "/api/navidrome/schedule"
            self.assertEqual(client.get(schedule).json(), {"minutes": 0, "available": True})
            self.assertFalse(imports.claim_scan())
            self.assertTrue(client.post(schedule, json={"minutes": -1}).is_error)
            with patch.object(catalog, "_navidrome_call", side_effect=ValueError("offline")):
                self.assertFalse(client.get(schedule).json()["available"])
                self.assertTrue(client.post(schedule, json={"minutes": 60}).is_error)
            self.assertEqual(client.post(schedule, json={"minutes": 60}).json()["minutes"], 60)
            self.assertTrue(imports.claim_scan())
            self.assertFalse(imports.claim_scan())
            rows[0]["title"] = "New tag"
            imports.refresh(scan=True)
            self.assertIn("startScan", [call.args[1] for call in catalog._navidrome_call.call_args_list])
            self.assertEqual(catalog.navidrome_directory.albums["nd:house:1:Record"][1].title, "New tag")
            self.assertFalse(store.config_file.with_name("navidrome.jsonl").exists())
            path = root / "music/Record/track.mp3"
            before = path.read_bytes()
            art = (path.parent / "cover.png").read_bytes()
            detail = dict(id="A", name="Signal & Noise", musicBrainzId=ARTIST, coverArt="ar-A")
            with patch.object(catalog, "_navidrome_call", side_effect=[
                    {"artist": detail}, {"artistInfo2":{"biography":"<p>From Navidrome</p>"}}]) as calls, \
                    patch.object(catalog, "_navidrome_cover_response", return_value=Mock(status_code=200, content=art)), \
                    patch("webgui.catalog.discover_artist_images", side_effect=AssertionError("external search")), \
                    patch("webgui.catalog.discover_artist_profile", side_effect=AssertionError("external profile")):
                result = client.post("/api/artist/navidrome", json={"id": "A"})
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(len(result.json()["candidates"]), 1)
                self.assertEqual([(c.args[1],c.args[2]["id"]) for c in calls.call_args_list],
                                 [("getArtist","A"), ("getArtistInfo2","A")])
            query = "/api/artist/query"
            saved = client.get(query, params={"id":"A"}).json()
            self.assertEqual(saved["biography"], "From Navidrome")
            self.assertEqual(saved["mbid"], ARTIST)
            custom = {"id":"A","search_name":"Different query","search_mbid":RECORDING}
            self.assertTrue(client.post(query, json=dict(custom, search_mbid="bad")).is_error)
            self.assertEqual(client.post(query, json=custom).json()["search_name"], "Different query")
            rows[1]["title"] = "New track"
            imports.refresh(scan=True)
            catalog.navidrome_directory = None
            with patch.object(catalog, "_navidrome_call", side_effect=AssertionError("unexpected network")):
                self.assertTrue(imports.restore())
                with patch("webgui.catalog.discover_artist_images", return_value=([], [])) as discover:
                    self.assertEqual(client.post("/api/search/artist", json={"id":"A"}).status_code, 200)
                    self.assertEqual(discover.call_args.args[:2], ("Different query", RECORDING))
            self.assertEqual(catalog.navidrome_directory.artists["A"]["name"], "Signal & Noise")
            self.assertEqual(client.post(query, json={"id":"A","reset":True}).json()["search_name"], "Signal & Noise")
            self.assertEqual(client.get(schedule).json()["minutes"], 60)
            self.assertEqual(client.post(schedule, json={"minutes":0}).json()["minutes"], 0)
            self.assertFalse(imports.claim_scan())
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual((path.parent / "cover.png").read_bytes(), art)

    def test_refresh_renamed_navidrome_artist(self):
        from webgui.catalog import Catalog
        request = Catalog._navidrome_call
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture(root / "music")
        store = setup(root/"v4_common", root/"music", "Compilations", 64)
        disposable_postgres(self, store)
        artists = [dict(id="A", name="Original", roles=["artist"], musicBrainzId=ARTIST),
                   dict(id="Owner", name="Collection", roles=["albumartist"]),
                   dict(id="Guest", name="Guest", roles=["artist"])]
        rows = navidrome_api(self, store, artists=artists)
        rows[1]["participants"]["artist"] = [{"id":"A"}]
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        imports = app.state.context.navidrome_imports
        imports.refresh(manual=True)
        catalog = app.state.context.require().catalog
        self.assertEqual(catalog.artist_list("")[0][0]["albums"], 0)
        before = catalog.navidrome_directory.appearance("A")
        updated = dict(artists[0], id="B", name="New credit", coverArt="ar-B")
        calls = []
        answers = {
            ("getArtist","A"): dict(status="failed", error={"code":70}),
            ("getSong","Record1"): dict(song=dict(id="Record1",musicBrainzId=RECORDING,artists=[{"id":"Guest"},{"id":"B"}])),
            ("getSong","Compilations1"): dict(song=dict(id="Compilations1",musicBrainzId=RECORDING,artists=[{"id":"B"}])),
            ("getArtist","B"): dict(artist=updated),
            ("getArtistInfo2","B"): dict(artistInfo2={"biography":"New biography"}),
        }
        def get(url, *, params, **kwargs):
            method = url.split("/")[-1].split(".")[0]
            calls.append((method, params["id"]))
            envelope = {"status":"ok", **answers[calls[-1]]}
            return Mock(status_code=200, json=lambda: {"subsonic-response":envelope})
        def refresh():
            calls.clear()
            return client.post("/api/artist/navidrome", json={"id":"A"})
        with patch.object(catalog, "_navidrome_call", request.__get__(catalog)), \
             patch("webgui.catalog.requests.get", side_effect=get), \
             patch.object(catalog, "_navidrome_cover_response", return_value=Mock(
                 status_code=200, content=(root/"music/Record/cover.png").read_bytes())) as cover:
            answers["getArtist","A"]["error"]["code"] = 40
            self.assertIn("Check Connections", refresh().text)
            self.assertEqual(calls, [("getArtist","A")])
            answers["getArtist","A"]["error"]["code"] = 70
            answers["getSong","Compilations1"]["song"]["artists"] = [{"id":"Other"}]
            result = refresh()
            self.assertTrue(result.is_error)
            self.assertNotIn("Check Connections", result.text)
            answers["getSong","Compilations1"]["song"]["artists"] = [{"id":"B"}]
            updated["musicBrainzId"] = RECORDING
            self.assertTrue(refresh().is_error)
            self.assertEqual(catalog.artist_query("A")["name"], "Original")
            cover.assert_not_called()
            updated["musicBrainzId"] = ARTIST
            result = refresh()
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["name"], "New credit")
            self.assertEqual(len(result.json()["candidates"]), 1)
            self.assertEqual(cover.call_args.args[1], "ar-B")
            self.assertEqual(catalog.artist_query("A")["search_name"], "New credit")
            self.assertEqual(catalog.navidrome_directory.appearance("A"), before)
            self.assertTrue(imports.restore())
            self.assertEqual(catalog._navidrome_artist("A", "New credit")["id"], "B")
            self.assertEqual(refresh().status_code, 200)
            self.assertEqual(calls, [("getArtist","B"), ("getArtistInfo2","B")])
        catalog.artist_query("A", dict(search_name="My query", search_mbid=ARTIST))
        artists[0] = updated
        for row in rows:
            row.update(artistId="B", artist="New credit")
            row["participants"]["artist"][0]["id"] = "B"
        imports.refresh(manual=True)
        self.assertEqual(catalog.navidrome_directory.primary, {"B"})
        self.assertEqual(catalog.artist_query("B")["search_name"], "My query")
        self.assertEqual(catalog.artist_query("B")["biography"], "New biography")

    def test_navidrome_comp_save_after_embedding_and_legacy_duplicate_rows(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store, artists=[
            dict(id="A", name="10cc", roles=["artist"]),
            dict(id="Owner", name="Various Artists", roles=["albumartist"]),
            dict(id="Guest", name="Guest", roles=["artist"]),
        ])
        source, comp = rows
        rows.clear()
        audio = (music / comp["path"]).read_bytes()
        titles = ["Dreadlock Holiday", "Wallstreet Shuffle", "Donna",
                  "The Things We Do for Love", "I'm Not in Love"]
        for i, title in enumerate(titles):
            album = ["Jaar", "Jaar", "Jaar", "Billboard1977", "Billboard1975"][i]
            for template, key, folder in ((source, "Record", "Record"), (comp, album, f"Compilations/{album}")):
                rel = f"{folder}/{i}.mp3"
                path = music / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(audio)
                tags = ID3(path)
                tags.setall("TIT2", [TIT2(encoding=3, text=title)])
                tags.setall("TPE1", [TPE1(encoding=3, text="10cc")])
                tags.save(path)
                rows.append(dict(template, id=f"{key}-{i}", albumId=key, album=key,
                                 artist="10cc", title=title, path=rel, mbzArtistId=ARTIST))

        with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
            enroll(client)
            client.headers["X-Splined"] = "review"
            self.assertEqual(client.post("/refresh").json(), {"tracks": 10})
            service = client.app.state.context.require()
            catalog = service.catalog
            image = BytesIO()
            Image.new("RGB", (catalog.comp_thumbnail_side,) * 2, "green").save(image, "PNG")
            digest = hashlib.sha256(image.getvalue()).hexdigest()
            targets, originals = [], {}
            for row in rows[1::2]:
                album, key = "nd:house:1:" + row["albumId"], row["id"]
                path = music / row["path"]
                tags = ID3(path)
                tags.setall("APIC", [APIC(mime="image/png", type=3, data=image.getvalue())])
                tags.save(path)
                originals[path] = path.read_bytes()
                refreshed = service.hydrate_selected_tracks(album, [key])
                self.assertEqual([t["track_key"] for t in refreshed], [key])
                self.assertEqual(refreshed[0]["file_size"], path.stat().st_size)
                targets.append(dict(album_id=album, track_key=key, sha256=digest))

            def save(items):
                return client.post("/api/fallback/save-existing-artwork", json={"artist_id":"A","tracks":items})

            with patch("webgui.services.compilation.lookup_recording_artist_ids",
                       side_effect=AssertionError("unexpected MusicBrainz lookup")):
                first = save(targets[:3])
                self.assertEqual(first.status_code, 200, first.text)
                self.assertEqual([item["saved"] for item in first.json()], [True] * 3)
                # Opening one verified track in a multi-track report must not
                # re-check the other files or enumerate the album again.
                album, key = targets[1]["album_id"], targets[1]["track_key"]
                directory = catalog.navidrome_directory
                with patch.object(catalog, "fallback_tracks", side_effect=AssertionError("album scan")), \
                     patch.object(directory, "contains_track", wraps=directory.contains_track) as contains:
                    preview = catalog.fallback_track_preview(album, key)
                self.assertEqual((preview["key"], preview["title"]), (key, titles[1]))
                self.assertTrue(preview["image"])
                self.assertEqual({call.args[:2] for call in contains.call_args_list}, {(album, key)})
                with self.assertRaises(KeyError):
                    catalog.fallback_track_preview(album, targets[3]["track_key"])
                with catalog.connect() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM tracks").fetchone()[0], 10)
                    # Previously released builds inserted path keys alongside the imported IDs.
                    for target in targets[3:]:
                        item = db.execute("SELECT * FROM tracks WHERE track_key=?", (target["track_key"],)).fetchone()
                        service._upsert(db, "tracks", dict(item, track_key=item["path"]), "track_key")
                groups = service.comp_report("A")
                tracks = [t for group in groups for t in group["tracks"]]
                self.assertCountEqual([t["key"] for t in tracks], [t["track_key"] for t in targets])
                self.assertEqual(sum(t["completed"] for t in tracks), 3)
                for target in targets[3:]:
                    album = target["album_id"]
                    self.assertEqual([t["key"] for t in catalog.fallback_tracks(album)], [target["track_key"]])
                    hydrated = service.hydrate_tracks(album, refresh_embedding_stats=False)
                    self.assertEqual([t["track_key"] for t in hydrated], [target["track_key"]])
                    with self.assertRaises(KeyError):
                        catalog.fallback_track_preview(album, hydrated[0]["path"])
                    self.assertEqual(catalog.comp_track_status(album, target["track_key"])["save_existing_sha256"], digest)
                    self.assertEqual(save([dict(target, track_key=hydrated[0]["path"])]).status_code, 400)
                self.assertEqual(save([dict(targets[3], track_key="Record-3")]).status_code, 400)
                saved = save(targets[3:])
                self.assertEqual(saved.status_code, 200, saved.text)
                self.assertEqual([item["saved"] for item in saved.json()], [True, True])
            with patch("webgui.catalog.embedded_track_artwork_bytes", side_effect=AssertionError("album-wide scan")):
                self.assertTrue(catalog.album(targets[0]["album_id"])["fallback"])
                self.assertTrue(client.app.state.context.navidrome_imports.restore())
            self.assertEqual(sum(t["completed"] for g in service.comp_report("A") for t in g["tracks"]), 5)
            for path, original in originals.items():
                self.assertEqual(path.read_bytes(), original)

    def test_navidrome_save_without_musicbrainz_tags(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        for row in rows:
            row.update(mbzRecordingID="")
        # Both credited artists have a primary song in the directory.
        rows[0].update(artistId="Guest", mbzAlbumId="dddddddd-dddd-4ddd-addd-dddddddddddd")
        path = music / rows[1]["path"]
        with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
            enroll(client)
            client.headers["X-Splined"] = "review"
            side = client.app.state.context.require().catalog.comp_thumbnail_side
            image = BytesIO()
            Image.new("RGB", (side, side), "green").save(image, "PNG")
            tags = ID3(path)
            tags.delall("TXXX")
            tags.delall("UFID")
            tags.add(APIC(mime="image/png", type=3, data=image.getvalue()))
            tags.save(path)
            original = path.read_bytes()
            self.assertEqual(client.post("/refresh").status_code, 200)
            with client.app.state.context.require().catalog.connect() as db:
                db.execute("UPDATE albums SET cover_found=1,cover_path=?,embedded_tracks=track_count,"
                           "embedded_validation_status='verified',status='processed' WHERE album_key=?",
                           (str(music / "Record/cover.png"), "nd:house:1:Record"))
            target = dict(album_id="nd:house:1:Compilations", track_key="Compilations1",
                          sha256=hashlib.sha256(image.getvalue()).hexdigest())
            with patch("webgui.services.compilation.lookup_recording_artist_ids",
                       side_effect=AssertionError("unexpected MusicBrainz lookup")):
                saved = client.post("/api/fallback/save-existing-artwork", json={"artist_id":"A","tracks":[target]})
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertTrue(saved.json()[0]["saved"], saved.text)
            self.assertEqual(path.read_bytes(), original)
            # Neither reopening the report nor probing its thumbnails should
            # be necessary to get the green COMP status back on the first click.
            overview = client.get("/api/artist/overview?id=A").json()
            self.assertEqual(overview["comp_albums"][0]["tracks"][0]["status"], "green")
            with database.connect(store) as db:
                row = db.execute("SELECT * FROM splined_workspace.compilation_track_artwork").fetchone()
                self.assertEqual(row["source_kind"], "navidrome-existing-artwork")
                self.assertEqual((row["recording_mbid"],row["artist_mbid"]), ("",""))
        with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
            imports = client.app.state.context.navidrome_imports
            self.assertTrue(imports.restore())
            catalog = client.app.state.context.require().catalog
            with patch("webgui.catalog.embedded_track_artwork_bytes", side_effect=AssertionError("browse read audio")):
                listed = {item["id"]: item for item in catalog.artist_list("")[0]}
                for name in ("A", "Guest"):
                    self.assertTrue(listed[name]["all_albums_complete"], listed[name])
                    self.assertTrue(catalog.artist(name, require_eligible=True, materialize=True)["all_albums_complete"])
                    track = catalog.artist_comp_albums(name, overview=True)[0]["tracks"][0]
                    self.assertEqual(track["status"], "green")
                    self.assertTrue(track["completed"])
            # A pre-fix Save COMP could have a completion row and no cached
            # thumbnail classification. Recover it once without opening COMP.
            with catalog.connect() as db:
                db.execute("DELETE FROM cache_entries WHERE cache_type='webgui-comp-classification-v1'")
            check = catalog.comp_track_status

            def during_recovery(*args):
                self.assertFalse(imports.lock.locked())
                self.assertTrue(all(a["projection_pending"] for a in catalog.artist_list("")[0]))
                return check(*args)

            with patch.object(catalog, "comp_track_status", side_effect=during_recovery) as recovered:
                self.assertTrue(imports.restore())
                recovered.assert_called_once()
            self.assertEqual(catalog.artist_comp_albums("A")[0]["tracks"][0]["status"], "green")
            self.assertFalse(any(a["projection_pending"] for a in catalog.artist_list("")[0]))
            with patch("webgui.catalog.embedded_track_artwork_bytes") as read:
                imports.refresh(manual=True)
                read.assert_not_called()
            self.assertEqual(catalog.artist_comp_albums("A")[0]["tracks"][0]["status"], "green")
            catalog.comp_thumbnail_side = side // 2
            self.assertTrue(imports.restore())
            self.assertEqual(catalog.artist_comp_albums("A")[0]["tracks"][0]["status"], "purple")
            self.assertEqual(path.read_bytes(), original)

    def test_guest_album_credits_preserve_featured_banner(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store, rows = connected_categories(self, root)
        disposable_postgres(self, store)
        # One song on the host album also lists the guest in albumartist.
        rows[0]["participants"]["albumartist"].append({"id": "Guest"})
        rows[0]["albumArtistId"] = "A"
        rows[0]["participants"]["albumartist"][0]["id"] = "A"
        rows[0]["albumArtist"] = "Signal & Noise"
        rows[1]["artistId"] = "Guest"
        rows[1]["participants"]["artist"].reverse()
        app = create_app(store, token=TOKEN, start_worker=False)
        with TestClient(app) as client:
            enroll(client)
            imports = app.state.context.navidrome_imports
            imports.refresh(manual=True)
            for restored in (False, True):
                if restored:
                    self.assertTrue(imports.restore())
                for artist, expected in (("Guest", True), ("A", False)):
                    response = client.get("/api/artist/overview", params={"id": artist})
                    self.assertEqual(response.status_code, 200, response.text)
                    card, = [a for a in response.json()["artist"]["albums"] if a["id"] == "nd:house:1:Record"]
                    self.assertEqual(card["library_group"], "artist")
                    self.assertEqual(card["featured"], expected)
                self.assertIn("nd:house:1:Record", app.state.context.require().catalog.navidrome_directory.album_matches(
                    lambda s: s == "Guest"))

    def preferred_album_library(self, *, third_match=False):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        rows[0].update(albumArtistId="A", mbzAlbumId="dddddddd-dddd-4ddd-addd-dddddddddddd")
        rows[1].update(compilation=True)
        def add(template, key, folder, title, album):
            path = music / folder / (key + ".mp3")
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes((music / template["path"]).read_bytes())
            tags = ID3(path)
            tags.add(TIT2(encoding=3, text=title))
            tags.save()
            rows.append(dict(template, id=key, albumId=folder, album=album, title=title,
                             path=path.relative_to(music).as_posix()))
            return path

        add(rows[0], "Second1", "Second", "Song!", "Second record")
        add(rows[0], "Second2", "Second", "Another", "Second record")
        duplicate = add(rows[1], "Copy", "Compilations/Other", "Song", "Other hits")
        another = add(rows[1], "Another", "Compilations/Other", "Another", "Other hits")
        unrelated = add(rows[1], "Alternate", "Compilations/Other", "Song" if third_match else "Song (Live)", "Other hits")
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        app.state.context.navidrome_imports.refresh(manual=True)
        service = app.state.context.require()
        service.runtime.cfg["mode"] = "write"
        # One imported cover changed format and the second did not exist yet.
        (music / "Record/cover.png").unlink()
        Image.new("RGB", (180, 180), "red").save(music / "Record/cover.jpg")
        cover = music / "Second/cover.webp"
        Image.new("RGB", (180, 180), "blue").save(cover)
        first = music / rows[1]["path"]
        keys = [rows[1]["id"], "Copy", "Another"]
        self.preferred_client = client
        return service, store, keys, first, duplicate, another, unrelated, cover

    def test_owner_batch_without_release_uses_selected_album_and_configured_size(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        track = music / "Record/track.mp3"
        tags = ID3(track)
        tags.delall("TXXX")
        tags.delall("UFID")
        tags.save()
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        rows[0].update(mbzRecordingID="", albumArtistId="A")
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        app.state.context.navidrome_imports.refresh(manual=True)
        service = app.state.context.require()
        service.runtime.cfg["mode"] = "write"
        output = service.runtime.cfg["output"]
        output.update(embedded_thumbnail_size=768, upscale_below_ideal=False)
        request = dict(album_id="nd:house:1:Record", adjustments={"Clarity":25, "Brightness":40})
        before = track.read_bytes()
        for size in (512, 1260):
            pixels = BytesIO()
            Image.new("RGB", (size, size), (100, 60, 20)).save(pixels, "PNG")
            request["image"] = service.catalog.image(pixels.getvalue())
            with self.assertRaisesRegex(ValueError, "Release ID"):
                service.stage_album(request)
            with self.assertRaisesRegex(ValueError, "MusicBrainz Advanced"):
                service.stage_album(dict(request, owner_selected=True, album_choice={}))
            staged = service.stage_album(dict(request, owner_selected=True))
            self.assertEqual(staged["album_mbid"], "")
            self.assertEqual(track.read_bytes(), before)
            renamed = track.rename(track.with_name("different.mp3"))
            with self.assertRaisesRegex(ValueError, "inventory changed"):
                service.validate_staged_album(staged)
            renamed.rename(track)
            self.assertTrue(service.embed_album(staged)["verified"])
            saved = ID3(track)
            front, = saved.getall("APIC")
            self.assertEqual(set(saved.keys()), {"TIT2", "TPE1", front.HashKey})
            self.assertEqual((str(saved["TIT2"]), str(saved["TPE1"])), ("Song", "Artist"))
            self.assertEqual(hashlib.sha256(front.data).hexdigest(), staged["sha256"])
            with Image.open(BytesIO(front.data)) as thumb:
                self.assertEqual(thumb.size, (768, 768))
                self.assertGreater(thumb.getpixel((300, 300))[0], 110)
            before = track.read_bytes()

    def test_combined_preset_settings_render_and_saved_comp_pixels(self):
        from webgui import imaging
        service, _, keys, first, *_ = self.preferred_album_library()
        client = self.preferred_client
        config = client.get("/api/settings").json()["config"]
        output = config["output"]
        output.update(upscale_below_ideal=True, upscale_sharpen_percent=9, upscale_softness_percent=0,
                      upscale_contrast_percent=13, upscale_tint_percent=16, upscale_tint_color="#7228BA")
        values, tint = imaging.enhancement_output_values(output)
        filters = {"Clarity": 31, "Warm/Cool Color": -12, "Vivid Color": 42}
        preset = dict(name="Portrait Contrast 04", saved=True, active=True, filters=filters,
                      values=values, tint_color=tint)
        slots = [dict(name="Default", saved=True, values=values, tint_color=tint), preset] + [
            dict(name="Custom " + key, saved=False, values=[0]*11) for key in "BCD"]
        config.setdefault("webgui_ui", {}).setdefault("enhancement", {})["adjustment_presets"] = slots
        response = client.post("/api/settings", json={"config": config})
        self.assertEqual(response.status_code, 200, response.text[:180])
        saved = client.get("/api/settings").json()["config"]["webgui_ui"]["enhancement"]
        self.assertEqual(saved["adjustment_presets"][1], preset)
        for index in [0, 1]:
            response = client.post("/api/settings/artwork-preset", json={"index":index, "preset":slots[index]})
            self.assertEqual(response.json(), {"active":index})
            current = client.get("/api/settings").json()["config"]["webgui_ui"]["enhancement"]
            self.assertEqual([i for i, slot in enumerate(current["adjustment_presets"]) if slot["active"]], [index])
        preview = client.post("/api/settings/enhancement-preview", json=dict(output, filters=filters))
        self.assertEqual(preview.status_code, 200, preview.text[:160])
        self.assertTrue(preview.json()["image"].startswith("data:image/png;base64,"))
        service = client.app.state.context.require()
        service.runtime.cfg["mode"] = "write"
        service.runtime.cfg["output"]["embedded_thumbnail_size"] = 720
        with Image.open(Path(imaging.__file__).parent / "static/assets/enhancement-band.jpg") as sample:
            source = sample.convert("RGBA").resize((432, 432))
        data = imaging.encode(source)
        fx = dict(zip(imaging.DETAIL_FIELDS, values), **filters, _profile=True, _tint=tint)
        expected = imaging.apply_enhancement_defaults(source, output, filters)
        self.assertNotEqual(expected.tobytes(), imaging.apply_enhancement_defaults(source, output).tobytes())
        self.assertEqual(expected.tobytes(), imaging.adjusted(data, fx).tobytes())
        track = dict(album_id="nd:house:1:Compilations", track_key=keys[0],
                     image=service.catalog.image(data), upscale=True)
        for kind in ("cover", "artist", "banner", "comp"):
            with self.subTest(kind=kind):
                default = service.preview(dict(track, kind=kind), publish=False)["_body"]
                explicit = service.preview(dict(track, kind=kind, adjustments=fx), publish=False)["_body"]
                self.assertEqual(hashlib.sha256(default).digest(), hashlib.sha256(explicit).digest())
        track.update(adjustments=fx)
        prepared = client.post("/api/comp/thumbnail-preview", json=track).json()
        result = client.post("/api/comp/embed", json=dict(track, prepared_id=prepared["prepared_id"],
                                                           prepared_sha256=prepared["sha256"]))
        self.assertEqual(result.status_code, 200, result.text[:180])
        body = ID3(first).getall("APIC")[0].data
        self.assertEqual(hashlib.sha256(body).hexdigest(), prepared["sha256"])
        with Image.open(BytesIO(body)) as saved_image:
            self.assertEqual(saved_image.size, (720, 720))

    def test_comp_existing_cover_reedit_embeds_last_filtered_and_detailed_pixels(self):
        service, _, keys, first, _, _, _, _ = self.preferred_album_library()
        client = self.preferred_client
        service.runtime.cfg["output"].update(embedded_thumbnail_size=720, upscale_below_ideal=True)
        pixels = BytesIO()
        Image.new("RGB", (640, 640), (110, 50, 45)).save(pixels, "PNG")
        track = dict(album_id="nd:house:1:Compilations", track_key=keys[0],
                     image=service.catalog.image(pixels.getvalue()))
        def post(endpoint, **payload):
            response = client.post("/api/comp/"+endpoint, json=payload)
            self.assertEqual(response.status_code, 200, response.text[:200])
            return response.json()
        old = post("thumbnail-preview", **track)
        for exposure in (40, -50, 25):
            changes = dict(track, upscale=True, adjustments={"Vivid Color":-85, "Exposure":exposure})
            prepared = post("thumbnail-preview", **changes)
            self.assertNotEqual(prepared["sha256"], old["sha256"])
            post("embed", **changes, prepared_id=prepared["prepared_id"], prepared_sha256=prepared["sha256"])
            body = ID3(first).getall("APIC")[0].data
            self.assertEqual(hashlib.sha256(body).hexdigest(), prepared["sha256"])
            with Image.open(BytesIO(body)) as result:
                self.assertEqual(result.size, (720, 720))
                red, green, _ = result.getpixel((320, 320))
                self.assertLess(red - green, 30)
            old = prepared
            track["image"] = service.catalog.image(body)

    def test_caa_mpo_cover_writes_and_comp_thumbnail(self):
        import requests
        from webgui.services import core

        service, _, keys, first, copy, _, _, _ = self.preferred_album_library()
        client = self.preferred_client
        raw = BytesIO()
        Image.new("RGB", (300, 280), "red").save(
            raw, "MPO", save_all=True, append_images=[Image.new("RGB", (150, 140), "blue")])
        def fetch(*args, **kwargs):
            response = requests.Response()
            response.status_code = 200
            response.headers["Content-Type"] = "image/jpeg"
            response.raw = BytesIO(raw.getvalue())
            return response

        http = Mock()
        http.get.side_effect = fetch
        release = "2f8df4a1-0d9f-44e1-8eee-54bac9a4c132"

        def post(url, **values):
            result = client.post(url, json=values)
            self.assertEqual(result.status_code, 200, result.text[:200])
            return result.json()

        with patch.object(core, "Http", return_value=http):
            preview = post("/api/musicbrainz/artwork-preview", release_id=release)
        untouched = copy.read_bytes()
        output = service.runtime.cfg["output"]
        output["embedded_thumbnail_size"] = 1200
        with tempfile.TemporaryDirectory() as temp:
            for provider, target, suffix in (("musicbrainz", "jpeg", "jpg"), ("coverartarchive", "png", "png")):
                ref = core.Ref(provider, "front", f"https://coverartarchive.org/release/{release}/front")
                candidates, errors = core.download_candidates(http, [ref], [provider], Path(temp))
                self.assertEqual(errors, [])
                self.assertEqual(len(candidates), 1)
                candidate = candidates[0]
                self.assertEqual((candidate.format, candidate.width, candidate.height), ("png", 300, 280))
                self.assertEqual(candidate.path.read_bytes(), service.catalog.image_bytes(preview["image"]))
                source = service.catalog.image(candidate.path.read_bytes())
                output["file_formats"] = [target]
                saved = post("/api/artwork/cover", album_id="nd:house:1:Record", image=source)
                self.assertEqual(saved["file"], f"cover.{suffix}")
                with Image.open(service.runtime.music / "Record" / saved["file"]) as cover:
                    self.assertEqual(cover.format, target.upper())
                    self.assertGreater(cover.convert("RGB").getpixel((cover.width // 2, cover.height // 2))[0], 240)
            service.embed_album(dict(album_id="nd:house:1:Record", image=preview["image"]))
            album_front = ID3(service.runtime.music / "Record/track.mp3").getall("APIC")[0]
            with Image.open(BytesIO(album_front.data)) as embedded:
                self.assertEqual((embedded.format, embedded.size), ("JPEG", (1200, 1200)))
                self.assertGreater(embedded.getpixel((600, 600))[0], 240)

            track = dict(album_id="nd:house:1:Compilations", track_key=keys[0], image=source)
            before = first.read_bytes()
            prepared = post("/api/comp/thumbnail-preview", **track)
            self.assertEqual(first.read_bytes(), before)
            post("/api/comp/embed", **track, prepared_id=prepared["prepared_id"], prepared_sha256=prepared["sha256"])
            front = ID3(first).getall("APIC")[0]
            self.assertEqual(hashlib.sha256(front.data).hexdigest(), prepared["sha256"])
            with Image.open(BytesIO(front.data)) as art:
                self.assertEqual((art.format, art.size), ("JPEG", (1200, 1200)))
                self.assertGreater(art.getpixel((600, 600))[0], 240)
            self.assertEqual(copy.read_bytes(), untouched)

    def test_preferred_album_matches_whole_report(self):
        from webgui.services import core, compilation
        service, store, keys, first, duplicate, another, unrelated, cover = self.preferred_album_library()
        music, root = cover.parent.parent, store.root.parent
        before = unrelated.read_bytes()
        shown, verified = [], []
        def emit(event, **payload):
            if event == "musicbrainz_existing":
                shown[:] = payload["items"]
        def choose(prompt, **context):
            self.assertTrue(context["local_first"])
            self.assertEqual([r["title"] for r in shown], ["Same title", "Second record"])
            self.assertEqual(shown[0]["match_keys"], sorted(keys[:2]))
            self.assertEqual(shown[1]["match_keys"], sorted(keys))
            return json.dumps(dict(action="webgui-embed-matches", number=2, track_keys=keys))

        job = dict(artist_id="A", album_id="nd:house:1:Compilations", track_keys=keys[:1], comp_review_id="one")
        adapter = Mock()
        adapter.cancelled.return_value = False
        adapter.progress.side_effect = lambda value: verified.extend(value.get("comp_album_matches", [])[-1:])
        with patch.object(core, "emit_ui", side_effect=emit), patch.object(core, "read_input", side_effect=choose) as ask, \
             patch.object(core, "compilation_resolve_interactive_identity", side_effect=AssertionError("release search")), \
             patch.object(core, "compilation_credential_options", return_value=Mock()), \
             patch.object(compilation, "lookup_recording_artist_ids", side_effect=AssertionError("recording lookup")):
            result = service.run_comp(job, adapter)
            self.assertEqual(result["installed"], 3)
            self.assertEqual([item["track_key"] for item in verified], keys)
            self.assertTrue(all(item["completed"] for item in verified))
            service.run_comp(dict(job, album_id="nd:house:1:Compilations/Other", track_keys=keys[1:]), adapter)
            ask.assert_called_once()
        for path in (first, duplicate, another):
            front = ID3(path).getall("APIC")[0].data
            with Image.open(BytesIO(front)) as art:
                self.assertGreater(art.getpixel((10, 10))[2], 245)
            self.assertEqual(core.read_track(path).recording_mbid, RECORDING)
        self.assertEqual(unrelated.read_bytes(), before)
        self.assertFalse(ID3(music / "Second/Second1.mp3").getall("APIC"))
        # A later launch can still select another cover. Never expand a
        # stale or forged selection, even if another track has the same name.
        from webgui.services import scan
        local = service._comp_local_artwork_rows(store.config_file, service.runtime.cfg,
            core.read_track(first), current_album_path=first.parent, include_artist_albums=True)
        source = scan._manual_emit_existing_artwork(local, root)[1]
        saved = first.read_bytes()
        def apply(targets, verified):
            return service._embed_comp_matches("A", keys[0], source, dict(track_keys=targets,
                verified_keys=targets if verified else []), adapter, set(), [])
        with self.assertRaisesRegex(ValueError, "report changed"):
            apply(keys, False)
        with self.assertRaisesRegex(ValueError, "Choose matching"):
            apply(keys + ["Alternate"], True)
        with self.assertRaisesRegex(ValueError, "report changed"):
            service._embed_comp_matches("A", keys[0], source, dict(track_keys=keys,
                verified_keys=keys[:1]), adapter, set(), [])
        self.assertEqual(apply(keys, True), {str(first), str(duplicate), str(another)})
        Image.new("RGB", (180, 180), "yellow").save(cover)
        with self.assertRaisesRegex(ValueError, "cover changed"):
            apply(keys, True)
        self.assertEqual(first.read_bytes(), saved)

    def test_local_preferences_multiple_covers_and_verified_opt_in(self):
        from webgui.services import core
        service, store, keys, first, copy, other, alternate, cover = self.preferred_album_library()
        album = "nd:house:1:Compilations/Other"
        adapter = Mock()
        adapter.cancelled.return_value = False
        originals = [cover.parent / f"Second{i}.mp3" for i in (1, 2)]
        untouched = {p: p.read_bytes() for p in [first, alternate, cover, *originals]}
        with patch.object(core, "musicbrainz_request", side_effect=AssertionError("remote query")):
            offers = service.comp_local_matches("A", [dict(album_id=album, track_key=k) for k in keys[1:]])
            one = next(o for o in offers if o["keys"] == ["Copy"])
            two = next(o for o in offers if "Another" in o["keys"])
            a = dict(ref=one["ref"], track_keys=["Copy"])
            b = dict(ref=two["ref"], track_keys=["Another"])
            job = dict(artist_id="A", album_id=album, track_keys=keys[1:], local_matches=[a, b])
            with patch.object(service, "refresh_comp_track_baseline", wraps=service.refresh_comp_track_baseline) as refresh:
                result = service.run_comp(job, adapter)
                self.assertEqual(refresh.call_count, 1)
            self.assertEqual(result, dict(installed=2, verified=2, originals=0))
            saved = ID3(copy).getall("APIC")[0].data
            self.assertNotEqual(saved, ID3(other).getall("APIC")[0].data)
            # The second track became verified. Reject the whole selection
            # before installing a different cover on the first track.
            a.update(ref=two["ref"], verified_keys=["Copy"])
            with self.assertRaisesRegex(ValueError, "report changed"):
                service.run_comp(job, adapter)
            self.assertEqual(ID3(copy).getall("APIC")[0].data, saved)
            job.update(track_keys=["Copy"], local_matches=[a])
            self.assertEqual(service.run_comp(job, adapter)["verified"], 1)
            self.assertEqual(ID3(copy).getall("APIC")[0].data, ID3(other).getall("APIC")[0].data)
            for path, data in untouched.items():
                self.assertEqual(path.read_bytes(), data)

    def test_local_match_rechecks_targets_and_continues_after_changed_recording(self):
        from webgui.services import core
        service, _, keys, _, copy, other, _, cover = self.preferred_album_library()
        album = "nd:house:1:Compilations/Other"
        targets = [dict(album_id=album, track_key=k) for k in keys[1:]]
        source = next(item for item in service.comp_local_matches("", targets) if item["title"] == "Second record")
        choice = dict(ref=source["ref"], track_keys=keys[1:], original_keys=["Second1"], confirm_originals=True)
        job = dict(album_id=album, track_keys=keys[1:], local_matches=[choice])
        # A file changes after the picker has been displayed. The live rows
        # still match one another, but no longer describe this destination.
        tags = ID3(copy)
        tags.add(UFID(owner="http://musicbrainz.org", data=b"cccccccc-cccc-4ccc-accc-cccccccccccc"))
        tags.save()
        original = cover.parent / "Second1.mp3"
        before = copy.read_bytes(), original.read_bytes()
        adapter = Mock()
        adapter.cancelled.return_value = False
        with patch.object(core, "debug_log") as log:
            self.assertEqual(service.comp_local_matches("", targets, count_only=True), dict(keys=["Another"]))
            self.assertEqual([item["keys"] for item in service.comp_local_matches("A", targets)], [["Another"]])
            self.assertEqual(service.run_comp(job, adapter),
                             dict(installed=1, originals=0, verified=1, unresolved=1))
            self.assertTrue(any("reason=recording" in str(call) for call in log.call_args_list))
        self.assertEqual((copy.read_bytes(), original.read_bytes()), before)
        self.assertTrue(ID3(other).getall("APIC"))
        progress = adapter.progress.call_args.args[0]
        self.assertEqual([item["track_key"] for item in progress["comp_album_matches"]], ["Another"])
        self.assertEqual((progress["completed"], progress["total"]), (1, 2))

    def test_local_match_flushes_partial_progress_before_failure(self):
        service, _, keys, _, _, _, alternate, _ = self.preferred_album_library(third_match=True)
        album = "nd:house:1:Compilations/Other"
        selected = [*keys[1:], "Alternate"]
        targets = [dict(album_id=album, track_key=k) for k in selected]
        source = next(item for item in service.comp_local_matches("", targets) if item["title"] == "Second record")
        choice = dict(ref=source["ref"], track_keys=selected)
        job = dict(album_id=album, track_keys=selected, local_matches=[choice])
        adapter = Mock()
        adapter.cancelled.return_value = False
        write = service._write_comp_track

        def fail_last(payload, *args, **kwargs):
            if payload["track_key"] == "Alternate":
                raise OSError("write failed")
            return write(payload, *args, **kwargs)

        with patch.object(service, "_write_comp_track", side_effect=fail_last):
            with self.assertRaisesRegex(OSError, "write failed"):
                service.run_comp(job, adapter)
        progress = adapter.progress.call_args.args[0]
        self.assertEqual([item["track_key"] for item in progress["comp_album_matches"]], keys[1:])
        self.assertFalse(ID3(alternate).getall("APIC"))

    def test_comp_matching_webp_stills_preserve_source(self):
        service, _, keys, _, copy, _, _, cover = self.preferred_album_library()
        first = Image.new("RGB", (1600, 1200), "red")
        first.save(cover, format="WEBP", save_all=True, lossless=True, duration=100, loop=0,
                   append_images=[Image.new("RGB", first.size, "blue")])
        original, audio = cover.read_bytes(), copy.read_bytes()
        client = self.preferred_client
        targets = [dict(album_id="nd:house:1:Compilations/Other", track_key=k) for k in keys[1:]]
        offers = client.post("/api/comp/local-matches", json={"tracks": targets}).json()
        second = next(item for item in offers if item["title"] == "Second record")
        self.assertEqual(second["keys"], sorted(keys[1:]))
        self.assertEqual((second["width"], second["height"]), first.size)
        self.assertEqual(service.catalog.image_source(second["image"]), cover)
        for url in (second["image"], service.catalog.image(original)):
            for mode, size in (("thumb", (160, 120)), ("large", (1200, 900))):
                response = client.get(url, params={"comp_preview": mode})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["content-type"], "image/jpeg")
                with Image.open(BytesIO(response.content)) as opened:
                    self.assertEqual(opened.size, size)
                    self.assertEqual(getattr(opened, "n_frames", 1), 1)
                    self.assertGreater(opened.getpixel((0, 0))[0], 240)
            self.assertEqual(client.get(url).content, original)
        with patch("webgui.server.comp_preview_jpeg", return_value=None):
            failed = client.get(second["image"], params={"comp_preview": "thumb"})
            self.assertEqual(failed.status_code, 404)
            self.assertNotIn(b"WEBP", failed.content)
        self.assertEqual((cover.read_bytes(), copy.read_bytes()), (original, audio))

    def test_report_local_scan_and_confirmed_original_subset(self):
        from webgui.services import core
        service, store, keys, first, copy, other, alternate, cover = self.preferred_album_library()
        album = "nd:house:1:Compilations/Other"
        targets = [dict(album_id=album, track_key=k) for k in [*keys[1:], "Alternate"]]
        adapter = Mock()
        adapter.cancelled.return_value = False
        src, sibling = [cover.parent / f"Second{i}.mp3" for i in (1, 2)]
        initial = {file: file.read_bytes() for file in (first, copy, other, alternate, src, sibling, cover)}
        with patch.object(core, "musicbrainz_request", side_effect=AssertionError("remote query")):
            client = self.preferred_client
            response = client.post("/api/comp/local-matches", json={"tracks": targets})
            self.assertEqual(response.status_code, 200, response.text[:250])
            offers = response.json()
            self.assertEqual(len(offers), 2)
            second = next(item for item in offers if item["title"] == "Second record")
            self.assertEqual(second["keys"], sorted(keys[1:]))
            self.assertTrue(second["album_artist"])
            self.assertIsNone(second["preview_track"])
            self.assertEqual((second["width"], second["height"]), (180, 180))
            self.assertEqual(second["side"], service.runtime.cfg["output"]["embedded_thumbnail_size"])
            self.assertEqual({item["key"] for item in second["originals"]}, {"Second1", "Second2"})
            self.assertFalse(any("Alternate" in item["keys"] for item in offers))
            artist = service.comp_local_matches("A", [*targets, dict(album_id="nd:house:1:Compilations", track_key=keys[0])])
            self.assertEqual(next(i for i in artist if i["ref"] == second["ref"])["keys"], sorted(keys))
            self.assertTrue(all(path.read_bytes() == data for path, data in initial.items()))
            choice = dict(track_keys=["Copy"], ref=second["ref"], original_keys=["Second1"])
            job = dict(album_id=album, track_keys=["Copy"], local_matches=[choice])
            with patch.object(client.app.state.context, "jobs") as queue:
                enqueue = queue.enqueue_comp_batch
                enqueue.return_value = {"id": "batch"}
                response = client.post("/api/jobs/comp-batch", json={"artist_id": "A", "groups": [job]})
                self.assertEqual(response.status_code, 200, response.text[:250])
                self.assertEqual(enqueue.call_args.args[0][0]["local_matches"], [choice])
            with self.assertRaisesRegex(ValueError, "Confirm"):
                service.run_comp(job, adapter)
            choice.update(confirm_originals=True, original_keys=["Second2"])
            with self.assertRaisesRegex(ValueError, "original"):
                service.run_comp(job, adapter)
            self.assertEqual(copy.read_bytes(), initial[copy])
            choice.update(original_keys=["Second1"])
            result = service.run_comp(job, adapter)
            self.assertEqual(result, dict(installed=1, verified=1, originals=1))
            self.assertEqual(ID3(src).getall("APIC")[0].data, ID3(copy).getall("APIC")[0].data)
            for file in (first, alternate, sibling, other, cover):
                self.assertEqual(file.read_bytes(), initial[file])
            refreshed = service.comp_local_matches("", [dict(album_id="nd:house:1:Compilations", track_key=keys[0])])
            saved = next(o for o in refreshed if o["verified_comp"] and not o["originals"])
            self.assertEqual(saved["preview_track"], dict(album_id=album, key="Copy"))
            self.assertTrue(saved["album_artist"])
            with self.assertRaisesRegex(ValueError, "report changed"):
                service.run_comp(job, adapter)
            choice.update(track_keys=["Another"], original_keys=[])
            job.update(track_keys=["Another"])
            Image.new("RGB", (180, 180), "yellow").save(cover)
            with self.assertRaisesRegex(ValueError, "cover or song changed"):
                service.run_comp(job, adapter)
            self.assertEqual(other.read_bytes(), initial[other])

    def test_album_report_preferences_are_confined_and_verified_by_song(self):
        from webgui.services import core, scan, compilation
        service, store, keys, first, duplicate, another, unrelated, cover = self.preferred_album_library()
        report = "nd:house:1:Compilations/Other"
        job = dict(album_id=report, track_keys=keys[1:])
        adapter = Mock()
        adapter.cancelled.return_value = False
        shown = []
        def emit(event, **payload):
            if event == "musicbrainz_existing":
                shown[:] = payload["items"]
        def offered(track):
            local = service._comp_local_artwork_rows(store.config_file, service.runtime.cfg,
                core.read_track(track), current_album_path=track.parent, include_artist_albums=True)
            with patch.object(core, "emit_ui", side_effect=emit):
                return scan._manual_emit_existing_artwork(local, store.root.parent)
        def apply(source, selected, approved):
            return service._embed_comp_matches("", "Copy", source, dict(track_keys=selected,
                verified_keys=approved), adapter, set(), [], report_album_id=report)

        before = [path.read_bytes() for path in (first, unrelated)]
        album = offered(duplicate)[1]
        with self.assertRaisesRegex(ValueError, "report changed"):
            apply(album, keys, keys)
        def choose(prompt, **context):
            self.assertTrue(context["local_first"])
            self.assertEqual(shown[1]["title"], "Second record")
            return json.dumps(dict(action="webgui-embed-matches", number=2, track_keys=keys[1:]))
        with patch.object(core, "emit_ui", side_effect=emit), patch.object(core, "read_input", side_effect=choose) as ask, \
             patch.object(core, "compilation_resolve_interactive_identity", side_effect=AssertionError("release search")), \
             patch.object(core, "compilation_credential_options", return_value=Mock()), \
             patch.object(compilation, "lookup_recording_artist_ids", side_effect=AssertionError("recording lookup")):
            self.assertEqual(service.run_comp(job, adapter)["installed"], 2)
            ask.assert_called_once()
        self.assertEqual([path.read_bytes() for path in (first, unrelated)], before)
        self.assertEqual({r["key"] for r in service.catalog.fallback_tracks(report) if r["completed"]}, set(keys[1:]))
        with self.assertRaisesRegex(ValueError, "report changed"):
            apply(album, keys[1:], ["Copy"])

        # A different compilation has a verified red cover for Song, never Another.
        blue = another.read_bytes()
        service._embed_comp_matches("", keys[0], offered(first)[0], dict(track_keys=keys[:1]),
            adapter, set(), [], report_album_id="nd:house:1:Compilations")
        sources = offered(duplicate)
        verified = next(i for i, item in enumerate(shown) if item["verified_comp"])
        self.assertTrue(shown[verified]["album_ref"])
        self.assertEqual(shown[verified]["match_keys"], ["Copy"])
        source = sources[verified]
        with self.assertRaisesRegex(ValueError, "Choose matching"):
            apply(source, keys[1:], keys[1:])
        with self.assertRaisesRegex(ValueError, "report changed"):
            apply(source, ["Copy"], [])
        self.assertEqual(apply(source, ["Copy"], ["Copy"]), {str(duplicate)})
        self.assertEqual(ID3(duplicate).getall("APIC")[0].data, ID3(first).getall("APIC")[0].data)
        self.assertEqual(another.read_bytes(), blue)
        saved = duplicate.read_bytes()
        first.write_bytes(before[0])
        with self.assertRaisesRegex(ValueError, "cover changed"):
            apply(source, ["Copy"], ["Copy"])
        self.assertEqual(duplicate.read_bytes(), saved)

    def test_comp_review_restored_pre_duration_inventory(self):
        from webgui.services import core, scan
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        rows[0].update(duration=329.98, mbzRecordingID="cccccccc-cccc-4ccc-accc-cccccccccccc",
                       albumArtistId="A", mbzAlbumId="dddddddd-dddd-4ddd-addd-dddddddddddd")
        rows[1].update(duration=330.06, compilation=True)
        app = create_app(store, token=TOKEN, start_worker=False)
        with TestClient(app) as client:
            enroll(client)
            service = app.state.context.require()
            imports = app.state.context.navidrome_imports
            imports.refresh(manual=True)
            with database.connect(store) as db:
                db.execute("""UPDATE tracks SET participants=(participants::jsonb - 'duration')::text,
                           song_key=CASE WHEN compilation=1 THEN NULL ELSE 'duration-key' END""")
                db.execute("ALTER INDEX navidrome_song_title RENAME TO navidrome_song")
                database.initialize(db, settings(store)["installation"])
            with patch.object(imports, "refresh", side_effect=AssertionError("reimport")):
                self.assertTrue(imports.restore())
                self.assertTrue(imports.restore())
            path = music / rows[1]["path"]
            track = core.read_track(path)
            with patch.object(core, "compilation_resolve_interactive_identity",
                              side_effect=AssertionError("unexpected MusicBrainz request")), \
                    patch.object(scan, "_manual_choose_release", return_value=("exit-album", None, {})) as choose:
                for _ in range(2):
                    scan.run_manual_compilation_album(
                        core.AlbumDir(path.parent, [path]), [track], http=Mock(), config_file=store.config_file,
                        cfg={"mode": "read"}, sources=[], cache=root, format_order=[], summary=core.Summary(),
                        api_queried=set(), unresolved_items=[], state={"mb_options": Mock()},
                        target_track_paths={str(path)}, local_artwork_lookup=service._comp_local_artwork_rows,
                        selected_artist_name="Artist", selected_artist_id=ARTIST, musicbrainz_results_first=True)
                    self.assertTrue(choose.call_args.kwargs["local_first"])
                    first = choose.call_args.kwargs["existing_rows"][0]
                    self.assertEqual(first["comp_match"], "navidrome")
                    self.assertEqual(Path(first["cover_path"]), music / "Record/cover.png")
                self.assertEqual(choose.call_count, 2)

    def test_pending_comp_front_requires_independent_matching_artwork(self):
        from webgui.services import core, imaging
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root / "v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        artists = [dict(id="A", name="Artist", roles=["artist", "albumartist"], musicBrainzId=ARTIST),
                   dict(id="Owner", name="Various Artists", roles=["albumartist"], musicBrainzId=RECORDING)]
        rows = navidrome_api(self, store, artists=artists)
        release = "eeeeeeee-eeee-4eee-aeee-eeeeeeeeeeee"
        rows[0].update(albumArtistId="A", mbzAlbumId=release)
        for row in rows:
            row["participants"] = {"artist": [{"id": "A", "name": "Artist"}],
                                   "albumartist": [{"id": row["albumArtistId"]}]}
        target = music / rows[1]["path"]
        for key in ("Pending", "Saved", "Another"):
            path = music / "Compilations" / key / "track.mp3"
            path.parent.mkdir()
            path.write_bytes(target.read_bytes())
            rows.append(dict(rows[1], id=key, albumId=key, album=key, path=path.relative_to(music).as_posix()))
        pending, saved, another = [music / row["path"] for row in rows[2:]]
        album = music / "Record/cover.png"
        folder = pending.parent / "cover.png"
        Image.new("RGB", (80, 80), "blue").save(folder)
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        context = app.state.context
        service = context.require()
        service.runtime.cfg["mode"] = "write"
        side = service.catalog.comp_thumbnail_side
        with Image.open(album) as image:
            pixels = imaging.encode(imaging.prepare_embedded_thumbnail(image, side), "jpeg")
        wrong = imaging.encode(Image.new("RGB", (side, side), "purple"), "jpeg")

        def front(path, body):
            tags = ID3(path)
            tags.setall("APIC", [APIC(mime="image/jpeg", type=3, data=body)])
            tags.save(path)

        front(pending, wrong)
        context.navidrome_imports.refresh(manual=True)
        dest = dict(album_id="nd:house:1:Compilations", track_key="Compilations1")
        other = dict(album_id="nd:house:1:Another", track_key="Another")

        def offers():
            return [r for r in service.comp_local_matches("", [dest]) if r["corroborated"]]

        def individual():
            return [r for r in service._comp_local_artwork_rows(
                store.config_file, {}, core.read_track(target), current_album_path=target.parent,
                include_artist_albums=True) if r.get("corroborated")]

        def save_reference(kind):
            self.assertTrue(core.compilation_record_application(
                store.config_file, service.runtime.cfg, core.read_track(saved), source_kind=kind,
                source_locator="fixture", release_mbid=release, artwork=pixels,
                outcome="embedded-replaced", authority_validated=True))

        with patch.object(core.Http, "get", side_effect=AssertionError("unexpected remote request")):
            self.assertFalse(offers())  # Right recording and credits, wrong picture.
            self.assertFalse(individual())
            front(pending, pixels)
            before = [p.read_bytes() for p in (pending, target, another)]
            offer, = offers()
            self.assertFalse(offer["verified_comp"])
            self.assertIsNone(offer["preview_track"])
            for size in ("thumb", "large"):
                preview = client.get(offer["image"], params={"comp_preview": size})
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(preview.headers["content-type"], "image/jpeg")
            self.assertEqual(individual()[0]["source_track_key"], "Pending")
            both = service.comp_local_matches("A", [dest, other])
            self.assertEqual(next(r["keys"] for r in both if r["corroborated"]), ["Another", "Compilations1"])
            for artist_id, targets in (("", [dest]), ("A", [dest, other])):
                count = client.post("/api/comp/local-matches", json=dict(
                    tracks=targets, artist_id=artist_id, count_only=True))
                self.assertEqual(count.json(), {"keys": sorted(t["track_key"] for t in targets)})
            self.assertEqual([p.read_bytes() for p in (pending, target, another)], before)
            self.assertFalse(service.catalog.comp_track_status("nd:house:1:Pending", "Pending")["completed"])
            folder.write_bytes(pixels)
            self.assertFalse(offers())
            Image.new("RGB", (80, 80), "blue").save(folder)
            for field in ("recording_mbid", "artist_mbid"):
                read = core.read_track

                def conflicting(path):
                    item = read(path)
                    if path == pending:
                        setattr(item, field, release)
                    return item

                with patch.object(core, "read_track", side_effect=conflicting):
                    self.assertFalse(offers())
            # The same embedded image on two unfinished copies cannot bootstrap trust.
            album.unlink()
            front(saved, pixels)
            self.assertFalse(offers())
            front(another, pixels)
            save_reference("operator-accepted-existing-artwork")
            self.assertFalse(offers())
            save_reference("musicbrainz")
            self.assertTrue(any(r["ref"] == offer["ref"] for r in offers()))
            front(saved, wrong)
            self.assertFalse(offers())
            adapter = Mock()
            adapter.cancelled.return_value = False
            keys = [dest["track_key"]]
            job = dict(album_id=dest["album_id"], track_keys=keys,
                       local_matches=[dict(track_keys=keys, ref=offer["ref"])])
            with self.assertRaisesRegex(ValueError, "changed"):
                service.run_comp(job, adapter)
            self.assertEqual(target.read_bytes(), before[1])
            front(saved, pixels)
            self.assertEqual(service.run_comp(job, adapter)["installed"], 1)
            self.assertEqual(ID3(target).getall("APIC")[0].data, pixels)
            self.assertEqual(pending.read_bytes(), before[0])
            self.assertFalse(service.catalog.comp_track_status("nd:house:1:Pending", "Pending")["completed"])

    def test_live_comp_count_and_song_search_before_musicbrainz(self):
        from contextlib import nullcontext
        from webgui.services import core, scan
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root / "v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        rows[1]["duration"] = 240
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        service = app.state.context.require()
        service.runtime.cfg["mode"] = "write"
        app.state.context.navidrome_imports.refresh(manual=True)
        service.runtime.cfg["sources"]["cover_sources"] = ["itunes"]
        album, key = "nd:house:1:Compilations", "Compilations1"
        targets = [dict(album_id=album, track_key=key)]
        job = dict(album_id=album, track_keys=[key])
        path = music / rows[1]["path"]
        original = path.read_bytes()
        calls = []
        output = BytesIO()
        Image.new("RGB", (1800, 1800), "navy").save(output, "JPEG")

        def get(url, **kwargs):
            if url == "https://itunes.apple.com/search":
                params = kwargs["params"]
                calls.append(params["country"])
                self.assertEqual((params["term"], params["entity"], params["limit"]), ("Artist Song", "song", 50))
                hit = dict(kind="song", artistName="Artist", trackName="Song", collectionId=123,
                           collectionName="New record", trackTimeMillis=250000,
                           artworkUrl100="https://is1-ssl.mzstatic.com/image/100x100bb.jpg")
                hits = [dict(hit, collectionId=n, collectionName="New record " + str(n),
                             artworkUrl100=f"https://is1-ssl.mzstatic.com/image/{n}/100x100bb.jpg")
                        for n in range(1, 13)]
                hits.append(dict(hits[0], collectionId=13, collectionName="Shared picture"))
                hits.append(dict(hit, collectionId=14, collectionName="No picture", artworkUrl100=""))
                return Mock(status_code=200, headers={}, json=lambda: {"results": hits})
            self.assertTrue(url.startswith("https://is1-ssl.mzstatic.com/image/"))
            calls.append("picture")
            image = Mock(status_code=200, headers={}, url=url)
            image.iter_content.return_value = [output.getvalue()]
            return nullcontext(image)

        self.enterContext(patch.object(core.Http, "get", side_effect=get))
        self.enterContext(patch.object(core, "compilation_resolve_interactive_identity",
                                       side_effect=AssertionError("premature MusicBrainz")))
        self.assertEqual(service.comp_local_matches("", targets, count_only=True), dict(keys=[key]))
        # Alter only the live response. The import still has an exact match.
        rows[0]["title"] = "Unrelated"
        self.assertFalse(service.comp_local_matches("", targets, count_only=True)["keys"])
        self.assertFalse(service.comp_local_matches("", targets))
        self.assertFalse(calls)
        with patch.object(scan, "_manual_choose_release", return_value=("exit-album", None, {})) as prompt:
            service.run_comp(job, Mock())
        self.assertEqual(calls, ["US"] + ["picture"] * 10)
        context = prompt.call_args.kwargs
        self.assertTrue(context["local_first"])
        self.assertFalse(context["verified_recording_id"])
        result = context["candidate_results"]
        self.assertTrue(result["offer_nl"])
        self.assertEqual(len(result["albums"]), 14)
        self.assertEqual(result["preview_range"], dict(first=1, last=10, total=12, album_key="itunes:1"))
        candidate = result["candidates"][0]
        self.assertTrue(candidate["image"])
        self.assertEqual(candidate["title"], "New record 1")
        self.assertIn("+10.0s", candidate["edition"])
        steps = iter(["__comp_next__", "__comp_previous__", "__comp_next__", "__comp_album_11__",
                      "__comp_back__", "__comp_nl__", "__comp_album_4__", "__manual_album_exit__"])
        pages = []
        def navigate(_prompt, **kw):
            current = kw["candidate_results"]
            pages.append([c.get("album_key") for c in current["candidates"]])
            self.assertEqual(kw["can_return_previews"], "preview_range" not in current)
            return next(steps)
        with patch.object(core, "read_input", side_effect=navigate):
            scan._manual_choose_release([], candidate_results=result, more_songs=context["more_songs"],
                                        preview_songs=context["preview_songs"],
                                        search_album=context["search_album"])
        self.assertEqual(pages[0], [f"itunes:{n}" for n in range(1, 11)])
        self.assertEqual(pages[1], ["itunes:11", "itunes:12"])
        self.assertEqual(pages[2], pages[0])
        self.assertEqual(pages[3], pages[1])
        self.assertEqual(pages[5], pages[1])
        self.assertEqual(pages[6], pages[0])
        # 12 distinct previews and two deliberate edition searches. Neither
        # paging back nor reusing identical NL artwork repeats the downloads.
        self.assertEqual(calls, ["US"] + ["picture"] * 13 + ["NL", "picture"])
        self.assertEqual(result["album"], "New record 4")
        self.assertEqual(len(result["albums"]), 14)
        choice, = result["candidates"]
        payload = dict(action="webgui-embed-candidate", number=1, source_image=choice["image"],
                       artwork=dict(image=choice["image"], adjustments={"Exposure": 5}))
        with patch.object(core, "read_input", return_value=json.dumps(payload)):
            action, selected, changes = scan._manual_choose_release([], candidate_results=result)
        self.assertEqual((action, selected.source), ("candidate", "itunes"))
        self.assertEqual(changes["webgui_artwork"]["adjustments"], {"Exposure": 5})
        with patch.object(core, "read_input", return_value=json.dumps(dict(payload, source_image="stale"))):
            with self.assertRaisesRegex(ValueError, "Candidate image changed"):
                scan._manual_choose_release([], candidate_results=result)
        self.assertFalse(result["offer_nl"])
        self.assertEqual(path.read_bytes(), original)

        # A real owner selection writes through the regular thumbnail renderer.
        # The song hit and chosen album do not grant verification authority.
        def select(_prompt, **context):
            item = context["candidate_results"]["candidates"][0]
            return json.dumps(dict(action="webgui-embed-candidate", number=1, source_image=item["image"],
                                   artwork=dict(image=item["image"], adjustments={"Exposure": 5})))
        service.runtime.cfg["output"]["embedded_thumbnail_size"] = 720
        verify = Mock(return_value=False)
        with patch.object(core, "read_input", side_effect=select), \
                patch.object(service, "_comp_identity_verifier", return_value=verify):
            result = service.run_comp(job, Mock(context={}))
        self.assertEqual((result["installed"], result["unresolved"]), (1, 0))
        verify.assert_called_once_with(RECORDING, {ARTIST}, local_only=True)
        self.assertTrue(service.catalog.comp_track_status(album, key)["completed"])
        self.assertEqual(core.read_track(path).recording_mbid, RECORDING)
        with Image.open(BytesIO(ID3(path).getall("APIC")[0].data)) as image:
            self.assertEqual(image.size, (720, 720))

    def test_live_comp_lastfm_album_searches_sources_before_first_prompt(self):
        from contextlib import nullcontext
        from webgui import provider_requests
        from webgui.services import compilation, core, scan
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root / "v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        service = app.state.context.require()
        app.state.context.navidrome_imports.refresh(manual=True)
        # The imported song still matches. The live library no longer has it.
        rows[0]["title"] = "Unrelated"
        path = music / rows[1]["path"]
        original = path.read_bytes()
        enabled = ["navidrome", "itunes", "lastfm", "deezer", "musicbrainz", "fanarttv"]
        service.runtime.cfg["mode"] = "write"
        service.runtime.cfg["sources"]["cover_sources"] = enabled
        key = core.credential_file(service.runtime.config_file, service.runtime.cfg, "lastfm")
        key.parent.mkdir(exist_ok=True, parents=True)
        key.write_text('{"api_key":"fixture"}')
        output = BytesIO()
        Image.new("RGB", (1600, 1600), "navy").save(output, "JPEG")
        picture = "https://is1-ssl.mzstatic.com/image/1600x1600bb.jpg"

        def get(url, **kwargs):
            if url == picture:
                order.append("picture")
                image = Mock(status_code=200, headers={}, url=url)
                image.iter_content.return_value = [output.getvalue()]
                return nullcontext(image)
            if url == "https://itunes.apple.com/search":
                order.append(("itunes", kwargs["params"]["term"]))
                return Mock(status_code=200, headers={}, json=lambda: {"results": []})
            self.assertIn("audioscrobbler.com", url)
            order.append("lastfm")
            track = dict(name="Song", artist="Artist", album=dict(title="Studio album", artist="Artist"))
            return Mock(status_code=200, headers={}, json=lambda: {"track": track})

        def discover(http, config, cfg, release, sources, **kwargs):
            self.assertEqual((release.artist_credit, release.title, release.mbid), ("Artist", "Studio album", ""))
            order.append(tuple(sources))
            return ([core.Ref("itunes", "1", picture)] if "itunes" in sources else []), []

        def identify(*args, **kwargs):
            order.append("mb")
            lookup = provider_requests.current_musicbrainz_lookup()
            lookup.failure = "MusicBrainz returned HTTP 503"
            lookup.exhausted_503 = True
            return compilation.DiscoveryResolution((), lookup.failure)

        with patch.object(core.Http, "get", side_effect=get), \
                patch.object(core, "discover_all", side_effect=discover), \
                patch.object(core, "musicbrainz_search_releases", side_effect=AssertionError("premature MB")), \
                patch.object(core, "compilation_resolve_interactive_identity", side_effect=identify), \
                patch.object(scan, "_manual_musicbrainz_options", return_value=Mock()), \
                patch.object(scan, "_manual_choose_release") as prompt:
            for scope in ("", "A"):
                order = []
                prompt.side_effect = [("search-musicbrainz", None, {}), ("exit-album", None, {})]
                service.run_comp(dict(album_id="nd:house:1:Compilations", track_keys=["Compilations1"],
                                      artist_id=scope), Mock())
                self.assertEqual(order, [("itunes", "Artist Song"), ("itunes", "Song"), "lastfm",
                                         ("navidrome",), ("itunes", "deezer"), "picture", "mb"])
                context = prompt.call_args_list[-2].kwargs
                self.assertTrue(context["local_first"])
                self.assertFalse(context["verified_recording_id"])
                result = context["candidate_results"]
                self.assertEqual(result["selected_album"], result["lastfm"]["album_key"])
                self.assertTrue(result["candidates"][0]["image"])
                self.assertTrue(result["offer_nl"])
                self.assertTrue(result["more_album_sources"])
                retry = prompt.call_args.kwargs
                self.assertIn("503", retry["musicbrainz_retry"]["message"])
                self.assertEqual(retry["candidate_results"]["candidates"], result["candidates"])
        self.assertEqual(path.read_bytes(), original)

    def test_live_comp_guest_credits_precede_mb_for_artist_and_ordinary_reports(self):
        from webgui.services import core, scan
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root / "v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        guest = "cccccccc-cccc-4ccc-accc-cccccccccccc"
        artists = [dict(id="A", name="DJ Khaled", roles=["artist"], musicBrainzId=ARTIST),
                   dict(id="Guest", name="Drake", roles=["artist"], musicBrainzId=guest),
                   dict(id="Owner", name="Various Artists", roles=["albumartist"])]
        rows = navidrome_api(self, store, artists=artists)
        row = rows[1]
        row.update(title="POPSTAR", artist="DJ Khaled • Drake")
        row["participants"]["artist"] = [dict(id="A", name="DJ Khaled"), dict(id="Guest", name="Drake")]
        path = music / row["path"]
        tags = ID3(path)
        tags.add(TPE1(encoding=3, text=["DJ Khaled", "Drake"]))
        tags.add(TIT2(encoding=3, text="POPSTAR"))
        tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[ARTIST, guest]))
        tags.save(path)
        original = path.read_bytes()
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        service = app.state.context.require()
        app.state.context.navidrome_imports.refresh(manual=True)
        service.runtime.cfg["mode"] = "write"
        service.runtime.cfg["sources"]["cover_sources"] = ["itunes", "musicbrainz"]
        hit = dict(artistName="DJ Khaled", trackName="POPSTAR (feat. Drake)",
                   collectionId=12, collectionName="KHALED KHALED")
        response = Mock(status_code=200, headers={}, json=lambda: {"results": [hit]})
        album, key = "nd:house:1:Compilations", "Compilations1"
        with patch.object(core.Http, "get", return_value=response) as get, \
                patch.object(core, "compilation_resolve_interactive_identity",
                             side_effect=AssertionError("unexpected identity lookup")), \
                patch.object(scan, "_manual_choose_release", return_value=("exit-album", None, {})) as prompt:
            for scope in ("", "A"):
                self.assertEqual(service.comp_local_matches(scope, [dict(album_id=album, track_key=key)],
                                                           count_only=True), dict(keys=[]))
                get.assert_not_called()
                service.run_comp(dict(album_id=album, track_keys=[key], artist_id=scope), Mock())
                get.assert_called_once()
                self.assertEqual(get.call_args.kwargs["params"]["term"], "DJ Khaled POPSTAR")
                context = prompt.call_args.kwargs
                self.assertTrue(context["local_first"])
                self.assertFalse(context["verified_recording_id"])
                self.assertEqual(context["candidate_results"]["albums"][0]["title"], "KHALED KHALED")
                get.reset_mock()
        self.assertEqual(path.read_bytes(), original)

    def test_comp_uses_linked_navidrome_artist_without_promoting_recording(self):
        from webgui import provider_requests as providers
        from webgui.services import compilation, core, scan
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root / "v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        artists = [dict(id=k, name="Artist", roles=["artist"], musicBrainzId=ARTIST)
                   for k in ("A", "Alias")]
        artists.append(dict(id="Owner", name="Various Artists", roles=["albumartist"], musicBrainzId=RECORDING))
        rows = navidrome_api(self, store, artists=artists)
        for row, key in zip(rows, ("Alias", "A")):
            row.update(artistId=key)
            row["participants"]["artist"] = [dict(id=key, name="Artist")]
        path = music / rows[1]["path"]
        original = path.read_bytes()
        album, key = "nd:house:1:Compilations", "Compilations1"
        targets = [dict(album_id=album, track_key=key)]
        job = dict(album_id=album, track_keys=[key])
        app = create_app(store, token=TOKEN, start_worker=False)
        with TestClient(app) as client:
            enroll(client)
            service = app.state.context.require()
            service.runtime.cfg["mode"] = "write"
            imports = app.state.context.navidrome_imports
            imports.refresh(manual=True)
            with patch.object(core.Http, "get", side_effect=AssertionError("unexpected remote request")) as get, \
                    patch.object(scan, "_manual_choose_release", return_value=("exit-album", None, {})) as prompt:
                for scope in ("", "A"):
                    offer, = service.comp_local_matches(scope, targets)
                    self.assertEqual(offer["keys"], [key])
                    service.run_comp(dict(job, artist_id=scope), Mock())
                    self.assertTrue(prompt.call_args.kwargs["local_first"])
                get.assert_not_called()

            # A local hit still pauses ordinary review. Explicit Find artwork
            # should show enabled song suggestions in that same first prompt.
            service.runtime.cfg["sources"]["cover_sources"] = ["itunes", "lastfm", "musicbrainz"]
            for scope in ("", "A"):
                suggestion = dict(albums=[dict(title="Other edition")], candidates=[dict(image="cover")], warnings=[])
                with patch.object(service, "_song_candidates", return_value=suggestion) as songs, \
                        patch.object(core, "compilation_resolve_interactive_identity",
                                     side_effect=AssertionError("unexpected MusicBrainz lookup")), \
                        patch.object(scan, "_manual_choose_release", return_value=("exit-album", None, {})) as prompt:
                    service.run_comp(dict(job, artist_id=scope, find_artwork=True), Mock())
                songs.assert_called_once()
                self.assertTrue(prompt.call_args.kwargs["local_first"])
                self.assertEqual(prompt.call_args.kwargs["candidate_results"], suggestion)
                self.assertFalse(prompt.call_args.kwargs["verified_recording_id"])

                # An explicit MB Search from ordinary local review still
                # consults both song sources once before 503 failover.
                order = []

                def assist(track, duration, sources, market, pictures, *, retry=False, credits=(), previous=None):
                    self.assertIsNone(previous)
                    self.assertFalse(retry)
                    self.assertFalse(credits)
                    order.append(tuple(sources))
                    return dict(albums=[], candidates=[], warnings=[], lastfm=None)

                def identify(*args, **kwargs):
                    order.append("mb")
                    lookup = providers.current_musicbrainz_lookup()
                    lookup.failure = "MusicBrainz returned HTTP 503"
                    lookup.exhausted_503 = True
                    return compilation.DiscoveryResolution((), lookup.failure)

                def fallback(release, lookup, **kwargs):
                    self.assertTrue(lookup.candidate_failover)
                    order.append("fallback")
                    return dict(candidates=[], warnings=[])

                with patch.object(service, "_song_candidates", side_effect=assist), \
                        patch.object(service, "_failover_candidates", side_effect=fallback), \
                        patch.object(core, "compilation_resolve_interactive_identity", side_effect=identify), \
                        patch.object(scan, "_manual_musicbrainz_options", return_value=Mock()), \
                        patch.object(scan, "_manual_choose_release", side_effect=[
                            ("search-musicbrainz", None, {}), ("exit-album", None, {})]) as prompt:
                    service.run_comp(dict(job, artist_id=scope), Mock())
                self.assertTrue(prompt.call_args_list[0].kwargs["local_first"])
                self.assertFalse(prompt.call_args.kwargs["local_first"])
                self.assertEqual(order, [("itunes", "lastfm"), "mb", "fallback"])

                order.clear()
                with patch.object(service, "_song_candidates", return_value=suggestion) as songs, \
                        patch.object(service, "_failover_candidates", side_effect=fallback), \
                        patch.object(core, "compilation_resolve_interactive_identity", side_effect=identify), \
                        patch.object(scan, "_manual_musicbrainz_options", return_value=Mock()), \
                        patch.object(scan, "_manual_choose_release", side_effect=[
                            ("search-musicbrainz", None, {}), ("exit-album", None, {})]) as prompt:
                    service.run_comp(dict(job, artist_id=scope, find_artwork=True), Mock())
                songs.assert_called_once()
                self.assertEqual(order, ["mb", "fallback"])
                for call in prompt.call_args_list:
                    self.assertEqual(call.kwargs["candidate_results"]["albums"], suggestion["albums"])

            # No matching local cover. A Recording 503 still permits a title
            # suggestion with the imported track credit, never the album owner.
            service.runtime.cfg["sources"]["cover_sources"] = ["lastfm", "musicbrainz"]
            rows[0]["title"] = "Different song"
            imports.refresh(manual=True)
            service.runtime.cfg["sources"]["cover_sources"] = ["musicbrainz"]
            self.assertFalse(service.comp_local_matches("", targets))
            options = compilation.MusicBrainzOptions(1, 0.01, 7)
            for scope in ("", "A"):
                http = Mock()
                busy = Mock(status_code=503, headers={})
                result = Mock(status_code=200, headers={})
                result.json.return_value = {"recordings": [{
                    "id": RECORDING, "title": "Song", "score": 100,
                    "artist-credit": [{"artist": {"id": ARTIST, "name": "Artist"}}],
                    "releases": [{"id": "cccccccc-cccc-4ccc-accc-cccccccccccc", "title": "Artist record",
                                  "status": "Official", "release-group": {"primary-type": "Album"}}],
                }]}
                http.get.side_effect = [busy, result]
                with patch.object(core, "Http", return_value=http), \
                        patch.object(core, "mb_headers", return_value=({}, None)), \
                        patch.object(scan, "_manual_musicbrainz_options", return_value=options), \
                        patch.object(providers, "musicbrainz", providers.MusicBrainzRequests()), \
                        patch.object(scan, "_manual_choose_release", return_value=("exit-album", None, {})) as prompt:
                    service.run_comp(dict(job, artist_id=scope), Mock())
                first, second = http.get.call_args_list
                self.assertTrue(first.args[0].endswith("/recording/" + RECORDING))
                self.assertTrue(second.args[0].rstrip("/").endswith("/recording"))
                self.assertIn("arid:" + ARTIST, second.kwargs["params"]["query"])
                self.assertEqual(prompt.call_args.args[0][0].release_title, "Artist record")
                self.assertEqual(prompt.call_args.kwargs["identity"].recording_status, "unresolved")
                self.assertIn("503", prompt.call_args.kwargs["musicbrainz_retry"]["message"])
            self.assertEqual(path.read_bytes(), original)

    def test_comp_uses_local_credit_ids_and_mixed_case_cover_before_musicbrainz(self):
        from webgui.services import core, scan
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        cover = music / "Record/Cover.PNG"
        (music / "Record/cover.png").rename(cover)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        artists = [dict(id=k, name=k, roles=["artist"]) for k in ("A", "Alias", "Guest", "Owner")]
        rows = navidrome_api(self, store, artists=artists)
        rows[0].update(artistId="Alias")
        rows[0]["participants"]["artist"][0].update(id="Alias", mbzArtistId=ARTIST)
        rows[1]["participants"]["artist"][0].update(mbzArtistId=ARTIST)
        path = music / rows[1]["path"]
        track = core.read_track(path)
        targets = [dict(album_id="nd:house:1:Compilations", track_key="Compilations1")]
        app = create_app(store, token=TOKEN, start_worker=False)
        with TestClient(app) as client:
            enroll(client)
            service = app.state.context.require()
            imports = app.state.context.navidrome_imports
            imports.refresh(manual=True)
            self.assertEqual([r["keys"] for r in service.comp_local_matches("", targets)], [["Compilations1"]])
            with patch.object(core, "emit_ui") as emit, patch.object(scan, "_manual_musicbrainz_options") as mb, \
                    patch.object(scan, "_manual_choose_release", return_value=("exit-album", None, {})) as choose:
                scan.run_manual_compilation_album(
                    core.AlbumDir(path.parent, [path]), [track], http=Mock(), config_file=store.config_file,
                    cfg={"mode": "read"}, sources=[], cache=root, format_order=[], summary=core.Summary(),
                    api_queried=set(), unresolved_items=[], state={},
                    target_track_paths={str(path)}, local_artwork_lookup=service._comp_local_artwork_rows,
                    selected_artist_name="Artist", selected_artist_id=ARTIST, musicbrainz_results_first=True)
            mb.assert_not_called()
            self.assertTrue(choose.call_args.kwargs["local_first"])
            self.assertEqual(Path(choose.call_args.kwargs["existing_rows"][0]["cover_path"]).name, "Cover.PNG")
            self.assertFalse(any(c.kwargs.get("state") == "searching" for c in emit.call_args_list))

            # Conflicting credit IDs on a second song cannot join two artists.
            another = dict(rows[0], id="Record2", path="Record/other.mp3", title="Other",
                           participants={"artist": [{"id": "Alias", "mbzArtistId": RECORDING}]})
            (music / another["path"]).write_bytes(path.read_bytes())
            rows.append(another)
            imports.refresh(manual=True)
            self.assertFalse(service.comp_local_matches("", targets))
            self.assertFalse(service._navidrome_comp_match(track))

    def test_comp_title_variant_is_local_review_only(self):
        from webgui.services import core, scan
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root / "v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        artists = [dict(id="A", name="Artist", roles=["artist", "albumartist"], musicBrainzId=ARTIST),
                   dict(id="Owner", name="Various Artists", roles=["albumartist"])]
        rows = navidrome_api(self, store, artists=artists)
        rows[0].update(title="Sign “☮\ufe0e” the Times", albumArtistId="A",
                       mbzAlbumId="eeeeeeee-eeee-4eee-aeee-eeeeeeeeeeee",
                       mbzRecordingID="dddddddd-dddd-4ddd-addd-dddddddddddd")
        rows[1].update(title="Sign 'o' the Times")
        # The Artist Album has embedded artwork only, with its own recording ID.
        cover = music / "Record/cover.png"
        for row in rows:
            row["participants"] = {"artist": [{"id": "A", "name": "Artist"}],
                                   "albumartist": [{"id": row["albumArtistId"]}]}
            path = music / row["path"]
            tags = ID3(path)
            tags.add(TIT2(encoding=3, text=row["title"]))
            tags.add(UFID(owner="http://musicbrainz.org", data=row["mbzRecordingID"].encode()))
            if row is rows[0]:
                tags.add(APIC(mime="image/png", type=3, data=cover.read_bytes()))
            tags.save(path)
        cover.unlink()
        path = music / rows[1]["path"]
        before = path.read_bytes()
        track = core.read_track(path)
        dest = dict(album_id="nd:house:1:Compilations", track_key="Compilations1")
        app = create_app(store, token=TOKEN, start_worker=False)
        client = self.enterContext(TestClient(app))
        enroll(client)
        service = app.state.context.require()
        service.runtime.cfg["mode"] = "write"
        imports = app.state.context.navidrome_imports
        imports.refresh(manual=True)
        with patch.object(core.Http, "get", side_effect=AssertionError("unexpected remote request")):
            for artist in ("", "A"):
                self.assertEqual(service.comp_local_matches(artist, [dest], count_only=True),
                                 {"keys": ["Compilations1"]})
                offer, = service.comp_local_matches(artist, [dest])
                self.assertEqual(offer["related"], "title variant")
                self.assertEqual((offer["width"], offer["height"]), (100, 80))
                self.assertFalse(offer["album_ref"] or offer["verified_comp"] or offer["originals"])
            self.assertFalse(service._navidrome_comp_match(track))
            with patch.object(core, "emit_ui"), patch.object(scan, "_manual_musicbrainz_options") as mb, \
                    patch.object(scan, "_manual_choose_release", return_value=("exit-album", None, {})) as choose:
                scan.run_manual_compilation_album(
                    core.AlbumDir(path.parent, [path]), [track], http=Mock(), config_file=store.config_file,
                    cfg={"mode": "read"}, sources=[], cache=root, format_order=[], summary=core.Summary(),
                    api_queried=set(), unresolved_items=[], state={},
                    target_track_paths={str(path)}, local_artwork_lookup=service._comp_local_artwork_rows,
                    musicbrainz_results_first=True)
            mb.assert_not_called()
            self.assertTrue(choose.call_args.kwargs["local_first"])
            item = choose.call_args.kwargs["existing_rows"][0]
            self.assertEqual(item["related"], "title variant")
            self.assertFalse(item["comp_match"] or item["match_keys"])
            keys = [dest["track_key"]]
            job = dict(album_id=dest["album_id"], track_keys=keys,
                       local_matches=[dict(track_keys=keys, ref=offer["ref"])])
            with self.assertRaisesRegex(ValueError, "cover or song changed"):
                service.run_comp(job, Mock())
            self.assertEqual(path.read_bytes(), before)
            rows[0]["participants"]["artist"].append({"id": "Owner"})
            imports.refresh(manual=True)
            self.assertFalse(service.comp_local_matches("", [dest]))
            rows[0]["participants"]["artist"].pop()
            rows[0]["title"] += " (Live)"
            imports.refresh(manual=True)
            self.assertFalse(service.comp_local_matches("", [dest]))

    def test_related_covers_keep_musicbrainz_fallback(self):
        from types import SimpleNamespace
        from webgui.services import core, scan
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        artists = [dict(id=k, name=k, roles=["artist"], musicBrainzId=ARTIST if k in ("A", "Alias") else "")
                   for k in ("A", "Alias", "Guest", "Owner")]
        rows = navidrome_api(self, store, artists=artists)
        rows[0].update(compilation=True, albumArtistId="Alias", artistId="Alias",
                       mbzAlbumId="dddddddd-dddd-4ddd-addd-dddddddddddd")
        rows[0]["participants"]["artist"][0]["id"] = "Alias"
        rows[0]["participants"]["albumartist"] = [{"id": "Alias"}]
        rows[1].update(compilation=True)
        path = music / rows[1]["path"]
        track = core.read_track(path)
        app = create_app(store, token=TOKEN, start_worker=False)
        with TestClient(app) as client:
            enroll(client)
            service = app.state.context.require()
            imports = app.state.context.navidrome_imports
            imports.refresh(manual=True)
            self.assertTrue(service._navidrome_comp_match(track))
            # Remote fallback reads the current JSON when the review starts.
            options = {"retry_max": 10, "min_delay": 1.2, "recording_timeout": 8}
            (service.runtime.credentials / "musicbrainz.json").write_text(
                json.dumps({"options": options}), encoding="utf-8")
            for title, extra, reason, error in (
                ("Song (Alternate)", False, "alternate version", "MusicBrainz returned HTTP 503"),
                ("Song", True, "extra credits", ""),
            ):
                rows[0]["title"] = title
                if extra:
                    rows[0]["participants"]["artist"].append({"id": "Owner"})
                imports.refresh(manual=True)
                self.assertFalse(service._navidrome_comp_match(track))
                response = SimpleNamespace(candidates=[] if error else [Mock()], error=error, warnings=[])
                with patch.object(core, "emit_ui") as emit, \
                        patch.object(core, "compilation_resolve_interactive_identity", return_value=response) as mb, \
                        patch.object(scan, "_manual_choose_release", return_value=("exit-album", None, {})) as choose:
                    scan.run_manual_compilation_album(
                        core.AlbumDir(path.parent, [path]), [track], http=Mock(), config_file=store.config_file,
                        cfg={"mode": "read"}, sources=[], cache=root, format_order=[], summary=core.Summary(),
                        api_queried=set(), unresolved_items=[], state={},
                        target_track_paths={str(path)}, local_artwork_lookup=service._comp_local_artwork_rows,
                        selected_artist_name="Artist", selected_artist_id=ARTIST, musicbrainz_results_first=True)
                mb.assert_called_once()
                self.assertEqual(vars(mb.call_args.args[-1]), options)
                self.assertFalse(choose.call_args.kwargs["local_first"])
                self.assertEqual(choose.call_args.args[0], response.candidates)
                cover = choose.call_args.kwargs["existing_rows"][0]
                self.assertEqual(cover["related"], reason)
                self.assertFalse(cover["comp_match"])
                shown = next(c.kwargs["items"][0] for c in emit.call_args_list
                             if c.args[0] == "musicbrainz_existing" and c.kwargs["items"])
                self.assertEqual(shown["related"], reason)
                self.assertFalse(shown["album_ref"])

    def test_upgrade_song_lookup_preserves_existing_v4_rows(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        cfg = settings(store)
        with database.connect(store) as db:
            database.initialize(db, cfg["installation"])
            database.refresh(db, library.index(store, cfg))
            db.execute("DROP VIEW local_covers; DROP VIEW comp_albums; ALTER TABLE tracks DROP COLUMN song_key")
            database.initialize(db, cfg["installation"])
            self.assertEqual(db.execute("SELECT count(*) AS n FROM tracks WHERE song_key IS NULL").fetchone()["n"], 2)
            self.assertTrue(db.execute("SELECT * FROM local_covers").fetchall())

    def test_navidrome_song_evidence_and_save_comp(self):
        from webgui.services import core
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        for row in rows:
            row.update(duration=296.1, mbzArtistId=ARTIST)
        rows[0].update(title="Song?", mbzRecordingID="cccccccc-cccc-4ccc-accc-cccccccccccc")
        rows.append(dict(rows[1], id="Other1", albumId="Other", path="Compilations/Other/song.mp3",
                         title="Song!", mbzRecordingID="dddddddd-dddd-4ddd-addd-dddddddddddd"))
        first, other = [music / row["path"] for row in rows[1:]]
        other.parent.mkdir()
        other.write_bytes(first.read_bytes())
        app = create_app(store, token=TOKEN, start_worker=False)
        with TestClient(app) as client:
            enroll(client)
            client.headers["X-Splined"] = "review"
            service = app.state.context.require()
            catalog = service.catalog
            side = catalog.comp_thumbnail_side
            targets = []
            for path, row, color in zip([first, other], rows[1:], ["red", "blue"]):
                image = BytesIO()
                Image.new("RGB", (side, side), color).save(image, "PNG")
                tags = ID3(path)
                tags.setall("APIC", [APIC(mime="image/png", type=3, data=image.getvalue())])
                tags.setall("UFID", [UFID(owner="http://musicbrainz.org", data=row["mbzRecordingID"].encode())])
                tags.save(path)
                targets.append(dict(album_id="nd:house:1:" + row["albumId"], track_key=row["id"],
                                    sha256=hashlib.sha256(image.getvalue()).hexdigest()))
            originals = [p.read_bytes() for p in (first, other)]

            def refresh():
                response = client.post("/refresh")
                self.assertEqual(response.status_code, 200, response.text)

            def existing(path):
                return service._comp_local_artwork_rows(store.config_file, {}, core.read_track(path),
                    current_album_path=path.parent, include_artist_albums=True)

            def save(target):
                result = client.post("/api/fallback/save-existing-artwork",
                                     json={"artist_id":"A", "tracks":[target]})
                self.assertEqual(result.status_code, 200, result.text)
                return result.json()[0]

            refresh()
            self.assertEqual(existing(first)[0]["kind"], "artist-album-cover")
            self.assertTrue(any(item["cover"] == "Record/cover.png" and item["target"] == rows[1]["path"]
                                for item in client.get("/tracks").json()))
            self.assertTrue(service._navidrome_comp_match(core.read_track(first)))
            # Two distinct artist albums need review rather than choosing one by row order.
            alternate = music / "Edition" / "track.mp3"
            alternate.parent.mkdir()
            alternate.write_bytes(first.read_bytes())
            rows.append(dict(rows[0], albumId="Edition", id="Edition1", path="Edition/track.mp3"))
            refresh()
            self.assertFalse(service._navidrome_comp_match(core.read_track(first)))
            rows.pop()
            rows[0]["duration"] = 317
            refresh()
            self.assertTrue(service._navidrome_comp_match(core.read_track(first)))
            rows[0]["duration"] = 296
            rows[0]["participants"]["artist"].pop()
            refresh()
            self.assertFalse(service._navidrome_comp_match(core.read_track(first)))
            rows[0]["participants"]["artist"].append({"id":"Guest"})
            rows[0]["title"] = "Song (live)"
            refresh()
            self.assertFalse(service._navidrome_comp_match(core.read_track(first)))
            rows[0]["title"] = "Song?"
            refresh()
            with patch.object(core, "Http", side_effect=AssertionError("No remote request")), \
                    patch("webgui.services.compilation.lookup_recording_artist_ids",
                          side_effect=AssertionError("No MusicBrainz lookup")):
                self.assertFalse(save(dict(targets[0], sha256="0"*64))["saved"])
                self.assertTrue(save(targets[0])["saved"])
                self.assertEqual(existing(other)[0]["kind"], "artist-album-cover")
                # Remove the album association. Only the verified first COMP remains.
                rows[0]["title"] = "Unrelated"
                refresh()
                self.assertEqual(existing(other)[0]["comp_match"], "navidrome")
                self.assertTrue(save(targets[1])["saved"])
                for target in targets:
                    self.assertTrue(catalog.comp_track_status(target["album_id"], target["track_key"])["completed"])
            self.assertEqual([p.read_bytes() for p in (first, other)], originals)
            first.write_bytes(other.read_bytes())
            self.assertFalse(service._navidrome_comp_match(core.read_track(other)))

    def test_navidrome_release_handoff_keeps_existing_provenance(self):
        from webgui.services import core

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture(root / "music")
        store = setup(root / "v4_common", root / "music", "Compilations", 64)
        disposable_postgres(self, store)
        navidrome_api(self, store)

        with patch.object(core, "VERSION", "4.0.0-dev"):
            with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
                client.headers["X-Splined"] = "review"
                enroll(client)
                # RC.23 stamped the catalog 4.0.0, while its audit used 4.0.0-dev.
                with patch.object(core, "VERSION", "4.0.0"):
                    self.assertEqual(client.post("/refresh").json(), {"tracks": 2})

        with patch.object(core, "VERSION", "3.0.58"):
            for launch in range(2):
                with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
                    status = client.get("/api/status").json()
                    migration = status["database_migration"]
                    self.assertEqual(migration["applied"], [])
                    self.assertEqual(migration["recommendations"], [])
                    self.assertEqual(migration["catalog_older_major_records"], 0)
                    self.assertEqual(migration["audit_older_major_records"], 0)
                    if launch == 0:
                        client.headers.update({"X-Splined": "review", "X-SPLINED-CSRF": status["csrf"]})
                        self.assertEqual(client.post("/api/login", json=LOGIN).status_code, 200)
                        self.assertEqual(client.post("/refresh").json(), {"tracks": 2})
        with database.connect(store) as db:
            for table in ("artists", "albums", "tracks"):
                stamps = db.execute(f"SELECT DISTINCT splined_version FROM splined_workspace.{table}")
                self.assertEqual(stamps.fetchall(), [{"splined_version": "4.0.0"}])
            self.assertTrue(db.execute("SELECT 1 FROM splined_workspace.web_audit "
                                       "WHERE application_version='4.0.0-dev'").fetchone())

    def test_navidrome_new_import_uses_running_version_and_preserves_upgrade_warnings(self):
        from webgui.services import core

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture(root / "music")
        store = setup(root / "v4_common", root / "music", "Compilations", 64)
        disposable_postgres(self, store)
        navidrome_api(self, store)
        with patch.object(core, "VERSION", "3.0.58"):
            with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
                client.headers["X-Splined"] = "review"
                enroll(client)
                self.assertEqual(client.post("/refresh").json(), {"tracks": 2})
            with database.connect(store) as db:
                for table in ("artists", "albums", "tracks"):
                    stamps = db.execute(f"SELECT DISTINCT splined_version FROM splined_workspace.{table}")
                    self.assertEqual(stamps.fetchall(), [{"splined_version": "3.0.58"}])
            app = create_app(store, token=TOKEN, start_worker=False)
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/status").json()["database_migration"]["recommendations"], [])
                workspace = app.state.context.runtime.database
                self.assertEqual(workspace.upgrade_status("3.1.0")["recommendations"], [])
                for newer in ("4.0.0", "10.0.0"):
                    status = workspace.upgrade_status(newer)
                    self.assertEqual(status["catalog_older_major_by_table"],
                                     {"artists": 3, "albums": 2, "tracks": 2})
                    self.assertGreater(status["audit_older_major_records"], 0)
                    self.assertEqual(len(status["recommendations"]), 2)

        # Only a live v4 directory matching this exact handoff is compatible.
        with patch.object(core, "VERSION", "4.0.0"):
            for launch in range(2):
                with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
                    status = client.get("/api/status").json()["database_migration"]
                    self.assertEqual(status["catalog_older_major_records"], 7)
                    self.assertGreater(status["audit_older_major_records"], 0)
                    self.assertEqual(status["recommendations"], [])
            with database.connect(store) as db:
                fingerprint = db.execute("SELECT fingerprint FROM public.navidrome_import").fetchone()["fingerprint"]
                db.execute("UPDATE public.navidrome_import SET fingerprint='not-active'")
            with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
                status = client.get("/api/status").json()["database_migration"]
                self.assertEqual(len(status["recommendations"]), 2)
            with database.connect(store) as db:
                db.execute("UPDATE public.navidrome_import SET fingerprint=%s", (fingerprint,))
                db.execute("UPDATE splined_workspace.tracks SET splined_version='3.0.57'")
                db.execute("UPDATE splined_workspace.web_audit SET application_version='3.0.57'")
            with TestClient(create_app(store, token=TOKEN, start_worker=False)) as client:
                status = client.get("/api/status").json()["database_migration"]
                self.assertEqual(len(status["recommendations"]), 2)

    def test_connected_directory(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        music = root/"music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        rows = navidrome_api(self, store)
        app = create_app(store, token=TOKEN, start_worker=False)
        with TestClient(app) as client:
            enroll(client)
            client.headers["X-Splined"] = "review"
            catalog = app.state.context.require().catalog
            for _ in range(2):
                response = client.post("/refresh")
                self.assertEqual(response.json(), {"tracks":2}, response.text)
                listing, total = catalog.artist_list("")
                self.assertEqual(total, 1)
                self.assertEqual([a["id"] for a in listing], ["A"])
                self.assertIn("nd:house:1:Compilations", catalog.navidrome_directory.appearance("Guest")["album_keys"])
                self.assertEqual(client.get("/tracks").json()[0]["album_key"], "nd:house:1:Record")
            from webgui.services import core
            target = music / "Compilations/track.mp3"
            found = app.state.context.require()._comp_local_artwork_rows(store.config_file, {},
                core.read_track(target),
                current_album_path=target.parent, include_artist_albums=True)
            self.assertEqual(found[0].get("kind"), "artist-album-cover")
            self.assertEqual(catalog.artist_comp_album_ids("A"), ["nd:house:1:Compilations"])
            self.assertTrue(catalog.artist_comp_report("A", verify_tracks=False))
            self.assertTrue(catalog.artist("A", require_eligible=True)["albums"])
            self.assertEqual(client.get("/api/artists?include_total=true").json()["artist_total"],1)
            self.assertEqual(len(catalog.artist_thumbnails()),1)
            self.assertEqual(app.state.context.require().refresh_index()["artists"], 1)
            self.assertFalse(store.config_file.with_name("navidrome.jsonl").exists())
            rows[0]["libraryId"] = 2
            self.assertTrue(client.post("/refresh").is_error)
            self.assertEqual(catalog.artist_list("")[1], 1)
            self.assertEqual(client.get("/tracks").json()[0]["album_key"], "nd:house:1:Record")
            runtime = app.state.context.runtime
            target = runtime.database.target()
            app.state.context.reset_database(target, f"RESET {target}")
            self.assertEqual(client.get("/tracks").json(), [])
            self.assertEqual(client.get("/api/artists").status_code, 202)

    def test_end_to_end(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        music = root / "music"
        fixture(music)
        store = setup(root/"v4_common", music, "Compilations", 64)
        disposable_postgres(self, store)
        owner = settings(store)["installation"]
        with database.connect(store) as db:
            db.execute("CREATE TABLE unrelated(id int)")
            with self.assertRaises(ValueError):
                database.initialize(db, owner)
            db.rollback()
        with TestClient(create_app(store, token=TOKEN)) as client:
            self.assertEqual(client.get("/tracks").status_code, 401)
            enroll(client)
            self.assertEqual(client.get("/").status_code, 200)
            self.assertNotEqual(client.post("/refresh").status_code, 200)
            client.headers["X-Splined"] = "review"
            self.assertEqual(client.post("/refresh").json(), {"tracks":2})
            rows = client.get("/tracks").json()
            self.assertEqual(rows[0]["album_key"], "folder:Record")
            projection(store)
            config = store.config_file
            config.write_text(config.read_text().replace('navidrome = ""','navidrome = "house:1"'))
            self.assertEqual(client.post("/refresh").json(), {"tracks":2})
            match = client.get("/tracks").json()[0]
            self.assertEqual(match["album_key"], "nd:house:1:Record")
            self.assertEqual(match["release_id"], "")
            choice = {k:match[k] for k in ("target","album_key","cover")}
            self.assertEqual(client.post("/preview",json=dict(choice,cover="../x")).status_code,409)
            preview = client.post("/preview",json=choice).json()
            choice["token"] = preview["token"]
            target = music / choice["target"]
            before = target.read_bytes()
            Image.new("RGB",(64,64),"blue").save(music / choice["cover"])
            self.assertEqual(client.post("/embed",json=choice).status_code,409)
            self.assertEqual(target.read_bytes(),before)
            preview = client.post("/preview",json=choice).json()
            choice["token"] = preview["token"]
            self.assertEqual(client.post("/embed",json=choice).json(),{"verified":True})
            verify_front(target,base64.b64decode(preview["image"]))
            self.assertEqual(client.post("/embed",json=choice).status_code,409)
            store.config_file.with_name("navidrome.jsonl").write_text("")
            self.assertEqual(client.post("/refresh").status_code,409)
        with TestClient(create_app(store, token=TOKEN)) as client:
            self.assertFalse(client.get("/api/status").json()["admin_setup_required"])
            client.headers["X-SPLINED-CSRF"] = client.get("/api/status").json()["csrf"]
            self.assertEqual(client.post("/api/login", json=LOGIN).status_code, 200)
            rows = client.get("/tracks").json()
            self.assertEqual(rows[0]["album_key"], "nd:house:1:Record")
        with database.connect(store) as db:
            with self.assertRaises(ValueError):
                database.initialize(db,"wrong-owner")
            self.assertEqual(db.execute("SELECT count(*) AS n FROM verified_art").fetchone()["n"],1)
            another = "Compilations/another.mp3"
            (music / another).write_bytes(before)
            db.execute("UPDATE tracks SET cover=''")
            db.execute("""INSERT INTO tracks SELECT %s,album_key,album,artist,title,recording,
                          release_id,1,'','another','{}' FROM tracks WHERE path=%s""",(another,choice["target"]))
            db.execute("INSERT INTO credits VALUES (%s,0,'A')",(another,))
            reuse = next(r for r in library.choices(db) if r["target"]==another)
            args = (db,settings(store),another,reuse["album_key"],reuse["cover"])
            self.assertEqual(library.prepare(*args)[1],base64.b64decode(preview["image"]))
            target.write_bytes(before)
            with self.assertRaises(ValueError):
                library.prepare(*args)
            db.execute("DELETE FROM credits WHERE path=%s",(choice["target"],))
            self.assertIsNone(library.choices(db)[0]["cover"])
