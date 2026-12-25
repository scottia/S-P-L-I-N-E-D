"""Project one authorized Navidrome library from a consistent, offline backup."""
import argparse
from contextlib import closing
import hashlib
import json
import time
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import tempfile


# Only library fields cross this boundary. In particular, never export raw tags,
# annotations, playback state or credentials from the server backup.
OPTIONAL_FIELDS = (
    "album_artist", "date", "original_date", "release_date", "genre",
    "mbz_artist_id", "mbz_album_artist_id", "mbz_release_group_id",
    "mbz_release_track_id", "has_cover_art", "album_artist_id", "artist_id", "size", "duration",
)


def signature(path):
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def export(snapshot, server, library, config, *, artists=None):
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
    before = signature(source)
    if any(Path(str(source) + suffix).exists() for suffix in ("-wal", "-journal")):
        raise ValueError("Use a completed standalone Navidrome backup")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='media_file' AND type='table'").fetchone():
            raise ValueError("Expected a Navidrome backup")
        if artists is not None:
            authorized = {row[0] for row in db.execute(
                "SELECT artist_id FROM library_artist WHERE library_id=?", (library,))}
            if not authorized or authorized != artists.keys():
                raise ValueError("API and backup artist identities differ. Wait for a current backup.")
            state = db.execute("SELECT total_songs,full_scan_in_progress FROM library WHERE id=?",
                               (library,)).fetchone()
            if not state or state[1]:
                raise ValueError("Incomplete Navidrome backup")
        columns = {item["name"] for item in db.execute("PRAGMA table_info(media_file)")}
        extra = [field for field in OPTIONAL_FIELDS if field in columns]
        fields = "".join(", " + name for name in extra)
        rows = db.execute(f"""
            SELECT id, path, album_id, album, artist, title, compilation, participants,
                   mbz_recording_id, mbz_album_id, track_number, disc_number{fields}
            FROM media_file NOT INDEXED WHERE library_id=? AND missing=0
        """, (library,))
        tmp = tempfile.NamedTemporaryFile(dir=config, mode="wb", delete=False)
        try:
            with tmp:
                digest = hashlib.sha256()
                seen_paths, seen_tracks = set(), set()
                count = 0
                for r in rows:
                    path = PurePosixPath(r["path"].replace("\\", "/"))
                    if path.is_absolute() or ".." in path.parts or ":" in str(path):
                        raise ValueError("Expected library-relative paths")
                    if path.suffix.lower() not in (".mp3", ".flac"):
                        continue
                    if not r["album_id"] or not r["id"]:
                        raise ValueError("Missing Navidrome album or media identity")
                    if str(path) in seen_paths or r["id"] in seen_tracks:
                        raise ValueError("Duplicate Navidrome path or track")
                    seen_paths.add(str(path))
                    seen_tracks.add(r["id"])
                    roles = json.loads(r["participants"] or "{}")
                    credits = [a["id"] for a in roles.get("artist", []) if a.get("id")]
                    row = dict(path=str(path), album_id=r["album_id"], track_id=r["id"],
                               artist=r["artist"] or "", title=r["title"] or "", album=r["album"] or "",
                               recording=r["mbz_recording_id"] or "", release_id=r["mbz_album_id"] or "",
                               compilation=bool(r["compilation"]), credits=credits,
                               participants=dict(roles=roles, disc=r["disc_number"], track=r["track_number"],
                                                 **{name: r[name] for name in extra}))
                    if artists is not None:
                        if any(a["id"] not in artists for values in roles.values() for a in values):
                            raise ValueError("Artist not in selected library")
                        if str(path) != r["path"]:
                            raise ValueError("A connected library needs canonical relative paths")
                    line = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
                    tmp.write(line)
                    digest.update(line)
                    count += 1
                if not count:
                    raise ValueError("No supported tracks in the selected library")
                footer = {"scope": scope, "count": count, "sha256": digest.hexdigest()}
                if artists is not None:
                    if count != state[0]:
                        raise ValueError("The selected library has missing or unsupported tracks")
                    footer["artists"] = artists
                tmp.write((json.dumps(footer, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
            if signature(source) != before:
                raise ValueError("Backup changed during export. Retry with a complete backup.")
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
    parser.add_argument("--interval-minutes", type=int, default=0,
                        help="Watch a periodically replaced offline backup (0 = run once)")
    parser.add_argument("--api-credential", type=Path,
                        help="Client Navidrome credential file. Include the complete API artist directory.")
    args = parser.parse_args()
    if args.api_credential:
        from navidrome_inventory import client_transport, inventory
        call = client_transport(args.api_credential)
    if args.interval_minutes < 0:
        parser.error("Choose a positive interval or zero for a single export")
    last = None
    while True:
        try:
            source = args.snapshot
            if source.is_dir():
                source = max(source.glob("navidrome_backup_*.db"), key=lambda file: file.stat().st_mtime_ns)
            current = signature(source)
            if current != last or not (args.config / "navidrome.jsonl").is_file():
                artists = inventory(call, args.library) if args.api_credential else None
                count = export(source, args.server, args.library, args.config, artists=artists)
                print(count, "tracks ready for refresh", flush=True)
                last = current
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            if not args.interval_minutes:
                raise
            print(f"Export deferred ({type(exc).__name__}). Last complete export retained.", flush=True)
        if not args.interval_minutes:
            break
        time.sleep(60 * args.interval_minutes)
