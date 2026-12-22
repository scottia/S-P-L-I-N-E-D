"""Integration tests use a dedicated PostgreSQL schema and generated silent audio."""

from __future__ import annotations
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import socket
import tempfile
import threading
import time
import tomllib
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, quote
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg_pool import PoolTimeout
from fastapi.testclient import TestClient
from PIL import Image
import numpy as np
import soundfile as sf
from mutagen.flac import FLAC, Picture
from mutagen.id3 import COMM, ID3, TALB, TCON, TIT2, TPE1, TPE2, TRCK, TXXX, UFID
from mutagen.mp3 import MP3
from psycopg.types.json import Jsonb
import tomlkit
import uvicorn
import splined as core
import splined_compilation_authority_policy as compilation
from interaction.artist_search import ArtistImage

from webgui.database import Database
from webgui.catalog_authority import WINDOWS_SYNCHRONIZED_FIELDS, mark_windows_authority
from webgui.runtime import Runtime
from webgui.services import Services
from webgui.jobs import JobAdapter, JobQueue
from webgui.library_reconciliation import has_saved_library_reviews, library_reviews, review_library_removal
from webgui.reconciliation import SQLiteReconciler
from webgui.snap_purge import preview_postgres_only
from webgui.server import create_app
from webgui.catalog import ARTIST_PROJECTION_CACHE_KEY, animated_canonical_cover, embedded_track_artwork_bytes, explicit_artist_credits, normalized_artist_identity, ordered_artist_mbids
from webgui.coordination import (
    current_rows, current_track_rows, new_track_event, record_event, record_track_event,
    save_comp_report_track_swaps,
)
from webgui.credentials import Credentials
from webgui import comp_report_policy, index_coordinator, media_state_policy as media_policy
from webgui.media_classification_settings import shared_snapshot
from webgui.settings_archive import CONTRACTS, unseal
from webgui.storage import Storage


@unittest.skipUnless(
    os.environ.get("SPLINED_TEST_DATABASE_URL"),
    "Set SPLINED_TEST_DATABASE_URL for real PostgreSQL integration tests",
)
class PostgreSQLBrowserTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.schema = "splined_test_" + uuid4().hex
        self.base_url = os.environ["SPLINED_TEST_DATABASE_URL"]
        with psycopg.connect(self.base_url, autocommit=True) as db:
            db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        parsed = urlsplit(self.base_url)
        params = dict(parse_qsl(parsed.query))
        params["options"] = "-c search_path=" + self.schema
        self.url = urlunsplit(parsed._replace(query=urlencode(params, quote_via=quote)))
        self.db = Database(self.url)
        self.db.migrate()
        self.cfg = tomllib.loads(
            (Path(__file__).parents[4] / "build/WEBGui/docker/config.example.toml").read_text(
                encoding="utf-8"
            )
        )
        self.cfg["mode"] = "write"
        self.cfg["library"]["music_library"] = str(self.root / "music")
        self.cfg["library"].update(
            various_artist_path=str(self.root / "music" / "Various Artists"),
            soundtracks_path=str(self.root / "music" / "Soundtracks"),
            curated_compilations_path=str(self.root / "music" / "Compilations"),
        )
        self.cfg["scan"].update(
            cache_dir=str(self.root / "cache"),
            temporary_cache_dir=str(self.root / "temporary"),
            shared_artist_art_dir=str(self.root / "artist-art"),
            log_dir=str(self.root / "logs"),
        )
        self.cfg["credentials"]["credential_dir"] = str(self.root / "credentials")
        self.cfg["output"].update(preserve_file=False, embedded_thumbnail_size=300)
        self.config = self.root / "config.toml"
        self.config.write_text(tomlkit.dumps(self.cfg), encoding="utf-8")
        album = self.root / "music" / "Test Artist" / "Test Album"
        album.mkdir(parents=True)
        self.files = []
        for number in (1, 2):
            path = album / (str(number) + ".flac")
            sf.write(path, np.zeros((4410, 2)), 44100)
            audio = FLAC(path)
            for key, value in {
                "title": f"Track {number}",
                "artist": "Test Artist",
                "albumartist": "Test Artist",
                "album": "Test Album",
                "musicbrainz_albumid": "33333333-3333-4333-8333-333333333333",
                "musicbrainz_albumartistid": "22222222-2222-4222-8222-222222222222",
                "musicbrainz_artistid": "22222222-2222-4222-8222-222222222222",
                "musicbrainz_trackid": f"44444444-4444-4444-8444-{number:012d}",
            }.items():
                audio[key] = value
            audio.save()
            self.files.append(path)
        self.cover = album / "cover.jpg"
        Image.new("RGB", (180, 180), "navy").save(self.cover)
        self.artist_portrait = album.parent / "artist.png"
        Image.new("RGB", (180, 180), "teal").save(self.artist_portrait)
        self.runtime = Runtime(self.config, self.db)
        self.services = Services(self.runtime)
        self.services.refresh_index()
        with closing(self.db.connect()) as db:
            self.row = db.execute("SELECT * FROM albums").fetchone()
        self.queue = None

    def tearDown(self):
        if self.queue:
            self.queue.close()
        self.runtime.close()
        with psycopg.connect(self.base_url, autocommit=True) as db:
            db.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema))
            )
        self.temp.cleanup()

    def _isolate_shared_policies(self):
        self.enterContext(patch.object(media_policy, "_DATABASE_POLICY", None))
        self.enterContext(patch.object(comp_report_policy, "_DATABASE_POLICY", None))
        self.enterContext(patch.object(comp_report_policy, "_DATABASE_POLICY_REVISION", 0))
        self.addCleanup(media_policy.media_state_policy.cache_clear)
        self.addCleanup(comp_report_policy._active_or_file_policy.cache_clear)
        media_policy.media_state_policy.cache_clear()
        comp_report_policy._active_or_file_policy.cache_clear()

    def _stored_shared_policies(self):
        with closing(self.db.connect()) as db, db:
            return (
                db.raw.execute(
                    "SELECT policy,revision,updated_at,updated_by "
                    "FROM media_state_classification_policy WHERE singleton"
                ).fetchone(),
                db.raw.execute(
                    "SELECT policy,revision,updated_at,updated_by "
                    "FROM comp_report_policy WHERE singleton"
                ).fetchone(),
            )

    def test_portable_settings_download_uses_running_version(self):
        app = create_app(self.config, self.url, token="", start_worker=False)
        with TestClient(app) as client:
            headers = {"X-SPLINED-CSRF": client.get("/api/status").json()["csrf"]}
            saved = client.get("/api/settings").json()
            colors = saved["config"]["media_classification"]["colors"]
            colors["artist_missing_art"] = ["#123456"]
            updated = client.post("/api/settings", json=saved, headers=headers)
            self.assertEqual(updated.status_code, 200, updated.text)

            exports = []
            for version in (core.VERSION, "9.8.7"):
                with patch.object(core, "VERSION", version):
                    status = client.get("/api/status")
                    self.assertEqual(status.status_code, 200, status.text)
                    self.assertEqual(status.json()["version"], version)
                    exported = client.get("/api/settings/export")
                    self.assertEqual(exported.status_code, 200, exported.text)
                    self.assertEqual(
                        exported.headers["content-disposition"],
                        f'attachment; filename="SPLINED-Settings-v{version}.SPL"',
                    )
                    exports.append(exported.content)

            self.assertEqual(exports[0], exports[1])
            header, body = exports[0].decode("utf-8").split("\n", 1)
            self.assertEqual(header, "SPLINED-SETTINGS/1")
            portable = tomllib.loads(body)
            self.assertEqual(portable["config_version"], 5)
            config = portable["config"]
            self.assertNotIn("database", config)
            self.assertNotIn("credentials", config)
            self.assertNotIn("music_library", config["library"])
            self.assertNotIn("cache_dir", config["scan"])

            colors["artist_missing_art"] = ["#345678"]
            updated = client.post("/api/settings", json=saved, headers=headers)
            self.assertEqual(updated.status_code, 200, updated.text)
            restored = client.post("/api/settings/import", content=exports[0], headers=headers)
            self.assertEqual(restored.status_code, 200, restored.text)
            restored_config = restored.json()["config"]
            self.assertEqual(
                restored_config["media_classification"]["colors"]["artist_missing_art"], ["#123456"],
            )
            self.assertEqual(
                restored_config["library"]["music_library"], self.cfg["library"]["music_library"],
            )
            self.assertEqual(
                restored_config["credentials"]["credential_dir"], self.cfg["credentials"]["credential_dir"],
            )

    def test_setup_creates_storage_config_with_optional_portable_settings(self):
        portable = (
            'SPLINED-SETTINGS/1\nconfig_version = 5\n'
            '[config.output]\nfile_formats = ["png"]\nembedded_thumbnail_size = 600\n'
            '[interface]\nappearance = "Chalk"\n'
        )
        for content in (None, portable):
            with self.subTest(portable=bool(content)):
                storage = self.root / ("with-spl" if content else "fresh") / "v2_common"
                config_file = storage / "_config" / "webgui" / "config.toml"
                app = create_app(config_file, self.url, token="", start_worker=False)
                with TestClient(app) as client:
                    status = client.get("/api/status").json()
                    self.assertTrue(status["setup_required"])
                    headers = {"X-SPLINED-CSRF": status["csrf"]}
                    settings = client.get("/api/settings").json()
                    self.assertTrue(settings["setup_required"])
                    self.assertFalse(config_file.exists())
                    directories = {
                        "artist_art": str(storage / "_shared" / "art" / "artist_art"),
                        "samples": str(storage / "_cache" / "samples"),
                    }
                    self.assertEqual(settings["artwork_directories"], directories)
                    config = settings["config"]
                    config["library"]["music_library"] = self.cfg["library"]["music_library"]
                    config["scan"]["shared_artist_art_dir"] = str(self.root / "legacy-artist-art")
                    config["samples"]["sample_dir"] = str(self.root / "legacy-samples")
                    config["samples"]["sample_write"] = True
                    payload = {"config": config, "save_media_classification": False}
                    invalid = client.post(
                        "/api/settings", json={**payload, "portable_settings": '{"config":{}}'},
                        headers=headers,
                    )
                    self.assertEqual(invalid.status_code, 400, invalid.text)
                    self.assertFalse(config_file.exists())
                    if content:
                        payload["portable_settings"] = content
                    saved = client.post("/api/settings", json=payload, headers=headers)
                    self.assertEqual(saved.status_code, 200, saved.text)
                    self.assertFalse(saved.json()["setup_required"])
                    self.assertEqual(saved.json()["artwork_directories"], directories)
                    self.assertEqual(client.get("/api/settings").json()["artwork_directories"], directories)
                    self.assertFalse(client.get("/api/status").json()["setup_required"])
                    on_disk = tomllib.loads(config_file.read_text(encoding="utf-8"))
                    self.assertEqual(on_disk["storage_root"], str(storage))
                    self.assertEqual(on_disk["library"]["music_library"], self.cfg["library"]["music_library"])
                    self.assertNotIn("temporary_cache_dir", on_disk["scan"])
                    self.assertNotIn("shared_artist_art_dir", on_disk["scan"])
                    self.assertNotIn("sample_dir", on_disk["samples"])
                    self.assertTrue(on_disk["samples"]["sample_write"])
                    if content:
                        self.assertEqual(on_disk["output"]["embedded_thumbnail_size"], 600)
                        self.assertEqual(on_disk["webgui_ui"]["appearance"], "Chalk")
                    exported = client.get("/api/settings/export").text
                    self.assertTrue(exported.startswith("SPLINED-SETTINGS/1\n"))
                    self.assertNotIn("storage_root", exported)

    def test_storage_name_reconciliation_resumes_after_postgres_unavailability(self):
        from hashlib import sha256
        from pathlib import PureWindowsPath
        from webgui import storage_maintenance as maintenance
        from webgui.storage import artist_art_name_key

        storage = Storage(self.root / "v2_common")
        directory = storage.path("artist_art")
        directory.mkdir(parents=True)
        legacy_key = "name-" + sha256("straße".encode()).hexdigest()[:32]
        legacy_name = f"artist-{legacy_key}.png"
        canonical_name = f"artist-{artist_art_name_key('Straße')}.png"
        legacy, canonical = directory / legacy_name, directory / canonical_name
        for path, color, second in ((legacy, "blue", 200), (canonical, "red", 100)):
            Image.new("RGBA", (64, 64), color).save(path)
            os.utime(path, ns=(second * 10**9, second * 10**9))
        winner = legacy.read_bytes()
        staged = storage.path("staged_artwork") / "fixture.png"
        staged.parent.mkdir(parents=True)
        staged.write_bytes(b"pinned payload")
        staged_hash = sha256(staged.read_bytes()).hexdigest()
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET cover_path=?,cover_name=?,cover_names_json=? WHERE album_key=?",
                       (str(legacy), legacy_name, json.dumps([legacy_name]), self.row["album_key"]))
            db.execute("INSERT INTO web_jobs(id,kind,payload) VALUES(?,?,CAST(? AS jsonb))",
                       ("fixture-pinned", "embed-album",
                        json.dumps({"prepared_file": staged.name, "sha256": staged_hash})))
        windows_root = PureWindowsPath(r"N:\fixture\v2_common")
        windows = {
            "version": maintenance.VERSION, "windows_root": str(windows_root),
            "artists": [{"name": "Straße", "keys": [legacy_key]}],
            "opaque_references": [],
            "sqlite_references": [{
                "key": "fixture-win", "name": legacy_name, "names": json.dumps([legacy_name]),
                "path": str(windows_root / "_shared" / "art" / "artist_art" / legacy_name),
            }],
        }
        plan = maintenance.preview(storage, windows, self.db)
        self.assertEqual(len(plan["postgres_references"]), 1)
        self.assertEqual(len(plan["sqlite_references"]), 1)
        approved = json.dumps(plan).encode()
        with self.assertRaisesRegex(ValueError, "PostgreSQL is needed"):
            maintenance.apply(storage, approved, None)
        self.assertEqual(canonical.read_bytes(), winner)
        self.assertTrue(legacy.is_file())
        self.assertEqual(len(list(directory.glob("*.displaced"))), 1)
        with self.assertRaisesRegex(ValueError, "native Windows reference update"):
            maintenance.apply(storage, approved, self.db, finish=True)
        first = maintenance.apply(storage, approved, self.db)
        self.assertEqual(first["postgres_references_verified"], 1)
        self.assertTrue(legacy.is_file())
        # Exercise receipt validation independently of the native SQLite fixture.
        receipt = {"version": maintenance.VERSION, "plan_sha256": sha256(approved).hexdigest(), "references_verified": 1}
        result = maintenance.apply(storage, approved, self.db, finish=True, windows_receipt=receipt)
        self.assertEqual(result["redundant_files_removed"], 2)
        with closing(self.db.connect()) as db, db:
            row = db.execute("SELECT cover_path,cover_name FROM albums WHERE album_key=?",
                             (self.row["album_key"],)).fetchone()
            self.assertEqual((row["cover_path"], row["cover_name"]), (str(canonical), canonical_name))
            row = db.execute("SELECT payload FROM web_jobs WHERE id='fixture-pinned'").fetchone()
            self.assertEqual(row["payload"]["sha256"], staged_hash)
        self.assertEqual(staged.read_bytes(), b"pinned payload")

    def test_full_settings_backup_restores_credentials_and_active_policy_revisions(self):
        self._isolate_shared_policies()
        storage = Storage(self.root / "v2_common")
        config_path = storage.config_file
        config_path.parent.mkdir(parents=True)
        config = dict(self.cfg)
        storage.apply_to(config)
        config_path.write_text(tomlkit.dumps(config), encoding="utf-8")
        credential = storage.path("credentials_webgui") / "discogs.json"
        credential.parent.mkdir(parents=True)
        credential.write_text('{"token":"fixture-original-credential"}', encoding="utf-8")
        with TestClient(create_app(config_path, self.url, token="", start_worker=False)) as client:
            headers = {"X-SPLINED-CSRF": client.get("/api/status").json()["csrf"]}
            settings = client.get("/api/settings").json()
            settings["config"]["media_classification"]["sharing_enabled"] = True
            settings["config"]["media_classification"]["colors"]["artist_missing_art"] = ["#123456"]
            settings["config"]["library"]["ignored_subs"] = ["Fixture ignored folder"]
            settings["config"]["output"]["embedded_thumbnail_size"] = 600
            updated = client.post("/api/settings", json=settings, headers=headers)
            self.assertEqual(updated.status_code, 200, updated.text)
            settings = updated.json()

            media = client.get("/api/settings/media-state-policy").json()
            media["colors"]["red"] = "#ab1234"
            changed = client.post("/api/settings/media-state-policy", json={"policy": media}, headers=headers)
            self.assertEqual(changed.status_code, 200, changed.text)
            media = changed.json()
            comp = client.get("/api/settings/comp-report-policy").json()
            saved_policies = self._stored_shared_policies()

            password = "disposable fixture passphrase"
            browser = {"theme": "chalk", "layout": {"library": 300, "review": 420}}
            backup = client.post("/api/settings/backup", json={"password": password, "browser": browser}, headers=headers)
            self.assertEqual(backup.status_code, 200, backup.text)
            self.assertNotIn(b"fixture-original-credential", backup.content)
            self.assertEqual(list(storage.path("backup_config_webgui").glob("*.spl"))[0].read_bytes(), backup.content)
            files = unseal(backup.text, password)
            self.assertTrue({f"contracts/{name}" for name in CONTRACTS} <= files.keys())
            self.assertIn("contracts/storage-paths.json", files)
            self.assertEqual(tomllib.loads(files["config.toml"])["library"]["ignored_subs"], ["Fixture ignored folder"])
            self.assertEqual(json.loads(files["postgres/media-classification-settings.json"])["settings"]["colors"]["artist_missing_art"], ["#123456"])
            self.assertEqual(json.loads(files["postgres/media-state-classification.json"])["policy"], media)
            self.assertEqual(json.loads(files["postgres/comp-report-policy.json"])["policy"], comp)
            self.assertEqual(json.loads(files["credentials/discogs.json"])["token"], "fixture-original-credential")

            settings["config"]["output"]["embedded_thumbnail_size"] = 900
            settings["config"]["library"]["ignored_subs"] = []
            settings["config"]["media_classification"]["colors"]["artist_missing_art"] = ["#554433"]
            modified = client.post("/api/settings", json=settings, headers=headers)
            self.assertEqual(modified.status_code, 200, modified.text)
            changed_policy = json.loads(json.dumps(media))
            changed_policy["colors"]["red"] = "#123456"
            changed = client.post("/api/settings/media-state-policy", json={"policy": changed_policy}, headers=headers)
            self.assertEqual(changed.status_code, 200, changed.text)
            credential.write_text('{"token":"new-credential"}', encoding="utf-8")
            changed_config = config_path.read_bytes()
            changed_policies = self._stored_shared_policies()
            payload = {"archive": backup.text, "password": password}
            rejected = client.post("/api/settings/restore", json={**payload, "password": "wrong"}, headers=headers)
            self.assertEqual(rejected.status_code, 400, rejected.text)
            self.assertEqual(config_path.read_bytes(), changed_config)
            self.assertEqual(self._stored_shared_policies(), changed_policies)

            atomic_write = core.atomic_write
            def fail_config_write(path, data):
                if path == config_path:
                    raise OSError("fixture publication failure")
                return atomic_write(path, data)

            with patch.object(core, "atomic_write", side_effect=fail_config_write):
                failed = client.post("/api/settings/restore", json=payload, headers=headers)
            self.assertEqual(failed.status_code, 400, failed.text)
            self.assertEqual(config_path.read_bytes(), changed_config)
            self.assertEqual(self._stored_shared_policies(), changed_policies)
            self.assertEqual(json.loads(credential.read_text(encoding="utf-8"))["token"], "new-credential")

            restored = client.post("/api/settings/restore", json=payload, headers=headers)
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertEqual(restored.json()["browser"], browser)
            self.assertEqual(json.loads(credential.read_text(encoding="utf-8"))["token"], "fixture-original-credential")
            config = tomllib.loads(config_path.read_text(encoding="utf-8"))
            self.assertEqual(config["storage_root"], str(storage.root))
            self.assertEqual(config["database"]["url"], self.url)
            self.assertEqual(config["library"]["ignored_subs"], ["Fixture ignored folder"])
            self.assertEqual(config["output"]["embedded_thumbnail_size"], 600)
            policies = self._stored_shared_policies()
            for before, after in zip(saved_policies, policies):
                self.assertEqual(after["policy"], before["policy"])
                self.assertGreater(after["revision"], before["revision"])
            self.assertEqual(shared_snapshot(self.db)[1]["colors"]["artist_missing_art"], ["#123456"])

            unprotected = client.post("/api/settings/backup", json={"browser": browser}, headers=headers)
            self.assertEqual(unprotected.status_code, 200, unprotected.text)
            self.assertIn("payload", unprotected.json())
            self.assertEqual(unseal(unprotected.text)["credentials/discogs.json"], files["credentials/discogs.json"])
            no_password = client.post("/api/settings/restore", json={"archive": unprotected.text}, headers=headers)
            self.assertEqual(no_password.status_code, 200, no_password.text)
            managed = storage.path("backup_config_webgui")
            encrypted_path = managed / backup.headers["Content-Disposition"].split('"')[1]
            replacement = managed / unprotected.headers["Content-Disposition"].split('"')[1]
            reset_url = "/api/settings/backup/reset"
            selected = {"filename": encrypted_path.name, "archive": backup.text}
            self.assertEqual(client.post(reset_url, json=selected, headers=headers).status_code, 400)
            self.assertEqual(encrypted_path.read_bytes(), backup.content)
            mismatch = client.post(reset_url, json={**selected, "filename": replacement.name, "confirm_delete": True}, headers=headers)
            self.assertEqual(mismatch.status_code, 400)
            self.assertEqual(replacement.read_bytes(), unprotected.content)
            traversal = client.post(reset_url, json={**selected, "filename": "../" + encrypted_path.name, "confirm_delete": True}, headers=headers)
            self.assertEqual(traversal.json(), {"deleted": False})
            self.assertEqual(encrypted_path.read_bytes(), backup.content)
            reset = client.post(reset_url, json={**selected, "confirm_delete": True}, headers=headers)
            self.assertEqual(reset.json(), {"deleted": True})
            self.assertFalse(encrypted_path.exists())
            self.assertEqual(replacement.read_bytes(), unprotected.content)

        receiving = Storage(self.root / "new" / "v2_common")
        fresh = create_app(receiving.config_file, self.url, token="", start_worker=False)
        with TestClient(fresh) as client:
            status = client.get("/api/status").json()
            self.assertTrue(status["setup_required"])
            new_headers = {"X-SPLINED-CSRF": status["csrf"]}
            recovered = client.post("/api/settings/restore", json=payload, headers=new_headers)
            self.assertEqual(recovered.status_code, 200, recovered.text)
            self.assertFalse(client.get("/api/status").json()["setup_required"])
            config = tomllib.loads(receiving.config_file.read_text(encoding="utf-8"))
            self.assertEqual(config["storage_root"], str(receiving.root))
            copied = receiving.path("credentials_webgui") / "discogs.json"
            self.assertEqual(json.loads(copied.read_text(encoding="utf-8"))["token"], "fixture-original-credential")

    def test_media_classification_sync_preserves_local_settings_and_policy_rows(self):
        app = create_app(self.config, self.url, token="", start_worker=False)
        with TestClient(app) as client:
            status = client.get("/api/status").json()
            headers = {"X-Splined-CSRF": status["csrf"]}
            saved = client.get("/api/settings").json()
            local = saved["config"]["media_classification"]
            local["colors"]["comp_complete"] = ["#126789"]
            local["colors"]["album_name_comp_pending"] = ["#116688"]
            self.assertEqual(client.post("/api/settings", json=saved, headers=headers).status_code, 200)
            self.assertIsNone(shared_snapshot(self.db))
            policies = self._stored_shared_policies()

            saved["config"]["media_classification"]["sharing_enabled"] = True
            enabled = client.post("/api/settings", json=saved, headers=headers)
            self.assertEqual(enabled.status_code, 200, enabled.text)
            shared = enabled.json()
            revision, peer_settings = shared_snapshot(self.db)
            self.assertEqual(revision, shared["media_classification_revision"])
            self.assertEqual(peer_settings["colors"]["comp_complete"], ["#126789"])
            self.assertEqual(peer_settings["colors"]["album_name_comp_pending"], ["#116688"])
            self.assertEqual(peer_settings["colors"]["comp_default"], ["#FB46EC"])
            self.assertNotIn("media_classification_local", shared["config"])

            peer_settings["colors"]["comp_complete"] = ["#427ABC"]
            peer_settings["colors"]["album_name_comp_pending"] = ["#CC33BB"]
            peer_settings["ranks"].update(artist_missing_art=2, album_name_comp_pending=1)
            peer_settings["types"]["album_name_comp_pending"] = "ALBUM"
            peer_settings["enabled"]["album_name_comp_pending"] = False
            peer_settings["ranks"].update(comp_complete=3, comp_error=4)
            peer_settings["enabled"]["comp_error"] = False
            peer_settings["disabled"]["album_dot"] = True
            peer_settings["webp"]["dot_cover_present"] = True
            peer_settings["banners"]["compiled"]["name"] = "PEER BANNER"
            updated_revision, peer_settings = shared_snapshot(self.db, peer_settings, revision)

            for _ in range(60):
                incoming = client.get("/api/status").json()
                if incoming["media_classification_revision"] == updated_revision:
                    break
                time.sleep(.1)
            self.assertEqual(incoming["media_classification"], peer_settings)
            self.assertEqual(self.services.detect_index_changes()["outstanding"], 0)

            shared["config"]["media_classification"]["colors"]["comp_complete"] = ["#111111"]
            stale = client.post("/api/settings", json=shared, headers=headers)
            self.assertGreaterEqual(stale.status_code, 400)
            self.assertEqual(shared_snapshot(self.db), (updated_revision, peer_settings))

            live = client.get("/api/settings").json()
            live["config"]["media_classification"]["sharing_enabled"] = False
            disabled = client.post("/api/settings", json=live, headers=headers)
            self.assertEqual(disabled.status_code, 200, disabled.text)
            settings = disabled.json()["config"]["media_classification"]
            self.assertEqual(settings["colors"]["comp_complete"], ["#126789"])
            self.assertEqual(settings["colors"]["album_name_comp_pending"], ["#116688"])
            self.assertFalse(settings["sharing_enabled"])
            self.assertIsNone(disabled.json()["media_classification_revision"])
            self.assertEqual(shared_snapshot(self.db), (updated_revision, peer_settings))
            self.assertEqual(self._stored_shared_policies(), policies)

    def test_media_classification_shared_rev5_upgrade_is_idempotent(self):
        legacy = {
            "version": 1, "sharing_enabled": True,
            "colors": {"artist_default": ["#102030"]},
            "banners": {"compiled": {"name": "CUSTOM"}},
        }
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "INSERT INTO media_classification_settings (revision, settings) VALUES (5, %s)",
                (Jsonb(legacy),),
            )
        revision, settings = shared_snapshot(self.db)
        self.assertEqual(revision, 6)
        self.assertEqual(settings["version"], 2)
        self.assertEqual(settings["banners"]["compiled"]["name"], "CUSTOM")
        self.assertNotIn("artist_default", settings["colors"])
        self.assertTrue(settings["enabled"]["dot_animated_webp"])
        self.assertEqual(shared_snapshot(self.db), (revision, settings))

    def test_startup_reconciles_persisted_media_state_once_and_preserves_comp(self):
        self._isolate_shared_policies()
        canonical = json.loads(media_policy.DEFAULT_POLICY.read_text(encoding="utf-8"))
        outdated = json.loads(media_policy.DEFAULT_POLICY.read_text(encoding="utf-8"))
        # Metadata from the deployed v2 predecessor. Leave its rule ordering,
        # references, and card frames compatible with the current reader.
        outdated["artist"]["description"] = (
            "Artist file-list names are an aggregate of Artist Art plus independently "
            "classified Album and COMP-track evidence."
        )
        outdated["album"]["description"] = (
            "Album names and status dots are independent of the Artist aggregate. "
            "Multiple dots may apply; ranked_name_states selects the single Album file-list name color."
        )
        outdated["artist"]["ranked_states"][-1]["label"] = "All Artist Albums Complete"
        outdated["artist"]["ranked_states"][1]["label"] = "Custom missing art label"
        outdated["colors"]["red"] = "#ab1234"
        outdated["light_colors"]["red"] = "#812345"
        outdated["database_monitor"]["poll_seconds"] = 240
        outdated["database_monitor"]["states"]["good"]["label"] = "Custom status"
        for dot in outdated["album"]["status_dots"][:-1]:
            dot["auxiliary"] = False
        comp = json.loads(comp_report_policy.DEFAULT_POLICY.read_text(encoding="utf-8"))
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "INSERT INTO media_state_classification_policy (policy,revision,updated_by) "
                "VALUES (%s,6,'windows-settings')",
                (Jsonb(outdated),),
            )
            db.raw.execute(
                "INSERT INTO comp_report_policy (policy,revision,updated_by) "
                "VALUES (%s,3,'windows-settings')",
                (Jsonb(comp),),
            )
        before, comp_before = self._stored_shared_policies()
        expected = json.loads(json.dumps(outdated))
        for scope in ("artist", "album"):
            expected[scope]["description"] = canonical[scope]["description"]
        expected["artist"]["ranked_states"][-1]["label"] = (
            canonical["artist"]["ranked_states"][-1]["label"]
        )
        self.assertEqual(before["policy"], outdated)

        app = create_app(self.config, self.url, token="", start_worker=False)
        with TestClient(app) as client:
            # Read the database before visiting Settings. This proves startup
            # performed the write independently of the GET or a Settings Save.
            persisted, comp_persisted = self._stored_shared_policies()
            self.assertEqual(app.state.context.media_state_policy_revision, 7)
            self.assertEqual(persisted["revision"], before["revision"] + 1)
            self.assertEqual(persisted["policy"], expected)
            self.assertEqual(comp_persisted, comp_before)
            self.assertEqual(client.get("/api/status").json()["media_state_policy"], expected)
            for endpoint, expected_policy in (
                ("media-state-policy", expected),
                ("comp-report-policy", comp),
            ):
                response = client.get("/api/settings/" + endpoint)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), expected_policy)
            editor = client.get("/api/settings/media-state-policy?editor=1").json()
            self.assertEqual(editor["policy"], expected)
            self.assertEqual(json.loads(editor["editor_json"]), expected)
            self.assertEqual(self._stored_shared_policies(), (persisted, comp_before))

        restarted = create_app(self.config, self.url, token="", start_worker=False)
        with TestClient(restarted) as client:
            self.assertEqual(restarted.state.context.media_state_policy_revision, 7)
            self.assertEqual(client.get("/api/settings/media-state-policy").json(), expected)
            self.assertEqual(self._stored_shared_policies(), (persisted, comp_before))

    def test_default_policy_editor_preserves_packaged_json_text(self):
        self._isolate_shared_policies()
        source = media_policy.DEFAULT_POLICY.read_text(encoding="utf-8")
        policy = json.loads(source)
        for dot in policy["album"]["status_dots"][:-1]:
            dot["auxiliary"] = False
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "INSERT INTO media_state_classification_policy (policy,revision) VALUES (%s,4)",
                (Jsonb(policy),),
            )

        app = create_app(self.config, self.url, token="", start_worker=False)
        with TestClient(app) as client:
            before = self._stored_shared_policies()
            editor = client.get("/api/settings/media-state-policy?editor=1").json()
            self.assertEqual(editor, {"policy": policy, "editor_json": source})
            self.assertEqual(self._stored_shared_policies(), before)
            policy["colors"]["red"] = "#ab1234"
            client.headers["X-SPLINED-CSRF"] = client.get("/api/status").json()["csrf"]
            response = client.post("/api/settings/media-state-policy?editor=1", json={"policy": policy})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(json.loads(response.json()["editor_json"]), policy)
            persisted, _ = self._stored_shared_policies()
            self.assertEqual(persisted["revision"], 5)
            self.assertEqual(persisted["policy"], policy)

    def test_media_state_loader_preserves_current_or_unrecognized_valid_metadata(self):
        self._isolate_shared_policies()
        current = json.loads(media_policy.DEFAULT_POLICY.read_text(encoding="utf-8"))
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "INSERT INTO media_state_classification_policy (policy,revision) VALUES (%s,4)",
                (Jsonb(current),),
            )
        for kind, error in (
            ("current", None),
            ("unrecognized compatible", None),
            ("configurable ranking", None),
            ("incompatible schema", "unsupported schema_version"),
            ("incompatible identity", "unsupported media-state policy_id"),
        ):
            with self.subTest(kind=kind):
                if kind != "current":
                    edited = json.loads(json.dumps(current))
                    edited["artist"]["description"] = "Unrecognized policy metadata"
                    if kind == "incompatible schema":
                        edited["schema_version"] = 2
                    elif kind == "incompatible identity":
                        edited["policy_id"] = "splined-media-state-v3"
                    elif kind == "configurable ranking":
                        edited["artist"]["ranked_states"].reverse()
                    with closing(self.db.connect()) as db, db:
                        db.raw.execute(
                            "UPDATE media_state_classification_policy SET policy=%s WHERE singleton",
                            (Jsonb(edited),),
                        )
                before = self._stored_shared_policies()
                if error:
                    with self.assertRaisesRegex(ValueError, error):
                        media_policy.database_media_state_policy(self.db)
                else:
                    result = media_policy.database_media_state_policy(self.db)
                    self.assertEqual(result["policy"], before[0]["policy"])
                    self.assertEqual(result["revision"], 4)
                self.assertEqual(self._stored_shared_policies(), before)

    def payload(self):
        return {
            "album_id": self.row["album_key"],
            "image": self.services.catalog.image(self.cover),
            "adjustments": {"Brightness": 40},
        }

    def test_art004_incompatible_saved_separator_preserves_published_catalog(self):
        profile = r"(?<=feat\.)\s+"
        persisted = tomllib.loads(self.config.read_text(encoding="utf-8"))
        persisted["scan"]["artist_separator_regex"] = profile
        self.config.write_text(tomlkit.dumps(persisted), encoding="utf-8")
        runtime = Runtime(self.config, self.db)
        self.addCleanup(runtime.close)
        services = Services(runtime)
        self.assertIn("Incompatible Artist separator", services.artist_separator_warning())

        def generation():
            with closing(self.db.connect()) as db:
                return db.execute(
                    "SELECT active_generation_id,maintenance_generation_id FROM "
                    "catalog_index_state WHERE singleton=TRUE"
                ).fetchone()

        before = generation()
        usable = services.catalog.artists("")
        self.assertTrue(usable)
        cfg = runtime.settings()
        cfg["webgui_ui"] = {"animate_webp_preview": True}
        runtime.save_settings(cfg)
        services.reload_settings()
        with self.assertRaisesRegex(ValueError, "Incompatible Artist separator"):
            services.refresh_index(mode="full")
        self.assertEqual(generation(), before)
        self.assertEqual(services.catalog.artists(""), usable)
        saved = tomllib.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(saved["scan"]["artist_separator_regex"], profile)

        cfg["scan"]["artist_separator_regex"] = r"\s+feat\.?\s+"
        runtime.save_settings(cfg)
        services.reload_settings()
        self.assertEqual(services.artist_separator_warning(), "")
        with self.assertRaisesRegex(ValueError, "Artist separator settings changed"):
            services.refresh_index(mode="full")
        self.assertEqual(generation(), before)

    def test_art004_original_inventory_preserves_owner_and_credit_slots(self):
        case = json.loads((Path(__file__).parents[4] / ".github/test-data/artist-identity-conformance.json")
                          .read_text(encoding="utf-8"))["local_inventory_case"]
        folder = self.runtime.music / "Unrelated physical folder" / case["album"]
        folder.mkdir(parents=True)
        track = folder / "01.flac"
        sf.write(track, np.zeros((4410, 2)), 44100)
        audio = FLAC(track)
        for key, value in {
            "title": "Fixture track",
            "album": case["album"],
            "albumartist": case["album_artist"],
            "musicbrainz_albumid": case["album_mbid"],
            "artist": case["track_artists"],
            "musicbrainz_artistid": case["track_artist_mbids"],
        }.items():
            audio[key] = value
        audio.save()
        original = track.read_bytes()
        self.services.refresh_index(mode="full")
        album_key = "mbid:" + case["album_mbid"]
        with closing(self.db.connect()) as db:
            row = db.execute("SELECT artist_key FROM albums WHERE album_key=?", (album_key,)).fetchone()
            self.assertEqual(row["artist_key"], case["expected_owner_key"])
            row = db.execute("SELECT artist_name,musicbrainz_artistid FROM tracks WHERE album_key=?", (album_key,)).fetchone()
            self.assertEqual(row["artist_name"].split("\x1f"), case["track_artists"])
            self.assertEqual(row["musicbrainz_artistid"].split(","), case["track_artist_mbids"])
            original_credit = db.execute(
                "SELECT payload_json FROM cache_entries WHERE album_key=? AND cache_type='art004-track'",
                (album_key,),
            ).fetchone()
            captured = json.loads(original_credit["payload_json"])
            self.assertEqual(captured["artist"].split("\x1f"), case["track_artists"])
            self.assertEqual(captured["album_artist"], case["album_artist"])
            self.assertEqual(captured["album_artist_mbids"], "")
            self.assertEqual(captured["tag_source"], "native-tags")
            projected = self.services.catalog._projected_track_artists(db)
            credits = [credit
                       for identity in ("aaprocky", "localowner")
                       for track_slots in projected[identity]["track_credits"][album_key].values()
                       for credit in track_slots]
            self.assertEqual(credits, case["positioned_credits"])
        listed = [item for item in self.services.catalog.artists("")
                  if item["name"] in case["expected_artist_names"]]
        self.assertEqual([item["name"] for item in listed], case["expected_artist_names"])
        self.assertEqual([item["albums"] for item in listed], [1, 1])
        searched = self.services.catalog.artists(case["literal_artist_query"])
        self.assertEqual([item["id"] for item in searched], [listed[0]["id"]])
        overview = self.services.catalog.artist(listed[0]["id"])
        self.assertEqual([(item["id"], item["featured"]) for item in overview["albums"]], [(album_key, True)])
        self.assertEqual(track.read_bytes(), original)
        staged = self.services.stage_album(
            {"album_id": album_key, "image": self.services.catalog.image(self.cover)}
        )
        self.assertTrue(self.services.embed_album(staged)["verified"])
        with closing(self.db.connect()) as db:
            evidence = db.execute(
                "SELECT cache_entries.payload_json,tracks.file_size,tracks.file_mtime_ns "
                "FROM tracks JOIN cache_entries ON cache_entries.cache_key='art004:track:'||tracks.track_key "
                "WHERE tracks.album_key=?", (album_key,),
            ).fetchone()
            after = json.loads(evidence["payload_json"])
            self.assertNotEqual(evidence["file_size"], captured["file_size"])
            self.assertEqual(after, dict(captured, file_size=evidence["file_size"],
                                         file_mtime_ns=evidence["file_mtime_ns"]))
        self.assertEqual(
            [(item["id"], item["featured"]) for item in self.services.catalog.artist(listed[0]["id"])["albums"]],
            [(album_key, True)],
        )

    def test_art004_backslash_projection_on_existing_and_refreshed_catalogs(self):
        case = json.loads((Path(__file__).parents[4] / ".github/test-data/artist-identity-conformance.json")
                          .read_text(encoding="utf-8"))["backslash_inventory_case"]
        catalog = self.services.catalog
        owner, guest = case["owner"], case["guest"]
        owner_mbid, guest_mbid = case["track_artist_mbids"]
        album_key = "mbid:" + case["release_id"]
        compound = normalized_artist_identity(case["joined_credit"])

        def write_track(folder, frames):
            path = self.runtime.music / owner / folder / "01.mp3"
            path.parent.mkdir(parents=True)

            def syncsafe(size):
                return bytes((size >> shift) & 0x7F for shift in (21, 14, 7, 0))

            tag = bytearray()
            for frame, text in frames:
                value = b"\x03" + text.encode("utf-8")
                tag.extend(frame.encode("ascii") + syncsafe(len(value)) + b"\0\0" + value)
            audio = (b"\xff\xfb\x90\x64" + bytes(413)) * 8
            path.write_bytes(b"ID3\x04\x00\x00" + syncsafe(len(tag)) + tag + audio)
            return path

        write_track(case["other_album"].rstrip("?"), [
            ("TIT2", case["other_track_title"]), ("TALB", case["other_album"]),
            ("TPE2", owner), ("TPE1", owner),
        ])
        track = write_track(case["joined_album"], [
            ("TIT2", case["track_title"]), ("TALB", case["joined_album"]),
            ("TPE2", owner), ("TPE1", case["joined_credit"]),
            ("TXXX", f"MUSICBRAINZ_ARTISTID\0{owner_mbid}; {guest_mbid}"),
            ("TXXX", f"MUSICBRAINZ_ALBUMARTISTID\0{owner_mbid}"),
            ("TXXX", f"MusicBrainz Release Artist Id\0{case['conflicting_owner_mbid']}"),
            ("TXXX", f"MUSICBRAINZ_ALBUMID\0{case['release_id']}"),
        ])
        original_bytes = track.read_bytes()
        self.services.refresh_index(mode="full")

        def assert_catalog(original_available):
            found = catalog.artists(case["query"])
            self.assertEqual([(row["name"], row["albums"]) for row in found], [(owner, 2)])
            overview = catalog.artist(found[0]["id"], require_eligible=True)
            self.assertEqual(overview["name"], owner)
            self.assertCountEqual(
                [album["name"] for album in overview["albums"]],
                [case["joined_album"], case["other_album"]],
            )
            self.assertFalse(any(album["featured"] for album in overview["albums"]))
            guest_row, = catalog.artists(guest)
            self.assertEqual(guest_row["name"], guest)
            self.assertEqual(
                [(album["id"], album["featured"]) for album in
                 catalog.artist(guest_row["id"], require_eligible=True)["albums"]],
                [(album_key, True)],
            )
            with closing(catalog._connect_artist_catalog()) as db:
                projected = catalog._projected_track_artists(db)
                self.assertNotIn(compound, projected)
                slots = []
                for label in (owner, guest):
                    row = projected[normalized_artist_identity(label)]
                    self.assertEqual(row["album_owners"][album_key], [f"mbid:{owner_mbid}", owner])
                    slots.extend(slot for track_slots in row["track_credits"][album_key].values()
                                 for slot in track_slots)
                self.assertEqual(slots, case["positioned_credits"])
                raw = db.execute(
                    "SELECT tracks.artist_name,tracks.musicbrainz_artistid,albums.artist_key,"
                    "cache_entries.payload_json FROM tracks JOIN albums USING(album_key) "
                    "LEFT JOIN cache_entries ON cache_entries.cache_key='art004:track:'||tracks.track_key "
                    "WHERE tracks.album_key=?", (album_key,),
                ).fetchone()
                self.assertEqual(raw["artist_key"], f"mbid:{owner_mbid}")
                self.assertEqual(raw["artist_name"], case["joined_credit"])
                self.assertEqual(ordered_artist_mbids(raw["musicbrainz_artistid"]), case["track_artist_mbids"])
                if original_available:
                    evidence = json.loads(raw["payload_json"])
                    self.assertEqual(evidence["artist"], case["joined_credit"])
                    self.assertEqual(evidence["album_artist"], owner)
                    self.assertEqual(ordered_artist_mbids(evidence["mbids"]), case["track_artist_mbids"])
                    self.assertCountEqual(
                        ordered_artist_mbids(evidence["album_artist_mbids"]),
                        [owner_mbid, case["conflicting_owner_mbid"]],
                    )
                else:
                    self.assertIsNone(raw["payload_json"])

        # Simulate a published catalog predating the original-credit sidecar.
        # Its stale cached projection must expire without a catalog generation change.
        with closing(self.db.connect()) as db, db:
            db.execute("DELETE FROM cache_entries WHERE cache_type='art004-track' AND album_key=?",
                       (album_key,))
        with patch("webgui.catalog.ARTIST_CREDIT_EVIDENCE_VERSION", 12):
            with closing(catalog._connect_artist_catalog()) as db:
                generation = catalog._artist_projection_generation(db)
                stale_token = catalog._artist_projection_token(generation, db)
            catalog._save_persisted_artist_projection(stale_token, {compound: {}})
        catalog.invalidate_artist_projection(discard_persisted=False)
        with closing(self.db.connect()) as db:
            stale = db.execute("SELECT payload_json FROM cache_entries WHERE cache_key=?",
                               (ARTIST_PROJECTION_CACHE_KEY,)).fetchone()
            self.assertEqual(json.loads(stale["payload_json"])["token"], stale_token)
        assert_catalog(original_available=False)
        with closing(self.db.connect()) as db:
            replaced = db.execute("SELECT payload_json FROM cache_entries WHERE cache_key=?",
                                  (ARTIST_PROJECTION_CACHE_KEY,)).fetchone()
            self.assertNotEqual(json.loads(replaced["payload_json"])["token"], stale_token)

        self.services.refresh_index(mode="full")
        assert_catalog(original_available=False)

        # A changed file stamp makes the real refresh path inspect its original tags.
        stamp = track.stat()
        os.utime(track, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 2_000_000_000))
        self.services.refresh_index(mode="full")
        assert_catalog(original_available=True)
        self.assertEqual(track.read_bytes(), original_bytes)

    def test_art004_owner_labels_and_membership_use_the_same_published_albums(self):
        case = json.loads((Path(__file__).parents[4] / ".github/test-data/artist-identity-conformance.json")
                          .read_text(encoding="utf-8"))["local_inventory_case"]["owner_label_evidence"]
        for title, artist, release in case["albums"]:
            folder = self.runtime.music / "Different Folder" / title
            folder.mkdir(parents=True)
            path = folder / "01.flac"
            sf.write(path, np.zeros((4410, 2)), 44100)
            audio = FLAC(path)
            for field, value in {
                "title": title, "album": title, "albumartist": artist,
                "musicbrainz_albumartistid": case["artist_mbid"],
                "musicbrainz_albumid": release,
            }.items():
                if value:
                    audio[field] = value
            audio.save()
        self.services.refresh_index(mode="full")
        catalog = self.services.catalog
        catalog.various_artist_path = catalog.soundtracks_path = catalog.curated_compilations_path = None
        rows, artist_total = catalog.artist_list(case["literal_alias"])
        [listed] = rows
        self.assertEqual(len(catalog.artists("")), artist_total)
        self.assertEqual(catalog.artist_list("no matching Artist"), ([], artist_total))
        self.assertEqual((listed["name"], listed["albums"]), (case["expected_display"], 3))
        overview = catalog.artist(listed["id"], require_eligible=True)
        self.assertEqual({album["name"] for album in overview["albums"]}, {
            row[0] for row in case["albums"]
        })
        first, second, last = overview["albums"]
        catalog.set_album_category(first["id"], "various-artists")
        catalog.set_album_category(second["id"], "fallback")
        self.assertEqual(catalog.artist_list("no matching Artist"), ([], artist_total))
        catalog.set_album_category(last["id"], "soundtracks")
        self.assertEqual(catalog.artist_list("no matching Artist"), ([], artist_total - 1))
        self.assertEqual(catalog.artists(case["literal_alias"]), [])
        with self.assertRaises(KeyError):
            catalog.artist(listed["id"], require_eligible=True)
        catalog.set_album_category(last["id"], "artist")
        self.assertEqual(catalog.artist_list("no matching Artist"), ([], artist_total))

    def test_database_pool_bounds_concurrent_connections_without_eager_startup(self):
        database = Database(self.url, pool_max_size=2, pool_timeout=1.0)
        self.assertEqual(
            database.pool_stats(),
            {
                "max_size": 2,
                "pool_size": 0,
                "pool_available": 0,
                "requests_waiting": 0,
            },
        )
        first = database.connect()
        second = database.connect()
        try:
            started = time.perf_counter()
            with self.assertRaises(PoolTimeout):
                database.connect()
            self.assertLess(time.perf_counter() - started, 2.0)
            stats = database.pool_stats()
            self.assertEqual(stats["max_size"], 2)
            self.assertLessEqual(stats["pool_size"], 2)
        finally:
            first.close()
            second.close()
        indexing = database.connect()
        try:
            started = time.perf_counter()
            with closing(database.connect()) as interactive:
                self.assertEqual(interactive.execute("SELECT 1 AS ready").fetchone()["ready"], 1)
            self.assertLess(
                time.perf_counter() - started,
                0.5,
                "one long-lived indexing connection must leave capacity for status reads",
            )
        finally:
            indexing.close()
        database.close()

    def test_database_connection_context_returns_session_to_pool(self):
        database = Database(self.url, pool_max_size=1, pool_timeout=1.0)
        try:
            # The database monitor uses this direct context-manager form every
            # few minutes. Repeating it must never exhaust the bounded pool.
            for _ in range(3):
                with database.connect() as db:
                    self.assertEqual(
                        db.execute("SELECT 1 AS ready").fetchone()["ready"], 1
                    )
            stats = database.pool_stats()
            self.assertEqual(stats["pool_size"], 1)
            self.assertEqual(stats["pool_available"], 1)
            self.assertEqual(stats["requests_waiting"], 0)
        finally:
            database.close()

    def test_catalog_refresh_performs_no_remote_provider_requests(self):
        with patch.object(core.Http, "get") as get:
            result = self.services.refresh_index()
        get.assert_not_called()
        with closing(self.db.connect()) as db:
            timings = db.execute(
                "SELECT timings FROM catalog_generations "
                "WHERE generation_id=?",
                (result["generation_id"],),
            ).fetchone()["timings"]
        self.assertEqual(timings["album_tag_reads"], 0)
        self.assertEqual(
            timings["resource_budget"],
            {
                "index_workers": 1,
                "metadata_readers": 16,
                "maximum_batch_albums": 64,
                "postgresql_connections": 8,
                "remote_provider_requests": 0,
            },
        )

    def test_musicbrainz_artwork_preview_imports_only_verified_release_art(self):
        rendered = BytesIO()
        Image.new("RGB", (640, 480), "teal").save(rendered, format="JPEG")
        response = SimpleNamespace(status_code=200, content=rendered.getvalue())
        release_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        with patch.object(core.Http, "get", return_value=response) as get:
            result = self.services.musicbrainz_artwork_preview(
                {"release_id": release_id, "release_group_id": ""}
            )

        self.assertTrue(result["image"].startswith("/api/image/"))
        self.assertEqual((result["width"], result["height"]), (640, 480))
        self.assertEqual(self.services.catalog.image_bytes(result["image"]), rendered.getvalue())
        self.assertEqual(
            get.call_args.args[0],
            f"https://coverartarchive.org/release/{release_id}/front",
        )

    def test_database_reset_empties_application_data_and_preserves_schema_and_admin(self):
        with closing(self.db.connect()) as db, db:
            db.execute(
                "INSERT INTO web_admin_accounts(username_key,username,password_algorithm,"
                "password_salt,password_hash) VALUES(?,?,?,?,?)",
                ("owner", "Owner", "fixture", "salt", "hash"),
            )
            db.raw.execute(
                "INSERT INTO web_jobs(id,kind,state,payload) VALUES(%s,%s,%s,%s)",
                (uuid4().hex, "index", "staged", Jsonb({"mode": "full"})),
            )

        result = self.db.reset_application_data()

        self.assertGreater(result["removed"]["artists"], 0)
        self.assertGreater(result["removed"]["albums"], 0)
        self.assertGreater(result["removed"]["tracks"], 0)
        with closing(self.db.connect()) as db:
            for table in ("artists", "albums", "tracks", "web_jobs", "web_audit"):
                with self.subTest(table=table):
                    self.assertEqual(db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM web_admin_accounts").fetchone()[0], 1)
            self.assertGreater(db.execute("SELECT count(*) FROM web_schema_versions").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM sqlite_reconciliation_settings").fetchone()[0], 1)
            index = db.raw.execute(
                "SELECT 1 FROM pg_indexes WHERE schemaname=current_schema() "
                "AND indexname='idx_albums_artist'"
            ).fetchone()
            self.assertIsNotNone(index)

    def test_authenticated_database_reset_endpoint_requires_exact_target_confirmation(self):
        self.runtime.close()  # The API owns its runtime for this test.
        app = create_app(self.config, self.url, token="test-access", start_worker=True)
        with TestClient(app) as client:
            status = client.get("/api/status").json()
            client.headers["X-SPLINED-CSRF"] = status["csrf"]
            setup = client.post(
                "/api/admin/setup",
                json={
                    "username": "administrator",
                    "password": "StrongPassword123",
                    "confirmation": "StrongPassword123",
                    "token": "test-access",
                },
            )
            self.assertEqual(setup.status_code, 200, setup.text)
            target = client.get("/api/database/reset-target").json()["target"]
            rejected = client.post(
                "/api/database/reset",
                json={"target": target, "confirmation": "RESET wrong-target"},
            )
            self.assertEqual(rejected.status_code, 400, rejected.text)
            self.assertTrue(client.get("/api/artists").json())

            reset = client.post(
                "/api/database/reset",
                json={"target": target, "confirmation": f"RESET {target}"},
            )
            self.assertEqual(reset.status_code, 200, reset.text)
            result = reset.json()
            self.assertTrue(result["ready_for_full_index"])
            self.assertGreater(result["removed"]["artists"], 0)
            self.assertEqual(client.get("/api/artists").json(), [])
            self.assertEqual(client.get("/api/settings").status_code, 200)

    @staticmethod
    def set_flac_embedded_cover(
        path: Path, side: int | None, *, height: int | None = None
    ):
        audio = FLAC(path)
        audio.clear_pictures()
        if side is not None:
            final_height = side if height is None else height
            rendered = BytesIO()
            Image.new("RGB", (side, final_height), "purple").save(rendered, format="JPEG")
            picture = Picture()
            picture.type = 3
            picture.mime = "image/jpeg"
            picture.width = side
            picture.height = final_height
            picture.depth = 24
            picture.data = rendered.getvalue()
            audio.add_picture(picture)
        audio.save()

    def make_comp_track(self, folder_name, *, recording_id=True):
        folder = self.root / "music" / "Compilations" / folder_name
        folder.mkdir(parents=True)
        target = folder / "01 Test Artist - Track 1.flac"
        shutil.copyfile(self.files[0], target)
        audio = FLAC(target)
        del audio["musicbrainz_albumid"]
        del audio["musicbrainz_albumartistid"]
        if not recording_id:
            del audio["musicbrainz_trackid"]
        audio["albumartist"] = "Various Artists"
        audio["album"] = folder_name
        audio.save()
        self.services.refresh_index(mode="full")
        with closing(self.db.connect()) as db:
            row = db.execute(
                "SELECT * FROM albums WHERE path=?", (str(folder),)
            ).fetchone()
        track = self.services.hydrate_tracks(row["album_key"])[0]
        return row, track, target

    def test_comp_status_reports_existing_front_art_without_recording_completion(self):
        album, track, target = self.make_comp_track("Compilation with unrecorded artwork")
        self.set_flac_embedded_cover(target, 1200)
        args = album["album_key"], track["track_key"]
        status = self.services.catalog.comp_track_status(*args, include_coordination=True)
        self.assertEqual(status["status"], "blue")
        self.assertTrue(status["artwork_present"])
        self.assertEqual((status["width"], status["height"]), (1200, 1200))
        self.assertFalse(status["repairable"])
        with closing(self.db.connect()) as db:
            self.assertIsNone(db.execute(
                "SELECT 1 FROM compilation_track_artwork WHERE track_path=?", (str(target),)
            ).fetchone())

        self.set_flac_embedded_cover(target, None)
        status = self.services.catalog.comp_track_status(*args, include_coordination=True)
        self.assertEqual(status["status"], "blue")
        self.assertFalse(status["artwork_present"])

    def test_webgui_restores_artist_album_and_comp_classification_from_previous_runtime(self):
        comp_album, comp_track, target = self.make_comp_track("Recorded COMP")
        catalog = self.services.catalog
        side = catalog.comp_thumbnail_side
        self.set_flac_embedded_cover(target, side)
        for path in self.files:
            self.set_flac_embedded_cover(path, side)
        artist_id = self.row["artist_key"]
        album_id = self.row["album_key"]
        track_keys = (comp_album["album_key"], comp_track["track_key"])
        with closing(self.db.connect()) as db, db:
            db.execute(
                "INSERT INTO compilation_track_artwork "
                "(track_path,recording_mbid,artist_mbid,source_kind,source_locator,artwork_sha256,outcome,applied_at,splined_version) "
                "VALUES(?, '', '', 'fixture', 'fixture', ?, 'embedded-existing', now(), 'test')",
                (str(target), "a" * 64),
            )
        self.assertEqual(catalog.artist_thumbnail(artist_id, include_evidence=True), (self.artist_portrait, False))
        self.assertEqual(self.services.validate_album_embedding(album_id)["status"], "verified")
        self.assertEqual(catalog.comp_track_status(*track_keys)["status"], "green")
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET embedded_validation_status='retry' WHERE album_key=?", (album_id,))

        with TestClient(create_app(self.config, self.url, token="", start_worker=False)) as client:
            with patch("webgui.catalog.embedded_track_artwork_bytes", side_effect=AssertionError("startup must use indexed evidence")):
                listed = next(item for item in client.get("/api/artists").json() if item["id"] == artist_id)
                self.assertIs(listed["missing_artist_art"], False)
                self.assertTrue(listed["all_albums_complete_or_overridden"])
                overview = client.get("/api/artist/overview", params={"id": artist_id}).json()
                ordinary = next(item for item in overview["artist"]["albums"] if item["id"] == album_id)
                self.assertEqual(ordinary["embedded_validation"], "verified")
                self.assertTrue(ordinary["embedded_classification_cached"])
                track = next(group for group in overview["comp_albums"] if group["id"] == track_keys[0])["tracks"][0]
                self.assertEqual((track["status"], track["width"], track["height"]), ("green", side, side))
            fallback = next(item for item in catalog.albums("", "fallback") if item["id"] == track_keys[0])
            self.assertTrue(fallback["last_known_comp"]["complete"])
            with closing(self.db.connect()) as db, db:
                db.execute("UPDATE tracks SET file_mtime_ns=file_mtime_ns+1 WHERE track_key=?", (track_keys[1],))
            self.assertEqual(catalog.fallback_tracks(track_keys[0])[0]["status"], "checking")
            self.set_flac_embedded_cover(target, side // 2)
            self.assertEqual(catalog.comp_track_status(*track_keys)["status"], "purple")
            listed = next(item for item in client.get("/api/artists").json() if item["id"] == artist_id)
            self.assertTrue(listed["has_embedding_issues"])
            self.assertFalse(listed["all_albums_complete_or_overridden"])

    def test_unrelated_catalog_removal_preserves_saved_artist_classification(self):
        unrelated = self.root / "music" / "Different Artist" / "Different Album"
        unrelated.mkdir(parents=True)
        track = unrelated / "01.flac"
        shutil.copyfile(self.files[0], track)
        tags = FLAC(track)
        tags["albumartist"] = tags["artist"] = "Different Artist"
        tags["album"] = "Different Album"
        for key in ("musicbrainz_albumid", "musicbrainz_albumartistid", "musicbrainz_artistid"):
            del tags[key]
        tags.save()
        self.services.refresh_index()
        catalog = self.services.catalog
        artist_id = self.row["artist_key"]
        album_id = self.row["album_key"]
        classification = {
            "missing_artist_art": False,
            "all_albums_complete_or_overridden": True,
            "has_missing_album_art": False,
            "has_albums_remaining": False,
            "has_embedding_issues": False,
        }
        detail = catalog.artist(artist_id, observe_classification=True)
        self.assertTrue(catalog.remember_artist_presentation({
            "id": artist_id,
            "observation": detail["classification_observation"],
            "classification": classification,
            "revision": 1,
        }))

        def list_artist():
            return next(row for row in catalog.artists("") if row["id"] == artist_id)

        self.assertEqual(list_artist()["last_known_classification"], classification)
        with closing(self.db.connect()) as db, db:
            db.execute("DELETE FROM albums WHERE album_name=?", ("Different Album",))
            db.execute("DELETE FROM artists WHERE artist_name=?", ("Different Artist",))
            db.execute(
                "INSERT INTO sqlite_reconciliation_runs "
                "(run_id,source_fingerprint,source_label,trigger,status,applied,finished_at) "
                "VALUES('test-removal','snapshot','fixture','manual','completed',1,now())"
            )
        self.assertEqual(list_artist()["last_known_classification"], classification)
        self.assertFalse(any(row["name"] == "Different Artist" for row in catalog.artists("")))

        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET inventory_fingerprint='new-inventory' WHERE album_key=?", (album_id,))
        self.assertNotIn("last_known_classification", list_artist())

    def test_browser_restores_classification_before_reselecting_artist(self):
        try:
            from playwright.sync_api import expect, sync_playwright
        except ImportError as error:
            self.skipTest(f"Playwright is unavailable: {error}")

        first = self.root / "music" / "AAA" / "First"
        first.mkdir(parents=True)
        first_track = first / "01.flac"
        shutil.copyfile(self.files[0], first_track)
        tags = FLAC(first_track)
        tags["albumartist"] = tags["artist"] = "AAA"
        tags["album"] = "First"
        for key in ("musicbrainz_albumid", "musicbrainz_albumartistid", "musicbrainz_artistid"):
            del tags[key]
        tags.save()
        _, _, target = self.make_comp_track("Recorded Billboard COMP")
        artist_id, album_id = self.row["artist_key"], self.row["album_key"]
        side = self.services.catalog.comp_thumbnail_side
        for path in [*self.files, target]:
            self.set_flac_embedded_cover(path, side)
        # The cover is readable in the Overview, but an older catalog never saw it.
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET cover_found=0,cover_path='',embedded_validation_status='unknown' "
                       "WHERE album_key=?", (album_id,))
            db.execute(
                "INSERT INTO compilation_track_artwork "
                "(track_path,recording_mbid,artist_mbid,source_kind,source_locator,artwork_sha256,outcome,applied_at,splined_version) "
                "VALUES(?, '', '', 'fixture', 'fixture', ?, 'embedded-existing', now(), 'test')",
                (str(target), "a" * 64),
            )
        self.services.catalog.invalidate_artist_projection()

        with socket.socket() as listener, sync_playwright() as playwright:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(
                create_app(self.config, self.url, token="", start_worker=False),
                host="127.0.0.1", port=port, log_level="warning",
            ))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(.05)
                self.assertTrue(server.started)
                executable = os.environ.get("SPLINED_TEST_BROWSER_EXECUTABLE")
                options = {"executable_path": executable} if executable else {
                    "channel": os.environ.get("SPLINED_TEST_BROWSER_CHANNEL", "chrome"),
                }
                browser = playwright.chromium.launch(**options)
                page = browser.new_page()
                page.set_default_timeout(10_000)
                page.goto(f"http://127.0.0.1:{port}", wait_until="domcontentloaded")
                name = page.locator(f'#artistList [data-artist-id="{artist_id}"]')

                def wait_for_sidebar():
                    expect(page.locator("#launchWelcome")).to_be_visible()
                    page.wait_for_function("() => state.libraryReady && !state.artist")
                    expect(name).to_be_visible()

                def reload_sidebar():
                    page.reload(wait_until="domcontentloaded")
                    wait_for_sidebar()

                def select_artist():
                    name.click()
                    page.wait_for_function("id => state.artist?.id === id", arg=artist_id)

                wait_for_sidebar()
                expect(name).not_to_have_attribute("data-media-status", "albumsComplete")
                def classification_response(response, **expected):
                    if urlsplit(response.url).path != "/api/artist/classification":
                        return False
                    data = response.request.post_data_json
                    return data["id"] == artist_id and all(
                        data["classification"].get(key) == value for key, value in expected.items()
                    )

                # Let metadata replace the overview before the Album's artwork
                # verification completes. Either response order must persist the status.
                embedded_status = "**/api/album/embedded-status?**"
                held_checks = []
                page.route(embedded_status, lambda route: held_checks.append(route))
                with page.expect_response(lambda response: classification_response(
                    response, all_albums_complete_or_overridden=True,
                )) as saved:
                    with page.expect_response(
                        lambda response: urlsplit(response.url).path == "/api/artist/metadata"
                        and dict(parse_qsl(urlsplit(response.url).query)).get("id") == artist_id
                    ) as metadata:
                        select_artist()
                    self.assertTrue(
                        metadata.value.json()["artist"].get("classification_observation"),
                        "Artist metadata must carry the signed classification observation",
                    )
                    page.wait_for_function("id => state.artistMetadata?.artist?.id === id", arg=artist_id)
                    for check in held_checks:
                        check.continue_()
                    page.unroute(embedded_status)
                self.assertTrue(saved.value.ok)
                expect(name).to_have_attribute("data-media-status", "albumsComplete")
                def stale_index(route):
                    response = route.fetch()
                    body = response.json()
                    item = next(row for row in body["artists"] if row["id"] == artist_id)
                    self.assertTrue(item["last_known_classification"]["all_albums_complete_or_overridden"])
                    item.update(status="incomplete", has_albums_remaining=True, all_albums_complete_or_overridden=False)
                    route.fulfill(response=response, json=body)

                # Prevent a fresh thumbnail check from masking a failed restoration.
                page.route("**/api/fallback/track-status?**", lambda route: route.abort())
                page.route("**/api/artists?**", stale_index)
                reload_sidebar()
                expect(name).to_have_attribute("data-media-status", "albumsComplete")
                self.assertNotEqual(page.evaluate("state.artist?.id"), artist_id)
                select_artist()
                page.wait_for_function(
                    "id => state.artist?.albums.some(album => album.id === id && "
                    "albumFileListName(album, state.artist).key === 'album_name_cover_present') && "
                    "state.compAlbums.some(group => albumCardState({id: group.id, fallback: true}, state.artist)"
                    ".frameRule?.condition === 'frame_complete')",
                    arg=album_id,
                )
                page.unroute("**/api/artists?**")
                page.unroute("**/api/fallback/track-status?**")
                # Capture a signed observation while the Artist is complete, then
                # deliver it only after a newer Album verification has committed.
                observation = page.evaluate(
                    "async id => (await api('/api/artist?id=' + encodeURIComponent(id))).classification_observation",
                    artist_id,
                )
                classification = page.evaluate(
                    "id => state.artists.find(row => row.id === id).last_known_classification",
                    artist_id,
                )
                self.assertTrue(classification["all_albums_complete_or_overridden"])
                self.set_flac_embedded_cover(self.files[0], None)
                with closing(self.db.connect()) as db, db:
                    db.execute("UPDATE albums SET embedded_validation_status='unknown' WHERE album_key=?", (album_id,))
                verified = self.services.validate_album_embedding(album_id)
                self.assertEqual(verified["status"], "verified")
                self.assertLess(verified["embedded_tracks"], verified["track_count"])
                delayed = page.evaluate(
                    "payload => post('/api/artist/classification', payload)",
                    {"id": artist_id, "observation": observation, "revision": 1, "classification": classification},
                )
                self.assertTrue(delayed["saved"])
                reload_sidebar()
                expect(name).not_to_have_attribute("data-media-status", "albumsComplete")
                self.assertNotEqual(page.evaluate("state.artist?.id"), artist_id)
                with page.expect_response(lambda response: classification_response(
                    response, has_embedding_issues=True, all_albums_complete_or_overridden=False,
                )) as updated:
                    select_artist()
                self.assertTrue(updated.value.ok)
                reload_sidebar()
                expect(name).not_to_have_attribute("data-media-status", "albumsComplete")
                self.assertTrue(page.evaluate(
                    "id => state.artists.find(row => row.id === id).last_known_classification.has_embedding_issues",
                    artist_id,
                ))
                page.evaluate("""() => {
                    const settings = activeMediaClassification();
                    settings.types.album_name_mismatched = "ARTIST";
                    settings.colors.album_name_mismatched = ["#123456"];
                    renderLibrary();
                }""")
                expect(name).to_have_attribute("data-media-status", "partial")
                self.assertEqual(name.evaluate("row => row.style.getPropertyValue('--status-color')"), "#123456")
                browser.close()
            finally:
                server.should_exit = True
                thread.join(10)

    def test_save_comp_records_existing_artwork_without_writing_media_or_coordination(self):
        album, track, target = self.make_comp_track("Existing COMP Artwork")
        side = self.services.catalog.comp_thumbnail_side
        self.set_flac_embedded_cover(target, side + 1)
        keys = album["album_key"], track["track_key"]
        wrong_size = self.services.catalog.comp_track_status(*keys)
        self.assertTrue(wrong_size["artwork_present"])
        self.assertFalse(wrong_size["save_existing_sha256"])
        self.set_flac_embedded_cover(target, side)
        status = self.services.catalog.comp_track_status(*keys)
        self.assertEqual(status["status"], "blue")
        selection = {"album_id": keys[0], "track_key": keys[1], "sha256": status["save_existing_sha256"]}
        original = target.read_bytes()
        catalog_ids = track["musicbrainz_recordingid"], track["musicbrainz_artistid"]
        copies = []
        for title in ("Same Recording in Another COMP Album", "Use Saved COMP Identity"):
            other, other_track, other_path = self.make_comp_track(title)
            self.set_flac_embedded_cover(other_path, side)
            other_status = self.services.catalog.comp_track_status(other["album_key"], other_track["track_key"])
            copies.append({
                "album_id": other["album_key"], "track_key": other_track["track_key"],
                "sha256": other_status["save_existing_sha256"],
            })
        # Remove the independent tagged album match to exercise the cold lookup.
        audio = FLAC(self.files[0])
        audio["musicbrainz_trackid"] = "55555555-5555-4555-8555-555555555555"
        audio.save()
        self.services.hydrate_tracks(self.row["album_key"])
        self.cfg["mode"] = "read"
        self.config.write_text(tomlkit.dumps(self.cfg), encoding="utf-8")

        with (
            patch.object(core, "mb_headers", return_value=({}, "anonymous")),
            patch.object(core, "compilation_credential_options", return_value=compilation.MusicBrainzOptions(1, 1.0, 10.0)),
            patch.object(compilation, "lookup_recording_artist_ids", return_value=set()) as verify,
            TestClient(create_app(self.config, self.url, token="", start_worker=False)) as client,
        ):
            client.headers["X-SPLINED-CSRF"] = client.get("/api/status").json()["csrf"]
            url = "/api/fallback/save-existing-artwork"
            response = client.post(url, json={"tracks": [{**selection, "sha256": "0" * 64}]})
            self.assertEqual(response.status_code, 200, response.text)
            stale = response.json()
            self.assertFalse(stale[0]["saved"])
            self.assertIn("Artwork changed", stale[0]["reason"])
            verify.assert_not_called()
            invalid = client.post(url, json={"tracks": [selection]}).json()
            self.assertFalse(invalid[0]["saved"])
            self.assertIn("IDs could not be verified", invalid[0]["reason"])
            self.assertEqual(self.services.catalog.comp_track_status(*keys)["status"], "blue")
            with closing(self.db.connect()) as db, db:
                db.execute(
                    "INSERT INTO compilation_track_artwork "
                    "(track_path,recording_mbid,artist_mbid,source_kind,source_locator,artwork_sha256,outcome,applied_at,splined_version) "
                    "VALUES(?, '', '', 'fixture', 'fixture', ?, 'embedded-unresolved', now(), 'test')",
                    (str(target), selection["sha256"]),
                )
            verify.reset_mock()
            verify.return_value = compilation._mbids(catalog_ids[1])
            response = client.post(url, json={"tracks": [selection, copies[0]]})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual([result["saved"] for result in response.json()], [True, True], response.text)
            verify.assert_called_once()
            verify.reset_mock()
            verify.return_value = set()
            self.assertTrue(client.post(url, json={"tracks": [copies[1]]}).json()[0]["saved"])
            self.assertFalse(client.post(url, json={"tracks": [selection]}).json()[0]["saved"])
            verify.assert_not_called()

        self.assertEqual(self.services.catalog.comp_track_status(*keys)["status"], "green")
        self.assertEqual(target.read_bytes(), original)
        with closing(self.db.connect()) as db:
            ledger = db.execute(
                "SELECT outcome,source_kind,artwork_sha256 FROM compilation_track_artwork WHERE track_path=?",
                (str(target),),
            ).fetchone()
            self.assertEqual((ledger["outcome"], ledger["source_kind"], ledger["artwork_sha256"]),
                             ("embedded-existing", "existing-embedded-artwork", selection["sha256"]))
            self.assertEqual(db.execute("SELECT count(*) FROM comp_track_write_coordination").fetchone()[0], 0)
            self.assertEqual(db.execute(
                "SELECT completed_tracks FROM compilation_album_progress WHERE album_path=?", (str(target.parent),)
            ).fetchone()[0], 1)
        indexed = self.services.indexed_tracks(keys[0], [keys[1]])[0]
        self.assertEqual((indexed["musicbrainz_recordingid"], indexed["musicbrainz_artistid"]), catalog_ids)

    def test_save_comp_uses_local_library_and_operator_override_skips_identity_entirely(self):
        album, track, target = self.make_comp_track("Local Recording Proof")
        manual_album, manual_track, manual_file = self.make_comp_track("Operator COMP Artwork", recording_id=False)
        side = self.services.catalog.comp_thumbnail_side
        for path in (target, manual_file):
            self.set_flac_embedded_cover(path, side)
        keys = (album["album_key"], track["track_key"])
        manual_keys = (manual_album["album_key"], manual_track["track_key"])
        url = "/api/fallback/save-existing-artwork"
        with patch.object(compilation, "lookup_recording_artist_ids", side_effect=AssertionError("local proof is available")):
            with TestClient(create_app(self.config, self.url, token="", start_worker=False)) as client:
                client.headers["X-SPLINED-CSRF"] = client.get("/api/status").json()["csrf"]
                status = client.get("/api/fallback/track-status", params={"id": keys[0], "key": keys[1]}).json()
                result = client.post(url, json={"tracks": [
                    {"album_id": keys[0], "track_key": keys[1], "sha256": status["save_existing_sha256"]},
                ]})
                self.assertEqual(result.status_code, 200, result.text)
                self.assertTrue(result.json()[0]["saved"], result.text)

        original = manual_file.read_bytes()
        self.cfg["output"]["skip_save_comp_identity_verification"] = True
        self.config.write_text(tomlkit.dumps(self.cfg), encoding="utf-8")
        with TestClient(create_app(self.config, self.url, token="", start_worker=False)) as client:
            app_status = client.get("/api/status").json()
            self.assertTrue(app_status["skip_save_comp_identity_verification"])
            client.headers["X-SPLINED-CSRF"] = app_status["csrf"]
            status = client.get("/api/fallback/track-status", params={"id": manual_keys[0], "key": manual_keys[1]}).json()
            with patch.object(core, "read_track", side_effect=AssertionError("identity read with override enabled")):
                result = client.post(url, json={"tracks": [
                    {"album_id": manual_keys[0], "track_key": manual_keys[1], "sha256": status["save_existing_sha256"]},
                ]})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertTrue(result.json()[0]["saved"], result.text)
        with closing(self.db.connect()) as db:
            saved = db.execute(
                "SELECT outcome, source_kind, recording_mbid, artist_mbid FROM compilation_track_artwork WHERE track_path=?",
                (str(manual_file),),
            ).fetchone()
        self.assertEqual(saved["outcome"], "embedded-existing")
        self.assertEqual(saved["source_kind"], "operator-accepted-existing-artwork")
        self.assertEqual((saved["recording_mbid"], saved["artist_mbid"]), ("", ""))
        self.assertEqual(manual_file.read_bytes(), original)

    def test_multivalue_id3_artist_is_safe_in_postgresql_job_progress(self):
        path = self.root / "multi-credit.mp3"
        tags = ID3()
        tags.add(TIT2(encoding=3, text=["Say Something"]))
        tags.add(TPE1(encoding=3, text=["A Great Big World", "Christina Aguilera"]))
        tags.add(TPE2(encoding=3, text=["Various Artists"]))
        tags.add(TALB(encoding=3, text=["Billboard Hot 100 Singles of 2014"]))
        tags.save(path, v2_version=4)
        track = core.read_track(path)
        job_id = uuid4().hex
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "INSERT INTO web_jobs(id,kind,state,payload) VALUES(%s,%s,%s,%s)",
                (job_id, "comp", "running", Jsonb({"album_id": "fixture"})),
            )
        adapter = JobAdapter(SimpleNamespace(db=self.db), job_id)

        adapter.progress(
            {"current": {"fallback_authority": {"artist": track.artist}}}
        )

        with closing(self.db.connect()) as db:
            saved = db.execute(
                "SELECT progress FROM web_jobs WHERE id=?", (job_id,)
            ).fetchone()["progress"]
        self.assertEqual(
            saved["current"]["fallback_authority"]["artist"],
            "A Great Big World; Christina Aguilera",
        )

    @staticmethod
    def title_suggestion_resolution():
        item = compilation.DiscoveryCandidate(
            recording_mbid="44444444-4444-4444-8444-000000000001",
            recording_title="Track 1",
            recording_artist="Test Artist",
            artist_mbids_key="22222222-2222-4222-8222-222222222222",
            release_mbid="33333333-3333-4333-8333-333333333333",
            release_group_mbid="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            release_class="album",
            class_rank=0,
            release_title="Test Album",
            release_artist="Test Artist",
            release_date="2000",
            country="US",
            score=88,
            release_group_title="Test Album",
            match_basis="same-artist-title",
        )
        return compilation.DiscoveryResolution(
            candidates=(item,),
            identity_status="unresolved",
            identity_message="Recording ID missing; same-Artist title suggestion available",
            recording_status="missing",
            artist_status="valid",
            friendly_artist="Test Artist",
            friendly_title="Track 1",
            focused_artist_mbid="22222222-2222-4222-8222-222222222222",
            used_fuzzy_search=True,
        )

    def wait_for_job(self, job_id, predicate, timeout=10.0):
        deadline = time.monotonic() + timeout
        item = None
        while time.monotonic() < deadline:
            item = next(value for value in self.queue.list() if value["id"] == job_id)
            if predicate(item):
                return item
            time.sleep(0.05)
        self.fail(f"job {job_id} did not reach the expected state: {item}")

    def test_worker_terminal_audit_matches_committed_queue_state(self):
        with closing(self.db.connect()) as db:
            track = db.execute("SELECT track_key FROM tracks ORDER BY track_key LIMIT 1").fetchone()
        scope = {
            "artist_id": self.row["artist_key"],
            "album_id": self.row["album_key"],
            "track_key": track["track_key"],
        }
        correlation = {"action_id": "terminal-action", "trace_id": "terminal-trace"}
        result = {"completed": 1}
        for control, outcome, state, transition in (
            (None, "return", "done", "completed"),
            (None, "fail", "failed", "failed"),
            (None, "interrupt", "paused", "paused"),
            ("cancel", "return", "cancelled", None),
            ("pause", "return", "paused", None),
            ("cancel", "fail", "cancelled", None),
            ("cancel", "interrupt", "cancelled", None),
        ):
            with self.subTest(control=control, outcome=outcome):
                processing = threading.Event()
                finish = threading.Event()

                def process(_payload, _adapter):
                    processing.set()
                    if not finish.wait(10):
                        raise TimeoutError("test did not release the worker")
                    if outcome == "fail":
                        raise ValueError("fixture processing failure")
                    if outcome == "interrupt":
                        raise core.InteractionReturn()
                    return result

                with patch.object(self.services, "run_scan", side_effect=process):
                    queue = JobQueue(self.services)
                    try:
                        job_id = queue.enqueue("scan", {**scope, "_audit": correlation})["id"]
                        self.assertTrue(processing.wait(10), "worker did not claim the fixture")
                        if control:
                            queue.action(control, job_id)
                    finally:
                        finish.set()
                        queue.close()
                    self.assertFalse(queue.thread.is_alive())

                with closing(self.db.connect()) as db:
                    row = db.execute("SELECT state,result,error FROM web_jobs WHERE id=?", (job_id,)).fetchone()
                    events = list(db.execute(
                        "SELECT * FROM web_audit WHERE job_id=? AND stage='worker' ORDER BY id",
                        (job_id,),
                    ))
                self.assertEqual(row["state"], state)
                self.assertEqual(row["result"], result if state == "done" else None)
                self.assertEqual(row["error"], "fixture processing failure" if state == "failed" else "")
                transitions = [event for event in events if event["action"] == "job-transition"]
                self.assertEqual(
                    [event["request_status"] for event in transitions],
                    ["running", transition] if transition else ["running"],
                )
                if transition:
                    self.assertEqual(transitions[-1]["state_from"], "running")
                    self.assertEqual(transitions[-1]["state_to"], state)
                    if state == "done":
                        self.assertEqual(transitions[-1]["details"]["result"], result)
                    if state == "failed":
                        self.assertEqual(transitions[-1]["error"], row["error"])
                diagnostics = [event for event in events if event["action"] == "job-error"]
                self.assertEqual(len(diagnostics), int(control == "cancel" and outcome == "fail"))
                for event in diagnostics:
                    self.assertEqual(event["request_status"], "superseded")
                    self.assertEqual((event["state_from"], event["state_to"]), ("", ""))
                    self.assertEqual(event["severity"], "error")
                    self.assertEqual(event["error"], "fixture processing failure")
                for event in events:
                    self.assertEqual(event["action_id"], correlation["action_id"])
                    self.assertEqual(event["trace_id"], correlation["trace_id"])
                    self.assertEqual(event["scope"], scope)
                queue.action("remove", job_id)

    def test_worker_audits_only_the_retry_after_a_superseded_attempt(self):
        first_started, second_started = threading.Event(), threading.Event()
        first_finish, second_finish = threading.Event(), threading.Event()

        def process(_payload, _adapter):
            if not first_started.is_set():
                first_started.set()
                if not first_finish.wait(10):
                    raise TimeoutError("test did not release the first attempt")
                return {"attempt": "old"}
            second_started.set()
            if not second_finish.wait(10):
                raise TimeoutError("test did not release the retry")
            return {"attempt": "retry"}

        with patch.object(self.services, "run_scan", side_effect=process):
            queue = JobQueue(self.services)
            try:
                job_id = queue.enqueue("scan", {"album_ids": [self.row["album_key"]]})["id"]
                self.assertTrue(first_started.wait(10))
                queue.action("pause", job_id)
                queue.action("retry", job_id)
                first_finish.set()
                self.assertTrue(second_started.wait(10), "superseded work overwrote the queued retry")
                with closing(self.db.connect()) as db:
                    self.assertEqual(db.execute("SELECT state FROM web_jobs WHERE id=?", (job_id,)).fetchone()["state"], "running")
                    self.assertIsNone(db.execute(
                        "SELECT id FROM web_audit WHERE job_id=? AND state_to='done'", (job_id,),
                    ).fetchone())
            finally:
                first_finish.set()
                second_finish.set()
                queue.close()
        self.assertFalse(queue.thread.is_alive())
        self.assertFalse(queue._finish_job(job_id, "done", result={"attempt": "duplicate"}))
        with closing(self.db.connect()) as db:
            row = db.execute("SELECT state,result FROM web_jobs WHERE id=?", (job_id,)).fetchone()
            events = list(db.execute(
                "SELECT state_to,details FROM web_audit WHERE job_id=? AND stage='worker' ORDER BY id",
                (job_id,),
            ))
        self.assertEqual(row["state"], "done")
        self.assertEqual(row["result"], {"attempt": "retry"})
        self.assertEqual([event["state_to"] for event in events], ["running", "running", "done"])
        self.assertEqual(events[-1]["details"]["result"], row["result"])

    def test_worker_terminal_audit_shares_commit_and_defers_local_fallback(self):
        insert_audit = self.services._insert_audit_event
        for use_fallback in (False, True):
            with self.subTest(use_fallback=use_fallback):
                inserting, release = threading.Event(), threading.Event()
                fallback_states = []

                def insert(raw, event, **kwargs):
                    if event["state_to"] == "done":
                        inserting.set()
                        if not release.wait(10):
                            raise TimeoutError("test did not release the audit insert")
                        if use_fallback:
                            raise RuntimeError("fixture audit insertion failure")
                    return insert_audit(raw, event, **kwargs)

                append_fallback = self.services._append_audit_fallback

                def append(event, error):
                    with closing(self.db.connect()) as db:
                        row = db.execute("SELECT state FROM web_jobs WHERE id=?", (event["job_id"],)).fetchone()
                        fallback_states.append(row["state"])
                    return append_fallback(event, error)

                with (
                    patch.object(self.services, "run_scan", return_value={"completed": 1}),
                    patch.object(self.services, "_insert_audit_event", side_effect=insert),
                    patch.object(self.services, "_append_audit_fallback", side_effect=append),
                ):
                    queue = JobQueue(self.services)
                    try:
                        job_id = queue.enqueue("scan", {})["id"]
                        self.assertTrue(inserting.wait(10))
                        with closing(self.db.connect()) as db:
                            self.assertEqual(db.execute("SELECT state FROM web_jobs WHERE id=?", (job_id,)).fetchone()["state"], "running")
                            self.assertIsNone(db.execute(
                                "SELECT id FROM web_audit WHERE job_id=? AND state_to='done'", (job_id,),
                            ).fetchone())
                    finally:
                        release.set()
                        queue.close()
                self.assertFalse(queue.thread.is_alive())
                self.assertEqual(fallback_states, ["done"] if use_fallback else [])
                self.services.audit("terminal-test-checkpoint")  # Flush any local fallback.
                with closing(self.db.connect()) as db:
                    row = db.execute("SELECT state FROM web_jobs WHERE id=?", (job_id,)).fetchone()
                    events = list(db.execute(
                        "SELECT recovered_from_fallback FROM web_audit WHERE job_id=? AND state_to='done'",
                        (job_id,),
                    ))
                self.assertEqual(row["state"], "done")
                self.assertEqual([event["recovered_from_fallback"] for event in events], [use_fallback])

    def test_waiting_scan_does_not_block_explicit_writes_or_album_embedding(self):
        self.queue = JobQueue(self.services)

        def interactive_scan(_payload, adapter):
            decision = adapter.read(
                "Choose album artwork",
                {"kind": "normal-picker", "options": []},
            )
            return {"decision": decision}

        with patch.object(self.services, "run_scan", side_effect=interactive_scan):
            queued = self.queue.enqueue(
                "scan", {"album_ids": [self.row["album_key"]]}
            )
            waiting = self.wait_for_job(
                queued["id"], lambda item: item["state"] == "waiting"
            )

            # The interactive job still owns job_scope, so Settings cannot
            # retarget the library while its decision is outstanding.
            with self.assertRaisesRegex(ValueError, "active artwork work"):
                self.runtime.save_settings(self.cfg)

            # Direct writes use the independent processing lock and must not
            # wait behind the browser prompt.
            self.assertTrue(self.runtime.processing.acquire(blocking=False))
            self.runtime.processing.release()
            artist_result = self.services.write_artist(
                {
                    "artist_id": self.row["artist_key"],
                    "components": [
                        {
                            "kind": "artist",
                            "image": self.services.catalog.image(self.cover),
                        }
                    ],
                }
            )
            self.assertTrue(artist_result["written"])

            # EMBED Batch is a future explicit operation. Staging its exact
            # prepared artwork must not cancel the active Artist review or
            # discard its current nonce; the review can continue before the
            # operator starts the staged queue.
            staged = self.services.stage_album(self.payload())
            self.assertTrue(staged["prepared_file"])
            album_job = self.queue.enqueue(
                "embed-album", staged, staged=True
            )
            retained_scan = self.wait_for_job(
                queued["id"], lambda item: item["state"] == "waiting"
            )
            self.assertEqual(retained_scan["state"], "waiting")
            self.queue.action(
                "decision",
                queued["id"],
                "k",
                retained_scan["progress"]["prompt"]["nonce"],
            )
            completed_scan = self.wait_for_job(
                queued["id"], lambda item: item["state"] == "done"
            )
            self.assertEqual(completed_scan["state"], "done")
            self.queue.action("start", kind="embed-album")
            completed = self.wait_for_job(
                album_job["id"], lambda item: item["state"] in {"done", "failed"}
            )
            self.assertEqual(completed["state"], "done", completed["error"])
            self.assertTrue(completed["result"]["verified"])

    def test_explicit_album_embed_replaces_same_size_art_and_ignores_duplicate_covers(self):
        # Purple/preferred-size status is informational. Existing artwork at
        # the requested dimensions must not prevent an explicitly selected,
        # byte-different candidate from replacing every track thumbnail.
        for path in self.files:
            self.set_flac_embedded_cover(path, 300)
        old_art = [embedded_track_artwork_bytes(path) for path in self.files]
        self.assertTrue(all(old_art))

        alternate = self.cover.with_suffix(".png")
        Image.new("RGB", (900, 900), "orange").save(alternate)
        webp = self.cover.with_suffix(".webp")
        Image.new("RGB", (900, 900), "purple").save(webp, format="WEBP")
        candidate = self.runtime.cache / "explicit-selected-candidate.png"
        candidate.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1800, 1800), "teal").save(candidate, format="PNG")

        staged = self.services.stage_album(
            {
                "album_id": self.row["album_key"],
                "image": self.services.catalog.image(candidate),
            }
        )
        self.assertTrue(staged["preferred_size"])
        self.assertFalse(self.cover.is_file())
        self.assertTrue(alternate.is_file())
        self.assertTrue(webp.is_file())
        static_covers = [
            path
            for path in core.canonical_cover_files(self.cover.parent, "cover")
            if path.suffix.casefold() != ".webp"
        ]
        self.assertEqual(static_covers, [alternate])
        prepared = (
            self.runtime.cache / "staged-artwork" / staged["prepared_file"]
        ).read_bytes()

        result = self.services.embed_album(staged)

        self.assertTrue(result["verified"])
        self.assertEqual(result["tracks"], len(self.files))
        for prior, path in zip(old_art, self.files):
            embedded = embedded_track_artwork_bytes(path)
            self.assertNotEqual(embedded, prior)
            self.assertEqual(
                hashlib.sha256(embedded).digest(),
                hashlib.sha256(prepared).digest(),
            )

    def test_webp_album_embed_uses_verified_jpeg_still_and_removes_static_png(self):
        alternate = self.cover.with_suffix(".png")
        Image.new("RGB", (900, 900), "orange").save(alternate)
        candidate = self.runtime.cache / "explicit-selected-candidate.webp"
        candidate.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1800, 1800), "teal").save(candidate, format="WEBP")

        staged = self.services.stage_album(
            {
                "album_id": self.row["album_key"],
                "image": self.services.catalog.image(candidate),
            }
        )

        webp = self.cover.with_suffix(".webp")
        self.assertTrue(webp.is_file())
        self.assertTrue(self.cover.is_file())
        self.assertFalse(alternate.is_file())
        staged_cover = self.runtime.cache / "staged-artwork" / staged["cover_file"]
        with Image.open(staged_cover) as opened:
            self.assertEqual(opened.format, "JPEG")
        prepared = (
            self.runtime.cache / "staged-artwork" / staged["prepared_file"]
        ).read_bytes()
        result = self.services.embed_album(staged)
        self.assertTrue(result["verified"])
        for path in self.files:
            self.assertEqual(
                hashlib.sha256(embedded_track_artwork_bytes(path)).digest(),
                hashlib.sha256(prepared).digest(),
            )

    def test_album_embed_stages_still_from_selected_retained_webp(self):
        self.cover.unlink()
        webp = self.cover.with_name("Cover.webp")
        Image.new("RGB", (930, 930), "teal").save(webp, lossless=True)
        original = webp.read_bytes()
        self.runtime.cfg["output"]["file_formats"] = ["webp", "jpeg"]

        staged = self.services.stage_album({
            "album_id": self.row["album_key"],
            "image": self.services.catalog.image(webp),
            "adjustments": {"Brightness": 12},
        })

        directory = self.runtime.cache / "staged-artwork"
        staged_cover = directory / staged["cover_file"]
        staged_thumb = directory / staged["prepared_file"]
        self.assertEqual(webp.read_bytes(), original)
        self.assertEqual(staged_cover.read_bytes(), self.cover.read_bytes())
        with Image.open(staged_cover) as still, Image.open(staged_thumb) as thumb:
            self.assertEqual(still.format, "JPEG")
            self.assertEqual((thumb.format, thumb.size), ("JPEG", (300, 300)))
        self.assertTrue(self.services.embed_album(staged)["verified"])
        self.assertEqual(webp.read_bytes(), original)

    def online_comp_prompt(self, job_id, prompt):
        if not prompt["context"].get("local_first"):
            return prompt
        self.queue.action("decision", job_id, "m", prompt["nonce"])
        return self.wait_for_job(
            job_id, lambda item: item["state"] == "waiting"
            and item["progress"]["prompt"]["context"]["kind"] == "musicbrainz-results"
            and not item["progress"]["prompt"]["context"].get("local_first"),
        )["progress"]["prompt"]

    def stub_comp_remote_cover(self):
        directory = self.runtime.temporary_cache
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "musicbrainz-release.jpg"
        Image.new("RGB", (600, 600), "orange").save(path)
        ref = core.Ref(
            "coverartarchive", "front", "https://fixtures.invalid/comp-release/front",
            width=600, height=600,
        )
        candidate = core.Candidate(ref, path, 600, 600, "jpeg", 1)
        self.enterContext(patch(
            "splined_scan._manual_remote_candidates", return_value=([candidate], []),
        ))

    def drive_comp_candidate(self, row, track):
        self.stub_comp_remote_cover()
        result = self.queue.enqueue(
            "comp",
            {"album_id": row["album_key"], "track_keys": [track["track_key"]]},
        )
        item = self.wait_for_job(
            result["id"],
            lambda value: value["state"] == "waiting"
            and value["progress"]["prompt"]["context"].get("kind")
            == "musicbrainz-results",
        )
        prompt = self.online_comp_prompt(result["id"], item["progress"]["prompt"])
        self.queue.action("decision", result["id"], "1", prompt["nonce"])
        item = self.wait_for_job(
            result["id"],
            lambda value: value["state"] == "waiting"
            and value["progress"]["prompt"]["context"].get("kind")
            != "musicbrainz-results"
            and bool(value["progress"].get("current", {}).get("candidates", {}).get("items")),
        )
        prompt = item["progress"]["prompt"]
        self.queue.action("decision", result["id"], "1", prompt["nonce"])
        return self.wait_for_job(
            result["id"], lambda value: value["state"] in {"done", "failed"}
        )

    def test_comp_existing_ignores_indexed_folder_covers_without_writing_catalog(self):
        target = SimpleNamespace(
            recording_mbid="55555555-5555-4555-8555-555555555555",
            artist_mbid="22222222-2222-4222-8222-222222222222",
            title="Track 1",
        )
        self.assertTrue(self.cover.is_file())
        compilation_path = self.root / "music" / "Various Artists" / "Billboard"
        with closing(self.db.connect()) as db:
            before = db.raw.execute("SELECT track_key, xmin::text FROM tracks ORDER BY track_key").fetchall()
        rows = core.compilation_local_artwork_rows(
            self.config, self.cfg, target, current_album_path=compilation_path,
        )
        self.assertEqual(rows, [])
        with closing(self.db.connect()) as db:
            self.assertEqual(db.raw.execute("SELECT track_key, xmin::text FROM tracks ORDER BY track_key").fetchall(), before)

    def test_comp_finds_local_artist_album_from_postgres_without_sqlite(self):
        compilation_folder = self.root / "music" / "Compilations" / "Collection"
        compilation_folder.mkdir(parents=True)
        track_path = compilation_folder / "01 Track 1.flac"
        shutil.copyfile(self.files[0], track_path)
        target = core.read_track(track_path)
        database = core.runtime_cache_dir(self.config, self.cfg) / "splined.db"
        self.assertFalse(database.exists())
        rows = self.services._comp_local_artwork_rows(
            self.config, self.cfg, target, current_album_path=compilation_folder,
            include_artist_albums=True,
        )
        self.assertEqual(rows[0]["kind"], "artist-album-cover")
        self.assertEqual(Path(rows[0]["cover_path"]), self.cover)
        self.assertEqual(Path(rows[0]["track_path"]), self.files[0])
        self.assertFalse(database.exists())

    def test_actual_cover_artist_and_album_embedding_preserve_audio(self):
        result = self.services.write_cover(self.payload())
        self.assertEqual(self.services.index_changes()["outstanding"], 0)
        with Image.open(
            BytesIO(self.services.catalog.image_bytes(result["image"]))
        ) as preview:
            with Image.open(self.cover) as saved:
                self.assertEqual(preview.tobytes(), saved.tobytes())
        banner_component = {
            "kind": "banner",
            "image": result["image"],
            "adjustments": {"Brightness": -35, "Vivid Color": 20},
            "fit": {"zoom": 1.4, "x": 20, "y": -10},
        }
        expected_banner = self.services.preview(banner_component)
        self.services.write_artist(
            {
                "artist_id": self.row["artist_key"],
                "components": [
                    {"kind": "artist", "image": result["image"]},
                    banner_component,
                ],
            }
        )
        self.assertTrue(list(self.root.rglob("artist.png")))
        banner = list(self.root.rglob("banner.png"))[0]
        with Image.open(BytesIO(self.services.catalog.image_bytes(expected_banner["image"]))) as preview:
            with Image.open(banner) as saved:
                self.assertEqual(preview.size, saved.size)
                self.assertEqual(preview.tobytes(), saved.tobytes())
        staged = self.services.stage_album(self.payload())
        self.services.embed_album(staged)
        for path in self.files:
            audio = FLAC(path)
            self.assertEqual(audio["artist"], ["Test Artist"])
            samples, rate = sf.read(path)
            self.assertEqual((len(samples), rate), (4410, 44100))
            with Image.open(BytesIO(embedded_track_artwork_bytes(path))) as image:
                self.assertEqual(image.size, (300, 300))
        projected_album = self.services.catalog.album(self.row["album_key"])
        self.assertEqual(projected_album["embedded"], 2)
        self.assertEqual(projected_album["embedded_validation"], "verified")
        self.assertTrue(projected_album["applicable_artist_art"])
        self.assertFalse(projected_album["missing_artist_art"])
        self.assertEqual(projected_album["list_status_key"], "albumsComplete")
        indexed_changes = self.services.index_changes()
        self.assertEqual(indexed_changes["count"], 0)
        self.assertEqual(indexed_changes["outstanding"], 0)

    def test_album_refresh_classifies_the_current_static_cover(self):
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE albums SET status='processed',embedded_tracks=track_count,"
                "embedded_validation_status='verified' WHERE album_key=?",
                (self.row["album_key"],),
            )

        projected = self.services.catalog.album(self.row["album_key"])
        self.assertTrue(projected["static_cover_found"])
        self.assertEqual(projected["list_status_key"], "albumsComplete")

        self.cover.unlink()
        missing = self.services.catalog.album(self.row["album_key"])
        self.assertFalse(missing["static_cover_found"])
        self.assertEqual(missing["list_status_key"], "bypassed")

        Image.new("RGB", (180, 180), "navy").save(self.cover)
        restored = self.services.catalog.album(self.row["album_key"])
        self.assertTrue(restored["static_cover_found"])
        self.assertEqual(restored["list_status_key"], "albumsComplete")

    def test_album_write_coordination_is_durable_ordered_and_projected(self):
        preview = self.services.preview(self.payload())
        self.assertTrue(preview["image"])
        with closing(self.db.connect()) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM album_artwork_write_coordination"
                ).fetchone()[0],
                0,
                "previewing must not claim Album ownership",
            )

        written = self.services.write_cover(self.payload())
        self.assertTrue(written["coordination"]["durable"])
        self.assertEqual(written["coordination"]["writer"], "webgui")
        self.assertEqual(written["coordination"]["operation"], "write-cover")
        with closing(self.db.connect()) as db:
            current = dict(
                db.execute(
                    "SELECT * FROM album_artwork_write_coordination"
                ).fetchone()
            )
        self.assertEqual(current["album_key"], self.row["album_key"])
        self.assertEqual(current["relative_path"], "test artist/test album")
        projected = self.services.catalog.album(self.row["album_key"])
        self.assertEqual(projected["override_writer"], "webgui")
        self.assertNotEqual(projected["list_status_key"], "overridden")
        artist_album = next(
            item
            for item in self.services.catalog.artist(self.row["artist_key"])["albums"]
            if item["id"] == self.row["album_key"]
        )
        self.assertEqual(artist_album["override_writer"], "webgui")

        older = {
            **current,
            "writer": "windows",
            "operation": "embed-album",
            "event_id": "windows-older-synthetic",
            "source_completed_ms": int(current["source_completed_ms"]) - 1,
            "completed_at": "2026-11-04T00:00:00+00:00",
        }
        replayed = record_event(self.db, older)
        self.assertEqual(replayed["writer"], "webgui")
        self.assertEqual(replayed["event_id"], current["event_id"])

        newer = {
            **older,
            "event_id": "windows-newer-synthetic",
            "source_completed_ms": int(current["source_completed_ms"]) + 1,
            "completed_at": "2026-11-04T00:00:01+00:00",
        }
        transferred = record_event(self.db, newer)
        self.assertEqual(transferred["writer"], "windows")
        self.assertGreater(transferred["revision"], current["revision"])
        projected = self.services.catalog.album(self.row["album_key"])
        self.assertEqual(projected["override_writer"], "windows")
        self.assertEqual(projected["list_status_key"], "overridden")

    def test_album_write_coordination_projects_newer_relative_path_identity(self):
        """A stale MBID must not hide a write to the same physical Album."""
        stale_key = "mbid:00000000-0000-0000-0000-000000000001"
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "INSERT INTO album_artwork_write_coordination("
                "album_identity,album_key,musicbrainz_albumid,relative_path,"
                "writer,operation,event_id,source_completed_ms,completed_at) "
                "VALUES(%s,%s,%s,%s,'webgui','embed-album','stale-webgui',10,now())",
                (
                    "key:" + self.row["album_key"],
                    self.row["album_key"],
                    self.row["musicbrainz_albumid"],
                    "test artist/test album",
                ),
            )
            db.raw.execute(
                "INSERT INTO album_artwork_write_coordination("
                "album_identity,album_key,musicbrainz_albumid,relative_path,"
                "writer,operation,event_id,source_completed_ms,completed_at) "
                "VALUES(%s,%s,%s,%s,'windows','write-cover','new-windows',20,now())",
                (
                    "key:" + stale_key,
                    stale_key,
                    stale_key.removeprefix("mbid:"),
                    "test artist/test album",
                ),
            )

        album = self.services.catalog.album(self.row["album_key"])
        self.assertEqual(album["override_writer"], "windows")
        self.assertEqual(album["override_operation"], "write-cover")
        projected = {
            row["album_key"]: row
            for row in self.services.album_write_coordination()
        }
        self.assertEqual(projected[self.row["album_key"]]["writer"], "windows")
        self.assertEqual(
            projected[self.row["album_key"]]["source_album_key"], stale_key
        )

    def test_album_write_coordination_outbox_recovers_without_duplicate_claim(self):
        with patch(
            "webgui.services.record_event",
            side_effect=OSError("synthetic PostgreSQL disconnect"),
        ):
            written = self.services.write_cover(self.payload())
        self.assertFalse(written["coordination"]["durable"])
        self.assertTrue(self.services._coordination_outbox_path.is_file())
        pending = json.loads(
            self.services._coordination_outbox_path.read_text(encoding="utf-8")
        )
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["event_id"], written["coordination"]["event_id"])

        recovered = self.services.flush_album_write_coordination()
        self.assertEqual(recovered, {"applied": 1, "pending": 0})
        self.assertFalse(self.services._coordination_outbox_path.exists())
        self.assertEqual(
            self.services.flush_album_write_coordination(),
            {"applied": 0, "pending": 0},
        )
        with closing(self.db.connect()) as db:
            rows = db.execute(
                "SELECT event_id,writer FROM album_artwork_write_coordination"
            ).fetchall()
        self.assertEqual(
            [(row["event_id"], row["writer"]) for row in rows],
            [(written["coordination"]["event_id"], "webgui")],
        )

    def test_legacy_postgresql_coordination_identities_are_repaired_in_place(self):
        dirty_key = "mbid:\ufeffLegacy-Album"
        dirty_identity = "key:" + dirty_key
        dirty_track = "Various Artists/\ufeffLegacy/01.flac"
        dirty_track_identity = dirty_identity + "|track:" + dirty_track.casefold()
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "INSERT INTO album_artwork_write_coordination("
                "album_identity,album_key,musicbrainz_albumid,relative_path,"
                "writer,operation,event_id,source_completed_ms,completed_at) "
                "VALUES(%s,%s,%s,%s,'windows','write-cover',%s,10,now())",
                (dirty_identity, dirty_key, "\ufeffLegacy-Album", "Artist/\ufeffAlbum", "legacy-album"),
            )
            db.raw.execute(
                "INSERT INTO comp_track_write_coordination("
                "track_identity,album_identity,album_key,track_key,"
                "relative_track_path,writer,operation,event_id,artwork_sha256,"
                "source_completed_ms,completed_at) "
                "VALUES(%s,%s,%s,'legacy-track',%s,'windows','embed-comp-track',"
                "%s,'abc123',11,now())",
                (dirty_track_identity, dirty_identity, dirty_key, dirty_track, "legacy-track-event"),
            )

        albums = current_rows(self.db)
        tracks = current_track_rows(self.db)
        self.assertEqual(albums[0]["album_key"], "mbid:legacy-album")
        self.assertEqual(albums[0]["musicbrainz_albumid"], "legacy-album")
        self.assertEqual(albums[0]["relative_path"], "artist/album")
        self.assertEqual(tracks[0]["album_key"], "mbid:legacy-album")
        self.assertEqual(
            tracks[0]["relative_track_path"],
            "various artists/legacy/01.flac",
        )
        with closing(self.db.connect()) as db:
            album = db.execute(
                "SELECT album_identity,album_key,musicbrainz_albumid,relative_path "
                "FROM album_artwork_write_coordination"
            ).fetchone()
            track = db.execute(
                "SELECT track_identity,album_identity,album_key,relative_track_path "
                "FROM comp_track_write_coordination"
            ).fetchone()
        self.assertEqual(album["album_identity"], "key:mbid:legacy-album")
        self.assertEqual(album["album_key"], "mbid:legacy-album")
        self.assertEqual(album["musicbrainz_albumid"], "legacy-album")
        self.assertEqual(album["relative_path"], "artist/album")
        self.assertEqual(
            track["track_identity"],
            "key:mbid:legacy-album|track:various artists/legacy/01.flac",
        )
        self.assertEqual(track["album_identity"], "key:mbid:legacy-album")

    def test_opposing_comp_event_resolves_the_indexed_case_preserving_path(self):
        self.set_flac_embedded_cover(self.files[0], 300)
        artwork = embedded_track_artwork_bytes(self.files[0])
        self.assertIsNotNone(artwork)
        event = {
            "album_key": self.row["album_key"],
            # Coordination identities are intentionally normalized while the
            # physical Linux fixture retains its mixed-case directory names.
            "relative_track_path": "test artist/test album/1.flac",
            "artwork_sha256": hashlib.sha256(artwork).hexdigest(),
        }

        self.assertTrue(self.services._persist_opposing_comp_track(event))
        with closing(self.db.connect()) as db:
            written = db.execute(
                "SELECT track_path,outcome FROM compilation_track_artwork"
            ).fetchone()
            progress = db.execute(
                "SELECT total_tracks,completed_tracks,status "
                "FROM compilation_album_progress"
            ).fetchone()
        self.assertEqual(written["track_path"], str(self.files[0]))
        self.assertEqual(written["outcome"], "embedded-existing")
        self.assertEqual(
            (progress["total_tracks"], progress["completed_tracks"], progress["status"]),
            (2, 1, "incomplete"),
        )
        # Browser polling reuses the durable projection for the unchanged
        # Windows event instead of reopening and hashing the NAS audio file.
        with patch(
            "webgui.services.embedded_track_artwork_bytes",
            side_effect=AssertionError("durable coordination was re-read"),
        ):
            self.assertTrue(self.services._persist_opposing_comp_track(event))

    def test_comp_report_swap_is_reversible_and_keeps_the_actual_writer(self):
        events = [record_track_event(self.db, new_track_event(
            self.row, {"path": path}, self.services.runtime.music, writer, "embed-comp-track", "verified-digest",
        )) for path, writer in zip(self.files, ("windows", "webgui"))]

        def selection(rows):
            return [{key: row[key] for key in ("event_id", "revision")} for row in rows]

        first = save_comp_report_track_swaps(self.db, selection(events[:1]))
        self.assertEqual(first[0]["writer"], "windows")
        self.assertEqual(first[0]["report_swap_event_id"], first[0]["event_id"])
        with self.assertRaises(psycopg.errors.SerializationFailure):
            save_comp_report_track_swaps(self.db, selection(events))
        current = {row["writer"]: row for row in current_track_rows(self.db)}
        self.assertIsNone(current["webgui"]["report_swap_event_id"], "the stale batch is atomic")

        second = save_comp_report_track_swaps(self.db, selection([current["windows"], current["webgui"]]))
        by_writer = {row["writer"]: row for row in second}
        self.assertIsNone(by_writer["windows"]["report_swap_event_id"])
        self.assertEqual(by_writer["webgui"]["report_swap_event_id"], by_writer["webgui"]["event_id"])
        self.assertEqual(by_writer["webgui"]["artwork_sha256"], "verified-digest")
        newer = new_track_event(self.row, {"path": self.files[1]}, self.services.runtime.music,
            "webgui", "embed-comp-track", "new-digest")
        newer["source_completed_ms"] += 1
        record_track_event(self.db, newer)
        current = next(row for row in current_track_rows(self.db) if row["writer"] == "webgui")
        self.assertEqual(current["event_id"], newer["event_id"])
        self.assertNotEqual(current["report_swap_event_id"], current["event_id"])
        self.assertEqual(self.services.index_changes()["outstanding"], 0)

    def test_matching_opposing_comp_event_preserves_artwork_source_provenance(self):
        self.set_flac_embedded_cover(self.files[0], 300)
        artwork = embedded_track_artwork_bytes(self.files[0])
        self.assertIsNotNone(artwork)
        digest = hashlib.sha256(artwork).hexdigest()
        event = {
            "album_key": self.row["album_key"],
            "relative_track_path": "test artist/test album/1.flac",
            "artwork_sha256": digest,
        }
        with closing(self.db.connect()) as db, db:
            db.execute(
                "INSERT INTO compilation_track_artwork"
                "(track_path,recording_mbid,artist_mbid,source_kind,source_locator,"
                "release_mbid,artwork_sha256,outcome,applied_at,splined_version) "
                "VALUES(?,'','','itunes','provider-result',NULL,?,"
                "'embedded-existing',now(),'test')",
                (str(self.files[0]), digest),
            )

        # Coordination owns the cross-client override presentation.  The
        # original provider remains artwork provenance and no NAS re-read is
        # necessary when the durable digest already matches.
        with patch(
            "webgui.services.embedded_track_artwork_bytes",
            side_effect=AssertionError("matching durable artwork was re-read"),
        ):
            self.assertTrue(self.services._persist_opposing_comp_track(event))
        with closing(self.db.connect()) as db:
            source = db.execute(
                "SELECT source_kind FROM compilation_track_artwork WHERE track_path=?",
                (str(self.files[0]),),
            ).fetchone()[0]
        self.assertEqual(source, "itunes")

    def test_windows_comp_repair_preserves_postgres_owned_completion(self):
        self.set_flac_embedded_cover(self.files[0], 280)
        original_digest = hashlib.sha256(embedded_track_artwork_bytes(self.files[0])).hexdigest()
        with closing(self.db.connect()) as db, db:
            db.execute(
                "INSERT INTO compilation_track_artwork"
                "(track_path,recording_mbid,artist_mbid,source_kind,source_locator,"
                "release_mbid,artwork_sha256,outcome,applied_at,splined_version) "
                "VALUES(?,'verified-recording','verified-artist','itunes','provider-result',"
                "'verified-release',?,'embedded-replaced','2026-11-30','original-version')",
                (str(self.files[0]), original_digest),
            )

        self.set_flac_embedded_cover(self.files[0], 300)
        digest = hashlib.sha256(embedded_track_artwork_bytes(self.files[0])).hexdigest()
        self.assertNotEqual(original_digest, digest)
        event = record_track_event(self.db, new_track_event(
            self.row, {"path": self.files[0]}, self.services.runtime.music,
            "windows", "repair-comp-track", digest,
        ))
        [projected] = self.services.comp_track_write_coordination()
        self.assertTrue(projected["readable"])
        self.assertEqual(projected["event_id"], event["event_id"])
        with closing(self.db.connect()) as db:
            completion = db.execute(
                "SELECT recording_mbid,artist_mbid,source_kind,source_locator,release_mbid,"
                "artwork_sha256,outcome,applied_at,splined_version FROM compilation_track_artwork WHERE track_path=?",
                (str(self.files[0]),),
            ).fetchone()
        self.assertEqual(tuple(completion.values()), (
            "verified-recording", "verified-artist", "itunes", "provider-result", "verified-release",
            digest, "embedded-replaced", "2026-11-30", "original-version",
        ))
        self.assertEqual(self.services.index_changes()["outstanding"], 0)

    def test_failed_album_write_does_not_claim_coordination(self):
        with patch(
            "webgui.services.core.install_canonical_cover",
            side_effect=OSError("synthetic artwork write failure"),
        ):
            with self.assertRaisesRegex(OSError, "synthetic artwork write failure"):
                self.services.write_cover(self.payload())
        with closing(self.db.connect()) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM album_artwork_write_coordination"
                ).fetchone()[0],
                0,
            )
        self.assertFalse(self.services._coordination_outbox_path.exists())

    def test_album_embedding_validation_preserves_unknown_on_read_failure(self):
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE albums SET embedded_tracks=1,embedded_validation_status='verified' "
                "WHERE album_key=?",
                (self.row["album_key"],),
            )
        with patch(
            "webgui.services.embedded_track_artwork_bytes",
            side_effect=OSError("synthetic read failure"),
        ):
            result = self.services.validate_album_embedding(self.row["album_key"])

        self.assertEqual(result["status"], "retry")
        self.assertEqual(result["embedded_tracks"], 1)
        projected = self.services.catalog.album(self.row["album_key"])
        self.assertEqual(projected["embedded_validation"], "retry")
        self.assertEqual(projected["embedded"], 1)

        # WebGUI-owned writes advance the saved inventory baseline, while a
        # later external change to the same Album still requires review.
        stat = self.files[0].stat()
        os.utime(
            self.files[0],
            ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000),
        )
        changes = self.services.index_changes()
        self.assertEqual(changes["count"], 1)
        self.assertEqual(changes["changed"], 1)

    def test_album_embedding_validation_requires_preferred_size_on_every_track(self):
        album_id = self.row["album_key"]
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE albums SET embedded_tracks=2,embedded_validation_status='unknown',"
                "embedded_validated_at=NULL WHERE album_key=?",
                (album_id,),
            )

        # A projected historical count is not evidence.  Physical readback of
        # two readable tracks with no artwork confirms attention instead.
        missing = self.services.validate_album_embedding(album_id)
        self.assertEqual(
            (missing["status"], missing["embedded_tracks"], missing["preferred_side"]),
            ("verified", 0, 300),
        )

        self.set_flac_embedded_cover(self.files[0], 300)
        partial = self.services.validate_album_embedding(album_id)
        self.assertEqual(
            (partial["status"], partial["embedded_tracks"]), ("verified", 1)
        )

        self.set_flac_embedded_cover(self.files[1], 299)
        wrong_size = self.services.validate_album_embedding(album_id)
        self.assertEqual(
            (wrong_size["status"], wrong_size["embedded_tracks"]),
            ("verified", 1),
        )

        self.set_flac_embedded_cover(self.files[1], 301)
        oversized = self.services.validate_album_embedding(album_id)
        self.assertEqual(
            (oversized["status"], oversized["embedded_tracks"]),
            ("verified", 1),
        )

        self.set_flac_embedded_cover(self.files[1], 300, height=301)
        non_square = self.services.validate_album_embedding(album_id)
        self.assertEqual(
            (non_square["status"], non_square["embedded_tracks"]),
            ("verified", 1),
        )

        self.set_flac_embedded_cover(self.files[1], 300)
        complete = self.services.validate_album_embedding(album_id)
        self.assertEqual(
            (complete["status"], complete["embedded_tracks"], complete["track_count"]),
            ("verified", 2, 2),
        )

    def test_cover_format_replacement_stages_and_embeds_without_reusing_stale_handle(self):
        stale_cover = self.services.catalog.image(self.cover)
        self.runtime.cfg["output"].update(
            preserve_file=True,
            file_formats=["png"],
        )

        staged = self.services.stage_album(
            {
                "album_id": self.row["album_key"],
                "image": stale_cover,
                "adjustments": {"Brightness": 20},
            }
        )

        destination = self.cover.with_suffix(".png")
        self.assertTrue(destination.is_file())
        self.assertTrue(self.cover.with_name("cover-(2).jpg").is_file())
        with self.assertRaisesRegex(KeyError, "preview expired after the artwork changed"):
            self.services.catalog.image_source(stale_cover)

        result = self.services.embed_album(staged)
        self.assertTrue(result["verified"])
        self.assertEqual(result["tracks"], len(self.files))
        for path in self.files:
            with Image.open(BytesIO(embedded_track_artwork_bytes(path))) as image:
                self.assertEqual(image.size, (300, 300))

    def test_materialized_album_card_keeps_live_catalog_status_and_revalidates_art(self):
        from webgui.artist_overview import Store
        from webgui.catalog import PreviewApp

        storage = Storage(self.root / "v2_common")
        catalog = PreviewApp(self.root / "music", self.db, storage.path("artist_art"),
                             storage.path("credentials_webgui"), storage=storage, cache=storage.path("cache"))
        artist_id = str(self.row["artist_key"])
        first = catalog.artist(artist_id, require_eligible=True, materialize=True)
        store = Store(storage, first["name"])
        version = store.read()["card_revision"]
        album = first["albums"][0]
        self.assertTrue(catalog.image_source(album["cover"]).samefile(self.cover))
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET status='processed' WHERE album_key=?", (album["id"],))
        with patch.object(catalog, "album_cover_path", side_effect=AssertionError("unchanged cover resolved")):
            current = catalog.artist(artist_id, require_eligible=True, materialize=True)
        self.assertEqual(current["albums"][0]["status"], "processed")
        self.assertEqual(store.read()["card_revision"], version)
        Image.new("RGB", (200, 200), "green").save(self.cover)
        updated = catalog.artist(artist_id, require_eligible=True, materialize=True)
        self.assertNotEqual(updated["albums"][0]["cover"], album["cover"])
        self.assertEqual(store.read()["card_revision"], version + 1)

    def test_artist_thumbnail_reuses_materialized_portrait_with_local_priority(self):
        from webgui.artist_overview import Store, overview, provider_key

        storage = Storage(self.root / "v2_common")
        storage.path("credentials_webgui").mkdir(parents=True)
        storage.path("navidrome").mkdir(parents=True)
        server = "http://navidrome.invalid"
        (storage.path("credentials_webgui") / "navidrome.json").write_text(
            json.dumps({"server_url": server}), encoding="utf-8",
        )
        provider_portrait = storage.path("navidrome") / "navidrome-192-fixture.png"
        Image.new("RGB", (192, 192), "purple").save(provider_portrait)
        provider_banner = storage.path("navidrome") / "navidrome-banner-fixture.png"
        Image.new("RGB", (320, 180), "blue").save(provider_banner)
        local_banner = self.artist_portrait.with_name("banner.png")
        Image.new("RGB", (320, 180), "yellow").save(local_banner)
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET musicbrainz_albumid=NULL WHERE album_key=?", (self.row["album_key"],))
        artist_id = str(self.row["artist_key"])
        store = Store(storage, "Test Artist")
        provider = provider_key(server)
        attempt = store.begin(provider, False)
        store.finish(provider, attempt, overview(
            portrait=store.reference(provider_portrait), banner=store.reference(provider_banner),
        ))
        config = tomlkit.parse(self.config.read_text(encoding="utf-8"))
        storage.apply_to(config)
        storage.config_file.parent.mkdir(parents=True)
        storage.config_file.write_text(tomlkit.dumps(config), encoding="utf-8")

        with patch("webgui.catalog.PreviewApp._navidrome_artists_by_name",
                      side_effect=AssertionError("cached thumbnail requested Navidrome")), \
                TestClient(create_app(storage.config_file, self.url, token="", start_worker=False)) as client:
            detail = client.get("/api/artist/overview", params={"id": artist_id})
            self.assertEqual(detail.status_code, 200, detail.text)
            artist = detail.json()["artist"]
            self.assertEqual(client.get(artist["portrait"]).content, self.artist_portrait.read_bytes())
            self.assertEqual(client.get(artist["banner"]).content, local_banner.read_bytes())
            self.assertTrue(store.read()["card"]["art"]["images"])
            with patch("webgui.catalog.local_candidates",
                       side_effect=AssertionError("unchanged thumbnail rediscovered Artist Art")):
                thumbnail = client.get("/api/artist/thumbnail", params={"id": artist_id})
            self.assertEqual(thumbnail.status_code, 200, thumbnail.text[:160])
            self.assertEqual(thumbnail.content, self.artist_portrait.read_bytes())

            Image.new("RGB", (196, 196), "green").save(self.artist_portrait)
            updated = client.get("/api/artist/thumbnail", params={"id": artist_id})
            self.assertEqual(updated.content, self.artist_portrait.read_bytes())

            self.artist_portrait.unlink()
            local_banner.unlink()
            fallback = client.get("/api/artist/thumbnail", params={"id": artist_id})
            self.assertEqual(fallback.status_code, 200, fallback.text[:160])
            self.assertEqual(fallback.content, provider_portrait.read_bytes())

    def test_postgres_track_credit_projects_featured_album_for_selected_artist(self):
        folder = self.root / "music" / "Album Owner" / "Guest Release"
        folder.mkdir(parents=True)
        path = folder / "guest.flac"
        sf.write(path, np.zeros((4410, 2)), 44100)
        audio = FLAC(path)
        for key, value in {
            "title": "Guest Track",
            "artist": "Album Owner feat. Test Artist",
            "albumartist": "Album Owner",
            "album": "Guest Release",
            "musicbrainz_albumid": "99999999-9999-4999-8999-999999999999",
            "musicbrainz_artistid": "88888888-8888-4888-8888-888888888888",
        }.items():
            audio[key] = value
        audio.save()
        Image.new("RGB", (180, 180), "purple").save(folder / "cover.jpg")
        self.services.refresh_index()

        artist = self.services.catalog.artist(self.row["artist_key"])
        featured = [album for album in artist["albums"] if album["name"] == "Guest Release"]
        self.assertEqual(len(featured), 1)
        self.assertTrue(featured[0]["featured"])

    def test_artist_art_search_uses_the_catalog_key_when_artist_mbid_is_blank(self):
        catalog = self.services.catalog
        artist_key = self.row["artist_key"]
        mbid = "22222222-2222-4222-8222-222222222222"
        self.assertEqual(artist_key, f"mbid:{mbid}")
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE artists SET musicbrainz_artistid=NULL WHERE artist_key=?", (artist_key,))
        catalog.artist_sources = ("fanarttv",)
        with patch("webgui.catalog.discover_artist_images", return_value=(
            [ArtistImage.read("Fanart portrait", self.artist_portrait)], [],
        )) as search:
            result = catalog.search_artist(artist_key)
        search.assert_called_once_with("Test Artist", mbid, catalog.credentials, enabled=("fanarttv",))
        self.assertEqual([item["name"] for item in result["candidates"]], ["Fanart portrait"])
        self.assertEqual(catalog.artist(artist_key)["mbid"], "")

    def _open_artwork_sources(self, page):
        from playwright.sync_api import expect
        expect(page.locator("#candidateFindings, #sourceDetails")).to_have_count(0)
        page.locator("#settingsButton").click()
        page.locator(".settings-nav").get_by_role("button", name="Artwork Sources").click()
        expect(page.locator(".settings-source-strip")).to_have_count(1)
        expect(page.locator(".settings-source-strip")).to_be_visible()

    def test_browser_artist_art_pages_and_quick_source_filter(self):
        try:
            from playwright.sync_api import expect, sync_playwright
        except ImportError as error:
            self.skipTest(f"Playwright is unavailable: {error}")

        images = []
        for role, count, dimensions, blue in (
            ("portrait", 12, (64, 64), 50),
            ("banner", 23, (80, 40), 200),
        ):
            for index in range(count):
                with BytesIO() as output:
                    Image.new("RGB", dimensions, (11 * index, 40 + 8 * index, blue)).save(output, format="PNG")
                    images.append(ArtistImage.read(f"Fanart {role} {index + 1}", output.getvalue()))
        images.append(ArtistImage.read("iTunes portrait", images[0].data))
        lookup = self.enterContext(patch("webgui.catalog.discover_artist_images", return_value=(images, [])))
        upload = self.root / "Uploaded Artist.png"
        Image.new("RGB", (240, 120), "orange").save(upload)
        original_media = [path.read_bytes() for path in [self.cover, *self.files]]

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(
                create_app(self.config, self.url, token="", start_worker=False),
                host="127.0.0.1", port=port, log_level="warning",
            ))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(.05)
                self.assertTrue(server.started)
                with sync_playwright() as playwright:
                    executable = os.environ.get("SPLINED_TEST_BROWSER_EXECUTABLE")
                    options = {"executable_path": executable} if executable else {
                        "channel": os.environ.get("SPLINED_TEST_BROWSER_CHANNEL", "chrome"),
                    }
                    browser = playwright.chromium.launch(**options)
                    page = browser.new_page(viewport={"width": 1500, "height": 1000})
                    page.goto(f"http://127.0.0.1:{port}")
                    page.locator("#artistList .library-row[data-artist-id]").first.click()
                    launch = page.locator("#searchButton")
                    # Keep the Album job present through every poll and every
                    # Artist Art action, including upscale and save.
                    waiting = {"id": "waiting-album", "kind": "scan", "state": "waiting",
                               "payload": {}, "progress": {}}
                    page.route("**/api/jobs", lambda route: route.fulfill(json=[waiting])
                               if route.request.method == "GET" else route.continue_())
                    page.evaluate("() => pollJobs()")
                    page.wait_for_function("() => state.jobs.some(job => job.id === 'waiting-album')")
                    write = page.locator("#writeButton")
                    page.locator("#artistArtEntry").click()
                    expect(write).to_have_text("WRITE Artist Art")
                    expect(launch).to_have_text("Find Images")
                    launch.click()
                    controls = page.locator("#candidateResultControls")
                    cards = page.locator("#candidateGrid .candidate-card")
                    # The preview button identifies the result. The two visible
                    # caption lines show the artwork type and image metadata.
                    banners = cards.get_by_role("button", name="Preview Fanart banner")
                    portraits = cards.get_by_role("button", name="Preview Fanart portrait")
                    expect(banners).to_have_count(10)
                    expect(portraits).to_have_count(10)
                    expect(cards.locator("strong").filter(has_text="Banner")).to_have_count(10)
                    controls.get_by_role("button", name="Show More Banners").click()
                    expect(banners).to_have_count(20)
                    controls.get_by_role("button", name="Show More Banners").click()
                    expect(cards.get_by_role("button", name="Preview Fanart banner 23", exact=True)).to_have_count(1)
                    expect(portraits).to_have_count(10)
                    controls.get_by_role("button", name="Show More Portraits").click()
                    expect(portraits).to_have_count(12)
                    page.locator("#mediaFilterToggle").click()
                    page.locator("#candidateFilterLock").click()
                    page.locator("#filterDone").click()
                    controls.get_by_role("radio", name="iTunes").check()
                    expect(cards).to_have_count(1)
                    expect(cards.first.get_by_role("button", name="Preview Fanart portrait 1", exact=True)).to_be_visible()
                    expect(cards.first.locator("strong")).to_contain_text("Portrait")
                    controls.get_by_role("radio", name="Fanart.tv").check()
                    expect(controls.get_by_role("radio", name="Fanart.tv")).to_be_checked()
                    expect(cards).to_have_count(35)
                    controls.get_by_role("radio", name="All Sources").check()
                    expect(cards.filter(has_text="Local")).not_to_have_count(0)
                    expect(page.locator("#candidateFilterLock")).to_have_attribute("aria-pressed", "true")
                    with page.expect_file_chooser() as chooser:
                        page.locator("#uploadArtwork").click()
                    chooser.value.set_files(upload)
                    page.wait_for_function("() => state.selectedPortrait?.kind === 'artist'")
                    uploaded = cards.filter(has=page.get_by_role("button", name="Preview Uploaded Artist"))
                    expect(uploaded).to_have_count(1)
                    uploaded.locator(".candidate-radio.banner").click()
                    page.wait_for_function("() => state.radioArtist && state.radioBanner")
                    page.get_by_role("tab", name="Package").click()
                    page.locator("#themedPackaging").click()
                    expect(page.locator("#themedPackaging")).to_have_attribute("aria-pressed", "true")
                    page.locator("#toggleFit").click()
                    page.locator('#fitControls button[data-component=banner]').click()
                    banner = page.locator("#selectedFrame")
                    banner.hover()
                    page.mouse.wheel(0, -100)
                    page.wait_for_function("() => state.fit.banner.zoom > 1 && state.fit.banner.fromTheme")
                    bounds = banner.bounding_box()
                    x, y = bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2
                    page.mouse.move(x, y)
                    page.mouse.down()
                    page.mouse.move(x + 18, y + 10)
                    page.mouse.up()
                    page.wait_for_function("() => state.fit.banner.x > 0 && state.fit.banner.y > 0")
                    page.locator("#upscaleButton").click()
                    expect(page.locator("#statusText")).to_contain_text("Upscale preview")
                    write.click()
                    expect(page.locator("#statusText")).to_have_text("Written: artist.png, banner.png")
                    self.assertTrue(page.evaluate("state.jobs.some(job => job.id === 'waiting-album')"))
                    reloaded = page.evaluate("({portrait: state.artist.portrait, banner: state.artist.banner})")
                    self.assertTrue(reloaded["portrait"])
                    self.assertTrue(reloaded["banner"])
                    with Image.open(self.artist_portrait.with_name("banner.png")) as saved_banner:
                        self.assertEqual(saved_banner.height, round(saved_banner.width * 3 / 7))
                    self.assertEqual([path.read_bytes() for path in [self.cover, *self.files]], original_media)
                    browser.close()
                lookup.assert_called_once()
            finally:
                server.should_exit = True
                thread.join(10)

    def test_unknown_artist_biographies_and_original_art_survive_reload(self):
        audio = FLAC(self.files[0])
        audio["artist"] = "Test Artist feat. Guest Credit"
        audio["date"] = "1991"
        audio.save()
        self.services.refresh_index()
        owner_id = self.row["artist_key"]
        catalog = self.services.catalog
        catalog._save_artist_profile(owner_id, {"biography": "Original owner biography."})
        assets = Path(__file__).parents[1] / "static" / "assets"

        app = create_app(self.config, self.url, token="", start_worker=False)
        with patch("webgui.catalog.discover_artist_profile", return_value=None), TestClient(app) as client:
            client.headers["X-Splined-CSRF"] = client.get("/api/status").json()["csrf"]
            route = "/api/artist/unknown-profile"
            staged = client.post(route, json={"artist_id": owner_id})
            self.assertEqual(staged.status_code, 200, staged.text)
            self.assertTrue(staged.json()["review_required"])
            self.assertEqual(catalog._stored_artist_profile(owner_id)["biography"], "Original owner biography.")
            self.assertIsNone(catalog._unknown_artist_biography(owner_id, "Test Artist"))
            components = staged.json()["artwork"]
            for component in components:
                self.assertEqual(client.get(component["image"]).content, (assets / component["name"]).read_bytes())
            written = client.post("/api/artwork/artist", json={"artist_id": owner_id, "components": components})
            self.assertEqual(written.status_code, 200, written.text)
            banner = self.artist_portrait.with_name("banner.png")
            self.assertEqual(self.artist_portrait.read_bytes(), (assets / "Unknown Artist Portrait.png").read_bytes())
            self.assertEqual(banner.read_bytes(), (assets / "Unknown Artist Banner.png").read_bytes())

            changed = client.post(route, json={"artist_id": owner_id, "replace": True})
            self.assertEqual(changed.status_code, 200, changed.text)
            self.assertIn("Test Artist's Artist Albums include Test Album", changed.json()["metadata"]["biography"])
            self.assertTrue(client.post(route, json={"artist_id": owner_id}).json()["review_required"])
            self.assertIn("Artist Albums", catalog.artist_metadata(owner_id)["biography"])
            self.assertEqual(catalog.artist_metadata(owner_id, refresh=True)["biography"], "Original owner biography.")
            self.assertEqual(self.artist_portrait.read_bytes(), (assets / "Unknown Artist Portrait.png").read_bytes())
            self.assertEqual(banner.read_bytes(), (assets / "Unknown Artist Banner.png").read_bytes())

            guests = [artist for artist in catalog.artists("Guest Credit") if artist["name"] == "Guest Credit"]
            self.assertEqual(len(guests), 1)
            guest_id = guests[0]["id"]
            guest = client.post(route, json={"artist_id": guest_id})
            self.assertEqual(guest.status_code, 200, guest.text)
            self.assertFalse(guest.json()["review_required"])
            biography = guest.json()["metadata"]
            self.assertIn("Guest Credit is a credited Artist with appearances on releases associated with Test Artist, including Test Album (1991)", biography["biography"])
            self.assertEqual(biography["biography_related_id"], owner_id)
            self.assertEqual(client.get("/api/artist", params={"id": biography["biography_related_id"]}).json()["name"], "Test Artist")
            self.assertEqual(catalog.artist_metadata(guest_id, refresh=True)["biography"], biography["biography"])
            with closing(self.db.connect()) as db:
                self.assertIsNone(db.execute("SELECT 1 FROM artists WHERE artist_key=?", (guest_id,)).fetchone())

        restarted = create_app(self.config, self.url, token="", start_worker=False)
        with patch("webgui.catalog.discover_artist_profile", return_value=None), TestClient(restarted) as client:
            self.assertEqual(client.get("/api/artist/metadata", params={"id": guest_id}).json()["biography"], biography["biography"])
            verified = {"biography": "Verified Guest Credit provider biography.", "source": "fixture"}
            with patch("webgui.catalog.discover_artist_profile", return_value=verified):
                passive = client.get("/api/artist/metadata", params={"id": guest_id, "refresh": "true"})
                self.assertEqual(passive.json()["biography"], biography["biography"])
                self.assertTrue(catalog._unknown_artist_biography(guest_id, "Guest Credit")["active"])
                refused = client.post("/api/artist/metadata/refresh", json={"id": guest_id})
                self.assertEqual(refused.status_code, 403)
                client.headers["X-Splined-CSRF"] = client.get("/api/status").json()["csrf"]
                refreshed = client.post("/api/artist/metadata/refresh", json={"id": guest_id})
                self.assertEqual(refreshed.status_code, 200, refreshed.text)
            self.assertEqual(refreshed.json()["biography"], verified["biography"])
            self.assertNotIn("biography_related_id", refreshed.json())
            self.assertFalse(catalog._unknown_artist_biography(guest_id, "Guest Credit")["active"])
            # A Windows save can update the same record while WebGUI has cached provider metadata.
            with closing(self.db.connect()) as db, db:
                db.execute(
                    "UPDATE unknown_artist_biographies SET generated=?,active=TRUE WHERE selection_id=?",
                    ("Updated biography from Windows.", "biography:guestcredit"),
                )
            overview = client.get("/api/artist/overview", params={"id": guest_id}).json()
            self.assertEqual(overview["metadata"]["biography"], "Updated biography from Windows.")
            client.headers["X-Splined-CSRF"] = client.get("/api/status").json()["csrf"]
            self.assertTrue(client.post(route, json={"artist_id": guest_id}).json()["review_required"])

    def test_newer_shared_saves_survive_delayed_provider_refresh(self):
        catalog = self.services.catalog
        artist_id = self.row["artist_key"]
        artist_name = "Test Artist"
        original = "Preserved original biography."
        catalog._save_artist_profile(artist_id, {"biography": original})
        app = create_app(self.config, self.url, token="", start_worker=False)
        route = "/api/artist/metadata/refresh"
        with TestClient(app) as client:
            client.headers["X-Splined-CSRF"] = client.get("/api/status").json()["csrf"]
            saved = client.post("/api/artist/unknown-profile", json={"artist_id": artist_id, "replace": True})
            self.assertEqual(saved.status_code, 200, saved.text)
            for identical in (True, False):
                with self.subTest(identical=identical):
                    before = catalog._unknown_artist_biography(artist_id, artist_name)
                    started, finish = threading.Event(), threading.Event()
                    latest_text = before["generated"] if identical else "New explicit shared biography."

                    def delayed_provider(*_args):
                        started.set()
                        if not finish.wait(10):
                            raise AssertionError("test provider never released")
                        return {"biography": "Stale provider biography.", "source": "fixture"}

                    # Exercise the real metadata loader with deterministic
                    # provider output, even when an original can be restored.
                    with (
                        patch.object(type(catalog), "_stored_artist_profile", return_value=None),
                        patch("webgui.catalog.discover_artist_profile", side_effect=delayed_provider),
                        ThreadPoolExecutor(max_workers=1) as pool,
                    ):
                        response = pool.submit(client.post, route, json={"id": artist_id})
                        try:
                            self.assertTrue(started.wait(10))
                            with closing(self.db.connect()) as db, db:
                                db.execute(
                                    "UPDATE unknown_artist_biographies SET generated=? WHERE selection_id=?",
                                    (latest_text, before["selection_id"]),
                                )
                        finally:
                            finish.set()
                        reply = response.result(timeout=10)
                    self.assertEqual(reply.status_code, 200, reply.text)
                    self.assertEqual(reply.json()["biography"], latest_text)
                    after = catalog._unknown_artist_biography(artist_id, artist_name)
                    self.assertNotEqual(after["revision"], before["revision"])
                    self.assertTrue(after["active"])
                    self.assertEqual(after["generated"], latest_text)
                    self.assertEqual(catalog._stored_artist_profile(artist_id)["biography"], original)

            with patch("webgui.catalog.discover_artist_profile", return_value=None):
                restored = client.post(route, json={"id": artist_id})
            self.assertEqual(restored.json()["biography"], original)
            self.assertFalse(catalog._unknown_artist_biography(artist_id, artist_name)["active"])

    def test_slow_replacement_keeps_the_newer_committed_biography(self):
        catalog = self.services.catalog
        artist_id = self.row["artist_key"]
        artist_name = "Test Artist"
        catalog._save_artist_profile(artist_id, {"biography": "Original."})
        catalog.unknown_artist_profile(artist_id, replace=True)
        started, finish = threading.Event(), threading.Event()
        evidence = catalog._unknown_biography_evidence

        def delayed_evidence(artist_id):
            started.set()
            if not finish.wait(10):
                raise AssertionError("test replacement never released")
            return evidence(artist_id)

        with patch.object(catalog, "_unknown_biography_evidence", side_effect=delayed_evidence), ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(catalog.unknown_artist_profile, artist_id, replace=True)
            try:
                self.assertTrue(started.wait(10))
                before = catalog._unknown_artist_biography(artist_id, artist_name)
                with closing(self.db.connect()) as db, db:
                    db.execute(
                        "UPDATE unknown_artist_biographies SET generated=? WHERE selection_id=?",
                        ("Newer explicit replacement.", before["selection_id"]),
                    )
                newer = catalog._unknown_artist_biography(artist_id, artist_name)
            finally:
                finish.set()
            self.assertEqual(pending.result(timeout=10)["metadata"]["biography"], newer["generated"])
        self.assertEqual(catalog._unknown_artist_biography(artist_id, artist_name), newer)

    def test_artist_comp_report_is_scoped_while_full_fallback_keeps_every_track(self):
        comp = self.root / "music" / "Compilations" / "Billboard Fixture"
        other_album = self.root / "music" / "Other Artist" / "Other Release"
        comp.mkdir(parents=True)
        other_album.mkdir(parents=True)

        def write_track(
            path,
            *,
            title,
            artist,
            albumartist,
            album,
            album_mbid="",
            artist_mbid="",
            recording_mbid="",
        ):
            sf.write(path, np.zeros((4410, 2)), 44100)
            audio = FLAC(path)
            values = {
                "title": title,
                "artist": artist,
                "albumartist": albumartist,
                "album": album,
            }
            if album_mbid:
                values["musicbrainz_albumid"] = album_mbid
            if artist_mbid:
                values["musicbrainz_artistid"] = artist_mbid
            if recording_mbid:
                values["musicbrainz_trackid"] = recording_mbid
            if albumartist == "Various Artists":
                values["musicbrainz_albumartistid"] = "89ad4ac3-39f7-470e-963a-56509c546377"
            for key, value in values.items():
                audio[key] = value
            audio.save()

        target_path = comp / "01 Test Artist - Target.flac"
        other_path = comp / "02 Other Artist - Other.flac"
        featured_path = comp / "03 Various Artists feat Test Artist.flac"
        write_track(
            target_path,
            title="Target",
            artist="test artist",
            albumartist="Various Artists",
            album="Billboard Fixture",
            artist_mbid="22222222-2222-4222-8222-222222222222",
            recording_mbid="11111111-1111-4111-8111-111111111111",
        )
        write_track(
            other_path,
            title="Other",
            artist="Other Artist",
            albumartist="Various Artists",
            album="Billboard Fixture",
            artist_mbid="77777777-7777-4777-8777-777777777777",
            recording_mbid="33333333-3333-4333-8333-333333333333",
        )
        write_track(
            featured_path,
            title="Featured Target",
            artist="Various Artists feat. Test Artist",
            albumartist="Various Artists",
            album="Billboard Fixture",
            artist_mbid="22222222-2222-4222-8222-222222222222",
            recording_mbid="44444444-4444-4444-8444-444444444444",
        )
        write_track(
            other_album / "01 Other.flac",
            title="Other Release Track",
            artist="Other Artist",
            albumartist="Other Artist",
            album="Other Release",
            album_mbid="66666666-6666-4666-8666-666666666666",
            artist_mbid="77777777-7777-4777-8777-777777777777",
        )
        Image.new("RGB", (180, 180), "purple").save(comp / "cover.jpg")
        self.services.refresh_index()

        with closing(self.db.connect()) as db:
            comp_row = db.execute(
                "SELECT album_key FROM albums WHERE path=?", (str(comp),)
            ).fetchone()
            other_artist = db.execute(
                "SELECT artist_key FROM artists WHERE artist_name='Other Artist'"
            ).fetchone()

        first = self.services.comp_report(self.row["artist_key"])
        repeated = self.services.comp_report(self.row["artist_key"])
        other = self.services.comp_report(other_artist["artist_key"])
        full = self.services.catalog.fallback_tracks(comp_row["album_key"])

        self.assertEqual([group["id"] for group in first], [comp_row["album_key"]])
        self.assertEqual(
            {track["file"] for track in first[0]["tracks"]},
            {target_path.name, featured_path.name},
        )
        self.assertEqual(
            [track["key"] for track in repeated[0]["tracks"]],
            [track["key"] for track in first[0]["tracks"]],
        )
        self.assertEqual(
            {track["file"] for track in other[0]["tracks"]}, {other_path.name}
        )
        self.assertEqual({track["file"] for track in full}, {
            target_path.name, other_path.name, featured_path.name,
        })
        target_key = next(
            track["key"] for track in first[0]["tracks"]
            if track["file"] == target_path.name
        )
        other_key = next(track["key"] for track in full if track["file"] == other_path.name)
        scoped_payload = self.services.validate_comp_payload({
            "artist_id": self.row["artist_key"],
            "album_id": comp_row["album_key"],
            "track_keys": [target_key],
        })
        self.assertEqual(scoped_payload["track_keys"], [target_key])
        with self.assertRaisesRegex(ValueError, "not in this Artist's COMP report"):
            self.services.validate_comp_payload({
                "artist_id": self.row["artist_key"],
                "album_id": comp_row["album_key"],
                "track_keys": [other_key],
            })
        full_payload = self.services.validate_comp_payload({
            "album_id": comp_row["album_key"],
            "track_keys": [target_key, other_key],
        })
        self.assertEqual(full_payload["track_keys"], [target_key, other_key])

        candidate = self.runtime.temporary_cache / "selected-comp-candidate.png"
        candidate.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (900, 600), "orange").save(candidate)
        candidate_url = self.services.catalog.image(candidate)
        with patch.object(
            self.services.catalog,
            "image",
            wraps=self.services.catalog.image,
        ) as publish:
            prepared = self.services.prepare_comp_thumbnail({
                "artist_id": self.row["artist_key"],
                "album_id": comp_row["album_key"],
                "track_key": target_key,
                "image": candidate_url,
                "adjustments": {"Brightness": 8},
                "upscale": True,
            })
        # The full rendered preview stays in-process. Only the final bounded
        # embedded thumbnail is published to the browser cache.
        self.assertEqual(
            len([
                call for call in publish.call_args_list
                if isinstance(call.args[0], bytes)
            ]),
            1,
        )
        self.assertFalse(prepared["audio_written"])
        self.assertEqual((prepared["width"], prepared["height"]), (300, 300))
        self.assertIsNone(embedded_track_artwork_bytes(target_path))
        restarted_services = Services(self.runtime)
        with patch.object(
            restarted_services, "_comp_track_authority_validated", return_value=True
        ):
            embedded = restarted_services.embed_comp_track({
                "artist_id": self.row["artist_key"],
                "album_id": comp_row["album_key"],
                "track_key": target_key,
                "image": self.services.catalog.image(candidate),
                "adjustments": {"Brightness": 8},
                "upscale": True,
                "prepared_id": prepared["prepared_id"],
                "prepared_sha256": prepared["sha256"],
            })
        self.assertEqual((embedded["width"], embedded["height"]), (300, 300))
        self.assertEqual(embedded["artwork_sha256"], prepared["sha256"])
        self.assertTrue(embedded["coordination"]["durable"])
        self.assertEqual(embedded["coordination"]["writer"], "webgui")
        with Image.open(BytesIO(embedded_track_artwork_bytes(target_path))) as image:
            self.assertEqual(image.size, (300, 300))
        self.assertIsNone(embedded_track_artwork_bytes(other_path))
        self.assertIsNone(embedded_track_artwork_bytes(featured_path))
        with closing(self.db.connect()) as db:
            written = list(db.execute(
                "SELECT track_path FROM compilation_track_artwork"
            ))
            track_coordination = list(db.execute(
                "SELECT relative_track_path,writer,artwork_sha256 "
                "FROM comp_track_write_coordination"
            ))
            album_coordination_count = db.execute(
                "SELECT count(*) FROM album_artwork_write_coordination"
            ).fetchone()[0]
        self.assertEqual([row["track_path"] for row in written], [str(target_path)])
        self.assertEqual(album_coordination_count, 0)
        self.assertEqual(len(track_coordination), 1)
        self.assertEqual(track_coordination[0]["writer"], "webgui")
        self.assertEqual(
            track_coordination[0]["artwork_sha256"], embedded["artwork_sha256"]
        )
        self.assertEqual(
            track_coordination[0]["relative_track_path"],
            "compilations/billboard fixture/" + target_path.name.casefold(),
        )

        target_art = embedded_track_artwork_bytes(target_path)
        with patch.object(
            self.services, "_comp_track_authority_validated", return_value=True
        ):
            full_embedded = self.services.embed_comp_track({
                "album_id": comp_row["album_key"],
                "track_key": other_key,
                "image": self.services.catalog.image(candidate),
                "adjustments": {"Exposure": -4},
                "upscale": False,
            })
        self.assertEqual((full_embedded["width"], full_embedded["height"]), (300, 300))
        self.assertEqual(embedded_track_artwork_bytes(target_path), target_art)
        with Image.open(BytesIO(embedded_track_artwork_bytes(other_path))) as image:
            self.assertEqual(image.size, (300, 300))
        self.assertIsNone(embedded_track_artwork_bytes(featured_path))
        with closing(self.db.connect()) as db:
            written = {
                row["track_path"]
                for row in db.execute(
                    "SELECT track_path FROM compilation_track_artwork"
                )
            }
            track_coordination_count = db.execute(
                "SELECT count(*) FROM comp_track_write_coordination"
            ).fetchone()[0]
        self.assertEqual(written, {str(target_path), str(other_path)})
        self.assertEqual(track_coordination_count, 2)

    def test_read_mode_and_invalid_destinations_do_not_write(self):
        original = self.cover.read_bytes()
        self.runtime.cfg["mode"] = "read"
        with self.assertRaises(PermissionError):
            self.services.write_cover(self.payload())
        with self.assertRaises(PermissionError):
            self.services.stage_album(self.payload())
        self.assertEqual(self.cover.read_bytes(), original)
        with self.assertRaises(ValueError):
            self.services.catalog.image_source("/etc/passwd")
        outside = self.root / "outside.png"
        Image.new("RGB", (20, 20), "red").save(outside)
        self.assertIsNone(self.services.catalog.image(outside))

    def test_upscale_preview_honors_native_resolution_and_percentage_ceiling(self):
        source = self.runtime.cache / "small-cover.png"
        source.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (600, 900), "purple").save(source)
        image = self.services.catalog.image(source)
        self.runtime.cfg["output"]["upscale_below_ideal"] = False
        preserved = self.services.preview(
            {"image": image, "kind": "cover", "upscale": True}
        )
        self.assertEqual((preserved["width"], preserved["height"]), (600, 900))
        self.assertFalse(preserved["upscaled"])
        self.assertIn("Actual source resolution preserved", preserved["reason"])

        self.runtime.cfg["output"]["upscale_below_ideal"] = True
        self.runtime.cfg["output"].update(
            upscale_max_percent=200, upscale_tint_percent=100, upscale_tint_color="#1133CC"
        )
        enlarged = self.services.preview(
            {"image": image, "kind": "cover", "upscale": True}
        )
        self.assertEqual((enlarged["width"], enlarged["height"]), (1200, 1800))
        self.assertTrue(enlarged["upscaled"])
        self.assertIn("200% ceiling", enlarged["reason"])
        self.assertEqual(enlarged["upscale_percent"], 200.0)
        self.assertTrue(enlarged["upscale_limited"])
        with Image.open(self.services.catalog.image_source(enlarged["image"])) as enhanced:
            self.assertEqual(enhanced.convert("RGB").getpixel((50, 50)), (17, 51, 204))

        ideal_source = self.runtime.cache / "near-ideal-cover.png"
        Image.new("RGB", (1500, 1500), "navy").save(ideal_source)
        ideal_preview = self.services.preview(
            {
                "image": self.services.catalog.image(ideal_source),
                "kind": "comp",
                "upscale": True,
            }
        )
        self.assertEqual(
            (ideal_preview["width"], ideal_preview["height"]), (1800, 1800)
        )
        self.assertEqual(ideal_preview["upscale_percent"], 120.0)
        self.assertFalse(ideal_preview["upscale_limited"])
        self.assertIn("120% to 1800px Ideal", ideal_preview["reason"])
        self.assertNotIn("200%", ideal_preview["reason"])
        self.assertEqual(ideal_preview["embedded_thumbnail_size"], 300)
        self.assertTrue(list((self.runtime.temporary_cache / "web-images").iterdir()))
        self.assertFalse((self.runtime.cache / "web-images").exists())

    def test_staged_queue_survives_worker_restart_and_verifies_artifact(self):
        staged = self.services.stage_album(self.payload())
        self.assertIsNone(staged["cover"])
        self.assertEqual(staged["prepared_kind"], "thumbnail-v1")
        prepared = self.runtime.cache / "staged-artwork" / staged["prepared_file"]
        full_cover = self.runtime.cache / "staged-artwork" / staged["cover_file"]
        with Image.open(prepared) as image:
            self.assertEqual(image.size, (300, 300))
        with Image.open(full_cover) as image:
            self.assertEqual(
                image.size,
                (staged["cover_width"], staged["cover_height"]),
            )

        first_projection = self.services.staged_album_status(staged)
        first_handle = first_projection["cover"]
        self.assertEqual(
            self.services.catalog.image_bytes(first_handle), full_cover.read_bytes()
        )
        self.queue = JobQueue(self.services)
        result = self.queue.enqueue("embed-album", staged, staged=True)

        # Both index paths leave the durable Album work and its exact prepared
        # artwork intact.
        self.services.refresh_index(mode="incremental")
        self.services.refresh_index(mode="full")
        self.assertEqual(
            next(item for item in self.queue.list() if item["id"] == result["id"])[
                "state"
            ],
            "staged",
        )
        self.queue.close()

        # A recreated service has a new signing key. The stored payload never
        # contains the old handle; queue projection signs the persistent cache
        # snapshot for this process.
        restarted = Services(self.runtime)
        with self.assertRaisesRegex(ValueError, "Invalid artwork handle"):
            restarted.catalog.image_bytes(first_handle)
        self.queue = JobQueue(restarted)
        restored = next(
            item for item in self.queue.list() if item["id"] == result["id"]
        )
        self.assertEqual(restored["state"], "staged")
        self.assertNotIn("staged_valid", restored["payload"])
        self.assertEqual(
            self.queue.diagnose_staged_album(restored["id"], restored["revision"]),
            {"preview_error": "", "prepared_error": ""},
        )
        self.assertNotEqual(restored["payload"]["cover"], first_handle)
        self.assertEqual(
            restarted.catalog.image_bytes(restored["payload"]["cover"]),
            full_cover.read_bytes(),
        )

        self.queue.action("start", kind="embed-album")
        for _ in range(100):
            row = next(item for item in self.queue.list() if item["id"] == result["id"])
            if row["state"] in {"done", "failed"}:
                break
            time.sleep(0.05)
        self.assertEqual(row["state"], "done", row["error"])
        self.assertTrue(row["result"]["verified"])
        corrupt_payload = self.payload()
        corrupt_payload["image"] = restarted.catalog.image(self.cover)
        corrupt = restarted.stage_album(corrupt_payload)
        (self.runtime.cache / "staged-artwork" / corrupt["prepared_file"]).write_bytes(
            b"corrupt"
        )
        before = self.files[0].read_bytes()
        with self.assertRaisesRegex(ValueError, "verification"):
            restarted.embed_album(corrupt)
        self.assertEqual(self.files[0].read_bytes(), before)

    def test_album_staging_rejects_comp_before_it_can_enter_the_queue(self):
        album_id = self.row["album_key"]
        self.services.catalog.set_album_category(album_id, "fallback")
        original_cover = self.cover.read_bytes()
        with self.assertRaisesRegex(ValueError, "track-scoped EMBED Comp"):
            self.services.stage_album(
                {
                    "album_id": album_id,
                    "image": self.services.catalog.image(self.cover),
                    "adjustments": {"Brightness": 40},
                }
            )
        self.assertEqual(self.cover.read_bytes(), original_cover)
        with closing(self.db.connect()) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM web_jobs WHERE kind='embed-album'"
                ).fetchone()[0],
                0,
            )

    def test_job_status_and_identity_reads_skip_artwork_and_library_validation(self):
        staged = self.services.stage_album(self.payload())
        self.queue = JobQueue(self.services)
        self.queue.close()
        job_id = self.queue.enqueue("embed-album", staged, staged=True)["id"]
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "UPDATE web_jobs SET progress=%s WHERE id=%s",
                (Jsonb({"completed": 1, "total": 2}), job_id),
            )

        with (
            patch.object(self.services.catalog, "temporary_cache", self.runtime.cache),
            patch.object(Path, "read_bytes", side_effect=AssertionError("artwork read")),
            patch.object(self.services, "album_files", side_effect=AssertionError("Album enumeration")),
            patch.object(self.services, "validate_staged_album", side_effect=AssertionError("deep validation")),
        ):
            for _ in range(2):
                status, = self.queue.list()
                self.assertEqual((status["id"], status["state"]), (job_id, "staged"))
                self.assertEqual(status["progress"], {"completed": 1, "total": 2})
                self.assertTrue(status["payload"]["cover"].startswith("/api/image/p."))
                self.assertEqual(status["payload"]["sha256"], staged["sha256"])
                self.assertNotIn("staged_valid", status["payload"])
            self.assertTrue(self.queue.has_unfinished_jobs())
            self.assertEqual(self.queue.find_live_album_job(staged["album_id"])["id"], job_id)
            self.queue.action("cancel", job_id)
            self.assertFalse(self.queue.has_unfinished_jobs())
            self.assertIsNone(self.queue.find_live_album_job(staged["album_id"]))

    def test_inflight_job_diagnostic_rejects_superseded_committed_revision(self):
        staged = self.services.stage_album(self.payload())
        self.queue = JobQueue(self.services)
        self.queue.close()
        job_id = self.queue.enqueue("embed-album", staged, staged=True)["id"]
        status, = self.queue.list()
        checked, release = threading.Event(), threading.Event()
        diagnose = self.services.staged_album_diagnostic

        def delayed(payload):
            result = diagnose(payload)
            checked.set()
            if not release.wait(10):
                raise AssertionError("diagnostic barrier was not released")
            return result

        with patch.object(self.services, "staged_album_diagnostic", side_effect=delayed):
            with ThreadPoolExecutor(max_workers=1) as executor:
                pending = executor.submit(self.queue.diagnose_staged_album, job_id, status["revision"])
                try:
                    self.assertTrue(checked.wait(10))
                    with closing(self.db.connect()) as db, db:
                        db.raw.execute(
                            "UPDATE web_jobs SET progress=%s WHERE id=%s",
                            (Jsonb({"completed": 1, "total": 2}), job_id),
                        )
                    self.queue.action("cancel", job_id)
                finally:
                    release.set()
                self.assertIsNone(pending.result(timeout=10))

        current, = self.queue.list()
        self.assertNotEqual(current["revision"], status["revision"])
        self.assertEqual(current["state"], "cancelled")
        self.assertEqual(current["progress"], {"completed": 1, "total": 2})
        self.assertIsNone(self.queue.diagnose_staged_album(job_id, status["revision"]))

    def test_album_embedding_rejects_malformed_ids_at_stage_retry_and_execution(self):
        staged = self.services.stage_album(self.payload())
        self.queue = JobQueue(self.services)
        self.queue.close()
        queued = self.queue.enqueue("embed-album", staged, staged=True)
        before = [path.read_bytes() for path in self.files]
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE albums SET musicbrainz_albumid='release-not-a-uuid' "
                "WHERE album_key=?",
                (self.row["album_key"],),
            )

        with self.assertRaisesRegex(ValueError, "valid MusicBrainz Release ID"):
            self.services.stage_album(self.payload())
        with self.assertRaisesRegex(ValueError, "valid MusicBrainz Release ID"):
            self.services.embed_album(
                {"album_id": self.row["album_key"], "image": self.services.catalog.image(self.cover)}
            )
        diagnostic = self.services.staged_album_diagnostic(staged)
        self.assertIn("valid MusicBrainz Release ID", diagnostic["prepared_error"])
        self.queue.action("start", kind="embed-album")
        failed = next(item for item in self.queue.list() if item["id"] == queued["id"])
        self.assertEqual(failed["state"], "failed")
        self.assertIn("valid MusicBrainz Release ID", failed["error"])
        with self.assertRaisesRegex(ValueError, "valid MusicBrainz Release ID"):
            self.queue.action("retry", queued["id"])
        self.assertEqual([path.read_bytes() for path in self.files], before)

    def test_identified_compilation_album_remains_album_embedding_eligible(self):
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE albums SET compilation=1 WHERE album_key=?",
                (self.row["album_key"],),
            )
        staged = self.services.stage_album(self.payload())
        row, files, _ = self.services.validate_staged_album(staged)
        self.assertEqual(row["album_key"], self.row["album_key"])
        self.assertEqual(files, self.files)
        result = self.services.embed_album(staged)
        self.assertTrue(result["verified"])
        self.assertEqual(result["tracks"], len(self.files))

    def test_reclassified_album_job_fails_visibly_without_embedding_comp_tracks(self):
        self.queue = JobQueue(self.services)
        self.queue.close()
        staged = self.services.stage_album(self.payload())
        result = self.queue.enqueue("embed-album", staged, staged=True)
        before = [embedded_track_artwork_bytes(path) for path in self.files]

        # The job survives an index refresh. Then model the refreshed catalog
        # reclassifying this path as COMP and prove the obsolete Album job is
        # visible but cannot be started.
        self.services.refresh_index(mode="full")
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE albums SET musicbrainz_albumid='' WHERE album_key=?",
                (self.row["album_key"],),
            )
            fallback = db.execute(
                "SELECT * FROM albums WHERE path=?", (str(self.cover.parent),)
            ).fetchone()
        self.assertEqual(str(fallback["musicbrainz_albumid"] or ""), "")
        self.services.catalog.set_album_category(self.row["album_key"], "fallback")

        restored = next(
            item for item in self.queue.list() if item["id"] == result["id"]
        )
        self.assertEqual(restored["state"], "staged")
        diagnostic = self.queue.diagnose_staged_album(restored["id"], restored["revision"])
        self.assertRegex(
            diagnostic["prepared_error"],
            "track-scoped COMP",
        )
        self.queue.action("start", kind="embed-album")
        failed = next(
            item for item in self.queue.list() if item["id"] == result["id"]
        )
        self.assertEqual(failed["state"], "failed")
        self.assertIn("track-scoped COMP", failed["error"])
        self.assertEqual(
            [embedded_track_artwork_bytes(path) for path in self.files], before
        )

    def test_unidentified_artist_album_reports_missing_identity_without_comp_routing(self):
        album_id = self.row["album_key"]
        for path in self.files:
            audio = FLAC(path)
            del audio["musicbrainz_albumid"]
            audio.save()
        before = [path.read_bytes() for path in self.files]
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET musicbrainz_albumid='' WHERE album_key=?", (album_id,))
        self.assertEqual(self.services.catalog.album(album_id)["library_group"], "artist")
        for embed in (self.services.stage_album, self.services.embed_album):
            with self.assertRaisesRegex(ValueError, "Release ID in the indexed Album"):
                embed({"album_id": album_id})
        self.assertEqual([path.read_bytes() for path in self.files], before)

    def test_apply_ids_choice_survives_queue_restart_and_retry_without_changing_tags(self):
        album_id = self.row["album_key"]
        selected = str(uuid4())
        advanced = {"link": "https://musicbrainz.org/release/" + selected}
        session = "fixture-session"
        # Automatic matching cannot reconcile this Album's local credits.
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET musicbrainz_albumid='' WHERE album_key=?", (album_id,))
        audio = FLAC(self.files[0])
        audio["albumartist"] = "Different credit"
        audio.save()
        tags = [dict(FLAC(path)) for path in self.files]
        original = [path.read_bytes() for path in self.files]
        with self.assertRaisesRegex(ValueError, "Release ID"):
            self.services.stage_album(dict(self.payload(), album_mbid=selected))
        with patch.object(core, "musicbrainz_search_releases", return_value=[]) as search, \
             patch.object(core, "decorate_musicbrainz_results",
                          side_effect=lambda *a, **kw: [{"id": selected, "score": 100}]):
            ordinary = self.services.musicbrainz(album_id, session=session)
            self.assertNotIn("album_choice_token", ordinary[0])
            result = self.services.musicbrainz(album_id, advanced=advanced, session=session)[0]
            self.assertEqual(search.call_args.kwargs["query"], "reid:" + selected)
        choice = {"id": selected, "token": result["album_choice_token"]}
        payload = dict(self.payload(), album_choice=choice)
        for wrong, key in [(choice, "different-session"), (dict(choice, id=str(uuid4())), session),
                           ({"id": selected}, session)]:
            with self.assertRaisesRegex(ValueError, "Apply IDs"):
                self.services.stage_album(dict(payload, album_choice=wrong), session=key)
        staged = self.services.stage_album(payload, session=session)
        self.assertEqual(staged["album_mbid"], selected)
        self.assertNotIn("album_choice", staged)
        self.assertEqual(original, [path.read_bytes() for path in self.files])
        self.queue = JobQueue(self.services)
        job = self.queue.enqueue("embed-album", staged, staged=True)
        self.queue.close()
        restarted = Services(self.runtime)
        self.queue = JobQueue(restarted)
        # A conflicting automatic ID must not replace this job's explicit one.
        indexed = self.row["musicbrainz_albumid"]
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET musicbrainz_albumid=? WHERE album_key=?", (indexed, album_id))
        restarted.validate_staged_album(staged)
        with self.assertRaisesRegex(ValueError, "Apply IDs"):
            restarted.validate_staged_album(dict(staged, album_mbid=indexed, applied_release=indexed))
        moved = self.files[0].with_name("changed.flac")
        self.files[0].rename(moved)
        self.queue.action("start", kind="embed-album")
        failed = self.wait_for_job(job["id"], lambda item: item["state"] == "failed")
        self.assertIn("Apply IDs", failed["error"])
        with self.assertRaisesRegex(ValueError, "Apply IDs"):
            self.queue.action("retry", job["id"])
        moved.rename(self.files[0])
        self.assertEqual(original, [path.read_bytes() for path in self.files])
        self.queue.action("retry", job["id"])
        done = self.wait_for_job(job["id"], lambda item: item["state"] in {"done", "failed"})
        self.assertEqual(done["state"], "done", done["error"])
        self.assertTrue(done["result"]["verified"])
        self.assertEqual(tags, [dict(FLAC(path)) for path in self.files])
        self.assertEqual(restarted.album_row(album_id)["musicbrainz_albumid"], indexed)

    def test_artist_album_batch_recovers_blank_release_from_verified_local_tracks(self):
        album_id = self.row["album_key"]
        for path in self.files:
            audio = FLAC(path)
            audio["album"] = "Test: Album"
            audio.save()
        audio = FLAC(self.files[1])
        audio["artist"] = ["Test Artist", "Guest Artist"]
        audio.save()
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET musicbrainz_albumid='' WHERE album_key=?", (album_id,))
        album = self.services.catalog.album(album_id)
        self.assertEqual(album["library_group"], "artist")
        self.assertFalse(album["fallback"])
        self.assertEqual(album["album_mbid"], self.row["musicbrainz_albumid"])
        before = [path.read_bytes() for path in self.files]
        staged = self.services.stage_album(self.payload())
        self.assertEqual(staged["album_mbid"], album["album_mbid"])
        self.services.validate_staged_album(staged)
        self.assertEqual(self.services.album_row(album_id)["musicbrainz_albumid"], "")
        self.assertEqual([path.read_bytes() for path in self.files], before)
        audio = FLAC(self.files[1])
        audio["album"] = "Test Album (Live)"
        audio.save()
        self.assertEqual(self.services.catalog.album(album_id)["album_mbid"], "")
        audio["album"] = "Test: Album"
        audio["musicbrainz_albumid"] = str(uuid4())
        audio.save()
        self.assertEqual(self.services.catalog.album(album_id)["album_mbid"], "")
        with self.assertRaisesRegex(ValueError, "no longer has a valid MusicBrainz Release ID"):
            self.services.validate_staged_album(staged)

    def test_artist_batch_skips_complete_albums_and_advances_each_thumbnail_mismatch(self):
        names = ["Green Artist One", "Green Artist Two", "Green Soundtrack", "Curated COMP"]
        names.extend(f"Mismatched Album {number}" for number in range(1, 6))
        folders = []
        releases = []
        for name in names:
            category = {"Green Soundtrack": "Soundtracks", "Curated COMP": "Compilations"}.get(name, "Test Artist")
            folder = self.root / "music" / category / name
            folder.mkdir(parents=True)
            track = folder / "1.flac"
            shutil.copyfile(self.files[0], track)
            tags = FLAC(track)
            tags["album"] = name
            release_id = str(uuid4())
            tags["musicbrainz_albumid"] = release_id
            tags.save()
            shutil.copyfile(self.cover, folder / "cover.jpg")
            folders.append(folder)
            releases.append(release_id)
        self.services.refresh_index(mode="full")
        album_ids = []
        with closing(self.db.connect()) as db, db:
            for index, folder in enumerate(folders):
                album_id = db.execute(
                    "SELECT album_key FROM albums WHERE path=?", (str(folder),),
                ).fetchone()["album_key"]
                album_ids.append(album_id)
                db.execute(
                    "UPDATE albums SET status=?, embedded_validation_status='verified', "
                    "embedded_tracks=?, musicbrainz_albumid=? WHERE album_key=?",
                    ("unprocessed" if index == 2 else "processed", int(index < 3),
                     releases[index] if index < 4 else "", album_id),
                )
        self.assertTrue(self.services.catalog.is_fallback_album(self.services.album_row(album_ids[3])))
        self.queue = JobQueue(self.services)
        artwork = self.services.catalog.image(self.cover)
        with patch.object(self.services, "search_album", return_value={
            "candidates": [{"image": artwork, "acceptable": True}],
        }) as search:
            queued = self.queue.enqueue("scan", {"album_ids": album_ids})
            prior_nonce = None
            for position, album_id in enumerate(album_ids[4:]):
                waiting = self.wait_for_job(
                    queued["id"], lambda job: job["state"] in {"waiting", "done", "failed"}
                    and job["progress"].get("prompt", {}).get("nonce") != prior_nonce,
                )
                self.assertEqual(waiting["state"], "waiting", waiting["error"])
                self.assertEqual(waiting["progress"]["total"], 5)
                self.assertEqual(waiting["progress"]["completed"], position)
                prompt = waiting["progress"]["prompt"]
                self.assertEqual(prompt["context"]["album_id"], album_id)
                prior_nonce = prompt["nonce"]
                self.queue.action("decision", queued["id"], "k", prior_nonce)
            done = self.wait_for_job(queued["id"], lambda job: job["state"] in {"done", "failed"})
            self.assertEqual(done["state"], "done", done["error"])
            self.assertEqual(done["result"]["total"], 5)
            self.assertEqual(done["result"]["missing_releases"], 0)
            self.assertEqual(done["progress"]["completed"], 5)
            self.assertEqual([call.args[0] for call in search.call_args_list], album_ids[4:])
            self.assertEqual([call.kwargs["release_id"] for call in search.call_args_list], releases[4:])

    def test_artist_listing_retains_indexed_embedding_issue_alongside_missing_cover(self):
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE albums SET cover_path='', cover_found=0, embedded_tracks=1, "
                "embedded_validation_status='verified' WHERE album_key=?",
                (self.row["album_key"],),
            )
        listed = next(row for row in self.services.catalog.artists("Test Artist") if row["name"] == "Test Artist")
        self.assertTrue(listed["has_embedding_issues"])
        self.assertTrue(self.services.catalog.artist(listed["id"])["has_embedding_issues"])

    def test_active_album_job_is_not_hidden_by_mixed_job_history(self):
        self.queue = JobQueue(self.services)
        self.queue.close()
        result = self.queue.enqueue(
            "embed-album", self.services.stage_album(self.payload()), staged=True
        )
        with closing(self.db.connect()) as db, db:
            with db.raw.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO web_jobs(id,kind,state,payload) VALUES(%s,'comp','done',%s)",
                    [
                        (
                            f"historical-{number:03d}",
                            Jsonb({"track_keys": [str(number)]}),
                        )
                        for number in range(250)
                    ],
                )
        listed = {item["id"]: item for item in self.queue.list()}
        self.assertIn(result["id"], listed)
        self.assertEqual(listed[result["id"]]["state"], "staged")

    def test_album_queue_gates_order_and_remove_all_safety(self):
        self.queue = JobQueue(self.services)
        self.queue.close()
        second_folder = self.root / "music" / "Test Artist" / "Second Album"
        second_folder.mkdir(parents=True)
        second_track = second_folder / "1.flac"
        sf.write(second_track, np.zeros((4410, 2)), 44100)
        second_audio = FLAC(second_track)
        for key, value in {
            "title": "Second Track",
            "artist": "Test Artist",
            "albumartist": "Test Artist",
            "album": "Second Album",
            "musicbrainz_albumid": "55555555-5555-4555-8555-555555555555",
            "musicbrainz_artistid": "22222222-2222-4222-8222-222222222222",
        }.items():
            second_audio[key] = value
        second_audio.save()
        second_cover = second_folder / "cover.jpg"
        Image.new("RGB", (180, 180), "purple").save(second_cover)
        self.services.refresh_index(mode="full")
        with closing(self.db.connect()) as db:
            second_row = db.execute(
                "SELECT * FROM albums WHERE path=?", (str(second_folder),)
            ).fetchone()

        staged = self.services.stage_album(self.payload())
        second_staged = self.services.stage_album(
            {
                "album_id": second_row["album_key"],
                "image": self.services.catalog.image(second_cover),
            }
        )
        snapshots = [
            self.runtime.cache / "staged-artwork" / item[field]
            for item in (staged, second_staged)
            for field in ("prepared_file", "cover_file")
        ]
        result = self.queue.enqueue("embed-album", staged, staged=True)
        second_result = self.queue.enqueue(
            "embed-album", second_staged, staged=True
        )
        self.queue.action("start", kind="embed-album")

        paused_after = self.queue.action("pause-after", kind="embed-album")
        self.assertTrue(paused_after["pause_after_album"])
        self.assertIsNone(self.queue.claim())
        resumed = self.queue.action("resume-queue", kind="embed-album")
        self.assertFalse(resumed["pause_after_album"])

        paused_all = self.queue.action("pause-all", kind="embed-album")
        self.assertTrue(paused_all["pause_all_albums"])
        self.assertIsNone(self.queue.claim())
        resumed_all = self.queue.action("resume-all", kind="embed-album")
        self.assertFalse(resumed_all["pause_all_albums"])
        claimed = self.queue.claim()
        self.assertEqual(claimed["id"], result["id"])
        with self.assertRaisesRegex(ValueError, "Pause ALL Albums"):
            self.queue.action("clear", kind="embed-album")

        self.queue.action("pause", result["id"])
        self.queue.action("pause", second_result["id"])
        self.queue.action("clear", kind="embed-album")
        self.assertTrue(all(not path.exists() for path in snapshots))
        self.assertFalse(
            any(item["kind"] == "embed-album" for item in self.queue.list())
        )

    def test_authenticated_server_recreation_restores_staged_preview(self):
        self.runtime.close()
        first_app = create_app(
            self.config, self.url, token="restart-test-token", start_worker=True
        )
        with TestClient(first_app) as client:
            denied = client.get("/api/jobs/staged-album-diagnostic", params={"id": "job", "revision": "1"})
            self.assertEqual(denied.status_code, 401, denied.text)
            status = client.get("/api/status").json()
            client.headers["X-SPLINED-CSRF"] = status["csrf"]
            setup = client.post(
                "/api/admin/setup",
                json={
                    "username": "restart-admin",
                    "password": "RestartPassword123",
                    "confirmation": "RestartPassword123",
                    "token": "restart-test-token",
                },
            )
            self.assertEqual(setup.status_code, 200, setup.text)
            album = client.get(
                "/api/album", params={"id": self.row["album_key"]}
            ).json()
            staged = client.post(
                "/api/jobs",
                json={
                    "kind": "embed-album",
                    "payload": {
                        "album_id": self.row["album_key"],
                        "image": album["cover"],
                    },
                },
            )
            self.assertEqual(staged.status_code, 200, staged.text)
            first_jobs = client.get("/api/jobs").json()
            first = next(item for item in first_jobs if item["id"] == staged.json()["id"])
            first_cover = first["payload"]["cover"]
            self.assertNotIn("staged_valid", first["payload"])
            self.assertEqual(client.get(first_cover).status_code, 200)
            diagnostic = client.get("/api/jobs/staged-album-diagnostic", params={
                "id": first["id"], "revision": first["revision"],
            })
            self.assertEqual(diagnostic.status_code, 200, diagnostic.text)
            self.assertEqual(diagnostic.json()["diagnostic"], {"preview_error": "", "prepared_error": ""})
            with patch.object(first_app.state.context.jobs, "list", side_effect=AssertionError("whole queue read")):
                duplicate = client.post("/api/jobs", json={
                    "kind": "embed-album", "payload": {"album_id": self.row["album_key"]},
                })
                context = first_app.state.context
                config = client.get("/api/settings").json()["config"]
                config["database"]["url"] = self.url + "&application_name=splined_fixture_target"
                with patch.object(context, "explicit_url", ""), patch(
                    "webgui.server.Database", side_effect=AssertionError("database opened before queue guard")
                ):
                    blocked = client.post("/api/settings", json={"config": config})
            self.assertEqual(duplicate.status_code, 200, duplicate.text)
            self.assertEqual(duplicate.json(), {"id": first["id"], "already_queued": True})
            self.assertEqual(blocked.status_code, 400, blocked.text)
            self.assertIn("Finish or remove queued work", blocked.json()["error"])
            # A page refresh reads the same staged identity and current handle.
            refreshed = client.get("/api/jobs").json()
            self.assertEqual(
                next(item for item in refreshed if item["id"] == first["id"])[
                    "payload"
                ]["cover"],
                first_cover,
            )

        second_app = create_app(
            self.config, self.url, token="restart-test-token", start_worker=True
        )
        with TestClient(second_app) as client:
            status = client.get("/api/status").json()
            self.assertFalse(status["admin_setup_required"])
            client.headers["X-SPLINED-CSRF"] = status["csrf"]
            login = client.post(
                "/api/login",
                json={
                    "username": "restart-admin",
                    "password": "RestartPassword123",
                },
            )
            self.assertEqual(login.status_code, 200, login.text)
            restored_jobs = client.get("/api/jobs").json()
            restored = next(item for item in restored_jobs if item["id"] == first["id"])
            restored_cover = restored["payload"]["cover"]
            self.assertNotIn("staged_valid", restored["payload"])
            diagnostic = client.get("/api/jobs/staged-album-diagnostic", params={
                "id": restored["id"], "revision": restored["revision"],
            })
            self.assertEqual(diagnostic.status_code, 200, diagnostic.text)
            self.assertEqual(diagnostic.json()["diagnostic"], {"preview_error": "", "prepared_error": ""})
            # The WebGUI access token now supplies one restart-stable signing
            # key. An already-open browser and a durable staged job therefore
            # retain the same authorized path handle across server recreation.
            self.assertEqual(restored_cover, first_cover)
            self.assertEqual(client.get(restored_cover).status_code, 200)
            self.assertEqual(client.get(first_cover).status_code, 200)

        self.runtime = Runtime(self.config, self.db)
        self.services = Services(self.runtime)

    def test_comp_queue_deduplicates_only_the_same_track_and_artist_scope(self):
        queue = JobQueue(self.services)
        queue.close()
        full = queue.enqueue("comp", {
            "album_id": "comp-1", "track_keys": ["artist-track", "other-track"],
        })
        scoped = queue.enqueue("comp", {
            "artist_id": "artist-1", "album_id": "comp-1", "track_keys": ["artist-track"],
        })
        repeated = queue.enqueue("comp", {
            "artist_id": "artist-1", "album_id": "comp-1", "track_keys": ["artist-track"],
        })

        self.assertNotEqual(full["id"], scoped["id"])
        self.assertEqual(repeated["id"], scoped["id"])
        self.assertTrue(repeated["already_queued"])

    def test_artist_comp_batch_queues_every_album_in_one_commit(self):
        queue = JobQueue(self.services)
        queue.close()
        payloads = [
            {
                "artist_id": "artist-batch",
                "album_id": "comp-batch-1",
                "track_keys": ["track-1"],
            },
            {
                "artist_id": "artist-batch",
                "album_id": "comp-batch-2",
                "track_keys": ["track-2", "track-3"],
            },
        ]

        result = queue.enqueue_comp_batch(payloads)

        self.assertEqual(result["id"], result["ids"][0])
        self.assertEqual(len(result["ids"]), 2)
        self.assertTrue(all(not job["already_queued"] for job in result["jobs"]))
        with closing(self.db.connect()) as db:
            rows = db.raw.execute(
                "SELECT id,payload FROM web_jobs WHERE id=ANY(%s)",
                (result["ids"],),
            ).fetchall()
        queued = {row["id"]: row["payload"] for row in rows}
        self.assertEqual(set(queued), set(result["ids"]))
        self.assertEqual(
            [queued[job_id]["album_id"] for job_id in result["ids"]],
            ["comp-batch-1", "comp-batch-2"],
        )
        self.assertEqual(
            len({
                queued[job_id]["comp_report_policy_revision"]
                for job_id in result["ids"]
            }),
            1,
        )
        self.assertTrue(all(
            queued[job_id]["comp_report_policy"]["batch"]["pin_policy_revision"]
            for job_id in result["ids"]
        ))

        repeated = queue.enqueue_comp_batch(payloads)
        self.assertEqual(repeated["ids"], result["ids"])
        self.assertTrue(all(job["already_queued"] for job in repeated["jobs"]))

    def test_scan_queue_resumes_the_active_interactive_review(self):
        queue = JobQueue(self.services)
        queue.close()
        first = queue.enqueue(
            "scan",
            {"artist_id": "artist-1", "album_ids": ["album-1", "album-2"]},
        )
        repeated = queue.enqueue(
            "scan",
            {"artist_id": "artist-1", "album_ids": ["album-1"]},
        )
        other_artist = queue.enqueue(
            "scan",
            {"artist_id": "artist-2", "album_ids": ["album-3"]},
        )

        self.assertEqual(repeated["id"], first["id"])
        self.assertEqual(other_artist["id"], first["id"])
        self.assertTrue(repeated["already_queued"])
        with closing(self.db.connect()) as db:
            active = db.execute(
                "SELECT count(*) FROM web_jobs WHERE kind='scan' "
                "AND state IN ('waiting','running','queued')"
            ).fetchone()[0]
        self.assertEqual(active, 1)

    def test_a_second_decision_cannot_replace_an_accepted_prompt(self):
        self.queue = JobQueue(self.services)
        self.queue.close()
        job = self.queue.enqueue("scan", {"artist_id": "artist-1", "album_ids": ["album-1"]})
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE web_jobs SET state='waiting', progress=?::jsonb WHERE id=?",
                ('{"prompt":{"nonce":"current-prompt"}}', job["id"]),
            )
        self.queue.action("decision", job["id"], "__batch_return__", "current-prompt")
        with self.assertRaisesRegex(ValueError, "This decision is no longer current"):
            self.queue.action("decision", job["id"], "k", "current-prompt")
        recorded = next(row for row in self.queue.list() if row["id"] == job["id"])
        self.assertEqual(recorded["decision"], {"nonce": "current-prompt", "value": "__batch_return__"})

    def test_queue_start_leaves_paused_work_paused_and_retry_clears_stale_review(self):
        self.queue = JobQueue(self.services)
        self.queue.close()
        queue = self.queue
        self.queue = None
        staged_payload = self.services.stage_album(self.payload())
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "INSERT INTO web_jobs(id,kind,state,payload,progress,decision,error) VALUES"
                "('staged-work','embed-album','staged',%s,'{}',NULL,''),"
                "('paused-work','embed-album','paused',%s,"
                "'{\"prompt\":{\"nonce\":\"stale\"}}',"
                "'{\"nonce\":\"stale\",\"value\":\"1\"}','old failure')",
                (Jsonb(staged_payload), Jsonb(staged_payload)),
            )
        queue.action("start")
        with closing(self.db.connect()) as db:
            staged = db.execute("SELECT state FROM web_jobs WHERE id='staged-work'").fetchone()
            paused = db.execute("SELECT state FROM web_jobs WHERE id='paused-work'").fetchone()
        self.assertEqual(staged["state"], "queued")
        self.assertEqual(paused["state"], "paused")

        queue.action("retry", "paused-work")
        with closing(self.db.connect()) as db:
            retried = db.execute(
                "SELECT state,progress,decision,error FROM web_jobs WHERE id='paused-work'"
            ).fetchone()
        self.assertEqual(retried["state"], "queued")
        self.assertNotIn("prompt", retried["progress"])
        self.assertIsNone(retried["decision"])
        self.assertEqual(retried["error"], "")

    def test_browser_auth_csrf_real_settings_and_bypass(self):
        self.runtime.close()  # API owns its runtime for this test.
        app = create_app(self.config, self.url, token="test-access", start_worker=False)
        with TestClient(app) as client:
            status = client.get("/api/status").json()
            self.assertFalse(status["authenticated"])
            self.assertTrue(status["admin_setup_required"])
            self.assertEqual(client.get("/api/artists").status_code, 401)
            self.assertEqual(
                client.post(
                    "/api/admin/setup",
                    json={
                        "username": "administrator",
                        "password": "StrongPassword123",
                        "confirmation": "StrongPassword123",
                        "token": "test-access",
                    },
                ).status_code,
                403,
            )
            client.headers["X-SPLINED-CSRF"] = status["csrf"]
            self.assertEqual(
                client.post(
                    "/api/admin/setup",
                    json={
                        "username": "administrator",
                        "password": "StrongPassword123",
                        "confirmation": "StrongPassword123",
                        "token": "wrong-token",
                    },
                ).status_code,
                403,
            )
            self.assertEqual(
                client.post(
                    "/api/admin/setup",
                    json={
                        "username": "administrator",
                        "password": "StrongPassword123",
                        "confirmation": "StrongPassword123",
                        "token": "test-access",
                    },
                ).status_code,
                200,
            )
            self.assertFalse(client.get("/api/status").json()["admin_setup_required"])
            artists = client.get("/api/artists").json()
            self.assertEqual(artists[0]["name"], "Test Artist")
            inventory = client.get("/api/artists", params={"q": "no match", "include_total": True})
            self.assertEqual(inventory.json(), {"artists": [], "artist_total": len(artists)})
            self.assertEqual(
                artists[0]["portrait"],
                "/api/artist/thumbnail?id=" + quote(artists[0]["id"], safe=""),
            )
            thumbnails = client.get("/api/artists/thumbnails").json()
            portrait = next(
                item["portrait"]
                for item in thumbnails
                if item["id"] == artists[0]["id"]
            )
            self.assertEqual(client.get(portrait).status_code, 200)
            settings = client.get("/api/settings").json()
            settings["config"]["mode"] = "read"
            settings["config"]["webgui_ui"] = {
                "enhancement": {
                    "banner_styles": {
                        "compiled": {
                            "name": "COMPILED",
                            "background": "#3478FF",
                            "frame": "#D9AD43",
                            "letters": "#D9AD43",
                        }
                    }
                }
            }
            self.assertEqual(
                client.post("/api/settings", json=settings).status_code, 200
            )
            stored = tomllib.loads(self.config.read_text())
            self.assertEqual(stored["mode"], "read")
            self.assertEqual(
                stored["webgui_ui"]["enhancement"]["banner_styles"]["compiled"][
                    "background"
                ],
                "#3478FF",
            )
            self.assertEqual(
                client.post("/api/artwork/cover", json=self.payload()).status_code, 403
            )
            self.assertEqual(
                client.post(
                    "/api/bypass",
                    json={"album_id": self.row["album_key"]},
                    headers={
                        "X-SPLINED-Action": "action-bypass",
                        "X-SPLINED-Trace": "trace-bypass",
                    },
                ).status_code,
                200,
            )
            self.assertEqual(
                client.get("/api/album", params={"id": self.row["album_key"]}).json()[
                    "status"
                ],
                "bypassed",
            )
            diagnostics = client.get("/api/diagnostics")
            self.assertEqual(diagnostics.status_code, 200)
            self.assertTrue(
                any(event["action"] == "bypass" for event in diagnostics.json())
            )
            bypass_http = [
                event
                for event in diagnostics.json()
                if event["subject"] == "POST /api/bypass"
                and event["trace_id"] == "trace-bypass"
            ]
            self.assertEqual(
                [event["action"] for event in bypass_http],
                ["api-request", "api-response"],
            )
            self.assertEqual(
                [event["request_status"] for event in bypass_http],
                ["started", "completed"],
            )
            self.assertTrue(
                all(event["action_id"] == "action-bypass" for event in bypass_http)
            )
            storage = client.get("/api/storage")
            self.assertEqual(storage.status_code, 200)
            self.assertTrue(storage.json()["database"].startswith("PostgreSQL · "))
            self.assertGreater(storage.json()["database_bytes"], 0)
            self.assertEqual(storage.json()["configuration"], str(self.config.resolve()))
            self.assertEqual(
                client.post(
                    "/api/bypass", headers={"Origin": "https://example.org"}, json={}
                ).status_code,
                403,
            )
            recovery = {
                "username": "administrator",
                "password": "ReplacementPassword456",
                "confirmation": "ReplacementPassword456",
                "token": "wrong-token",
            }
            self.assertEqual(
                client.post("/api/admin/recover", json=recovery).status_code, 403
            )
            recovery["token"] = "test-access"
            self.assertEqual(
                client.post("/api/admin/recover", json=recovery).status_code, 200
            )
            self.assertEqual(client.get("/api/artists").status_code, 401)
            status = client.get("/api/status").json()
            client.headers["X-SPLINED-CSRF"] = status["csrf"]
            self.assertEqual(
                client.post(
                    "/api/login",
                    json={
                        "username": "administrator",
                        "password": "StrongPassword123",
                    },
                ).status_code,
                403,
            )

            self.assertEqual(
                client.post(
                    "/api/login",
                    json={
                        "username": "administrator",
                        "password": "ReplacementPassword456",
                    },
                ).status_code,
                200,
            )
            diagnostics = client.get("/api/diagnostics").json()
            self.assertTrue(
                any(event["action"] == "reset-admin-password" for event in diagnostics)
            )
            self.assertEqual(client.post("/api/logout").status_code, 200)
            self.assertEqual(client.get("/api/artists").status_code, 401)
        self.runtime = Runtime(self.config, self.db)

    def test_browser_authentication_survives_server_restart(self):
        self.runtime.close()
        first_app = create_app(
            self.config, self.url, token="restart-test-token", start_worker=False
        )
        with TestClient(first_app) as first:
            status = first.get("/api/status").json()
            first.headers["X-SPLINED-CSRF"] = status["csrf"]
            response = first.post(
                "/api/admin/setup",
                json={
                    "username": "restart-admin",
                    "password": "RestartPassword123",
                    "confirmation": "RestartPassword123",
                    "token": "restart-test-token",
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            session_cookie = first.cookies.get("splined_session")
            self.assertTrue(session_cookie)
            self.assertTrue(first.get("/api/status").json()["authenticated"])
            image_handle = first_app.state.context.services.catalog.image(self.cover)

        restarted_app = create_app(
            self.config, self.url, token="restart-test-token", start_worker=False
        )
        with TestClient(restarted_app) as restarted:
            restarted.cookies.set("splined_session", session_cookie)
            status = restarted.get("/api/status")
            self.assertEqual(status.status_code, 200, status.text)
            self.assertTrue(status.json()["authenticated"])
            self.assertEqual(status.json()["username"], "restart-admin")
            migration = status.json()["database_migration"]
            self.assertEqual(migration["current"], migration["target"])
            self.assertTrue(migration["automatic"])
            self.assertEqual(restarted.get("/api/artists").status_code, 200)
            self.assertEqual(
                restarted_app.state.context.services.catalog.image_source(
                    image_handle
                ).read_bytes(),
                self.cover.read_bytes(),
            )
        self.runtime = Runtime(self.config, self.db)

    def test_v3_migration_prunes_legacy_diagnostics_and_reports_catalog_drift(self):
        with closing(self.db.connect()) as db, db:
            db.raw.execute("DELETE FROM web_schema_versions WHERE version=23")
            db.raw.execute(
                "INSERT INTO web_audit_sessions("
                "session_id,application_version,application_revision) "
                "VALUES('legacy-v2','2.0.36','legacy')"
            )
            db.raw.execute(
                "INSERT INTO web_audit("
                "action,subject,session_id,application_version,application_revision) "
                "VALUES('api-error','legacy thumbnail','legacy-v2','2.0.36','legacy')"
            )
            db.raw.execute(
                "UPDATE albums SET splined_version='2.0.36' WHERE album_key=%s",
                (self.row["album_key"],),
            )
            db.raw.execute(
                "UPDATE artists SET splined_version='2.0.36' WHERE artist_key=%s",
                (self.row["artist_key"],),
            )
            db.raw.execute(
                "UPDATE tracks SET splined_version='2.0.36' WHERE album_key=%s",
                (self.row["album_key"],),
            )

        migration = self.db.migrate()
        self.assertEqual(migration["applied"], [23])
        self.assertEqual(migration["cleanup"]["pre_v3_audit"], 1)
        status = self.db.upgrade_status(core.VERSION)
        self.assertEqual(status["catalog_older_major_records"], 4)
        self.assertEqual(
            status["catalog_older_major_by_table"],
            {"artists": 1, "albums": 1, "tracks": 2},
        )
        self.assertEqual(status["audit_older_major_records"], 0)
        self.assertTrue(status["recommendations"])
        with closing(self.db.connect()) as db:
            self.assertEqual(
                db.raw.execute(
                    "SELECT count(*) AS n FROM web_audit "
                    "WHERE application_version='2.0.36'"
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                db.raw.execute(
                    "SELECT splined_version FROM albums WHERE album_key=%s",
                    (self.row["album_key"],),
                ).fetchone()["splined_version"],
                "2.0.36",
            )

    def test_library_changes_get_is_cached_and_probe_is_explicit(self):
        self.runtime.close()  # The API owns its runtime for this test.
        app = create_app(self.config, self.url, token="test-access", start_worker=False)
        app.state.context.jobs = JobQueue(app.state.context.services)
        app.state.context.jobs.close()
        with TestClient(app) as client:
            status = client.get("/api/status").json()
            client.headers["X-SPLINED-CSRF"] = status["csrf"]
            setup = client.post(
                "/api/admin/setup",
                json={
                    "username": "manifest-admin",
                    "password": "StrongPassword123",
                    "confirmation": "StrongPassword123",
                    "token": "test-access",
                },
            )
            self.assertEqual(setup.status_code, 200, setup.text)

            added = self.root / "music" / "Unprobed Artist" / "Unprobed Album"
            added.mkdir(parents=True)
            shutil.copy2(self.files[0], added / "01.flac")

            cached = client.get("/api/library/changes")
            self.assertEqual(cached.status_code, 200, cached.text)
            self.assertEqual(cached.json()["count"], 0)
            self.assertFalse(cached.json()["checking"])
            with closing(self.db.connect()) as db:
                self.assertEqual(
                    db.execute(
                        "SELECT count(*) FROM web_jobs WHERE kind='index-probe'"
                    ).fetchone()[0],
                    0,
                )

            requested = client.post("/api/library/check-changes", json={})
            self.assertEqual(requested.status_code, 200, requested.text)
            self.assertEqual(requested.json()["state"], "queued")
            checking = client.get("/api/library/changes").json()
            self.assertTrue(checking["checking"])
            self.assertEqual(checking["probe_job_id"], requested.json()["id"])

            refresh = client.post(
                "/api/jobs",
                json={"kind": "index", "payload": {"mode": "incremental"}},
            )
            self.assertEqual(refresh.status_code, 200, refresh.text)
            self.assertNotEqual(refresh.json()["id"], requested.json()["id"])
            self.assertFalse(refresh.json().get("already_queued", False))
            with closing(self.db.connect()) as db, db:
                db.execute("UPDATE web_jobs SET state='failed' WHERE id=?", (requested.json()["id"],))
            failed = client.get("/api/library/changes").json()
            self.assertFalse(failed["checking"])
            self.assertTrue(failed["probe_incomplete"])
        self.runtime = Runtime(self.config, self.db)

    def test_audit_recovers_sanitized_local_fallback_in_order(self):
        with patch.object(
            self.runtime.database,
            "connect",
            side_effect=OSError("postgres unavailable password=database-secret"),
        ):
            fallback_sequence = self.services.audit(
                "deliberate-test-failure",
                "audit recovery",
                {
                    "password": "payload-secret",
                    "album_id": "album-1",
                    "provider_error": (
                        "failed at https://recovery-user:recovery-pass@example.invalid/api"
                        "?api%5Fkey=recovery-query-secret&id=42"
                    ),
                },
                severity="error",
                action_id="action-recovery",
                trace_id="trace-recovery",
                request_status="failed",
            )

        self.assertLess(fallback_sequence, 0)
        self.assertTrue(self.services._audit_fallback_path.is_file())
        current_sequence = self.services.audit(
            "recovery-check",
            "audit recovery",
            action_id="action-recovery",
            trace_id="trace-recovery",
            request_status="completed",
        )
        self.assertGreater(current_sequence, 0)
        self.assertFalse(self.services._audit_fallback_path.exists())

        with closing(self.db.connect()) as db:
            rows = db.execute(
                "SELECT id,action,details,recovered_from_fallback,session_id,"
                "application_version,application_revision FROM web_audit "
                "WHERE action_id=? ORDER BY id",
                ("action-recovery",),
            ).fetchall()
        self.assertEqual(
            [row["action"] for row in rows],
            ["deliberate-test-failure", "recovery-check"],
        )
        self.assertTrue(rows[0]["recovered_from_fallback"])
        self.assertFalse(rows[1]["recovered_from_fallback"])
        self.assertLess(rows[0]["id"], rows[1]["id"])
        self.assertEqual(rows[0]["details"]["password"], "[REDACTED]")
        self.assertNotIn("payload-secret", repr(rows))
        self.assertNotIn("recovery-user", repr(rows))
        self.assertNotIn("recovery-pass", repr(rows))
        self.assertNotIn("recovery-query-secret", repr(rows))
        self.assertIn("id=42", repr(rows))
        self.assertTrue(all(row["session_id"] for row in rows))
        self.assertTrue(all(row["application_version"] for row in rows))
        self.assertTrue(all(row["application_revision"] for row in rows))

    def test_failed_browser_action_exports_complete_correlated_audit(self):
        """A downloaded audit can reconstruct one deliberately failed action."""
        self.runtime.close()  # API owns its runtime for this test.
        app = create_app(self.config, self.url, token="test-access", start_worker=False)
        with TestClient(app) as client:
            status = client.get("/api/status").json()
            client.headers["X-SPLINED-CSRF"] = status["csrf"]
            setup = client.post(
                "/api/admin/setup",
                json={
                    "username": "administrator",
                    "password": "StrongPassword123",
                    "confirmation": "StrongPassword123",
                    "token": "test-access",
                },
            )
            self.assertEqual(setup.status_code, 200, setup.text)

            action_id = "action-deliberate-audit-failure"
            trace_id = "trace-deliberate-audit-failure"
            job_id = "job-deliberate-audit-failure"
            audit_headers = {
                "X-SPLINED-Action": action_id,
                "X-SPLINED-Trace": trace_id,
            }
            button = client.post(
                "/api/audit/events",
                headers=audit_headers,
                json={
                    "action": "button-click",
                    "subject": "bypassButton",
                    "action_id": action_id,
                    "trace_id": trace_id,
                    "job_id": job_id,
                    "request_status": "requested",
                    "details": {
                        "label": "Bypass",
                        "password": "synthetic-audit-secret",
                        "provider_error": (
                            "first https://export-user:export-pass@example.invalid:8443/api"
                            "?to%6Ben=export-query-secret&id=42 then "
                            "postgresql://db-user:db-pass@db.invalid/catalog"
                            "?credential=export-credential-secret"
                        ),
                    },
                },
            )
            self.assertEqual(button.status_code, 200, button.text)

            failed = client.post(
                "/api/bypass",
                headers=audit_headers,
                json={"album_id": "missing-deliberate-audit-album"},
            )
            self.assertEqual(failed.status_code, 404, failed.text)
            failure_message = failed.json()["error"]
            for action, subject in (
                ("api-client-error", "/api/bypass"),
                ("browser-action-failed", "bypassButton"),
            ):
                browser_failure = client.post(
                    "/api/audit/events",
                    headers=audit_headers,
                    json={
                        "action": action,
                        "subject": subject,
                        "severity": "error",
                        "action_id": action_id,
                        "trace_id": trace_id,
                        "request_status": "failed",
                        "error": failure_message,
                    },
                )
                self.assertEqual(browser_failure.status_code, 200, browser_failure.text)

            exported = client.get(
                "/api/audit/export", params={"correlation": action_id}
            )
            self.assertEqual(exported.status_code, 200, exported.text)
            self.assertEqual(
                exported.headers["content-disposition"],
                'attachment; filename="audit.json"',
            )
            document = exported.json()
            events = document["events"]
            self.assertEqual(
                [event["action"] for event in events],
                [
                    "button-click",
                    "api-request",
                    "api-error",
                    "api-response",
                    "api-client-error",
                    "browser-action-failed",
                ],
            )
            self.assertEqual(
                [event["sequence"] for event in events],
                sorted(event["sequence"] for event in events),
            )
            self.assertTrue(
                all(event["action_id"] == action_id for event in events)
            )
            self.assertTrue(
                all(event["trace_id"] == trace_id for event in events)
            )
            self.assertEqual(events[0]["job_id"], job_id)
            self.assertTrue(
                all(event["session_id"] for event in events)
            )
            self.assertTrue(
                all(event["application_version"] == core.VERSION for event in events)
            )
            self.assertTrue(
                all(event["application_revision"] for event in events)
            )
            self.assertEqual(
                events[0]["details"]["password"], "[REDACTED]"
            )
            self.assertNotIn("synthetic-audit-secret", exported.text)
            for secret in (
                "export-user",
                "export-pass",
                "export-query-secret",
                "db-user",
                "db-pass",
                "export-credential-secret",
            ):
                self.assertNotIn(secret, exported.text)
            self.assertIn("https://example.invalid:8443/api", exported.text)
            self.assertIn("id=42", exported.text)
            self.assertFalse(document["export"]["selected_records_truncated"])
            self.assertTrue(document["export"]["complete_for_retained_window"])

            artifact = os.environ.get("SPLINED_TEST_AUDIT_EXPORT", "").strip()
            if artifact:
                target = Path(artifact).resolve()
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(
                    json.dumps(document, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
        self.runtime = Runtime(self.config, self.db)

    def test_credentials_mask_secrets_and_retain_blank_values(self):
        credentials = Credentials(self.runtime)
        credentials.save(
            "navidrome",
            {
                "server_url": "http://127.0.0.1:4533",
                "auth_method": "api_key",
                "api_key": "fixture-secret",
            },
        )
        credentials.save("navidrome", {"api_key": ""})
        self.assertNotIn("fixture-secret", str(credentials.describe("navidrome")))
        self.assertEqual(credentials.read("navidrome")["api_key"], "fixture-secret")
        with self.assertRaises(ValueError):
            credentials.save("navidrome", {"../bad": "secret"})

    def test_restart_discards_comp_jobs_but_pauses_durable_and_queued_scan_work(self):
        prepared_id = "a" * 32
        prepared_dir = self.services._prepared_comp_directory()
        prepared_image = prepared_dir / (prepared_id + ".jpg")
        prepared_manifest = prepared_dir / (prepared_id + ".json")
        prepared_image.write_bytes(b"prepared")
        prepared_manifest.write_text("{}", encoding="utf-8")
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "INSERT INTO web_jobs(id,kind,state,payload,progress) "
                "VALUES('interrupted','comp','waiting','{}',%s)",
                (Jsonb({"prepared_comp": {"prepared_id": prepared_id}}),),
            )
            db.execute(
                "INSERT INTO web_jobs(id,kind,state,payload) VALUES('completed-comp','comp','done','{}')"
            )
            db.execute(
                "INSERT INTO web_jobs(id,kind,state,payload) VALUES('durable','embed-album','waiting','{}')"
            )
            db.execute(
                "INSERT INTO web_jobs(id,kind,state,payload) "
                "VALUES('queued-scan','scan','queued','{\"artist_id\":\"artist-1\",\"album_ids\":[\"album-1\"]}')"
            )
        self.queue = JobQueue(self.services)
        rows = {item["id"]: item for item in self.queue.list()}
        self.assertNotIn("interrupted", rows)
        self.assertNotIn("completed-comp", rows)
        self.assertEqual(rows["durable"]["state"], "paused")
        self.assertEqual(rows["durable"]["error"], "Interrupted by server restart")
        self.assertEqual(rows["queued-scan"]["state"], "paused")
        self.assertEqual(rows["queued-scan"]["error"], "Interrupted by server restart")
        with patch.object(self.services, "run_scan", return_value={"resumed": True}):
            self.queue.action("retry", "queued-scan")
            resumed = self.wait_for_job("queued-scan", lambda item: item["state"] == "done")
        with closing(self.db.connect()) as db:
            worker_events = list(db.execute(
                "SELECT job_id,state_to,details FROM web_audit "
                "WHERE job_id IN ('durable','queued-scan') AND stage='worker' ORDER BY id"
            ))
        self.assertEqual(resumed["error"], "")
        self.assertEqual([(event["job_id"], event["state_to"]) for event in worker_events], [
            ("queued-scan", "running"), ("queued-scan", "done"),
        ])
        self.assertEqual(worker_events[-1]["details"]["result"], resumed["result"])
        self.assertFalse(prepared_image.exists())
        self.assertFalse(prepared_manifest.exists())
        with self.assertRaises(ValueError):
            self.queue.action("decision", "interrupted", "1", "stale")

    def test_album_queue_bulk_actions_never_change_hidden_comp_work(self):
        self.queue = JobQueue(self.services)
        self.queue.close()
        staged = self.services.stage_album(self.payload())
        album = self.queue.enqueue("embed-album", staged, staged=True)
        comp = self.queue.enqueue("comp", {"track_keys": ["track"]}, staged=True)

        self.queue.action("start", kind="embed-album")
        states = {item["id"]: item["state"] for item in self.queue.list()}
        self.assertEqual(states[album["id"]], "queued")
        self.assertEqual(states[comp["id"]], "staged")

        self.queue.action("clear", kind="embed-album")
        remaining = {item["id"]: item for item in self.queue.list()}
        self.assertNotIn(album["id"], remaining)
        self.assertEqual(remaining[comp["id"]]["state"], "staged")

    def test_comp_decision_writes_one_track_and_records_postgres_completion(self):
        import shutil

        self.stub_comp_remote_cover()
        suggestion = self.title_suggestion_resolution()
        exact = replace(
            suggestion.candidates[0],
            score=100,
            match_basis="exact-recording",
        )
        validated = replace(
            suggestion,
            candidates=(exact,),
            identity_status="valid",
            identity_message="Recording and Artist IDs verified",
            recording_status="valid",
            used_fuzzy_search=False,
        )

        self.services.hydrate_tracks(self.row["album_key"])
        folder = self.root / "music" / "Compilations" / "Various"
        folder.mkdir(parents=True)
        target = folder / "comp.flac"
        shutil.copyfile(self.files[0], target)
        audio = FLAC(target)
        del audio["musicbrainz_albumid"]
        audio["album"] = "Various"
        audio.save()
        original_cover = self.cover.read_bytes()
        self.services.refresh_index()
        with closing(self.db.connect()) as db:
            row = db.execute(
                "SELECT * FROM albums WHERE path=?", (str(folder),)
            ).fetchone()
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM tracks WHERE album_key=?",
                    (row["album_key"],),
                ).fetchone()[0],
                1,
            )
        with patch.object(self.services, "hydrate_tracks", wraps=self.services.hydrate_tracks) as hydrate:
            report = self.services.comp_report(row["artist_key"])
            self.assertFalse(hydrate.called)
        self.assertEqual([group["id"] for group in report], [row["album_key"]])
        tracks = self.services.hydrate_tracks(row["album_key"])
        self.queue = JobQueue(self.services)
        with (
            patch.object(
                core,
                "compilation_credential_options",
                return_value=compilation.MusicBrainzOptions(1, 0.0, 1.0),
            ),
            patch.object(
                core,
                "compilation_resolve_interactive_identity",
                return_value=validated,
            ) as online,
        ):
            job = self.queue.enqueue(
                "comp",
                {
                    "album_id": row["album_key"],
                    "track_keys": [tracks[0]["track_key"]],
                },
            )
            item = self.wait_for_job(
                job["id"], lambda value: value["state"] == "waiting"
            )
            self.assertEqual(item["state"], "waiting", item.get("error"))
            prompt = item["progress"]["prompt"]
            self.assertEqual(prompt["context"]["album_id"], row["album_key"])
            self.assertEqual(prompt["context"]["kind"], "musicbrainz-results")
            self.assertTrue(prompt["context"]["local_first"])
            existing = item["progress"]["current"]["musicbrainz_existing"]["items"]
            self.assertEqual([(choice["title"], choice["kind"]) for choice in existing],
                             [("Test Album", "artist-album-cover")])
            online.assert_not_called()
            prompt = self.online_comp_prompt(job["id"], prompt)
            online.assert_called_once()
            self.queue.action("decision", job["id"], "1", prompt["nonce"])
            item = self.wait_for_job(
                job["id"],
                lambda value: value["state"] == "waiting"
                and value["progress"]["prompt"]["context"].get("kind")
                != "musicbrainz-results",
            )
            self.assertTrue(item["progress"]["current"]["candidates"]["items"])
            prompt = item["progress"]["prompt"]
            self.queue.action("decision", job["id"], "1", prompt["nonce"])
            item = self.wait_for_job(
                job["id"], lambda value: value["state"] in {"done", "failed"}
            )
        self.assertEqual(item["state"], "done", item.get("error"))
        self.assertEqual(item["result"]["installed"], 1, item["result"])
        with Image.open(BytesIO(embedded_track_artwork_bytes(target))) as image:
            self.assertEqual(image.size, (300, 300))
        self.assertEqual(
            self.services.catalog.comp_track_status(
                row["album_key"], tracks[0]["track_key"]
            )["status"],
            "green",
        )
        with closing(self.db.connect()) as db:
            recorded = db.execute(
                "SELECT recording_mbid,artist_mbid,artwork_sha256,outcome "
                "FROM compilation_track_artwork WHERE track_path=?",
                (str(target),),
            ).fetchone()
        self.assertIsNotNone(recorded)
        self.assertEqual(recorded["outcome"], "embedded-replaced")
        self.assertEqual(
            recorded["artwork_sha256"],
            hashlib.sha256(embedded_track_artwork_bytes(target)).hexdigest(),
        )
        self.assertEqual(self.cover.read_bytes(), original_cover)
        self.assertNotIn("musicbrainz_albumid", FLAC(target))
        # The terminal job row is committed immediately before its structured
        # Audit transition is written on a separate connection.  Wait for the
        # correlated diagnostic event instead of racing that deliberate
        # boundary on fast CI runners.
        deadline = time.monotonic() + 5.0
        transitions = []
        while time.monotonic() < deadline:
            with closing(self.db.connect()) as db:
                transitions = db.execute(
                    "SELECT id,state_from,state_to,request_status FROM web_audit "
                    "WHERE job_id=? AND action='job-transition' ORDER BY id",
                    (job["id"],),
                ).fetchall()
            if transitions and transitions[-1]["state_to"] == "done":
                break
            time.sleep(0.05)
        states = [event["state_to"] for event in transitions]
        self.assertEqual(states[:2], ["queued", "running"])
        self.assertGreaterEqual(states.count("waiting"), 2)
        self.assertGreaterEqual(states.count("running"), 3)
        self.assertEqual(states[-1], "done")
        self.assertEqual(
            [event["id"] for event in transitions],
            sorted(event["id"] for event in transitions),
        )

    def test_title_suggested_comp_write_without_apply_ids_stays_blue(self):
        row, track, target = self.make_comp_track(
            "Title Suggested Compilation", recording_id=False
        )
        self.queue = JobQueue(self.services)
        resolution = self.title_suggestion_resolution()
        with (
            patch.object(
                core,
                "compilation_credential_options",
                return_value=compilation.MusicBrainzOptions(1, 0.0, 1.0),
            ),
            patch.object(
                core,
                "compilation_resolve_interactive_identity",
                return_value=resolution,
            ),
        ):
            item = self.drive_comp_candidate(row, track)

        self.assertEqual(item["state"], "done", item.get("error"))
        self.assertEqual(item["result"]["installed"], 1)
        self.assertEqual(item["result"]["unresolved"], 1)
        self.assertEqual(item["result"]["resolved"], 0)
        artwork = embedded_track_artwork_bytes(target)
        self.assertIsNotNone(artwork)
        with Image.open(BytesIO(artwork)) as image:
            self.assertEqual(image.size, (300, 300))
        with closing(self.db.connect()) as db:
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM compilation_track_artwork WHERE track_path=?",
                    (str(target),),
                ).fetchone()
            )
        status = self.services.catalog.comp_track_status(
            row["album_key"], track["track_key"], include_coordination=True,
        )
        self.assertEqual(status["status"], "blue")
        self.assertTrue(status["unresolved_write"])
        event = status["coordination"]
        self.assertEqual(event["writer"], "webgui")
        self.assertTrue(event["readable"])
        with self.assertRaisesRegex(ValueError, "Only verified full-size COMP thumbnails"):
            self.services.save_comp_report_swaps([{
                "album_id": row["album_key"], "track_key": track["track_key"],
                "event_id": event["event_id"], "revision": event["revision"],
            }])
        self.assertNotIn("musicbrainz_trackid", FLAC(target))
        self.assertEqual(
            FLAC(target)["musicbrainz_artistid"],
            ["22222222-2222-4222-8222-222222222222"],
        )

    def test_artist_mismatched_recording_suggestion_stays_blue_in_queued_and_direct_paths(self):
        row, track, target = self.make_comp_track(
            "Mismatched Recording Compilation", recording_id=True
        )
        mismatched_recording = "99999999-9999-4999-8999-999999999999"
        audio = FLAC(target)
        audio["musicbrainz_trackid"] = mismatched_recording
        audio.save()
        self.services.refresh_index(mode="full")
        track = self.services.hydrate_tracks(row["album_key"])[0]
        self.queue = JobQueue(self.services)
        resolution = replace(
            self.title_suggestion_resolution(),
            identity_status="invalid",
            identity_message=(
                "Recording Artist ID does not match the local Artist ID; "
                "same-Artist title suggestion available"
            ),
            recording_status="invalid",
        )
        with (
            patch.object(
                core,
                "compilation_credential_options",
                return_value=compilation.MusicBrainzOptions(1, 0.0, 1.0),
            ),
            patch.object(
                core,
                "compilation_resolve_interactive_identity",
                return_value=resolution,
            ),
        ):
            item = self.drive_comp_candidate(row, track)

        self.assertEqual(item["state"], "done", item.get("error"))
        self.assertEqual(item["result"]["installed"], 1)
        self.assertEqual(item["result"]["unresolved"], 1)
        self.assertEqual(FLAC(target)["musicbrainz_trackid"], [mismatched_recording])
        with closing(self.db.connect()) as db:
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM compilation_track_artwork WHERE track_path=?",
                    (str(target),),
                ).fetchone()
            )

        candidate = self.runtime.temporary_cache / "mismatched-direct.png"
        candidate.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (500, 500), "orange").save(candidate)
        with (
            patch.object(
                core,
                "compilation_credential_options",
                return_value=compilation.MusicBrainzOptions(1, 0.0, 1.0),
            ),
            patch.object(
                core,
                "compilation_resolve_interactive_identity",
                return_value=resolution,
            ) as direct_resolver,
        ):
            direct = self.services.embed_comp_track({
                "album_id": row["album_key"],
                "track_key": track["track_key"],
                "image": self.services.catalog.image(candidate),
                "adjustments": {},
                "upscale": False,
            })
        direct_resolver.assert_called_once()
        self.assertFalse(direct["completed"])
        self.assertEqual(direct["status"], "blue")
        self.assertEqual(FLAC(target)["musicbrainz_trackid"], [mismatched_recording])
        with closing(self.db.connect()) as db:
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM compilation_track_artwork WHERE track_path=?",
                    (str(target),),
                ).fetchone()
            )

    def test_selected_matching_release_records_authority_without_changing_tags(self):
        row, track, target = self.make_comp_track(
            "Selected Matching Release Compilation", recording_id=True
        )
        tagged_recording = "99999999-9999-4999-8999-999999999999"
        tagged_artist = "88888888-8888-4888-8888-888888888888"
        audio = FLAC(target)
        audio["musicbrainz_trackid"] = tagged_recording
        audio["musicbrainz_artistid"] = tagged_artist
        audio.save()
        # Preserve the already-published Artist report membership. The worker
        # reopens the media and must resolve its now-conflicting on-file IDs
        # against that selected catalog Artist without rewriting the tags.
        report = self.services.catalog.artist_comp_report(
            self.row["artist_key"], [row["album_key"]]
        )
        self.assertEqual(
            [item["key"] for group in report for item in group["tracks"]],
            [track["track_key"]],
            report,
        )
        payload = self.services.validate_comp_payload(
            {
                "artist_id": self.row["artist_key"],
                "album_id": row["album_key"],
                "track_keys": [track["track_key"]],
            }
        )

        resolution = replace(
            self.title_suggestion_resolution(),
            identity_status="invalid",
            identity_message=(
                "Tagged authority mismatched; matching Artist/title releases "
                "are available"
            ),
            recording_status="invalid",
        )
        candidate = self.runtime.temporary_cache / "selected-release.png"
        candidate.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (640, 640), "orange").save(candidate)

        self.queue = JobQueue(self.services)
        with (
            patch.object(
                core,
                "compilation_credential_options",
                return_value=compilation.MusicBrainzOptions(1, 0.0, 1.0),
            ),
            patch.object(
                core,
                "compilation_resolve_interactive_identity",
                return_value=resolution,
            ),
            patch.object(
                core,
                "compilation_resolve_release_id",
                side_effect=AssertionError(
                    "selected MusicBrainz result must not require a second lookup"
                ),
            ) as validate_release,
            patch("splined_scan._manual_remote_candidates", return_value=([], [])),
        ):
            job = self.queue.enqueue(
                "comp",
                payload,
            )
            item = self.wait_for_job(
                job["id"],
                lambda value: value["state"] == "waiting"
                and value["progress"]["prompt"]["context"].get("kind")
                == "musicbrainz-results",
            )
            prompt = self.online_comp_prompt(job["id"], item["progress"]["prompt"])
            self.queue.action(
                "decision",
                job["id"],
                json.dumps({
                    "action": "webgui-embed-release",
                    "number": 1,
                    "artwork": {
                        "image": self.services.catalog.image(candidate),
                        "adjustments": {},
                        "upscale": False,
                    },
                }),
                prompt["nonce"],
            )
            item = self.wait_for_job(
                job["id"],
                lambda value: value["state"] in {"done", "failed"},
            )

        self.assertEqual(item["state"], "done", item.get("error"))
        self.assertEqual(item["result"]["installed"], 1)
        self.assertEqual(item["result"]["resolved"], 1)
        self.assertEqual(item["result"]["unresolved"], 0)
        validate_release.assert_not_called()
        with closing(self.db.connect()) as db:
            recorded = db.execute(
                "SELECT recording_mbid,artist_mbid,release_mbid,outcome "
                "FROM compilation_track_artwork WHERE track_path=?",
                (str(target),),
            ).fetchone()
        self.assertEqual(
            recorded["recording_mbid"],
            resolution.candidates[0].recording_mbid,
        )
        self.assertEqual(
            recorded["artist_mbid"],
            resolution.candidates[0].artist_mbids_key,
        )
        self.assertEqual(
            recorded["release_mbid"],
            resolution.candidates[0].release_mbid,
        )
        self.assertEqual(recorded["outcome"], "embedded-replaced")
        self.assertEqual(
            self.services.catalog.comp_track_status(
                row["album_key"], track["track_key"]
            )["status"],
            "green",
        )
        written = FLAC(target)
        self.assertEqual(written["musicbrainz_trackid"], [tagged_recording])
        self.assertEqual(written["musicbrainz_artistid"], [tagged_artist])

    def test_fastapi_mp3_comp_embed_preserves_id3_and_records_verified_completion(self):
        folder = self.root / "music" / "Various Artists" / "MP3 COMP Fixture"
        folder.mkdir(parents=True)
        target = folder / "01 Test Artist - MP3 Track.mp3"
        sibling = folder / "02 Other Artist - Untouched.mp3"
        silent_frame = bytes.fromhex("fffb9064") + bytes(413)
        target.write_bytes(silent_frame * 20)
        sibling.write_bytes(silent_frame * 20)
        recording_id = "44444444-4444-4444-8444-000000000099"
        artist_id = "22222222-2222-4222-8222-222222222222"
        tags = ID3()
        tags.add(TIT2(encoding=3, text=["MP3 Track"]))
        tags.add(TPE1(encoding=3, text=["Test Artist"]))
        tags.add(TPE2(encoding=3, text=["Various Artists"]))
        tags.add(TALB(encoding=3, text=["MP3 COMP Fixture"]))
        tags.add(TRCK(encoding=3, text=["1"]))
        tags.add(TCON(encoding=3, text=["Alternative"]))
        tags.add(COMM(encoding=3, lang="eng", desc="fixture-note", text=["preserve me"]))
        tags.add(TXXX(encoding=3, desc="fixture-custom", text=["unchanged"]))
        tags.add(TXXX(encoding=3, desc="MusicBrainz Track Id", text=[recording_id]))
        tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[artist_id]))
        tags.add(UFID(owner="http://musicbrainz.org", data=recording_id.encode("ascii")))
        tags.save(target)
        sibling_tags = ID3()
        sibling_tags.add(TIT2(encoding=3, text=["Untouched"]))
        sibling_tags.add(TPE1(encoding=3, text=["Other Artist"]))
        sibling_tags.add(TPE2(encoding=3, text=["Various Artists"]))
        sibling_tags.add(TALB(encoding=3, text=["MP3 COMP Fixture"]))
        sibling_tags.save(sibling)
        Image.new("RGB", (640, 640), "purple").save(folder / "cover.jpg")
        self.services.refresh_index(mode="full")
        with closing(self.db.connect()) as db:
            row = db.execute(
                "SELECT * FROM albums WHERE path=?", (str(folder),)
            ).fetchone()
        track = next(
            item for item in self.services.hydrate_tracks(row["album_key"])
            if Path(item["path"]) == target
        )
        self.runtime.close()
        app = create_app(self.config, self.url, token="test-access", start_worker=False)
        with patch.object(
            Services, "_comp_track_authority_validated", return_value=True
        ), TestClient(app) as client:
            status = client.get("/api/status").json()
            client.headers["X-SPLINED-CSRF"] = status["csrf"]
            setup = client.post(
                "/api/admin/setup",
                json={
                    "username": "administrator",
                    "password": "StrongPassword123",
                    "confirmation": "StrongPassword123",
                    "token": "test-access",
                },
            )
            self.assertEqual(setup.status_code, 200, setup.text)
            album = client.get(
                "/api/album", params={"id": row["album_key"]}
            ).json()
            response = client.post(
                "/api/comp/embed",
                json={
                    "album_id": row["album_key"],
                    "track_key": track["track_key"],
                    "image": album["cover"],
                    "adjustments": {},
                    "upscale": False,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertTrue(result["completed"])
            self.assertEqual(result["file"], target.name)

        self.runtime = Runtime(self.config, self.db)
        self.services = Services(self.runtime)
        embedded = embedded_track_artwork_bytes(target)
        self.assertIsNotNone(embedded)
        with Image.open(BytesIO(embedded)) as image:
            self.assertEqual(image.size, (300, 300))
        self.assertIsNone(embedded_track_artwork_bytes(sibling))
        written = MP3(target)
        self.assertEqual(str(written.tags["TIT2"]), "MP3 Track")
        self.assertEqual(str(written.tags["TALB"]), "MP3 COMP Fixture")
        self.assertEqual(str(written.tags["TCON"]), "Alternative")
        self.assertEqual(
            written.tags.getall("COMM:fixture-note:eng")[0].text,
            ["preserve me"],
        )
        custom = next(
            frame for frame in written.tags.getall("TXXX")
            if frame.desc == "fixture-custom"
        )
        self.assertEqual(custom.text, ["unchanged"])
        mbids = {frame.desc: frame.text for frame in written.tags.getall("TXXX")}
        self.assertEqual(mbids["MusicBrainz Track Id"], [recording_id])
        self.assertEqual(mbids["MusicBrainz Artist Id"], [artist_id])
        self.assertEqual(
            written.tags.getall("UFID:http://musicbrainz.org")[0].data,
            recording_id.encode("ascii"),
        )
        with closing(self.db.connect()) as db:
            ledger = db.execute(
                "SELECT recording_mbid,artist_mbid,outcome FROM compilation_track_artwork "
                "WHERE track_path=?",
                (str(target),),
            ).fetchone()
        self.assertEqual(ledger["recording_mbid"], recording_id)
        self.assertEqual(ledger["artist_mbid"], artist_id)
        self.assertEqual(ledger["outcome"], "embedded-replaced")

    def test_queued_comp_verified_readback_records_completion(self):
        row, track, target = self.make_comp_track(
            "Verified Readback Compilation", recording_id=True
        )
        self.queue = JobQueue(self.services)
        suggestion = self.title_suggestion_resolution()
        exact = replace(
            suggestion.candidates[0],
            score=100,
            match_basis="exact-recording",
        )
        resolution = replace(
            suggestion,
            candidates=(exact,),
            identity_status="valid",
            identity_message="Recording and Artist IDs verified",
            recording_status="valid",
            used_fuzzy_search=False,
        )
        with (
            patch.object(
                core,
                "compilation_credential_options",
                return_value=compilation.MusicBrainzOptions(1, 0.0, 1.0),
            ),
            patch.object(
                core,
                "compilation_resolve_interactive_identity",
                return_value=resolution,
            ),
        ):
            item = self.drive_comp_candidate(row, track)

        self.assertEqual(item["state"], "done", item.get("error"))
        self.assertEqual(item["result"]["installed"], 1)
        self.assertEqual(item["result"]["unresolved"], 0)
        self.assertEqual(item["result"]["resolved"], 1)
        artwork = embedded_track_artwork_bytes(target)
        with Image.open(BytesIO(artwork)) as image:
            self.assertEqual(image.size, (300, 300))
        with closing(self.db.connect()) as db:
            recorded = db.execute(
                "SELECT recording_mbid,artist_mbid,artwork_sha256 "
                "FROM compilation_track_artwork WHERE track_path=?",
                (str(target),),
            ).fetchone()
        self.assertEqual(
            recorded["recording_mbid"],
            "44444444-4444-4444-8444-000000000001",
        )
        self.assertEqual(
            recorded["artwork_sha256"], hashlib.sha256(artwork).hexdigest()
        )
        self.assertEqual(
            self.services.catalog.comp_track_status(
                row["album_key"], track["track_key"]
            )["status"],
            "green",
        )

    def test_queued_comp_failed_readback_never_records_completion(self):
        row, track, target = self.make_comp_track(
            "Failed Readback Compilation", recording_id=True
        )
        self.queue = JobQueue(self.services)
        resolution = self.title_suggestion_resolution()
        with (
            patch.object(
                core,
                "compilation_credential_options",
                return_value=compilation.MusicBrainzOptions(1, 0.0, 1.0),
            ),
            patch.object(
                core,
                "compilation_resolve_interactive_identity",
                return_value=resolution,
            ),
            patch("webgui.services.embedded_track_artwork_bytes", return_value=None),
        ):
            item = self.drive_comp_candidate(row, track)

        self.assertEqual(item["state"], "failed")
        self.assertIn("verification failed", item["error"])
        self.assertIsNotNone(embedded_track_artwork_bytes(target))
        with closing(self.db.connect()) as db:
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM compilation_track_artwork WHERE track_path=?",
                    (str(target),),
                ).fetchone()
            )
        self.assertEqual(
            self.services.catalog.comp_track_status(
                row["album_key"], track["track_key"]
            )["status"],
            "blue",
        )

    def test_musicbrainz_authorization_is_pkce_and_never_returns_saved_tokens(self):
        credentials = Credentials(self.runtime)
        credentials.save(
            "musicbrainz",
            {"client_id": "fixture-client", "client_secret": "fixture-client-secret"},
        )
        session = {}
        flow = credentials.authorize_musicbrainz(session)
        from urllib.parse import parse_qs

        query = parse_qs(urlsplit(flow["url"]).query)
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertNotIn("fixture-client-secret", flow["url"])
        with patch("requests.post") as request:
            request.return_value.ok = True
            request.return_value.json.return_value = {
                "access_token": "fixture-access",
                "refresh_token": "fixture-refresh",
                "expires_in": 3600,
            }
            result = credentials.complete_musicbrainz(
                session, {"state": flow["state"], "code": "fixture-code"}
            )
        self.assertTrue(result["ok"])
        self.assertNotIn("fixture-access", str(credentials.describe("musicbrainz")))
        with self.assertRaises(ValueError):
            credentials.complete_musicbrainz(
                session, {"state": flow["state"], "code": "reused"}
            )

    def test_large_library_handles_stay_valid_and_reject_tampering(self):
        catalog = self.services.catalog
        first = catalog.image(self.cover)
        for _ in range(500):
            catalog.image(self.cover)
        self.assertEqual(
            catalog.image_source(first).read_bytes(), self.cover.read_bytes()
        )
        with self.assertRaises(ValueError):
            catalog.image_source(first[:-1] + ("a" if first[-1] != "a" else "b"))

    def test_candidate_pixels_survive_many_enhancement_previews(self):
        catalog = self.services.catalog
        body = BytesIO()
        Image.new("RGB", (80, 80), "red").save(body, format="PNG")
        original = catalog.image(body.getvalue())
        for value in range(110):
            image = BytesIO()
            Image.new("RGB", (80, 80), (value, 0, 0)).save(image, format="PNG")
            catalog.image(image.getvalue())
        self.assertEqual(catalog.image_source(original).read_bytes(), body.getvalue())

    def test_second_worker_cannot_take_over_a_live_catalog(self):
        self.queue = JobQueue(self.services)
        with self.assertRaisesRegex(ValueError, "already owns"):
            JobQueue(self.services)

    def test_parameter_values_and_large_file_metadata_round_trip(self):
        with closing(self.db.connect()) as db, db:
            value = "artist'; DROP TABLE albums; -- % ?"
            db.execute(
                "UPDATE artists SET artist_name=? WHERE artist_key=?",
                (value, self.row["artist_key"]),
            )
            db.execute(
                "UPDATE albums SET representative_mtime_ns=? WHERE album_key=?",
                (1777777777777777777, self.row["album_key"]),
            )
            self.assertEqual(
                db.execute("SELECT artist_name FROM artists").fetchone()[0], value
            )
            self.assertEqual(
                db.execute("SELECT representative_mtime_ns FROM albums").fetchone()[0],
                1777777777777777777,
            )

    def test_incremental_index_refresh_preserves_unchanged_album_rows(self):
        with closing(self.db.connect()) as db:
            original_updated_at = db.execute(
                "SELECT updated_at FROM albums WHERE album_key=?",
                (self.row["album_key"],),
            ).fetchone()[0]
        added = self.root / "music" / "Other Artist" / "New Album"
        added.mkdir(parents=True)
        added_track = added / "1.flac"
        shutil.copy2(self.files[0], added_track)
        audio = FLAC(added_track)
        audio["artist"] = "Other Artist"
        audio["albumartist"] = "Other Artist"
        audio["album"] = "New Album"
        audio["musicbrainz_albumid"] = "55555555-5555-4555-8555-555555555555"
        audio["musicbrainz_artistid"] = "66666666-6666-4666-8666-666666666666"
        audio.save()

        changes = self.services.index_changes()
        self.assertEqual(changes["added"], 1)
        self.assertEqual(changes["changed"], 0)
        self.assertEqual(changes["removed"], 0)
        result = self.services.refresh_index(mode="incremental")
        self.assertEqual(result["changed_albums"], 1)
        with closing(self.db.connect()) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM albums").fetchone()[0], 2
            )
            self.assertEqual(
                db.execute(
                    "SELECT updated_at FROM albums WHERE album_key=?",
                    (self.row["album_key"],),
                ).fetchone()[0],
                original_updated_at,
            )

        shutil.rmtree(added)
        changes = self.services.index_changes()
        self.assertEqual(changes["removed"], 1)
        result = self.services.refresh_index(mode="incremental")
        self.assertEqual(result["removed_albums"], 1)
        with closing(self.db.connect()) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM albums").fetchone()[0], 1
            )

    def test_unchanged_incremental_index_reuses_catalog_without_tag_reads(self):
        result = self.services.refresh_index(mode="incremental")
        self.assertEqual(result["changed_albums"], 0)
        self.assertEqual(result["unchanged_albums"], 1)
        with closing(self.db.connect()) as db:
            timings = db.execute(
                "SELECT timings FROM catalog_generations WHERE generation_id=?",
                (result["generation_id"],),
            ).fetchone()[0]
        self.assertEqual(timings["album_tag_reads"], 0)
        self.assertEqual(timings["track_tag_reads"], 0)

    def test_repeat_full_refresh_reuses_verified_rows_and_detects_cover_changes(self):
        initial = dict(self.row)
        with patch("webgui.services.tags.inspect_album", side_effect=AssertionError("unchanged Album was reopened")):
            result = self.services.refresh_index(mode="full")
        self.assertEqual((result["changed_albums"], result["unchanged_albums"]), (0, 1))
        with closing(self.db.connect()) as db:
            self.assertEqual(initial, dict(db.execute("SELECT * FROM albums").fetchone()))
            timings = db.execute(
                "SELECT timings FROM catalog_generations WHERE generation_id=?",
                (result["generation_id"],),
            ).fetchone()[0]
        self.assertEqual(timings["album_tag_reads"], 0)
        self.assertEqual(timings["track_tag_reads"], 0)

        Image.new("RGB", (240, 240), "pink").save(self.cover)
        result = self.services.refresh_index(mode="full")
        self.assertEqual((result["changed_albums"], result["unchanged_albums"]), (1, 0))
        with closing(self.db.connect()) as db:
            self.assertEqual(db.execute("SELECT cover_width FROM albums").fetchone()[0], 240)
        self.assertEqual(self.services.refresh_index(mode="full")["unchanged_albums"], 1)

    def test_incremental_generation_reconciles_multiple_changes_and_preserves_history(self):
        artist_root = self.root / "music" / "Incremental Artist"

        def add_album(name, release_id):
            folder = artist_root / name
            folder.mkdir(parents=True)
            target = folder / "01.flac"
            shutil.copy2(self.files[0], target)
            audio = FLAC(target)
            audio["title"] = name
            audio["artist"] = "Incremental Artist"
            audio["albumartist"] = "Incremental Artist"
            audio["album"] = name
            audio["musicbrainz_albumid"] = release_id
            audio["musicbrainz_artistid"] = (
                "77777777-7777-4777-8777-777777777777"
            )
            audio["musicbrainz_trackid"] = str(uuid4())
            audio.save()
            Image.new("RGB", (90, 90), "green").save(folder / "cover.jpg")
            return folder, target

        changed, changed_track = add_album(
            "Changed", "88888888-8888-4888-8888-888888888881"
        )
        moved, _ = add_album(
            "Moved", "88888888-8888-4888-8888-888888888882"
        )
        removed, _ = add_album(
            "Removed", "88888888-8888-4888-8888-888888888883"
        )
        self.services.refresh_index(mode="full")
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE albums SET updated_at=?,status='processed',processed_at=?,"
                "selected_source='musicbrainz' WHERE album_name='Test Album'",
                ("keep-album-sentinel", "2026-11-01T00:00:00+00:00"),
            )
            db.execute(
                "UPDATE tracks SET updated_at=? WHERE album_key=(SELECT album_key "
                "FROM albums WHERE album_name='Test Album')",
                ("keep-track-sentinel",),
            )
            db.execute(
                "UPDATE albums SET status='processed',processed_at=?,"
                "selected_source='musicbrainz' WHERE album_name IN ('Changed','Moved')",
                ("2026-11-01T00:00:00+00:00",),
            )

        audio = FLAC(changed_track)
        audio["title"] = "Changed title"
        audio.save()
        Image.new("RGB", (91, 91), "orange").save(changed / "cover.jpg")
        moved_target = artist_root / "Moved Elsewhere"
        moved.rename(moved_target)
        shutil.rmtree(removed)
        add_album("Added", "88888888-8888-4888-8888-888888888884")

        self.assertEqual(self.services.index_changes(refresh=False)["count"], 0)
        changes = self.services.detect_index_changes()
        self.assertEqual(
            (
                changes["added"],
                changes["changed"],
                changes["moved"],
                changes["removed"],
            ),
            (1, 1, 1, 1),
        )
        result = self.services.refresh_index(mode="incremental")
        self.assertEqual(result["changed_albums"], 3)
        self.assertEqual(result["unchanged_albums"], 1)
        self.assertEqual(result["moved_albums"], 1)
        self.assertEqual(result["removed_albums"], 1)

        with closing(self.db.connect()) as db:
            keep = db.execute(
                "SELECT updated_at,status,processed_at,selected_source FROM albums "
                "WHERE album_name='Test Album'"
            ).fetchone()
            self.assertEqual(keep["updated_at"], "keep-album-sentinel")
            self.assertEqual(keep["status"], "processed")
            self.assertEqual(keep["selected_source"], "musicbrainz")
            self.assertEqual(
                db.execute(
                    "SELECT updated_at FROM tracks WHERE album_key=(SELECT album_key "
                    "FROM albums WHERE album_name='Test Album')"
                ).fetchone()[0],
                "keep-track-sentinel",
            )
            for album in ("Changed", "Moved"):
                row = db.execute(
                    "SELECT status,processed_at,selected_source,path FROM albums "
                    "WHERE album_name=?",
                    (album,),
                ).fetchone()
                self.assertEqual(row["status"], "processed")
                self.assertEqual(row["selected_source"], "musicbrainz")
                self.assertEqual(row["processed_at"], "2026-11-01T00:00:00+00:00")
            self.assertEqual(
                db.execute(
                    "SELECT path FROM albums WHERE album_name='Moved'"
                ).fetchone()[0],
                str(moved_target),
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM albums WHERE album_name='Removed'"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM catalog_index_events WHERE generation_id=? "
                    "AND operation='move'",
                    (result["generation_id"],),
                ).fetchone()[0],
                1,
            )

    def test_incremental_move_preserves_duplicate_album_identity_and_history(self):
        original = self.root / "music" / "Test Artist" / "Test Album"
        duplicate = self.root / "music" / "Test Artist" / "Test Album Copy"
        duplicate.mkdir(parents=True)
        for source in original.iterdir():
            if source.is_file():
                shutil.copy2(source, duplicate / source.name)
        self.services.refresh_index(mode="full")
        with closing(self.db.connect()) as db, db:
            duplicate_row = db.execute(
                "SELECT album_key FROM albums WHERE path=?", (str(duplicate),)
            ).fetchone()
            duplicate_key = str(duplicate_row["album_key"])
            self.assertIn(":copy:", duplicate_key)
            db.execute(
                "UPDATE albums SET status='processed',processed_at=?,"
                "selected_source='discogs' WHERE album_key=?",
                ("2026-11-01T00:00:00+00:00", duplicate_key),
            )

        moved = duplicate.with_name("Moved Test Album Copy")
        duplicate.rename(moved)
        changes = self.services.detect_index_changes()
        self.assertEqual(changes["moved"], 1)
        result = self.services.refresh_index(mode="incremental")
        self.assertEqual(result["moved_albums"], 1)
        self.assertEqual(result["removed_albums"], 0)
        with closing(self.db.connect()) as db:
            row = db.execute(
                "SELECT album_key,status,processed_at,selected_source FROM albums "
                "WHERE path=?",
                (str(moved),),
            ).fetchone()
            self.assertEqual(row["album_key"], duplicate_key)
            self.assertEqual(row["status"], "processed")
            self.assertEqual(row["processed_at"], "2026-11-01T00:00:00+00:00")
            self.assertEqual(row["selected_source"], "discogs")

    def test_change_manifest_probe_detects_tags_artwork_moves_adds_and_removals(self):
        cached = self.services.index_changes(refresh=False)
        self.assertEqual(cached["count"], 0)

        audio = FLAC(self.files[0])
        audio["title"] = "Manifest tag change"
        audio.save()
        self.assertEqual(
            self.services.index_changes(refresh=False)["count"],
            0,
            "cached status must not inspect physical files",
        )
        changed_tags = self.services.detect_index_changes()
        self.assertEqual(changed_tags["changed"], 1)
        self.assertEqual(changed_tags["outstanding"], 0)
        self.services.refresh_index(mode="incremental")

        stamp = self.files[0].stat()
        original_audio = self.files[0].read_bytes()
        self.files[0].write_bytes(original_audio + b"\x00")
        os.utime(self.files[0], ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        changed_size = self.services.detect_index_changes()
        self.assertEqual(changed_size["changed"], 1)
        self.assertEqual(changed_size["outstanding"], 0)
        self.files[0].write_bytes(original_audio)
        os.utime(self.files[0], ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 2_000_000_000))
        changed_timestamp = self.services.detect_index_changes()
        self.assertEqual(changed_timestamp["changed"], 1)
        self.assertEqual(changed_timestamp["outstanding"], 0)
        self.services.refresh_index(mode="incremental")

        Image.new("RGB", (181, 181), "orange").save(self.cover)
        changed_artwork = self.services.detect_index_changes()
        self.assertEqual(changed_artwork["changed"], 1)
        self.assertEqual(changed_artwork["outstanding"], 0)
        self.services.refresh_index(mode="incremental")

        original = self.root / "music" / "Test Artist" / "Test Album"
        moved = self.root / "music" / "Test Artist" / "Moved Album"
        original.rename(moved)
        moved_change = self.services.detect_index_changes()
        self.assertEqual(moved_change["moved"], 1)
        self.assertEqual(moved_change["membership"], {"added": 0, "moved": 1, "removed": 0})
        self.assertEqual(moved_change["added"], 0)
        self.assertEqual(moved_change["removed"], 0)
        self.services.refresh_index(mode="incremental")

        added = self.root / "music" / "Other Artist" / "Added Album"
        added.mkdir(parents=True)
        added_track = added / "01.flac"
        shutil.copy2(moved / "1.flac", added_track)
        added_audio = FLAC(added_track)
        added_audio["artist"] = "Other Artist"
        added_audio["albumartist"] = "Other Artist"
        added_audio["album"] = "Added Album"
        added_audio["musicbrainz_albumid"] = str(uuid4())
        added_audio["musicbrainz_artistid"] = str(uuid4())
        added_audio["musicbrainz_trackid"] = str(uuid4())
        added_audio.save()
        added_change = self.services.detect_index_changes()
        self.assertEqual(added_change["added"], 1)
        self.assertEqual(added_change["membership"], {"added": 1, "moved": 0, "removed": 0})
        self.services.refresh_index(mode="incremental")

        shutil.rmtree(added)
        removed_change = self.services.detect_index_changes()
        self.assertEqual(removed_change["removed"], 1)
        self.assertEqual(removed_change["membership"], {"added": 0, "moved": 0, "removed": 1})

    def test_library_membership_probe_reports_track_paths_until_indexed(self):
        album = self.files[0].parent
        added = album / "new-track.flac"
        shutil.copy2(self.files[0], added)
        self.assertEqual(self.services.detect_index_changes()["membership"], {"added": 1, "moved": 0, "removed": 0})
        self.services.refresh_index(mode="incremental")
        self.assertEqual(self.services.index_changes(refresh=False)["outstanding"], 0)

        renamed = album / "renamed-track.flac"
        added.rename(renamed)
        self.assertEqual(self.services.detect_index_changes()["membership"], {"added": 0, "moved": 1, "removed": 0})
        self.services.refresh_index(mode="incremental")
        self.assertEqual(self.services.index_changes(refresh=False)["outstanding"], 0)

        renamed.unlink()
        self.assertEqual(self.services.detect_index_changes()["membership"], {"added": 0, "moved": 0, "removed": 1})
        self.services.refresh_index(mode="incremental")
        self.assertEqual(self.services.index_changes(refresh=False)["outstanding"], 0)

        music = self.root / "music"
        music.rename(self.root / "offline")
        with self.assertRaisesRegex(ValueError, "existing music library"):
            self.services.detect_index_changes()
        self.assertEqual(self.services.index_changes(refresh=False)["outstanding"], 0)

    def test_library_membership_probe_preserves_pending_windows_track_changes(self):
        with closing(self.db.connect()) as db, db:
            mark_windows_authority(db.raw, "albums", self.row["album_key"], "fixture", "windows")
        self.files[0].rename(self.files[0].with_name("moved-track.flac"))
        move = {"added": 0, "moved": 1, "removed": 0}
        self.assertEqual(self.services.detect_index_changes()["membership"], move)
        self.services.refresh_index(mode="incremental")
        report = self.services.index_changes(refresh=False)
        self.assertEqual(report["membership"], move)
        self.assertEqual(report["windows_changed"], 1)
        with closing(self.db.connect()) as db:
            paths = [row["path"] for row in db.execute("SELECT path FROM tracks")]
            self.assertIn(str(self.files[0]), paths)

    def test_catalog_generation_terminal_states_are_durable_and_owner_scoped(self):
        from webgui import index_coordinator as coordinator

        with closing(self.db.connect()) as db:
            published = db.execute(
                "SELECT active_generation_id FROM catalog_index_state "
                "WHERE singleton=TRUE"
            ).fetchone()["active_generation_id"]
            self.assertEqual(
                db.execute(
                    "SELECT state FROM catalog_generations WHERE generation_id=?",
                    (published,),
                ).fetchone()["state"],
                "published",
            )

        for terminal in ("cancelled", "failed"):
            lease = coordinator.claim(self.db, "full", str(self.root / "music"))
            coordinator.finish(self.db, lease, terminal, f"forced {terminal}")
            restarted = Database(self.url)
            with closing(restarted.connect()) as db:
                row = db.execute(
                    "SELECT state,phase,error FROM catalog_generations "
                    "WHERE generation_id=?",
                    (lease.generation_id,),
                ).fetchone()
                state = db.execute(
                    "SELECT active_generation_id,maintenance_generation_id,catalog_state "
                    "FROM catalog_index_state WHERE singleton=TRUE"
                ).fetchone()
            self.assertEqual(row["state"], terminal)
            self.assertEqual(row["phase"], terminal)
            self.assertEqual(row["error"], f"forced {terminal}")
            self.assertEqual(state["active_generation_id"], published)
            self.assertEqual(state["maintenance_generation_id"], "")
            self.assertEqual(state["catalog_state"], "ready")

        stale = coordinator.claim(self.db, "full", str(self.root / "music"))
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "UPDATE catalog_generations SET lease_expires_at=now()-interval '1 second' "
                "WHERE generation_id=%s",
                (stale.generation_id,),
            )
        resumed = coordinator.claim(self.db, "full", str(self.root / "music"))
        coordinator.finish(self.db, stale, "cancelled", "stale cancellation")
        with closing(self.db.connect()) as db:
            generation = db.execute(
                "SELECT state,owner_token FROM catalog_generations WHERE generation_id=?",
                (resumed.generation_id,),
            ).fetchone()
            maintenance = db.execute(
                "SELECT maintenance_generation_id FROM catalog_index_state "
                "WHERE singleton=TRUE"
            ).fetchone()["maintenance_generation_id"]
        self.assertEqual(generation["state"], "building")
        self.assertEqual(generation["owner_token"], resumed.owner_token)
        self.assertEqual(maintenance, resumed.generation_id)
        coordinator.finish(self.db, resumed, "cancelled", "test cleanup")

    def test_process_interruption_leaves_catalog_generation_recoverable(self):
        from webgui import index_coordinator as coordinator

        def interrupted():
            raise coordinator.GenerationInterrupted()

        with self.assertRaises(coordinator.GenerationInterrupted):
            self.services.refresh_index(cancelled=interrupted, mode="full")

        with closing(self.db.connect()) as db:
            generation = db.execute(
                "SELECT generation_id,state,phase FROM catalog_generations "
                "WHERE state='building' ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            maintenance = db.execute(
                "SELECT maintenance_generation_id FROM catalog_index_state "
                "WHERE singleton=TRUE"
            ).fetchone()["maintenance_generation_id"]
        self.assertIsNotNone(generation)
        self.assertEqual(generation["state"], "building")
        self.assertEqual(maintenance, generation["generation_id"])

        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "UPDATE catalog_generations SET lease_expires_at=now()-INTERVAL '1 second' "
                "WHERE generation_id=%s",
                (generation["generation_id"],),
            )
        lease = coordinator.claim(self.db, "full", str(self.root / "music"))
        self.assertTrue(lease.resumed)
        self.assertEqual(lease.generation_id, generation["generation_id"])
        coordinator.finish(self.db, lease, "cancelled", "test cleanup")

    def test_postgres_validation_and_publication_interruptions_preserve_atomic_catalog(self):
        from webgui import index_coordinator as coordinator

        def published_state():
            with closing(self.db.connect()) as db:
                row = db.execute(
                    "SELECT active_generation_id,(SELECT count(*) FROM albums) AS albums,"
                    "(SELECT count(DISTINCT path) FROM albums) AS paths "
                    "FROM catalog_index_state WHERE singleton=TRUE"
                ).fetchone()
            return str(row["active_generation_id"]), int(row["albums"]), int(row["paths"])

        def add_album(name):
            album = self.root / "music" / "Recovery Artist" / name
            album.mkdir(parents=True)
            track = album / "01.flac"
            shutil.copy2(self.files[0], track)
            audio = FLAC(track)
            audio["artist"] = "Recovery Artist"
            audio["albumartist"] = "Recovery Artist"
            audio["album"] = name
            audio["musicbrainz_albumid"] = str(uuid4())
            audio["musicbrainz_artistid"] = str(uuid4())
            audio["musicbrainz_trackid"] = str(uuid4())
            audio.save()

        initial = published_state()
        self.assertEqual(initial[1:], (1, 1))
        add_album("Validation Interruption")

        def interrupt_validation(phase):
            if phase == "validated":
                raise RuntimeError("forced validation interruption")

        with (
            patch.object(
                self.services,
                "_catalog_publication_checkpoint",
                side_effect=interrupt_validation,
            ),
            self.assertRaisesRegex(RuntimeError, "forced validation interruption"),
        ):
            self.services.refresh_index(mode="full")
        self.assertEqual(published_state(), initial)

        with closing(self.db.connect()) as db:
            failed = db.execute(
                "SELECT generation_id,owner_token,mode,library_root,base_generation_id "
                "FROM catalog_generations WHERE state='failed' "
                "ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        stale = coordinator.GenerationLease(
            str(failed["generation_id"]),
            str(failed["owner_token"]),
            str(failed["mode"]),
            str(failed["library_root"]),
            str(failed["base_generation_id"]),
        )
        with self.assertRaises(coordinator.GenerationLeaseLost):
            coordinator.heartbeat(
                self.db, stale, phase="stale-validation-worker"
            )

        self.services.refresh_index(mode="full")
        validated = published_state()
        self.assertNotEqual(validated[0], initial[0])
        self.assertEqual(validated[1:], (2, 2))

        add_album("Publication Interruption")

        def interrupt_publication(phase):
            if phase == "before-commit":
                raise RuntimeError("forced publication interruption")

        with (
            patch.object(
                self.services,
                "_catalog_publication_checkpoint",
                side_effect=interrupt_publication,
            ),
            self.assertRaisesRegex(RuntimeError, "forced publication interruption"),
        ):
            self.services.refresh_index(mode="full")
        self.assertEqual(published_state(), validated)

        self.services.refresh_index(mode="full")
        recovered = published_state()
        self.assertNotEqual(recovered[0], validated[0])
        self.assertEqual(recovered[1:], (3, 3))

    def test_postgres_index_progress_and_cancellation_preserve_published_catalog(self):
        for number in range(4):
            album = self.root / "music" / "Progress Artist" / f"Album {number}"
            album.mkdir(parents=True)
            track = album / "01.flac"
            shutil.copy2(self.files[0], track)
            audio = FLAC(track)
            audio["artist"] = "Progress Artist"
            audio["albumartist"] = "Progress Artist"
            audio["album"] = f"Album {number}"
            audio["musicbrainz_albumid"] = str(uuid4())
            audio["musicbrainz_artistid"] = str(uuid4())
            audio["musicbrainz_trackid"] = str(uuid4())
            audio.save()

        progress = []
        self.services.refresh_index(progress=progress.append, mode="full")
        self.assertEqual(progress[0]["phase"], "starting")
        indexing = [item for item in progress if item["phase"] == "indexing"]
        validating = [item for item in progress if item["phase"] == "validating"]
        self.assertTrue(indexing)
        self.assertTrue(validating)
        self.assertTrue(all(not item["total_known"] for item in indexing))
        self.assertTrue(all(item["total_known"] for item in validating))
        self.assertEqual(progress[-1]["phase"], "published")
        self.assertTrue(progress[-1]["total_known"])
        self.assertEqual(progress[-1]["percentage"], 100)
        self.assertEqual(progress[-1]["completed"], 5)

        with closing(self.db.connect()) as db:
            before = db.execute(
                "SELECT active_generation_id,(SELECT count(*) FROM albums) AS albums "
                "FROM catalog_index_state WHERE singleton=TRUE"
            ).fetchone()
        cancelled_album = self.root / "music" / "Progress Artist" / "Cancelled"
        cancelled_album.mkdir(parents=True)
        shutil.copy2(self.files[0], cancelled_album / "01.flac")
        checks = {"count": 0}

        def cancelled():
            checks["count"] += 1
            return checks["count"] >= 2

        with self.assertRaises(core.InteractionCancelled):
            self.services.refresh_index(cancelled=cancelled, mode="full")
        with closing(self.db.connect()) as db:
            after = db.execute(
                "SELECT active_generation_id,maintenance_generation_id,catalog_state,"
                "(SELECT count(*) FROM albums) AS albums "
                "FROM catalog_index_state WHERE singleton=TRUE"
            ).fetchone()
            terminal = db.execute(
                "SELECT state FROM catalog_generations ORDER BY created_at DESC LIMIT 1"
            ).fetchone()["state"]
        self.assertEqual(after["active_generation_id"], before["active_generation_id"])
        self.assertEqual(after["maintenance_generation_id"], "")
        self.assertEqual(after["catalog_state"], "ready")
        self.assertEqual(after["albums"], before["albums"])
        self.assertEqual(terminal, "cancelled")

    def test_catalog_refresh_streams_bounded_batches_without_missing_records(self):
        from webgui import index_coordinator as coordinator

        for number in range(7):
            album = self.root / "music" / f"Stream Artist {number}" / f"Album {number}"
            album.mkdir(parents=True)
            track = album / "01.flac"
            shutil.copy2(self.files[0], track)
            audio = FLAC(track)
            audio["artist"] = f"Stream Artist {number}"
            audio["albumartist"] = f"Stream Artist {number}"
            audio["album"] = f"Album {number}"
            audio["musicbrainz_albumid"] = str(uuid4())
            audio["musicbrainz_artistid"] = str(uuid4())
            audio["musicbrainz_trackid"] = str(uuid4())
            audio.save()

        self.runtime.cfg["scan"]["index_batch_size"] = 3
        self.runtime.cfg["scan"]["index_batch_adaptive"] = False
        original_inventory = core.iter_inventory
        original_stage = coordinator.stage_batch
        source = {"yielded": 0, "exhausted": False}
        batch_sizes = []
        batch_objects = []
        flush_before_exhaustion = []
        durable_counts = []
        live_counts = []

        def instrumented_inventory(*args, **kwargs):
            for album in original_inventory(*args, **kwargs):
                source["yielded"] += 1
                yield album
            source["exhausted"] = True

        def observed_stage(database, lease, rows, **kwargs):
            batch_sizes.append(len(rows))
            # Keep each list alive through the final identity assertion. Saving
            # only id(rows) lets CPython reuse a released list's address and
            # falsely report that a later, distinct batch reused the object.
            batch_objects.append(rows)
            flush_before_exhaustion.append(not source["exhausted"])
            result = original_stage(database, lease, rows, **kwargs)
            with closing(database.connect()) as db:
                durable_counts.append(
                    db.execute(
                        "SELECT count(*) AS n FROM catalog_generation_albums "
                        "WHERE generation_id=? AND scan_token=?",
                        (lease.generation_id, lease.owner_token),
                    ).fetchone()["n"]
                )
                live_counts.append(
                    db.execute("SELECT count(*) AS n FROM albums").fetchone()["n"]
                )
            return result

        with (
            patch.object(core, "iter_inventory", new=instrumented_inventory),
            patch.object(coordinator, "stage_batch", new=observed_stage),
        ):
            self.services.refresh_index(mode="full")

        self.assertEqual(source["yielded"], 8)
        self.assertTrue(flush_before_exhaustion[0])
        self.assertTrue(batch_sizes)
        self.assertLessEqual(max(batch_sizes), 3)
        self.assertEqual(batch_sizes, [3, 3, 2])
        self.assertEqual(durable_counts, [3, 6, 8])
        self.assertEqual(live_counts, [1, 1, 1])
        self.assertEqual(
            len({id(rows) for rows in batch_objects}), len(batch_objects)
        )
        with closing(self.db.connect()) as db:
            counts = db.raw.execute(
                "SELECT count(*) AS albums,count(DISTINCT path) AS paths,"
                "(SELECT count(*) FROM tracks) AS tracks FROM albums"
            ).fetchone()
        self.assertEqual(counts["albums"], 8)
        self.assertEqual(counts["paths"], 8)
        self.assertEqual(counts["tracks"], 9)

    def test_catalog_refresh_recovers_durable_batch_without_partial_publication(self):
        from webgui import index_coordinator as coordinator

        for number in range(5):
            album = self.root / "music" / f"Recovery Artist {number}" / f"Album {number}"
            album.mkdir(parents=True)
            track = album / "01.flac"
            shutil.copy2(self.files[0], track)
            audio = FLAC(track)
            audio["artist"] = f"Recovery Artist {number}"
            audio["albumartist"] = f"Recovery Artist {number}"
            audio["album"] = f"Album {number}"
            audio["musicbrainz_albumid"] = str(uuid4())
            audio["musicbrainz_artistid"] = str(uuid4())
            audio["musicbrainz_trackid"] = str(uuid4())
            audio.save()

        self.runtime.cfg["scan"]["index_batch_size"] = 3
        self.runtime.cfg["scan"]["index_batch_adaptive"] = False
        original_stage = coordinator.stage_batch
        interrupted = {"done": False, "generation": ""}

        def interrupt_after_durable_batch(database, lease, rows, **kwargs):
            result = original_stage(database, lease, rows, **kwargs)
            if not interrupted["done"]:
                interrupted["done"] = True
                interrupted["generation"] = lease.generation_id
                raise KeyboardInterrupt("simulated worker loss after durable checkpoint")
            return result

        with (
            patch.object(coordinator, "stage_batch", new=interrupt_after_durable_batch),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.services.refresh_index(mode="full")

        with closing(self.db.connect()) as db, db:
            self.assertEqual(db.execute("SELECT count(*) FROM albums").fetchone()[0], 1)
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM catalog_generation_albums "
                    "WHERE generation_id=?",
                    (interrupted["generation"],),
                ).fetchone()[0],
                3,
            )
            staged_paths = {
                str(row["album_path"])
                for row in db.execute(
                    "SELECT album_path FROM catalog_generation_albums "
                    "WHERE generation_id=?",
                    (interrupted["generation"],),
                )
            }
            db.raw.execute(
                "UPDATE catalog_generations SET lease_expires_at=now()-interval '1 second',"
                "created_at=now()-interval '5 minutes' "
                "WHERE generation_id=%s",
                (interrupted["generation"],),
            )

        self.runtime.close()
        self.db = Database(self.url)
        self.runtime = Runtime(self.config, self.db)
        self.services = Services(self.runtime)

        from webgui import services as services_module

        original_inspect = services_module.tags.inspect_album
        inspected_after_restart = []
        recovery_batch_sizes = []
        original_touch_batch = coordinator.touch_completed_batch

        def observe_inspect(album, *args, **kwargs):
            path = str(album.path)
            self.assertNotIn(path, staged_paths)
            inspected_after_restart.append(path)
            return original_inspect(album, *args, **kwargs)

        def observe_touch_batch(database, lease, checkpoints, **kwargs):
            recovery_batch_sizes.append(len(checkpoints))
            return original_touch_batch(database, lease, checkpoints, **kwargs)

        with (
            patch.object(services_module.tags, "inspect_album", new=observe_inspect),
            patch.object(
                coordinator, "touch_completed_batch", new=observe_touch_batch
            ),
        ):
            recovered = self.services.refresh_index(mode="full")
        self.assertTrue(recovered["resumed"])
        self.assertEqual(recovered["generation_id"], interrupted["generation"])
        self.assertTrue(inspected_after_restart)
        self.assertEqual(recovery_batch_sizes, [3])
        with closing(self.db.connect()) as db:
            state = db.execute(
                "SELECT active_generation_id,maintenance_generation_id,catalog_state "
                "FROM catalog_index_state WHERE singleton=TRUE"
            ).fetchone()
            self.assertEqual(state["active_generation_id"], interrupted["generation"])
            self.assertEqual(state["maintenance_generation_id"], "")
            self.assertEqual(state["catalog_state"], "ready")
            self.assertEqual(db.execute("SELECT count(*) FROM albums").fetchone()[0], 6)
            timings = db.execute(
                "SELECT timings FROM catalog_generations WHERE generation_id=?",
                (interrupted["generation"],),
            ).fetchone()["timings"]
            self.assertGreaterEqual(float(timings["total_seconds"]), 300.0)
            self.assertLess(float(timings["process_seconds"]), 300.0)

    def test_successful_job_clears_stale_restart_recovery_error(self):
        job_id = "recovered-index-job"
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "INSERT INTO web_jobs(id,kind,state,payload,progress,error) "
                "VALUES(%s,'index','queued',%s,'{}',"
                "'Recovering interrupted catalog generation')",
                (
                    job_id,
                    Jsonb(
                        {
                            "mode": "incremental",
                            "library_root": str(self.runtime.music),
                        }
                    ),
                ),
            )
        self.queue = JobQueue(self.services)
        completed = self.wait_for_job(
            job_id, lambda item: item["state"] in {"done", "failed"}
        )
        self.assertEqual(completed["state"], "done", completed["error"])
        self.assertEqual(completed["error"], "")

    def test_full_refresh_revalidates_existing_windows_managed_track_tags(self):
        from webgui import services as services_module

        opaque_key = "sqlite-track-key"
        with closing(self.db.connect()) as db, db:
            track = db.execute(
                "SELECT * FROM tracks WHERE album_key=? ORDER BY path LIMIT 1",
                (self.row["album_key"],),
            ).fetchone()
            mark_windows_authority(
                db.raw,
                "albums",
                self.row["album_key"],
                "fixture-album-fingerprint",
                "fixture-windows",
            )
            db.execute(
                "UPDATE tracks SET track_key=? WHERE track_key=?", (opaque_key, track["track_key"])
            )
            db.execute(
                "UPDATE albums SET inventory_fingerprint=?, representative_mtime_ns=0 WHERE album_key=?",
                ("windows-inventory-identity", self.row["album_key"]),
            )
            mark_windows_authority(
                db.raw,
                "tracks",
                opaque_key,
                "fixture-track-fingerprint",
                "fixture-windows",
            )

        audio = FLAC(self.files[0])
        audio["artist"] = ["Test Artist", "Featured Artist"]
        audio["musicbrainz_artistid"] = [
            "22222222-2222-4222-8222-222222222222",
            "77777777-7777-4777-8777-777777777777",
        ]
        audio.save()

        unowned = self.files[0].with_name("unindexed.flac")
        shutil.copy2(self.files[1], unowned)
        original_read = services_module.tags.read_track_identity_tags
        with patch.object(services_module.tags, "read_track_identity_tags", wraps=original_read) as read:
            result = self.services.refresh_index(mode="full")
            self.assertEqual([call.args[0] for call in read.call_args_list], [self.files[0]])
            # Replay a completed generation from the deployed build. It staged
            # the exact tag evidence under a file path, then missed the opaque key.
            with closing(self.db.connect()) as db, db:
                lease_row = db.execute(
                    "SELECT tracks_payload FROM catalog_generation_albums WHERE generation_id=?",
                    (result["generation_id"],),
                ).fetchone()
                cached, = lease_row["tracks_payload"]
                cached["track_key"] = cached["path"]
                cached.pop("prior_updated_at")
                db.raw.execute(
                    "UPDATE catalog_generation_albums SET tracks_payload=%s WHERE generation_id=%s",
                    (Jsonb([cached]), result["generation_id"]),
                )
                db.execute(
                    "UPDATE tracks SET file_mtime_ns=?,updated_at=? WHERE track_key=?",
                    (track["file_mtime_ns"], track["updated_at"], opaque_key),
                )
            read.reset_mock()
            self.services.refresh_index(mode="full")
            repeat = self.services.refresh_index(mode="full")
            read.assert_not_called()

        self.assertEqual(result["protected_albums"], 1)
        self.assertEqual(repeat["protected_albums"], 1)
        self.assertEqual(self.services.index_changes(refresh=False)["membership"]["added"], 1)
        self.assertEqual(index_coordinator.status(self.db)["generation"]["timings"]["track_tag_reads"], 0)

        with closing(self.db.connect()) as db:
            refreshed = db.execute(
                "SELECT artist_name,musicbrainz_artistid,file_size,file_mtime_ns "
                "FROM tracks WHERE track_key=?",
                (opaque_key,),
            ).fetchone()
            evidence = db.execute(
                "SELECT payload_json FROM cache_entries WHERE cache_key=?",
                ("art004:track:" + opaque_key,),
            ).fetchone()
            album = db.execute(
                "SELECT album_key,artist_key,album_name,inventory_fingerprint FROM albums WHERE album_key=?",
                (self.row["album_key"],),
            ).fetchone()
            track_count = db.execute(
                "SELECT count(*) FROM tracks WHERE album_key=?",
                (self.row["album_key"],),
            ).fetchone()[0]

        self.assertEqual(
            explicit_artist_credits(refreshed["artist_name"]),
            ("Test Artist", "Featured Artist"),
        )
        self.assertIn(
            "77777777-7777-4777-8777-777777777777",
            refreshed["musicbrainz_artistid"],
        )
        self.assertEqual(refreshed["file_size"], self.files[0].stat().st_size)
        self.assertEqual(refreshed["file_mtime_ns"], self.files[0].stat().st_mtime_ns)
        self.assertEqual(album["artist_key"], self.row["artist_key"])
        self.assertEqual(album["album_name"], self.row["album_name"])
        self.assertEqual(album["inventory_fingerprint"], "windows-inventory-identity")
        self.assertIn("Featured Artist", json.loads(evidence["payload_json"])["artist"])
        self.assertEqual(track_count, 2)
        self.assertIn(
            "Featured Artist",
            {item["name"] for item in self.services.catalog.artists("")},
        )

    def test_incremental_index_defers_new_album_with_windows_authority_present(self):
        with closing(self.db.connect()) as db, db:
            mark_windows_authority(
                db.raw,
                "albums",
                self.row["album_key"],
                "fixture-fingerprint",
                "fixture-windows",
            )

        added = self.root / "music" / "Compilation Artist" / "New COMP Album"
        added.mkdir(parents=True)
        added_track = added / "1.flac"
        shutil.copy2(self.files[0], added_track)
        audio = FLAC(added_track)
        audio["artist"] = "Featured Artist"
        audio["albumartist"] = "Various Artists"
        audio["album"] = "New COMP Album"
        audio.pop("musicbrainz_albumid", None)
        audio.pop("musicbrainz_artistid", None)
        audio.save()

        changes = self.services.index_changes()
        self.assertEqual((changes["added"], changes["windows_added"]), (0, 1))
        result = self.services.refresh_index(mode="incremental")
        self.assertEqual(result["changed_albums"], 0)
        self.assertEqual(result["deferred_albums"], 1)
        with closing(self.db.connect()) as db:
            indexed = db.execute(
                "SELECT album_name,path FROM albums WHERE path=?",
                (str(added),),
            ).fetchone()
        self.assertIsNone(indexed)
        self.assertEqual(self.services.index_changes(refresh=False)["windows_added"], 1)

        # A deliberate Full Refresh may revalidate existing managed rows, but
        # it must honor the same Windows-owned identity boundary for new
        # filesystem discoveries. Reconciliation is the only insertion path
        # once Windows authority has been established.
        result = self.services.refresh_index(mode="full")
        self.assertEqual(result["deferred_albums"], 1)
        with closing(self.db.connect()) as db:
            indexed = db.execute(
                "SELECT album_name,path FROM albums WHERE path=?",
                (str(added),),
            ).fetchone()
        self.assertIsNone(indexed)
        self.assertEqual(self.services.index_changes()["windows_added"], 1)

    def test_library_change_notice_reports_managed_removals_without_manifest(self):
        with closing(self.db.connect()) as db, db:
            mark_windows_authority(db.raw, "albums", self.row["album_key"], "fixture", "windows")
            db.execute("DELETE FROM catalog_change_manifest WHERE album_path=?", (self.row["path"],))
            credit = db.execute(
                "SELECT cache_key,payload_json FROM cache_entries WHERE cache_type='art004-track' LIMIT 1"
            ).fetchone()
            legacy = json.dumps(dict(json.loads(credit["payload_json"]), artist="First Artist\0Guest Artist"))
            db.execute("UPDATE cache_entries SET payload_json=? WHERE cache_key=?", (legacy, credit["cache_key"]))
            # A TEXT row can contain an escaped NUL that PostgreSQL JSONB
            # cannot materialize. Review reads may only parse review rows.
            self.assertIsNone(db.raw.execute(
                f"SELECT {index_coordinator.LIBRARY_REVIEW_JSON} AS review "
                "FROM cache_entries entry WHERE entry.cache_key=%s", (credit["cache_key"],),
            ).fetchone()["review"])

        # A newly reconciled and still present Album can have no local manifest.
        observed = self.services.index_changes()
        self.assertEqual((observed["count"], observed["windows_removed"]), (0, 0))

        # Ignoring the folder makes the same existing path unavailable to SPLINED.
        self.runtime.cfg["library"]["ignored_subs"].append("Test Artist")
        missing = self.services.index_changes()
        self.assertEqual((missing["count"], missing["windows_removed"]), (0, 1))
        self.assertEqual(missing["windows_examples"], [{"kind": "removed", "path": self.row["path"]}])

        self.services.refresh_index(mode="full")
        self.assertEqual(self.services.index_changes(refresh=False)["windows_removed"], 1)
        self.assertFalse(has_saved_library_reviews(self.db))
        with closing(self.db.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM albums").fetchone()[0], 1)
            self.assertEqual(db.execute(
                "SELECT payload_json FROM cache_entries WHERE cache_key=?", (credit["cache_key"],)
            ).fetchone()[0], legacy)
            self.assertEqual(db.execute("SELECT count(*) FROM tracks").fetchone()[0], 2)
        self.runtime.cfg["library"]["ignored_subs"].remove("Test Artist")
        shutil.rmtree(self.files[0].parent)
        self.assertEqual(self.services.index_changes()["windows_removed"], 1)

    def test_album_launch_runs_during_index_probe_and_displays_musicbrainz_retries(self):
        try:
            from playwright.sync_api import expect, sync_playwright
        except ImportError as error:
            self.skipTest(f"Playwright is unavailable: {error}")

        _, _, comp_track = self.make_comp_track("Local First COMP")
        self.set_flac_embedded_cover(comp_track, 300)
        for path in self.files:
            audio = FLAC(path)
            audio["album"] = "Test: Album"
            audio.save()
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET musicbrainz_albumid='' WHERE album_key=?", (self.row["album_key"],))
        release = compilation.DiscoveryCandidate(
            recording_mbid="44444444-4444-4444-8444-000000000001", recording_title="Track 1",
            recording_artist="Test Artist", artist_mbids_key="22222222-2222-4222-8222-222222222222",
            release_mbid="99999999-9999-4999-8999-999999999999", release_group_mbid="artist-family",
            release_class="album", class_rank=0, release_title="First Edition", release_artist="Test Artist",
            release_date="1998", country="US", score=80, release_group_title="Artist Album Family",
        )
        online_releases = compilation.DiscoveryResolution((
            replace(release, release_mbid=str(uuid4()), release_group_mbid="various-family",
                    release_title="Soundtrack Edition", release_group_title="Soundtrack Family",
                    release_class="soundtrack", release_artist="Various Artists", score=100),
            release,
            replace(release, release_mbid=str(uuid4()), release_title="Second Edition"),
        ))
        probe_started, release_probe = threading.Event(), threading.Event()
        release_authority, release_discovery = threading.Event(), threading.Event()
        detect_changes = Services.detect_index_changes

        def slow_probe(services, progress, cancelled):
            probe_started.set()
            if not release_probe.wait(30):
                raise TimeoutError("Test did not release the inventory probe")
            return detect_changes(services, progress, cancelled)

        def request_musicbrainz(http, url, **kwargs):
            if url.startswith("https://coverartarchive.org/"):
                return SimpleNamespace(status_code=404)
            release_search = url.endswith("/release/")
            self.assertTrue(release_search or url.endswith("/release/" + self.row["musicbrainz_albumid"]))
            if not getattr(http, "fixture_retried", False):
                http.fixture_retried = True
                if release_search:
                    return SimpleNamespace(status_code=429)
                if threading.current_thread().name == "splined-web-worker":
                    return SimpleNamespace(status_code=503)
                raise core.requests.ReadTimeout("Simulated MusicBrainz timeout")
            if not release_authority.wait(15):
                raise TimeoutError("Test did not release MusicBrainz")
            if release_search:
                return SimpleNamespace(status_code=200, json=lambda: {"releases": [{
                    "id": self.row["musicbrainz_albumid"], "title": "Test Album",
                    "artist-credit": ["Test Artist"], "release-group": {"title": "Test Album"},
                }]})
            return SimpleNamespace(
                status_code=200,
                json=lambda: {"title": "Test Album", "artist-credit": ["Test Artist"]},
            )

        def discover(*args):
            if not release_discovery.wait(15):
                raise TimeoutError("Test did not release candidate discovery")
            return [], []

        with (
            socket.socket() as listener,
            patch.object(Services, "detect_index_changes", slow_probe),
            patch.object(core.Http, "get", request_musicbrainz),
            patch.object(core, "mb_headers", return_value=({}, None)),
            patch.object(core, "musicbrainz_settings", return_value={
                "enabled": True, "retry_max": 1, "mb_min_delay": 0, "mb_recording_timeout": 1,
            }),
            patch.object(core, "discover_all", side_effect=discover),
            patch.object(core, "compilation_credential_options", return_value=compilation.MusicBrainzOptions(1, 0.01, 1)),
            patch.object(core, "compilation_resolve_interactive_identity", return_value=online_releases) as online,
        ):
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            url = f"http://127.0.0.1:{port}"
            app = create_app(self.config, self.url, token="")
            server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(0.05)
                self.assertTrue(server.started)
                with sync_playwright() as playwright:
                    executable = os.environ.get("SPLINED_TEST_BROWSER_EXECUTABLE")
                    options = {"executable_path": executable} if executable else {
                        "channel": os.environ.get("SPLINED_TEST_BROWSER_CHANNEL", "chrome"),
                    }
                    browser = playwright.chromium.launch(**options)
                    page = browser.new_page(viewport={"width": 1600, "height": 1000})
                    page.goto(url)
                    artist = page.locator("#artistList [data-artist-id]", has_text="Test Artist")
                    expect(artist).to_be_visible(timeout=15000)
                    artist.click()
                    page.wait_for_function("() => selectedArtistBatchAlbumIds().length === 1")
                    artist_url = page.evaluate("""() => {
                        let url;
                        const priorOpen = window.open;
                        const mbid = state.artist.mbid;
                        try {
                            window.open = value => { url = value; };
                            state.artist.mbid = "";
                            renderHero();
                            document.getElementById("musicbrainzArtistButton").click();
                            return url;
                        } finally {
                            state.artist.mbid = mbid;
                            window.open = priorOpen;
                            renderHero();
                        }
                    }""")
                    self.assertEqual(artist_url, "https://musicbrainz.org/search?query=Test%20Artist&type=artist&method=indexed")

                    queue = app.state.context.jobs
                    probe = queue.enqueue("index-probe", {})["id"]
                    self.assertTrue(probe_started.wait(5))
                    duplicate = queue.enqueue("index-probe", {})
                    self.assertEqual((duplicate["id"], duplicate["already_queued"]), (probe, True))

                    launch = page.locator("#searchButton")
                    detail = page.locator("#processingDetail")
                    launch.click()
                    expect(detail).to_have_text("MusicBrainz retry 2/2 · Test Album", timeout=7000)
                    self.assertEqual(queue.index_probe_state(), {"id": probe, "state": "running"})
                    release_authority.set()
                    expect(detail).to_have_text("Searching artwork sources · Test Album")
                    release_discovery.set()
                    expect(page.locator("#processingOutcomeLabel")).to_have_text("Review finished")

                    release_authority.clear()
                    release_discovery.clear()
                    album_detail = "**/api/album?id=*"
                    held_details = []
                    page.route(album_detail, lambda route: held_details.append(route))
                    with page.expect_request(album_detail):
                        page.locator(".album-card", has_text="Test Album").click()
                    page.wait_for_function("() => state.pendingAlbumSelection && !state.album")
                    launch.click()
                    expect(launch).to_have_text("STOP PROCESS")
                    self.assertEqual(len(held_details), 1)
                    with page.expect_request("**/api/search/album") as direct:
                        held_details.pop().continue_()
                    page.unroute(album_detail)
                    expect(detail).to_have_text("MusicBrainz retry 2/2 · Test Album")
                    expect(launch).to_have_text("Searching Art")
                    expect(page.locator("#displayStop")).to_have_text("Searching Art")
                    search_id = direct.value.post_data_json["search_id"]
                    progress_url = url + "/api/search/album/progress?" + urlencode({"search_id": search_id})
                    other_session = playwright.request.new_context()
                    try:
                        self.assertIsNone(other_session.get(progress_url).json()["message"])
                    finally:
                        other_session.dispose()
                    release_authority.set()
                    expect(detail).to_have_text("Searching configured artwork sources…")
                    release_discovery.set()
                    expect(page.locator("#statusText")).to_have_text("0 online candidates")
                    self.assertIsNone(page.request.get(progress_url).json()["message"])
                    self.assertEqual(queue.index_probe_state(), {"id": probe, "state": "running"})
                    release_probe.set()
                    expect(page.locator("#processingPhase")).to_have_text("Ready")
                    release_authority.clear()
                    page.locator("#musicbrainzButton").click()
                    expect(detail).to_have_text("MusicBrainz retry 2/2 · Test Album")
                    release_authority.set()
                    expect(page.locator("#musicbrainzReview .musicbrainz-release-row")).to_be_visible()
                    page.locator("#musicbrainzReview").get_by_role("button", name="Keep Current", exact=True).click()
                    artist.click()
                    page.locator("#compReportButton").click()
                    page.locator("#fallbackReport .fallback-launch").click()
                    review = page.locator("#musicbrainzReview")
                    existing = review.locator(".musicbrainz-existing-card")
                    expect(existing).to_have_count(2)
                    expect(existing.nth(0)).to_contain_text("Test Album")
                    expect(existing.nth(1)).to_contain_text("Local First COMP")
                    expect(existing.nth(0).get_by_role("button", name="SELECT EXISTING", exact=True)).to_be_visible()
                    families = review.locator(".musicbrainz-family")
                    expect(families).to_have_count(0)
                    online.assert_not_called()
                    review.get_by_role("button", name="Search MusicBrainz", exact=True).click()
                    expect(families).to_have_count(2)
                    expect(families.first).to_contain_text("Artist Album Family")
                    expect(families.first.locator(".musicbrainz-release-row")).to_have_count(2)
                    expect(families.last).to_contain_text("Soundtrack Family")
                    expect(existing).to_have_count(2)
                    online.assert_called_once()
                    review.get_by_role("button", name="Keep Current", exact=True).click()
                    browser.close()
                self.queue = queue
                self.wait_for_job(probe, lambda job: job["state"] == "done")
            finally:
                release_authority.set()
                release_discovery.set()
                release_probe.set()
                server.should_exit = True
                thread.join(timeout=15)
                self.queue = None

    def test_browser_reports_windows_library_changes_after_startup(self):
        try:
            from playwright.sync_api import expect, sync_playwright
        except ImportError as error:
            self.skipTest(f"Playwright is unavailable: {error}")

        with closing(self.db.connect()) as db, db:
            mark_windows_authority(db.raw, "albums", self.row["album_key"], "fixture", "windows")
            db.execute("DELETE FROM catalog_change_manifest WHERE album_path=?", (self.row["path"],))
        missing = self.files[0].parent
        added = missing.with_name("New Album Waiting for SNAP")
        missing.rename(added)

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            config = uvicorn.Config(
                create_app(self.config, self.url, token="library-notice-test", start_worker=True),
                host="127.0.0.1", port=port, log_level="warning",
            )
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(0.05)
                self.assertTrue(server.started)
                with sync_playwright() as playwright:
                    executable = os.environ.get("SPLINED_TEST_BROWSER_EXECUTABLE")
                    browser_options = {"executable_path": executable} if executable else {
                        "channel": os.environ.get("SPLINED_TEST_BROWSER_CHANNEL", "chrome")
                    }
                    browser = playwright.chromium.launch(args=["--no-sandbox"], **browser_options)
                    page = browser.new_page(viewport={"width": 1600, "height": 1000})
                    page.goto(f"http://127.0.0.1:{port}")
                    page.locator("#setupUsername").fill("library-admin")
                    page.locator("#setupPassword").fill("LibraryBrowser123")
                    page.locator("#setupConfirmation").fill("LibraryBrowser123")
                    page.locator("#setupToken").fill("library-notice-test")
                    page.locator("#adminSetupForm button[type=submit]").click()
                    notice = page.get_by_role("button", name="Apply Library Changes (2)")
                    expect(notice).to_be_visible(timeout=30000)
                    expect(page.get_by_role("button", name="Windows Library Changes", exact=False)).to_have_count(0)
                    notice.click()
                    completion = page.get_by_role("dialog")
                    expect(completion.get_by_text("Library changes still pending")).to_be_visible(timeout=85000)
                    expect(completion.get_by_text("The shared music inventory is unavailable or cannot be verified")).to_be_visible()
                    expect(notice).to_be_visible()
                    browser.close()
            finally:
                server.should_exit = True
                thread.join(timeout=10)

    def test_browser_rev5_media_classification(self):
        try:
            from playwright.sync_api import expect, sync_playwright
        except ImportError as error:
            self.skipTest(f"Playwright is unavailable: {error}")

        animated = self.cover.with_suffix(".webp")
        first = Image.new("RGB", (48, 48), "navy")
        second = Image.new("RGB", (48, 48), "teal")
        first.save(animated)
        self.assertFalse(animated_canonical_cover(animated.parent))
        first.save(animated, save_all=True, append_images=[second], duration=160, loop=0)
        self.assertTrue(animated_canonical_cover(animated.parent))
        with BytesIO() as image:
            Image.new("RGB", (300, 300), "navy").save(image, format="JPEG")
            for path in self.files:
                audio = FLAC(path)
                cover = Picture()
                cover.type, cover.mime, cover.data = 3, "image/jpeg", image.getvalue()
                cover.width = cover.height = 300
                audio.add_picture(cover)
                audio.save()
        self.services.refresh_index()
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE albums SET status='unprocessed', embedded_tracks=0, "
                       "embedded_validation_status='unknown' WHERE album_key=?",
                       (self.row["album_key"],))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(
                create_app(self.config, self.url, token="", start_worker=False),
                host="127.0.0.1", port=port, log_level="warning",
            ))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(.05)
                self.assertTrue(server.started)
                with sync_playwright() as playwright:
                    executable = os.environ.get("SPLINED_TEST_BROWSER_EXECUTABLE")
                    options = {"executable_path": executable} if executable else {
                        "channel": os.environ.get("SPLINED_TEST_BROWSER_CHANNEL", "chrome"),
                    }
                    browser = playwright.chromium.launch(**options)
                    page = browser.new_page(viewport={"width": 1720, "height": 1080})
                    saved = self.artist_portrait.read_bytes()
                    self.runtime.artist_art.mkdir(parents=True, exist_ok=True)
                    self.artist_portrait.unlink()
                    page.goto(f"http://127.0.0.1:{port}")
                    artist = page.locator("#artistList .library-row[data-artist-id]").first
                    artist_name = artist.locator(".row-copy strong")
                    expect(artist_name).to_have_css("color", "rgb(33, 216, 255)", timeout=20000)
                    with page.expect_response("**/api/album/embedded-status?*", timeout=20000) as first_probe:
                        artist.click()
                    self.assertEqual(first_probe.value.json()["status"], "verified")
                    expect(artist.locator(".expand-mark")).to_have_text("−")
                    expect(artist_name).to_have_css("color", "rgb(33, 216, 255)")
                    self.artist_portrait.write_bytes(saved)
                    with closing(self.db.connect()) as db, db:
                        db.execute(
                            "UPDATE albums SET embedded_tracks=0, embedded_validation_status='unknown' WHERE album_key=?",
                            (self.row["album_key"],),
                        )
                    page.reload()
                    expect(artist).to_contain_text("Test Artist", timeout=20000)
                    page.locator("#mediaFilterToggle").click()
                    filter_panel = page.locator("#mediaFilter")
                    indicators = filter_panel.locator("button.media-status")
                    expect(indicators).to_have_count(8)
                    self.assertEqual(indicators.locator(".filter-count").all_text_contents(), ["0"] * 8)
                    self.assertEqual(indicators.evaluate_all("(rows) => rows.map(row => row.getAttribute('aria-pressed'))"), ["true"] * 8)
                    expect(filter_panel.locator(".media-unprocessed-count")).to_have_text("0")
                    expect(filter_panel.locator(".artist-album-total-count")).to_have_text("0")
                    page.locator("#mediaFilterLock").click()
                    expect(indicators.first).to_be_disabled()
                    expect(page.locator("#selectNoMedia")).to_be_disabled()
                    page.locator("#mediaFilterLock").click()
                    expect(indicators.first).to_be_enabled()
                    page.locator("#filterDone").click()
                    with page.expect_response("**/api/album/embedded-status?*", timeout=20000) as probe:
                        artist.click()
                    self.assertEqual(probe.value.json()["embedded_tracks"], len(self.files))
                    expect(artist).to_have_attribute("data-media-status", "albumsComplete", timeout=20000)
                    expect(artist_name).to_have_css("color", "rgb(50, 221, 160)")
                    page.locator("#albumChildren").click()
                    page.locator("#mediaFilterToggle").click()
                    expect(filter_panel.locator(".artist-album-total-count")).to_have_text("1")
                    for index in range(6):
                        indicators.nth(index).click()
                    self.assertEqual(indicators.locator("xpath=self::button[@aria-pressed='true']").count(), 2)
                    page.locator("#selectAllMedia").click()
                    expect(indicators.locator("xpath=self::button[@aria-pressed='true']")).to_have_count(8)
                    page.locator("#selectNoMedia").click()
                    expect(indicators.locator("xpath=self::button[@aria-pressed='false']")).to_have_count(8)
                    expect(artist).to_have_count(0)
                    page.locator("#selectAllMedia").click()
                    expect(indicators.locator("xpath=self::button[@aria-pressed='true']")).to_have_count(8)
                    expect(artist.locator(".status-orbit")).to_have_text("●")
                    missing_artist_art = indicators.filter(has_text="Missing Artist Art")
                    complete_artist = indicators.filter(has_text="ALL Artist Albums & COMP Complete")
                    missing_artist_art.click()
                    complete_artist.click()
                    expect(artist).to_have_count(0)
                    page.locator("#selectFilteredMedia").click()
                    complete_artist.click()
                    expect(artist.locator(".status-orbit")).to_have_text("○")
                    missing_artist_art.click()
                    page.locator("#selectFilteredMedia").click()
                    expect(artist.locator(".status-orbit")).to_have_text("●")
                    processed = indicators.filter(has_text="Processed Album Cover Art")
                    album_row = page.locator("#artistList .album-child", has_text="Test Album")
                    expect(album_row).to_be_visible()
                    processed.click()
                    expect(album_row).to_have_count(0)
                    processed.click()
                    expect(album_row).to_be_visible()
                    expect(page.locator("#albumGrid .classification-dot.blinking[title='Animated Album Cover.webp present']")).to_be_visible()
                    page.locator("#filterDone").click()
                    page.locator("#albumStatusHelp").click()
                    status_key = page.locator("#albumStatusKey")
                    expect(status_key.get_by_role("heading", name="Media Classification Table")).to_be_visible()
                    self.assertEqual(
                        status_key.locator(".album-key-column").first.locator(".album-key-row > b").all_text_contents(),
                        indicators.locator(".filter-count").all_text_contents(),
                    )
                    output = os.environ.get("SPLINED_TEST_SCREENSHOT_DIR")
                    if output:
                        status_key.evaluate("(key) => { document.querySelector('#hero').scrollTop += key.getBoundingClientRect().top - document.querySelector('#hero').getBoundingClientRect().top - 8; }")
                        page.screenshot(path=Path(output) / "webgui-media-status-key.png")
                    page.locator("#settingsButton").click()
                    page.locator(".settings-nav").get_by_role("button", name="Media Classification").click()
                    preview = page.locator(".classification-settings-key")
                    expect(preview.locator(".album-key-column")).to_have_count(5)
                    summary = page.locator(".classification-top-container summary")
                    wheel = page.get_by_role("slider", name="OLED Chroma Wheel")
                    summary.click()
                    expect(preview).to_be_hidden()
                    expect(wheel).to_be_hidden()
                    summary.click()
                    expect(preview).to_be_visible()
                    expect(wheel).to_be_visible()
                    groups = page.locator(".graphical-palette-column h4").filter(has_not_text="Sample Album Card")
                    self.assertEqual(groups.all_text_contents(), [
                        "Artist, Album & Comp Key Name/Track Status Indicators",
                        "Album Card Banner Customization", "Album Card Status DOT Definition",
                        "Album Card Status FRAME Definition",
                        "Curated Compilations COMP Report Track Ranking Classification",
                    ])
                    banner = page.locator(".graphical-album-card .album-type-banner")
                    settings = page.locator(".settings-fields-media-classification")
                    settings.locator('[data-banner-key="soundtrack"][data-color-key="background"]').click()
                    expect(banner).to_have_text("SOUNDTRACK")
                    banner_css = banner.evaluate("(element) => [getComputedStyle(element).color, getComputedStyle(element).backgroundColor, getComputedStyle(element).borderColor]")
                    cyan = settings.locator('[data-swatch-key="artist_missing_art.0"]')
                    cyan.click()
                    wheel.click(position={"x": 28, "y": 28})
                    cyan_label = preview.locator('[data-classification-id="artist_missing_art"] .album-key-name')
                    expect(cyan_label).to_have_text("ARTIST")
                    self.assertNotEqual(cyan_label.locator("[title]").get_attribute("title"), "#21D8FF")
                    disable_key = settings.get_by_role("checkbox", name="Disable Key Indicator Coloring")
                    disable_key.check()
                    expect(banner).to_have_text("SOUNDTRACK")
                    self.assertEqual(
                        banner.evaluate("(element) => [getComputedStyle(element).color, getComputedStyle(element).backgroundColor, getComputedStyle(element).borderColor]"),
                        banner_css,
                    )
                    settings.locator('[data-rule-key="artist_missing_art"]').get_by_role("button", name="Reset").click()
                    expect(cyan_label.locator("[title]")).to_have_attribute("title", "#21D8FF")
                    expect(disable_key).to_be_checked()
                    disable_key.uncheck()
                    expect(banner).to_have_text("SOUNDTRACK")
                    if output:
                        page.screenshot(path=Path(output) / "webgui-media-classification-settings.png")
                    page.set_viewport_size({"width": 1024, "height": 620})
                    resize = page.get_by_role("separator", name="Resize OLED Chroma Wheel")
                    resize.press("End")
                    expect(resize).to_have_attribute("aria-valuenow", "320")
                    summary.hover()
                    page.mouse.wheel(0, 700)
                    fields_selector = ".settings-fields-media-classification"
                    page.wait_for_function(
                        "(selector) => document.querySelector(selector).scrollTop >= 300",
                        arg=fields_selector, timeout=3000,
                    )
                    expect(summary).not_to_be_in_viewport()
                    expect(page.locator(".classification-top-container")).to_have_js_property("open", True)
                    page.mouse.wheel(0, 10000)
                    page.wait_for_function(
                        """(selector) => {
                            const fields = document.querySelector(selector);
                            return fields.scrollHeight - fields.clientHeight - fields.scrollTop < 2;
                        }""",
                        arg=fields_selector, timeout=3000,
                    )
                    fields = page.locator(fields_selector)
                    disable_color = page.locator(".classification-group").last.get_by_role(
                        "checkbox", name="Disable Comp Tracks Color",
                    )
                    expect(disable_color).to_be_in_viewport()
                    previous = fields.evaluate("(element) => element.scrollTop")
                    disable_color.click()
                    self.assertAlmostEqual(fields.evaluate("(element) => element.scrollTop"), previous, delta=2)
                    disable_color.click()
                    page.mouse.wheel(0, -10000)
                    page.wait_for_function(
                        "(selector) => document.querySelector(selector).scrollTop === 0",
                        arg=fields_selector, timeout=3000,
                    )
                    expect(summary).to_be_in_viewport()
                    expect(wheel).to_be_visible()
                    resize.press("Home")
                    expect(resize).to_have_attribute("aria-valuenow", "88")
                    page.set_viewport_size({"width": 1720, "height": 1080})
                    target = page.get_by_role("textbox", name="Type for Missing ONLY COMP Track Art")
                    expect(target).to_have_value("COMP")
                    target.fill("ALBUM")
                    target.press("Tab")
                    expect(preview.locator('[data-classification-id="album_name_comp_pending"] .album-key-name')).to_have_text("ALBUM")
                    with page.expect_response(lambda result: result.request.method == "POST" and result.url.endswith("/api/settings")) as saved:
                        page.get_by_role("button", name="Save Media Classification").click()
                    self.assertTrue(saved.value.ok, saved.value.text())
                    expect(target).to_have_value("ALBUM")
                    expect(disable_key).not_to_be_checked()
                    expect(artist).to_have_attribute("data-media-status", "albumsComplete")
                    expect(artist.locator(".row-copy strong")).to_have_css("color", "rgb(50, 221, 160)")
                    if output:
                        summary.click()
                        page.screenshot(path=Path(output) / "webgui-media-classification-rows.png")

                    # The same PostgreSQL catalog serves Artists and both category tabs.
                    for directory, title, width in (
                        ("Soundtracks", "Fixture Soundtrack", 1800),
                        ("Compilations", "Fixture Curated Mix", 1200),
                    ):
                        folder = self.root / "music" / directory / title
                        folder.mkdir(parents=True)
                        track = folder / "1.flac"
                        shutil.copyfile(self.files[0], track)
                        tags = FLAC(track)
                        tags["album"] = title
                        tags["albumartist"] = "Various Artists"
                        tags["musicbrainz_albumid"] = str(uuid4())
                        tags.save()
                        Image.new("RGB", (width, width), "navy").save(folder / "cover.jpg")
                    self.services.refresh_index()
                    page.reload()
                    page.locator("#searchKind").click()
                    album_search = page.locator("#albumSearch")
                    album_search.fill("Test Album")
                    page.locator("#artistList .album-search-result", has_text="Test Album").click()
                    page.locator("#mediaFilterToggle").click()
                    missing_artist_art.click()
                    expect(missing_artist_art).to_have_attribute("aria-pressed", "false")
                    page.locator("#mediaFilterLock").click()
                    page.locator("#filterDone").click()
                    page.locator("#mediaFilterToggle").click()
                    chips = page.locator("#candidateFilter .filter-chip")
                    dispositions = "(chips) => chips.map(chip => chip.className)"
                    locked_choices = chips.evaluate_all(dispositions)
                    sources = page.locator("#candidateFilter #sourceStrip button")
                    sources.filter(has_text="Local Files").click()
                    page.locator("#candidateFilterLock").click()
                    expect(chips.first).to_be_disabled()
                    expect(sources.filter(has_text="MusicBrainz")).to_have_attribute("aria-disabled", "true")
                    page.locator("#filterDone").click()
                    # Vary the available candidates without calling a live artwork provider.
                    page.route("**/api/search/album", lambda route: route.fulfill(json={
                        "candidates": [{
                            "name": "Provider Artwork", "source": "MusicBrainz",
                            "width": 1600, "height": 1600, "kind": "cover",
                        }],
                        "warnings": [],
                    }))
                    launch = page.locator("#searchButton")
                    launch.click()
                    expect(launch).to_have_text("SKIP ALBUM")
                    self.assertEqual(chips.evaluate_all(dispositions), locked_choices)
                    expect(page.locator("#sourceStrip button.active")).to_contain_text("Local Files")
                    controls = page.locator("#candidateResultControls")
                    page.locator("#mediaFilterToggle").click()
                    sources.filter(has_text="MusicBrainz").click()
                    expect(sources.filter(has_text="MusicBrainz")).to_have_attribute("aria-pressed", "true")
                    page.locator("#filterDone").click()
                    expect(controls.get_by_role("radio", name="MusicBrainz")).to_be_checked()
                    expect(page.locator("#candidateGrid .candidate-card")).to_have_count(1)
                    grid = page.locator("#candidateGrid")
                    expect(grid.get_by_role("button", name="Preview Provider Artwork")).to_be_visible()
                    expect(grid.locator("strong")).to_have_text("Cover")
                    expect(grid.locator(".candidate-resolution")).to_have_text("1600 × 1600")
                    expect(page.locator("#candidateFindings")).to_have_count(0)
                    controls.get_by_role("radio", name="All Sources").check()
                    expect(grid.get_by_role("button", name="Preview cover.jpg", exact=True).first).to_be_visible()
                    self.assertEqual(chips.evaluate_all(dispositions), locked_choices)

                    page.locator("#albumsTab").click()
                    expect(album_search).to_have_value("")
                    expect(album_search).to_be_enabled()
                    page.locator("#artistList .library-category", has_text="Soundtracks").click()
                    page.locator("#artistList .album-row", has_text="Fixture Soundtrack").click()
                    expect(page.locator("#overviewArtist")).to_contain_text("Fixture Soundtrack")
                    launch.click()
                    expect(launch).to_have_text("SKIP ALBUM")
                    self.assertEqual(chips.evaluate_all(dispositions), locked_choices)
                    expect(page.locator("#sourceStrip button.active")).to_contain_text("Local Files")

                    self._open_artwork_sources(page)
                    expect(page.locator(".settings-source-card", has_text="Local Files")).to_have_count(1)
                    page.locator("#closeDialog").click()
                    page.locator("#fallbackTab").click()
                    expect(page.locator("#candidateFindings")).to_be_hidden()
                    expect(page.locator("#candidateFilter")).to_be_hidden()
                    expect(page.locator("#artistList .album-row", has_text="Fixture Curated Mix")).to_be_visible()
                    expect(page.locator("#albumGrid")).to_contain_text("Select an Album in the Fallback list")
                    expect(chips.first).to_be_disabled()
                    self.assertEqual(chips.evaluate_all(dispositions), locked_choices)

                    page.locator("#artistsTab").click()
                    expect(album_search).to_have_value("Test Album")
                    expect(album_search).to_be_enabled()
                    page.locator("#mediaFilterToggle").click()
                    expect(missing_artist_art).to_be_disabled()
                    expect(missing_artist_art).to_have_attribute("aria-pressed", "false")
                    browser.close()
            finally:
                server.should_exit = True
                thread.join(timeout=10)

    def _library_sync_fixture(self):
        root = self.root / "music"
        anchor = self.files[0].parent
        moved = anchor.with_name("Album to Move")
        removed = anchor.with_name("Album to Remove")
        for offset, folder in enumerate((moved, removed), 1):
            folder.mkdir()
            track = folder / "1.flac"
            shutil.copy2(self.files[0], track)
            audio = FLAC(track)
            audio["album"] = folder.name
            audio["musicbrainz_albumid"] = str(uuid4())
            audio.pop("musicbrainz_trackid", None)
            audio.save()
            # Padded FLAC copies can have the same size and fall within one
            # filesystem clock tick. Give the intended move unique evidence.
            stamp = (1_700_000_000 + offset) * 1_000_000_000
            os.utime(track, ns=(stamp, stamp))
        self.services.refresh_index(mode="incremental")
        with closing(self.db.connect()) as db, db:
            albums = {row["path"]: dict(row) for row in db.execute("SELECT * FROM albums")}
            artists = [dict(row) for row in db.execute("SELECT * FROM artists")]
            tracks = defaultdict(list)
            for row in db.execute("SELECT * FROM tracks ORDER BY path"):
                tracks[row["album_key"]].append(dict(row))
            for row in albums.values():
                mark_windows_authority(db.raw, "albums", row["album_key"], "before", "windows")
            for folder in (moved, removed):
                db.raw.execute("INSERT INTO album_category_overrides(album_key,category) VALUES (%s,'soundtracks')",
                               (albums[str(folder)]["album_key"],))
        snapshots = self.root / "snapshots"
        snapshots.mkdir()
        reconciler = SQLiteReconciler(self.db, self.runtime.cache, root, snapshot_roots=(snapshots,), start_scheduler=False)
        self.queue = JobQueue(self.services, reconciler)
        return root, anchor, moved, removed, albums, artists, tracks, snapshots, reconciler

    def _write_windows_catalog(self, root, path, artists, albums, tracks, retired):
        windows_root = "N:/Music"
        schema = (Path(__file__).parents[4] / "schema" / "media.sql").read_text(encoding="utf-8")
        def insert(db, table, rows):
            columns = {row[1] for row in db.execute(f'PRAGMA table_info("{table}")')}
            for raw in rows:
                row = {key: value for key, value in raw.items() if key in columns}
                for key in ("path", "primary_path", "representative_file", "cover_path", "album_path", "track_key"):
                    if row.get(key) and Path(row[key]).is_relative_to(root):
                        row[key] = windows_root + "/" + Path(row[key]).relative_to(root).as_posix()
                names = ",".join(row)
                placeholders = ",".join("?" for _ in row)
                db.execute(f"INSERT INTO {table}({names}) VALUES({placeholders})", tuple(row.values()))
        with closing(sqlite3.connect(path)) as native, native:
            native.executescript(schema)
            native.execute("PRAGMA user_version=3")
            native.execute("INSERT INTO picker_inventory VALUES('splined-media-library',?,'{}','2099-01-01','3.0.44')",
                           (json.dumps({"library_root": windows_root}),))
            insert(native, "artists", artists)
            insert(native, "albums", albums)
            insert(native, "tracks", tracks)
            insert(native, "retired_album_paths", retired)
        return windows_root

    def _publish_library_sync_fixture(self, root, snapshots, artists, albums, tracks, retired):
        path = snapshots / "windows-existing.sqlite"
        windows_root = self._write_windows_catalog(root, path, artists, albums, tracks, retired)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_name(path.name + ".snapshot.json").write_text(json.dumps({
            "format": "SPLINED-WINDOWS-SQLITE-SNAPSHOT", "version": 1,
            "snapshot_filename": path.name, "library_root": windows_root,
            "size_bytes": path.stat().st_size, "sha256": digest, "quick_check": "ok",
        }), encoding="utf-8")
        return path, digest

    def test_browser_applies_new_media_with_windows_offline_and_no_snapshot(self):
        from playwright.sync_api import expect, sync_playwright

        root, anchor, _, _, _, _, _, _, _ = self._library_sync_fixture()
        self.queue.close()
        self.queue = None
        added = anchor.with_name("Offline Addition")
        added.mkdir()
        track = added / "1.flac"
        shutil.copy2(self.files[0], track)
        audio = FLAC(track)
        audio["album"] = added.name
        audio["musicbrainz_albumid"] = str(uuid4())
        audio["musicbrainz_trackid"] = str(uuid4())
        audio.save()

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            config = uvicorn.Config(create_app(self.config, self.url, token="offline-library-test", start_worker=True),
                                    host="127.0.0.1", port=port, log_level="warning")
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(0.05)
                self.assertTrue(server.started)
                with sync_playwright() as playwright:
                    executable = os.environ.get("SPLINED_TEST_BROWSER_EXECUTABLE")
                    options = {"executable_path": executable} if executable else {"channel": "chrome"}
                    browser = playwright.chromium.launch(args=["--no-sandbox"], **options)
                    page = browser.new_page()
                    page.goto(f"http://127.0.0.1:{port}")
                    page.locator("#setupUsername").fill("library-admin")
                    page.locator("#setupPassword").fill("LibraryBrowser123")
                    page.locator("#setupConfirmation").fill("LibraryBrowser123")
                    page.locator("#setupToken").fill("offline-library-test")
                    page.locator("#adminSetupForm button[type=submit]").click()
                    apply = page.get_by_role("button", name="Apply Library Changes (1)")
                    expect(apply).to_be_visible(timeout=30000)
                    apply.click()
                    expect(page.get_by_role("dialog").get_by_text("WebGUI library changes applied")).to_be_visible(timeout=15000)
                    expect(page.locator("#applyLibraryChanges")).to_be_hidden()
                    browser.close()
            finally:
                server.should_exit = True
                thread.join(timeout=10)
        with closing(self.db.connect()) as db:
            job, = db.raw.execute("SELECT state,progress,result FROM web_jobs WHERE kind='index'").fetchall()
            self.assertEqual(job["state"], "done")
            self.assertEqual(job["result"]["deferred_albums"], 0)
            self.assertNotIn("catalog_snapshot", job["progress"])
            self.assertEqual(db.execute("SELECT album_name FROM albums WHERE path=?", (str(added),)).fetchone()[0], added.name)
            self.assertEqual(db.execute("SELECT count(*) FROM tracks WHERE path=?", (str(track),)).fetchone()[0], 1)
            self.assertIsNone(db.execute(
                "SELECT 1 FROM catalog_sync_authority authority JOIN albums a ON a.album_key=authority.entity_key "
                "WHERE authority.entity_table='albums' AND a.path=?", (str(added),),
            ).fetchone())

    def test_apply_reads_the_mounted_sqlite_catalog_and_preserves_busy_records(self):
        root, _, _, removed, albums, artists, tracks, _, _ = self._library_sync_fixture()
        self.queue.close()
        self.queue = None
        storage = Storage(self.root / "shared-storage")
        native_path = storage.path("sqlite") / "splined.db"
        native_path.parent.mkdir(parents=True)
        shutil.rmtree(removed)
        record = albums[str(removed)]
        retained = [album for album in albums.values() if album["album_key"] != record["album_key"]]
        self._write_windows_catalog(
            root, native_path, artists, retained,
            [track for album in retained for track in tracks[album["album_key"]]],
            [{"album_key": record["album_key"], "album_path": str(removed), "reason": "removed",
              "retired_at": "2099-01-01T00:00:00Z", "splined_version": "3.0.44"}],
        )
        native_digest = hashlib.sha256(native_path.read_bytes()).hexdigest()
        config = tomlkit.parse(self.config.read_text(encoding="utf-8"))
        storage.apply_to(config)
        storage.config_file.parent.mkdir(parents=True)
        storage.config_file.write_text(tomlkit.dumps(config), encoding="utf-8")

        app = create_app(storage.config_file, self.url, token="", start_worker=True)
        with TestClient(app) as client:
            self.queue = app.state.context.jobs
            self.assertEqual(self.queue.reconciliation.shared_catalog, native_path)
            auth = {"X-SPLINED-CSRF": client.get("/api/status").json()["csrf"]}

            def apply():
                response = client.post("/api/jobs", json={"kind": "index", "payload": {"mode": "incremental"}},
                                       headers=auth)
                self.assertEqual(response.status_code, 200, response.text)
                return self.wait_for_job(response.json()["id"], lambda row: row["state"] in {"done", "failed"})

            with closing(sqlite3.connect(native_path)) as writer:
                writer.execute("BEGIN EXCLUSIVE")
                blocked = apply()
                self.assertEqual(blocked["state"], "done", blocked["error"])
                sync = blocked["result"]["library_sync"]
                self.assertEqual((sync["state"], sync["outstanding"]), ("pending", 1))
                self.assertIn("busy or unavailable", sync["pending"])
                self.assertEqual(client.get("/api/reconciliation/library-review").json(), [])
                with closing(self.db.connect()) as db:
                    self.assertIsNotNone(db.execute("SELECT 1 FROM albums WHERE album_key=?", (record["album_key"],)).fetchone())
                writer.rollback()

            completed = apply()
            self.assertEqual(completed["state"], "done", completed["error"])
            sync = completed["result"]["library_sync"]
            self.assertEqual(sync["evidence"], "Shared Windows SQLite catalog")
            self.assertEqual(sync["retired_albums"], [str(removed)])
            self.assertEqual(client.get("/api/library/changes").json()["outstanding"], 0)
            self.queue = None

        self.assertEqual(hashlib.sha256(native_path.read_bytes()).hexdigest(), native_digest)
        self.assertEqual(list(native_path.parent.iterdir()), [native_path])
        self.assertFalse(storage.path("snapshots").exists())
        with closing(self.db.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tracks WHERE album_key=?", (record["album_key"],)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM cache_history WHERE cache_type='catalog-retirement' AND album_key=?",
                                        (record["album_key"],)).fetchone()[0], 1)

    def test_apply_library_changes_uses_existing_publication_for_add_move_and_remove(self):
        root, anchor, moved, removed, albums, artists, tracks, snapshots, reconciler = self._library_sync_fixture()
        destination = moved.with_name("Moved Album")
        added = anchor.with_name("New Album")
        moved.rename(destination)
        shutil.rmtree(removed)
        self.files[1].unlink()
        added.mkdir()
        shutil.copy2(self.files[0], added / "1.flac")
        base, moving, retiring = (albums[str(path)] for path in (anchor, moved, removed))
        added_id = "mbid:" + str(uuid4())
        published = [base, {**moving, "path": str(destination), "representative_file": str(destination / "1.flac")},
                     {**moving, "album_key": added_id, "album_name": added.name, "path": str(added),
                      "representative_file": str(added / "1.flac"), "musicbrainz_albumid": added_id[5:]}]
        prior_track = tracks[moving["album_key"]][0]
        new_tracks = tracks[base["album_key"]][:1] + [
            {**prior_track, "track_key": str(folder / "1.flac"), "path": str(folder / "1.flac"), "album_key": key}
            for folder, key in ((destination, moving["album_key"]), (added, added_id))
        ]
        retired = [{"album_key": row["album_key"], "album_path": row["path"], "reason": reason,
                    "retired_at": "2099-01-01T00:00:00Z", "splined_version": "3.0.44"}
                   for row, reason in ((moving, "moved"), (retiring, "removed"))]
        audio = FLAC(added / "1.flac")
        audio["album"] = added.name
        audio["musicbrainz_albumid"] = added_id[5:]
        audio["musicbrainz_trackid"] = str(uuid4())
        audio.save()
        self.assertEqual(
            self.services.detect_index_changes()["membership"],
            {"added": 1, "moved": 1, "removed": 2},
        )
        path, digest = self._publish_library_sync_fixture(root, snapshots, artists, published, new_tracks, retired)
        fixture = self.queue.enqueue("index", {"mode": "incremental"})
        result = self.wait_for_job(fixture["id"], lambda row: row["state"] in {"done", "failed"}, timeout=30)
        self.assertEqual(result["state"], "done", result["error"])
        sync = result["result"]["library_sync"]
        self.assertNotIn("pending", sync)
        self.assertEqual(sync["retired_albums"], [str(removed)])
        self.assertEqual(sync["moved_albums"], [str(moved)])
        self.assertEqual(sync["removed_tracks"], 1)
        self.assertEqual(sync["changed_albums"], [str(anchor)])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
        with closing(self.db.connect()) as db:
            self.assertEqual({row[0] for row in db.execute("SELECT path FROM albums")}, {str(anchor), str(added), str(destination)})
            self.assertEqual(db.execute("SELECT category FROM album_category_overrides WHERE album_key=?", (moving["album_key"],)).fetchone()[0], "soundtracks")
            self.assertEqual(db.execute("SELECT track_key FROM tracks WHERE path=?", (str(destination / "1.flac"),)).fetchone()[0], prior_track["track_key"])
            history = db.execute("SELECT payload_json FROM cache_history WHERE album_key=? AND cache_type='catalog-retirement'", (retiring["album_key"],)).fetchone()
            self.assertEqual(json.loads(history[0])["category"]["category"], "soundtracks")
        self.assertEqual(self.services.index_changes(refresh=False)["windows_removed"], 0)
        self.assertEqual(self.services.index_changes(refresh=False)["outstanding"], 0)
        self.assertEqual(library_reviews(reconciler, []), [])

    def test_shared_album_category_and_automatic_are_visible_in_webgui(self):
        catalog = self.services.catalog
        album = self.row["album_key"]
        self.assertEqual(catalog.set_album_category(album, "soundtracks")["library_group"], "soundtracks")

        def choice():
            with closing(self.db.connect()) as db:
                row = db.execute(
                    "SELECT category,updated_by FROM album_category_overrides WHERE album_key=?", (album,),
                ).fetchone()
                return row["category"], row["updated_by"]

        self.assertEqual(choice(), ("soundtracks", "webgui"))
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE album_category_overrides SET category='fallback',updated_by='windows' "
                       "WHERE album_key=?", (album,))
        self.assertEqual(catalog.album(album)["category_override"], "fallback")
        self.assertEqual(catalog.reload_category_overrides(), {album: "fallback"})
        self.assertEqual(catalog.set_album_category(album, "")["library_group"], "artist")
        self.assertEqual(choice(), ("", "webgui"))

        catalog.set_album_category(album, "misc-curated")
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE album_category_overrides SET category='',updated_by='windows' "
                       "WHERE album_key=?", (album,))
        self.assertEqual(catalog.album(album)["category_override"], "")
        self.assertEqual(catalog.album(album)["library_group"], "artist")
        self.assertEqual(catalog.reload_category_overrides(), {})
        self.assertEqual(choice(), ("", "windows"))
        with closing(self.db.connect()) as db, db:
            db.execute(
                "INSERT INTO cache_history(cache_key,cache_type,album_key,action,payload_json,event_at) "
                "SELECT 'catalog-retirement:'||album_key,'catalog-retirement',album_key,'archive',"
                "jsonb_build_object('category',to_jsonb(album_category_overrides))::text,now() "
                "FROM album_category_overrides WHERE album_key=?",
                (album,),
            )
            db.execute("DELETE FROM album_category_overrides WHERE album_key=?", (album,))
            SQLiteReconciler._restore_retired_category(db.raw, album)
        self.assertEqual(choice(), ("", "windows"))

    def test_library_changes_reject_stale_published_track_membership(self):
        root, anchor, _, _, albums, artists, tracks, snapshots, reconciler = self._library_sync_fixture()
        old_track = self.files[1]
        new_track = old_track.with_name("Replacement.flac")
        old_track.rename(new_track)
        # The verified artifact predates this visible filesystem change.
        # A signature by itself cannot make its Track membership current.
        self._publish_library_sync_fixture(
            root, snapshots, artists, list(albums.values()),
            [track for album_tracks in tracks.values() for track in album_tracks], [],
        )
        job = self.queue.enqueue("index", {"mode": "incremental"})
        completed = self.wait_for_job(job["id"], lambda row: row["state"] in {"done", "failed"}, timeout=20)
        self.assertEqual(completed["state"], "done", completed["error"])
        self.assertEqual(completed["result"]["library_sync"]["outstanding"], 1)
        self.assertEqual(completed["result"]["library_sync"]["applied"], 0)
        with closing(self.db.connect()) as db:
            paths = {row[0] for row in db.execute("SELECT path FROM tracks WHERE album_key=?",
                                                  (albums[str(anchor)]["album_key"],))}
        self.assertIn(str(old_track), paths)
        self.assertNotIn(str(new_track), paths)

    def test_library_sync_recovers_only_the_pending_phase_after_server_restart(self):
        root, anchor, _, removed, albums, artists, tracks, snapshots, reconciler = self._library_sync_fixture()
        shutil.rmtree(removed)
        record = albums[str(removed)]
        retained = [album for album in albums.values() if album["album_key"] != record["album_key"]]
        self._publish_library_sync_fixture(
            root, snapshots, artists, retained,
            [track for album in retained for track in tracks[album["album_key"]]],
            [{"album_key": record["album_key"], "album_path": str(removed), "reason": "removed",
              "retired_at": "2099-01-01T00:00:00Z", "splined_version": "3.0.44"}],
        )
        with patch("webgui.jobs.apply_windows_library_changes", side_effect=index_coordinator.GenerationInterrupted):
            first = self.queue.enqueue("index", {"mode": "incremental"})
            self.wait_for_job(first["id"], lambda row: row["progress"].get("local_index_result"))
            duplicate = self.queue.enqueue("index", {"mode": "incremental"})
            self.assertEqual(duplicate["id"], first["id"])
            self.queue.close()
        with patch.object(self.services, "refresh_index", side_effect=AssertionError("local index was already published")):
            self.queue = JobQueue(self.services, reconciler)
            completed = self.wait_for_job(first["id"], lambda row: row["state"] in {"done", "failed"})
        self.assertEqual(completed["state"], "done", completed["error"])
        self.assertEqual(completed["result"]["library_sync"]["retired_albums"], [str(removed)])

    def test_library_changes_never_automatically_retires_a_different_album_at_the_same_path(self):
        root, anchor, _, removed, albums, artists, tracks, snapshots, reconciler = self._library_sync_fixture()
        shutil.rmtree(removed)
        current = albums[str(removed)]
        retained = [album for album in albums.values() if album["album_key"] != current["album_key"]]
        tombstone = {"album_key": "mbid:" + str(uuid4()), "album_path": str(removed),
                     "reason": "removed", "retired_at": "2099-01-01T00:00:00Z", "splined_version": "3.0.44"}
        self._publish_library_sync_fixture(root, snapshots, artists, retained,
                                           [track for album in retained for track in tracks[album["album_key"]]], [tombstone])
        job = self.queue.enqueue("index", {"mode": "incremental"})
        completed = self.wait_for_job(job["id"], lambda row: row["state"] in {"done", "failed"}, timeout=30)
        self.assertEqual(completed["state"], "done", completed["error"])
        self.assertEqual(completed["result"]["library_sync"]["retired_albums"], [])
        self.assertEqual(completed["result"]["library_sync"]["outstanding"], 1)
        pending = library_reviews(reconciler, [])
        self.assertEqual([(item["album_key"], item["review"]["saved"]) for item in pending],
                         [(current["album_key"], False)])
        with closing(self.db.connect()) as db:
            self.assertEqual(db.execute("SELECT path FROM albums WHERE album_key=?", (current["album_key"],)).fetchone()[0], str(removed))
            self.assertEqual(db.execute("SELECT count(*) FROM retired_album_paths").fetchone()[0], 0)

    def test_unavailable_windows_review_is_durable_and_saved_items_retry_automatically(self):
        root, anchor, deferred, removed, albums, artists, tracks, snapshots, reconciler = self._library_sync_fixture()
        destination = deferred.with_name("Deferred Album at Its New Path")
        deferred.rename(destination)
        shutil.rmtree(removed)
        first = self.queue.enqueue("index", {"mode": "incremental"})
        result = self.wait_for_job(first["id"], lambda row: row["state"] in {"done", "failed"}, timeout=20)
        self.assertIn("Published Windows evidence is unavailable", result["result"]["library_sync"]["pending"])
        pending = {item["path"]: item for item in library_reviews(reconciler, [])}
        self.assertEqual(set(pending), {str(deferred), str(removed)})
        for path, action in ((deferred, "save"), (removed, "remove")):
            item = pending[str(path)]
            review_library_removal(reconciler, [], item["album_key"], item["review"]["revision"], action)
        self.assertEqual(self.services.index_changes(refresh=False)["windows_removed"], 0)
        self.assertTrue(library_reviews(reconciler, [])[0]["review"]["saved"])
        self.queue.close()
        self.queue = JobQueue(self.services, reconciler)
        stay = albums[str(anchor)]
        old = albums[str(deferred)]
        self._publish_library_sync_fixture(
            root, snapshots, artists,
            [stay, {**old, "path": str(destination), "representative_file": str(destination / "1.flac")}],
            tracks[stay["album_key"]] + [{**tracks[old["album_key"]][0], "track_key": str(destination / "1.flac"),
                                          "path": str(destination / "1.flac")}],
            [{"album_key": old["album_key"], "album_path": old["path"], "reason": "moved",
              "retired_at": "2099-01-01T00:00:00Z", "splined_version": "3.0.44"}],
        )
        self.queue.enqueue("index-probe", {})
        job = None
        for _ in range(100):
            with closing(self.db.connect()) as db:
                job = db.raw.execute("SELECT id FROM web_jobs WHERE payload->>'deferred_library_review'='true'").fetchone()
            if job:
                break
            time.sleep(0.1)
        self.assertIsNotNone(job)
        result = self.wait_for_job(job["id"], lambda row: row["state"] in {"done", "failed"}, timeout=30)
        self.assertEqual(result["result"]["library_sync"]["moved_albums"], [str(deferred)])
        self.assertEqual(library_reviews(reconciler, []), [])

    def test_library_sync_does_not_retire_records_on_an_empty_disconnected_mount(self):
        root, _, _, _, albums, _, _, _, reconciler = self._library_sync_fixture()
        root.rename(self.root / "offline-media")
        root.mkdir()
        with patch("webgui.library_reconciliation._published_source", side_effect=AssertionError("unverified inventory")):
            job = self.queue.enqueue("index", {"mode": "incremental"})
            result = self.wait_for_job(job["id"], lambda row: row["state"] in {"done", "failed"}, timeout=20)
        self.assertEqual(result["state"], "done", result["error"])
        self.assertIn("inventory is unavailable", result["result"]["library_sync"]["pending"])
        self.assertEqual(library_reviews(reconciler, []), [])
        with closing(self.db.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM albums").fetchone()[0], len(albums))
            self.assertEqual(db.execute("SELECT count(*) FROM retired_album_paths").fetchone()[0], 0)

    def test_library_change_notice_excludes_windows_authoritative_album_deltas(self):
        with closing(self.db.connect()) as db, db:
            mark_windows_authority(
                db.raw,
                "albums",
                self.row["album_key"],
                "fixture-fingerprint",
                "fixture-windows",
            )
        audio = FLAC(self.files[0])
        audio["title"] = "Windows authoritative physical update"
        audio.save()

        changes = self.services.index_changes()

        self.assertEqual(changes["count"], 0)
        self.assertEqual(changes["changed"], 0)
        self.assertEqual(changes["protected"], 1)
        result = self.services.refresh_index(mode="incremental")
        self.assertEqual(result["changed_albums"], 0)

    def test_reconciliation_applies_windows_album_authority_and_is_idempotent(self):
        authoritative_time = "2000-01-01T00:00:00+00:00"
        snapshot = self.root / "cache" / "processed.sqlite"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.db.connect()) as db:
            indexed_tracks = [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM tracks WHERE album_key=? ORDER BY track_key",
                    (self.row["album_key"],),
                )
            ]
        with closing(sqlite3.connect(snapshot)) as source, source:
            source.execute("PRAGMA user_version=2")
            source.execute(
                "CREATE TABLE artists (artist_key TEXT PRIMARY KEY,artist_name TEXT,"
                "primary_path TEXT)"
            )
            source.execute(
                "CREATE TABLE albums (album_key TEXT PRIMARY KEY,artist_key TEXT,"
                "album_name TEXT,path TEXT,processed_at TEXT,selected_source TEXT,updated_at TEXT,"
                "compilation INTEGER,status TEXT,track_count INTEGER,musicbrainz_albumid TEXT)"
            )
            source.execute(
                "INSERT INTO artists VALUES (?,?,?)",
                (
                    self.row["artist_key"],
                    "Test Artist",
                    str(self.root / "music" / "Test Artist"),
                ),
            )
            source.execute(
                "INSERT INTO albums VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    self.row["album_key"],
                    self.row["artist_key"],
                    self.row["album_name"],
                    self.row["path"],
                    authoritative_time,
                    "existing",
                    authoritative_time,
                    1,
                    "processed",
                    int(self.row["track_count"]),
                    self.row["musicbrainz_albumid"],
                ),
            )
            source.execute(
                "INSERT INTO albums VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "source-only-hidden-comp",
                    self.row["artist_key"],
                    "Hidden Windows COMP",
                    str(self.root / "music" / "Various Artists" / "Hidden Windows COMP"),
                    authoritative_time,
                    "embed-queue",
                    authoritative_time,
                    1,
                    "processed",
                    1,
                    "",
                ),
            )
            source.execute(
                "CREATE TABLE tracks (track_key TEXT PRIMARY KEY,album_key TEXT,path TEXT,"
                "title TEXT,artist_name TEXT,musicbrainz_recordingid TEXT,"
                "musicbrainz_artistid TEXT,file_size INTEGER,file_mtime_ns INTEGER,"
                "updated_at TEXT,splined_version TEXT)"
            )
            source.executemany(
                "INSERT INTO tracks VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        row["track_key"],
                        row["album_key"],
                        row["path"],
                        f"Windows Authoritative Track {number}",
                        row["artist_name"],
                        row["musicbrainz_recordingid"],
                        row["musicbrainz_artistid"],
                        row["file_size"],
                        row["file_mtime_ns"],
                        "2099-01-01T00:00:00+00:00",
                        "windows-authority-test",
                    )
                    for number, row in enumerate(indexed_tracks, 1)
                ],
            )

        # Physical media is authoritative for the WebGUI-only embedded count.
        # Leave PostgreSQL deliberately stale so apply must validate the mapped
        # files instead of treating the source's absent counter as zero.
        staged = self.services.stage_album(self.payload())
        self.services.embed_album(staged)
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE albums SET embedded_tracks=0,embedded_validation_status='unknown',"
                "processed_at=NULL,selected_source=NULL,status='unprocessed',updated_at=? "
                "WHERE album_key=?",
                ("2026-01-01T00:00:00+00:00", self.row["album_key"]),
            )

        reconciler = SQLiteReconciler(
            self.db,
            snapshot.parent,
            self.root / "music",
            start_scheduler=False,
            album_validator=self.services.validate_album_embedding,
        )
        try:
            compared = reconciler.compare(
                snapshot,
                str(self.root / "music"),
                str(self.root / "music"),
            )
            self.assertGreaterEqual(compared["safe"], 1)
            self.assertGreaterEqual(compared["conflicts"], 1)
            applied = reconciler.apply(compared["run_id"])
            self.assertEqual(applied["failures"], 0)
            self.assertEqual(applied["attempted"], applied["applied"])
            with closing(self.db.connect()) as db:
                album = db.execute(
                    "SELECT status,selected_source,processed_at,embedded_tracks,track_count,"
                    "embedded_validation_status "
                    "FROM albums WHERE album_key=?",
                    (self.row["album_key"],),
                ).fetchone()
                album_count = db.execute("SELECT count(*) FROM albums").fetchone()[0]
            self.assertEqual(album["status"], "processed")
            self.assertEqual(album["selected_source"], "existing")
            self.assertTrue(album["processed_at"])
            self.assertEqual(album["embedded_tracks"], album["track_count"])
            self.assertEqual(album["embedded_validation_status"], "verified")
            self.assertEqual(applied["album_validation_retries"], 0)
            self.assertEqual(
                applied["album_validations"][0]["album_id"], self.row["album_key"]
            )
            self.assertEqual(album_count, 1)

            with closing(self.db.connect()) as db, db:
                before_refresh = {
                    "artist": dict(
                        db.execute(
                            "SELECT * FROM artists WHERE artist_key=?",
                            (self.row["artist_key"],),
                        ).fetchone()
                    ),
                    "album": dict(
                        db.execute(
                            "SELECT * FROM albums WHERE album_key=?",
                            (self.row["album_key"],),
                        ).fetchone()
                    ),
                    "tracks": [
                        dict(row)
                        for row in db.execute(
                            "SELECT * FROM tracks WHERE album_key=? ORDER BY track_key",
                            (self.row["album_key"],),
                        )
                    ],
                }
                authority_counts = {
                    row["entity_table"]: int(row["count"])
                    for row in db.raw.execute(
                        "SELECT entity_table,count(*) AS count "
                        "FROM catalog_sync_authority GROUP BY entity_table"
                    )
                }
                db.execute(
                    "UPDATE albums SET embedded_validation_status='unknown',"
                    "embedded_validated_at=NULL WHERE album_key=?",
                    (self.row["album_key"],),
                )
            self.assertEqual(authority_counts["artists"], 1)
            self.assertEqual(authority_counts["albums"], 1)
            self.assertEqual(authority_counts["tracks"], len(indexed_tracks))

            # Model a catalog published before the current managed-credit
            # pass. Version 3 must reopen otherwise unchanged Windows-managed
            # tracks once so positional MBID and ID3v2.3 TPE1 corrections are
            # applied.
            with closing(self.db.connect()) as db:
                db.execute(
                    "UPDATE db_maintenance_state SET details_json=? "
                    "WHERE action_name=?",
                    (
                        json.dumps(
                            {
                                "artist_separator_regex": self.cfg["scan"][
                                    "artist_separator_regex"
                                ],
                                "artist_separator_profile": self.cfg["scan"][
                                    "artist_separator_profile"
                                ],
                                "managed_track_credit_refresh": 2,
                            },
                            sort_keys=True,
                        ),
                        "artist-credit-separator",
                    ),
                )

            # Force physical tag and file metadata changes that a normal Full
            # Refresh would otherwise project over reconciled PostgreSQL rows.
            for number, path in enumerate(self.files, 1):
                audio = FLAC(path)
                audio["title"] = f"WebGUI Refresh Track {number}"
                audio["album"] = "WebGUI Refresh Album"
                audio["albumartist"] = "WebGUI Refresh Artist"
                audio["musicbrainz_albumid"] = (
                    "88888888-8888-4888-8888-888888888888"
                )
                audio["musicbrainz_artistid"] = (
                    "99999999-9999-4999-8999-999999999999"
                )
                audio.save()

            refreshed = self.services.refresh_index(mode="full")
            self.assertEqual(refreshed["removed_albums"], 0)
            self.assertEqual(refreshed["deferred_albums"], 0)
            self.assertGreaterEqual(refreshed["windows_managed_albums"], 1)
            validation = self.services.validate_album_embedding(
                self.row["album_key"]
            )
            self.assertEqual(validation["status"], "verified")

            with closing(self.db.connect()) as db:
                after_refresh = {
                    "artist": dict(
                        db.execute(
                            "SELECT * FROM artists WHERE artist_key=?",
                            (self.row["artist_key"],),
                        ).fetchone()
                    ),
                    "album": dict(
                        db.execute(
                            "SELECT * FROM albums WHERE album_key=?",
                            (self.row["album_key"],),
                        ).fetchone()
                    ),
                    "tracks": [
                        dict(row)
                        for row in db.execute(
                            "SELECT * FROM tracks WHERE album_key=? ORDER BY track_key",
                            (self.row["album_key"],),
                        )
                    ],
                }
            for table, singular in (
                ("artists", "artist"),
                ("albums", "album"),
            ):
                self.assertEqual(
                    {
                        name: before_refresh[singular][name]
                        for name in WINDOWS_SYNCHRONIZED_FIELDS[table]
                    },
                    {
                        name: after_refresh[singular][name]
                        for name in WINDOWS_SYNCHRONIZED_FIELDS[table]
                    },
                )
            # A deliberate Full Refresh may revalidate file-derived fields on
            # an existing matched track.  It must not change track identity,
            # Album membership, paths, or create/remove Windows-owned rows.
            self.assertEqual(
                [
                    {
                        name: row[name]
                        for name in ("track_key", "album_key", "path")
                    }
                    for row in before_refresh["tracks"]
                ],
                [
                    {
                        name: row[name]
                        for name in ("track_key", "album_key", "path")
                    }
                    for row in after_refresh["tracks"]
                ],
            )
            self.assertEqual(
                [row["title"] for row in after_refresh["tracks"]],
                ["WebGUI Refresh Track 1", "WebGUI Refresh Track 2"],
            )
            self.assertTrue(
                all(
                    row["musicbrainz_artistid"]
                    == "99999999-9999-4999-8999-999999999999"
                    for row in after_refresh["tracks"]
                )
            )
            self.assertEqual(
                after_refresh["album"]["embedded_validation_status"], "verified"
            )
            with closing(self.db.connect()) as db:
                marker = db.execute(
                    "SELECT details_json FROM db_maintenance_state "
                    "WHERE action_name=?",
                    ("artist-credit-separator",),
                ).fetchone()
            self.assertEqual(
                json.loads(marker["details_json"])["managed_track_credit_refresh"],
                5,
            )

            repeated = reconciler.compare(
                snapshot,
                str(self.root / "music"),
                str(self.root / "music"),
            )
            # The explicit filesystem refresh exposed two newer physical-tag
            # projections, so the older authoritative SQLite snapshot now has
            # one safe track correction per file. Applying that snapshot must
            # still win, which preserves Windows catalog authority.
            self.assertEqual(repeated["safe"], len(before_refresh["tracks"]))
            self.assertEqual(repeated["conflicts"], 1)
            repeated_apply = reconciler.apply(repeated["run_id"])
            self.assertEqual(
                repeated_apply["attempted"], len(before_refresh["tracks"])
            )
            self.assertEqual(
                repeated_apply["applied"], len(before_refresh["tracks"])
            )
            self.assertEqual(repeated_apply["failures"], 0)
            with closing(self.db.connect()) as db:
                restored_titles = [
                    row["title"]
                    for row in db.execute(
                        "SELECT title FROM tracks WHERE album_key=? ORDER BY track_key",
                        (self.row["album_key"],),
                    )
                ]
            self.assertEqual(
                restored_titles,
                [row["title"] for row in before_refresh["tracks"]],
            )

            settings = reconciler.save_settings({
                "enabled": False,
                "auto_apply_safe": False,
                "startup_mode": "compare",
                "interval_minutes": 1440,
                "source_path": str(snapshot),
                "source_root": str(self.root / "music"),
                "target_root": str(self.root / "music"),
            })
            self.assertEqual(settings["startup_mode"], "compare")

            with closing(self.db.connect()) as db, db:
                db.raw.execute(
                    "INSERT INTO web_jobs(id,kind,state,payload) VALUES(%s,%s,%s,%s)",
                    ("busy-album", "embed-album", "running", Jsonb({})),
                )
            try:
                with self.assertRaisesRegex(RuntimeError, "deferred while Album processing"):
                    reconciler.compare(
                        snapshot,
                        str(self.root / "music"),
                        str(self.root / "music"),
                    )
                with self.assertRaisesRegex(RuntimeError, "deferred while Album processing"):
                    reconciler.apply(repeated["run_id"])
            finally:
                with closing(self.db.connect()) as db, db:
                    db.raw.execute("DELETE FROM web_jobs WHERE id=%s", ("busy-album",))

            # The saved startup radio is operational, not merely persisted:
            # it runs one comparison after restart and leaves apply disabled
            # for Compare-only mode.
            reconciler.close()
            startup_reconciler = SQLiteReconciler(
                self.db,
                snapshot.parent,
                self.root / "music",
                start_scheduler=True,
            )
            try:
                deadline = time.monotonic() + 8
                startup_run = None
                while time.monotonic() < deadline:
                    candidate = startup_reconciler.history(limit=1)["last_run"]
                    if candidate and candidate["run_id"] != repeated["run_id"]:
                        startup_run = candidate
                        break
                    time.sleep(0.1)
                self.assertIsNotNone(startup_run)
                self.assertEqual(startup_run["trigger"], "startup")
                self.assertEqual(startup_run["status"], "compared")
                self.assertEqual(startup_run["applied"], 0)
            finally:
                startup_reconciler.close()
        finally:
            reconciler.close()

    def test_snapshot_purge_retires_only_verified_records_and_rejects_stale_approval(self):
        music = self.root / "music"
        snapshot = self.root / "cache" / "complete.sqlite"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        episode = datetime.now(timezone.utc).replace(microsecond=0)
        published = (episode - timedelta(minutes=1)).isoformat()
        old = (episode - timedelta(hours=1)).isoformat()
        schema_sql = (Path(__file__).parents[4] / "schema/media.sql").read_text(encoding="utf-8")
        with closing(self.db.connect()) as pg, pg:
            native = {
                table: [dict(row) for row in pg.raw.execute("SELECT * FROM " + table)]
                for table in ("artists", "albums", "tracks", "cache_entries")
            }
            album, track = native["albums"][0], native["tracks"][0]
            artist_dir = Path(album["path"]).parent
            old_paths = {name: str(artist_dir / name) for name in ("Retired", "Protected", "Unresolved", "WebGUI")}
            for name, path in old_paths.items():
                SQLiteReconciler._insert(pg.raw, "albums", {
                    **album, "album_key": name, "path": path, "album_name": name,
                    "created_at": old, "updated_at": old, "last_seen_at": old, "track_count": 0, "processed_at": None,
                })
            obsolete = str(Path(album["path"]) / "obsolete.flac")
            retired_track = str(Path(old_paths["Retired"]) / "archived.flac")
            for key, owner, path in (("obsolete-track", album["album_key"], obsolete),
                                     ("retired-track", "Retired", retired_track)):
                SQLiteReconciler._insert(pg.raw, "tracks", {
                    **track, "track_key": key, "path": path, "album_key": owner, "updated_at": old,
                })
                mark_windows_authority(pg.raw, "tracks", key, "previous", "previous")
                SQLiteReconciler._insert(pg.raw, "cache_entries", {
                    "cache_key": "art004:track:" + key, "cache_type": "art004-track", "album_key": owner,
                    "payload_json": "{}", "created_at": old, "updated_at": old,
                })
            for key in ("Retired", "Protected", "Unresolved", album["album_key"]):
                mark_windows_authority(pg.raw, "albums", key, "previous", "previous")
            mark_windows_authority(pg.raw, "artists", album["artist_key"], "previous", "previous")
            pg.raw.execute("UPDATE albums SET track_count=1 WHERE album_key='Retired'")
            pg.raw.execute("UPDATE albums SET track_count=track_count+1 WHERE album_key=%s", (album["album_key"],))
            pg.raw.execute("INSERT INTO album_category_overrides(album_key,category) VALUES('Protected','fallback')")
            pg.raw.execute(
                "INSERT INTO cache_entries(cache_key,cache_type,album_key,payload_json,created_at,updated_at) "
                "VALUES('art004:track:orphan','art004-track',%s,'{}',%s,%s)",
                (album["album_key"], old, old),
            )
            pg.raw.execute(
                "INSERT INTO cache_history(cache_key,cache_type,album_key,action,payload_json,event_at) "
                "VALUES('fixture-history','processing','Protected','save','{}',%s)", (old,),
            )

        with closing(sqlite3.connect(snapshot)) as sqlite, sqlite:
            sqlite.executescript(schema_sql)
            sqlite.execute("PRAGMA user_version=3")
            for table, rows in native.items():
                columns = {column[1] for column in sqlite.execute("PRAGMA table_info(" + table + ")")}
                for row in rows:
                    names = [key for key in row if key in columns]
                    sqlite.execute(f"INSERT INTO {table} ({','.join(names)}) VALUES ({','.join('?' for _ in names)})",
                                   [row[key] for key in names])
            sqlite.execute("INSERT INTO picker_inventory VALUES('splined-media-library',?,'[]',?,'3.0.46')",
                           (json.dumps({"library_root": str(music)}), published))
            sqlite.execute(
                "INSERT INTO catalog_generations(generation_id,mode,state,library_root,owner_token,lease_expires_at,"
                "discovered_albums,completed_albums,created_at,updated_at,published_at) "
                "VALUES('windows','full','published',?,'owner',?,1,1,?,?,?)",
                (str(music), published, published, published, published),
            )
            sqlite.execute(
                "INSERT INTO catalog_index_state(singleton,active_generation_id,catalog_state,updated_at) "
                "VALUES(1,'windows','ready',?)", (published,),
            )
            sqlite.execute(
                "INSERT INTO catalog_generation_albums(generation_id,album_path,scan_token,inventory_signature,"
                "track_count,disposition,completed_at) VALUES('windows',?,'scan','fixture',?,'changed',?)",
                (album["path"], len(native["tracks"]), published),
            )
            for key in ("Retired", "Protected"):
                sqlite.execute("INSERT INTO retired_album_paths VALUES(?,?,'removed',?,'3.0.46')",
                               (key, old_paths[key], published))

        sidecar = snapshot.with_name(snapshot.name + ".snapshot.json")
        metadata = {
            "format": "SPLINED-WINDOWS-SQLITE-SNAPSHOT", "version": 1, "producer": "SPLINED Windows",
            "created_utc": str(int(episode.timestamp())), "schema_version": 3, "library_root": str(music),
            "snapshot_filename": snapshot.name, "size_bytes": snapshot.stat().st_size,
            "sha256": hashlib.sha256(snapshot.read_bytes()).hexdigest(), "quick_check": "ok",
        }
        sidecar.write_text(json.dumps(metadata), encoding="utf-8")
        request = {"source_path": str(snapshot), "source_root": str(music), "target_root": str(music)}
        reconciler = SQLiteReconciler(self.db, snapshot.parent, music, start_scheduler=False)
        self.addCleanup(reconciler.close)
        preview = preview_postgres_only(reconciler, request)
        self.assertEqual({(row["kind"],row["key"]) for row in preview["verified"]},
                         {("album","Retired"),("track","obsolete-track"),("cache","art004:track:orphan")})
        self.assertEqual({row["key"] for row in preview["protected"]}, {"Protected", "WebGUI"})
        self.assertEqual({row["key"] for row in preview["unresolved"]}, {"Unresolved"})
        with self.assertRaisesRegex(ValueError, "Confirm the exact number"):
            preview_postgres_only(reconciler, {**request, "revision": preview["revision"]}, apply=True)
        Path(obsolete).touch()
        with self.assertRaisesRegex(ValueError, "expired or changed"):
            preview_postgres_only(reconciler, {
                **request, "revision": preview["revision"], "confirmation": "PURGE 3 VERIFIED RECORDS",
            }, apply=True)
        Path(obsolete).unlink()
        with closing(self.db.connect()) as pg, pg:
            pg.raw.execute("UPDATE tracks SET title='New revision' WHERE track_key='obsolete-track'")
        with self.assertRaisesRegex(ValueError, "expired or changed"):
            preview_postgres_only(reconciler, {
                **request, "revision": preview["revision"], "confirmation": "PURGE 3 VERIFIED RECORDS",
            }, apply=True)
        preview = preview_postgres_only(reconciler, request)
        result = preview_postgres_only(reconciler, {
            **request, "revision": preview["revision"], "confirmation": "PURGE 3 VERIFIED RECORDS",
        }, apply=True)
        self.assertEqual(result["retired"], {"album": 1, "track": 1, "cache": 1, "tracks_with_albums": 1})
        self.assertFalse(preview_postgres_only(reconciler, request)["verified"])
        with closing(self.db.connect()) as pg, pg:
            self.assertEqual(pg.raw.execute("SELECT count(*) AS n FROM tracks").fetchone()["n"], len(native["tracks"]))
            self.assertEqual(pg.raw.execute("SELECT count(*) AS n FROM cache_history WHERE cache_type='catalog-retirement'").fetchone()["n"], 3)
            self.assertEqual(pg.raw.execute("SELECT category FROM album_category_overrides WHERE album_key='Protected'").fetchone()["category"], "fallback")
            self.assertIsNotNone(pg.raw.execute("SELECT 1 FROM cache_history WHERE cache_key='fixture-history'").fetchone())
        compared = reconciler.compare(snapshot, str(music), str(music))
        self.assertEqual((compared["safe"], compared["conflicts"]), (0, 0))
        self.assertEqual(reconciler.compare(snapshot, str(music), str(music))["safe"], 0)
        with closing(sqlite3.connect(snapshot)) as broken, broken:
            broken.execute("UPDATE catalog_generation_albums SET track_count=1")
        metadata.update(size_bytes=snapshot.stat().st_size, sha256=hashlib.sha256(snapshot.read_bytes()).hexdigest())
        sidecar.write_text(json.dumps(metadata), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "inventory disagrees"):
            preview_postgres_only(reconciler, request)
        metadata["created_utc"] = str(int((episode - timedelta(days=2)).timestamp()))
        sidecar.write_text(json.dumps(metadata), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "last 24 hours"):
            preview_postgres_only(reconciler, request)

    def _write_catalog_snapshot(self, snapshot):
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.db.connect()) as db:
            source_rows = {
                "artists": [
                    dict(
                        db.execute(
                            "SELECT * FROM artists WHERE artist_key=?",
                            (self.row["artist_key"],),
                        ).fetchone()
                    )
                ],
                "albums": [
                    dict(
                        db.execute(
                            "SELECT * FROM albums WHERE album_key=?",
                            (self.row["album_key"],),
                        ).fetchone()
                    )
                ],
                "tracks": [
                    dict(row)
                    for row in db.execute(
                        "SELECT * FROM tracks WHERE album_key=? ORDER BY track_key",
                        (self.row["album_key"],),
                    )
                ],
            }

        schema_sql = (
            Path(__file__).parents[4] / "schema" / "media.sql"
        ).read_text(encoding="utf-8")
        with closing(sqlite3.connect(snapshot)) as source, source:
            source.executescript(schema_sql)
            source.execute("PRAGMA user_version=2")
            for table, rows in source_rows.items():
                sqlite_columns = {
                    str(row[1])
                    for row in source.execute(f'PRAGMA table_info("{table}")')
                }
                names = [name for name in rows[0] if name in sqlite_columns]
                placeholders = ",".join("?" for _ in names)
                source.executemany(
                    f'INSERT INTO "{table}" ({",".join(names)}) VALUES ({placeholders})',
                    [[row.get(name) for name in names] for row in rows],
                )

    def test_reconciliation_populates_empty_catalog_with_accounted_controlled_inserts(self):
        snapshot = self.root / "cache" / "empty-target-source.sqlite"
        self._write_catalog_snapshot(snapshot)
        with closing(self.db.connect()) as db, db:
            db.raw.execute("TRUNCATE artists,albums,tracks CASCADE")

        audit_events = []

        def audit(action, subject, details, **fields):
            audit_events.append({"action": action, "details": details, **fields})

        reconciler = SQLiteReconciler(
            self.db,
            snapshot.parent,
            self.root / "music",
            audit=audit,
            start_scheduler=False,
        )
        try:
            compared = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(compared["differences"], 4)
            self.assertEqual(compared["safe"], 4)
            self.assertEqual(compared["conflicts"], 0)
            self.assertEqual(compared["tables"]["artists"]["inserts"], 1)
            self.assertEqual(compared["tables"]["albums"]["inserts"], 1)
            self.assertEqual(compared["tables"]["tracks"]["inserts"], 2)
            self.assertEqual(compared["tables"]["tracks"]["rejected"], 0)

            completed_event = next(
                event
                for event in audit_events
                if event.get("stage") == "compare"
                and event.get("request_status") == "completed"
            )
            self.assertEqual(
                completed_event["details"]["tables"]["tracks"]["safe"], 2
            )

            applied = reconciler.apply(compared["run_id"])
            self.assertEqual(applied["attempted"], 4)
            self.assertEqual(applied["applied"], 4)
            self.assertEqual(applied["failures"], 0)
            self.assertEqual(applied["tables"]["tracks"]["applied"], 2)
            with closing(self.db.connect()) as db:
                counts = {
                    table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                    for table in ("artists", "albums", "tracks")
                }
                stored_counts = db.execute(
                    "SELECT table_counts FROM sqlite_reconciliation_runs WHERE run_id=?",
                    (compared["run_id"],),
                ).fetchone()["table_counts"]
            self.assertEqual(counts, {"artists": 1, "albums": 1, "tracks": 2})
            self.assertEqual(stored_counts["artists"]["applied"], 1)

            repeated = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(repeated["differences"], 0)
            self.assertEqual(reconciler.apply(repeated["run_id"])["attempted"], 0)
        finally:
            reconciler.close()

    def test_catalog_import_maps_windows_paths_and_preserves_ordered_track_credits(self):
        snapshot = self.root / "mounted-snapshot" / "windows-v3.sqlite"
        self._write_catalog_snapshot(snapshot)
        windows_root = r"X:\Music"
        with closing(sqlite3.connect(snapshot)) as source, source:
            source.execute("PRAGMA user_version=3")
            source.execute(
                "INSERT INTO picker_inventory VALUES(?,?,?,?,?)",
                ("splined-media-library", json.dumps({"library_root": windows_root}), "[]",
                 "2026-12-10T00:00:00Z", "3.0.46"),
            )
            for table, names in (
                ("artists", ("primary_path",)),
                ("albums", ("path", "representative_file", "cover_path")),
                ("tracks", ("path",)),
            ):
                for column in names:
                    for row_id, original in source.execute(
                        f"SELECT rowid, {column} FROM {table} WHERE {column} <> ''"
                    ).fetchall():
                        relative = Path(original).relative_to(self.root / "music")
                        windows_path = windows_root + "\\" + "\\".join(relative.parts)
                        source.execute(f"UPDATE {table} SET {column}=? WHERE rowid=?", (windows_path, row_id))
            source.execute("UPDATE tracks SET artist_name=?", ("Test Artist\0Guest Artist",))
        original = snapshot.read_bytes()

        app = create_app(self.config, self.url, token="", start_worker=False)
        with TestClient(app) as client:
            client.headers["X-Splined-CSRF"] = client.get("/api/status").json()["csrf"]
            route, payload = "/api/catalog/import", {"path": str(snapshot)}
            refused = client.post(route, json=payload)
            self.assertEqual(refused.status_code, 400, refused.text)
            self.assertIn("must be empty", refused.text)
            self.db.reset_application_data()  # The dedicated schema created for this test.

            original_insert = SQLiteReconciler._insert

            def reject_track(raw, table, row):
                if table == "tracks":
                    raise ValueError("fixture insert interruption")
                return original_insert(raw, table, row)

            with patch.object(SQLiteReconciler, "_insert", staticmethod(reject_track)):
                failed = client.post(route, json=payload)
            self.assertEqual(failed.status_code, 400, failed.text)
            self.assertIn("could not be applied atomically", failed.text)
            with closing(self.db.connect()) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM albums").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM artists").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM catalog_sync_authority").fetchone()[0], 0)

            imported = client.post(route, json=payload)
            self.assertEqual(imported.status_code, 200, imported.text)
            result = imported.json()
            self.assertEqual((result["artists"], result["albums"], result["tracks"], result["conflicts"]), (1, 1, 2, 0))
            artists = client.get("/api/artists")
            self.assertEqual(artists.status_code, 200, artists.text)
            self.assertIn("Test Artist", {artist["name"] for artist in artists.json()})
            self.assertEqual(client.post(route, json=payload).status_code, 400)
        with closing(self.db.connect()) as db:
            rows = db.execute("SELECT path,artist_name FROM tracks ORDER BY path").fetchall()
            self.assertEqual([row["path"] for row in rows], sorted(str(path) for path in self.files))
            for row in rows:
                self.assertEqual(explicit_artist_credits(row["artist_name"]), ("Test Artist", "Guest Artist"))
            self.assertEqual(db.execute("SELECT count(*) FROM catalog_sync_authority WHERE authority='windows'").fetchone()[0], 4)
        self.assertEqual(snapshot.read_bytes(), original)

    def test_reconciliation_complete_snapshots_preserve_prior_rows_across_one_album_change(self):
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE artists SET splined_version='2.9.0'")
            db.execute("UPDATE albums SET splined_version='2.9.0'")
            persisted = {
                "artists": [
                    dict(
                        db.execute(
                            "SELECT * FROM artists WHERE artist_key=?",
                            (self.row["artist_key"],),
                        ).fetchone()
                    )
                ],
                "albums": [
                    dict(
                        db.execute(
                            "SELECT * FROM albums WHERE album_key=?",
                            (self.row["album_key"],),
                        ).fetchone()
                    )
                ],
                "tracks": [
                    dict(row)
                    for row in db.execute(
                        "SELECT * FROM tracks WHERE album_key=? ORDER BY track_key",
                        (self.row["album_key"],),
                    )
                ],
            }

        schema_sql = (
            Path(__file__).parents[4] / "schema" / "media.sql"
        ).read_text(encoding="utf-8")

        def write_snapshot(path, *, version=2, processed=False):
            rows = {
                table: [dict(row) for row in values]
                for table, values in persisted.items()
            }
            if processed:
                timestamp = "2099-02-01T00:00:00+00:00"
                rows["artists"][0].update(updated_at=timestamp, splined_version=core.VERSION)
                rows["albums"][0].update(
                    processed_at=timestamp,
                    selected_source="embed-queue",
                    cover_found=1,
                    cover_path=str(
                        self.root
                        / "music"
                        / "Test Artist"
                        / "Test Album"
                        / "cover.jpg"
                    ),
                    bypassed=0,
                    timeout_until=None,
                    updated_at=timestamp,
                    splined_version=core.VERSION,
                )
            with closing(sqlite3.connect(path)) as source, source:
                source.executescript(schema_sql)
                source.execute(f"PRAGMA user_version={version}")
                for table, values in rows.items():
                    sqlite_columns = {
                        str(row[1])
                        for row in source.execute(f'PRAGMA table_info("{table}")')
                    }
                    names = [name for name in values[0] if name in sqlite_columns]
                    placeholders = ",".join("?" for _ in names)
                    source.executemany(
                        f'INSERT INTO "{table}" ({",".join(names)}) VALUES ({placeholders})',
                        [[row.get(name) for name in names] for row in values],
                    )

        snapshot_a = self.root / "cache" / "complete-before.sqlite"
        snapshot_b = self.root / "cache" / "complete-after.sqlite"
        snapshot_a.parent.mkdir(parents=True, exist_ok=True)
        write_snapshot(snapshot_a)
        write_snapshot(snapshot_b, version=3, processed=True)
        snapshot_bytes = snapshot_b.read_bytes()

        reconciler = SQLiteReconciler(
            self.db,
            snapshot_a.parent,
            self.root / "music",
            start_scheduler=False,
        )
        try:
            before = reconciler.compare(
                snapshot_a, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(before["differences"], 0)
            self.assertEqual(before["conflicts"], 0)

            after = reconciler.compare(
                snapshot_b, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(after["safe"], 1)
            self.assertEqual(after["conflicts"], 0)
            self.assertEqual(after["tables"]["artists"]["informational"], 1)
            self.assertEqual(after["tables"]["artists"]["updates"], 0)
            self.assertEqual(after["tables"]["albums"]["updates"], 1)

            applied = reconciler.apply(after["run_id"])
            self.assertEqual(applied["attempted"], 1)
            self.assertEqual(applied["applied"], 1)
            self.assertEqual(applied["failures"], 0)
            self.assertEqual(snapshot_b.read_bytes(), snapshot_bytes)
            self.assertEqual(self.db.upgrade_status(core.VERSION)["catalog_older_major_records"], 1)
            with closing(self.db.connect()) as db:
                album = db.execute(
                    "SELECT processed_at,selected_source,cover_found,cover_path "
                    "FROM albums WHERE album_key=?",
                    (self.row["album_key"],),
                ).fetchone()
                self.assertEqual(
                    db.execute(
                        "SELECT count(*) FROM tracks WHERE album_key=?",
                        (self.row["album_key"],),
                    ).fetchone()[0],
                    len(persisted["tracks"]),
                )
            self.assertTrue(album["processed_at"])
            self.assertEqual(album["selected_source"], "embed-queue")
            self.assertEqual(album["cover_found"], 1)
            self.assertTrue(album["cover_path"])

            repeated = reconciler.compare(
                snapshot_b, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(repeated["differences"], 0)
            self.assertEqual(reconciler.apply(repeated["run_id"])["attempted"], 0)

            unsupported = self.root / "cache" / "future-schema.sqlite"
            write_snapshot(unsupported, version=4)
            with self.assertRaisesRegex(ValueError, "SQLite schema v4 is incompatible"):
                reconciler.compare(unsupported, str(self.root / "music"), str(self.root / "music"))
            failed = reconciler.history()["last_run"]
            self.assertEqual(failed["status"], "failed")
            self.assertIn("reconciliation supports v2 or v3", failed["error"])
            self.assertEqual(failed["applied"], 0)
        finally:
            reconciler.close()

    def test_reconciliation_older_windows_fields_override_without_erasing_postgresql_only_fields(self):
        snapshot = self.root / "cache" / "windows-authority.sqlite"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.db.connect()) as db:
            artist = db.execute(
                "SELECT artist_key,artist_name,primary_path FROM artists WHERE artist_key=?",
                (self.row["artist_key"],),
            ).fetchone()
            album = db.execute(
                "SELECT album_key,artist_key,album_name,path FROM albums WHERE album_key=?",
                (self.row["album_key"],),
            ).fetchone()
        with closing(sqlite3.connect(snapshot)) as source, source:
            source.execute("PRAGMA user_version=2")
            source.execute(
                "CREATE TABLE artists (artist_key TEXT PRIMARY KEY,artist_name TEXT,primary_path TEXT)"
            )
            source.execute(
                "CREATE TABLE albums (album_key TEXT PRIMARY KEY,artist_key TEXT,"
                "album_name TEXT,path TEXT,release_year TEXT,updated_at TEXT,"
                "timeout_until TEXT)"
            )
            source.execute(
                "INSERT INTO artists VALUES (?,?,?)",
                (artist["artist_key"], artist["artist_name"], artist["primary_path"]),
            )
            source.execute(
                "INSERT INTO albums VALUES (?,?,?,?,?,?,?)",
                (
                    album["album_key"],
                    album["artist_key"],
                    album["album_name"],
                    album["path"],
                    "1999",
                    "2000-01-01T00:00:00+00:00",
                    "2001-01-01T00:00:00+00:00",
                ),
            )
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE albums SET release_year='2001',updated_at=?,timeout_until=NULL,embedded_tracks=1,"
                "embedded_validation_status='retry',embedded_validated_at=? "
                "WHERE album_key=?",
                (
                    "2099-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                    self.row["album_key"],
                ),
            )

        reconciler = SQLiteReconciler(
            self.db, snapshot.parent, self.root / "music", start_scheduler=False
        )
        try:
            compared = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(compared["safe"], 1)
            self.assertEqual(compared["conflicts"], 0)
            applied = reconciler.apply(compared["run_id"])
            self.assertEqual(applied["failures"], 0)
            with closing(self.db.connect()) as db:
                saved = db.execute(
                    "SELECT release_year,updated_at,timeout_until,embedded_tracks,"
                    "embedded_validation_status,embedded_validated_at "
                    "FROM albums WHERE album_key=?",
                    (self.row["album_key"],),
                ).fetchone()
            self.assertEqual(saved["release_year"], "1999")
            self.assertEqual(saved["updated_at"], "2000-01-01T00:00:00+00:00")
            self.assertEqual(saved["timeout_until"], "2001-01-01T00:00:00+00:00")
            self.assertEqual(saved["embedded_tracks"], 1)
            self.assertEqual(saved["embedded_validation_status"], "retry")
            self.assertEqual(
                saved["embedded_validated_at"].astimezone(timezone.utc).isoformat(),
                "2026-01-01T00:00:00+00:00",
            )
            repeated = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(repeated["differences"], 0)
        finally:
            reconciler.close()

    def test_reconciliation_apply_audit_identifies_failed_table_key_and_error(self):
        snapshot = self.root / "cache" / "stale-target.sqlite"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.db.connect()) as db:
            artist = db.execute(
                "SELECT artist_key,artist_name,primary_path FROM artists WHERE artist_key=?",
                (self.row["artist_key"],),
            ).fetchone()
            album = db.execute(
                "SELECT album_key,artist_key,album_name,path FROM albums WHERE album_key=?",
                (self.row["album_key"],),
            ).fetchone()
        with closing(sqlite3.connect(snapshot)) as source, source:
            source.execute("PRAGMA user_version=2")
            source.execute(
                "CREATE TABLE artists (artist_key TEXT PRIMARY KEY,artist_name TEXT,primary_path TEXT)"
            )
            source.execute(
                "CREATE TABLE albums (album_key TEXT PRIMARY KEY,artist_key TEXT,"
                "album_name TEXT,path TEXT,release_year TEXT)"
            )
            source.execute(
                "INSERT INTO artists VALUES (?,?,?)",
                (artist["artist_key"], artist["artist_name"], artist["primary_path"]),
            )
            source.execute(
                "INSERT INTO albums VALUES (?,?,?,?,?)",
                (
                    album["album_key"],
                    album["artist_key"],
                    album["album_name"],
                    album["path"],
                    "1999",
                ),
            )

        audit_events = []

        def audit(action, subject, details, **fields):
            audit_events.append({"action": action, "details": details, **fields})

        reconciler = SQLiteReconciler(
            self.db,
            snapshot.parent,
            self.root / "music",
            audit=audit,
            start_scheduler=False,
        )
        try:
            compared = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(compared["safe"], 1)
            with closing(self.db.connect()) as db, db:
                db.execute(
                    "UPDATE albums SET release_year='changed-after-compare' WHERE album_key=?",
                    (self.row["album_key"],),
                )
            applied = reconciler.apply(compared["run_id"])
            self.assertEqual(applied["attempted"], 1)
            self.assertEqual(applied["applied"], 0)
            self.assertEqual(applied["failures"], 1)
            self.assertEqual(applied["tables"]["albums"]["apply_failed"], 1)
            self.assertEqual(applied["failure_details"][0]["table"], "albums")
            self.assertIn(
                self.row["album_key"], applied["failure_details"][0]["entity_key"]
            )
            self.assertIn(
                "state changed", applied["failure_details"][0]["error"].lower()
            )
            failed_event = next(
                event
                for event in audit_events
                if event.get("stage") == "apply-safe"
            )
            self.assertEqual(
                failed_event["details"]["failure_details"][0]["table"], "albums"
            )
            with closing(self.db.connect()) as db:
                difference = db.execute(
                    "SELECT resolution,application_outcome,error FROM salite_diff "
                    "WHERE last_run_id=? AND entity_table='albums'",
                    (compared["run_id"],),
                ).fetchone()
            self.assertEqual(difference["resolution"], "skipped")
            self.assertEqual(difference["application_outcome"], "failed")
            self.assertIn("state changed", difference["error"].lower())
        finally:
            reconciler.close()

    def test_reconciliation_advances_legacy_cache_history_identity_before_insert(self):
        snapshot = self.root / "cache" / "cache-history.sqlite"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(snapshot)) as source, source:
            source.execute("PRAGMA user_version=2")
            source.execute("CREATE TABLE artists (artist_key TEXT PRIMARY KEY)")
            source.execute("CREATE TABLE albums (album_key TEXT PRIMARY KEY)")
            source.execute(
                "CREATE TABLE cache_history (history_id INTEGER PRIMARY KEY,"
                "cache_key TEXT,cache_type TEXT,album_key TEXT,action TEXT,"
                "payload_json TEXT,splined_version TEXT,event_at TEXT)"
            )
            source.execute(
                "INSERT INTO cache_history VALUES (2,'source','test',NULL,"
                "'processed','{}','windows','2026-01-02T00:00:00Z')"
            )
        with closing(self.db.connect()) as db, db:
            db.raw.execute(
                "INSERT INTO cache_history(history_id,cache_key,cache_type,album_key,"
                "action,payload_json,splined_version,event_at) OVERRIDING SYSTEM VALUE "
                "VALUES(1,'existing','test',NULL,'processed','{}','postgres',"
                "'2026-01-01T00:00:00Z')"
            )

        reconciler = SQLiteReconciler(
            self.db, snapshot.parent, self.root / "music", start_scheduler=False
        )
        try:
            compared = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(compared["safe"], 1)
            applied = reconciler.apply(compared["run_id"])
            self.assertEqual(applied["failures"], 0)
            self.assertEqual(applied["applied"], 1)
            with closing(self.db.connect()) as db:
                rows = db.execute(
                    "SELECT history_id,cache_key FROM cache_history ORDER BY history_id"
                ).fetchall()
            self.assertEqual(
                [(row["history_id"], row["cache_key"]) for row in rows],
                [(1, "existing"), (2, "source")],
            )
        finally:
            reconciler.close()

    def test_reconciliation_normalizes_windows_nul_multivalue_text_before_jsonb(self):
        newer = "2099-01-01T00:00:00+00:00"
        with closing(self.db.connect()) as db:
            artist = db.execute(
                "SELECT artist_key,artist_name,musicbrainz_artistid,primary_path "
                "FROM artists WHERE artist_key=?",
                (self.row["artist_key"],),
            ).fetchone()

        snapshot = self.root / "cache" / "nul-multivalue.sqlite"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        guest_mbid = "77777777-7777-4777-8777-777777777777"
        with closing(sqlite3.connect(snapshot)) as source, source:
            source.execute("PRAGMA user_version=2")
            source.execute(
                "CREATE TABLE artists (artist_key TEXT PRIMARY KEY,artist_name TEXT,"
                "musicbrainz_artistid TEXT,primary_path TEXT,updated_at TEXT)"
            )
            source.execute("CREATE TABLE albums (album_key TEXT PRIMARY KEY)")
            source.execute(
                "INSERT INTO artists VALUES (?,?,?,?,?)",
                (
                    artist["artist_key"],
                    artist["artist_name"] + "\0Guest Artist",
                    artist["musicbrainz_artistid"] + "\0" + guest_mbid,
                    artist["primary_path"],
                    newer,
                ),
            )

        reconciler = SQLiteReconciler(
            self.db, snapshot.parent, self.root / "music", start_scheduler=False
        )
        try:
            compared = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(compared["safe"], 1)
            self.assertEqual(compared["conflicts"], 0)
            with closing(self.db.connect()) as db:
                difference = db.execute(
                    "SELECT source_value FROM salite_diff WHERE last_run_id=?",
                    (compared["run_id"],),
                ).fetchone()["source_value"]
            self.assertEqual(
                difference["artist_name"], artist["artist_name"]
            )
            self.assertNotIn("\0", json.dumps(difference))

            applied = reconciler.apply(compared["run_id"])
            self.assertEqual(applied["failures"], 0)
            self.assertEqual(applied["applied"], 1)
            with closing(self.db.connect()) as db:
                saved = db.execute(
                    "SELECT artist_name,musicbrainz_artistid FROM artists "
                    "WHERE artist_key=?",
                    (artist["artist_key"],),
                ).fetchone()
            self.assertEqual(
                saved["artist_name"], artist["artist_name"]
            )
            self.assertEqual(
                saved["musicbrainz_artistid"],
                artist["musicbrainz_artistid"] + "; " + guest_mbid,
            )

            repeated = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(repeated["differences"], 0)
        finally:
            reconciler.close()

    def test_reconciliation_restores_native_artist_credits_and_maps_original_evidence(self):
        album_key = self.row["album_key"]
        album_owner = self.row["artist_key"]
        owner, guest = "Test Artist", "Fixture Guest"
        literal_name = "Fixture Collective; Incorporated"
        joined = f"{owner}; {guest}"
        with closing(self.db.connect()) as db, db:
            db.execute("UPDATE artists SET artist_name=? WHERE artist_key=?", (joined, album_owner))
            tracks = db.execute("SELECT * FROM tracks WHERE album_key=? ORDER BY path", (album_key,)).fetchall()
            db.execute("UPDATE tracks SET artist_name=? WHERE track_key=?", (joined, tracks[0]["track_key"]))
            db.execute("DELETE FROM cache_entries WHERE album_key=? AND cache_type='art004-track'", (album_key,))
        self.services.catalog.invalidate_artist_projection()
        self.assertIn(joined, {item["name"] for item in self.services.catalog.artists("")})

        snapshot = self.root / "cache" / "artist-credits.sqlite"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(snapshot)) as source, source:
            source.executescript("""
                PRAGMA user_version=2;
                CREATE TABLE artists (artist_key TEXT PRIMARY KEY, artist_name TEXT, primary_path TEXT);
                CREATE TABLE albums (album_key TEXT PRIMARY KEY, artist_key TEXT, album_name TEXT,
                    path TEXT, representative_file TEXT, musicbrainz_albumid TEXT);
                CREATE TABLE tracks (track_key TEXT PRIMARY KEY, album_key TEXT, path TEXT, title TEXT,
                    artist_name TEXT, musicbrainz_artistid TEXT, file_size INTEGER, file_mtime_ns INTEGER);
                CREATE TABLE cache_entries (cache_key TEXT PRIMARY KEY, cache_type TEXT, album_key TEXT,
                    payload_json TEXT, created_at TEXT, updated_at TEXT);
            """)
            native_credit = f"{owner}\0{guest}"
            source.execute("INSERT INTO artists VALUES (?,?,?)",
                           (album_owner, native_credit, str(self.files[0].parent.parent)))
            source.execute("INSERT INTO albums VALUES (?,?,?,?,?,?)", (
                album_key, album_owner, self.row["album_name"], self.row["path"],
                tracks[0]["path"], self.row["musicbrainz_albumid"],
            ))
            for track, native_key, credit in zip(tracks, ("native-one", "native-two"), (native_credit, literal_name)):
                mbid = track["musicbrainz_artistid"] if native_key == "native-one" else str(uuid4())
                source.execute("INSERT INTO tracks VALUES (?,?,?,?,?,?,?,?)", (
                    native_key, album_key, track["path"], track["title"], credit,
                    mbid, track["file_size"], track["file_mtime_ns"],
                ))
            evidence = json.dumps({
                "artist": native_credit, "mbids": tracks[0]["musicbrainz_artistid"],
                "title": tracks[0]["title"], "album_artist": owner,
                "file_size": tracks[0]["file_size"], "file_mtime_ns": tracks[0]["file_mtime_ns"],
            })
            source.execute("INSERT INTO cache_entries VALUES (?,?,?,?,?,?)", (
                "art004:track:native-one", "art004-track", album_key, evidence,
                "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00",
            ))

        reconciler = SQLiteReconciler(self.db, snapshot.parent, self.runtime.music, start_scheduler=False)
        self.addCleanup(reconciler.close)
        compared = reconciler.compare(snapshot, str(self.runtime.music), str(self.runtime.music))
        self.assertEqual(compared["conflicts"], 0)
        applied = reconciler.apply(compared["run_id"])
        self.assertEqual(applied["failures"], 0)
        self.assertGreater(applied["applied"], 0)

        with closing(self.db.connect()) as db:
            stored = db.execute("SELECT track_key,artist_name FROM tracks WHERE album_key=? ORDER BY path",
                                (album_key,)).fetchall()
            self.assertEqual([row["track_key"] for row in stored], [row["track_key"] for row in tracks])
            self.assertEqual([row["artist_name"] for row in stored], [f"{owner}\x1f{guest}", literal_name])
            saved_owner = db.execute("SELECT artist_key FROM albums WHERE album_key=?", (album_key,)).fetchone()
            self.assertEqual(saved_owner["artist_key"], album_owner)
            saved = db.execute("SELECT cache_key,payload_json FROM cache_entries WHERE album_key=? AND cache_type='art004-track'",
                               (album_key,)).fetchall()
            self.assertEqual([(row["cache_key"], row["payload_json"]) for row in saved],
                             [("art004:track:" + tracks[0]["track_key"], evidence)])

        catalog = self.services.catalog
        listed = {item["name"]: item for item in catalog.artists("")}
        self.assertEqual(set(listed), {owner, guest, literal_name})
        self.assertEqual(catalog.artist(listed[owner]["id"])["albums"][0]["id"], album_key)
        self.assertEqual([(row["id"], row["featured"]) for row in catalog.artist(listed[guest]["id"])["albums"]],
                         [(album_key, True)])
        self.assertEqual(reconciler.compare(snapshot, str(self.runtime.music), str(self.runtime.music))["differences"], 0)

    def test_reconciliation_normalizes_and_coalesces_identical_bom_alias(self):
        with closing(self.db.connect()) as db:
            artist = dict(
                db.execute(
                    "SELECT artist_key,artist_name,musicbrainz_artistid,primary_path "
                    "FROM artists WHERE artist_key=?",
                    (self.row["artist_key"],),
                ).fetchone()
            )
        mbid = str(artist["musicbrainz_artistid"])

        unique_snapshot = self.root / "cache" / "bom-identity.sqlite"
        unique_snapshot.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(unique_snapshot)) as source, source:
            source.execute("PRAGMA user_version=2")
            source.execute(
                "CREATE TABLE artists (artist_key TEXT PRIMARY KEY,artist_name TEXT,"
                "musicbrainz_artistid TEXT,primary_path TEXT)"
            )
            source.execute("CREATE TABLE albums (album_key TEXT PRIMARY KEY)")
            source.execute(
                "INSERT INTO artists VALUES (?,?,?,?)",
                (
                    "mbid:\ufeff" + mbid,
                    artist["artist_name"],
                    "\ufeff" + mbid,
                    artist["primary_path"],
                ),
            )

        reconciler = SQLiteReconciler(
            self.db,
            unique_snapshot.parent,
            self.root / "music",
            start_scheduler=False,
        )
        try:
            unique = reconciler.compare(
                unique_snapshot,
                str(self.root / "music"),
                str(self.root / "music"),
            )
            self.assertEqual(unique["differences"], 0)

            collision_snapshot = self.root / "cache" / "bom-collision.sqlite"
            with closing(sqlite3.connect(collision_snapshot)) as source, source:
                source.execute("PRAGMA user_version=2")
                source.execute(
                    "CREATE TABLE artists (artist_key TEXT PRIMARY KEY,artist_name TEXT,"
                    "musicbrainz_artistid TEXT,primary_path TEXT)"
                )
                source.execute("CREATE TABLE albums (album_key TEXT PRIMARY KEY)")
                source.executemany(
                    "INSERT INTO artists VALUES (?,?,?,?)",
                    (
                        (
                            "mbid:" + mbid,
                            artist["artist_name"],
                            mbid,
                            artist["primary_path"],
                        ),
                        (
                            "mbid:\ufeff" + mbid,
                            artist["artist_name"],
                            "\ufeff" + mbid,
                            artist["primary_path"],
                        ),
                    ),
                )

            collision = reconciler.compare(
                collision_snapshot,
                str(self.root / "music"),
                str(self.root / "music"),
            )
            self.assertEqual(collision["safe"], 0)
            self.assertEqual(collision["conflicts"], 0)
            self.assertEqual(collision["differences"], 0)
            self.assertEqual(
                collision["tables"]["artists"]["transport_aliases_coalesced"],
                1,
            )
            self.assertEqual(reconciler.apply(collision["run_id"])["attempted"], 0)
        finally:
            reconciler.close()

    def test_reconciliation_reclassifies_persisted_conflict_as_safe_and_idempotent(self):
        snapshot = self.root / "cache" / "reclassified-safe.sqlite"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.db.connect()) as db, db:
            artist = db.execute(
                "SELECT artist_key,artist_name,primary_path FROM artists "
                "WHERE artist_key=?",
                (self.row["artist_key"],),
            ).fetchone()
            album = db.execute(
                "SELECT album_key,artist_key,album_name,path FROM albums "
                "WHERE album_key=?",
                (self.row["album_key"],),
            ).fetchone()
            db.execute(
                "UPDATE albums SET release_year='2001' WHERE album_key=?",
                (self.row["album_key"],),
            )
        with closing(sqlite3.connect(snapshot)) as source, source:
            source.execute("PRAGMA user_version=2")
            source.execute(
                "CREATE TABLE artists (artist_key TEXT PRIMARY KEY,artist_name TEXT,"
                "primary_path TEXT)"
            )
            source.execute(
                "CREATE TABLE albums (album_key TEXT PRIMARY KEY,artist_key TEXT,"
                "album_name TEXT,path TEXT,release_year TEXT)"
            )
            source.execute(
                "INSERT INTO artists VALUES (?,?,?)",
                (artist["artist_key"], artist["artist_name"], artist["primary_path"]),
            )
            source.execute(
                "INSERT INTO albums VALUES (?,?,?,?,?)",
                (
                    album["album_key"],
                    album["artist_key"],
                    album["album_name"],
                    album["path"],
                    "1999",
                ),
            )

        reconciler = SQLiteReconciler(
            self.db, snapshot.parent, self.root / "music", start_scheduler=False
        )
        try:
            first = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(first["safe"], 1)
            with closing(self.db.connect()) as db, db:
                db.execute(
                    "UPDATE salite_diff SET resolution='conflict',"
                    "application_outcome='failed',error='synthetic historical failure',"
                    "applied_at=now() WHERE last_run_id=?",
                    (first["run_id"],),
                )

            second = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(second["safe"], 1)
            with closing(self.db.connect()) as db:
                rows = db.execute(
                    "SELECT resolution,application_outcome,error,applied_at "
                    "FROM salite_diff WHERE last_run_id=?",
                    (second["run_id"],),
                ).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["resolution"], "safe")
            self.assertEqual(rows[0]["application_outcome"], "pending")
            self.assertEqual(rows[0]["error"], "")
            self.assertIsNone(rows[0]["applied_at"])

            applied = reconciler.apply(second["run_id"])
            self.assertEqual(applied["attempted"], 1)
            self.assertEqual(applied["applied"], 1)
            self.assertEqual(applied["failures"], 0)
            repeated = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(repeated["differences"], 0)
            self.assertEqual(reconciler.apply(repeated["run_id"])["attempted"], 0)
        finally:
            reconciler.close()

    def test_reconciliation_ambiguous_artist_remains_diagnostic_and_cannot_reparent_album(self):
        old = "2026-01-01T00:00:00+00:00"
        newer = "2099-01-01T00:00:00+00:00"
        first_key = "tag:ambiguous-first"
        second_key = "tag:ambiguous-second"
        source_key = "mbid:ambiguous-source"
        album_key = "ambiguous-target-album"
        first_path = self.root / "music" / "Ambiguous First"
        second_path = self.root / "music" / "Ambiguous Second"
        album_path = first_path / "Album"
        with closing(self.db.connect()) as db, db:
            for key, mbid, path in (
                (first_key, "ambiguous-first-mbid", first_path),
                (second_key, "ambiguous-second-mbid", second_path),
            ):
                db.execute(
                    "INSERT INTO artists(artist_key,artist_name,musicbrainz_artistid,"
                    "primary_path,created_at,updated_at,last_seen_at,splined_version) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (key, "Ambiguous Name", mbid, str(path), old, old, old, "test"),
                )
            db.execute(
                "INSERT INTO albums(album_key,artist_key,album_name,path,tag_signature,"
                "created_at,updated_at,last_seen_at,splined_version) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    album_key,
                    first_key,
                    "Must Not Move",
                    str(album_path),
                    "ambiguous",
                    old,
                    old,
                    old,
                    "test",
                ),
            )

        snapshot = self.root / "cache" / "ambiguous-artist.sqlite"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(snapshot)) as source, source:
            source.execute("PRAGMA user_version=2")
            source.execute(
                "CREATE TABLE artists (artist_key TEXT PRIMARY KEY,artist_name TEXT,"
                "musicbrainz_artistid TEXT,primary_path TEXT,updated_at TEXT)"
            )
            source.execute(
                "CREATE TABLE albums (album_key TEXT PRIMARY KEY,artist_key TEXT,"
                "album_name TEXT,path TEXT,updated_at TEXT)"
            )
            source.execute(
                "INSERT INTO artists VALUES (?,?,?,?,?)",
                (
                    source_key,
                    "Ambiguous-Name",
                    "ambiguous-source-mbid",
                    str(self.root / "music" / "Ambiguous Source"),
                    newer,
                ),
            )
            # Deliberately reuse the PostgreSQL Album key/path.  An unresolved
            # Artist must prevent this otherwise strong Album match from
            # re-parenting the target row.
            source.execute(
                "INSERT INTO albums VALUES (?,?,?,?,?)",
                (album_key, source_key, "Must Not Move", str(album_path), newer),
            )

        reconciler = SQLiteReconciler(
            self.db, snapshot.parent, self.root / "music", start_scheduler=False
        )
        try:
            compared = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(compared["safe"], 0)
            self.assertEqual(compared["conflicts"], 2)
            with closing(self.db.connect()) as db:
                differences = db.execute(
                    "SELECT entity_table,source_value,resolution FROM salite_diff "
                    "WHERE last_run_id=? ORDER BY entity_table",
                    (compared["run_id"],),
                ).fetchall()
            artist_difference = next(
                row for row in differences if row["entity_table"] == "artists"
            )
            album_difference = next(
                row for row in differences if row["entity_table"] == "albums"
            )
            artist_identity = artist_difference["source_value"][
                "_reconciliation_identity"
            ]
            self.assertEqual(artist_difference["resolution"], "conflict")
            self.assertEqual(artist_identity["status"], "ambiguous")
            self.assertEqual(artist_identity["evidence"], "artist-name")
            self.assertEqual(artist_identity["candidate_count"], 2)
            self.assertEqual(
                album_difference["source_value"]["_reconciliation_identity"]["reason"],
                "artist-association-unresolved",
            )

            report = reconciler.conflict_report(run_id=compared["run_id"])
            self.assertEqual(report["total"], 2)
            self.assertEqual(
                {item["entity_table"] for item in report["items"]},
                {"artists", "albums"},
            )
            self.assertEqual(len(report["roots"]), 1)
            self.assertEqual(report["roots"][0]["count"], 2)
            self.assertIn("ambiguous", report["facets"]["reasons"])
            params = {"run_id": compared["run_id"]}
            with TestClient(create_app(self.config, self.url, token="", start_worker=False)) as client:
                viewed = client.get("/api/reconciliation/conflicts/view", params=params)
                self.assertEqual(viewed.status_code, 200)
                self.assertEqual(viewed.headers["Content-Disposition"], 'inline; filename="splined-conflicts.html"')
                self.assertIn("SPLINED Reconciliation Conflicts", viewed.text)
                self.assertIn("Ambiguous-Name", viewed.text)
                policy = viewed.headers["Content-Security-Policy"]
                nonce, = re.findall(r"script-src 'nonce-([^']+)'", policy)
                self.assertIn(f"style-src 'nonce-{nonce}'", policy)
                self.assertIn("sandbox allow-scripts", policy)
                self.assertIn(f'<style nonce="{nonce}">', viewed.text)
                self.assertIn(f'<script nonce="{nonce}">', viewed.text)
                self.assertEqual(viewed.headers["Cache-Control"], "no-store")

                exported = client.get("/api/reconciliation/conflicts/export", params=params)
                self.assertEqual(exported.status_code, 200)
                self.assertEqual(exported.headers["Content-Disposition"], 'attachment; filename="splined-conflicts.html"')
                self.assertEqual(exported.text, viewed.text.replace(f' nonce="{nonce}"', ""))

            applied = reconciler.apply(compared["run_id"])
            self.assertEqual(applied["attempted"], 0)
            with closing(self.db.connect()) as db:
                target_album = db.execute(
                    "SELECT artist_key FROM albums WHERE album_key=?", (album_key,)
                ).fetchone()
                target_artists = db.execute(
                    "SELECT artist_key,musicbrainz_artistid FROM artists "
                    "WHERE artist_key IN (?,?) ORDER BY artist_key",
                    (first_key, second_key),
                ).fetchall()
                authority_count = db.raw.execute(
                    "SELECT count(*) AS count FROM catalog_sync_authority "
                    "WHERE entity_key IN (%s,%s,%s)",
                    (first_key, second_key, album_key),
                ).fetchone()["count"]
            self.assertEqual(target_album["artist_key"], first_key)
            self.assertEqual(authority_count, 0)
            self.assertEqual(
                [row["musicbrainz_artistid"] for row in target_artists],
                ["ambiguous-first-mbid", "ambiguous-second-mbid"],
            )

            repeated = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(repeated["safe"], 0)
            self.assertEqual(repeated["conflicts"], 2)
            self.assertEqual(reconciler.apply(repeated["run_id"])["attempted"], 0)
        finally:
            reconciler.close()

    def test_reconciliation_unique_artist_identity_applies_windows_authority(self):
        old = "2026-01-01T00:00:00+00:00"
        newer = "2099-01-01T00:00:00+00:00"
        targets = (
            (
                "tag:path-proven",
                "Path Proven",
                "stale-path-mbid",
                self.root / "music" / "Path Proven",
            ),
            (
                "tag:identified-later",
                "Identified Later",
                "",
                self.root / "music" / "Identified Later Target",
            ),
            (
                "tag:keep-known",
                "Keep Known",
                "known-target-mbid",
                self.root / "music" / "Keep Known",
            ),
        )
        with closing(self.db.connect()) as db, db:
            for key, name, mbid, path in targets:
                db.execute(
                    "INSERT INTO artists(artist_key,artist_name,musicbrainz_artistid,"
                    "primary_path,created_at,updated_at,last_seen_at,splined_version) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (key, name, mbid, str(path), old, old, old, "test"),
                )

        snapshot = self.root / "cache" / "unique-artists.sqlite"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(snapshot)) as source, source:
            source.execute("PRAGMA user_version=2")
            source.execute(
                "CREATE TABLE artists (artist_key TEXT PRIMARY KEY,artist_name TEXT,"
                "musicbrainz_artistid TEXT,primary_path TEXT,updated_at TEXT)"
            )
            source.execute("CREATE TABLE albums (album_key TEXT PRIMARY KEY)")
            source.executemany(
                "INSERT INTO artists VALUES (?,?,?,?,?)",
                (
                    (
                        "mbid:authoritative-path-mbid",
                        "Path Proven",
                        "authoritative-path-mbid",
                        str(targets[0][3]),
                        newer,
                    ),
                    (
                        "mbid:newly-identified-mbid",
                        "Identified Later",
                        "newly-identified-mbid",
                        str(self.root / "music" / "Different Source Path"),
                        newer,
                    ),
                    (
                        "tag:keep-known",
                        "Keep Known",
                        "",
                        str(targets[2][3]),
                        newer,
                    ),
                ),
            )

        reconciler = SQLiteReconciler(
            self.db, snapshot.parent, self.root / "music", start_scheduler=False
        )
        try:
            compared = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(compared["safe"], 3)
            self.assertEqual(compared["conflicts"], 0)
            applied = reconciler.apply(compared["run_id"])
            self.assertEqual(applied["attempted"], 3)
            self.assertEqual(applied["failures"], 0)
            with closing(self.db.connect()) as db:
                rows = db.execute(
                    "SELECT artist_key,musicbrainz_artistid FROM artists "
                    "WHERE artist_key IN (?,?,?) ORDER BY artist_key",
                    tuple(item[0] for item in targets),
                ).fetchall()
            self.assertEqual(
                {row["artist_key"]: row["musicbrainz_artistid"] for row in rows},
                {
                    "tag:path-proven": "authoritative-path-mbid",
                    "tag:identified-later": "newly-identified-mbid",
                    # The exact key and unique mapped path prove the entity;
                    # the authoritative unidentified Windows value therefore
                    # clears the stale synchronized PostgreSQL MBID.
                    "tag:keep-known": "",
                },
            )
            repeated = reconciler.compare(
                snapshot, str(self.root / "music"), str(self.root / "music")
            )
            self.assertEqual(repeated["safe"], 0)
            self.assertEqual(repeated["conflicts"], 0)
            self.assertEqual(reconciler.apply(repeated["run_id"])["attempted"], 0)
        finally:
            reconciler.close()

    def test_rendered_browser_comp_workflows_and_persistent_album_queue(self):
        """Drive local FastAPI in a rendered browser; external providers are simulated."""
        try:
            from playwright.sync_api import expect, sync_playwright
        except ImportError as error:  # pragma: no cover - CI installs test requirements.
            self.skipTest(f"Playwright is unavailable: {error}")

        comp = (
            self.root
            / "music"
            / "Compilations"
            / "Billboard Hot 100 Singles of 1994"
        )
        comp.mkdir(parents=True)
        target = comp / "01 10,000 Maniacs - Because the Night.flac"
        other = comp / "02 Other Performer - Other Song.flac"

        def comp_track(path, title, artist, artist_id, recording_id):
            sf.write(path, np.zeros((4410, 2)), 44100)
            audio = FLAC(path)
            for key, value in {
                "title": title,
                "artist": artist,
                "albumartist": "Various Artists",
                "album": "Billboard Hot 100 Singles of 1994",
                "musicbrainz_albumartistid": "89ad4ac3-39f7-470e-963a-56509c546377",
                "musicbrainz_artistid": artist_id,
                "musicbrainz_trackid": recording_id,
            }.items():
                audio[key] = value
            audio.save()

        comp_track(
            target,
            "Because the Night",
            "10,000 Maniacs",
            "6c8b9855-ba8b-48f9-ac1d-42167f7f7b18",
            "11111111-1111-4111-8111-111111111111",
        )
        initial_target_art_buffer = BytesIO()
        Image.new("RGB", (640, 640), "maroon").save(
            initial_target_art_buffer, format="JPEG"
        )
        initial_target_art = initial_target_art_buffer.getvalue()
        compilation.replace_embedded_artwork(
            target,
            initial_target_art,
            "jpeg",
            {"width": 640, "height": 640},
        )
        comp_track(
            other,
            "Other Song",
            "Other Performer",
            "77777777-7777-4777-8777-777777777777",
            "88888888-8888-4888-8888-888888888888",
        )
        # The reported library selects 10,000 Maniacs from its normal Artist
        # entry, then projects that Artist's compilation appearances.  Keep a
        # regular reference Album in the fixture so the rendered interaction
        # follows the same route instead of manufacturing a track-credit-only
        # sidebar identity that Windows does not expose.
        artist_album = self.root / "music" / "10,000 Maniacs" / "Reference Album"
        artist_album.mkdir(parents=True)
        target_release_id = "12345678-1234-4234-8234-123456789abc"
        other_release_id = "99999999-9999-4999-8999-999999999999"
        artist_track = artist_album / "01 Because the Night.flac"
        sf.write(artist_track, np.zeros((4410, 2)), 44100)
        audio = FLAC(artist_track)
        for key, value in {
            "title": "Because the Night",
            "artist": "10,000 Maniacs",
            "albumartist": "10,000 Maniacs",
            "album": "Reference Album",
            "musicbrainz_albumid": target_release_id,
            "musicbrainz_albumartistid": "6c8b9855-ba8b-48f9-ac1d-42167f7f7b18",
            "musicbrainz_artistid": "6c8b9855-ba8b-48f9-ac1d-42167f7f7b18",
            "musicbrainz_trackid": "11111111-1111-4111-8111-111111111111",
        }.items():
            audio[key] = value
        audio.save()
        Image.new("RGB", (900, 600), "orange").save(artist_album / "cover.png")
        other_album = self.root / "music" / "Other Performer" / "Other Reference"
        other_album.mkdir(parents=True)
        other_reference = other_album / "01 Other Song.flac"
        sf.write(other_reference, np.zeros((4410, 2)), 44100)
        audio = FLAC(other_reference)
        for key, value in {
            "title": "Other Song",
            "artist": "Other Performer",
            "albumartist": "Other Performer",
            "album": "Other Reference",
            "musicbrainz_albumid": other_release_id,
            "musicbrainz_albumartistid": "77777777-7777-4777-8777-777777777777",
            "musicbrainz_artistid": "77777777-7777-4777-8777-777777777777",
            "musicbrainz_trackid": "88888888-8888-4888-8888-888888888888",
        }.items():
            audio[key] = value
        audio.save()
        Image.new("RGB", (900, 600), "cyan").save(other_album / "cover.png")
        Image.new("RGB", (700, 700), "purple").save(comp / "cover.jpg")
        second_batch_album = self.files[0].parent.parent / "Test Album Two"
        second_batch_album.mkdir()
        second_batch_track = second_batch_album / "1.flac"
        shutil.copyfile(self.files[0], second_batch_track)
        second_batch_tags = FLAC(second_batch_track)
        second_batch_tags["album"] = "Test Album Two"
        second_batch_tags["musicbrainz_albumid"] = "44444444-1111-4222-8333-555555555555"
        second_batch_tags.save()
        Image.new("RGB", (1200, 1200), "olive").save(second_batch_album / "cover.jpg")
        credential = self.root / "credentials" / "musicbrainz.json"
        credential.parent.mkdir(parents=True, exist_ok=True)
        credential.write_text(json.dumps({"options": {
            "retry_max": 1, "min_delay": 0.001, "recording_timeout": 2,
        }}), encoding="utf-8")

        def wait_for_embedded_art(
            path: Path, previous: bytes | None = None, timeout: float = 15.0
        ) -> bytes:
            """Wait for verified audio readback, not a transient progress banner."""
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    body = embedded_track_artwork_bytes(path)
                except Exception:
                    body = None
                if body and body != previous:
                    return body
                time.sleep(0.1)
            self.fail(f"embedded artwork was not readable from {path.name}")

        self.services.refresh_index(mode="full")
        with closing(self.db.connect()) as db, db:
            db.execute(
                "UPDATE albums SET musicbrainz_albumid='' WHERE path=?", (str(second_batch_album),)
            )
            comp_row = db.execute(
                "SELECT * FROM albums WHERE path=?", (str(comp),)
            ).fetchone()
            target_artist_key = db.execute(
                "SELECT artist_key FROM artists WHERE artist_name=?",
                ("10,000 Maniacs",),
            ).fetchone()["artist_key"]
        target_track_key = next(
            item["track_key"]
            for item in self.services.hydrate_tracks(comp_row["album_key"])
            if Path(item["path"]) == target
        )
        self.runtime.close()

        app = None
        http_calls: list[str] = []
        release_preview = BytesIO()
        Image.new("RGB", (760, 620), "gold").save(release_preview, format="JPEG")

        class MusicBrainzResponse:
            def __init__(self, payload, status_code=200, content=b""):
                self.status_code = status_code
                self._payload = payload
                self.content = content

            def json(self):
                return self._payload

        identities = {
            "6c8b9855-ba8b-48f9-ac1d-42167f7f7b18": {
                "recording": "11111111-1111-4111-8111-111111111111",
                "artist": "10,000 Maniacs",
                "title": "Because the Night",
                "release": target_release_id,
                "album": "Reference Album",
                "group": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            },
            "77777777-7777-4777-8777-777777777777": {
                "recording": "88888888-8888-4888-8888-888888888888",
                "artist": "Other Performer",
                "title": "Other Song",
                "release": other_release_id,
                "album": "Other Reference",
                "group": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            },
        }

        def recording_payload(artist_id, identity):
            credit = [{"artist": {"id": artist_id, "name": identity["artist"]}}]
            return {
                "id": identity["recording"],
                "score": 100,
                "title": identity["title"],
                "artist-credit": credit,
                "relations": [],
                "releases": [{
                    "id": identity["release"],
                    "title": identity["album"],
                    "status": "Official",
                    "date": "1994",
                    "country": "US",
                    "artist-credit": credit,
                    "release-group": {
                        "id": identity["group"],
                        "title": identity["album"],
                        "primary-type": "Album",
                        "secondary-types": [],
                    },
                }],
            }

        def fixture_http_get(_http, url, **kwargs):
            http_calls.append(url)
            if url.startswith("https://coverartarchive.org/"):
                return MusicBrainzResponse({}, 200, release_preview.getvalue())
            for artist_id, identity in identities.items():
                if url.endswith("/artist/" + artist_id):
                    return MusicBrainzResponse({
                        "id": artist_id, "name": identity["artist"]
                    })
                if url.endswith("/recording/" + identity["recording"]):
                    return MusicBrainzResponse(
                        recording_payload(artist_id, identity)
                    )
            if url.rstrip("/").endswith("/recording"):
                query = str(kwargs.get("params", {}).get("query", ""))
                identity = next(
                    (value for key, value in identities.items() if key in query),
                    None,
                )
                artist_id = next(
                    (key for key in identities if key in query), ""
                )
                return MusicBrainzResponse({
                    "recordings": [recording_payload(artist_id, identity)]
                    if identity else []
                })
            return MusicBrainzResponse({}, 503)

        provider_fixture_dir = self.runtime.temporary_cache / "provider-candidates"
        provider_fixture_dir.mkdir()
        provider_candidates = []
        for number, (side, source, color) in enumerate(
            [
                (1200, "itunes", "navy"),
                (1400, "amazon", "orange"),
                (1600, "coverartarchive", "teal"),
                (1800, "fanarttv", "purple"),
                (2000, "discogs", "green"),
            ],
            1,
        ):
            path = provider_fixture_dir / f"candidate-{number}.jpg"
            Image.new("RGB", (side, side), color).save(path)
            provider_candidates.append(
                core.Candidate(
                    core.Ref(
                        source,
                        f"fixture-{number}",
                        f"https://fixtures.invalid/{number}",
                        width=side,
                        height=side,
                    ),
                    path,
                    side,
                    side,
                    "jpeg",
                    number,
                )
            )

        def fixture_remote_candidates(*_args, **_kwargs):
            return list(provider_candidates), [
                ("amazon", "Fixture policy diagnostic retained for review"),
                ("amazon", "Fixture policy diagnostic retained for review"),
                ("itunes", "Fixture range diagnostic retained for review"),
                ("musicbrainz", "policy-filtered: Reference is not primary/front under active source policy"),
                ("deezer", "request failed (ConnectionError)"),
            ]

        original_search_album = Services.search_album

        def fixture_search_album(services, album_id, *args, **kwargs):
            row = services.album_row(album_id)
            if row["album_name"] not in {"Test Album", "Test Album Two"}:
                return original_search_album(services, album_id, *args, **kwargs)
            return {"candidates": [{
                "image": services.catalog.image(provider_candidates[0].path),
                "source": "iTunes", "width": 1200, "height": 1200, "acceptable": True,
            }], "warnings": []}

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]

        def launch_test_server():
            application = create_app(
                self.config,
                self.url,
                token="rendered-browser-token",
                start_worker=True,
            )
            running_server = uvicorn.Server(
                uvicorn.Config(
                    application,
                    host="127.0.0.1",
                    port=port,
                    log_level="warning",
                )
            )
            running_server.install_signal_handlers = lambda: None
            running_thread = threading.Thread(
                target=running_server.run, daemon=True
            )
            running_thread.start()
            for _ in range(100):
                if running_server.started:
                    break
                time.sleep(0.05)
            self.assertTrue(
                running_server.started, "temporary WebGUI server did not start"
            )
            return application, running_server, running_thread

        server = None
        server_thread = None
        with (
            patch.object(
                core,
                "mb_headers",
                return_value=({"User-Agent": "SPLINED-test"}, "fixture"),
            ),
            patch.object(core.Http, "get", new=fixture_http_get),
            patch.object(Services, "search_album", new=fixture_search_album),
            patch(
                "splined_scan._manual_remote_candidates",
                side_effect=fixture_remote_candidates,
            ),
        ):
            app, server, server_thread = launch_test_server()

            try:
                with sync_playwright() as playwright:
                    browser_executable = os.environ.get(
                        "SPLINED_TEST_BROWSER_EXECUTABLE"
                    )
                    launch_options = {
                        "headless": os.environ.get(
                            "SPLINED_TEST_BROWSER_HEADLESS", "1"
                        ) != "0",
                        "args": ["--no-sandbox"],
                    }
                    if browser_executable:
                        launch_options["executable_path"] = browser_executable
                    else:
                        launch_options["channel"] = os.environ.get(
                            "SPLINED_TEST_BROWSER_CHANNEL", "chrome"
                        )
                    browser = playwright.chromium.launch(**launch_options)
                    page = browser.new_page(viewport={"width": 1600, "height": 1000})
                    page.goto(f"http://127.0.0.1:{port}", wait_until="networkidle")
                    page.locator("#setupUsername").fill("browser-admin")
                    page.locator("#setupPassword").fill("RenderedBrowser123")
                    page.locator("#setupConfirmation").fill("RenderedBrowser123")
                    page.locator("#setupToken").fill("rendered-browser-token")
                    page.locator("#adminSetupForm button[type=submit]").click()
                    expect(page.locator("body")).to_have_class("authenticated")

                    # Panel proportions are browser-local preferences. They
                    # must be restored only after authentication reveals a
                    # measurable workspace, not clamped while it is hidden.
                    page.evaluate(
                        """() => localStorage.setItem(
                            'splined.browser-preview.layout',
                            JSON.stringify({library: 315, review: 390, candidates: 275})
                        )"""
                    )
                    page.reload(wait_until="domcontentloaded")
                    expect(page.locator("body")).to_have_class("authenticated")
                    expect(page.locator("html")).to_have_attribute("data-layout", "wide")
                    expect(page.locator(".library")).to_have_css("width", "315px")
                    # Standard has no bottom dock. Preserve its height in the legacy record.
                    self.assertEqual(page.evaluate("JSON.parse(localStorage.getItem('splined.browser-preview.layout')).candidates"), 275)

                    # One Artist launch stages both Albums and the cards
                    # survive a real browser reload.
                    page.wait_for_function(
                        "() => state.libraryReady && !state.artist && state.artists.some(artist => artist.name === 'Test Artist')"
                    )
                    expect(page.locator("#mediaFilter")).to_be_hidden()
                    page.locator("#mediaFilterToggle").click()
                    expect(page.locator("#mediaFilter")).to_be_visible()
                    page.locator("#filterDone").click()
                    # Deliver the filtered list while the explicit click's
                    # Artist Overview is still in flight. On the old code the
                    # list launches passive autofocus and supersedes the click.
                    list_pattern = "**/api/artists?**"
                    overview_pattern = "**/api/artist/overview?**"
                    held_list, held_overview = [], []

                    def artist_search_response(url):
                        return (urlsplit(url).path == "/api/artists"
                                and dict(parse_qsl(urlsplit(url).query)).get("q") == "Test Artist")

                    def hold_artist_list(route):
                        if artist_search_response(route.request.url) and not held_list:
                            held_list.append(route)
                        else:
                            route.continue_()

                    def hold_artist_overview(route):
                        if not held_overview:
                            held_overview.append(route)
                        else:
                            route.continue_()

                    page.route(list_pattern, hold_artist_list)
                    page.route(overview_pattern, hold_artist_overview)
                    with page.expect_request(lambda request: artist_search_response(request.url)):
                        page.locator("#artistSearch").fill("Test Artist")
                    artist_row = page.locator("#artistList [data-artist-id]", has_text="Test Artist")
                    with page.expect_request(lambda request: urlsplit(request.url).path == "/api/artist/overview"):
                        artist_row.click()
                    page.wait_for_function("() => state.artist === null")
                    generation = page.evaluate("state.selectionRequest")
                    held_list[0].continue_()
                    page.wait_for_function(
                        "() => state.artists.length === 1 && state.artists[0].name === 'Test Artist'"
                    )
                    self.assertEqual(page.evaluate("state.selectionRequest"), generation)
                    # Album commands remain inaccessible until the selected Artist loads.
                    expect(page.locator("#searchButton")).to_be_hidden()
                    held_overview[0].continue_()
                    page.unroute(list_pattern, hold_artist_list)
                    page.unroute(overview_pattern, hold_artist_overview)
                    expect(page.locator("#artistName")).to_have_text("Test Artist")
                    expect(page.locator("#searchButton")).to_be_enabled()
                    expect(page.locator("#searchButton")).to_have_text("Artist Albums")
                    batch_albums = page.evaluate(
                        "() => state.artist.albums.map(album => ({id: album.id, name: album.name, mbid: album.album_mbid}))"
                    )
                    self.assertEqual({album["name"] for album in batch_albums}, {"Test Album", "Test Album Two"})
                    self.assertEqual(next(album["mbid"] for album in batch_albums if album["name"] == "Test Album Two"), "")
                    batch_ids = {album["id"] for album in batch_albums}
                    self.assertEqual(
                        set(page.evaluate("() => [...state.mediaSelected].filter(id => id !== state.artist.id)")),
                        batch_ids,
                    )
                    page.locator("#mediaFilterToggle").click()
                    page.locator("#selectNoMedia").click()
                    page.locator("#filterDone").click()
                    expect(page.locator("#searchButton")).to_be_enabled()
                    page.locator("#searchButton").click()
                    expect(page.locator("#statusText")).to_have_text("No selected Albums need review")
                    self.assertEqual(page.evaluate("() => [...state.mediaSelected]"), [])
                    page.locator("#artistArtEntry").click()
                    page.get_by_role("tab", name="Portrait").click()
                    page.get_by_role("tab", name="Filters").click()
                    expect(page.locator("#effectPanel .effect-group")).to_have_count(2)
                    page.get_by_role("button", name="Default values").click()
                    expect(page.locator(".settings-content-header h3")).to_have_text("Artwork Enhancement")
                    expect(page.locator(".settings-fields-artwork-enhancement").get_by_role("slider", name="Picture")).to_have_value("2")
                    page.locator("#closeDialog").click()
                    page.locator("#displayBack").click()
                    expect(page.locator("#searchButton")).to_be_enabled()
                    expect(artist_row).to_have_count(0)
                    page.locator("#mediaFilterToggle").click()
                    page.locator("#selectAllMedia").click()
                    page.locator("#filterDone").click()
                    artist_row.click()
                    expect(page.locator("#searchButton")).to_be_enabled()
                    portrait = "#artistList [data-artist-id] img.library-thumb"
                    cover = "#albumGrid .album-card-picture img"
                    page.wait_for_function(
                        "selectors => selectors.every(selector => document.querySelector(selector)?.naturalWidth > 0)",
                        arg=[portrait, cover],
                    )
                    self.assertTrue(page.evaluate(
                        """async selectors => {
                            const images = selectors.map(selector => document.querySelector(selector));
                            for (let redraw = 0; redraw < 3; redraw++) {
                                renderLibrary();
                                renderHero();
                                await new Promise(requestAnimationFrame);
                                if (!images.every((image, index) =>
                                    image === document.querySelector(selectors[index]) && image.naturalWidth > 0))
                                    return false;
                            }
                            return true;
                        }""",
                        [portrait, cover],
                    ))
                    brand = page.locator("#libraryHead .brand")
                    expect(brand).to_be_visible()
                    self.assertLessEqual(brand.bounding_box()["x"] + brand.bounding_box()["width"],
                                         page.locator("#navRight #fullscreenButton").bounding_box()["x"])
                    launch = page.locator("#searchButton")
                    launch.click()
                    page.wait_for_function(
                        "() => state.queuedDecision?.context.album === 'Test Album' && state.album?.name === 'Test Album'"
                    )
                    expect(launch).to_have_text("SKIP ALBUM")
                    scan = page.evaluate("() => ({id: state.queuedDecision.jobId, nonce: state.queuedDecision.nonce})")
                    pending_skip = []

                    def hold_skip(route):
                        pending_skip.append(route)

                    job_action = "**/api/jobs/action"
                    page.route(job_action, hold_skip)
                    launch.click()
                    expect(launch).to_have_text("SKIP ALBUM")
                    expect(launch).to_be_disabled()
                    launch.evaluate("button => button.click()")
                    self.assertEqual(len(pending_skip), 1)
                    self.assertEqual(pending_skip[0].request.post_data_json, {
                        "action": "decision", "value": "k", "id": scan["id"], "nonce": scan["nonce"],
                    })
                    pending_skip[0].continue_()
                    page.unroute(job_action, hold_skip)
                    page.wait_for_function(
                        """scan => state.queuedDecision?.jobId === scan.id
                            && state.queuedDecision.nonce !== scan.nonce
                            && state.queuedDecision.context.album === 'Test Album Two'
                            && state.album?.name === 'Test Album Two'""",
                        arg=scan,
                    )
                    expect(launch).to_have_text("SKIP ALBUM")
                    launch.click()
                    expect(page.locator("#status")).to_contain_text("Album batch complete · 2 albums")
                    artist_row.click()
                    page.wait_for_function(
                        """() => state.pendingArtistSelection === null && state.artist?.name === 'Test Artist'
                            && state.editorMode === "artist" && selectedArtistBatchAlbumIds().length === 2"""
                    )
                    with page.expect_request(
                        lambda request: urlsplit(request.url).path == "/api/jobs" and request.method == "POST"
                    ) as queued_batch:
                        page.locator("#searchButton").click()
                    self.assertEqual(set(queued_batch.value.post_data_json["payload"]["album_ids"]), batch_ids)
                    for album_name in ("Test Album", "Test Album Two"):
                        page.wait_for_function(
                            """name => state.queuedDecision?.jobKind === "scan" &&
                                state.queuedDecision.context.album === name && state.album?.name === name""",
                            arg=album_name,
                        )
                        page.locator("#candidateGrid .candidate-image-button").first.click()
                        if album_name == "Test Album":
                            expect(page.locator("#taskChoices")).to_have_css("width", "390px")
                            page.locator("#adjustArt").click()
                            page.locator('[data-effect="Vivid Color"]').click()
                            page.get_by_role("slider", name="Vivid Color", exact=True).press("ArrowRight")
                            self.assertGreater(page.evaluate('state.fx.album["Vivid Color"]'), 0)
                            before_preview = self.cover.read_bytes()
                            selected = page.locator("#selectedFrame img.selected-image")
                            with page.expect_response(lambda response: response.url.endswith("/api/preview/upscale")) as response:
                                page.locator("#upscaleButton").click()
                            self.assertTrue(response.value.ok, response.value.text())
                            request = response.value.request.post_data_json
                            self.assertGreater(request["adjustments"]["Vivid Color"], 0)
                            preview = response.value.json()
                            expect(selected).to_have_attribute("src", preview["image"])
                            expect(page.locator("#albumPane img")).to_have_attribute("src", preview["image"])
                            expect(page.locator("#statusText")).to_contain_text("Upscale preview")
                            self.assertEqual(self.cover.read_bytes(), before_preview)
                        expect(page.locator("#embedBatchButton")).to_be_enabled()
                        if album_name == "Test Album":
                            held_stage = []

                            def hold_album_stage(route):
                                request = route.request
                                if request.method == "POST" and request.post_data_json["kind"] == "embed-album":
                                    held_stage.append(route)
                                else:
                                    route.continue_()

                            page.route("**/api/jobs", hold_album_stage)
                            page.locator("#embedBatchButton").click()
                            expect(page.locator("#processingDetail")).to_contain_text("Staging Album · Test Album")
                            expect(page.locator("#searchButton")).to_be_disabled()
                            expect(page.locator("#writeButton")).to_be_disabled()
                            expect(page.locator("#upscaleButton")).to_be_disabled()
                            page.evaluate("document.querySelector('#embedBatchButton').click()")
                            page.evaluate("document.querySelector('#searchButton').click()")
                            self.assertEqual(len(held_stage), 1)
                            self.assertEqual(page.locator("#status").bounding_box()["width"], page.viewport_size["width"])
                            held_stage[0].continue_()
                            page.unroute("**/api/jobs", hold_album_stage)
                            expect(page.locator("#processingOutcomeLabel")).to_have_text("Staged")
                            expect(page.locator("#processingOutcome")).to_have_text("Test Album")
                        else:
                            page.locator("#embedBatchButton").click()
                    expect(page.locator("#status")).to_contain_text("Album batch complete · 2 albums")
                    expect(page.locator("#embedView")).to_be_visible()
                    expect(page.locator(".queue-card.state-staged")).to_have_count(2)

                    # Recreate the service against the same PostgreSQL schema
                    # and persistent cache and restore the authenticated session.
                    server.should_exit = True
                    server_thread.join(timeout=15)
                    self.assertFalse(server_thread.is_alive())
                    app, server, server_thread = launch_test_server()
                    # Enter the queue while an explicitly opened Artist Overview is
                    # still loading. Its response must respect the tab choice.
                    held_overview.clear()
                    page.route(overview_pattern, hold_artist_overview)
                    page.reload(wait_until="domcontentloaded")
                    with page.expect_request(lambda request: urlsplit(request.url).path == "/api/artist/overview"):
                        page.locator("#artistList [data-artist-id]", has_text="Test Artist").click()
                    expect(page.locator("body")).to_have_class("authenticated")
                    page.locator("#displayQueue").click()
                    expect(page.locator("#embedView")).to_be_visible()
                    held_overview[0].continue_()
                    page.unroute(overview_pattern, hold_artist_overview)
                    page.wait_for_function("() => state.artist !== null")
                    expect(page.locator("#embedView")).to_be_visible()
                    expect(page.locator(".queue-card.state-staged")).to_have_count(2)
                    expect(page.locator("#embedQueue")).not_to_contain_text(
                        "Billboard Hot 100 Singles of 1994"
                    )
                    page.locator("#startStaged").click()
                    wait_for_embedded_art(self.files[0])
                    wait_for_embedded_art(second_batch_track)
                    expect(page.locator(".queue-card.state-done")).to_have_count(2)
                    expect(page.locator("#processingOutcomeLabel")).to_have_text("Verified")
                    expect(page.locator("#processingOutcome")).to_contain_text("completed and verified")
                    with closing(self.db.connect()) as db:
                        completed = list(db.execute(
                            "SELECT job.payload->>'album_id' AS album_id,audit.state_from,audit.state_to "
                            "FROM web_jobs AS job JOIN web_audit AS audit ON audit.job_id=job.id "
                            "WHERE job.kind='embed-album' AND job.state='done' "
                            "AND audit.action='job-transition' AND audit.request_status='completed'"
                        ))
                    self.assertCountEqual(
                        [(row["album_id"], row["state_from"], row["state_to"]) for row in completed],
                        [(album_id, "running", "done") for album_id in batch_ids],
                    )
                    page.locator("#displayBack").click()
                    page.locator("#artistList [data-artist-id]", has_text="Test Artist").click()
                    page.wait_for_function(
                        "() => state.artist?.name === 'Test Artist' && state.mediaSelected.has(state.artist.id)"
                    )
                    self.assertEqual(page.evaluate("selectedArtistBatchAlbumIds()"), [])
                    launch = page.locator("#searchButton")
                    expect(launch).to_have_text("Artist Albums")
                    expect(launch).to_be_enabled()
                    launch.click()
                    expect(page.locator("#statusText")).to_have_text("No selected Albums need review")
                    artist_search = "**/api/search/artist"
                    searches = []

                    def fixture_artist_search(route):
                        searches.append(route.request.post_data_json)
                        route.fulfill(json={
                            "candidates": [{
                                "name": "Fixture Artist Portrait", "source": "Fanart.tv", "kind": "artist",
                                "image": app.state.context.services.catalog.image(self.cover),
                                "width": 180, "height": 180, "acceptable": True,
                            }],
                            "warnings": [],
                        })

                    page.route(artist_search, fixture_artist_search)
                    artist_art = page.locator("#artistArtEntry")
                    expect(artist_art).to_have_text("Artist Art")
                    artist_art.click()
                    expect(page.locator("#statusText")).to_contain_text("Artist Art ready")
                    expect(page.locator("#artTools")).to_be_visible()
                    expect(launch).to_be_enabled()
                    self.assertEqual(searches, [])
                    with page.expect_request(artist_search) as artwork_request:
                        launch.click()
                    self.assertEqual(
                        artwork_request.value.post_data_json["id"], page.evaluate("state.artist.id"),
                    )
                    expect(page.locator("#statusText")).to_have_text("1 online candidates found")
                    grid = page.locator("#candidateGrid")
                    expect(grid.get_by_role("button", name="Preview Fixture Artist Portrait")).to_be_visible()
                    expect(grid.locator(".candidate-card").filter(
                        has=page.get_by_role("button", name="Preview Fixture Artist Portrait")
                    ).locator("strong")).to_have_text("Portrait")
                    page.unroute(artist_search)

                    # Artist report: the top LAUNCH COMP stays scoped to the
                    # one 10,000 Maniacs track and presents simulated MB 100%.
                    page.locator("#displayBack").click()
                    page.locator("#artistsTab").click()
                    expect(page.locator("#mediaFilter")).to_be_hidden()
                    page.locator("#mediaFilterToggle").click()
                    expect(page.locator("#mediaFilter")).to_be_visible()
                    page.locator("#filterDone").click()
                    page.locator("#artistSearch").fill("10,000 Maniacs")
                    page.locator(
                        "#artistList button", has_text="10,000 Maniacs"
                    ).click()
                    expect(page.locator("#artistName")).to_have_text(
                        "10,000 Maniacs", timeout=15000
                    )
                    expect(page.locator("#fallbackReport")).to_be_hidden()
                    pending_card = page.locator('#albumGrid [data-comp-album="true"]')
                    expect(pending_card).to_have_css("border-top-color", "rgb(251, 70, 236)")
                    compiled_cover = '#albumGrid [data-comp-album="true"] .album-card-picture img'
                    page.wait_for_function(
                        "selector => document.querySelector(selector)?.naturalWidth > 0",
                        arg=compiled_cover,
                    )
                    self.assertTrue(page.evaluate(
                        """async selector => {
                            const image = document.querySelector(selector);
                            renderHero();
                            await new Promise(requestAnimationFrame);
                            return image === document.querySelector(selector) && image.naturalWidth > 0;
                        }""",
                        compiled_cover,
                    ))
                    overview_details = page.locator("#showAllAlbums")
                    overview_details.click()
                    expect(overview_details).to_have_text("Artist Summary")
                    expect(overview_details).to_have_attribute("aria-expanded", "false")
                    for selector in ("#topSongs", "#topGenres"):
                        expect(page.locator(selector)).to_be_hidden()
                    expect(page.locator("#similarArtists .similar-card")).to_have_count(0)
                    expect(page.locator("#similarArtists")).to_be_hidden()
                    for selector in ("#albumGrid", "#artistFacts"):
                        expect(page.locator(selector)).to_be_visible()
                    overview_details.click()
                    expect(page.locator("#topSongs")).to_be_visible()
                    expect(page.locator("#topGenres")).to_be_visible()
                    # Summary is one stationary row above the footer on a wide screen.
                    songs = page.locator("#topSongs").bounding_box()
                    genres = page.locator("#topGenres").bounding_box()
                    self.assertAlmostEqual(songs["y"], genres["y"], delta=1)
                    self.assertGreater(genres["x"], songs["x"])
                    self.assertLessEqual(genres["y"] + genres["height"], overview_details.bounding_box()["y"])
                    page.evaluate("""() => {
                        const genres = Array.from({length: 8}, (_, index) => "Genre " + (index + 1));
                        state.artistMetadata = {...state.artistMetadata, artist: {...state.artistMetadata?.artist, genres}};
                        renderHero();
                    }""")
                    expect(page.locator("#topGenres")).to_contain_text("Genre 8")
                    page.locator("#artistInfoToggle").scroll_into_view_if_needed()
                    # The biography overlays the banner. Structured Artist Details live in
                    # the footer and both leave the Album grid in place.
                    expect(page.locator("#artistInfoRows")).to_be_hidden()
                    expect(page.locator("#artistBiography")).to_be_hidden()
                    portrait_box = page.locator("#heroPortrait").bounding_box()
                    self.assertAlmostEqual(
                        portrait_box["width"], portrait_box["height"], delta=0.5
                    )
                    expect(page.locator("#heroPortrait")).to_have_css("border-radius", "50%")
                    toggle = page.locator("#artistInfoToggle")
                    self.assertGreaterEqual(toggle.bounding_box()["width"], 32)
                    self.assertGreaterEqual(toggle.bounding_box()["height"], 32)
                    hero_height = page.locator("#overviewScene").bounding_box()["height"]
                    album_grid_y = page.locator("#albumGrid").bounding_box()["y"]
                    toggle.click()
                    bio = page.locator("#bannerBiography")
                    expect(bio).to_be_visible()
                    expect(bio).not_to_be_empty()
                    self.assertAlmostEqual(page.locator("#overviewScene").bounding_box()["height"], hero_height, delta=0.5)
                    self.assertAlmostEqual(page.locator("#albumGrid").bounding_box()["y"], album_grid_y, delta=0.5)
                    bio.click()
                    expect(bio).to_be_hidden()
                    facts = page.locator("#artistFacts summary")
                    facts.click()
                    expect(page.locator("#artistInfoRows")).to_be_visible()
                    self.assertEqual(
                        page.locator("#artistInfoRows > span > b").all_inner_texts(),
                        [
                            "Artist",
                            "Status",
                            "Albums",
                            "Roles",
                            "MusicBrainz ID",
                            "Genres",
                        ],
                    )
                    expect(page.locator("#artistInfoArtist")).to_have_text(
                        "10,000 Maniacs"
                    )
                    self.assertEqual(
                        page.locator("#artistInfoMbid").get_attribute("href"),
                        "https://musicbrainz.org/artist/6c8b9855-ba8b-48f9-ac1d-42167f7f7b18",
                    )
                    self.assertEqual(
                        page.locator("#artistInfoMbid").get_attribute("target"),
                        "_blank",
                    )
                    expect(page.locator("#artistInfoRows")).to_have_css("display", "grid")
                    expect(page.locator("#artistInfoGenres")).to_have_text(
                        "Genre 1 · Genre 2 · Genre 3 · Genre 4 · Genre 5 · Genre 6"
                    )
                    info_cells = page.locator("#artistInfoRows > span")
                    self.assertEqual(info_cells.count(), 6)
                    genre_box = info_cells.nth(5).bounding_box()
                    popup_box = page.locator("#artistInfoRows").bounding_box()
                    self.assertLessEqual(genre_box["y"] + genre_box["height"], popup_box["y"] + popup_box["height"] + 1)
                    initial_theme = page.evaluate(
                        "document.documentElement.getAttribute('data-theme')"
                    )
                    theme_rows = {}
                    for theme in ("dark", "chalk", "light"):
                        page.evaluate(
                            "theme => document.documentElement.dataset.theme = theme",
                            theme,
                        )
                        theme_rows[theme] = page.locator("#artistInfoRows").evaluate(
                            """element => {
                                const style = getComputedStyle(element);
                                return {color: style.color, background: style.backgroundColor,
                                        fits: element.scrollWidth <= element.clientWidth};
                            }"""
                        )
                    self.assertGreater(len({row["color"] for row in theme_rows.values()}), 1)
                    for theme, row in theme_rows.items():
                        self.assertTrue(row["fits"], theme)
                        self.assertEqual(row["background"], "rgba(0, 0, 0, 0)", theme)
                    page.evaluate(
                        """theme => theme === null
                            ? document.documentElement.removeAttribute('data-theme')
                            : document.documentElement.setAttribute('data-theme', theme)""",
                        initial_theme,
                    )
                    facts.click()
                    expect(page.locator("#artistInfoRows")).to_be_hidden()
                    page.locator("#compReportButton").click()
                    expect(page.locator("#fallbackReport")).to_contain_text(
                        "Because the Night", timeout=15000
                    )
                    expect(page.locator("#fallbackReport")).not_to_contain_text(
                        "Other Song"
                    )
                    comp_album = page.locator("#fallbackReport .fallback-report-album")
                    expect(comp_album.locator("strong")).to_have_css("color", "rgb(170, 170, 255)")
                    comp_album.focus()
                    comp_album.press("Space")
                    expect(comp_album).to_be_focused()
                    expect(comp_album).to_have_attribute("aria-expanded", "false")
                    expect(page.locator("#fallbackReport .fallback-track")).to_have_count(0)
                    comp_album.press("Enter")
                    expect(comp_album).to_have_attribute("aria-expanded", "true")
                    expect(page.locator("#fallbackReport .fallback-track")).to_have_count(1)

                    # Explicit preview mode remains a direct saved-art path.
                    # Outside preview mode, selecting a track immediately
                    # starts its single-track COMP review.
                    page.locator("#fallbackReport .fallback-preview-radio").click()
                    page.locator("#fallbackReport .fallback-track").click()
                    expect(page.locator("#selectedSource")).to_have_text(
                        "Embedded track"
                    )
                    expect(page.locator("#selectedDimensions")).to_have_text(
                        "640 × 640"
                    )
                    expect(page.locator("#writeButton")).to_have_text(
                        "EMBED Comp"
                    )
                    expect(page.locator("#writeButton")).to_be_enabled()
                    expect(page.locator("#embedBatchButton")).to_have_text(
                        "EMBED Batch"
                    )
                    expect(page.locator("#embedBatchButton")).to_be_disabled()
                    self.assertEqual(
                        embedded_track_artwork_bytes(target), initial_target_art
                    )
                    page.locator("#upscaleButton").click()
                    expect(page.locator("#selectedDimensions")).to_have_text(
                        "300 × 300"
                    )
                    artwork_info = page.locator("#artMetadata")
                    expect(artwork_info).to_contain_text("Before")
                    expect(artwork_info).to_contain_text("Track(s) (1)")
                    expect(artwork_info).to_contain_text("640 × 640")
                    expect(artwork_info).to_contain_text("After")
                    expect(artwork_info).to_contain_text("Embedded Thumb")
                    expect(artwork_info).to_contain_text("Source")
                    expect(artwork_info).to_contain_text("Upscale Preview")
                    expect(artwork_info).to_contain_text("Enhancement")
                    expect(page.locator("#writeNotice")).to_be_hidden()
                    expect(page.locator("#selectedQuality")).to_have_text("Postgres")
                    expect(page.locator("#selectedQuality")).to_have_attribute(
                        "data-health", "good"
                    )
                    self.assertEqual(
                        embedded_track_artwork_bytes(target), initial_target_art
                    )
                    page.locator("#writeButton").click()
                    direct_art = wait_for_embedded_art(target, initial_target_art)
                    with Image.open(BytesIO(direct_art)) as embedded:
                        self.assertEqual(embedded.size, (300, 300))
                    expect(page.locator("#statusText")).to_contain_text(
                        "Embedded COMP track", timeout=15000
                    )
                    self.assertIsNone(embedded_track_artwork_bytes(other))

                    # Restore the disposable fixture to its pre-write state so
                    # the same browser test can independently exercise the MB
                    # candidate workflow below.
                    compilation.replace_embedded_artwork(
                        target,
                        initial_target_art,
                        "jpeg",
                        {"width": 640, "height": 640},
                    )
                    with closing(self.db.connect()) as db, db:
                        db.execute(
                            "DELETE FROM compilation_track_artwork WHERE lower(track_path)=lower(?)",
                            (str(target),),
                        )
                        db.execute(
                            "DELETE FROM compilation_album_progress WHERE album_path=?",
                            (str(comp),),
                        )
                    page.locator("#fallbackReport .fallback-close").click()
                    page.locator("#compReportButton").click()
                    expect(page.locator("#fallbackReport")).to_contain_text(
                        "Because the Night", timeout=15000
                    )
                    report = page.locator("#fallbackReport")
                    launch = report.locator(".fallback-launch")
                    swap = report.get_by_role("button", name="SWAP COMP", exact=True)
                    expect(swap).to_be_visible()
                    # Status polling can replace the buttons between browser
                    # calls. Read both from the stable report in one DOM turn.
                    swap_style, launch_style = report.evaluate("""report => {
                        const sizesAndColors = selector => {
                            const style = getComputedStyle(report.querySelector(selector));
                            return [style.width, style.height, style.color, style.backgroundColor];
                        };
                        return [sizesAndColors('.fallback-swap'), sizesAndColors('.fallback-launch')];
                    }""")
                    self.assertGreaterEqual(float(swap_style[1].removesuffix("px")), 44)
                    self.assertEqual(swap_style[1], launch_style[1])
                    expect(page.locator(".workspace #candidateFindings")).to_have_count(0)
                    artist_launch_call_start = len(http_calls)
                    with page.expect_request(
                        lambda request: request.method == "POST"
                        and request.url.endswith("/api/jobs/comp-batch")
                    ) as launch_request:
                        launch.click()
                    launch_payload = launch_request.value.post_data_json
                    self.assertEqual(
                        launch_payload["artist_id"],
                        target_artist_key,
                    )
                    self.assertEqual(
                        launch_payload["groups"],
                        [{
                            "album_id": comp_row["album_key"],
                            "track_keys": [target_track_key],
                        }],
                    )
                    expect(page.locator("#musicbrainzReview")).to_be_visible(
                        timeout=15000
                    )
                    self._open_artwork_sources(page)
                    expect(page.locator("#candidateFindings")).to_have_count(0)
                    page.locator("#closeDialog").click()
                    review = page.locator("#musicbrainzReview")
                    local_search = review.get_by_role("button", name="Search MusicBrainz", exact=True)
                    expect(review.locator(".musicbrainz-existing-card", has_text="Reference Album")).to_be_visible()
                    expect(review.locator(".musicbrainz-family")).to_have_count(0)
                    self.assertEqual(http_calls[artist_launch_call_start:], [])
                    local_search.click()
                    expect(local_search).to_have_count(0)
                    expect(review).to_contain_text("100% match · Release Family")
                    expect(page.locator("#musicbrainzReview")).to_contain_text(
                        "CURRENT ALBUM · SPLINED LIBRARY AUTHORITY"
                    )
                    expect(page.locator("#candidateDock")).to_be_hidden()
                    self._open_artwork_sources(page)
                    expect(page.locator(".settings-source-card", has_text="MusicBrainz")).to_contain_text(
                        "0 Cover"
                    )
                    expect(page.locator(".settings-source-card", has_text="MusicBrainz")).to_contain_text(
                        "Album-Only"
                    )
                    page.locator("#closeDialog").click()
                    self.assertTrue(http_calls[artist_launch_call_start:])
                    self.assertTrue(
                        all(url.startswith(core.MB_BASE) for url in http_calls[artist_launch_call_start:]),
                        "an artwork provider was queried before release selection",
                    )
                    page.locator(".musicbrainz-authority-editor summary").click()
                    expect(
                        page.locator(
                            '.musicbrainz-authority-fields input[placeholder^="Release MBID"]'
                        )
                    ).to_have_count(0)
                    page.locator(
                        '.musicbrainz-authority-fields input[name="recording_id"]'
                    ).fill("11111111-1111-4111-8111-111111111111")
                    page.locator(
                        '.musicbrainz-authority-fields input[name="artist_id"]'
                    ).fill("6c8b9855-ba8b-48f9-ac1d-42167f7f7b18")
                    authority_nonce = page.evaluate(
                        "() => state.queuedDecision?.nonce || ''"
                    )
                    with page.expect_response(
                        lambda response: response.url.endswith("/api/jobs/action")
                        and response.request.method == "POST"
                        and "manual-advanced-search"
                        in (response.request.post_data or ""),
                        timeout=15000,
                    ) as authority_response:
                        page.locator(
                            ".musicbrainz-authority-fields button",
                            has_text="Apply IDs",
                        ).click()
                    self.assertTrue(
                        authority_response.value.ok,
                        authority_response.value.text(),
                    )
                    page.wait_for_function(
                        "previous => state.queuedDecision?.nonce"
                        " && state.queuedDecision.nonce !== previous",
                        arg=authority_nonce,
                        timeout=15000,
                    )
                    expect(page.locator("#musicbrainzReview")).to_contain_text(
                        "Advanced MusicBrainz search",
                        timeout=15000,
                    )
                    self.assertTrue(
                        all(url.startswith(core.MB_BASE) for url in http_calls),
                        "Apply IDs queried an artwork provider before release selection",
                    )
                    expect(
                        page.locator(
                            ".musicbrainz-review-actions button",
                            has_text="Back to Candidates",
                        )
                    ).to_be_disabled()
                    expect(page.locator(".musicbrainz-release-row").first).to_be_visible()
                    page.locator(".musicbrainz-release-row").first.click()
                    expect(
                        page.locator(
                            "#musicbrainzReview button", has_text="EMBED Comp"
                        )
                    ).to_have_count(0)
                    candidate_search = page.locator(
                        ".musicbrainz-release-actions button",
                        has_text="Generate Candidate Artwork",
                    )
                    expect(candidate_search).to_be_visible()
                    expect(candidate_search).to_be_enabled()
                    expect(page.locator("#writeButton")).to_have_text("EMBED Comp")
                    expect(page.locator("#writeButton")).to_be_enabled()
                    # Automatic sizing preserves the release dimensions and provider.
                    expect(page.locator("#fileSizes")).to_contain_text("300 × 300")
                    page.locator("#artInfo summary").click()
                    expect(page.locator("#artMetadata")).to_be_visible()
                    expect(page.locator("#artMetadata")).to_contain_text("760 × 620")
                    expect(page.locator("#selectedSource")).to_have_text("MusicBrainz / Cover Art Archive")
                    expect(page.locator("#selectedDimensions")).to_have_text("300 × 300")
                    self.assertEqual(embedded_track_artwork_bytes(target), initial_target_art)
                    candidate_search.click()
                    preferred = page.locator("#candidateGrid .candidate-image-button").first
                    expect(preferred).to_be_visible(timeout=15000)
                    preferred.click()
                    page.locator("#upscaleButton").click()
                    expect(page.locator("#selectedDimensions")).to_have_text("300 × 300")
                    expect(page.locator("#selectedQuality")).to_have_text("Postgres")
                    expect(page.locator("#selectedQuality")).to_have_attribute(
                        "data-health", "good"
                    )
                    held_comp_write = []

                    def hold_comp_write(route):
                        if "webgui-embed-track" in (route.request.post_data or ""):
                            held_comp_write.append(route)
                        else:
                            route.continue_()

                    page.route("**/api/jobs/action", hold_comp_write)
                    with page.expect_response(
                        lambda response: response.url.endswith("/api/jobs/action")
                        and "webgui-embed-track" in (response.request.post_data or ""),
                        timeout=15000,
                    ) as action_response:
                        page.locator("#writeButton").click()
                        expect(page.locator("#processingPhase")).to_have_text("In process")
                        expect(page.locator("#writeButton")).to_be_disabled()
                        expect(page.locator("#upscaleButton")).to_be_disabled()
                        page.evaluate("document.querySelector('#writeButton').click()")
                        page.wait_for_function("() => state.queuedDecisionPending")
                        self.assertEqual(len(held_comp_write), 1)
                        held_comp_write[0].continue_()
                        page.unroute("**/api/jobs/action", hold_comp_write)
                    self.assertTrue(action_response.value.ok, action_response.value.text())
                    target_art = wait_for_embedded_art(target, initial_target_art)
                    with Image.open(BytesIO(target_art)) as embedded:
                        self.assertEqual(embedded.size, (300, 300))
                    expect(page.locator("#statusText")).to_have_text(
                        re.compile(r"COMP (track artwork work complete|report ready)"),
                        timeout=15000,
                    )
                    page.wait_for_function(
                        "() => !state.pendingCompWrite && !state.compThumbnailPreview && !state.upscalePreview"
                    )
                    expect(page.locator("#processingOutcomeLabel")).to_have_text("COMP finished")
                    expect(page.locator("#taskEditor")).to_be_hidden()
                    expect(report.locator(".fallback-preview-radio")).to_have_attribute("aria-pressed", "true")
                    # The last result closes. Explicitly reopen the verified
                    # track in Preview saved to exercise intentional re-embedding.
                    report.locator(".fallback-track", has_text="Because the Night").click()
                    expect(page.locator("#selectedSource")).to_have_text("Embedded track")
                    expect(page.locator("#musicbrainzButton")).to_be_enabled()
                    expect(page.locator("#upscaleButton")).to_be_enabled()
                    page.locator("#upscaleButton").click()
                    expect(page.locator("#statusText")).to_contain_text("Embedded Thumb Ready")
                    with page.expect_response(
                        lambda response: response.url.endswith("/api/artist/comp-embed"),
                        timeout=15000,
                    ) as reembed_response:
                        page.locator("#writeButton").click()
                    self.assertTrue(reembed_response.value.ok, reembed_response.value.text())
                    expect(page.locator("#statusText")).to_contain_text("Embedded COMP track")
                    expect(page.locator("#taskEditor")).to_be_hidden()
                    target_art = embedded_track_artwork_bytes(target)
                    self.assertIsNone(embedded_track_artwork_bytes(other))

                    # Full Fallback uses the visible report action for its remaining
                    # performer independently and remains in the full report.
                    page.locator("#fallbackTab").click()
                    page.locator(
                        "#artistList button", has_text="Billboard Hot 100 Singles of 1994"
                    ).click()
                    expect(page.locator("#fallbackReport")).to_contain_text(
                        "Because the Night", timeout=15000
                    )
                    expect(page.locator("#fallbackReport")).to_contain_text(
                        "Other Song", timeout=15000
                    )
                    expect(page.locator(".workspace #candidateFindings")).to_have_count(0)
                    fallback_album = page.locator("#fallbackReport .fallback-report-album")
                    fallback_album.click()
                    expect(fallback_album).to_have_attribute("aria-expanded", "false")
                    expect(page.locator("#fallbackReport .fallback-track")).to_have_count(0)
                    fallback_album.click()
                    expect(page.locator("#fallbackReport .fallback-track")).to_have_count(2)
                    full_launch_call_start = len(http_calls)
                    report.get_by_role("button", name="LAUNCH COMP", exact=True).click()
                    expect(page.locator("#musicbrainzReview")).to_be_visible(
                        timeout=15000
                    )
                    expect(page.locator("#musicbrainzReview")).to_contain_text(
                        "Other Performer — Other Song", timeout=15000
                    )
                    expect(review.locator(".musicbrainz-existing-card", has_text="Other Reference")).to_be_visible()
                    expect(review.locator(".musicbrainz-family")).to_have_count(0)
                    self.assertEqual(http_calls[full_launch_call_start:], [])
                    local_search.click()
                    expect(local_search).to_have_count(0)
                    expect(review).to_contain_text("100% match · Release Family")
                    expect(page.locator("#candidateDock")).to_be_hidden()
                    unexpected_full_launch_calls = [
                        url
                        for url in http_calls[full_launch_call_start:]
                        if not (
                            url.startswith(core.MB_BASE)
                            or url.startswith("https://coverartarchive.org/")
                        )
                    ]
                    self.assertFalse(
                        unexpected_full_launch_calls,
                        "a non-MusicBrainz artwork provider was queried before "
                        "full-Fallback release selection: "
                        f"{unexpected_full_launch_calls}",
                    )
                    page.locator(".musicbrainz-release-row").click()
                    expect(
                        page.locator(
                            "#musicbrainzReview button", has_text="EMBED Comp"
                        )
                    ).to_have_count(0)
                    candidate_search = page.locator(
                        ".musicbrainz-release-actions button",
                        has_text="Generate Candidate Artwork",
                    )
                    expect(candidate_search).to_be_visible()
                    expect(candidate_search).to_be_enabled()
                    expect(page.locator("#writeButton")).to_have_text("EMBED Comp")
                    expect(page.locator("#writeButton")).to_be_enabled()
                    expect(page.locator("#embedBatchButton")).to_have_text("EMBED Batch")
                    expect(page.locator("#embedBatchButton")).to_be_disabled()
                    self.assertIsNone(embedded_track_artwork_bytes(other))
                    page.locator("#writeButton").click()
                    wait_for_embedded_art(other)
                    expect(page.locator("#statusText")).to_have_text(
                        re.compile(r"COMP (track artwork work complete|report ready)"),
                        timeout=15000,
                    )
                    self.assertEqual(embedded_track_artwork_bytes(target), target_art)
                    self.assertIsNotNone(embedded_track_artwork_bytes(other))

                    # Reopen the Artist report and prove full-album work did
                    # not leak the other performer into the Artist scope.
                    page.locator("#artistsTab").click()
                    expect(page.locator("#mediaFilter")).to_be_hidden()
                    page.locator("#artistSearch").fill("10,000 Maniacs")
                    page.locator(
                        "#artistList button", has_text="10,000 Maniacs"
                    ).click()
                    expect(page.locator("#artistName")).to_have_text(
                        "10,000 Maniacs", timeout=15000
                    )
                    page.locator("#compReportButton").click()
                    expect(page.locator("#fallbackReport")).to_contain_text(
                        "Because the Night", timeout=15000
                    )
                    expect(page.locator("#fallbackReport")).not_to_contain_text(
                        "Other Song"
                    )
                    # Both Settings sections follow the native layout. Only
                    # Apply commits the selected profile and its tint.
                    page.locator("#settingsButton").click()
                    nav = page.locator(".settings-nav")
                    expect(nav.get_by_role("button", name="Artwork Embedding")).to_be_visible()
                    labels = nav.locator("button").all_text_contents()
                    self.assertEqual(
                        [label.split("  ", 1)[-1] for label in labels[:6]],
                        ["Library & Files", "Media Classification", "Artwork Sources",
                         "Artwork Enhancement", "Artwork Embedding", "Connections"],
                    )
                    expect(page.get_by_role("heading", name="Reset PostgreSQL Catalog")).to_have_count(0)
                    settings_title = page.locator(".settings-content-header h3")
                    palette = settings_title.evaluate("""element => {
                        const color = document.createElement("span");
                        color.style.color = "var(--violet)";
                        element.append(color);
                        const heading = getComputedStyle(color).color;
                        color.style.color = "var(--cyan)";
                        const help = getComputedStyle(color).color;
                        color.style.color = "var(--yellow)";
                        const activity = getComputedStyle(color).color;
                        color.remove();
                        return {heading, help, activity};
                    }""")
                    expect(settings_title).to_have_css("color", palette["heading"])
                    expect(page.locator(".settings-fields .settings-help summary").first).to_have_css("color", palette["help"])
                    expect(page.locator(".settings-fields .setting-label").filter(has_text="Music Library").first).to_have_css("color", "rgb(236, 192, 95)")
                    page.set_viewport_size({"width": 2880, "height": 1150})
                    modal = page.locator("#workspaceDialog")
                    modal.evaluate("element => { element.style.width = '1180px'; element.style.height = '690px'; }")
                    normal = modal.bounding_box()
                    fullscreen = page.locator("#settingsFullscreen")
                    fullscreen.click()
                    expect(fullscreen).to_have_text("Exit Full Screen")
                    page.wait_for_function("""() => {
                        const box = document.getElementById("workspaceDialog").getBoundingClientRect();
                        return box.x === 0 && box.y === 0 && box.width === innerWidth && box.height === innerHeight;
                    }""")
                    library_input = page.locator(".settings-fields-library input").first
                    expect(library_input).to_be_visible()
                    library_x = library_input.bounding_box()["x"]
                    nav.get_by_role("button", name="Connections").click()
                    provider_input = page.locator(".connection-editor input").first
                    expect(provider_input).to_be_visible()
                    self.assertAlmostEqual(provider_input.bounding_box()["x"], library_x, delta=1)
                    provider_width = provider_input.bounding_box()["width"]
                    nav.get_by_role("button", name="Artwork Embedding").click()
                    artwork_input = page.get_by_role("textbox", name="V/A / OST Artist Images Directory")
                    self.assertAlmostEqual(artwork_input.bounding_box()["x"], library_x, delta=1)
                    self.assertAlmostEqual(artwork_input.bounding_box()["width"], provider_width, delta=1)
                    fullscreen.click()
                    expect(fullscreen).to_have_text("Full Screen")
                    self.assertEqual(modal.bounding_box(), normal)
                    fullscreen.click()
                    page.keyboard.press("Escape")
                    expect(modal).to_be_visible()
                    expect(fullscreen).to_have_attribute("aria-pressed", "false")
                    self.assertEqual(modal.bounding_box(), normal)
                    modal.evaluate("element => { element.style.removeProperty('width'); element.style.removeProperty('height'); }")
                    page.set_viewport_size({"width": 1600, "height": 1000})
                    nav.get_by_role("button", name="Library & Files").click()
                    saved_error = "SQLite schema v4 is incompatible; reconciliation supports v2 or v3"
                    page.route(re.compile(r"/api/reconciliation\?run_id=&limit=1$"), lambda route: route.fulfill(json={
                        "last_run": {"run_id": "fixture-failed-snap", "status": "failed",
                                     "differences": 0, "applied": 0, "conflicts": 0,
                                     "failures": 1, "error": saved_error},
                        "pending_safe": 0, "differences": [], "settings": {},
                    }), times=1)
                    nav.get_by_role("button", name=re.compile("^Advanced OFF")).click()
                    expect(page.get_by_role("heading", name="Reset PostgreSQL Catalog")).to_be_hidden()
                    page.get_by_text("Storage and database details", exact=True).click()
                    expect(page.get_by_role("heading", name="Reset PostgreSQL Catalog")).to_be_visible()
                    reconciliation = page.locator(".windows-catalog-settings")
                    expect(reconciliation.get_by_role("heading", name="Last comparison")).to_be_hidden()
                    reconciliation.locator(":scope > summary").click()
                    expect(reconciliation.locator(".snapshot-report-state")).to_contain_text(saved_error)
                    expect(reconciliation.get_by_role("button", name="Apply eligible changes")).to_be_disabled()
                    nav.get_by_role("button", name=re.compile("^Advanced ON")).click()
                    expect(page.get_by_role("heading", name="Reset PostgreSQL Catalog")).to_have_count(0)
                    page.get_by_role("button", name="Browse Music Library", exact=True).click()
                    chooser = page.locator(".server-directory-dialog")
                    expect(chooser.locator(".server-directory-current")).to_have_text(str(self.root / "music"))
                    chooser.get_by_role("button", name="Cancel").click()
                    scan_toggle = page.get_by_role("checkbox", name=re.compile("Scan Mode"))
                    scan_toggle.check()
                    page.get_by_role("button", name="Browse Scan Folder", exact=True).click()
                    directory_pattern = "**/api/settings/library-directories?**"
                    held_directory = []

                    def is_compilation_directory(request):
                        url = urlsplit(request.url)
                        return (url.path == "/api/settings/library-directories"
                                and dict(parse_qsl(url.query)).get("path") == str(comp.parent))

                    def hold_compilation_directory(route):
                        if is_compilation_directory(route.request):
                            held_directory.append(route)
                        else:
                            route.continue_()

                    page.route(directory_pattern, hold_compilation_directory)
                    with page.expect_request(is_compilation_directory):
                        chooser.get_by_role("button", name=re.compile("Compilations")).click()
                    choose_folder = chooser.get_by_role("button", name="Select this folder")
                    expect(choose_folder).to_be_disabled()
                    expect(chooser.get_by_role("button", name="Cancel")).to_be_enabled()
                    held_directory[0].continue_()
                    page.unroute(directory_pattern, hold_compilation_directory)
                    expect(chooser.locator(".server-directory-current")).to_have_text(str(comp.parent))
                    choose_folder.click()
                    expect(page.get_by_role("textbox", name="Scan Folder")).to_have_value(str(comp.parent))
                    nav.get_by_role("button", name="Connections").click()
                    expect(page.get_by_role("textbox", name="Credentials Path")).to_have_value(str(self.root / "credentials"))
                    nav.get_by_role("button", name="Processing & Logs").click()
                    expect(page.get_by_role("textbox", name="Logging Path")).to_have_value(str(self.root / "logs"))
                    status_options = page.locator(".status-bar-controls select")
                    self.assertEqual(status_options.count(), 3)
                    positions = [item.bounding_box() for item in status_options.all()]
                    self.assertEqual(len({entry["x"] for entry in positions}), 1)
                    self.assertEqual(sorted(entry["y"] for entry in positions), [entry["y"] for entry in positions])
                    page.evaluate("setStatus('Fixture artwork search', 'busy')")
                    status_preview = page.locator("#settingsStatusPreview")
                    expect(status_preview.locator(".status-workspace")).to_have_text("Fixture artwork search")
                    expect(status_preview.locator(".status-workspace")).to_have_css("color", palette["activity"])
                    expect(status_preview.locator(".status-rail")).to_have_css("order", "0")
                    sweep = status_preview.locator(".status-progress")
                    expect(sweep).to_have_css("animation-name", "progress")
                    expect(sweep).to_have_css("animation-direction", "alternate")
                    expect(sweep).to_have_css("background-image", re.compile(re.escape(palette["activity"])))
                    status_options.nth(1).select_option("Middle")
                    expect(status_preview.locator(".status-rail")).to_have_css("order", "2")
                    status_options.nth(1).select_option("Bottom")
                    status_options.nth(2).select_option("Large")
                    status_bars = page.locator("#status, #dialogActivity, #settingsStatusPreview")
                    text_rows = ".status-current:visible, .status-workspace:visible, .status-outcome:visible"
                    for bar in status_bars.all():
                        expect(bar).to_have_attribute("data-position", "bottom")
                        expect(bar.locator(".status-current")).to_have_css("font-size", "17px")
                        expect(bar.locator(".status-rail")).to_have_css("order", "5")
                        expect(bar.locator(text_rows)).to_have_count(3)
                    status_options.nth(0).select_option("Mild")
                    for bar in status_bars.all():
                        expect(bar.locator(text_rows)).to_have_count(2)
                    status_options.nth(0).select_option("Off")
                    for bar in status_bars.all():
                        expect(bar.locator(text_rows)).to_have_count(0)
                        expect(bar.locator(".status-rail")).to_be_visible()
                        expect(bar.locator(".status-rail")).to_have_css("height", "5px")
                    expect(sweep).to_have_css("animation-name", "progress")
                    runtime = app.state.context.runtime
                    save_runtime = page.get_by_role("button", name="Save Processing & Logs")
                    processing_mode = page.locator(".settings-fields-runtime .setting-field").filter(
                        has=page.get_by_text("Processing Mode", exact=True),
                    ).locator("select")
                    with runtime.job_scope, runtime.processing:
                        processing_mode.select_option("read")
                        with page.expect_response(
                            lambda reply: reply.url.endswith("/api/settings") and reply.request.method == "POST"
                        ) as blocked:
                            save_runtime.click()
                        self.assertEqual(blocked.value.status, 400, blocked.value.text())
                        expect(page.get_by_role("alert").filter(has_text="Wait for active artwork work")).to_be_visible()
                        processing_mode.select_option("write")
                        with page.expect_response(
                            lambda reply: reply.url.endswith("/api/settings/status-bar") and reply.request.method == "POST"
                        ) as status_save:
                            save_runtime.click()
                        self.assertTrue(status_save.value.ok, status_save.value.text())
                    page.wait_for_function("() => state.statusBar.intensity === 'Off'")
                    preferences = {"intensity": "Off", "position": "Bottom", "size": "Large"}
                    self.assertEqual(
                        tomllib.loads(self.config.read_text(encoding="utf-8"))["webgui_ui"]["status_bar"], preferences,
                    )
                    self.assertEqual(runtime.cfg["mode"], "write")
                    fresh_context = browser.new_context(
                        storage_state=page.context.storage_state(), reduced_motion="no-preference",
                    )
                    try:
                        fresh = fresh_context.new_page()
                        fresh.goto(page.url, wait_until="domcontentloaded")
                        expect(fresh.locator("#status")).to_have_attribute("data-intensity", "off")
                        expect(fresh.locator("#status")).to_have_attribute("data-size", "large")
                        expect(fresh.locator("#status")).to_have_attribute("data-position", "bottom")
                        header_rail = fresh.locator("#status .status-rail")
                        expect(header_rail).to_be_visible()
                        # Startup publishes its own status after the saved preferences appear.
                        fresh.wait_for_function("() => state.libraryReady && !state.artist && !jobsPolling")
                        fresh.evaluate("setStatus('Fixture artwork search', 'busy')")
                        header_sweep = header_rail.locator(".status-progress")
                        expect(header_sweep).to_be_visible()
                        expect(header_sweep).to_have_css("height", "5px")
                        expect(header_sweep).to_have_css("background-image", re.compile(re.escape(palette["activity"])))
                        expect(header_sweep).to_have_css("animation-name", "progress")
                        start = header_sweep.evaluate("(element) => getComputedStyle(element).backgroundPositionX")
                        fresh.wait_for_function(
                            """start => {
                                const style = getComputedStyle(document.querySelector("#status .status-progress"));
                                return style.animationName === "progress" && style.backgroundPositionX !== start;
                            }""",
                            arg=start,
                        )
                        fresh.evaluate("setStatus('Fixture artwork search complete', 'ready')")
                        expect(header_sweep).to_have_css("animation-name", "none")
                        expect(header_rail).to_be_visible()
                        fresh.set_viewport_size({"width": 1280, "height": 800})
                        expect(fresh.locator("html")).to_have_attribute("data-layout", "wide")
                        brand_box = fresh.locator("#libraryHead .brand").bounding_box()
                        bar_box = header_rail.bounding_box()
                        actions_box = fresh.locator("#navRight #fullscreenButton").bounding_box()
                        self.assertLess(brand_box["x"] + brand_box["width"], actions_box["x"])
                        self.assertLessEqual(bar_box["y"] + bar_box["height"], brand_box["y"])
                        self.assertGreater(bar_box["width"], 1200)
                        fresh.set_viewport_size({"width": 480, "height": 800})
                        expect(fresh.locator("html")).to_have_attribute("data-layout", "single")
                        brand_box = fresh.locator(".app-header .brand").bounding_box()
                        bar_box = header_rail.bounding_box()
                        self.assertLess(brand_box["x"] + brand_box["width"], bar_box["x"])
                        self.assertLess(bar_box["y"], brand_box["y"] + brand_box["height"])
                    finally:
                        fresh_context.close()
                    status_options.nth(0).select_option("Mild")
                    with page.expect_response(
                        lambda reply: reply.url.endswith("/api/settings/status-bar") and reply.request.method == "POST"
                    ) as status_save:
                        save_runtime.click()
                    self.assertTrue(status_save.value.ok, status_save.value.text())
                    page.wait_for_function("() => state.statusBar.intensity === 'Mild'")
                    expect(page.locator("#status")).to_have_attribute("data-intensity", "mild")
                    self.assertEqual(page.evaluate("async () => (await api('/api/settings')).config.webgui_ui.status_bar"), {
                        "intensity": "Mild", "position": "Bottom", "size": "Large",
                    })
                    status_options.nth(0).select_option("Off")
                    nav.get_by_role("button", name="Settings Files (.SPL)").click()
                    expect(page.locator("#status")).to_have_attribute("data-intensity", "mild")
                    export_link = page.get_by_role("link", name="EXPORT SETTINGS (.SPL)")
                    expect(export_link).to_have_css("text-align", "center")
                    backup_panel = page.locator(".backup-column").filter(has_text="Full Settings Backup")
                    with page.expect_download() as encrypted:
                        backup_panel.get_by_label("Add a password (optional)").fill("rendered test passphrase")
                        backup_panel.get_by_role("button", name="Back Up Settings (.SPL)").click()
                    chosen = encrypted.value
                    backup_panel.get_by_text("Restore Full Settings (.SPL)", exact=True).click()
                    backup_panel.get_by_label("Full WebGUI backup (.SPL)").set_input_files({
                        "name": chosen.suggested_filename, "mimeType": "application/octet-stream",
                        "buffer": chosen.path().read_bytes(),
                    })
                    expect(backup_panel.get_by_label("Enter the (optional) backup password")).to_be_visible()
                    backup_panel.get_by_role("button", name="Reset forgotten backup password").click()
                    reset = page.locator(".backup-reset-dialog")
                    reset.get_by_role("checkbox", name="Create a new backup after reset").check()
                    expect(reset.get_by_label("Add a password (optional)")).to_have_value("")
                    reset.get_by_role("button", name="Cancel").click()
                    expect(reset).to_have_count(0)
                    expect(backup_panel.locator('input[type="file"]')).not_to_have_value("")
                    nav.get_by_role("button", name="Artwork Enhancement").click()
                    enhancement = page.locator(".settings-fields-artwork-enhancement")
                    expect(enhancement.locator('input[type="range"]')).to_have_count(11)
                    expect(enhancement.get_by_role("heading", name="Resolution Range")).to_have_count(0)
                    expect(enhancement.get_by_role("heading", name="Filter Customization")).to_be_visible()
                    expect(enhancement.get_by_role("radio")).to_have_count(6)
                    expect(enhancement.get_by_role("radio", name="Default", exact=True)).to_be_checked()
                    enhancement.get_by_role("radio", name="Custom C").check()
                    enhancement.get_by_role("textbox", name="Custom C preset name").fill("Blue Proof")
                    for name, value in (("Sharpen", "-8"), ("Softness", "-9")):
                        slider = enhancement.get_by_role("slider", name=name, exact=True)
                        expect(slider).to_have_attribute("min", "-20")
                        expect(slider).to_have_attribute("max", "20")
                        slider.fill(value)
                    enhancement.get_by_role("slider", name="Tint").fill("35")
                    tint = enhancement.get_by_label("Choose Tint color")
                    with page.expect_response(lambda r: r.url.endswith("/api/settings/enhancement-preview")
                                              and r.request.post_data_json.get("upscale_tint_color") == "#1133cc") as preview:
                        tint.fill("#1133cc")
                    self.assertTrue(preview.value.ok, preview.value.text())
                    preview_values = preview.value.request.post_data_json
                    self.assertEqual((preview_values["upscale_sharpen_percent"], preview_values["upscale_softness_percent"]), (9, 8))
                    before = tomllib.loads(self.config.read_text(encoding="utf-8"))
                    self.assertEqual(before["output"]["upscale_tint_percent"], 0)
                    with page.expect_response(lambda r: r.url.endswith("/api/settings") and r.request.method == "POST") as applied:
                        enhancement.get_by_role("button", name="Apply", exact=True).click()
                    self.assertTrue(applied.value.ok, applied.value.text())
                    expect(page.locator("#statusText")).to_contain_text("Applied preset Blue Proof")
                    expect(enhancement.get_by_role("radio", name="Custom C")).to_be_checked()
                    persisted = tomllib.loads(self.config.read_text(encoding="utf-8"))
                    self.assertEqual(persisted["output"]["upscale_tint_color"], "#1133CC")
                    self.assertEqual(persisted["output"]["upscale_tint_percent"], 35)
                    self.assertEqual((persisted["output"]["upscale_sharpen_percent"], persisted["output"]["upscale_softness_percent"]), (9, 8))
                    saved_preset = persisted["webgui_ui"]["enhancement"]["adjustment_presets"][3]
                    self.assertEqual(saved_preset["name"], "Blue Proof")
                    self.assertEqual(saved_preset["values"][1:3], [-8, -9])
                    nav.get_by_role("button", name="Artwork Embedding").click()
                    embedding = page.locator(".settings-fields-artwork-embedding")
                    expect(embedding.get_by_role("heading", name="Image Directories")).to_be_visible()
                    expect(embedding.get_by_role("heading", name="File Features")).to_be_visible()
                    artist_directory = embedding.get_by_role("textbox", name="V/A / OST Artist Images Directory")
                    expect(artist_directory).to_have_attribute("readonly", "")
                    expect(artist_directory).to_have_value(str(self.root / "artist-art"))
                    sample_directory = embedding.get_by_role("textbox", name="Sample Images Directory")
                    sample_toggle = embedding.get_by_role("checkbox", name="Write Sample Cover Images")
                    sample_toggle.uncheck()
                    expect(sample_directory.locator("..")).to_have_class(re.compile("greyed-path"))
                    sample_toggle.check()
                    expect(sample_directory.locator("..")).not_to_have_class(re.compile("greyed-path"))
                    expect(sample_directory).to_have_attribute("readonly", "")
                    expect(sample_directory).to_have_value(str(self.root / "cache" / "samples"))
                    expect(embedding.get_by_role("heading", name="Resolution Range")).to_have_count(1)
                    nav.get_by_role("button", name="Artwork Enhancement").click()
                    expect(enhancement.get_by_role("textbox", name="Custom C preset name")).to_have_value("Blue Proof")
                    expect(enhancement.get_by_role("slider", name="Tint")).to_have_value("35")
                    expect(enhancement.get_by_role("slider", name="Sharpen", exact=True)).to_have_value("-8")
                    expect(enhancement.get_by_role("slider", name="Softness", exact=True)).to_have_value("-9")
                    expect(enhancement.locator(".enhancement-preview.adjusted img")).to_have_attribute(
                        "src", re.compile(r"^data:image/png;base64,")
                    )
                    enhancement.get_by_role("radio", name="Reset Custom Sliders").check()
                    expect(enhancement.get_by_role("radio", name="Custom C")).to_be_checked()
                    expect(enhancement.get_by_role("textbox", name="Custom C preset name")).to_have_value("Blue Proof")
                    self.assertEqual(enhancement.locator('input[type="range"]').evaluate_all(
                        "sliders => sliders.map(slider => Number(slider.value))"
                    ), [0] * 11)
                    expect(enhancement.get_by_label("Choose Tint color")).to_have_value("#1133cc")
                    self.assertEqual(tomllib.loads(self.config.read_text(encoding="utf-8"))["output"]["upscale_tint_percent"], 35)
                    factory = enhancement.get_by_role("button", name="Reset Default values to default")
                    expect(factory).to_have_attribute("title", "Reset Default values to default")
                    factory.click()
                    expect(enhancement.get_by_role("radio", name="Default", exact=True)).to_be_checked()
                    expect(enhancement.get_by_role("slider", name="Picture")).to_have_value("2")
                    expect(enhancement.get_by_role("slider", name="Tint")).to_have_value("0")
                    browser.close()
            finally:
                server.should_exit = True
                server_thread.join(timeout=15)
                self.assertFalse(server_thread.is_alive())

        self.runtime = Runtime(self.config, self.db)
        self.services = Services(self.runtime)


if __name__ == "__main__":
    unittest.main()
