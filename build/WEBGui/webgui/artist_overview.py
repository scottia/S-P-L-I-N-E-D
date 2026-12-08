"""Shared presentation cache. The existing native catalogs own Artist identity."""

from contextlib import contextmanager
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
import os
import stat
from pathlib import Path
import tempfile
import time

from webgui.storage import PATHS, artist_art_name_key

MAX_BYTES = 128 * 1024
REFRESH_SECONDS = 600
RETRY_SECONDS = 30
ATTEMPT_SECONDS = 90
ARTWORK_DIRECTORIES = {PATHS[purpose] for purpose in (
    "artist_art", "navidrome", "default_thumb_cache", "active_thumbs", "inactive_thumbs",
)}
TEXT = ("portrait", "banner", "biography", "biography_source", "external_url")
LISTS = ("genres", "similar", "top_songs")
CARD_CATEGORIES = {"artist", "various-artists", "soundtracks", "misc-curated", "misc-undefined", "fallback"}


def portable_reference(path, music, storage):
    for prefix, root in (("music", music), ("storage", storage.root)):
        try:
            relative = path.relative_to(root)
        except ValueError:
            continue
        reference = f"{prefix}/{relative.as_posix()}"
        if _reference_parts(reference):
            return reference
    return ""


def _reference_parts(reference):
    if not isinstance(reference, str) or any(char in reference for char in ("\\", ":", "\0")):
        return None
    prefix, _, suffix = reference.partition("/")
    parts = suffix.split("/")
    if (prefix == "music" or prefix == "storage" and parts[:3] == ["_shared", "art", "artist_art"]) and all(
        part and not part.endswith((".", " ")) for part in parts
    ):
        return prefix, parts
    return None


def resolve_reference(reference, music, storage, *, artwork=False):
    parts = _reference_parts(reference)
    if not parts:
        return None
    prefix, names = parts
    root = music if prefix == "music" else storage.path("artist_art")
    path = root.joinpath(*(names if prefix == "music" else names[3:]))
    if artwork and path.suffix.casefold() not in {".png", ".jpg", ".jpeg", ".webp"}:
        return None
    try:
        return path if path.resolve().is_relative_to(root.resolve()) else None
    except (OSError, RuntimeError):
        return None


def file_stamp(path, *, directory=False):
    try:
        status = path.lstat()
        if directory and stat.S_ISDIR(status.st_mode):
            return [status.st_mtime_ns, 0]
        if not directory and stat.S_ISREG(status.st_mode):
            return [status.st_mtime_ns, status.st_size]
    except OSError:
        pass
    return None


def _stamp_valid(stamp):
    return (isinstance(stamp, list) and len(stamp) == 2
            and all(type(value) is int and 0 <= value < 2**64 for value in stamp))


def _picture_valid(picture):
    return (isinstance(picture, dict) and bool(_reference_parts(picture.get("reference")))
            and _stamp_valid(picture.get("stamp")))


def _card_valid(card):
    if not isinstance(card, dict) or card.get("version") != 1:
        return False
    if not isinstance(card.get("mbid"), str) or not all(
        isinstance(card.get(field), list) and all(isinstance(value, str) for value in card[field])
        for field in ("roles", "genres", "indexed_tracks")
    ):
        return False
    albums = card.get("albums")
    if not isinstance(albums, dict) or not all(
        _reference_parts(folder) and folder.startswith("music/") and isinstance(album, dict)
        and all(isinstance(album.get(field), str) for field in (
            "title", "display_title", "year", "mbid", "cover_stem", "indexed_cover",
        ))
        and isinstance(album.get("category"), str) and album["category"] in CARD_CATEGORIES
        and type(album.get("featured")) is bool
        and (album.get("rating") is None or type(album["rating"]) is int and 0 <= album["rating"] <= 5)
        and (album.get("directory_stamp") is None or _stamp_valid(album["directory_stamp"]))
        and (album.get("cover") is None or _picture_valid(album["cover"]))
        for folder, album in albums.items()
    ):
        return False
    art = card.get("art")
    return art is None or (
        isinstance(art, dict) and isinstance(art.get("targets"), list) and isinstance(art.get("images"), list)
        and all(isinstance(target, dict) and _reference_parts(target.get("directory"))
                and isinstance(target.get("stem"), str) and _stamp_valid(target.get("stamp"))
                for target in art["targets"])
        and all(_picture_valid(image) and image.get("role") in ("artist", "banner")
                and all(type(image.get(field)) is int and 0 < image[field] < 2**32
                        for field in ("width", "height", "frames"))
                and isinstance(image.get("format"), str)
                for image in art["images"])
    )


def observation():
    return time.time_ns() // 1_000_000


def provider_key(server):
    return sha256(server.strip().rstrip("/").encode()).hexdigest() if server else ""


def overview(**fields):
    return {**dict.fromkeys(TEXT, ""), **{key: [] for key in LISTS}, **fields}


@lru_cache(maxsize=64)
def _decode(path, file_revision):
    with path.open("rb") as source:
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        return None
    profile = json.loads(data)
    if isinstance(profile, dict) and "card" in profile and (
        not _card_valid(profile["card"]) or type(profile.get("card_revision")) is not int
        or not 0 < profile["card_revision"] < 2**64
        or type(profile.get("card_seen", 0)) is not int or not 0 <= profile.get("card_seen", 0) < 2**64
    ):
        profile.pop("card", None)
        profile.pop("card_revision", None)
        profile.pop("card_seen", None)
    return profile


def _valid(section):
    return (isinstance(section, dict)
            and all(isinstance(section.get(key, ""), str) for key in TEXT)
            and all(isinstance(section.get(key, []), list) for key in LISTS)
            and all(isinstance(value, str) for key in ("genres", "top_songs") for value in section.get(key, []))
            and all(isinstance(item, dict) and all(
                isinstance(item.get(key, ""), str) for key in ("name", "artwork", "provider_id", "cover_id")
            ) for item in section.get("similar", [])))


def merge(section, update):
    result = overview(**section)
    for key in (*TEXT, *LISTS):
        if update.get(key) and key != "biography_source":
            result[key] = update[key]
    if update.get("biography"):
        result["biography_source"] = update.get("biography_source", "")
    if update.get("similar"):
        previous = {(item.get("provider_id"), item.get("cover_id")): item.get("artwork", "")
                    for item in section.get("similar", []) if item.get("cover_id")}
        result["similar"] = [
            {**item, "artwork": item.get("artwork") or previous.get((item.get("provider_id"), item.get("cover_id")), "")}
            for item in update["similar"]
        ]
    return result


class Store:
    def __init__(self, storage, artist):
        self.storage = storage
        self.artist = artist.strip()
        self.identity = artist_art_name_key(artist)
        self.path = storage.path("default_thumb_cache") / f"artist-{self.identity}-overview.json"

    def read(self):
        try:
            state = self.path.lstat()
            if not stat.S_ISREG(state.st_mode):
                return None
            profile = _decode(self.path, (state.st_ino, state.st_mtime_ns, state.st_ctime_ns, state.st_size))
            if (isinstance(profile, dict) and profile.get("version") == 1
                    and profile.get("identity") == self.identity and isinstance(profile.get("artist"), str)
                    and artist_art_name_key(profile["artist"]) == self.identity
                    and all(_valid(profile.get(key)) for key in ("local", "provider"))
                    and all(type(profile.get(key)) is int and 0 <= profile[key] < 2**64
                            for key in ("local_revision", "provider_revision", "attempt_revision", "retry_at"))
                    and all(isinstance(profile.get(key), str) for key in ("provider_key", "attempt_key"))
                    and type(profile.get("refreshing")) is bool):
                normalized = {
                    **profile, "local": overview(**profile["local"]), "provider": overview(**profile["provider"]),
                }
                for section in ("local", "provider"):
                    normalized[section]["similar"] = [
                        {**dict.fromkeys(("name", "artwork", "provider_id", "cover_id"), ""), **item}
                        for item in normalized[section]["similar"]
                    ]
                return normalized
        except (OSError, ValueError):
            pass
        return None

    @staticmethod
    def provider_for(profile, key):
        return profile["provider"] if profile and key and profile["provider_key"] == key else overview()

    @staticmethod
    def delay(profile, key):
        return max(0, profile["retry_at"] - int(time.time())) if profile and key and profile["attempt_key"] == key else 0

    def _empty(self):
        return dict(version=1, identity=self.identity, artist=self.artist,
                    local=overview(), local_revision=0, provider=overview(), provider_key="", provider_revision=0,
                    attempt_key="", attempt_revision=0, retry_at=0, refreshing=False)

    @contextmanager
    def _publication(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        claim = self.path.with_suffix(".json.pending")
        for attempt in range(7):
            try:
                with claim.open("xb"):
                    pass
                break
            except FileExistsError:
                if attempt == 6:
                    raise
                time.sleep(0.01)
        try:
            profile = self.read()
            if profile is None and (self.path.exists() or self.path.is_symlink()):
                raise ValueError("Existing Artist Overview is incompatible")
            yield deepcopy(profile) or self._empty()
        finally:
            claim.unlink(missing_ok=True)

    def _write(self, profile):
        data = json.dumps(profile, ensure_ascii=False, separators=(",", ":")).encode()
        if len(data) > MAX_BYTES:
            raise ValueError("Artist Overview exceeds the shared cache limit")
        fd, name = tempfile.mkstemp(prefix=f".{self.path.stem}-", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)

    def save_local(self, seen, local):
        current = self.read()
        if local == overview() or current and current["local"] == local:
            return
        try:
            with self._publication() as profile:
                combined = merge(profile["local"], local)
                if seen > profile["local_revision"] and profile["local"] != combined:
                    profile.update(local=combined, local_revision=seen)
                    self._write(profile)
        except (OSError, ValueError):
            pass

    def save_card(self, expected_revision, card, *, seen):
        if not _card_valid(card):
            return False
        current = self.read()
        if current and current.get("card") == card:
            return current.get("card_revision") == expected_revision
        try:
            with self._publication() as profile:
                if (profile.get("card_revision", 0) != expected_revision
                        or profile.get("card_seen", 0) > seen or expected_revision >= 2**64 - 1):
                    return False
                if profile.get("card") != card:
                    profile.update(card=card, card_revision=expected_revision + 1, card_seen=seen)
                    self._write(profile)
                return True
        except (OSError, ValueError):
            return False

    def begin(self, key, force=False):
        if not key:
            return None

        def may_start(profile):
            return (profile["retry_at"] <= int(time.time())
                    or not profile["refreshing"] and (profile["attempt_key"] != key or force))

        current = self.read()
        if current and not may_start(current):
            return None
        try:
            with self._publication() as profile:
                if not may_start(profile):
                    return None
                revision = profile["attempt_revision"] + 1
                if revision >= 2**64:
                    return None
                profile.update(attempt_revision=revision, attempt_key=key,
                               refreshing=True, retry_at=int(time.time()) + ATTEMPT_SECONDS)
                self._write(profile)
                return revision
        except (OSError, ValueError):
            return None

    def finish(self, key, revision, data):
        if data and not any(data.get(field) for field in (*TEXT, *LISTS) if field != "biography_source"):
            data = None
        try:
            with self._publication() as profile:
                if profile["attempt_key"] != key or profile["attempt_revision"] != revision or not profile["refreshing"]:
                    return
                profile.update(refreshing=False, retry_at=int(time.time()) + (
                    REFRESH_SECONDS if data is not None else RETRY_SECONDS
                ))
                if data and data != overview():
                    profile.update(provider=merge(self.provider_for(profile, key), data),
                                   provider_key=key, provider_revision=revision)
                self._write(profile)
        except (OSError, ValueError):
            pass

    def reference(self, path):
        if isinstance(path, Path):
            try:
                relative = path.relative_to(self.storage.root).as_posix()
                return relative if self.artwork(relative) else ""
            except ValueError:
                pass
        return ""

    def artwork(self, reference):
        parent, _, name = reference.rpartition("/")
        if (parent not in ARTWORK_DIRECTORIES or not name or any(char in name for char in ("\\", ":", "\0"))
                or Path(name).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}):
            return None
        path = self.storage.root / reference
        try:
            if not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(self.storage.root):
                return path
        except OSError:
            pass
        return None
