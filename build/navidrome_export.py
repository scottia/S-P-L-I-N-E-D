"""Project one authorized Navidrome library from a consistent, offline backup."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import tempfile


def export(snapshot, server, library, config):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", server) or library < 1:
        raise ValueError("Supply a local server label and a positive library number")
    if config.name not in ("webgui", "windows") or config.parent.name != "_config" or (
            config.parent.parent.name != "v4_common" or not (config / "config.toml").is_file()):
        raise ValueError("Choose this client's initialized v4 configuration directory")
    source = snapshot.absolute()
    for path in [config.absolute(), source]:
        if any(p.is_symlink() or p.is_junction() or p.name.casefold() == "v2_common"
               or p.name == ".." for p in (path, *path.parents)):
            raise ValueError("Use direct local paths")
    if any(part.casefold() == "v4_common" for part in source.parts):
        raise ValueError("Provide a separate Navidrome backup")
    scope = f"{server}:{library}"
    target = config / "navidrome.jsonl"
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='media_file' AND type='table'").fetchone():
            raise ValueError("Expected a Navidrome backup")
        rows = db.execute("""
            SELECT id, path, album_id, album, artist, title, compilation, participants,
                   mbz_recording_id, mbz_album_id, track_number, disc_number
            FROM media_file WHERE library_id=? AND missing=0
        """, (library,))
        tmp = tempfile.NamedTemporaryFile(dir=config, mode="w", encoding="utf8", delete=False)
        try:
            with tmp:
                count = 0
                for r in rows:
                    path = PurePosixPath(r["path"].replace("\\", "/"))
                    if path.is_absolute() or ".." in path.parts or ":" in str(path):
                        raise ValueError("Expected library-relative paths")
                    if path.suffix.lower() not in (".mp3", ".flac"):
                        continue
                    if not r["album_id"] or not r["id"]:
                        raise ValueError("Missing Navidrome album or media identity")
                    roles = json.loads(r["participants"] or "{}")
                    credits = [a["id"] for a in roles.get("artist", []) if a.get("id")]
                    row = dict(path=str(path), album_id=r["album_id"], track_id=r["id"],
                               artist=r["artist"] or "", title=r["title"] or "", album=r["album"] or "",
                               recording=r["mbz_recording_id"] or "", release_id=r["mbz_album_id"] or "",
                               compilation=bool(r["compilation"]), credits=credits,
                               participants=dict(roles=roles, disc=r["disc_number"], track=r["track_number"]))
                    tmp.write(json.dumps(row, ensure_ascii=False) + "\n")
                    count += 1
                if not count:
                    raise ValueError("No supported tracks in the selected library")
                tmp.write(json.dumps({"scope":scope, "count":count}) + "\n")
            os.replace(tmp.name, target)
            return count
        finally:
            Path(tmp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("server", help="stable server label, without credentials")
    parser.add_argument("library", type=int)
    parser.add_argument("config", type=Path)
    print(export(**vars(parser.parse_args())), "tracks ready for refresh")
