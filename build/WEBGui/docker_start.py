"""Container startup for the splined WebGUI service."""
import os
from pathlib import Path
import sys
import tempfile
import time

import psycopg

from webgui import database
from webgui.setup import settings, setup
from webgui.storage import WEB_PATHS, installation_storage, local_path


# Only the WebGUI bind points. Never walk the library or change ownership of
# existing contents, parent directories, PostgreSQL data or Windows storage.
BIND_DIRS = (
    "_cache", "_config/webgui", "_credentials/webgui", "_shared",
    "_backups/config/webgui", "_backups/db_backups/postgres",
    "_logs/postgres", "_logs/history/postgres",
)


def drop_privileges(storage=None):
    if os.geteuid() != 0:
        return
    uid = int(os.getenv("SPLINED_UID", "1000"))
    gid = int(os.getenv("SPLINED_GID", "1000"))
    if min(uid, gid) <= 0:
        raise ValueError("SPLINED_UID and SPLINED_GID must be positive")
    if storage:
        for name in BIND_DIRS:
            folder = local_path(storage.root / name)
            if not folder.exists():
                continue
            fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                if os.fstat(fd).st_uid == 0:
                    with os.scandir(fd) as entries:
                        if next(entries, None) is None:
                            os.fchown(fd, uid, gid)
            finally:
                os.close(fd)
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)


def wait_for_database(storage, first_start):
    deadline = time.monotonic() + 60
    while True:
        try:
            if first_start:
                database.prepare_production_database()
            with database.connect(storage) as db:
                if first_start:
                    database.require_empty(db)
            return
        except psycopg.OperationalError:
            if time.monotonic() >= deadline:
                raise SystemExit("Cannot reach splined_v4. Check PostgreSQL connectivity, "
                                 "login and database availability.") from None
            time.sleep(2)


def prepare(storage):
    if not os.getenv("SPLINED_WEB_TOKEN", "").strip():
        raise ValueError("Set SPLINED_WEB_TOKEN for administrator setup and recovery")
    if os.getenv("PGDATABASE") != database.PRODUCTION_DATABASE:
        raise ValueError("Set PGDATABASE=splined_v4 for the production splined service")
    database.external_connection()
    config = storage.config_file
    first_start = not config.exists()
    if first_start:
        if not config.parent.is_dir():
            raise ValueError("Mount the production v4_common/_config/webgui directory")
        if (storage.credential("postgres").exists()
                or local_path(config.with_name("workspace.toml")).exists()):
            raise ValueError("Incomplete installation. Check the production configuration mount")
    else:
        settings(storage)
    wait_for_database(storage, first_start)
    if first_start:
        for key in WEB_PATHS - {"pgdata"}:
            storage.path(key).mkdir(parents=True, exist_ok=True, mode=0o700)
        # Use normal setup in temporary storage. Only the configuration belongs
        # on the bind mount. The external server owns PGDATA and the password.
        with tempfile.TemporaryDirectory() as temp:
            ready = setup(Path(temp) / "v4_common", "/music", "Compilations", 1200,
                          external_postgres=True)
            payload = ready.config_file.read_bytes()
            with config.open("xb") as handle:
                handle.write(payload)
        print("WebGUI ready for administrator setup in the browser.")


def main(command):
    # Preserve explicit CLI commands (including webgui.setup) and the original
    # preconfigured postgres.secret installation when PGDATABASE is absent.
    serve = command[:4] == ["python", "-m", "uvicorn", "webgui.server:application"]
    external = serve and "PGDATABASE" in os.environ
    try:
        storage = installation_storage() if serve else None
        drop_privileges(storage if external else None)
        if external:
            prepare(storage)
    except (ValueError, OSError) as error:
        raise SystemExit(f"Cannot start splined. {error}. Verify SPLINED_STORAGE_ROOT "
                         "and its matching v4_common mounts.") from None
    os.execvp(command[0], command)


if __name__ == "__main__":
    main(sys.argv[1:])
