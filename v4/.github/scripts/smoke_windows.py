"""Launch the packaged executable against a throwaway configuration."""
from pathlib import Path
import os
import sqlite3
import struct
import subprocess
import tempfile
import time


def smoke(exe):
    with exe.open("rb") as stream:
        stream.seek(0x3C)
        stream.seek(struct.unpack("<I", stream.read(4))[0])
        if stream.read(6) != b"PE\x00\x00\x64\x86":
            raise ValueError("Expected an AMD64 Windows executable")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "v4_common"
        cfg = root / "_config/windows/config.toml"
        db = root / "_db/sqlite/workspace-v4.sqlite"
        music = Path(tmp) / "music"
        music.mkdir()
        cfg.parent.mkdir(parents=True)
        db.parent.mkdir(parents=True)
        identity = os.urandom(16).hex()
        cfg.write_text(f'installation = "{identity}"\nmusic = "{music.as_posix()}"\n'
                       'side = 1200\ncomp_folder = "Compilations"\nnavidrome = ""\n', encoding="utf8")
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        trace = Path(tmp) / "startup.log"
        env = dict(os.environ, SPLINED_STORAGE_ROOT=str(root),
                   SPLINED_INTERNAL_STATE_ROOT=tmp, SPLINED_STARTUP_TRACE_PATH=str(trace))
        with subprocess.Popen([exe], cwd=tmp, startupinfo=startup, env=env) as proc:
            try:
                for _ in range(150):
                    time.sleep(0.2)
                    if proc.poll() is not None:
                        raise RuntimeError("Windows exited before opening the artwork workspace")
                    if trace.exists() and "startup-ui-create end" in trace.read_text(encoding="utf8"):
                        time.sleep(1)
                        if proc.poll() is None:
                            break
                else:
                    raise RuntimeError("Windows did not open the artwork workspace")
                if db.exists() or (root / "_db/postgres").exists():
                    raise RuntimeError("Setup touched a different catalog")
            finally:
                if proc.poll() is None:
                    proc.terminate()
        with subprocess.Popen([exe, "--local-matches"], cwd=tmp,
                              startupinfo=startup, env=env) as proc:
            try:
                for _ in range(100):
                    time.sleep(0.2)
                    if proc.poll() is not None:
                        raise RuntimeError("The portable client exited during startup")
                    if db.exists():
                        try:
                            con = sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)
                            try:
                                row = con.execute("SELECT owner_id,client FROM installation").fetchone()
                                tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                            finally:
                                con.close()
                            if row == (identity, "windows"):
                                if not {"albums", "tracks", "compilation_track_artwork", "navidrome_links", "embed_jobs"} <= tables:
                                    raise RuntimeError("Incomplete Windows workspace")
                                if list(db.parent.glob("*.sqlite")) != [db]:
                                    raise RuntimeError("Unexpected additional Windows database")
                                return
                        except sqlite3.OperationalError:
                            continue
                raise RuntimeError("The executable did not open its own fresh library")
            finally:
                if proc.poll() is None:
                    proc.terminate()


if __name__ == "__main__":
    smoke(Path("quick-portable/splined.exe").resolve(strict=True))
