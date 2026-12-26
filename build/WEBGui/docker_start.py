"""Check the existing v4 installation before starting the GHCR WebGUI."""
import os
import sys
import time

import psycopg

from webgui import database
from webgui.setup import settings
from webgui.storage import installation_storage


def check_installation():
    # The existing Compose deployment uses the external server login. Keep the
    # separate postgres.secret setup and its /v4_common default unchanged.
    os.environ.setdefault("SPLINED_STORAGE_ROOT", "/splined/v4_common")
    try:
        storage = installation_storage()
    except ValueError as exc:
        raise ValueError("Set SPLINED_STORAGE_ROOT and bind destinations to "
                         "/splined/v4_common. Leave v2_common untouched.") from exc
    if not os.getenv("SPLINED_WEB_TOKEN", "").strip():
        raise ValueError("Set SPLINED_WEB_TOKEN for administrator access")
    database.dev_connection()
    if not storage.config_file.is_file():
        raise ValueError("Mount the existing v4_common/_config/webgui directory with config.toml")
    owner = settings(storage)["installation"]
    deadline = time.monotonic() + 60
    while True:
        try:
            with database.connect(storage) as db:
                db.execute("SET TRANSACTION READ ONLY")
                if not db.execute("SELECT to_regclass('public.installation') AS id").fetchone()["id"]:
                    raise ValueError("No v4 installation in the selected database. Check PGHOST and PGDATABASE")
                database.assert_owner(db, owner)
            return
        except psycopg.OperationalError:
            if time.monotonic() >= deadline:
                raise SystemExit("Cannot reach the existing WebGUI database. Check "
                                 "PGHOST, PGPORT, PGDATABASE and the PostgreSQL login.") from None
            time.sleep(2)


def main(command):
    # Preserve explicit CLI commands such as python -m webgui.setup.
    if "PGDATABASE" in os.environ and command[:4] == [
        "python", "-m", "uvicorn", "webgui.server:application"
    ]:
        try:
            check_installation()
        except (ValueError, OSError, KeyError, psycopg.Error) as error:
            raise SystemExit(f"Cannot start splined. {error}") from None
    os.execvp(command[0], command)


if __name__ == "__main__":
    main(sys.argv[1:])
