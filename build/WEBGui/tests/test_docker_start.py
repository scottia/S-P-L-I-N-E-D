"""Production image setup uses only temporary storage and a disposable server."""
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import psycopg
from fastapi.testclient import TestClient

import docker_start
from test_clients import TOKEN, disposable_postgres, enroll
from webgui import database
from webgui.server import create_app
from webgui.setup import settings, setup
from webgui.storage import Storage


class ProductionStartup(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Storage(self.root / "v4_common")
        for name in docker_start.BIND_DIRS:
            (self.store.root / name).mkdir(parents=True)
        self.login = dict(PGHOST="127.0.0.1", PGUSER="web_login",
                          PGPASSWORD=secrets.token_urlsafe(24), PGDATABASE="splined_v4",
                          SPLINED_WEB_TOKEN=TOKEN, SPLINED_STORAGE_ROOT=str(self.store.root))

    def test_invalid_environment_never_opens_postgres(self):
        with patch("psycopg.connect") as connect, patch.dict(os.environ, self.login):
            for key, value in (("PGDATABASE", "splined"), ("PGDATABASE", "splined_dev4"),
                               ("PGDATABASE", ""), ("PGUSER", ""), ("PGPASSWORD", ""),
                               ("PGHOST", ""), ("SPLINED_WEB_TOKEN", " ")):
                with self.subTest(key=key, value=value), patch.dict(os.environ, {key: value}):
                    with self.assertRaises(ValueError):
                        docker_start.prepare(self.store)
            with patch.dict(os.environ, SPLINED_STORAGE_ROOT=str(self.root / "v2_common")):
                with self.assertRaisesRegex(SystemExit, "SPLINED_STORAGE_ROOT"):
                    docker_start.main(["python", "-m", "uvicorn", "webgui.server:application"])
            connect.assert_not_called()
        self.assertFalse(self.store.config_file.exists())

    def test_incomplete_install_preserves_secrets(self):
        self.store.credential("postgres").write_text("fixture")
        with patch.dict(os.environ, self.login), patch("psycopg.connect") as connect:
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                docker_start.prepare(self.store)
            connect.assert_not_called()
        self.assertEqual(self.store.credential("postgres").read_text(), "fixture")
        self.assertFalse(self.store.config_file.exists())

    def test_retry_is_bounded_and_does_not_expose_credentials(self):
        failure = psycopg.OperationalError("sensitive detail")
        with patch("docker_start.time.monotonic", side_effect=[0, 1, 61]), \
             patch("docker_start.time.sleep") as sleep, \
             patch.object(database, "prepare_production_database", side_effect=failure):
            with self.assertRaises(SystemExit) as result:
                docker_start.wait_for_database(self.store, True)
            sleep.assert_called_once_with(2)
            self.assertNotIn("sensitive detail", str(result.exception))

    @unittest.skipUnless(os.getenv("SPLINED_TEST_PG_BIN"), "requires disposable PostgreSQL")
    def test_first_start_and_restart_with_existing_login(self):
        fixture = setup(self.root / "pg" / "v4_common", self.root, "Compilations", 64)
        disposable_postgres(self, fixture)
        self.login["PGPORT"] = os.environ["SPLINED_PG_PORT"]
        admin = dict(host="127.0.0.1", port=self.login["PGPORT"], user="splined_v4",
                     dbname="postgres", password=fixture.credential("postgres").read_text())
        with psycopg.connect(**admin, autocommit=True) as db:
            db.execute("ALTER DATABASE splined_v4 RENAME TO unused_fixture")
            db.execute(psycopg.sql.SQL("CREATE ROLE web_login LOGIN CREATEDB PASSWORD {}")
                       .format(psycopg.sql.Literal(self.login["PGPASSWORD"])))
        with patch.dict(os.environ, self.login):
            docker_start.prepare(self.store)
            config = self.store.config_file.read_bytes()
            self.assertEqual(settings(self.store)["music"], "/music")
            self.assertFalse(self.store.credential("postgres").exists())
            self.assertFalse(self.store.path("pgdata").exists())
            self.assertNotIn(self.login["PGPASSWORD"].encode(), config)
            with TestClient(create_app(self.store, token=TOKEN)) as client:
                enroll(client)
                self.assertTrue(client.get("/api/status").json()["database_ready"])
            with psycopg.connect(**admin, autocommit=True) as db:
                db.execute("ALTER ROLE web_login NOCREATEDB")
            with patch.object(database, "prepare_production_database") as create:
                docker_start.prepare(self.store)
                create.assert_not_called()
            self.assertEqual(self.store.config_file.read_bytes(), config)
            with TestClient(create_app(self.store, token=TOKEN)) as client:
                self.assertFalse(client.get("/api/status").json()["admin_setup_required"])
                self.assertEqual(client.get("/tracks").status_code, 401)
            other = Storage(self.root / "other" / "v4_common")
            other.config_file.parent.mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, "nonempty"):
                docker_start.prepare(other)
            self.assertFalse(other.config_file.exists())
