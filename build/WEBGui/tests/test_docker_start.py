"""Check switching an existing WebGUI installation to the GHCR image."""
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import psycopg
from fastapi.testclient import TestClient

import docker_start
from test_clients import TOKEN, disposable_postgres, enroll, fixture
from webgui import database
from webgui.server import create_app
from webgui.setup import settings, setup
from webgui.storage import Storage


class ContainerStartup(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.storage = Storage(self.root / "v4_common")
        self.login = dict(PGHOST="127.0.0.1", PGUSER="existing_login",
                          PGPASSWORD=secrets.token_urlsafe(24), PGDATABASE="splined_dev4",
                          SPLINED_WEB_TOKEN=TOKEN, SPLINED_STORAGE_ROOT=str(self.storage.root))

    def test_invalid_mount_or_login_never_opens_postgres(self):
        with patch("psycopg.connect") as connect, patch.dict(os.environ, self.login):
            for key, value in (("PGDATABASE", "splined"), ("PGDATABASE", ""),
                               ("PGHOST", ""), ("PGUSER", ""), ("PGPASSWORD", ""),
                               ("SPLINED_STORAGE_ROOT", str(self.root / "v2_common")),
                               ("SPLINED_STORAGE_ROOT", ""), ("SPLINED_WEB_TOKEN", " ")):
                with self.subTest(key=key, value=value), patch.dict(os.environ, {key: value}):
                    with self.assertRaises(ValueError):
                        docker_start.check_installation()
            with self.assertRaisesRegex(ValueError, "config.toml"):
                docker_start.check_installation()
            connect.assert_not_called()
        self.assertFalse(self.storage.root.exists())

    def test_transient_connection_failure_is_bounded(self):
        setup(self.storage.root, self.root, "Compilations", 64, external_postgres=True)
        with patch.dict(os.environ, self.login), \
             patch("docker_start.time.monotonic", side_effect=[0, 1, 61]), \
             patch("docker_start.time.sleep") as sleep, \
             patch.object(database, "connect", side_effect=psycopg.OperationalError("private")):
            with self.assertRaises(SystemExit) as result:
                docker_start.check_installation()
            sleep.assert_called_once_with(2)
            self.assertNotIn("private", str(result.exception))

    def test_file_setup_and_cli_bypass_external_check(self):
        with patch("docker_start.check_installation") as check, patch("os.execvp") as execute:
            with patch.dict(os.environ, self.login):
                docker_start.main(["python", "-m", "webgui.setup"])
            with patch.dict(os.environ, {}, clear=True):
                docker_start.main(["python", "-m", "uvicorn", "webgui.server:application"])
            check.assert_not_called()
            self.assertEqual(execute.call_count, 2)

    @unittest.skipUnless(os.getenv("SPLINED_TEST_PG_BIN"), "requires disposable PostgreSQL")
    def test_switch_preserves_existing_admin_and_tracks(self):
        pg = setup(self.root / "server" / "v4_common", self.root, "Compilations", 64)
        disposable_postgres(self, pg)
        with database.connect(pg) as admin:
            admin.execute(psycopg.sql.SQL("CREATE ROLE existing_login LOGIN CREATEDB PASSWORD {}")
                          .format(psycopg.sql.Literal(self.login["PGPASSWORD"])))
        self.login["PGPORT"] = os.environ["SPLINED_PG_PORT"]
        music = self.root / "music"
        fixture(music)
        setup(self.storage.root, music, "Compilations", 64, external_postgres=True)
        with patch.dict(os.environ, self.login):
            database.prepare_dev_database()
            with self.assertRaisesRegex(ValueError, "No v4 installation"):
                docker_start.check_installation()
            with TestClient(create_app(self.storage, token=TOKEN)) as candidate:
                candidate.headers["X-Splined"] = "review"
                enroll(candidate)
                self.assertEqual(candidate.post("/refresh", json={}).json(), {"tracks": 2})
            config = self.storage.config_file.read_bytes()
            owner = settings(self.storage)["installation"]
        with database.connect(pg) as admin:
            admin.execute("ALTER ROLE existing_login NOCREATEDB")
        with patch.dict(os.environ, self.login), patch.object(database, "prepare_dev_database") as create:
            other = setup(self.root / "other" / "v4_common", music, "Compilations", 64,
                          external_postgres=True)
            with patch.dict(os.environ, SPLINED_STORAGE_ROOT=str(other.root)):
                with self.assertRaisesRegex(ValueError, "another installation"):
                    docker_start.check_installation()
            docker_start.check_installation()
            with TestClient(create_app(self.storage, token=TOKEN)) as production:
                production.headers["X-Splined"] = "review"
                self.assertFalse(production.get("/api/status").json()["admin_setup_required"])
                self.assertEqual(production.get("/tracks").status_code, 401)
            create.assert_not_called()
            with database.connect(self.storage) as db:
                database.assert_owner(db, owner)
                self.assertEqual(db.execute("SELECT count(*) AS n FROM public.tracks").fetchone()["n"], 2)
            self.assertEqual(self.storage.config_file.read_bytes(), config)
            self.assertFalse(self.storage.credential("postgres").exists())
