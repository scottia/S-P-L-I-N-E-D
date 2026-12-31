"""Local music index, COMP choices and explicit per-picture review."""
from dataclasses import astuple, dataclass
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import uuid

from mutagen.flac import FLAC
from mutagen.id3 import ID3
from PIL import Image, ImageOps

from .backend.artwork import digest, replace_embedded_artwork, verify_front
from .storage import local_path

FORMATS = (".flac", ".mp3")
COVERS = ("cover.jpg", "cover.jpeg", "cover.png", "cover.webp")


def mbid(value):
    try:
        parsed = uuid.UUID(value.strip())
        return str(parsed) if parsed.int and len(value.strip()) == 36 else ""
    except ValueError:
        return ""


def media(cfg, rel):
    path = Path(rel)
    if (not path.parts or path.anchor or ":" in rel or "\\" in rel
            or any(p.casefold() in ("..", "v2_common", "v4_common") for p in path.parts)):
        raise ValueError("Expected a library-relative path")
    root = local_path(cfg["music"])
    if "v4_common" in (part.casefold() for part in root.parts):
        raise ValueError("Choose a separate music root")
    return local_path(root / path)


@dataclass
class Track:
    path: str
    album_key: str
    album: str
    artist: str
    title: str
    recording: str
    release_id: str
    compilation: int
    cover: str
    source_track: str
    participants: str
    song_key: str | None
    credits: list[str]

    def row(self):
        return astuple(self)[:-1]


def metadata(path):
    if path.suffix.lower() == ".flac":
        tags = FLAC(path)
        return dict(artist=tags.get("artist", [""])[0], album=tags.get("album", [""])[0],
                    title=tags.get("title", [""])[0], recording=tags.get("musicbrainz_trackid", [""])[0],
                    release_id=tags.get("musicbrainz_albumid", [""])[0],
                    credits=tags.get("musicbrainz_artistid", []))
    tags = ID3(path)
    fields = {f.desc.casefold(): f.text for f in tags.getall("TXXX")}
    recording = next((u.data.decode("ascii") for u in tags.getall("UFID")
                      if u.owner == "http://musicbrainz.org"), fields.get("musicbrainz track id", [""])[0])
    return dict(artist=str(tags.get("TPE1", "")), album=str(tags.get("TALB", "")),
                title=str(tags.get("TIT2", "")), recording=recording,
                release_id=fields.get("musicbrainz album id", [""])[0],
                credits=fields.get("musicbrainz artist id", []))


def song_title(title):
    # Preserve version words (live, remix, etc.) and accents.
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFC", title).casefold() if c.isalnum())


def song_key(title, credits):
    """Index only complete imported evidence. Never infer a credit from a display name."""
    title = song_title(title)
    if not title or not credits or not all(c.strip() for c in credits):
        return None
    key = json.dumps([sorted(set(credits)), title],
                     ensure_ascii=False, separators=(",", ":"))
    return key if len(key.encode()) < 2000 else None


def read_track(cfg, rel, imported=None, *, covers=None):
    folder = Path(rel).parent
    path = Path(rel)
    if covers is not None:
        if folder not in covers:
            directory = media(cfg, rel).parent
            with os.scandir(directory) as entries:
                names = {e.name for e in entries if e.is_file(follow_symlinks=False)}
            cover = next(((folder / f).as_posix() for f in COVERS if f in names), "")
            covers[folder] = names, cover
        names, cover = covers[folder]
        if path.name not in names:
            raise ValueError(f"Missing track {rel}")
    else:
        path = media(cfg, rel)
        if not path.is_file():
            raise ValueError(f"Missing track {rel}")
        cover = next(((folder / f).as_posix() for f in COVERS
                      if media(cfg, (folder / f).as_posix()).is_file()), "")
    if (not rel or "\\" in rel or ":" in rel or path.suffix.lower() not in FORMATS
            or Path(rel).as_posix() != rel):
        raise ValueError("Expected a library-relative track")
    return track_record(cfg, rel, imported, cover)


def track_record(cfg, rel, imported, cover=""):
    """Build the same credit and song keys for live and imported metadata."""
    folder = Path(rel).parent
    comp = bool(cfg["comp_folder"]) and folder.is_relative_to(cfg["comp_folder"])
    if imported is None:
        record = metadata(media(cfg, rel))
        key = "folder:" + (folder.as_posix() if folder.parts else "")
        credits = list(filter(None, map(mbid, record["credits"])))
    else:
        record = imported
        if not record["album_id"] or not record["track_id"]:
            raise ValueError("Missing Navidrome identity")
        key = f'nd:{cfg["navidrome"]}:{record["album_id"]}'
        credits = [c for c in record["credits"] if c.strip()]
        comp = comp or record["compilation"]
    participants = record.get("participants", {})
    match = song_key(record["title"], record["credits"]) if imported is not None else None
    return Track(rel, key, record["album"], record["artist"], record["title"],
                 mbid(record["recording"]), mbid(record["release_id"]), int(comp), cover,
                 record.get("track_id", ""), json.dumps(participants), match, credits)


def index(storage, cfg, *, projection=None):
    root = local_path(cfg["music"])
    if storage.root.is_relative_to(root) or root.is_relative_to(storage.root):
        raise ValueError("Keep music and setup directories separate")
    if cfg["navidrome"]:
        tracks, ids, paths, covers = [], set(), set(), {}
        digest = sha256()
        with local_path(storage.config_file.with_name("navidrome.jsonl")).open("rb") as stream:
            for line in stream:
                item = json.loads(line)
                if "scope" in item:
                    if (not tracks or item["scope"] != cfg["navidrome"] or item["count"] != len(tracks)
                            or item.get("sha256", digest.hexdigest()) != digest.hexdigest()
                            or stream.readline()):
                        break
                    if projection is not None:
                        if not item.get("artists") or not item.get("sha256"):
                            raise ValueError("Connected mode needs a complete API directory")
                        digest.update(line)
                        projection.update(item, sha256=digest.hexdigest())
                    return tracks
                digest.update(line)
                if item["track_id"] in ids or item["path"] in paths:
                    raise ValueError("Duplicate Navidrome track or file")
                ids.add(item["track_id"])
                paths.add(item["path"])
                tracks.append(read_track(cfg, item["path"], item, covers=covers if projection is not None else None))
        raise ValueError("Incomplete or unrelated Navidrome import")

    def fail(error):
        raise error

    tracks = []
    for folder, dirs, files in os.walk(root, onerror=fail):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.casefold() not in ("v2_common", "v4_common")]
        for d in dirs:
            local_path(Path(folder) / d)
        for name in files:
            if not name.startswith(".") and Path(name).suffix.lower() in FORMATS:
                tracks.append(read_track(cfg, (Path(folder) / name).relative_to(root).as_posix()))
    return tracks


QUERY = """
SELECT t.path AS target, t.artist, t.title, t.album, t.compilation, t.recording, t.release_id,
       c.album_key, c.cover, c.album AS source_album, c.picture_digest
FROM tracks t LEFT JOIN local_covers c ON t.path=c.target
"""


def choices(db, offset=0, search=""):
    return db.execute(QUERY + """
        WHERE strpos(lower(t.artist || ' ' || t.title || ' ' || t.album),lower(%s)) > 0
        ORDER BY t.compilation DESC, t.path, c.album_key, c.cover LIMIT 100 OFFSET %s
        """, (search, offset)).fetchall()


def prepare(db, cfg, target, album_key, cover):
    selected = db.execute(QUERY + " WHERE t.path=%s AND c.album_key=%s AND c.cover=%s",
                          (target, album_key, cover)).fetchone()
    if not selected:
        raise ValueError("Select an indexed picture for this recording")
    path = media(cfg, target)
    original = digest(path)
    info = metadata(path)
    for key in ("recording", "release_id"):
        current = mbid(info[key])
        if selected[key] and current != selected[key] and (current or not cfg["navidrome"]):
            raise ValueError("Track identity changed. Refresh before continuing.")
    source = media(cfg, cover)
    if selected["picture_digest"]:
        frames = ID3(source).getall("APIC") if source.suffix.lower() == ".mp3" else FLAC(source).pictures
        fronts = [p.data for p in frames if int(p.type) == 3]
        if len(fronts) != 1 or sha256(fronts[0]).hexdigest() != selected["picture_digest"]:
            raise ValueError("The previously verified picture has changed")
        raw = picture = fronts[0]
        with Image.open(BytesIO(picture)) as image:
            if image.size != (cfg["side"], cfg["side"]):
                raise ValueError("The verified picture is a different size")
            image.load()
    else:
        raw = source.read_bytes()
        output = BytesIO()
        with Image.open(BytesIO(raw)) as image:
            ImageOps.fit(image.convert("RGB"), (cfg["side"], cfg["side"]),
                         method=Image.Resampling.LANCZOS).save(output, "PNG")
        picture = output.getvalue()
    source_hash = sha256(raw).hexdigest()
    token = sha256(json.dumps([cfg, selected, original, source_hash, sha256(picture).hexdigest()],
                              sort_keys=True).encode()).hexdigest()
    return token, picture, source_hash, original, selected["recording"]


def embed(db, cfg, target, album_key, cover, token):
    current, picture, source_hash, original, recording = prepare(db, cfg, target, album_key, cover)
    if token != current:
        raise ValueError("This review changed. Preview the track again.")
    path = media(cfg, target)
    if digest(path) != original:
        raise ValueError("The track changed")
    try:
        verify_front(path, picture)
    except ValueError:
        replace_embedded_artwork(path, picture, "png", dict(width=cfg["side"], height=cfg["side"]),
                                 expected=original)
    verify_front(path, picture)
    db.execute("""
        INSERT INTO verified_art VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT(path) DO UPDATE SET recording=excluded.recording,
        source_album=excluded.source_album, source_digest=excluded.source_digest,
        picture_digest=excluded.picture_digest, side=excluded.side
    """, (target, recording, album_key, source_hash, sha256(picture).hexdigest(), cfg["side"]))
