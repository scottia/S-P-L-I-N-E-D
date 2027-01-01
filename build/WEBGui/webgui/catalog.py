"""Browser catalog and bounded image handles for the SPLINED WebGUI."""

from __future__ import annotations

import base64
from collections import Counter, OrderedDict
from collections.abc import Callable
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
import hashlib
import hmac
from hashlib import sha256
from html import unescape
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import re
import secrets
from stat import S_ISREG
import tempfile
import time
import psycopg
from threading import BoundedSemaphore, Lock, Thread
from urllib.parse import quote, urlsplit
from uuid import UUID
import unicodedata

from PIL import Image, ImageChops, ImageOps, ImageStat
from mutagen import File as MutagenFile
from mutagen.id3 import ID3, ID3NoHeaderError
from mutagen.flac import Picture
import requests

from splined import artist_art_result_settings, atomic_write, valid_mbid
from splined_artist_art import ArtistAlbum, ArtistArtTarget, artist_targets, local_candidates, saved_package
import splined_artist_unicode as artist_unicode
from splined_artist_separator import ArtistSeparator, parse as parse_artist_separator
from splined_compilation_authority_policy import replace_embedded_artwork
from splined_media_tags import first_artist_value, read_album_tags
from interaction.artist_search import ArtistImage, discover_artist_images, discover_artist_profile, order_artist_images
from webgui.artist_overview import (
    Store as OverviewStore, file_stamp, observation, overview, portable_reference,
    provider_key, resolve_reference,
)
from webgui.storage import artist_art_name_key, navidrome_artwork_filename
from webgui.workspace_database import Database
from webgui import imaging
from webgui.provider_requests import MusicBrainzOptions
from webgui.comp_report_policy import (
    artist_names_compatible,
    comp_report_policy,
    normalize_artist_name,
)
from webgui.media_state_policy import classify_media_state


ASSETS = Path(__file__).with_name("static")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
AUDIO_EXTENSIONS = {".mp3", ".flac", ".m4a", ".mp4", ".ogg", ".opus", ".wav", ".aiff", ".aif"}
LOGGER = logging.getLogger("uvicorn.error")
DEFAULT_ARTIST_SEPARATOR_REGEX = r"(?i)(?: / | feat\. | feat | ft\. | ft |; )"
ARTIST_CREDIT_SEPARATOR = "\x1f"
FALLBACK_LIBRARY_GROUPS = frozenset({"fallback", "misc-curated"})
ARTIST_PROJECTION_CACHE_KEY = "webgui:artist-projection:v2"
ARTIST_CREDIT_EVIDENCE_VERSION = 13
ARTIST_SEARCH_NAVIDROME_VARIANT = "web-artist-search-native-v1"
WEB_ARTIST_CLASSIFICATION = "webgui-artist-classification-v1"
WEB_ARTIST_PRESENTATION = "webgui-artist-presentation-v1"
ARTIST_PRESENTATION_FIELDS = (
    "missing_artist_art", "has_missing_album_art", "has_albums_remaining",
    "has_embedding_issues", "all_albums_complete",
)
WEB_ALBUM_CLASSIFICATION = "webgui-album-classification-v1"
WEB_ALBUM_MISMATCH = "webgui-album-mismatch-v1"
WEB_COVER_CLASSIFICATION = "webgui-album-cover-classification-v1"
WEB_COMP_CLASSIFICATION = "webgui-comp-classification-v1"


class AlbumThumbnailMissing(KeyError):
    """The album or its usable local cover is absent from this snapshot."""


class ArtistProjectionPending(RuntimeError):
    """The requested inventory's local Artist projection is still warming."""


class NavidromeNotFound(ValueError):
    """Navidrome answered but no longer has the requested ID."""


def _artist_credit_pattern(separator_regex: str) -> re.Pattern[str]:
    try:
        return re.compile(separator_regex)
    except re.error:
        return re.compile(DEFAULT_ARTIST_SEPARATOR_REGEX)


def explicit_artist_credits(
    track_artist: str,
    separator_regex: str = DEFAULT_ARTIST_SEPARATOR_REGEX,
) -> tuple[str, ...]:
    """Return ordered Artist credits without guessing joined band names.

    ASCII Unit Separator is the PostgreSQL-safe durable representation of a
    real multi-value Artist/TPE1 tag and always wins. NUL remains accepted at
    SQLite/reconciliation boundaries. The configured separator is used only
    when a tag (or a strict numbered filename credit) arrived as one joined
    string.
    """
    value = str(track_artist or "")
    normalized = value.replace("\0", ARTIST_CREDIT_SEPARATOR)
    parts = (
        normalized.split(ARTIST_CREDIT_SEPARATOR)
        if ARTIST_CREDIT_SEPARATOR in normalized
        else _artist_credit_pattern(separator_regex).split(normalized)
    )
    return tuple(dict.fromkeys(credit.strip() for credit in parts if credit.strip()))


def potential_collaboration_credits(value: str) -> tuple[str, ...]:
    """Mirror Windows' guarded Artist-presentation credit expansion.

    A real multi-value Artist tag is always separable. Human-readable ``&``
    and comma joins are only *potential* collaborations; callers must still
    require an independently indexed Artist before exposing either part.
    """
    raw = str(value or "")
    normalized = raw.replace("\0", ARTIST_CREDIT_SEPARATOR)
    explicit = ARTIST_CREDIT_SEPARATOR in normalized
    parts = normalized.split(ARTIST_CREDIT_SEPARATOR)
    if not explicit:
        parts = [piece for credit in parts for piece in credit.split(" & ")]
        parts = [piece for credit in parts for piece in credit.split(", ")]
    result: list[str] = []
    seen: set[str] = set()
    for part in parts:
        display = part.strip()
        identity = normalized_artist_identity(display)
        if display and identity and identity not in seen:
            seen.add(identity)
            result.append(display)
    return tuple(result) or ((raw.strip(),) if raw.strip() else ())


def artist_credit_position(
    track_artist: str,
    artist: str,
    separator_regex: str = DEFAULT_ARTIST_SEPARATOR_REGEX,
) -> int | None:
    """Match Windows' explicit and joined multi-artist credit rules."""
    selected = artist.strip().casefold()
    if not selected:
        return None
    for position, credit in enumerate(
        explicit_artist_credits(track_artist, separator_regex)
    ):
        if credit.casefold() == selected:
            return position
    selected_identity = normalized_artist_identity(artist)
    for position, credit in enumerate(potential_collaboration_credits(track_artist)):
        if normalized_artist_identity(credit) == selected_identity:
            return position
    return None


def projected_artist_id(name: str) -> str:
    """Stable UI identity for an Artist credited only on another owner's Album."""
    identity = normalized_artist_identity(name)
    return "credit:" + sha256(identity.encode("utf-8")).hexdigest()[:32]


def indexed_track_credit_values(
    track_artist: str,
    title: str = "",
    path: str = "",
    separator_regex: str = DEFAULT_ARTIST_SEPARATOR_REGEX,
) -> tuple[str, ...]:
    """Return explicit tags plus strict numbered-filename Artist credits.

    Some historical media stores the Album Artist in the track Artist field
    while preserving the real multi-Artist credit in the canonical
    ``disc-track - Artists - Title`` name. Windows/Navidrome exposes those
    appearances. Accept only that numbered convention so ordinary song titles
    containing an Artist name cannot manufacture a Featured appearance.
    """
    tagged = str(track_artist or "").strip()
    # A real multi-value ARTIST/TPE1 field is authoritative.  Do not append
    # the human-readable filename credit as another Artist identity: a file
    # such as ``Rob Wasserman & Aaron Neville`` would otherwise manufacture a
    # third, combined Artist beside the two correctly tagged performers.
    if len(explicit_artist_credits(tagged, separator_regex)) > 1:
        return (tagged,)

    values = [tagged]
    for candidate in (str(title or ""), Path(str(path or "")).stem):
        match = re.match(r"^\s*(?:\d+-)?\d+\s+-\s+(.+?)\s+-\s+.+$", candidate)
        if match:
            values.append(match.group(1).strip())
    return tuple(dict.fromkeys(value for value in values if value))


def indexed_comp_track_matches_artist(credits: tuple[str, ...], artist: str) -> bool:
    """Match an already selected Artist using Windows' indexed COMP credit rules."""
    selected = artist.strip().casefold()
    if not selected:
        return False
    for credit in credits:
        tagged = credit.replace(ARTIST_CREDIT_SEPARATOR, "\0")
        if artist_names_compatible(tagged, artist):
            return True
        readable = re.split(r" & | feat\. | featuring | ft\. | with |[\0;]", tagged, flags=re.I)
        if any(part.strip().casefold() == selected for part in readable):
            return True
    return False


_CATALOG_OWNER_SEPARATOR = re.compile(r" (?:feat\.?|ft\.?|featuring|&) ", re.IGNORECASE | re.ASCII)
_CATALOG_OWNER_FEATURE = re.compile(r" (?:feat\.?|ft\.?|featuring) ", re.IGNORECASE | re.ASCII)
_CATALOG_MBID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE | re.ASCII,
)


def ordered_artist_mbids(value: object) -> list[str]:
    return [match.group().lower() for match in _CATALOG_MBID.finditer(str(value or ""))]


def _numbered_catalog_credit(value: str) -> str | None:
    fields = [field.strip() for field in value.split(" - ", 3)]
    if len(fields) >= 3 and fields[1] and fields[2]:
        if re.fullmatch(r"[0-9]+(?:-[0-9]+)*", fields[0]):
            return fields[1]
    return None


def catalog_credit_slots(
    track_artist: str, artist_mbids: str, title: str, filename: str,
    owner: str, separator: ArtistSeparator,
) -> list[tuple[str, int | None, str | None, bool]]:
    """Return name, tagged position, paired ID and explicit-evidence flag."""
    def clean(parts):
        return [part.strip() for part in parts if part.strip()]

    tagged = clean(track_artist.replace("\0", ARTIST_CREDIT_SEPARATOR).split(ARTIST_CREDIT_SEPARATOR))
    ids = ordered_artist_mbids(artist_mbids)

    def bind(names, positional, explicit):
        ids_match = positional and len(names) == len(ids)
        return [
            (name, index if positional else None, ids[index] if ids_match else None, explicit)
            for index, name in enumerate(names)
        ]

    if len(tagged) > 1:
        return bind(tagged, True, True)
    joined = tagged[0] if tagged else ""
    for delimiter in ("/", " & ", ", "):
        names = clean(joined.split(delimiter))
        if len(names) > 1 and len(names) == len(ids):
            return bind(names, True, True)
    owner_key = artist_unicode.casefold(owner.strip())
    # A backslash in one local value is positional evidence only with the
    # physical owner as the first credit and exact ordered ID cardinality.
    if owner_key and len(ids) > 1 and "\\" in joined:
        names = clean(joined.split("\\"))
        if len(names) == len(ids) and artist_unicode.casefold(names[0]) == owner_key:
            return bind(names, True, True)

    def configured_names(value: str) -> list[str]:
        return clean(separator.split(value))

    configured = configured_names(joined)
    if len(configured) > 1 and len(configured) == len(ids):
        return bind(configured, True, True)

    def anchored(value: str, allow_ampersand: bool) -> list[str] | None:
        if not owner_key or artist_unicode.casefold(value.strip()) == owner_key:
            return None
        pattern = _CATALOG_OWNER_SEPARATOR if allow_ampersand else _CATALOG_OWNER_FEATURE
        for match in pattern.finditer(value):
            lead, guest = value[:match.start()].strip(), value[match.end():].strip()
            if not lead or not guest:
                continue
            ampersand = match.group() == " & "
            if not ampersand and not separator.full_match(match.group()):
                continue
            if artist_unicode.casefold(lead) == owner_key or (
                ampersand and artist_unicode.casefold(guest) == owner_key
            ):
                return [lead, guest]
        return None

    if names := anchored(joined, not ids):
        return bind(names, False, True)
    if (
        len(configured) > 1
        and artist_unicode.casefold(configured[0]) == owner_key
        and configured == clean(joined.split(";"))
    ):
        return bind(configured, False, True)
    if len(configured) > 1 and not ids and artist_unicode.casefold(joined) != owner_key:
        return bind(configured, False, True)
    credits = bind(tagged, True, True)
    for text in (title, filename):
        value = _numbered_catalog_credit(text)
        if not value or any(
            artist_unicode.casefold(credit[0]) == artist_unicode.casefold(value)
            for credit in credits
        ):
            continue
        names = anchored(value, True)
        if names is None:
            names = configured_names(value)
            if " & " in value and len(names) < 2:
                continue
        credits.extend(bind(names, False, False))
    return credits


def normalized_artist_identity(value: str) -> str:
    """Return the display identity without rewriting stored Artist/Album IDs."""
    normalized = artist_unicode.normalized_fold(str(value or ""))
    return "".join(character for character in normalized if artist_unicode.alphanumeric(character))


def artist_directory_identity(value: object) -> str:
    """Return the identity used to reject synthetic direct ``artist.*`` roots.

    Synthetic roots such as ``[Soundtracks]`` and ``[Various Artists]`` can
    contain an unqualified ``artist.*`` for an entirely different performer.
    Artist folders may carry stable disambiguation suffixes (for example
    ``Beyonce-One``), so ordinary non-synthetic directories stay eligible.
    """
    return normalized_artist_identity(str(value or "").replace("&", "and")).removeprefix("the")


def provider_artist_genres(detail: object) -> list[str]:
    """Collect Artist and Album genres from one bounded OpenSubsonic result."""
    if not isinstance(detail, dict):
        return []
    albums = detail.get("album") or []
    if isinstance(albums, dict):
        albums = [albums]
    values = [detail, *(item for item in albums if isinstance(item, dict))]
    genres: set[str] = set()
    for item in values:
        genre = str(item.get("genre") or "").strip()
        if genre:
            genres.add(genre)
        listed = item.get("genres") or []
        if isinstance(listed, (str, dict)):
            listed = [listed]
        for value in listed:
            if isinstance(value, dict):
                value = value.get("name")
            value = str(value or "").strip()
            if value:
                genres.add(value)
    return sorted(genres, key=lambda name: (name.casefold(), name))


def artist_search_literal(value: object) -> str:
    """Unicode search text that retains literal punctuation."""
    return artist_unicode.search_literal(str(value or ""))


def artist_search_matches(query: object, candidate: object) -> bool:
    """Match literal punctuation first, then catalog-equivalent identity."""
    literal_query = artist_search_literal(query)
    if not literal_query:
        return True
    if literal_query in artist_search_literal(candidate):
        return True
    identity_query = normalized_artist_identity(query)
    return bool(
        identity_query
        and identity_query in normalized_artist_identity(candidate)
    )


def library_search(query: str):
    """Text search only. Never use a display spelling to associate IDs."""
    literal = artist_search_literal(query)
    compact = normalized_artist_identity(literal.replace("&", " and "))

    def matches(value):
        text = artist_search_literal(value)
        return literal in text or bool(
            compact and compact in normalized_artist_identity(text.replace("&", " and "))
        )

    return matches


def synthetic_album_artist(value: str) -> bool:
    """Return true for catalog owners that are not selectable real Artists.

    Soundtrack and Various Artists folders remain first-class Album owners, but
    their identified releases are projected into each credited real Artist's
    overview instead of manufacturing duplicate Artist sidebar identities.
    """
    return normalized_artist_identity(value) in {
        "soundtrack",
        "soundtracks",
        "variousartist",
        "variousartists",
    }


def artist_display_sort_key(value: object) -> str:
    """Sort visible Artist names without discarding meaningful punctuation.

    Canonical identity remains deliberately punctuation-insensitive so this
    presentation change cannot split one Artist into duplicate catalog rows.
    """
    return artist_unicode.sort_key(str(value or ""))


def normalized_album_identity(value: str) -> str:
    return "".join(
        character.casefold()
        for character in unicodedata.normalize("NFKC", str(value or ""))
        if character.isalnum()
    )


def inside(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=True).relative_to(root.resolve(strict=True))
        return True
    except (OSError, ValueError):
        return False




def _comp_cover_files(folder, directory_stamp):
    # One directory scan per album, even when checking hundreds of tracks.
    return tuple(p for p in folder.iterdir() if p.stem.casefold() == "cover"
                 and p.suffix.casefold() in IMAGE_EXTENSIONS)


def _comp_cover_digest(path, stamp):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


_cached_comp_cover_files = lru_cache(maxsize=128)(_comp_cover_files)
_cached_comp_cover_digest = lru_cache(maxsize=256)(_comp_cover_digest)


def _comp_cover_sample(source):
    """Compare the full front in color, including resized/re-encoded copies."""
    with Image.open(source) as image:
        if image.width * image.height > 64 * 1024 * 1024:
            return None
        image.seek(0)
        image.thumbnail((128, 128), Image.Resampling.LANCZOS)
        front = ImageOps.exif_transpose(image)
        return front.width / front.height, front.convert("RGB").resize((64, 64), Image.Resampling.LANCZOS)


@lru_cache(maxsize=256)
def _comp_folder_sample(path, stamp):
    return _comp_cover_sample(path)


def _same_comp_front(left, right):
    if not left or not right or abs(left[0] / right[0] - 1) > .02:
        return False
    # Only exclude near-identical copies from bulk work. Similar layouts,
    # matching dimensions or a single common color aren't sufficient evidence.
    diff = ImageChops.difference(left[1], right[1])
    return max(high for _, high in diff.getextrema()) <= 18 and max(ImageStat.Stat(diff).rms) <= 3


def animated_canonical_cover(folder: Path) -> bool:
    try:
        path = folder / "cover.webp"
        if not S_ISREG(path.lstat().st_mode):
            return False
        with path.open("rb") as stream:
            header = stream.read(21)
        return (len(header) == 21 and header[:4] == b"RIFF"
                and header[8:16] == b"WEBPVP8X" and bool(header[20] & 2))
    except OSError:
        return False


def image_metadata(path: Path) -> dict[str, object]:
    with Image.open(path) as image:
        width, height = image.size
        image_format = str(image.format or path.suffix.removeprefix(".")).upper()
        frames = int(getattr(image, "n_frames", 1) or 1)
    return {
        "name": path.name,
        "width": width,
        "height": height,
        "bytes": path.stat().st_size,
        "format": image_format,
        "frames": frames,
        "animated": image_format == "WEBP" and frames > 1,
    }


def embedded_track_artwork_bytes(path: Path, *, strict: bool = False) -> bytes | None:
    """Read the typed front cover that Windows/Lofty treats as CoverFront."""
    artwork: bytes | None = None
    try:
        if path.suffix.casefold() == ".mp3":
            frames = ID3(path).getall("APIC")
            artwork = next((frame.data for frame in frames if frame.type == 3), None)
        else:
            audio = MutagenFile(path)
            if audio is not None:
                pictures = getattr(audio, "pictures", None)
                if pictures:
                    artwork = next(
                        (picture.data for picture in pictures if picture.type == 3),
                        None,
                    )
                tags = audio.tags
                getall = getattr(tags, "getall", None)
                if artwork is None and callable(getall):
                    # WAV and AIFF carry ID3 APIC frames even though their
                    # audio container is not MP3.
                    artwork = next(
                        (frame.data for frame in getall("APIC") if frame.type == 3),
                        None,
                    )
                if artwork is None and tags:
                    # MP4 covr is an explicitly cover-art atom and does not
                    # expose the ID3/FLAC picture-type distinction.
                    covers = tags.get("covr")
                    if covers:
                        artwork = bytes(covers[0])
                    else:
                        for raw in tags.get("metadata_block_picture", []):
                            picture = Picture(base64.b64decode(raw))
                            if picture.type == 3:
                                artwork = picture.data
                                break
    except ID3NoHeaderError:
        return None
    except (OSError, ValueError):
        if strict:
            raise
        return None
    return artwork


def comp_preview_jpeg(artwork: bytes | Path, side: int = 80) -> bytes | None:
    """Render just the first frame for COMP display, independent of the embed source."""
    try:
        with Image.open(artwork if isinstance(artwork, Path) else BytesIO(artwork)) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"} or image.width * image.height > 64 * 1024 * 1024:
                return None
            image.seek(0)
            image.thumbnail((side, side), Image.Resampling.LANCZOS)
            output = BytesIO()
            ImageOps.exif_transpose(image).convert("RGB").save(output, format="JPEG", quality=90 if side > 160 else 82)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    return output.getvalue()


def _comp_row_thumbnail(artwork: bytes) -> str | None:
    thumbnail = comp_preview_jpeg(artwork)
    return "data:image/jpeg;base64," + base64.b64encode(thumbnail).decode("ascii") if thumbnail else None


def embedded_track_image(path: Path, *, cache: Path | None = None) -> bytes | None:
    artwork = embedded_track_artwork_bytes(path)
    if not artwork:
        return None
    try:
        with Image.open(BytesIO(artwork)) as opened:
            extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}.get(opened.format)
            if extension is None or opened.width * opened.height > 64 * 1024 * 1024:
                return None
            image = ImageOps.exif_transpose(opened)
            image.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
            output = BytesIO()
            image.convert("RGB").save(output, format="PNG")
    except (OSError, ValueError, Image.DecompressionBombError):
        return None

    # Cache the verified front picture itself. The browser's rendered PNG
    # is a response variant, and never creates another persistent file.
    if cache is not None:
        path = cache / f"front-{sha256(artwork).hexdigest()}.{extension}"
        try:
            if not path.is_file() or path.is_symlink() or path.read_bytes() != artwork:
                cache.mkdir(parents=True, exist_ok=True)
                atomic_write(path, artwork)
        except OSError:
            pass
    return output.getvalue()


def embedded_album_artwork_summary(
    paths: list[Path], preferred_side: int, *,
    album_id: str = "", cover: Path | None = None, verify_pixels: bool = False,
) -> dict[str, object]:
    """Return the same bounded Selected Artwork facts shown by Windows.

    Missing or unreadable front-cover frames remain part of the track count.
    The current-art ribbon describes the largest readable frame, while the
    footer reports the aggregate embedded bytes for the selected Album only.
    """
    infos: list[tuple[int, int, int] | None] = []
    # Bind Save Album to the local cover and each reviewed front picture.
    # The full-size cover and its embedded thumbnails can be different sizes.
    pictures = []
    for path in paths:
        artwork = embedded_track_artwork_bytes(path)
        if not artwork:
            infos.append(None)
            continue
        try:
            with Image.open(BytesIO(artwork)) as opened:
                opened.verify()
            with Image.open(BytesIO(artwork)) as opened:
                if verify_pixels:
                    opened.load()
                infos.append((int(opened.width), int(opened.height), len(artwork)))
            if cover:
                pictures.append((str(path), hashlib.sha256(artwork).hexdigest()))
        except (OSError, ValueError, SyntaxError):
            infos.append(None)

    readable = [info for info in infos if info is not None]
    dimensions = [(width, height) for width, height, _ in readable]
    resolution_varying = bool(dimensions) and any(
        dimension != dimensions[0] for dimension in dimensions[1:]
    )
    if not dimensions:
        resolution = "No embedded art"
    elif resolution_varying:
        resolution = "Varying Size"
    else:
        resolution = f"{dimensions[0][0]} × {dimensions[0][1]}"

    current = max(
        readable,
        key=lambda info: (info[0] * info[1], info[2]),
        default=None,
    )
    varying = bool(current) and any(info != current for info in infos)
    below_preference = any(
        info is None or info[0] < preferred_side or info[1] < preferred_side
        for info in infos
    )
    # Physical readback requires exact square dimensions. The footer must not
    # mark a large-but-wrong or nonsquare embedded image as preferred quality.
    outside_preference = any(
        info is None or info[0] != preferred_side or info[1] != preferred_side
        for info in infos
    )
    signature = ""
    if album_id and cover and pictures and not outside_preference:
        with cover.open("rb") as stream:
            cover_hash = hashlib.file_digest(stream, "sha256").hexdigest()
            if verify_pixels:
                stream.seek(0)
                with Image.open(stream) as full:
                    full.load()
        evidence = [album_id, str(cover), cover_hash, sorted(pictures)]
        signature = hashlib.sha256(json.dumps(evidence).encode()).hexdigest()
    return {
        "save_existing_sha256": signature,
        "track_count": len(infos),
        "embedded_count": len(readable),
        "resolution": resolution,
        "bytes": sum(info[2] for info in readable),
        "below_preference": below_preference,
        "outside_preference": outside_preference,
        "varying": varying,
        "current_width": current[0] if current else 0,
        "current_height": current[1] if current else 0,
        "current_bytes": current[2] if current else 0,
    }


@dataclass
class Catalog:
    navidrome_directory = None
    navidrome_connected = False
    music: Path
    database: Database | Path
    artist_art: Path
    credentials: Path
    various_artist_path: Path | None = None
    soundtracks_path: Path | None = None
    curated_compilations_path: Path | None = None
    categories: dict[str, str] = field(default_factory=dict)
    comp_thumbnail_side: int = 1200
    allow_comp_repairs: bool = False
    cover_stem: str = "cover"
    cache: Path | None = None
    temporary_cache: Path | None = None
    preview_cache: Path | None = None
    storage: object | None = None
    artist_separator_regex: str = DEFAULT_ARTIST_SEPARATOR_REGEX
    artist_separator_blocked: bool = False
    artist_sources: tuple[str, ...] = (
        "fanarttv", "deezer", "lastfm", "discogs", "itunes", "navidrome"
    )
    musicbrainz_settings: Callable[[], MusicBrainzOptions | None] | None = field(default=None, repr=False)
    musicbrainz_headers: Callable[[], dict[str, str]] | None = field(default=None, repr=False)
    artist_art_settings: dict[str, bool | int] = field(default_factory=lambda: artist_art_result_settings({}))
    images: dict[str, Path | bytes] = field(default_factory=dict)
    metadata_cache: dict[str, dict[str, object]] = field(default_factory=dict)
    metadata_locks: dict[str, Lock] = field(default_factory=dict, repr=False)
    overview_provider_slots: BoundedSemaphore = field(default_factory=lambda: BoundedSemaphore(2), repr=False)
    appearance_cache: dict[str, tuple[str, dict[str, object]]] = field(default_factory=dict)
    overview_identities: OrderedDict = field(default_factory=OrderedDict, repr=False)
    overview_tracks: OrderedDict = field(default_factory=OrderedDict, repr=False)
    overview_comp_ids: OrderedDict = field(default_factory=OrderedDict, repr=False)
    artist_projection_cache: dict[str, dict[str, object]] | None = None
    eligible_artist_ids: dict[str, str] = field(default_factory=dict, repr=False)
    artist_projection_generation: str = ""
    artist_projection_pending: bool = False
    artist_projection_build_lock: Lock = field(default_factory=Lock, repr=False)
    artist_projection_warmup_lock: Lock = field(default_factory=Lock, repr=False)
    portrait_cache: dict[str, tuple[str, Path]] = field(default_factory=dict)
    portrait_retry_at: dict[str, float] = field(default_factory=dict)
    portrait_failures: dict[str, int] = field(default_factory=dict)
    navidrome_artist_directory: dict[str, dict[str, object]] = field(default_factory=dict)
    navidrome_directory_retry_at: float = 0.0
    navidrome_directory_failures: int = 0
    navidrome_directory_loading: bool = False
    lock: Lock = field(default_factory=Lock)
    thumbnail_download_slots: BoundedSemaphore = field(
        default_factory=lambda: BoundedSemaphore(3), repr=False
    )
    comp_front_digests: OrderedDict = field(default_factory=OrderedDict, init=False, repr=False)
    image_key: bytes = field(default_factory=lambda: secrets.token_bytes(32),repr=False)

    def _remember_classification(self, kind, identity, evidence, album_key=None):
        self._remember_classifications(kind, [(identity, evidence, album_key)])

    def _remember_classifications(self, kind, entries, *, ordered=False):
        if not entries or not isinstance(self.database, Database):
            return False
        try:
            with closing(self.connect()) as db, db:
                self._write_classifications(db, kind, entries, ordered=ordered)
            return True
        except Exception as error:
            LOGGER.debug("WebGUI classification cache write unavailable: %s", type(error).__name__)
            return False

    @staticmethod
    def _write_classifications(db, kind, entries, *, ordered=False):
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        db.executemany(
            "INSERT INTO cache_entries(cache_key,cache_type,album_key,payload_json,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET "
            "album_key=excluded.album_key,payload_json=excluded.payload_json,updated_at=excluded.updated_at "
            "WHERE (cache_entries.payload_json IS DISTINCT FROM excluded.payload_json "
            "OR cache_entries.album_key IS DISTINCT FROM excluded.album_key)"
            + (" AND cache_entries.payload_json::jsonb->>'order' < excluded.payload_json::jsonb->>'order'"
               if ordered else ""),
            [
                (f"{kind}:{identity}", kind, album_key,
                 json.dumps(evidence, separators=(",", ":"), sort_keys=True), now, now)
                for identity, evidence, album_key in entries
            ],
        )

    def _artist_presentation_scope(self, db, token=None):
        token = token or self._artist_projection_token(self._artist_projection_generation(db), db)
        return f"{token}:{self.comp_thumbnail_side}:{(self.cover_stem or 'cover').strip().casefold()}"

    def _artist_membership_presentation_scope(self, group, owned, credited, indexed_albums):
        """Bind the observation to the indexed evidence that can affect this Artist."""
        keys = set(owned) | set(credited)
        album_fields = (
            "artist_key", "path", "inventory_fingerprint", "track_count",
            "tag_signature", "cover_path", "cover_found", "status",
            "art004_manual_category",
        )
        evidence = [
            ARTIST_CREDIT_EVIDENCE_VERSION,
            self.comp_thumbnail_side,
            (self.cover_stem or "cover").strip().casefold(),
            self.artist_separator_regex,
            self.artist_separator_blocked,
            sorted(FALLBACK_LIBRARY_GROUPS),
            [str(root or "") for root in (
                self.music, self.various_artist_path, self.soundtracks_path,
                self.curated_compilations_path,
            )],
            sorted({
                (str(row["artist_key"]), str(row["artist_name"]),
                 str(row["musicbrainz_artistid"] or ""), str(row["primary_path"] or ""))
                for row in group
            }),
            sorted(owned),
            sorted((key, sorted(paths)) for key, paths in credited.items()),
            [(key, [indexed_albums[key].get(field) for field in album_fields]
              if key in indexed_albums else None) for key in sorted(keys)],
        ]
        payload = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
        return "artist-membership-v1:" + sha256(payload.encode("utf-8")).hexdigest()

    def _artist_presentation_signature(self, artist_id, scope, seen):
        message = json.dumps([artist_id, scope, seen], separators=(",", ":")).encode()
        return hmac.new(self.image_key, message, sha256).hexdigest()

    def remember_artist_presentation(self, payload):
        artist_id = payload.get("id")
        observation = payload.get("observation")
        values = payload.get("classification")
        revision = payload.get("revision")
        if (not isinstance(artist_id, str) or not isinstance(observation, dict)
                or not isinstance(values, dict) or type(revision) is not int or not 0 < revision < 2**32):
            raise ValueError("Invalid Artist classification observation")
        scope, seen, signature = (observation.get(key) for key in ("scope", "seen", "signature"))
        if (not isinstance(scope, str) or not isinstance(seen, str) or not re.fullmatch(r"[0-9]{19}", seen)
                or not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{64}", signature)
                or not hmac.compare_digest(signature, self._artist_presentation_signature(artist_id, scope, seen))
                or any(type(values.get(key)) is not bool for key in ARTIST_PRESENTATION_FIELDS)):
            raise ValueError("Invalid Artist classification observation")
        return self._remember_classifications(WEB_ARTIST_PRESENTATION, [(artist_id, {
            "scope": scope, "order": f"{seen}:{revision:08x}",
            "saved_at": time.time_ns(),  # Compatibility with earlier WebGUI readers.
            "classification": {key: values[key] for key in ARTIST_PRESENTATION_FIELDS},
        }, None)], ordered=True)

    def _saved_artist_presentations(self, db):
        saved = {}
        for entry in db.execute(
            "SELECT cache_key,payload_json FROM cache_entries WHERE cache_type=?",
            (WEB_ARTIST_PRESENTATION,),
        ):
            try:
                evidence = json.loads(entry["payload_json"])
                observed_ns = str(evidence["order"]).partition(":")[0]
                if isinstance(evidence["scope"], str) and re.fullmatch(r"[0-9]{19}", observed_ns):
                    artist_id = entry["cache_key"].removeprefix(WEB_ARTIST_PRESENTATION + ":")
                    saved[artist_id] = {**evidence, "observed_ns": int(observed_ns)}
            except (TypeError, ValueError, KeyError):
                continue
        return saved

    def remember_album_classification(self, row, embedded):
        if not row["inventory_fingerprint"]:
            return
        album_id = str(row["album_key"])
        self._remember_classification(WEB_ALBUM_CLASSIFICATION, album_id, {
            "inventory": row["inventory_fingerprint"], "tracks": row["track_count"],
            "embedded": embedded, "side": self.comp_thumbnail_side,
        }, album_id)

    def _restore_album_classifications(self, db, rows):
        if not isinstance(self.database, Database):
            return rows
        pending = {
            str(row["album_key"]): row for row in rows
            if row["embedded_validation_status"] != "verified" and row["inventory_fingerprint"]
        }
        if not pending:
            return rows
        placeholders = ",".join("?" for _ in pending)
        saved = {}
        for item in db.execute(
            f"SELECT album_key,payload_json FROM cache_entries WHERE cache_type=? AND album_key IN ({placeholders})",
            (WEB_ALBUM_CLASSIFICATION, *pending),
        ):
            album_id = str(item["album_key"])
            row = pending[album_id]
            try:
                evidence = json.loads(item["payload_json"])
                if (evidence["inventory"] == row["inventory_fingerprint"]
                        and evidence["tracks"] == row["track_count"]
                        and evidence["side"] == self.comp_thumbnail_side
                        and 0 <= evidence["embedded"] <= evidence["tracks"]):
                    saved[album_id] = {
                        **dict(row), "embedded_tracks": evidence["embedded"],
                        "embedded_validation_status": "verified",
                        "embedded_classification_cached": True,
                    }
            except (TypeError, ValueError, KeyError):
                continue
        return [saved.get(str(row["album_key"]), row) for row in rows]

    @staticmethod
    def _static_cover_for_classification(row):
        if "static_cover_classification" in row.keys():
            return row["static_cover_classification"]
        if "cover_path" not in row.keys():
            return "cover_found" in row.keys() and bool(row["cover_found"])
        return bool(row["cover_path"] and Path(row["cover_path"]).suffix.casefold() != ".webp"
                    and ("cover_found" not in row.keys() or row["cover_found"]))

    def _cover_classification_basis(self, row):
        return [str(row["path"]), str(row["cover_path"] or ""), bool(row["cover_found"]),
                (self.cover_stem or "cover").strip().casefold()]

    def _restore_cover_classifications(self, db, rows):
        if not rows or not isinstance(self.database, Database):
            return rows
        saved = {
            str(item["album_key"]): item["payload_json"]
            for item in db.execute(
                "SELECT album_key,payload_json FROM cache_entries WHERE cache_type=?",
                (WEB_COVER_CLASSIFICATION,),
            )
        }
        restored = []
        for row in rows:
            try:
                evidence = json.loads(saved.get(str(row["album_key"]), "null"))
                if (evidence and type(evidence["present"]) is bool
                        and evidence["basis"] == self._cover_classification_basis(row)):
                    row = {**dict(row), "static_cover_classification": evidence["present"]}
            except (TypeError, ValueError, KeyError):
                pass
            restored.append(row)
        return restored

    def record_comp_classification(self, db, album_id, record, body, digest):
        """Commit the measured front alongside the successful COMP ledger entry."""
        with Image.open(BytesIO(body)) as picture:
            width, height = picture.size
        side = self.comp_thumbnail_side
        self._write_classifications(db, WEB_COMP_CLASSIFICATION, [(record["track_key"], {
            "path": str(record["path"]), "file_size": record["file_size"],
            "file_mtime_ns": record["file_mtime_ns"], "artwork_sha256": digest,
            "width": width, "height": height, "side": side,
            "status": "green" if width == height == side else "purple",
        }, album_id)])

    def _saved_comp_classifications(self, db, album_ids=None, *, track_key=None):
        if not isinstance(self.database, Database) or album_ids == []:
            return {}
        scope = "" if album_ids is None else " AND tracks.album_key IN (" + ",".join("?" for _ in album_ids) + ")"
        parameters = (WEB_COMP_CLASSIFICATION + ":", WEB_COMP_CLASSIFICATION, *(album_ids or ()))
        if track_key is not None:
            scope += " AND tracks.track_key=?"
            parameters += (track_key,)
        rows = db.execute(
            "SELECT tracks.track_key,tracks.album_key,tracks.path,tracks.file_size,tracks.file_mtime_ns,"
            "cache_entries.payload_json,cache_entries.updated_at AS verified_at,artwork.artwork_sha256 "
            "FROM cache_entries JOIN tracks ON cache_entries.cache_key=?||tracks.track_key "
            "AND cache_entries.album_key=tracks.album_key AND cache_entries.cache_type=? "
            "JOIN compilation_track_artwork artwork ON artwork.track_path=tracks.path "
            "WHERE artwork.outcome IN ('embedded-replaced','embedded-existing')" + scope,
            parameters,
        )
        result = {}
        directory = self.navidrome_directory
        for row in rows:
            if directory and not directory.contains_track(row["album_key"], row["track_key"], row["path"]):
                continue
            evidence = self._matching_file_evidence(row["payload_json"], row["file_size"], row["file_mtime_ns"])
            if (evidence and evidence.get("path") == row["path"]
                    and evidence.get("artwork_sha256", row["artwork_sha256"]) == row["artwork_sha256"]
                    and evidence.get("side") == self.comp_thumbnail_side
                    and evidence.get("status") in {"green", "purple"}):
                result[str(row["track_key"])] = {
                    **evidence, "album_key": row["album_key"],
                    "verified_at": row["verified_at"],
                    # The indexed Artist credit paths use this same catalog form.
                    "path": str(row["path"]).replace("\\", "/").strip("/"),
                }
        return result

    @staticmethod
    def _saved_comp_track_presentation(evidence, thumbnail):
        if not evidence:
            return {}
        return {
            **{key: evidence[key] for key in ("status", "width", "height", "side")},
            "thumbnail": thumbnail if evidence["width"] and evidence["height"] else None,
        }

    @staticmethod
    def _comp_rollup_conditions(status, track_paths, saved):
        known = [saved.get(path.replace("\\", "/").strip("/")) for path in track_paths]
        if "purple" in known:
            return {"embedding_issues"}
        return ({"complete"} if status == "complete" or (known and all(
            value == "green" for value in known
        )) else {"albums_remaining"})

    def invalidate_artist_projection(self, *, discard_persisted: bool = True) -> None:
        """Discard the published-generation Artist credit projection.

        Local writes call this at their commit boundary.  A published index
        generation also changes the database token checked by the reader, so
        a maintenance generation can continue without hiding its predecessor
        or forcing every browser request to rebuild the complete projection.
        """
        with self.lock:
            self.artist_projection_cache = None
            self.eligible_artist_ids = {}
            self.artist_projection_generation = ""
            self.overview_identities.clear()
            self.overview_tracks.clear()
            self.overview_comp_ids.clear()
        if not discard_persisted or not isinstance(self.database, Database):
            return
        try:
            with closing(self.connect()) as db, db:
                db.execute(
                    "DELETE FROM cache_entries WHERE cache_key=?",
                    (ARTIST_PROJECTION_CACHE_KEY,),
                )
        except Exception as error:
            # Read-only SQLite fixtures and legacy disposable schemas do not
            # carry the WebGUI projection cache. Their normal in-memory
            # invalidation remains authoritative.
            LOGGER.debug(
                "Artist projection cache invalidation unavailable: error=%s",
                type(error).__name__,
            )

    def _artist_projection_generation(self, db) -> str:
        try:
            row = db.execute(
                "SELECT active_generation_id FROM catalog_index_state "
                "WHERE singleton=TRUE"
            ).fetchone()
        except psycopg.DatabaseError:
            return ""
        generation = str(row["active_generation_id"] or "") if row is not None else ""
        return generation

    def _artist_projection_token(self, generation: str, db=None) -> str:
        """Bind a persisted projection to its catalog and grouping inputs."""
        categories = self.categories.items()
        if db is not None and isinstance(self.database, Database):
            categories = (
                (str(row["album_key"]), str(row["category"]))
                for row in db.execute("SELECT album_key,category FROM album_categories WHERE category<>''").fetchall()
            )
        grouping = json.dumps(
            {
                "generation": generation,
                "credit_evidence": ARTIST_CREDIT_EVIDENCE_VERSION,
                "fallback_groups": sorted(FALLBACK_LIBRARY_GROUPS),
                "separator": self.artist_separator_regex,
                "separator_blocked": self.artist_separator_blocked,
                "categories": sorted(categories),
                "roots": [
                    str(path) if path is not None else None
                    for path in (
                        self.music, self.various_artist_path,
                        self.soundtracks_path, self.curated_compilations_path,
                    )
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return sha256(grouping.encode("utf-8")).hexdigest()

    def _load_persisted_artist_projection(
        self, db, token: str
    ) -> dict[str, dict[str, object]] | None:
        try:
            row = db.execute(
                "SELECT payload_json FROM cache_entries WHERE cache_key=?",
                (ARTIST_PROJECTION_CACHE_KEY,),
            ).fetchone()
        except Exception:
            return None
        if row is None:
            return None
        try:
            payload = json.loads(str(row["payload_json"] or "{}"))
            if payload.get("token") != token or not isinstance(
                payload.get("artists"), dict
            ):
                return None
            result = {}
            for identity, raw in payload["artists"].items():
                if not isinstance(raw, dict):
                    return None
                projection = dict(raw)
                projection["album_keys"] = set(projection.get("album_keys", ()))
                projection["artist_album_keys"] = set(
                    projection.get("artist_album_keys", ())
                )
                result[str(identity)] = projection
            return result
        except (TypeError, ValueError, json.JSONDecodeError):
            return None

    def _save_persisted_artist_projection(
        self, token: str, projections: dict[str, dict[str, object]]
    ) -> None:
        serializable = {}
        for identity, raw in projections.items():
            projection = dict(raw)
            projection["album_keys"] = sorted(projection.get("album_keys", ()))
            projection["artist_album_keys"] = sorted(
                projection.get("artist_album_keys", ())
            )
            serializable[identity] = projection
        payload = json.dumps(
            {"token": token, "artists": serializable},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            with closing(self.connect()) as db, db:
                if isinstance(self.database, Database) and (
                    self._artist_projection_token(self._artist_projection_generation(db), db) != token
                ):
                    return
                db.execute(
                    "INSERT INTO cache_entries"
                    "(cache_key,cache_type,payload_json,created_at,updated_at) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET "
                    "cache_type=excluded.cache_type,payload_json=excluded.payload_json,"
                    "updated_at=excluded.updated_at",
                    (
                        ARTIST_PROJECTION_CACHE_KEY,
                        "artist-projection",
                        payload,
                        now,
                        now,
                    ),
                )
        except Exception as error:
            # Persistence is an optimization only. Never make the catalog
            # unavailable because a reduced fixture or legacy cache table is
            # read-only.
            LOGGER.debug(
                "Artist projection cache persistence unavailable: error=%s",
                type(error).__name__,
            )
            return

    def _distinct_category_path(self, value: Path | None) -> Path | None:
        """Return a category override only when it narrows Music Library.

        The settings intentionally display Music Library as their inherited
        default.  Treating that shared root as three active overrides would
        classify every Album three times, so only a distinct descendant is a
        path claim.
        """
        if value is None:
            return None
        candidate = self._portable_path_parts(value)
        music = self._portable_path_parts(self.music)
        if len(candidate) <= len(music) or candidate[:len(music)] != music:
            return None
        return value

    @staticmethod
    def _portable_path_parts(value: Path | str) -> tuple[str, ...]:
        """Normalize Windows and container paths for category matching."""
        return tuple(
            artist_unicode.casefold(part)
            for part in str(value).strip().replace("\\", "/").split("/")
            if part and part != "."
        )

    def _category_claim_depth(
        self, folder: Path, configured: Path | None
    ) -> int | None:
        """Match one configured root to native or imported catalog paths."""
        root = self._distinct_category_path(configured)
        if root is None:
            return None
        root_parts = self._portable_path_parts(root)
        parts = self._portable_path_parts(folder)
        if len(parts) >= len(root_parts) and parts[:len(root_parts)] == root_parts:
            return len(root_parts)
        music_parts = self._portable_path_parts(self.music)
        claim = root_parts[len(music_parts):]
        if not claim or len(parts) <= len(claim):
            return None
        for start in range(0, len(parts) - len(claim) + 1):
            if parts[start:start + len(claim)] == claim:
                return len(claim)
        return None

    def album_library_group(self, row, *, artist_catalog: bool = False) -> str:
        """Return the single top-level/category placement for one Album."""
        keys = set(row.keys()) if hasattr(row, "keys") else set(row)
        album_key = str(row["album_key"] or "") if "album_key" in keys else ""
        override = (
            row["art004_manual_category"] if "art004_manual_category" in keys
            else self.categories.get(album_key, "")
        )
        if override in {
            "artist", "various-artists", "soundtracks", "fallback",
            "misc-curated", "misc-undefined",
        }:
            return override
        # Navidrome supplies album identity and credits. Its generic compilation
        # flag also covers soundtracks and V/A releases, not just curated COMP.
        if self.navidrome_directory and album_key in self.navidrome_directory.albums:
            if not any(self._distinct_category_path(root) for root in (
                self.various_artist_path, self.soundtracks_path, self.curated_compilations_path
            )):
                return "misc-curated" if album_key in self.navidrome_directory.comp else "artist"
        elif not artist_catalog and all(
            value is None
            for value in (
                self.various_artist_path,
                self.soundtracks_path,
                self.curated_compilations_path,
            )
        ):
            return (
                "fallback"
                if "musicbrainz_albumid" in keys
                and not str(row["musicbrainz_albumid"] or "").strip()
                else "artist"
            )
        folder = Path(str(row["path"] or ""))
        explicit = []
        for priority, (group, configured) in enumerate((
            ("fallback", self.curated_compilations_path),
            ("soundtracks", self.soundtracks_path),
            ("various-artists", self.various_artist_path),
        )):
            depth = self._category_claim_depth(folder, configured)
            if depth is not None:
                explicit.append((depth, -priority, group))
        if explicit:
            return max(explicit)[2]

        # Configured category roots are the sole automatic grouping authority.
        # An Album outside those roots is an Artist Album. Operator exceptions
        # are handled above by the durable per-Album override.
        return "artist"

    def is_fallback_album(self, row) -> bool:
        return self.album_library_group(row) in FALLBACK_LIBRARY_GROUPS

    def reload_categories(self) -> dict[str, str]:
        """Read the effective preferences, including updates from Windows."""
        with self.lock:
            previous = self.categories
        try:
            with closing(self.connect()) as db:
                rows = db.execute(
                    "SELECT album_key,category FROM album_categories WHERE category<>''"
                ).fetchall()
        except psycopg.DatabaseError:
            rows = []
        loaded = {
            str(row["album_key"]): str(row["category"])
            for row in rows
        }
        with self.lock:
            if self.categories is not previous or previous == loaded:
                return dict(self.categories)
            self.categories = loaded
        # The persisted token includes the complete override map, so startup
        # can reuse a projection built from the same published generation and
        # settings instead of deleting it before the first browser request.
        self.invalidate_artist_projection(discard_persisted=False)
        return dict(loaded)

    def album_category_revision(self) -> str:
        categories = self.reload_categories()
        return sha256(json.dumps(categories, sort_keys=True).encode()).hexdigest()

    def set_album_category(self, album_id: str, category: str) -> dict[str, object]:
        """Persist one explicit Album placement without changing tags or rescanning."""
        album_id = str(album_id or "").strip()
        category = str(category or "").strip().casefold()
        allowed = {
            "artist", "various-artists", "soundtracks", "fallback",
            "misc-curated", "misc-undefined",
        }
        if not album_id:
            raise ValueError("Choose an Album to categorize")
        if category and category not in allowed:
            raise ValueError("Choose a supported Album category")
        with closing(self.connect()) as db, db:
            row = db.execute(
                "SELECT albums.album_key,albums.path,albums.compilation,"
                "albums.musicbrainz_albumid,artists.artist_name "
                "FROM albums JOIN artists ON artists.artist_key=albums.artist_key "
                "WHERE albums.album_key=?",
                (album_id,),
            ).fetchone()
            if row is None:
                raise KeyError("Album not found")
            if category:
                db.execute(
                    "INSERT INTO album_categories(album_key,category,updated_at) "
                    "VALUES(?,?,CURRENT_TIMESTAMP) "
                    "ON CONFLICT(album_key) DO UPDATE SET "
                    "category=excluded.category,updated_at=CURRENT_TIMESTAMP",
                    (album_id, category),
                )
            else:
                db.execute(
                    "DELETE FROM album_categories WHERE album_key=?",
                    (album_id,),
                )
        with self.lock:
            overrides = dict(self.categories)
            if category:
                overrides[album_id] = category
            else:
                overrides.pop(album_id, None)
            self.categories = overrides
        self.invalidate_artist_projection(discard_persisted=False)
        return {
            "id": album_id,
            "manual_category": category,
            "library_group": self.album_library_group(row),
        }

    def artist_album_allowed(self, row) -> bool:
        """Artist cards contain only Artist releases and their track credits."""
        return self.album_library_group(row, artist_catalog=True) == "artist"

    @staticmethod
    def readable_image_path(path: Path) -> bool:
        if (
            not path.is_file()
            or path.is_symlink()
            or path.suffix.casefold() not in IMAGE_EXTENSIONS
        ):
            return False
        try:
            with Image.open(path) as opened:
                opened.verify()
            return True
        except (OSError, ValueError):
            return False

    def has_cover_file(self, entries) -> bool:
        """Skip automatic searches even for an unreadable cover or WebP-only artwork."""
        stems = {"cover", (self.cover_stem or "cover").strip().casefold()}
        return any(path.stem.casefold() in stems and path.suffix.casefold() in IMAGE_EXTENSIONS
                   and path.is_file() for path in entries)

    def album_cover_path(self, row, *, static_only: bool = False) -> Path | None:
        """Resolve readable canonical cover art instead of trusting a stale path."""
        raw = str(row["cover_path"] or "").strip()
        indexed = Path(raw) if raw else None
        keys = set(row.keys())
        folder_value = row["path"] if "path" in keys else row["album_path"]
        folder = Path(str(folder_value))
        if not inside(folder, self.music) or not folder.is_dir():
            return None
        indexed_valid = bool(
            indexed is not None
            and (not static_only or indexed.suffix.casefold() != ".webp")
            and self.readable_image_path(indexed)
            and inside(indexed, self.music)
            and indexed.resolve(strict=False).parent == folder.resolve(strict=False)
        )
        if indexed_valid and indexed is not None and indexed.suffix.casefold() != ".webp":
            return indexed
        stem = (self.cover_stem or "cover").strip().casefold()
        try:
            files = sorted(
                [
                    candidate
                    for candidate in folder.iterdir()
                    if candidate.stem.casefold() in {stem, "cover"}
                    and candidate.suffix.casefold() in IMAGE_EXTENSIONS
                    and (not static_only or candidate.suffix.casefold() != ".webp")
                    and self.readable_image_path(candidate)
                ],
                key=lambda candidate: candidate.name.casefold(),
            )
        except OSError:
            return None

        def modified(candidate: Path) -> int:
            try:
                return candidate.stat().st_mtime_ns
            except OSError:
                return -1

        for prefix in dict.fromkeys((stem, "cover")):
            exact = [
                candidate
                for candidate in files
                if candidate.stem.casefold() == prefix
            ]
            # Keep the saved still authoritative for edits and embedding.
            # Artist cards can play the separate animated source.
            static = [
                candidate
                for candidate in exact
                if candidate.suffix.casefold() != ".webp"
            ]
            if static:
                return max(
                    static,
                    key=lambda candidate: (
                        modified(candidate),
                        candidate.name.casefold(),
                    ),
                )
            if exact:
                return max(
                    exact,
                    key=lambda candidate: (
                        modified(candidate),
                        candidate.name.casefold(),
                    ),
                )
        if indexed_valid:
            return indexed
        return None


    def allowed_image_path(self, source: Path) -> bool:
        return (
            inside(source, self.music)
            or inside(source, self.artist_art)
            or self.cache is not None and inside(source, self.cache)
            or self.temporary_cache is not None and inside(source, self.temporary_cache)
            or self.storage is not None and (
                any(source.parent == root and inside(source, root) for root in (
                    self.storage.path("navidrome"), self.storage.path("default_thumb_cache"),
                ))
                or any(inside(source, self.storage.path(purpose))
                       for purpose in ("active_thumbs", "inactive_thumbs"))
            )
        )

    @staticmethod
    def supported_image_path(source: Path) -> bool:
        return source.suffix.casefold() in IMAGE_EXTENSIONS

    def connect(self):
        return self.database.connect()

    def _connect_artist_catalog(self):
        db = self.connect()
        if isinstance(self.database, Database):
            try:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            except Exception:
                db.close()
                raise
        return db

    def image(
        self, source: Path | bytes | None, *, snapshot_temporary: bool = True
    ) -> str | None:
        if source is None:
            return None
        if isinstance(source, Path):
            if not self.supported_image_path(source) or not source.is_file():
                return None
            if not self.allowed_image_path(source):
                return None
            # Operation workspaces are deleted as soon as their owner finishes.
            # Publish immutable bytes into the session preview cache before
            # returning a browser handle so active previews do not pin workdirs.
            if (
                snapshot_temporary
                and (
                    self.storage is not None and inside(source, self.storage.path("comp_work"))
                    or self.temporary_cache is not None
                    and inside(source, self.temporary_cache)
                    and not inside(source, self.preview_cache or self.temporary_cache / "web-images")
                )
            ):
                try:
                    return self.image(source.read_bytes())
                except OSError:
                    return None
            # Signed path handles do not consume the bounded in-memory preview
            # cache, so browsing a large library cannot expire its early covers.
            resolved = source.resolve()
            stat = resolved.stat()
            encoded=base64.urlsafe_b64encode(str(resolved).encode('utf-8')).decode().rstrip('=')
            version=f'{stat.st_mtime_ns}:{stat.st_size}'
            signature=hmac.new(self.image_key,(encoded+':'+version).encode(),hashlib.sha256).hexdigest()
            # The version changes the browser URL when the file changes.  It is
            # signed with the path, but validation deliberately does not stat
            # the file again: a live write may replace the same allowed path
            # after a job has captured its handle.
            version_token=base64.urlsafe_b64encode(version.encode()).decode().rstrip('=')
            return '/api/image/p.'+encoded+'.'+version_token+'.'+signature
        preview_cache = self.temporary_cache or self.cache
        if preview_cache is not None:
            # Candidate originals must outlive repeated enhancement renders.
            # Keep generated pixels on disk, independent from the small legacy
            # fixture cache; staged jobs hold their own verified snapshot.
            with Image.open(BytesIO(source)) as opened:
                image_format = str(opened.format or "").upper()
                # Animated local WebP sources commonly exceed the upload-sized
                # 25 MB guard. They are already validated library artwork and
                # must remain previewable; the upload endpoint keeps its own
                # independent 25 MB boundary for untrusted browser uploads.
                if len(source) > 25 * 1024 * 1024 and image_format != "WEBP":
                    raise ValueError('Prepared artwork exceeds the 25 MB image limit')
                suffix={"JPEG":".jpg","PNG":".png","WEBP":".webp"}.get(image_format)
                if not suffix: raise ValueError('Unsupported artwork image format')
            directory=self.preview_cache or preview_cache/'web-images'
            path=directory/(sha256(source).hexdigest()+suffix)
            try:
                # A preview is immutable once published. Serialize the existence
                # check and publication so concurrent requests cannot replace a
                # file that Windows is already serving to the browser.
                with self.lock:
                    directory.mkdir(parents=True,exist_ok=True)
                    if not path.is_file():
                        descriptor,temporary=tempfile.mkstemp(prefix='.prepared-',suffix=suffix,dir=directory)
                        try:
                            with os.fdopen(descriptor,'wb') as handle: handle.write(source)
                            os.replace(temporary,path)
                        finally: Path(temporary).unlink(missing_ok=True)
            except OSError as error:
                raise ValueError('Unable to prepare the artwork preview. Check write access to the preview cache and try again.') from error
            return self.image(path)
        token = secrets.token_urlsafe(18)
        with self.lock:
            self.images[token] = source
            # Tokens are short-lived UI references. Bound memory when users
            # browse a large library for an extended session.
            while len(self.images)>100 or sum(len(value) for value in self.images.values() if isinstance(value,bytes))>128*1024*1024:
                del self.images[next(iter(self.images))]
        return "/api/image/" + token

    def image_source(self, image_url: str) -> Path | bytes:
        if not image_url.startswith("/api/image/"):
            raise ValueError("Choose an image from Selected Artwork")
        token=image_url.removeprefix('/api/image/')
        if token.startswith('p.'):
            try:
                _,encoded,version_token,signature=token.split('.')
                source=Path(base64.urlsafe_b64decode(encoded+'='*(-len(encoded)%4)).decode('utf-8'))
                if not self.supported_image_path(source): raise ValueError('Unsupported artwork type')
                version=base64.urlsafe_b64decode(version_token+'='*(-len(version_token)%4)).decode('ascii')
                expected=hmac.new(self.image_key,(encoded+':'+version).encode(),hashlib.sha256).hexdigest()
                if not hmac.compare_digest(signature,expected): raise ValueError('Invalid artwork handle')
            except (OSError,ValueError,UnicodeError): raise ValueError('Invalid artwork handle') from None
        else:
            with self.lock:
                source = self.images.get(token)
        if source is None:
            raise KeyError("Image preview expired; select the artwork again")
        if isinstance(source, Path):
            # A signed handle can outlive the file it described when a cover is
            # replaced or preserved under another name.  ``inside`` resolves
            # paths strictly, so testing authorization first used to report a
            # missing, formerly valid image as a security-boundary violation.
            # Keep the two cases distinct without weakening the boundary for a
            # path which still exists outside the configured artwork roots.
            if not source.is_file():
                raise KeyError(
                    "Image preview expired after the artwork changed; "
                    "reload the Album or select the artwork again"
                )
            if not self.allowed_image_path(source):
                raise ValueError("Image is outside configured artwork locations")
        return source

    @staticmethod
    def fallback_thumbnail_url(album_id: str, track_key: str) -> str:
        return (
            "/api/fallback/thumbnail?id="
            + quote(str(album_id), safe="")
            + "&key="
            + quote(str(track_key), safe="")
        )

    @staticmethod
    def artist_thumbnail_url(artist_id: str) -> str:
        return "/api/artist/thumbnail?id=" + quote(str(artist_id), safe="")

    @staticmethod
    def album_thumbnail_url(album_id: str) -> str:
        return "/api/album/thumbnail?id=" + quote(str(album_id), safe="")

    @staticmethod
    def fallback_thumbnail_keys(db) -> dict[str, str]:
        """Return one recorded embedded-art track per fallback album."""
        tables = {
            str(row["name"])
            for row in db.execute("SELECT name FROM (SELECT table_name AS name, 'table' AS type FROM information_schema.tables WHERE table_schema=current_schema()) AS local_tables WHERE type='table'")
        }
        if not {"tracks", "compilation_track_artwork"}.issubset(tables):
            return {}
        result: dict[str, str] = {}
        for row in db.execute(
            "SELECT tracks.album_key,tracks.track_key FROM tracks "
            "JOIN compilation_track_artwork ON lower(compilation_track_artwork.track_path)=lower(tracks.path) "
            "WHERE compilation_track_artwork.outcome IN ('embedded-replaced','embedded-existing') "
            "ORDER BY tracks.album_key,tracks.path"
        ):
            result.setdefault(str(row["album_key"]), str(row["track_key"]))
        return result

    def image_bytes(self,image_url: str) -> bytes:
        source=self.image_source(image_url)
        return source.read_bytes() if isinstance(source,Path) else source

    @staticmethod
    def _aggregate_album_evidence(rows) -> set[str]:
        evidence: set[str] = set()
        album_states = []
        for row in rows:
            conditions = set(row.get("conditions", ())) if hasattr(row, "get") else set()
            if not conditions:
                status = str(row["status"] or "unprocessed").casefold()
                if status == "partial":
                    conditions.add("embedding_issues")
                if status in {"incomplete", "timeout", "error"}:
                    conditions.update(("albums_remaining", "incomplete_tracks"))
                if status in {"complete", "processed"}:
                    conditions.add("complete")
            evidence.update(conditions)
            album_states.append(conditions)
        if album_states and all(
            "complete" in conditions for conditions in album_states
        ):
            evidence.add("all_albums_complete")
        return evidence

    @staticmethod
    def _artist_status_from_evidence(evidence) -> str:
        # A pending import is inventory information. Only an observed
        # incomplete/error result qualifies for the error classification.
        if "incomplete_tracks" not in evidence:
            evidence = evidence - {"albums_remaining"}
        status = classify_media_state("artist", evidence)["ui_status_key"] or "unprocessed"
        # Catalog APIs retain the established terminal label. The browser
        # translates it to the shared albumsComplete UI key when filtering.
        return "complete" if status == "albumsComplete" else status

    @staticmethod
    def _artist_album_state_conditions(
        row
    ) -> set[str]:
        """Return Artist-rollup evidence from already-indexed Album state.

        Keep indexed missing-cover evidence separate from Artist portrait
        and banner lookup. Artist list reads never scan Album artwork paths.
        """
        keys = set(row.keys())
        status = str(row["status"] or "unprocessed").casefold() if "status" in keys else "unprocessed"
        conditions: set[str] = set()
        static_cover = True
        if "cover_path" in keys:
            # Read only indexed catalog evidence: a WebP may be previewable,
            # but only a qualifying static cover.* satisfies Artist Yellow.
            static_cover = Catalog._static_cover_for_classification(row)
            if not static_cover:
                conditions.add("missing_artist_art")
        if status == "partial":
            conditions.add("embedding_issues")
        complete = False
        if {
            "track_count",
            "embedded_tracks",
            "embedded_validation_status",
        }.issubset(keys):
            track_count = int(row["track_count"] or 0)
            validation = str(row["embedded_validation_status"] or "").casefold()
            embedded = int(row["embedded_tracks"] or 0)
            if validation == "verified" and track_count > 0 and embedded < track_count:
                conditions.add("embedding_issues")
            complete = validation == "verified" and track_count > 0 and embedded >= track_count
            if complete and static_cover and status not in {"bypassed", "timeout", "partial", "error"}:
                conditions.add("complete")
        if status in {"timeout", "error"} or (status == "incomplete" and not complete):
            conditions.update(("albums_remaining", "incomplete_tracks"))
        if status == "unprocessed" and "track_count" in keys and int(row["track_count"] or 0) > 0 and not complete:
            conditions.add("albums_remaining")
        return conditions

    @staticmethod
    def _album_has_verified_embeds(row):
        tracks = int(row["track_count"] or 0)
        return (
            str(row["embedded_validation_status"] or "").casefold() == "verified"
            and tracks > 0
            and int(row["embedded_tracks"] or 0) >= tracks
        )

    def artist_album_review_rows(self, rows):
        """Resolve completion for the requested Albums before provider search."""
        with closing(self.connect()) as db:
            rows = self._restore_album_classifications(db, rows)
        review = []
        for row in rows:
            if self.is_fallback_album(row):
                continue
            status = str(row["status"] or "").casefold()
            complete = (
                status not in {"bypassed", "partial", "timeout", "error"}
                and self._album_has_verified_embeds(row)
                and self.album_cover_path(row, static_only=True) is not None
            )
            if not complete:
                review.append(row)
        return review

    @staticmethod
    def _effective_album_status(row) -> str:
        """Classify current Album authority without trusting a stale status column.

        """
        keys = set(row.keys())
        status = str(row["status"] or "unprocessed").casefold() if "status" in keys else "unprocessed"
        if status in {"bypassed", "timeout", "partial", "error"}:
            return status
        if {
            "cover_found",
            "track_count",
            "embedded_tracks",
            "embedded_validation_status",
        }.issubset(keys):
            if Catalog._static_cover_for_classification(row) and Catalog._album_has_verified_embeds(row):
                return "processed"
        return status

    @staticmethod
    def _album_list_status_key(
        row,
        *,
        missing_artist_art: bool = False,
    ) -> str:
        """Classify an Album-list name from indexed Album evidence only."""
        keys = set(row.keys())
        raw_status = str(row["status"] or "unprocessed").casefold()
        conditions: set[str] = set()

        cover_path = str(row["cover_path"] or "").strip() if "cover_path" in keys else ""
        static_cover = bool(cover_path and Path(cover_path).suffix.casefold() != ".webp")
        if "cover_found" in keys:
            static_cover = static_cover and bool(row["cover_found"])
        if (
            not static_cover or missing_artist_art or raw_status == "bypassed"
        ):
            conditions.add("missing_art")

        track_count = int(row["track_count"] or 0) if "track_count" in keys else 0
        embedded = int(row["embedded_tracks"] or 0) if "embedded_tracks" in keys else 0
        validation = (
            str(row["embedded_validation_status"] or "unknown").casefold()
            if "embedded_validation_status" in keys else "unknown"
        )
        complete = (validation == "verified" and track_count > 0 and embedded >= track_count
                    and raw_status not in {"bypassed", "timeout", "partial", "error"})
        if (raw_status in {"timeout", "error"}
                               or (raw_status == "incomplete" and not complete)):
            conditions.add("incomplete_tracks")
        attention = raw_status == "partial" or (
            validation == "verified" and track_count > 0 and embedded < track_count
        )
        if attention:
            conditions.add("embedding_issues")
        if complete:
            conditions.add("tracks_complete")
        elif Catalog._effective_album_status(row) == "processed":
            conditions.add("processed")
        return str(classify_media_state("album", conditions)["ui_status_key"])

    @staticmethod
    def _aggregate_stored_artist_status(rows) -> str:
        """Compatibility fallback for reduced, pre-status Album fixtures."""
        statuses = {str(row["status"] or "unprocessed").casefold() for row in rows}
        if statuses == {"processed"}:
            return "processed"
        if "partial" in statuses or "error" in statuses or len(statuses) > 1:
            return "partial"
        return next(iter(statuses), "unprocessed")

    @staticmethod
    def _canonical_artist_row(rows):
        return max(
            rows,
            key=lambda row: (
                # A projected credit participates in presentation aliases but
                # never replaces an available durable owner as the selected
                # PostgreSQL identity.
                not str(row["artist_key"] or "").startswith("credit:"),
                # A tagged MusicBrainz identity is the stable authority even
                # when a legacy name-only duplicate currently owns more album
                # rows.  The aliases below still contribute every album.
                bool(str(row["musicbrainz_artistid"] or "").strip()),
                int(row["album_count"] or 0),
                str(row["artist_key"]),
            ),
        )

    @staticmethod
    def _artist_groups(rows, projected=None):
        """Build non-destructive presentation groups from local identity evidence.

        PostgreSQL may retain several owner rows for Albums carrying different,
        missing, or conflicting MusicBrainz Artist IDs.  Those database rows and
        their Album associations remain independent; MBID variation must not
        manufacture duplicate rows in the visible Artist list. Equal normalized
        names always share a presentation. A non-empty local MBID may also join
        differently named owner rows and positionally paired local ``credit:``
        rows. Credit rows without an unambiguous local MBID remain name-only.
        """
        rows = list(rows)
        parents = list(range(len(rows)))

        def find(index: int) -> int:
            while parents[index] != index:
                parents[index] = parents[parents[index]]
                index = parents[index]
            return index

        def union(left: int, right: int) -> None:
            left_root = find(left)
            right_root = find(right)
            if left_root != right_root:
                parents[right_root] = left_root

        by_name: dict[str, int] = {}
        by_selected_artist_name: dict[str, int] = {}
        ids_by_name: dict[str, set[str]] = {}
        selected_artist_precedence = comp_report_policy()["artist_identity"][
            "selected_artist_precedence"
        ]
        for index, row in enumerate(rows):
            identity = normalized_artist_identity(row["artist_name"])
            if identity in by_name:
                union(index, by_name[identity])
            else:
                by_name[identity] = index
            # A local owner and its COMP-compatible spelling are one visible
            # selected-Artist presentation.  This is only an alias edge: the
            # underlying Artist keys, MBIDs, Album ownership, and track credit
            # remain independent.  In particular, ``Alan Parsons Project``
            # must not become a second row beside ``The Alan Parsons Project``
            # merely because a local tag carries a conflicting Artist MBID.
            selected_identity = normalize_artist_name(row["artist_name"])
            if (
                selected_artist_precedence
                and selected_identity
                and not synthetic_album_artist(identity)
            ):
                if selected_identity in by_selected_artist_name:
                    union(index, by_selected_artist_name[selected_identity])
                else:
                    by_selected_artist_name[selected_identity] = index
            keys = set(row.keys()) if hasattr(row, "keys") else set(row)
            mbid_field = (
                "alias_musicbrainz_artistid"
                if "alias_musicbrainz_artistid" in keys
                else "musicbrainz_artistid"
            )
            mbids = ordered_artist_mbids(row[mbid_field])
            if not synthetic_album_artist(identity):
                ids_by_name.setdefault(identity, set()).update(mbids)
            if projected:
                ids_by_name.setdefault(identity, set()).update(
                    projected.get(identity, {}).get("paired_artist_ids", ())
                )

        # Equal names always group for presentation. A name tied to conflicting
        # IDs cannot bridge a different name into that presentation.
        by_mbid: dict[str, int] = {}
        for identity, index in by_name.items():
            mbids = ids_by_name.get(identity, set())
            if len(mbids) == 1 and not synthetic_album_artist(identity):
                mbid = next(iter(mbids))
                union(index, by_mbid.setdefault(mbid, index))

        groups: dict[int, list] = {}
        for index, row in enumerate(rows):
            groups.setdefault(find(index), []).append(row)
        return list(groups.values())

    @staticmethod
    def _artist_group_projection(projected, group) -> dict[str, object]:
        """Merge presentation evidence without changing persisted identities."""
        entries = [
            projected[identity]
            for identity in dict.fromkeys(
                normalized_artist_identity(row["artist_name"]) for row in group
            )
            if identity in projected
        ]
        if not entries:
            return {}
        preferred = max(
            entries,
            key=lambda value: (
                bool(str(value.get("musicbrainz_artistid") or "").strip()),
                len(value.get("artist_album_keys", set())),
                normalized_artist_identity(str(value.get("artist_name") or "")),
            ),
        )
        merged = {
            "artist_key": preferred["artist_key"],
            "artist_name": preferred["artist_name"],
            "musicbrainz_artistid": preferred.get("musicbrainz_artistid", ""),
            "primary_path": preferred.get("primary_path", ""),
            "album_keys": set(),
            "artist_album_keys": set(),
            "statuses": {},
            "comp_statuses": {},
            "track_credits": {},
        }
        for value in entries:
            merged["album_keys"].update(value.get("album_keys", set()))
            merged["artist_album_keys"].update(value.get("artist_album_keys", set()))
            merged["statuses"].update(value.get("statuses", {}))
            for album, paths in value.get("track_credits", {}).items():
                merged["track_credits"].setdefault(album, set()).update(paths)
            for album, status in value.get("comp_statuses", {}).items():
                if album not in merged["comp_statuses"] or status == "incomplete":
                    merged["comp_statuses"][album] = status
        return merged

    @classmethod
    def _artist_selection_groups(cls, rows, projected):
        groups = cls._artist_groups(rows, projected)
        selections = [(cls._canonical_artist_row(group), group) for group in groups]
        key_counts: dict[str, int] = {}
        for canonical, group in selections:
            for key in {str(row["artist_key"]) for row in group}:
                key_counts[key] = key_counts.get(key, 0) + 1
        for canonical, group in selections:
            key = str(canonical["artist_key"])
            if key_counts[key] > 1:
                key = projected_artist_id(min(
                    (str(row["artist_name"]) for row in group),
                    key=lambda name: (normalized_artist_identity(name), name),
                ))
            yield key, canonical, group

    @staticmethod
    def _artist_display_name(
        group, projected, owned_album_keys: dict[str, set[str]] | None = None
    ) -> str:
        """Apply ART-004's identical local display-label precedence."""
        candidates: list[tuple[tuple, str]] = []
        ownership_by_label: dict[str, set[str]] = {}
        owner_label_albums: dict[tuple[str, str], set[str]] = {}
        owners = []
        group_identities = tuple(dict.fromkeys(
            normalized_artist_identity(row["artist_name"]) for row in group
        ))
        for row in group:
            label = str(row["artist_name"] or "").strip()
            artist_key = str(row["artist_key"] or "")
            if not label or artist_key.startswith("credit:"):
                continue
            mbid_field = "alias_musicbrainz_artistid" if "alias_musicbrainz_artistid" in row.keys() else "musicbrainz_artistid"
            mbid = str(row[mbid_field] or "").strip()
            literal = artist_search_literal(label)
            if owned_album_keys is not None:
                album_key = row.get("art004_album_key") if isinstance(row, dict) else None
                owned = owned_album_keys.get(artist_key, set())
                label_albums = owned & {album_key} if album_key is not None else owned
                ownership_by_label.setdefault(literal, set()).update(label_albums)
                owner_label_albums.setdefault((artist_key, literal), set()).update(label_albums)
            owners.append((label, literal, artist_key, mbid, int(row["album_count"] or 0)))
        for label, literal, artist_key, mbid, stored_count in owners:
            owned_count = stored_count if owned_album_keys is None else len(
                owner_label_albums.get((artist_key, literal), ())
            )
            candidates.append((
                (False, bool(ordered_artist_mbids(mbid)), owned_count,
                 artist_search_literal(artist_key), normalized_artist_identity(label), literal, label),
                label,
            ))
        for identity in group_identities:
            value = projected.get(identity)
            if not value:
                continue
            pairs = {pair["name"]: pair["mbid"] for pair in value.get("paired_credit_labels", ())}
            for label in value.get("credit_labels", (value["artist_name"],)):
                mbid = pairs.get(label)
                candidates.append(((
                    bool(mbid),
                    False,
                    len(ownership_by_label.get(artist_search_literal(label), ())),
                    f"mbid:{mbid}" if mbid else "",
                    normalized_artist_identity(label),
                    artist_search_literal(label),
                    label,
                ), label))
        if not candidates:
            return str(Catalog._canonical_artist_row(group)["artist_name"])
        return max(candidates, key=lambda item: item[0])[1]

    @staticmethod
    def _matching_file_evidence(payload, size, mtime):
        if payload:
            try:
                evidence = json.loads(payload)
                if evidence["file_size"] == size and evidence["file_mtime_ns"] == mtime:
                    return evidence
            except (KeyError, ValueError, TypeError):
                LOGGER.warning("Invalid cached original Artist credit for an indexed track")
        return None

    def _artist_owner_inputs(self, db, album_keys=None):
        if not isinstance(self.database, Database):
            return [dict(row) for row in db.execute(
                "SELECT albums.*,owners.artist_name,owners.musicbrainz_artistid AS art004_owner_ids "
                "FROM albums JOIN artists owners ON owners.artist_key=albums.artist_key"
            ).fetchall()]
        if album_keys is not None and not album_keys:
            return []
        scope = "" if album_keys is None else " WHERE albums.album_key IN (" + ",".join(
            "?" for _ in album_keys
        ) + ")"
        rows = db.execute(
            "SELECT albums.*,owners.artist_name,owners.musicbrainz_artistid AS art004_owner_ids,"
            "chosen.category AS art004_manual_category,"
            "representative.file_size AS art004_rep_size,"
            "representative.file_mtime_ns AS art004_rep_mtime,"
            "evidence.payload_json AS art004_evidence "
            "FROM albums JOIN artists owners ON owners.artist_key=albums.artist_key "
            "LEFT JOIN album_categories chosen ON chosen.album_key=albums.album_key "
            "LEFT JOIN tracks representative ON representative.album_key=albums.album_key "
            "AND representative.path=albums.representative_file "
            "LEFT JOIN cache_entries evidence ON evidence.cache_key='art004:track:'||representative.track_key"
            + scope,
            tuple(album_keys or ()),
        ).fetchall()
        result = []
        for raw in rows:
            row = dict(raw)
            evidence = self._matching_file_evidence(
                row.pop("art004_evidence"), row.pop("art004_rep_size"), row.pop("art004_rep_mtime"),
            )
            if evidence is not None:
                row["artist_name"] = (
                    first_artist_value(evidence.get("album_artist") or "")
                    or first_artist_value(evidence.get("artist") or "")
                    or row["artist_name"]
                )
                if evidence.get("album_artist_mbids") is not None:
                    row["art004_owner_ids"] = evidence["album_artist_mbids"]
            result.append(row)
        return result

    @staticmethod
    def _artist_owner_candidates(rows, album_inputs):
        per_album = {}
        for album in album_inputs:
            per_album.setdefault(str(album["artist_key"]), []).append(album)
        return [
            {
                **dict(row),
                "artist_name": album["artist_name"],
                "alias_musicbrainz_artistid": album["art004_owner_ids"],
                "art004_album_key": str(album["album_key"]),
            }
            for row in rows
            for album in per_album.get(str(row["artist_key"]), ())
        ] + [dict(row) for row in rows if str(row["artist_key"]) not in per_album]

    def _owned_artist_album_keys(self, db, rows, album_inputs=None) -> dict[str, set[str]]:
        artist_keys = [
            str(row["artist_key"])
            for row in rows
            if not str(row["artist_key"] or "").startswith("credit:")
        ]
        if not artist_keys:
            return {}
        try:
            albums = self._artist_owner_inputs(db) if album_inputs is None else album_inputs
        except psycopg.OperationalError:
            return {}
        group_album_keys = {
            str(row["art004_album_key"])
            for row in rows if isinstance(row, dict) and "art004_album_key" in row
        }
        allowed_owners = set(artist_keys)
        result: dict[str, set[str]] = {}
        for album in albums:
            if (str(album["artist_key"]) in allowed_owners
                    and (not group_album_keys or str(album["album_key"]) in group_album_keys)
                    and self.artist_album_allowed(album)):
                result.setdefault(str(album["artist_key"]), set()).add(
                    str(album["album_key"])
                )
        return result

    def _projected_track_artists(
        self, db, *, allow_build: bool = True
    ) -> dict[str, dict[str, object]]:
        """Project selectable Artists from Artist-library Album credits.

        This projection owns membership in the left Artist file list.  The
        selected Artist's overview uses the separate appearance projection so
        its V/A, soundtrack, Featured, and curated Album cards remain visible.
        """
        generation = self._artist_projection_generation(db)
        token = self._artist_projection_token(generation, db)
        if generation:
            with self.lock:
                if (
                    self.artist_projection_cache is not None
                    and self.artist_projection_generation == token
                ):
                    LOGGER.debug(
                        "Artist projection cache hit: generation=%s artists=%d",
                        generation,
                        len(self.artist_projection_cache),
                    )
                    return self.artist_projection_cache

            persisted = self._load_persisted_artist_projection(db, token)
            if persisted is not None:
                with self.lock:
                    self.artist_projection_cache = persisted
                    self.artist_projection_generation = token
                    self.artist_projection_pending = False
                LOGGER.info(
                    "Artist projection restored: generation=%s artists=%d",
                    generation,
                    len(persisted),
                )
                return persisted

        # Startup warms this projection on one daemon thread. Interactive
        # requests never become the cold builder, even in the small race before
        # the warmup thread acquires the lock.
        if not allow_build:
            with self.lock:
                self.artist_projection_pending = True
            if isinstance(self.database, Database):
                self.request_artist_projection_warmup()
                raise ArtistProjectionPending("Artist catalog is still loading")
            return {}

        # A second builder receives the currently published result instead of
        # duplicating catalog-wide work and exhausting the PostgreSQL pool.
        if not self.artist_projection_build_lock.acquire(blocking=isinstance(self.database, Database)):
            with self.lock:
                self.artist_projection_pending = True
            return {}
        started = time.perf_counter()
        with self.lock:
            self.artist_projection_pending = True
        try:
            with self.lock:
                if self.artist_projection_generation == token and self.artist_projection_cache is not None:
                    return self.artist_projection_cache
            result, track_count = self._build_projected_track_artists(db)
            if generation:
                with self.lock:
                    self.artist_projection_cache = result
                    self.artist_projection_generation = token
            LOGGER.info(
                "Artist projection ready: generation=%s tracks=%d artists=%d seconds=%.3f",
                generation or "unversioned",
                track_count,
                len(result),
                time.perf_counter() - started,
            )
        finally:
            with self.lock:
                self.artist_projection_pending = False
            self.artist_projection_build_lock.release()
        if generation:
            self._save_persisted_artist_projection(token, result)
        return result

    def warm_artist_projection(self) -> None:
        if self.navidrome_directory is not None:
            return
        """Warm or restore the published Artist projection off the HTTP path."""
        try:
            with closing(self._connect_artist_catalog()) as db:
                self._projected_track_artists(db)
        except Exception as error:
            LOGGER.warning(
                "Artist projection warmup unavailable: error=%s",
                type(error).__name__,
            )

    def request_artist_projection_warmup(self) -> None:
        if not self.artist_projection_warmup_lock.acquire(blocking=False):
            return

        def warm():
            try:
                self.warm_artist_projection()
            finally:
                self.artist_projection_warmup_lock.release()

        Thread(target=warm, name="artist-catalog-warmup", daemon=True).start()

    def _build_projected_track_artists(
        self, db
    ) -> tuple[dict[str, dict[str, object]], int]:

        # Fetch the small completion ledger once.  A correlated LOWER(path)
        # EXISTS forced PostgreSQL to rescan that table for every Track because
        # it could not use the track_path primary key.  Normalizing the two
        # bounded result sets in Python is linear and preserves path semantics.
        try:
            completed_paths = {
                str(row["track_path"] or "").casefold()
                for row in db.execute(
                    "SELECT track_path FROM compilation_track_artwork "
                    "WHERE outcome IN ('embedded-replaced','embedded-existing')"
                ).fetchall()
            }
        except psycopg.DatabaseError:
            completed_paths = set()

        base = (
            "SELECT albums.album_key,albums.artist_key,albums.status,albums.path AS album_path,"
            "albums.compilation,albums.musicbrainz_albumid,"
            "owners.artist_name AS album_artist,tracks.artist_name,"
            "{artist_mbid} AS musicbrainz_artistid,tracks.title,tracks.path{evidence_columns} "
            "FROM tracks JOIN albums ON albums.album_key=tracks.album_key "
            "JOIN artists owners ON owners.artist_key=albums.artist_key {join_evidence} "
            "ORDER BY albums.album_key,tracks.path COLLATE NOCASE"
        )
        try:
            evidence_columns = join_evidence = ""
            if isinstance(self.database, Database):
                evidence_columns = ",tracks.file_size,tracks.file_mtime_ns,evidence.payload_json AS original_artist_credit"
                join_evidence = "LEFT JOIN cache_entries evidence ON evidence.cache_key='art004:track:'||tracks.track_key"
            rows = db.execute(
                base.format(
                    artist_mbid="tracks.musicbrainz_artistid",
                    evidence_columns=evidence_columns,
                    join_evidence=join_evidence,
                )
            ).fetchall()
        except psycopg.OperationalError:
            try:
                # Reduced read-only fixtures can predate per-track MBIDs; the
                # real Artist credit remains sufficient for card projection.
                rows = db.execute(base.format(artist_mbid="''", evidence_columns="", join_evidence="")).fetchall()
            except psycopg.OperationalError:
                return {}, 0
        rows = [
            {
                **dict(row),
                "comp_complete": str(row["path"] or "").casefold() in completed_paths,
            }
            for row in rows
        ]
        try:
            owner_inputs = {
                str(album["album_key"]): album for album in self._artist_owner_inputs(db)
            }
        except psycopg.OperationalError:
            owner_inputs = {}
        group_by_album = {}

        separator = ArtistSeparator()
        if not self.artist_separator_blocked:
            try:
                separator = parse_artist_separator(self.artist_separator_regex)
            except ValueError:
                # An older publication can retain its incompatible profile.
                # Settings explains why new configured splits are paused.
                pass

        track_edges = []
        for row in rows:
            album_key = str(row["album_key"])
            owner = owner_inputs.get(album_key)
            if album_key not in group_by_album:
                group_by_album[album_key] = self.album_library_group(
                    owner or {**row, "path": row["album_path"]},
                    artist_catalog=True,
                )
            group = group_by_album[album_key]
            owner_name = str(owner["artist_name"] if owner else row["album_artist"] or "")
            filename = Path(str(row["path"] or "").replace("\\", "/")).stem
            artist = str(row["artist_name"] or "")
            mbids = str(row["musicbrainz_artistid"] or "")
            title = str(row["title"] or "")
            if row.get("original_artist_credit") and (evidence := self._matching_file_evidence(
                row["original_artist_credit"], row["file_size"], row["file_mtime_ns"],
            )):
                artist, mbids, title = evidence["artist"], evidence["mbids"], evidence["title"]
            row_credits = catalog_credit_slots(
                artist, mbids, title, filename, owner_name, separator,
            )
            if row_credits:
                track_edges.append((row, album_key, group, owner_name, row_credits))

        result: dict[str, dict[str, object]] = {}
        for row, album_key, group, owner_name, row_credits in track_edges:
            recorded = set()
            track_path = str(row["path"] or "").replace("\\", "/").strip("/")
            for credit, position, paired_mbid, explicit in row_credits:
                identity = normalized_artist_identity(credit)
                projection = result.setdefault(identity, {
                    "artist_key": projected_artist_id(credit),
                    "artist_name": credit,
                    "musicbrainz_artistid": "",
                    "musicbrainz_artistids": set(),
                    "paired_label_ids": {},
                    "credit_labels": set(),
                    "track_credits": {},
                    "album_owners": {},
                    "primary_path": "",
                    "album_keys": set(),
                    "artist_album_keys": set(),
                    "statuses": {},
                    "comp_track_states": {},
                })
                projection["credit_labels"].add(credit)
                if paired_mbid:
                    projection["musicbrainz_artistids"].add(paired_mbid)
                    projection["paired_label_ids"].setdefault(credit, set()).add(
                        paired_mbid
                    )
                projection["album_owners"][album_key] = [
                    str(row["artist_key"]), owner_name,
                ]
                projection["track_credits"].setdefault(album_key, {}).setdefault(
                    track_path, []
                ).append([credit, position, paired_mbid, explicit])
                if group in FALLBACK_LIBRARY_GROUPS:
                    if identity not in recorded:
                        projection["comp_track_states"].setdefault(album_key, []).append(
                            bool(row["comp_complete"])
                        )
                        recorded.add(identity)
                    continue
                projection["album_keys"].add(album_key)
                if group == "artist" and explicit:
                    projection["artist_album_keys"].add(album_key)
                projection["statuses"][album_key] = str(
                    row["status"] or "unprocessed"
                )
        for projection in result.values():
            paired_ids = projection.pop("musicbrainz_artistids", set())
            projection["paired_artist_ids"] = sorted(paired_ids)
            projection["credit_labels"] = sorted(projection["credit_labels"])
            projection["musicbrainz_artistid"] = (
                next(iter(paired_ids)) if len(paired_ids) == 1 else ""
            )
            paired_labels = [
                {"name": name, "mbid": next(iter(ids))}
                for name, ids in projection.pop("paired_label_ids", {}).items()
                if len(ids) == 1
            ]
            paired_labels.sort(
                key=lambda value: (
                    ("mbid:" + value["mbid"]).casefold(),
                    normalized_artist_identity(value["name"]),
                    value["name"].casefold(),
                )
            )
            projection["paired_credit_labels"] = paired_labels
            if paired_labels:
                projection["artist_name"] = paired_labels[-1]["name"]
            projection["comp_statuses"] = {
                album_key: "complete" if states and all(states) else "incomplete"
                for album_key, states in projection.pop("comp_track_states", {}).items()
            }
        return result, len(rows)

    @staticmethod
    def _virtual_artist_row(projection: dict[str, object]) -> dict[str, object]:
        paired_alias_ids = {
            str(value.get("mbid") or "").strip().casefold()
            for value in projection.get("paired_credit_labels", ())
            if normalized_artist_identity(value.get("name", ""))
            == normalized_artist_identity(projection["artist_name"])
            and str(value.get("mbid") or "").strip()
        }
        return {
            "artist_key": projection["artist_key"],
            "artist_name": projection["artist_name"],
            "musicbrainz_artistid": projection["musicbrainz_artistid"],
            "alias_musicbrainz_artistid": (
                next(iter(paired_alias_ids)) if len(paired_alias_ids) == 1 else ""
            ),
            "primary_path": "",
            "album_count": len(projection["album_keys"]),
            "status": "unprocessed",
        }

    def _artist_identity_rows(self, db, artist_id: str, *, require_eligible: bool = False,
                              album_inputs=None):
        if self.navidrome_directory is not None:
            return self.navidrome_directory.identity(artist_id)
        try:
            selected = db.execute(
                "SELECT artist_key,artist_name,musicbrainz_artistid,primary_path,"
                "(SELECT COUNT(*) FROM albums WHERE albums.artist_key=artists.artist_key) AS album_count,status "
                "FROM artists WHERE artist_key=?",
                (artist_id,),
            ).fetchone()
            candidates = db.execute(
                "SELECT artist_key,artist_name,musicbrainz_artistid,primary_path,"
                "(SELECT COUNT(*) FROM albums WHERE albums.artist_key=artists.artist_key) AS album_count,status "
                "FROM artists"
            ).fetchall()
        except psycopg.OperationalError:
            # Small read-only SQLite fixtures predate the full catalog schema.
            try:
                selected = db.execute(
                    "SELECT artist_key,artist_name,musicbrainz_artistid,primary_path,"
                    "0 AS album_count,status FROM artists WHERE artist_key=?",
                    (artist_id,),
                ).fetchone()
                candidates = db.execute(
                    "SELECT artist_key,artist_name,musicbrainz_artistid,primary_path,"
                    "0 AS album_count,status FROM artists"
                ).fetchall()
            except psycopg.OperationalError:
                selected = db.execute(
                    "SELECT artist_key,artist_name,'' AS musicbrainz_artistid,'' AS primary_path,"
                    "0 AS album_count,'unprocessed' AS status FROM artists WHERE artist_key=?",
                    (artist_id,),
                ).fetchone()
                candidates = db.execute(
                    "SELECT artist_key,artist_name,'' AS musicbrainz_artistid,'' AS primary_path,"
                    "0 AS album_count,'unprocessed' AS status FROM artists"
                ).fetchall()
        projected = self._projected_track_artists(db)
        if album_inputs is None:
            try:
                album_inputs = self._artist_owner_inputs(db)
            except psycopg.OperationalError:
                album_inputs = []
        candidates = self._artist_owner_candidates(candidates, album_inputs)
        existing_identities = {
            normalized_artist_identity(row["artist_name"]) for row in candidates
        }
        candidates = [*candidates, *(
            self._virtual_artist_row(value)
            for identity, value in projected.items()
            if identity not in existing_identities
        )]
        direct = None
        for key, canonical, group in self._artist_selection_groups(candidates, projected):
            if key == str(artist_id):
                direct = key, canonical, group
                break
            if selected is not None and direct is None and any(
                str(row["artist_key"]) == str(artist_id) for row in group
            ):
                direct = key, canonical, group
        if direct is None:
            raise KeyError("Artist not found")
        selection_id, canonical, aliases = direct
        if require_eligible and synthetic_album_artist(canonical["artist_name"]):
            raise KeyError("Artist not found")
        owned_albums = self._owned_artist_album_keys(db, aliases, album_inputs)
        if require_eligible or str(artist_id).startswith("credit:"):
            appearance = self._artist_group_projection(projected, aliases)
            if not appearance.get("artist_album_keys") and not owned_albums:
                raise KeyError("Artist not found")
        display_name = self._artist_display_name(
            aliases,
            projected,
            owned_albums,
        )
        # The returned mapping overlays presentation text only; the canonical
        # PostgreSQL key, MBID, paths and Album ownership stay intact.
        canonical = {**dict(canonical), "artist_name": display_name, "selection_id": selection_id}
        return canonical, aliases

    @staticmethod
    def _navidrome_auth_query(credential: dict[str, object]) -> dict[str, str]:
        query = {"v": "1.16.1", "c": "SPLINED-webgui", "f": "json"}
        if credential.get("auth_method") == "api_key" and credential.get("api_key"):
            query["apiKey"] = str(credential["api_key"])
        else:
            salt = secrets.token_hex(6)
            password = str(credential.get("password") or "")
            query.update({
                "u": str(credential.get("username") or ""),
                "s": salt,
                "t": hashlib.md5((password + salt).encode(), usedforsecurity=False).hexdigest(),
            })
        return query

    def _navidrome_call(self, credential, method: str, parameters: dict[str, str]):
        base = str(credential.get("server_url") or "").rstrip("/")
        if urlsplit(base).scheme not in {"http", "https"}:
            raise ValueError("Invalid Navidrome URL")
        response = requests.get(
            base + "/rest/" + method + ".view",
            params={**self._navidrome_auth_query(credential), **parameters},
            timeout=15,
            allow_redirects=False,
        )
        if response.status_code != 200:
            raise ValueError("Navidrome did not return library metadata")
        envelope = response.json().get("subsonic-response", {})
        if envelope.get("status") != "ok":
            if str((envelope.get("error") or {}).get("code")) == "70":
                raise NavidromeNotFound("Navidrome item not found")
            raise ValueError("Navidrome did not return library metadata")
        return envelope

    def album_rating(self, row, *, change=None):
        """Resolve a catalog Album to a unique Navidrome Album on the configured account."""
        credential = self._read_thumbnail_credential()
        if not credential.get("server_url"):
            raise ValueError("Navidrome is not configured")
        title = str(row["album_name"])
        release = valid_mbid(str(row["musicbrainz_albumid"] or ""))
        folder = Path(row["path"]).resolve().relative_to(self.music.resolve()).as_posix()
        if folder == ".":
            raise ValueError("Choose an indexed Album folder")

        def call(method, **params):
            try:
                return self._navidrome_call(credential, method, params)
            except (requests.RequestException, ValueError, KeyError, AttributeError, TypeError):
                # Never propagate an authenticated request URL into an error or audit.
                raise ValueError("Navidrome rating unavailable. Check the configured account.") from None

        # A title is only a search hint. Even a previously stored appearance
        # must still match this release or the indexed Album folder.
        def verified(album):
            if not isinstance(album, dict) or not album.get("id"):
                return False
            remote = valid_mbid(str(album.get("musicBrainzId") or ""))
            if remote and release:
                return remote == release
            songs = album.get("song") or []
            return any(isinstance(song, dict) and
                       str(song.get("path") or "").replace("\\", "/").strip("/").rpartition("/")[0] == folder
                       for song in ([songs] if isinstance(songs, dict) else songs))

        with closing(self.connect()) as db:
            ids = {str(item["navidrome_album_id"]) for item in db.execute(
                "SELECT DISTINCT navidrome_album_id FROM artist_album_appearances WHERE album_key=?",
                (row["album_key"],),
            ).fetchall() if item["navidrome_album_id"]}
        if not ids:
            result = call("search3", query=release or title, artistCount="0", songCount="0",
                          albumCount="100").get("searchResult3") or {}
            matches = result.get("album") or []
            if isinstance(matches, dict):
                matches = [matches]
            ids = {str(a["id"]) for a in matches if isinstance(a, dict) and a.get("id") and (
                (release and valid_mbid(str(a.get("musicBrainzId") or "")) == release)
                or (not release and normalized_album_identity(a.get("name", "")) == normalized_album_identity(title))
            )}
        if len(ids) != 1:
            raise ValueError("No unique Navidrome Album match for this rating")
        remote_id, = ids

        def read():
            album = call("getAlbum", id=remote_id).get("album")
            if not verified(album) or album["id"] != remote_id:
                raise ValueError("Cannot verify this Navidrome Album")
            value = album.get("userRating", 0)
            if type(value) is not int or not 0 <= value <= 5:
                raise ValueError("Navidrome returned an invalid Album rating")
            return value

        rating = read()
        if change is not None:
            value = change.get("rating")
            if type(value) is not int or not 0 <= value <= 5:
                raise ValueError("Album ratings must be whole stars from 0 to 5")
            if change.get("target") != remote_id or change.get("previous") != rating:
                raise ValueError("Album or rating changed. Reopen the rating to review it.")
            if value != rating:
                call("setRating", id=remote_id, rating=str(value))
                rating = read()
                if rating != value:
                    raise ValueError("Navidrome did not confirm this rating. Reopen it to check.")
        return {"rating": rating, "target": remote_id}

    @staticmethod
    def _navidrome_song_has_artist(song, artist_id: str, artist_name: str) -> bool:
        artist_id = artist_id.strip().casefold()
        artist_name = normalized_artist_identity(artist_name)
        if artist_id and str(song.get("artistId") or "").strip().casefold() == artist_id:
            return True
        if normalized_artist_identity(song.get("artist", "")) == artist_name:
            return True
        artists = song.get("artists") or []
        if isinstance(artists, dict):
            artists = [artists]
        return any(
            isinstance(item, dict) and (
                artist_id and str(item.get("id") or "").strip().casefold() == artist_id
                or normalized_artist_identity(item.get("name", "")) == artist_name
            )
            for item in artists
        )

    @staticmethod
    def _artist_portrait_identity(artist) -> str:
        return (
            str(artist["artist_key"])
            + "\0"
            + normalized_artist_identity(artist["artist_name"])
        )

    def _artist_portrait_directory(self) -> Path | None:
        if self.storage is not None:
            return self.storage.thumbnail_cache()
        return self.cache / "navidrome-thumbnails" / "artists" if self.cache is not None else None

    def _shared_navidrome_path(self, credential, remote_artist, size):
        cover_id = str(remote_artist.get("coverArt") or "").strip()
        server = str(credential.get("server_url") or "").strip()
        if not server or not cover_id:
            return None
        return self.storage.path("navidrome") / navidrome_artwork_filename(server, cover_id, size)

    @staticmethod
    def _valid_shared_navidrome_png(path):
        if path is None or path.is_symlink() or not path.is_file():
            return False
        try:
            with Image.open(path) as opened:
                if (opened.format != "PNG" or opened.mode != "RGBA" or opened.get_format_mimetype() == "image/apng"
                        or opened.width * opened.height > 64 * 1024 * 1024):
                    return False
                opened.load()
                return True
        except (OSError, ValueError, Image.DecompressionBombError):
            return False

    def _existing_shared_navidrome_path(self, path):
        return path if self._valid_shared_navidrome_png(path) else None

    def _read_thumbnail_credential(self):
        try:
            value = json.loads((self.credentials / "navidrome.json").read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _navidrome_cover_response(self, credential, cover_id, size):
        base = str(credential["server_url"]).strip().rstrip("/")
        params = {**self._navidrome_auth_query(credential), "id": str(cover_id).strip()}
        if size:
            params["size"] = str(size)
        return requests.get(base + "/rest/getCoverArt.view", params=params, timeout=10, allow_redirects=False)

    def _cache_shared_navidrome_thumbnail(self, credential, remote_artist, size):
        path = self._shared_navidrome_path(credential, remote_artist, size)
        if path is None:
            return None
        def download():
            return self._navidrome_cover_response(credential, remote_artist["coverArt"], size)
        return self._publish_navidrome_thumbnail(path, download)

    def _cache_navidrome_image_url(self, url, size):
        url = str(url or "").strip()
        if urlsplit(url).scheme not in {"http", "https"}:
            return None
        digest = sha256(f"artist\n{url}\n{size}".encode()).hexdigest()
        path = self.storage.path("navidrome") / f"navidrome-url-{size}-{digest}.png"
        return self._publish_navidrome_thumbnail(
            path, lambda: requests.get(url, timeout=10, allow_redirects=False),
        )

    def _publish_navidrome_thumbnail(self, path, download):
        if self._valid_shared_navidrome_png(path):
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        claim = path.with_name(f".{path.name}.pending")
        deadline = time.monotonic() + 45
        while True:
            try:
                with claim.open("xb"):
                    pass
            except FileExistsError:
                if self._valid_shared_navidrome_png(path):
                    return path
                if time.monotonic() >= deadline:
                    raise TimeoutError("Navidrome artwork cache publication is still claimed")
                time.sleep(0.05)
            else:
                break
        temporary = None
        try:
            if self._valid_shared_navidrome_png(path):
                return path
            response = download()
            response.raise_for_status()
            if len(response.content) > 8 * 1024 * 1024:
                raise ValueError("Navidrome thumbnail exceeds 8 MB")
            with Image.open(BytesIO(response.content)) as opened:
                if opened.width * opened.height > 64 * 1024 * 1024:
                    raise ValueError("Navidrome thumbnail exceeds the pixel limit")
                artwork = opened.convert("RGBA")
                artwork.info.clear()
            with tempfile.NamedTemporaryFile(
                prefix=".navidrome-", suffix=".png", dir=path.parent, delete=False,
            ) as staged:
                temporary = Path(staged.name)
                artwork.save(staged, format="PNG")
            os.replace(temporary, path)
            return path
        finally:
            try:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            finally:
                claim.unlink(missing_ok=True)

    def _is_navidrome_artwork(self, path):
        if path is None:
            return False
        directory = self.storage.path("navidrome") if self.storage else self._artist_portrait_directory()
        return directory is not None and inside(path, directory)

    def _navidrome_thumbnail_path(self, artist, variant: str = "web-v1") -> Path | None:
        directory = self._artist_portrait_directory()
        if directory is None:
            return None
        if self.storage is not None:
            credential = self._read_thumbnail_credential()
            if variant == "web-v1":
                store = OverviewStore(self.storage, str(artist["artist_name"]))
                if document := store.read():
                    provider = store.provider_for(document, provider_key(str(credential.get("server_url") or "")))
                    cached = store.artwork(document["local"]["portrait"]) or store.artwork(provider["portrait"])
                    if cached is not None:
                        return cached
            remote = self.navidrome_artist_directory.get(normalized_artist_identity(artist["artist_name"]))
            if remote is None:
                return None
            size = 0 if variant == ARTIST_SEARCH_NAVIDROME_VARIANT else 192
            path = self._shared_navidrome_path(credential, remote, size)
            return self._existing_shared_navidrome_path(path)
        # Bind persistent provider pixels to both the durable row and visible
        # Artist identity. A catalog refresh may legitimately reuse a
        # transport key; an old Bette Midler cache entry must never become an
        # A. R. Rahman portrait merely because that key was reused.
        identity = sha256(
            self._artist_portrait_identity(artist).encode("utf-8")
        ).hexdigest()[:32]
        path = directory / (variant + "-" + identity + ".png")
        return path if path.is_file() else None

    def _cache_navidrome_thumbnail(
        self,
        artist,
        credential,
        remote_artist,
        *,
        size: int = 192,
        variant: str = "web-v1",
    ) -> Path | None:
        if self.storage is not None:
            with self.thumbnail_download_slots:
                path = self._cache_shared_navidrome_thumbnail(credential, remote_artist, size)
            if path is not None:
                self.portrait_cache.pop(str(artist["artist_key"]), None)
            return path
        cached = self._navidrome_thumbnail_path(artist, variant)
        if cached is not None:
            return cached
        cover_id = str(remote_artist.get("coverArt") or "").strip()
        directory = self._artist_portrait_directory()
        if not cover_id or directory is None:
            return None
        base = str(credential.get("server_url") or "").rstrip("/")
        with self.thumbnail_download_slots:
            cached = self._navidrome_thumbnail_path(artist, variant)
            if cached is not None:
                return cached
            params = {**self._navidrome_auth_query(credential), "id": cover_id}
            if size:
                params["size"] = str(size)
            response = requests.get(
                base + "/rest/getCoverArt.view",
                params=params,
                timeout=20,
                allow_redirects=False,
            )
            response.raise_for_status()
            if len(response.content) > 8 * 1024 * 1024:
                raise ValueError("Navidrome artist thumbnail exceeds 8 MB")
            with Image.open(BytesIO(response.content)) as opened:
                opened.verify()
            directory.mkdir(parents=True, exist_ok=True)
            identity = sha256(
                self._artist_portrait_identity(artist).encode("utf-8")
            ).hexdigest()[:32]
            path = directory / (variant + "-" + identity + ".png")
            descriptor, temporary = tempfile.mkstemp(prefix=".navidrome-", suffix=".png", dir=directory)
            try:
                os.close(descriptor)
                with Image.open(BytesIO(response.content)) as opened:
                    opened.convert("RGBA").save(temporary, format="PNG", optimize=True)
                os.replace(temporary, path)
            finally:
                Path(temporary).unlink(missing_ok=True)
        self.portrait_cache.pop(str(artist["artist_key"]), None)
        return path

    def _cache_navidrome_similar_thumbnail(
        self, remote_artist: dict[str, object], credential: dict[str, object]
    ) -> Path | None:
        """Cache provider-authorized Similar Artist imagery behind a local URL."""
        if self.storage is not None:
            return self._cache_shared_navidrome_thumbnail(credential, remote_artist, 192)
        directory = self._similar_thumbnail_directory()
        cover_id = str(remote_artist.get("coverArt") or "").strip()
        if directory is None or not cover_id:
            return None
        identity = sha256(
            (str(remote_artist.get("id") or "") + "\0" + str(remote_artist.get("name") or "") + "\0" + cover_id).encode("utf-8")
        ).hexdigest()[:32]
        path = directory / ("web-v1-" + identity + ".png")
        if path.is_file():
            return path
        base = str(credential.get("server_url") or "").rstrip("/")
        response = requests.get(
            base + "/rest/getCoverArt.view",
            params={**self._navidrome_auth_query(credential), "id": cover_id, "size": "192"},
            timeout=20,
            allow_redirects=False,
        )
        response.raise_for_status()
        if len(response.content) > 8 * 1024 * 1024:
            raise ValueError("Navidrome Similar Artist image is too large")
        with Image.open(BytesIO(response.content)) as opened:
            opened.verify()
        directory.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=".navidrome-", suffix=".png", dir=directory)
        try:
            os.close(descriptor)
            with Image.open(BytesIO(response.content)) as opened:
                opened.convert("RGBA").save(temporary, format="PNG", optimize=True)
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return path

    def _similar_thumbnail_directory(self):
        return self.cache / "navidrome-thumbnails" / "similar" if self.cache is not None else None

    def _navidrome_similar_thumbnail_path(
        self, remote_artist: dict[str, object]
    ) -> Path | None:
        """Return an already cached Similar Artist image without blocking metadata."""
        if self.storage is not None:
            path = self._shared_navidrome_path(self._read_thumbnail_credential(), remote_artist, 192)
            return self._existing_shared_navidrome_path(path)
        directory = self._similar_thumbnail_directory()
        cover_id = str(remote_artist.get("coverArt") or "").strip()
        if directory is None or not cover_id:
            return None
        identity = sha256(
            (str(remote_artist.get("id") or "") + "\0" + str(remote_artist.get("name") or "") + "\0" + cover_id).encode("utf-8")
        ).hexdigest()[:32]
        path = directory / ("web-v1-" + identity + ".png")
        return path if path.is_file() else None

    @staticmethod
    def _navidrome_similar_thumbnail_url(remote_artist: dict[str, object]) -> str:
        """Return a lazy, authenticated local URL for a Similar Artist image.

        Artist metadata must remain usable before provider artwork finishes.
        The browser therefore requests each visible portrait independently;
        the endpoint below validates and caches it through the configured
        Navidrome connection without exposing provider credentials.
        """
        artist_id = str(remote_artist.get("id") or "").strip()
        name = str(remote_artist.get("name") or "").strip()
        cover_art = str(remote_artist.get("coverArt") or "").strip()
        if not artist_id or not name or not cover_art:
            return ""
        return (
            "/api/artist/similar-thumbnail?provider_id=" + quote(artist_id, safe="")
            + "&name=" + quote(name, safe="")
            + "&cover_art=" + quote(cover_art, safe="")
        )

    def similar_artist_thumbnail(
        self, provider_id: str, name: str, cover_art: str
    ) -> Path:
        """Resolve one provider-authorized Similar Artist portrait lazily."""
        provider_id = str(provider_id or "").strip()
        name = str(name or "").strip()
        cover_art = str(cover_art or "").strip()
        if (
            not provider_id or not name or not cover_art
            or len(provider_id) > 256 or len(name) > 512 or len(cover_art) > 512
            or any(value in cover_art for value in ("/", "\\", ".."))
        ):
            raise FileNotFoundError("Similar Artist artwork is unavailable")
        remote_artist = {"id": provider_id, "name": name, "coverArt": cover_art}
        cached = self._navidrome_similar_thumbnail_path(remote_artist)
        if cached is not None:
            return cached
        credential_path = self.credentials / "navidrome.json"
        if not credential_path.is_file():
            raise FileNotFoundError("Navidrome credentials are unavailable")
        credential = json.loads(credential_path.read_text(encoding="utf-8"))
        # Similar Artist portraits are independently lazy-loaded by the
        # browser. Share the same bounded provider-download allowance as the
        # main Artist thumbnails so opening an overview cannot create an
        # unbounded burst of Navidrome requests.
        with self.thumbnail_download_slots:
            cached = self._navidrome_similar_thumbnail_path(remote_artist)
            if cached is None:
                cached = self._cache_navidrome_similar_thumbnail(remote_artist, credential)
        if cached is None:
            raise FileNotFoundError("Similar Artist artwork is unavailable")
        return cached

    def _navidrome_artist(self, key, name):
        if directory := self.navidrome_directory:
            item = directory.artists.get(key)
            return dict(item, id=item.get("navidrome_id") or key) if item and item.get("coverArt") else None
        return self._navidrome_artists_by_name().get(normalized_artist_identity(name))

    def _navidrome_artists_by_name(self) -> dict[str, dict[str, object]]:
        """Load Navidrome's artist directory with bounded, recoverable retries."""
        credential_path = self.credentials / "navidrome.json"
        if not credential_path.is_file():
            with self.lock:
                return dict(self.navidrome_artist_directory)
        now = time.monotonic()
        with self.lock:
            if self.navidrome_directory_loading or now < self.navidrome_directory_retry_at:
                return dict(self.navidrome_artist_directory)
            self.navidrome_directory_loading = True
        try:
            credential = json.loads(credential_path.read_text(encoding="utf-8"))
            envelope = self._navidrome_call(credential, "getArtists", {})
            indexes = envelope.get("artists", {}).get("index", [])
            if isinstance(indexes, dict):
                indexes = [indexes]
            directory: dict[str, dict[str, object]] = {}
            for index in indexes:
                values = index.get("artist", []) if isinstance(index, dict) else []
                values = [values] if isinstance(values, dict) else values
                for remote in values:
                    if not isinstance(remote, dict) or not str(remote.get("coverArt") or "").strip():
                        continue
                    directory.setdefault(normalized_artist_identity(remote.get("name", "")), remote)
        except (OSError, ValueError, KeyError, TypeError, requests.RequestException, json.JSONDecodeError):
            with self.lock:
                self.navidrome_directory_failures += 1
                delay = min(300.0, 5.0 * (2 ** min(self.navidrome_directory_failures - 1, 6)))
                self.navidrome_directory_retry_at = time.monotonic() + delay
                self.navidrome_directory_loading = False
                return dict(self.navidrome_artist_directory)
        with self.lock:
            self.navidrome_artist_directory = directory
            self.navidrome_directory_failures = 0
            self.navidrome_directory_retry_at = time.monotonic() + (300.0 if directory else 30.0)
            self.navidrome_directory_loading = False
            return dict(directory)

    def _stored_artist_appearances(self, db, artist_id: str) -> dict[str, object]:
        try:
            rows = db.execute(
                "SELECT appearances.album_key,appearances.featured,"
                "appearances.navidrome_album_id,appearances.song_paths_json,"
                "albums.path,albums.compilation,"
                "owners.artist_name AS album_artist_name "
                "FROM artist_album_appearances appearances "
                "LEFT JOIN albums ON albums.album_key=appearances.album_key "
                "LEFT JOIN artists owners ON owners.artist_key=albums.artist_key "
                "WHERE appearances.artist_key=?",
                (artist_id,),
            ).fetchall()
        except Exception:
            # SQLite fixtures intentionally do not carry the WebGUI-only table.
            if isinstance(self.database, Database) and db.execute(
                "SELECT 1 FROM artists WHERE artist_key=?", (artist_id,)
            ).fetchone() is not None:
                raise
            return {"album_keys": set(), "featured_album_keys": set(), "song_paths": {}}
        eligible = [row for row in rows if row["path"] is not None]
        return {
            "album_keys": {str(row["album_key"]) for row in eligible},
            "featured_album_keys": {
                str(row["album_key"])
                for row in eligible
                if bool(row["featured"])
                and (
                    row["album_artist_name"] is None
                    or not synthetic_album_artist(row["album_artist_name"])
                )
            },
            "song_paths": {
                str(row["album_key"]): json.loads(str(row["song_paths_json"] or "[]"))
                for row in eligible
            },
        }

    @staticmethod
    def _merge_artist_appearances(*contexts) -> dict[str, object]:
        album_keys: set[str] = set()
        featured: set[str] = set()
        song_paths: dict[str, set[str]] = {}
        genres: set[str] = set()
        roles: set[str] = set()
        result: dict[str, object] = {}
        for context in contexts:
            if not context:
                continue
            album_keys.update(str(value) for value in context.get("album_keys", set()))
            featured.update(str(value) for value in context.get("featured_album_keys", set()))
            genres.update(str(value) for value in context.get("genres", []))
            roles.update(str(value) for value in context.get("roles", []))
            for key, values in context.get("song_paths", {}).items():
                song_paths.setdefault(str(key), set()).update(str(value) for value in values)
            if context.get("navidrome_artist_id"):
                result["navidrome_artist_id"] = str(context["navidrome_artist_id"])
        result.update({
            "album_keys": album_keys,
            "featured_album_keys": featured,
            "song_paths": {key: sorted(values) for key, values in song_paths.items()},
            "genres": sorted(genres),
            "roles": sorted(roles),
        })
        return result

    def _indexed_artist_appearances(self, db, artist, aliases) -> dict[str, object]:
        if self.navidrome_directory is not None:
            return self.navidrome_directory.appearance(artist["artist_key"])
        """Use the list's published local credit edges for the Overview."""
        identities = {normalized_artist_identity(row["artist_name"]) for row in aliases}
        projected = self._projected_track_artists(db)
        featured: set[str] = set()
        paths: dict[str, set[str]] = {}
        comp_statuses: dict[str, str] = {}
        for identity in identities:
            evidence = projected.get(identity, {})
            for album, status in evidence.get("comp_statuses", {}).items():
                if album not in comp_statuses or status == "incomplete":
                    comp_statuses[album] = status
            for key, track_credits in evidence.get("track_credits", {}).items():
                paths.setdefault(key, set()).update(track_credits)
                _, owner_name = evidence["album_owners"][key]
                if (normalized_artist_identity(owner_name) not in identities
                        and not synthetic_album_artist(owner_name)):
                    featured.add(key)
        return {
            "album_keys": set(paths),
            "featured_album_keys": featured,
            "song_paths": {key: sorted(values) for key, values in paths.items()},
            "comp_statuses": comp_statuses,
        }

    def _artist_appearance_context(self, artist, aliases, db, *, refresh=False, token=None, indexed=None) -> dict[str, object]:
        if self.navidrome_directory is not None:
            return self.navidrome_directory.appearance(artist["artist_key"])
        canonical_id = str(artist["artist_key"])
        selection_id = str(artist.get("selection_id") or canonical_id)
        if token is None:
            token = self._artist_projection_token(self._artist_projection_generation(db), db)
        with self.lock:
            cached_entry = self.appearance_cache.get(selection_id)
            cached = cached_entry[1] if cached_entry is not None and cached_entry[0] == token else None
        # A reused durable key can address more than one presentation when
        # local IDs conflict. The durable provider cache has no way to
        # distinguish those presentations, so use their selection-scoped data.
        stored = self._stored_artist_appearances(db, canonical_id) if selection_id == canonical_id else {}
        if indexed is None:
            indexed = self._indexed_artist_appearances(db, artist, aliases)
        baseline = self._merge_artist_appearances(stored, indexed)
        if not refresh:
            return self._merge_artist_appearances(baseline, cached)
        credential_path = self.credentials / "navidrome.json"
        if not credential_path.is_file():
            return baseline
        try:
            credential = json.loads(credential_path.read_text(encoding="utf-8"))
            matches = []
            artist_catalog = self._navidrome_call(credential, "getArtists", {})
            indexes = artist_catalog.get("artists", {}).get("index", [])
            if isinstance(indexes, dict):
                indexes = [indexes]
            for index in indexes:
                values = index.get("artist", []) if isinstance(index, dict) else []
                matches.extend([values] if isinstance(values, dict) else values)
            if not matches:
                search = self._navidrome_call(
                    credential,
                    "search3",
                    {"query": str(artist["artist_name"]), "artistCount": "20", "albumCount": "0", "songCount": "0"},
                )
                values = search.get("searchResult3", {}).get("artist", [])
                matches = [values] if isinstance(values, dict) else values
            remote_artist = next(
                (item for item in matches if isinstance(item, dict)
                 and normalized_artist_identity(item.get("name", ""))
                 == normalized_artist_identity(artist["artist_name"])),
                None,
            )
            if remote_artist is None:
                LOGGER.info(
                    "Artist appearance catalog has no exact Navidrome identity: artist=%s",
                    str(artist["artist_name"]),
                )
                return baseline
            remote_id = str(remote_artist.get("id") or "")
            all_albums = db.execute(
                "SELECT albums.*,artists.artist_name FROM albums "
                "JOIN artists ON artists.artist_key=albums.artist_key"
            ).fetchall()
            by_relative_path = {}
            for row in all_albums:
                try:
                    relative = Path(str(row["path"])).resolve().relative_to(self.music.resolve())
                except (OSError, ValueError):
                    continue
                key = str(relative).replace("\\", "/").strip("/")
                by_relative_path[key] = row
            song_paths: dict[str, set[str]] = {}
            remote_album_ids: dict[str, str] = {}
            genres: set[str] = set()
            roles: set[str] = set()
            for page in range(20):
                envelope = self._navidrome_call(
                    credential,
                    "search3",
                    {"query": str(artist["artist_name"]), "artistCount": "0", "albumCount": "0",
                     "songCount": "500", "songOffset": str(page * 500)},
                )
                songs = envelope.get("searchResult3", {}).get("song", [])
                if isinstance(songs, dict):
                    songs = [songs]
                for song in songs:
                    if not isinstance(song, dict) or not self._navidrome_song_has_artist(
                        song, remote_id, str(artist["artist_name"])
                    ):
                        continue
                    raw_path = str(song.get("path") or "").replace("\\", "/").strip("/")
                    parent = raw_path.rsplit("/", 1)[0] if "/" in raw_path else ""
                    row = by_relative_path.get(parent)
                    if row is None and parent:
                        matches_by_path = [
                            candidate for path, candidate in by_relative_path.items()
                            if parent.endswith("/" + path) or path.endswith("/" + parent)
                        ]
                        row = matches_by_path[0] if len(matches_by_path) == 1 else None
                    if row is None or self.is_fallback_album(row):
                        title = normalized_album_identity(song.get("album", ""))
                        album_artist = normalized_artist_identity(song.get("albumArtist", ""))
                        year = str(song.get("year") or "").strip()
                        candidates = [
                            candidate for candidate in all_albums
                            if normalized_album_identity(candidate["album_name"]) == title
                            and (not album_artist or normalized_artist_identity(candidate["artist_name"]) == album_artist)
                            and (not year or not str(candidate["release_year"] or "").strip()
                                 or str(candidate["release_year"]).strip() == year)
                        ]
                        row = candidates[0] if len(candidates) == 1 else None
                    if row is None or self.is_fallback_album(row):
                        continue
                    key = str(row["album_key"])
                    song_paths.setdefault(key, set()).add(raw_path)
                    remote_album_ids[key] = str(song.get("albumId") or "")
                    genre = str(song.get("genre") or "").strip()
                    if genre:
                        genres.add(genre)
                    for item in song.get("genres") or []:
                        if isinstance(item, dict) and item.get("name"):
                            genres.add(str(item["name"]))
                    for item in song.get("artists") or []:
                        if not isinstance(item, dict):
                            continue
                        if str(item.get("id") or "").casefold() != remote_id.casefold() \
                                and normalized_artist_identity(item.get("name", "")) != normalized_artist_identity(artist["artist_name"]):
                            continue
                        for role in item.get("roles") or []:
                            value = str(role.get("name") if isinstance(role, dict) else role).strip()
                            if value:
                                roles.add(value)
                        if item.get("role"):
                            roles.add(str(item["role"]))
                if len(songs) < 500:
                    break
            alias_ids = {str(row["artist_key"]) for row in aliases}
            featured = {
                key for key in song_paths
                if next(
                    (
                        str(row["artist_key"]) not in alias_ids
                        and not synthetic_album_artist(row["artist_name"])
                        for row in all_albums
                        if str(row["album_key"]) == key
                    ),
                    False,
                )
            }
            remote_context = {
                "album_keys": set(song_paths),
                "featured_album_keys": featured,
                "song_paths": {key: sorted(paths) for key, paths in song_paths.items()},
                "genres": sorted(genres),
                "roles": sorted(roles),
                "navidrome_artist_id": remote_id,
            }
            context = self._merge_artist_appearances(baseline, remote_context)
            try:
                self._cache_navidrome_thumbnail(artist, credential, remote_artist)
            except (OSError, ValueError, requests.RequestException):
                pass
            if isinstance(self.database, Database) and (
                self._artist_projection_token(self._artist_projection_generation(db), db) != token
            ):
                return baseline
            if selection_id == canonical_id and isinstance(self.database, Database) and db.execute(
                "SELECT 1 FROM artists WHERE artist_key=?", (canonical_id,)
            ).fetchone() is not None:
                db.execute("DELETE FROM artist_album_appearances WHERE artist_key=?", (canonical_id,))
                for key in sorted(song_paths):
                    db.execute(
                        "INSERT INTO artist_album_appearances"
                        "(artist_key,album_key,navidrome_album_id,featured,song_paths_json) "
                        "VALUES(?,?,?,?,?) ON CONFLICT(artist_key,album_key) DO UPDATE SET "
                        "navidrome_album_id=excluded.navidrome_album_id,"
                        "featured=excluded.featured,song_paths_json=excluded.song_paths_json,"
                        "updated_at=now()",
                        (canonical_id, key, remote_album_ids.get(key, ""), int(key in featured),
                         json.dumps(remote_context["song_paths"][key])),
                    )
                db.commit()
            with self.lock:
                self.appearance_cache[selection_id] = (token, remote_context)
            LOGGER.info(
                "Artist appearance catalog ready: artist=%s albums=%d featured=%d comp_paths=%d",
                str(artist["artist_name"]),
                len(context["album_keys"]),
                len(context["featured_album_keys"]),
                sum(len(paths) for paths in context["song_paths"].values()),
            )
            return context
        except (OSError, ValueError, KeyError, TypeError, requests.RequestException, json.JSONDecodeError) as error:
            # Never log credential-bearing request URLs or exception text.
            LOGGER.warning(
                "Artist appearance catalog unavailable: artist=%s error=%s; using stored projection",
                str(artist["artist_name"]),
                type(error).__name__,
            )
            return baseline

    def refresh_artist_appearances(self, artist_id: str) -> dict[str, object]:
        with closing(self.connect()) as db:
            artist, aliases = self._artist_identity_rows(db, artist_id, require_eligible=True)
            return self._artist_appearance_context(artist, aliases, db, refresh=True)

    def upscale_preview(self, image_url: str) -> dict[str, object]:
        source = self.image_source(image_url)
        with Image.open(source if isinstance(source, Path) else BytesIO(source)) as opened:
            prepared = ImageOps.exif_transpose(opened).convert("RGB")
        width, height = prepared.size
        short_side = min(width, height)
        # Mirror the default Windows 1800-pixel ideal and 200% safety ceiling.
        requested = 1800 / short_side if short_side else 1
        scale = requested if 1 < requested <= 2 else 1
        if scale > 1:
            prepared = prepared.resize((round(width * scale), round(height * scale)), Image.Resampling.LANCZOS)
        output = BytesIO()
        prepared.save(output, format="PNG")
        return {"image": self.image(output.getvalue()), "width": prepared.width,
                "height": prepared.height, "bytes": output.tell(), "upscaled": scale > 1,
                "reason": "enlarged to the 1800-pixel ideal" if scale > 1 else
                "source already meets the ideal" if requested <= 1 else
                "required enlargement exceeds the 200% limit"}

    def artists(
        self, query: str, *, nonblocking_projection: bool = False
    ) -> list[dict[str, object]]:
        rows, _ = self.artist_list(query, nonblocking_projection=nonblocking_projection)
        return rows

    @staticmethod
    def _saved_artist_art(db):
        return {
            row["cache_key"].removeprefix(WEB_ARTIST_CLASSIFICATION + ":"): row["payload_json"] == "true"
            for row in db.execute(
                "SELECT cache_key,payload_json FROM cache_entries WHERE cache_type=? AND payload_json IN ('true','false')",
                (WEB_ARTIST_CLASSIFICATION,),
            )
        }

    def _album_filter_evidence(self, row):
        return {
            "album_key": str(row["album_key"]),
            "status": self._effective_album_status(row),
            "static_cover": self._static_cover_for_classification(row),
            "webp_cover": bool(row["webp_found"]) if "webp_found" in row else None,
            "verified_at": row.get("embedded_validated_at")
                if row.get("embedded_validation_status") == "verified"
                and not row.get("embedded_classification_cached") else None,
            "conditions": self._artist_album_state_conditions(row),
        }

    @staticmethod
    def _album_filter_flags(artist_evidence, status_group):
        return {
            "has_processing_error": "incomplete_tracks" in artist_evidence,
            "has_missing_album_art": "missing_artist_art" in artist_evidence,
            "has_album_cover": any(item.get("static_cover") for item in status_group),
            "has_album_webp": any(item.get("webp_cover") is True for item in status_group),
            "has_album_without_webp": any(item.get("webp_cover") is False for item in status_group),
        }

    def _connected_artist_list(self, directory, query):
        # Navidrome selects the artists and their credits. Only the artwork
        # evidence for the media filters comes from the local workspace.
        artists, total = directory.listing(self, library_search(query) if query.strip() else None)
        if not artists:
            return artists, total
        keys = set()
        for item in artists:
            keys.update(directory.album_credits.get(item["id"], ()))
            keys.update(directory.appearances.get(item["id"], ()))
        with closing(self._connect_artist_catalog()) as db:
            saved_art = self._saved_artist_art(db)
            rows = db.execute("SELECT * FROM albums WHERE album_key = ANY(?)", (list(keys),)).fetchall()
            rows = self._restore_album_classifications(db, rows)
            rows = self._restore_cover_classifications(db, rows)
            fallback = {r["album_key"] for r in rows if self.is_fallback_album(r)}
            saved_comp = {entry["path"]: entry["status"] for entry in
                          self._saved_comp_classifications(db, sorted(fallback)).values()}
        indexed = {r["album_key"]: self._album_filter_evidence(r) for r in rows
                   if r["album_key"] not in fallback}
        for item in artists:
            key = item["id"]
            appearances = directory.appearances.get(key, {})
            albums = directory.album_credits.get(key, set()) | appearances.keys()
            group = [indexed[k] for k in albums if k in indexed]
            for album in fallback.intersection(appearances):
                paths = (str(directory.music / path) for path in appearances[album])
                group.append({"conditions": self._comp_rollup_conditions("", paths, saved_comp)})
            evidence = self._aggregate_album_evidence(group)
            item.update(self._album_filter_flags(evidence, group),
                        status=self._artist_status_from_evidence(evidence),
                        all_albums_complete="all_albums_complete" in evidence,
                        has_embedding_issues="embedding_issues" in evidence,
                        has_albums_remaining="albums_remaining" in evidence)
            if key in saved_art:
                item["missing_artist_art"] = saved_art[key]
        return artists, total

    def artist_list(
        self, query: str, *, nonblocking_projection: bool = False
    ) -> tuple[list[dict[str, object]], int]:
        """Return the searched rows and unfiltered eligible total from one snapshot."""
        if directory := self.navidrome_directory:
            return self._connected_artist_list(directory, query)
        if self.navidrome_connected:
            raise ArtistProjectionPending("Waiting for the Navidrome artist directory")
        with closing(self._connect_artist_catalog()) as db:
            rows = db.execute(
                "SELECT artists.artist_key, artists.artist_name, artists.musicbrainz_artistid, "
                "artists.primary_path, COUNT(albums.album_key) AS album_count, artists.status "
                "FROM artists LEFT JOIN albums ON albums.artist_key=artists.artist_key "
                "AND (COALESCE(albums.compilation,0)=0 "
                "OR TRIM(COALESCE(albums.musicbrainz_albumid,''))<>'') "
                "GROUP BY artists.artist_key "
                "ORDER BY artists.artist_name COLLATE NOCASE ",
            ).fetchall()
            projected = self._projected_track_artists(
                db, allow_build=not nonblocking_projection
            )
            saved_artist_art = {}
            saved_presentations = {}
            legacy_presentation_scope = None
            if isinstance(self.database, Database):
                saved_presentations = self._saved_artist_presentations(db)
                if saved_presentations:
                    legacy_presentation_scope = self._artist_presentation_scope(db)
                saved_artist_art = self._saved_artist_art(db)
            comp_evidence = {entry["path"]: entry for entry in self._saved_comp_classifications(db).values()}
            comp_by_path = {path: entry["status"] for path, entry in comp_evidence.items()}
            indexed_albums = {}
            try:
                catalog_albums = self._artist_owner_inputs(db)
                indexed_albums = {str(row["album_key"]): row for row in catalog_albums}
                status_rows = self._restore_album_classifications(db, catalog_albums)
                status_rows = self._restore_cover_classifications(db, status_rows)
                eligible_status_rows = [
                    row for row in status_rows if self.artist_album_allowed(row)
                ]
                projected_statuses = True
            except psycopg.OperationalError:
                # Reduced read-only fixtures can predate Album status fields.
                status_rows = []
                eligible_status_rows = []
                projected_statuses = False
        rows = self._artist_owner_candidates(rows, status_rows)
        existing_identities = {
            normalized_artist_identity(row["artist_name"]) for row in rows
        }
        rows = [*rows, *(
            self._virtual_artist_row(value)
            for identity, value in projected.items()
            if identity not in existing_identities
        )]
        statuses_by_artist: dict[str, list] = {}
        album_evidence_by_key: dict[str, dict[str, object]] = {}
        owned_album_keys: dict[str, set[str]] = {}
        for row in eligible_status_rows:
            album_key = str(row["album_key"])
            album_evidence = self._album_filter_evidence(row)
            album_evidence_by_key[album_key] = album_evidence
            statuses_by_artist.setdefault(str(row["artist_key"]), []).append(
                album_evidence
            )
            owned_album_keys.setdefault(str(row["artist_key"]), set()).add(album_key)
        result = []
        membership = {}
        artist_total = 0
        for selection_id, canonical, group in self._artist_selection_groups(rows, projected):
            if synthetic_album_artist(canonical["artist_name"]):
                continue
            appearance = self._artist_group_projection(projected, group)
            display_name = self._artist_display_name(
                group, projected, owned_album_keys
            )
            group_album_keys = {
                str(row["art004_album_key"])
                for row in group if "art004_album_key" in row
            }
            group_owned = {
                str(row["artist_key"]): owned_album_keys.get(str(row["artist_key"]), set()) & group_album_keys
                for row in group
            }
            owned_keys = set().union(*group_owned.values())
            album_keys = owned_keys | set(appearance.get("album_keys", set()))
            qualifying_owner = any(group_owned.values())
            if projected_statuses and not qualifying_owner and not appearance.get("artist_album_keys"):
                continue
            effective_album_count = len(album_keys)
            if not effective_album_count and not projected_statuses:
                effective_album_count = sum(int(row["album_count"] or 0) for row in group)
            if effective_album_count == 0:
                continue
            artist_total += 1
            alias_names = {str(row["artist_name"] or "") for row in group}
            for row in group:
                evidence = projected.get(normalized_artist_identity(row["artist_name"]), {})
                alias_names.update(evidence.get("credit_labels", ()))
            identities = {normalized_artist_identity(name) for name in {*alias_names, display_name}}
            for identity in identities:
                if identity:
                    membership.setdefault(identity, str(selection_id))
            if query and not any(artist_search_matches(query, alias) for alias in alias_names):
                continue
            status_group = [
                status
                for row in group
                for status in statuses_by_artist.get(str(row["artist_key"]), [])
                if status["album_key"] in group_owned[str(row["artist_key"])]
            ]
            if appearance:
                for album_key, status in appearance.get("statuses", {}).items():
                    # Featured and V/A/OST track credits share the indexed
                    # Album's static-cover and embedding evidence, not only
                    # its raw processing label.
                    indexed = album_evidence_by_key.get(album_key)
                    if indexed is not None:
                        status_group.append(indexed)
                    else:
                        status_group.append({
                            "status": status,
                            "conditions": self._artist_album_state_conditions(
                                {"status": status},
                            ),
                        })
                for album_key, status in appearance.get("comp_statuses", {}).items():
                    paths = {
                        path.replace("\\", "/").strip("/")
                        for identity in identities for path in
                        projected.get(identity, {}).get("track_credits", {}).get(album_key, ())
                    }
                    conditions = self._comp_rollup_conditions(status, paths, comp_by_path)
                    verified_status = "purple" if "embedding_issues" in conditions else "green"
                    latest = max((comp_evidence[path]["verified_at"] for path in paths
                                  if comp_by_path.get(path) == verified_status), default="")
                    status_group.append({
                        "status": status, "conditions": conditions,
                        "verified_at": datetime.fromisoformat(latest) if latest else None,
                    })
            artist_evidence = self._aggregate_album_evidence(status_group)
            artist_status = (
                self._artist_status_from_evidence(artist_evidence)
                if projected_statuses else self._aggregate_stored_artist_status(group)
            )
            has_albums_remaining = "albums_remaining" in artist_evidence
            if not projected_statuses:
                has_albums_remaining = any(
                    str(row["status"] or "").casefold() in {"incomplete", "timeout", "error"}
                    for row in group
                )
            # The list projection must remain PostgreSQL-only. Give the
            # browser a stable authenticated URL without resolving the file
            # here; its visibility queue requests only the portraits close to
            # the viewport. Walking every Artist Art directory (and the
            # Navidrome fallback directory) made an otherwise complete Artist
            # list wait tens of seconds on large NAS libraries.
            portrait_url = self.artist_thumbnail_url(selection_id)
            result.append({
                "id": selection_id,
                "name": display_name,
                "identity": normalized_artist_identity(display_name),
                "identity_aliases": sorted(identities),
                "albums": effective_album_count,
                "status": artist_status,
                "portrait": portrait_url,
                "has_albums_remaining": has_albums_remaining,
                "all_albums_complete": (
                    "all_albums_complete" in artist_evidence
                    if projected_statuses else artist_status == "complete"
                ),
                **self._album_filter_flags(artist_evidence, status_group),
                "has_embedding_issues": any(
                    "embedding_issues" in item.get("conditions", ()) for item in status_group
                ) if projected_statuses else any(
                    str(row["status"] or "").casefold() == "partial" for row in group
                ),
                "projection_pending": False,
            })
            if selection_id in saved_artist_art:
                result[-1]["missing_artist_art"] = saved_artist_art[selection_id]
            saved = saved_presentations.get(selection_id)
            if saved and (
                saved["scope"] == legacy_presentation_scope
                or projected_statuses and saved["scope"] == self._artist_membership_presentation_scope(
                    group, owned_keys, appearance.get("track_credits", {}), indexed_albums,
                )
            ):
                presentation = saved["classification"]
                # A browser can submit an older signed observation after newer
                # Album or COMP verification has already committed.
                fresh_verdicts = [
                    item for item in status_group
                    if isinstance(item.get("verified_at"), datetime)
                    and item["verified_at"].timestamp() * 1_000_000_000 > saved["observed_ns"]
                ]
                if any("embedding_issues" in item["conditions"] for item in fresh_verdicts):
                    presentation = {**presentation, "has_embedding_issues": True,
                                    "all_albums_complete": False}
                elif fresh_verdicts and result[-1]["all_albums_complete"]:
                    presentation = {**presentation, **{
                        field: result[-1][field] for field in ARTIST_PRESENTATION_FIELDS if field in result[-1]
                    }}
                result[-1]["last_known_classification"] = presentation
        result.sort(
            key=lambda item: (
                artist_display_sort_key(item["name"]),
                normalized_artist_identity(item["name"]),
                str(item["id"]).casefold(),
            ),
        )
        with self.lock:
            self.eligible_artist_ids = membership
        return result, artist_total

    def artist_thumbnails(self) -> list[dict[str, object]]:
        """Resolve visible Artist Art without delaying the initial list projection.

        Every visible Artist is returned, including Artists without usable Art.
        That negative result lets the browser apply the shared yellow
        ``missing_artist_art`` policy only after the lazy filesystem/provider
        lookup completes, without restoring the former startup-wide NAS walk.
        """
        if self.navidrome_connected:
            directory = self.navidrome_directory
            return [{"id": key, "portrait": self.artist_thumbnail_url(key)}
                    for key in directory.primary] if directory else []
        maintenance_active = self.index_maintenance_active()
        with closing(self._connect_artist_catalog()) as db:
            rows = db.execute(
                "SELECT artists.artist_key, artists.artist_name, artists.musicbrainz_artistid, "
                "artists.primary_path, COUNT(albums.album_key) AS album_count, artists.status "
                "FROM artists LEFT JOIN albums ON albums.artist_key=artists.artist_key "
                "GROUP BY artists.artist_key "
                "ORDER BY artists.artist_name COLLATE NOCASE"
            ).fetchall()
            projected = self._projected_track_artists(db)
            album_inputs = self._artist_owner_inputs(db)
            rows = self._artist_owner_candidates(rows, album_inputs)
            eligible_album_keys = {
                str(row["album_key"]) for row in album_inputs if self.artist_album_allowed(row)
            }
        existing_identities = {
            normalized_artist_identity(row["artist_name"]) for row in rows
        }
        rows = [*rows, *(
            self._virtual_artist_row(value)
            for identity, value in projected.items()
            if identity not in existing_identities
        )]
        remote_artists = {} if maintenance_active else None
        result = []
        for selection_id, canonical, group in self._artist_selection_groups(rows, projected):
            if synthetic_album_artist(canonical["artist_name"]):
                continue
            appearance = self._artist_group_projection(projected, group)
            has_owner_album = any(
                row.get("art004_album_key") in eligible_album_keys for row in group
            )
            visible = has_owner_album or bool(appearance.get("artist_album_keys"))
            if not visible:
                continue
            portrait_path = None
            for row in [canonical, *(item for item in group if item is not canonical)]:
                portrait_path = self.artist_thumbnail_path(row)
                if portrait_path is not None:
                    break
            portrait = self.image(portrait_path) if portrait_path is not None else ""
            if not portrait:
                if remote_artists is None:
                    remote_artists = self._navidrome_artists_by_name()
                if normalized_artist_identity(canonical["artist_name"]) in remote_artists:
                    portrait = self.artist_thumbnail_url(selection_id)
            result.append({
                "id": selection_id,
                "portrait": portrait,
                **({"portrait_source": "Navidrome"} if self._is_navidrome_artwork(portrait_path) else {}),
                "missing_artist_art": not bool(portrait),
            })
        return result

    def artist_thumbnail_path(self, artist, *, local_only=False) -> Path | None:
        artist_id = str(artist["artist_key"])
        portrait_identity = self._artist_portrait_identity(artist)
        raw_id = str(artist["musicbrainz_artistid"] or "").strip()
        name = str(artist["artist_name"])
        name_identity = artist_art_name_key(name)
        legacy_names = (
            "name-" + sha256(name.strip().lower().encode()).hexdigest()[:32],
            "name-" + sha256(name.strip().casefold().encode()).hexdigest()[:32],
        )
        try:
            identity = "mbid-" + str(UUID(raw_id))
        except ValueError:
            identity = name_identity
        managed = ArtistArtTarget(self.artist_art, "artist-" + identity, True)
        # A projected/featured Artist is written to the stable name-scoped
        # shared package because it has no owned Album directory.  Its ordered
        # track credit can still supply a valid MBID, so thumbnail discovery
        # must also inspect that canonical name target before falling back to a
        # cached provider portrait.  Prefer an existing MBID package when both
        # exist so owned Artists keep their stronger identity authority.
        managed_name = ArtistArtTarget(
            self.artist_art, "artist-" + name_identity, True
        )
        primary_path = str(artist["primary_path"] or "").strip()
        direct_artist_path = Path(primary_path) if primary_path else None
        direct_identity = artist_directory_identity(
            direct_artist_path.name if direct_artist_path is not None else ""
        )
        direct_owned = bool(
            direct_artist_path is not None
            and direct_identity not in {
                "soundtrack", "soundtracks", "variousartist", "variousartists",
                "compilation", "compilations", "curatedcompilation",
                "curatedcompilations",
            }
        )
        # Never let a shared synthetic root's unqualified artist.* leak across
        # identities. In the production catalog Bette Midler, A. R. Rahman,
        # and an Electric Light Orchestra projection can all legitimately
        # publish ``[Soundtracks]`` as primary_path; their managed MBID/name
        # packages remain independent.
        targets = [ArtistArtTarget(direct_artist_path, "artist")] if direct_owned else []
        targets.append(managed)
        if managed_name != managed:
            targets.append(managed_name)
        targets.extend(
            ArtistArtTarget(self.artist_art, "artist-" + key, True)
            for key in dict.fromkeys(legacy_names) if key != name_identity
        )
        package = saved_package(targets)
        portrait = package.portrait
        if local_only:
            portrait = portrait or package.banner
            return portrait if portrait is not None and self.allowed_image_path(portrait) else None
        # Re-resolve local Artist Art before consulting the session cache. A
        # Windows write or external artist.* creation must replace an older
        # provider portrait without requiring a WebGUI restart.
        cached_entry = self.portrait_cache.get(artist_id)
        if cached_entry is not None and cached_entry[0] != portrait_identity:
            self.portrait_cache.pop(artist_id, None)
            cached_entry = None
        if portrait is None and cached_entry is not None:
            cached = cached_entry[1]
            portrait = cached if cached.is_file() else None
        if portrait is None:
            portrait = self._navidrome_thumbnail_path(artist)
        if portrait is not None and (
            not portrait.is_file() or not self.allowed_image_path(portrait)
        ):
            portrait = None
        # Cache only a real file.  A missing portrait is not stable: Artist
        # Art may be written by this WebGUI or the Windows application while
        # the server remains open.
        if portrait is not None:
            self.portrait_cache[artist_id] = (portrait_identity, portrait)
        else:
            self.portrait_cache.pop(artist_id, None)
        return portrait

    def _artist_art_targets_for_identity(
        self,
        artist,
        aliases,
        album_rows,
        *,
        allow_managed_without_owned_album: bool = False,
    ) -> list[ArtistArtTarget]:
        """Resolve one ordered Artist Art package for a presentation identity.

        PostgreSQL can retain a name-only owner row beside an MBID-backed row
        for the same visible Artist.  Reads previously used only the selected
        row while writes used the physical owner rows, so a verified write
        could land in ``artist-mbid-*`` while the overview kept reading the
        older name-scoped package.  Direct, dedicated Artist folders still win;
        managed MBID packages then outrank name fallbacks for every alias in
        the presentation group.
        """
        album_rows = list(album_rows)

        def artist_mbids(row) -> tuple[str, ...]:
            values = []
            for field in (
                "musicbrainz_artistid",
                "alias_musicbrainz_artistid",
                "art004_owner_ids",
            ):
                if field in row:
                    values.extend(ordered_artist_mbids(row.get(field)))
            return tuple(dict.fromkeys(values))

        def unambiguous_artist_mbid(row) -> str:
            values = artist_mbids(row)
            return values[0] if len(values) == 1 else ""

        base = artist_targets(
            [
                ArtistAlbum(
                    str(artist["artist_name"]),
                    Path(row["path"]),
                    str(row.get("musicbrainz_albumid") or ""),
                    unambiguous_artist_mbid(row),
                )
                for row in album_rows
                if inside(Path(row["path"]), self.music)
            ],
            str(artist["artist_name"]),
            self.artist_art,
            allow_managed_without_owned_album=allow_managed_without_owned_album,
            include_unidentified_for_read=True,
        )
        if not base:
            return []

        ordered: list[ArtistArtTarget] = []
        seen: set[tuple[str, str]] = set()

        def append(target: ArtistArtTarget) -> None:
            key = (str(target.directory).casefold(), target.stem.casefold())
            if key not in seen:
                seen.add(key)
                ordered.append(target)

        for target in base:
            if not target.managed:
                append(target)

        identity_rows = [artist, *(row for row in aliases if row is not artist)]
        raw_mbids = [
            mbid
            for row in [*identity_rows, *album_rows]
            for mbid in artist_mbids(row)
        ]
        for raw_mbid in raw_mbids:
            try:
                mbid = str(UUID(raw_mbid))
            except ValueError:
                continue
            append(ArtistArtTarget(self.artist_art, "artist-mbid-" + mbid, True))

        names = [str(row.get("artist_name") or "").strip() for row in identity_rows]
        for name in names:
            if not name:
                continue
            append(ArtistArtTarget(self.artist_art, "artist-" + artist_art_name_key(name), True))

        for name in filter(None, names):
            for legacy in (name.lower(), name.casefold()):
                identity = sha256(legacy.encode()).hexdigest()[:32]
                append(ArtistArtTarget(self.artist_art, "artist-name-" + identity, True))

        for target in base:
            append(target)
        return ordered

    def _missing_saved_artist_art(self, targets, saved_art: Path | None) -> bool | None:
        if saved_art is not None:
            return False
        if (self.music.is_dir() and self.artist_art.is_dir()
                and all(target.managed or target.directory.is_dir() for target in targets)):
            return True
        return None

    def artist_thumbnail(self, artist_id: str, *, include_evidence: bool = False):
        """Resolve saved Artist Art without emitting speculative 404 requests."""
        with closing(self._connect_artist_catalog()) as db:
            if self.storage is None:
                album_inputs = None if self.navidrome_directory is not None else self._artist_owner_inputs(db)
                artist, aliases = self._artist_identity_rows(
                    db, artist_id, require_eligible=True, album_inputs=album_inputs,
                )
            else:
                artist, aliases, _, album_inputs = self._overview_identity(db, artist_id)
            primary_keys = {
                str(row["art004_album_key"])
                for row in aliases if "art004_album_key" in row
            }
            if album_inputs is None:
                album_inputs = self._artist_owner_inputs(db, sorted(primary_keys))
            primary_rows = [
                row for row in album_inputs
                if str(row["album_key"]) in primary_keys and self.artist_album_allowed(row)
            ]
        targets = self._artist_art_targets_for_identity(
            artist, aliases, primary_rows,
            allow_managed_without_owned_album=True,
        )
        candidates = [artist, *(row for row in aliases if row is not artist)]
        if self.storage is not None:
            store = OverviewStore(self.storage, str(artist["artist_name"]))
            document = store.read()
            prior = (document or {}).get("card") or {}
            images, art = self._overview_artwork(targets, prior.get("art"), reuse_only=True)
            if art is None:
                package = saved_package(targets)
                portrait = package.portrait or package.banner
            else:
                portrait = next((path for role, path, _ in images if role == "artist"), None)
                if portrait is None:
                    portrait = next((path for role, path, _ in images if role == "banner"), None)
        else:
            package = saved_package(targets)
            portrait = package.portrait or package.banner
        if portrait is None and (include_evidence or self.storage is not None):
            portrait = next((path for row in candidates
                             if (path := self.artist_thumbnail_path(row, local_only=True))), None)
        if portrait is None and self.storage is not None and document is not None:
            local = document["local"]
            portrait = store.artwork(local["portrait"]) or store.artwork(local["banner"])
        # A provider portrait can display in the file list while the Artist
        # still needs a saved Artist or Banner image.
        missing = self._missing_saved_artist_art(targets, portrait) if include_evidence else None
        if missing is not None:
            self._remember_classification(WEB_ARTIST_CLASSIFICATION, artist_id, missing)
        if portrait is None and self.storage is not None and document is not None:
            key = provider_key(str(self._read_thumbnail_credential().get("server_url") or ""))
            portrait = store.artwork(store.provider_for(document, key)["portrait"])
        if portrait is None:
            for candidate in candidates:
                portrait = self.artist_thumbnail_path(candidate)
                if portrait is not None:
                    break
        if portrait is None:
            if self.index_maintenance_active():
                if include_evidence:
                    return None, missing
                raise KeyError("Artist thumbnail hydration is paused while indexing")
            now = time.monotonic()
            with self.lock:
                if now < self.portrait_retry_at.get(str(artist["artist_key"]), 0.0):
                    if include_evidence:
                        return None, missing
                    raise KeyError("Saved Artist Art is unavailable")
            remote = self._navidrome_artist(artist["artist_key"], artist["artist_name"])
            credential_path = self.credentials / "navidrome.json"
            if remote is not None and credential_path.is_file():
                artist_key = str(artist["artist_key"])
                try:
                    credential = json.loads(credential_path.read_text(encoding="utf-8"))
                    portrait = self._cache_navidrome_thumbnail(artist, credential, remote)
                except (OSError, ValueError, KeyError, TypeError, requests.RequestException, json.JSONDecodeError):
                    portrait = None
                with self.lock:
                    if portrait is not None:
                        self.portrait_cache[artist_key] = (
                            self._artist_portrait_identity(artist), portrait
                        )
                        self.portrait_retry_at.pop(artist_key, None)
                        self.portrait_failures.pop(artist_key, None)
                    else:
                        self.portrait_cache.pop(artist_key, None)
                        failures = self.portrait_failures.get(artist_key, 0) + 1
                        self.portrait_failures[artist_key] = failures
                        delay = min(300.0, 5.0 * (2 ** min(failures - 1, 6)))
                        self.portrait_retry_at[artist_key] = time.monotonic() + delay
        if include_evidence:
            return portrait, missing
        if portrait is None:
            raise KeyError("Saved Artist Art is unavailable")
        return portrait

    def index_maintenance_active(self) -> bool:
        try:
            with closing(self.connect()) as db:
                row = db.execute(
                    "SELECT catalog_state FROM catalog_index_state WHERE singleton=TRUE"
                ).fetchone()
            return row is not None and str(row["catalog_state"]) in {
                "initializing",
                "maintenance",
            }
        except Exception:
            return False

    @staticmethod
    def _album_artist_art_applicable(artist_name: str, library_group: str) -> bool:
        # A V/A OST credit can be a real name without a separate Artist
        # package being required for the Album workflow.
        return (
            library_group == "artist"
            and bool(artist_name.strip())
            and not synthetic_album_artist(artist_name)
        )

    def _album_artist_art_evidence(
        self, row, aliases=None, album_rows=None
    ) -> dict[str, object]:
        """Resolve whether one Album has applicable saved Artist Art.

        This intentionally remains outside the initial Album-list query. Artist
        Art lives in bounded Artist folders and managed packages, so resolving
        it during ``albums()`` would put network filesystem I/O back on the
        first paint. Only ordinary Artist releases require an Artist package.
        """
        artist_name = str(row["artist_name"] or "").strip()
        if not self._album_artist_art_applicable(artist_name, self.album_library_group(row)):
            return {"applicable_artist_art": False, "missing_artist_art": False}

        keys = set(row.keys())
        artist = {
            "artist_key": str(row["artist_key"]),
            "artist_name": artist_name,
            "musicbrainz_artistid": (
                str(row["art_list_artist_mbid"] or "")
                if "art_list_artist_mbid" in keys else ""
            ),
            "primary_path": (
                str(row["art_list_artist_primary_path"] or "")
                if "art_list_artist_primary_path" in keys else ""
            ),
        }
        aliases = list(aliases or [artist])
        album_rows = list(album_rows or [dict(row)])
        try:
            candidates = [artist, *(item for item in aliases if item is not artist)]
            targets = []
            seen_targets = set()
            for candidate in candidates:
                for target in self._artist_art_targets_for_identity(
                    candidate,
                    aliases,
                    album_rows,
                    allow_managed_without_owned_album=True,
                ):
                    identity = (str(target.directory).casefold(), target.stem.casefold())
                    if identity not in seen_targets:
                        seen_targets.add(identity)
                        targets.append(target)
            package = saved_package(targets)
            present = package.portrait is not None or package.banner is not None
            if not present:
                present = any(
                    self.artist_thumbnail_path(candidate) is not None
                    for candidate in candidates
                )
        except (OSError, ValueError):
            # A temporarily unavailable shared Artist Art directory must not
            # prevent the Album itself from opening. Keep the conservative
            # Yellow classification until a later bounded hydration succeeds.
            present = False
        return {"applicable_artist_art": True, "missing_artist_art": not present}

    def album_artist_art_status(
        self, album_ids: list[str]
    ) -> list[dict[str, object]]:
        """Hydrate bounded Artist-Art evidence after the Album list paints."""
        requested = list(dict.fromkeys(
            str(album_id).strip() for album_id in album_ids if str(album_id).strip()
        ))[:50]
        if not requested:
            return []
        placeholders = ",".join("?" for _ in requested)
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT albums.*, artists.artist_name, "
                "artists.musicbrainz_artistid AS art_list_artist_mbid, "
                "artists.primary_path AS art_list_artist_primary_path FROM albums "
                "JOIN artists ON artists.artist_key=albums.artist_key "
                f"WHERE albums.album_key IN ({placeholders})",
                tuple(requested),
            ).fetchall()
            directory = self.navidrome_directory
            owners = {str(row["artist_key"]) for row in rows
                      if self._album_artist_art_applicable(str(row["artist_name"] or ""), self.album_library_group(row))}
            if not owners:
                group_by_artist_key, owner_inputs = {}, []
            elif directory is not None and owners <= directory.artists.keys():
                # Use the same Navidrome identity and owned releases as Artist
                # Overview. One album click used to regroup the entire catalog.
                group_by_artist_key = {key: directory.identity(key)[1] for key in owners}
                album_keys = {album for key in owners for album in directory.owned.get(key, ())}
                owner_inputs = self._artist_owner_inputs(db, sorted(album_keys))
            else:
                base_artist_rows = db.execute(
                    "SELECT artist_key,artist_name,musicbrainz_artistid,primary_path "
                    "FROM artists"
                ).fetchall()
                owner_inputs = self._artist_owner_inputs(db)
                artist_rows = self._artist_owner_candidates(
                    base_artist_rows, owner_inputs
                )
                presentation_groups = self._artist_groups(artist_rows)
                group_by_artist_key = {
                    str(candidate["artist_key"]): group
                    for group in presentation_groups
                    for candidate in group
                }
            requested_groups = {}
            for row in rows:
                group = group_by_artist_key.get(str(row["artist_key"]), [])
                group_key = tuple(sorted(str(item["artist_key"]) for item in group))
                if group_key:
                    requested_groups[group_key] = group
            artist_keys = sorted({key for group in requested_groups for key in group})
            owned_rows = [
                dict(item) for item in owner_inputs
                if str(item["artist_key"]) in artist_keys
            ]
        by_id = {str(row["album_key"]): row for row in rows}
        group_key_by_artist = {
            key: group_key
            for group_key in requested_groups
            for key in group_key
        }
        albums_by_group: dict[tuple[str, ...], list[dict[str, object]]] = {}
        for owned in owned_rows:
            group_key = group_key_by_artist.get(str(owned["artist_key"]))
            if group_key is not None:
                albums_by_group.setdefault(group_key, []).append(owned)
        evidence_by_group: dict[tuple[tuple[str, ...], bool], dict[str, object]] = {}
        result = []
        for album_id in requested:
            row = by_id.get(album_id)
            if row is None or self.is_fallback_album(row):
                continue
            group_key = group_key_by_artist.get(str(row["artist_key"]), ())
            applicable = self._album_artist_art_applicable(
                str(row["artist_name"] or ""), self.album_library_group(row)
            )
            evidence = evidence_by_group.get((group_key, applicable))
            if evidence is None:
                evidence = self._album_artist_art_evidence(
                    row,
                    requested_groups.get(group_key),
                    albums_by_group.get(group_key),
                )
                evidence_by_group[(group_key, applicable)] = evidence
            missing = bool(evidence["missing_artist_art"])
            result.append({
                "id": album_id,
                **evidence,
                "list_status_key": self._album_list_status_key(
                    row,
                    missing_artist_art=missing,
                ),
            })
        return result

    def albums(self, query: str, view: str | bool = "va-ost") -> list[dict[str, object]]:
        if isinstance(self.database, Database):
            self.reload_categories()
        requested_view = (
            "fallback" if view is True else "legacy-albums" if view is False else str(view)
        )
        query = query.strip()
        if query and self.navidrome_directory:
            # Filter by exact album keys so a track artist can find their V/A,
            # OST and curated appearances even when another artist owns the album.
            keys = self.navidrome_directory.album_matches(library_search(query))
            if not keys:
                return []
            predicate, params = "albums.album_key = ANY(?)", (list(keys),)
        else:
            predicate = "(albums.album_name LIKE ? ESCAPE '\\' OR artists.artist_name LIKE ? ESCAPE '\\')"
            params = ("%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",) * 2
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT albums.*, artists.artist_name FROM albums "
                "JOIN artists ON artists.artist_key=albums.artist_key "
                f"WHERE {predicate} ORDER BY albums.album_name COLLATE NOCASE ",
                params,
            ).fetchall()
            rows = self._restore_album_classifications(db, rows)
            rows = self._restore_cover_classifications(db, rows)
            fallback_ids = (
                [str(row["album_key"]) for row in rows if self.is_fallback_album(row)]
                if requested_view == "fallback" else []
            )
            comp_by_album: dict[str, list[str]] = {}
            for item in self._saved_comp_classifications(db, fallback_ids).values():
                comp_by_album.setdefault(str(item["album_key"]), []).append(item["status"])
        items = []
        for row in rows:
            group = self.album_library_group(row)
            if requested_view == "fallback" and group not in FALLBACK_LIBRARY_GROUPS:
                continue
            if requested_view == "legacy-albums" and not str(
                row["musicbrainz_albumid"] or ""
            ).strip():
                continue
            if requested_view in {"albums", "va-ost"} and group not in {
                "various-artists", "soundtracks", "misc-undefined"
            }:
                continue
            album_key = str(row["album_key"])
            row_keys = set(row.keys())
            fallback = group in FALLBACK_LIBRARY_GROUPS
            indexed_cover = not fallback and (
                bool(row["cover_found"]) if "cover_found" in row_keys else bool(row["cover_path"])
            )
            static_cover = not fallback and self._static_cover_for_classification(row)
            cover_url = self.album_thumbnail_url(album_key) if indexed_cover or static_cover else None
            cover_path = "" if fallback else str(row["cover_path"] or "")
            artist_art_applicable = self._album_artist_art_applicable(str(row["artist_name"] or ""), group)
            items.append({
                "id": row["album_key"], "name": row["album_name"],
                "artist_id": row["artist_key"], "artist_name": row["artist_name"],
                # Keep the full Albums index database-first.  Resolving every
                # cover on a network-mounted library makes the request appear
                # empty for minutes.  Native lazy-loading fetches only visible
                # thumbnails through the authenticated per-album endpoint.
                "cover": cover_url,
                "comp_thumbnail": self.album_thumbnail_url(album_key) if fallback else None,
                "last_known_comp": {
                    "complete": bool(comp_by_album.get(album_key))
                    and len(comp_by_album[album_key]) == int(row["track_count"] or 0)
                    and all(status == "green" for status in comp_by_album[album_key]),
                    "mismatched": "purple" in comp_by_album.get(album_key, ()),
                } if album_key in comp_by_album else None,
                "tracks": row["track_count"],
                "status": row["status"], "compilation": bool(row["compilation"]),
                "embedded": int(row["embedded_tracks"] or 0)
                    if "embedded_tracks" in row_keys else 0,
                "embedded_validation": str(row["embedded_validation_status"] or "unknown")
                    if "embedded_validation_status" in row_keys else "unknown",
                "embedded_classification_cached": "embedded_classification_cached" in row_keys,
                "cover_found": indexed_cover,
                "cover_path": cover_path,
                "static_cover_found": static_cover,
                "webp_found": bool(row["webp_found"])
                    if not fallback and "webp_found" in row_keys else False,
                # Artist Art is deliberately hydrated after first paint. An
                # unknown transient is not missing-art evidence: retain the
                # indexed Album classification until the bounded resolver
                # establishes current Artist Art state.
                "applicable_artist_art": artist_art_applicable,
                "missing_artist_art": False,
                "artist_art_pending": artist_art_applicable,
                "indexed_list_status_key": self._album_list_status_key(
                    row
                ),
                "missing_artist_art_list_status_key": self._album_list_status_key(
                    row,
                    missing_artist_art=artist_art_applicable,
                ),
                "list_status_key": self._album_list_status_key(
                    row
                ),
                "album_mbid": row["musicbrainz_albumid"] or "",
                "library_group": group,
                "manual_category": self.categories.get(album_key, ""),
                "library_category": {
                    "various-artists": "Various Artists",
                    "soundtracks": "Soundtracks",
                    "misc-curated": "Miscellaneous Curated",
                    "misc-undefined": "Miscellaneous Undefined",
                    "fallback": "Curated Compilations",
                }.get(group, "Artist"),
                "fallback": group in FALLBACK_LIBRARY_GROUPS,
            })
        return items

    def album_thumbnail(self, album_id: str) -> Path:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT album_key,path,cover_path,musicbrainz_albumid FROM albums WHERE album_key=?",
                (album_id,),
            ).fetchone()
        if row is None:
            raise AlbumThumbnailMissing("Album is no longer indexed")
        static_only = self.is_fallback_album(row)
        cover = self.album_cover_path(row, static_only=static_only)
        if cover is None:
            folder = Path(row["path"])
            if not inside(folder, self.music) or not folder.is_dir():
                raise AlbumThumbnailMissing("Album folder unavailable")
            if static_only and Path(row["cover_path"] or "").suffix.casefold() == ".webp":
                raise AlbumThumbnailMissing("COMP album has no readable static cover alongside WebP")
            if row["cover_path"]:
                raise AlbumThumbnailMissing("Indexed cover missing or unreadable")
            raise AlbumThumbnailMissing("No saved album cover")
        return cover

    def _overview_identity(self, db, artist_id, *, require_eligible=True):
        """Reuse structure only within the catalog's published generation."""
        if directory := self.navidrome_directory:
            artist, aliases = directory.identity(artist_id)
            return artist, aliases, directory.fingerprint, None
        generation = self._artist_projection_generation(db)
        token = self._artist_projection_token(generation, db)
        cacheable = bool(generation and not generation.startswith("unversioned/") and require_eligible)
        key = (artist_id, token)
        with self.lock:
            cached = self.overview_identities.get(key)
            if cached is not None:
                self.overview_identities.move_to_end(key)
                return (*cached, token, None)
        album_inputs = self._artist_owner_inputs(db)
        artist, aliases = self._artist_identity_rows(
            db, artist_id, require_eligible=require_eligible, album_inputs=album_inputs,
        )
        if cacheable:
            with self.lock:
                self.overview_identities[key] = (artist, aliases)
                self.overview_identities.move_to_end(key)
                if len(self.overview_identities) > 64:
                    self.overview_identities.popitem(last=False)
        return artist, aliases, token if cacheable else None, album_inputs

    def _overview_artwork(self, targets, prior, *, refresh=False, reuse_only=False):
        """Use file identity and the ordered target folders to validate local art."""
        if reuse_only and not prior:
            return [], None

        def stamps():
            result = []
            for target in targets:
                stamp = file_stamp(target.directory, directory=True)
                if stamp is None:
                    if not target.managed or target.directory.exists():
                        return None
                    continue
                reference = portable_reference(target.directory, self.music, self.storage)
                if not reference:
                    return None
                result.append(dict(directory=reference, stem=target.stem, stamp=stamp))
            return result

        before = stamps()
        images = []
        if not refresh and before is not None and prior and before == prior["targets"]:
            for image in prior["images"]:
                path = resolve_reference(image["reference"], self.music, self.storage, artwork=True)
                directory, _, _ = image["reference"].rpartition("/")
                if path is None or file_stamp(path) != image["stamp"] or not any(
                    portable_reference(target.directory, self.music, self.storage) == directory
                    and (path.stem.casefold() == selected.stem.casefold()
                         or path.stem.casefold().startswith(selected.stem.casefold() + "-(")
                         and path.stem.endswith(")"))
                    for target in targets
                    for selected in (target.for_banner() if image["role"] == "banner" else target,)
                ):
                    break
                images.append((image["role"], path, {
                    "name": path.name, "width": image["width"], "height": image["height"],
                    "bytes": image["stamp"][1], "format": image["format"], "frames": image["frames"],
                    "animated": image["format"] == "WEBP" and image["frames"] > 1,
                }))
            else:
                return images, prior

        if reuse_only:
            return [], None

        captured = []
        images.clear()
        complete = before is not None
        for label, path in local_candidates(targets):
            if not inside(path, self.music) and not inside(path, self.artist_art):
                complete = False
                continue
            stamp = file_stamp(path)
            reference = portable_reference(path, self.music, self.storage)
            try:
                metadata = image_metadata(path)
            except (OSError, ValueError, Image.DecompressionBombError):
                complete = False
                continue
            role = label.lower()
            images.append((role, path, metadata))
            if not reference or not stamp or file_stamp(path) != stamp:
                complete = False
                continue
            captured.append({
                "role": role, "reference": reference, "stamp": stamp,
                **{key: metadata[key] for key in ("width", "height", "frames", "format")},
            })
        return images, {"targets": before, "images": captured} if complete and stamps() == before else None

    def _overview_album_cover(self, row, category, prior):
        folder = Path(row["path"])
        raw = str(row["cover_path"] or "")
        indexed = portable_reference(Path(raw), self.music, self.storage) if raw else ""
        stem = (self.cover_stem or "cover").strip().casefold()
        stamp = file_stamp(folder, directory=True)
        reference = None
        cover = None
        if category not in FALLBACK_LIBRARY_GROUPS:
            reused = False
            if stamp is not None and prior and prior["directory_stamp"] == stamp and (
                prior["cover_stem"], prior["category"], prior["indexed_cover"]
            ) == (stem, category, indexed):
                reference = prior["cover"]
                if reference:
                    cover = resolve_reference(reference["reference"], self.music, self.storage, artwork=True)
                    reused = (cover is not None and cover.parent == folder and file_stamp(cover) == reference["stamp"]
                              and (reference["reference"] == indexed or cover.stem.casefold() in (stem, "cover")))
                else:
                    reused = not indexed
            if not reused:
                cover = self.album_cover_path(row)
                relative = portable_reference(cover, self.music, self.storage) if cover else ""
                evidence = file_stamp(cover) if relative else None
                reference = {"reference": relative, "stamp": evidence} if evidence else None
                if file_stamp(folder, directory=True) != stamp or cover and not reference:
                    stamp = None
        else:
            stamp = None
        return cover, {"cover": reference, "directory_stamp": stamp, "indexed_cover": indexed, "cover_stem": stem}

    def artist(self, artist_id: str, *, require_eligible: bool = False,
               materialize=False, refresh_card=False, observe_classification=False) -> dict[str, object]:
        if isinstance(self.database, Database):
            self.reload_categories()
        observe_classification = self.navidrome_directory is None and (materialize or observe_classification) and isinstance(self.database, Database)
        materialize = materialize and self.storage is not None
        seen = time.time_ns()
        observation = {}
        with closing(self._connect_artist_catalog()) as db:
            if materialize:
                artist, aliases, token, album_inputs = self._overview_identity(db, artist_id, require_eligible=require_eligible)
            else:
                album_inputs = None if self.navidrome_directory is not None else self._artist_owner_inputs(db)
                artist, aliases = self._artist_identity_rows(
                    db, artist_id, require_eligible=require_eligible, album_inputs=album_inputs,
                )
            primary_keys = {
                str(row["art004_album_key"]) for row in aliases if "art004_album_key" in row
            }
            indexed = self._indexed_artist_appearances(db, artist, aliases)
            appearance = self._artist_appearance_context(
                artist, aliases, db, token=token if materialize else None, indexed=indexed,
            )
            appearance_keys = set(appearance.get("album_keys", set()))
            if album_inputs is None:
                album_inputs = self._artist_owner_inputs(db, sorted(primary_keys | appearance_keys))
            if observe_classification:
                if appearance_keys <= indexed["album_keys"]:
                    indexed_albums = {str(row["album_key"]): row for row in album_inputs}
                    owned = {
                        key for key in primary_keys
                        if key in indexed_albums and self.artist_album_allowed(indexed_albums[key])
                    }
                    scope = self._artist_membership_presentation_scope(
                        aliases, owned, indexed["song_paths"], indexed_albums,
                    )
                else:
                    # Provider-only appearances are outside the local Artist list projection.
                    scope = self._artist_presentation_scope(db, token if materialize else None)
                observation = {
                    "scope": scope, "seen": str(seen),
                    "signature": self._artist_presentation_signature(artist["selection_id"], scope, str(seen)),
                }
            album_inputs = self._restore_album_classifications(db, album_inputs)
            album_inputs = self._restore_cover_classifications(db, album_inputs)
            primary_rows = [
                {**row, "album_artist": row["artist_name"]}
                for row in album_inputs
                if str(row["album_key"]) in primary_keys and self.artist_album_allowed(row)
            ]
            appearance_rows = [
                {**row, "album_artist": row["artist_name"]}
                for row in album_inputs if str(row["album_key"]) in appearance_keys
            ]
            primary_album_keys = {str(row["album_key"]) for row in primary_rows}
            indexed_tracks = indexed["song_paths"]
            if self.navidrome_directory is not None:
                # Navidrome credits are relative. The workspace saves absolute
                # paths, including for tracks on multi-artist releases.
                indexed_tracks = {key: [str(self.music / path) for path in paths]
                                  for key, paths in indexed_tracks.items()}
            credited_tracks = {key: {path.replace("\\", "/").strip("/") for path in paths}
                               for key, paths in indexed_tracks.items()}
            track_album_keys = sorted(primary_album_keys | set(credited_tracks))
            top_track_cache_key = (artist_id, token, tuple(track_album_keys)) if materialize and token else None
            with self.lock:
                cached_tracks = self.overview_tracks.get(top_track_cache_key)
            top_track_rows = []
            if track_album_keys and cached_tracks is None:
                if self.navidrome_directory is not None:
                    paths = [p for k, values in indexed_tracks.items() if k not in primary_album_keys for p in values]
                    top_track_rows = db.execute(
                        "SELECT album_key,title,path FROM tracks WHERE album_key = ANY(?) OR path = ANY(?) "
                        "ORDER BY title COLLATE NOCASE", (list(primary_album_keys), paths),
                    ).fetchall()
                else:
                    top_track_rows = db.execute(
                        "SELECT album_key,title,path FROM tracks WHERE album_key IN ("
                        + ",".join("?" for _ in track_album_keys)
                        + ") ORDER BY title COLLATE NOCASE",
                        tuple(track_album_keys),
                    ).fetchall()
            top_tracks = []
            for item in top_track_rows:
                key = str(item["album_key"])
                path = str(item["path"] or "").replace("\\", "/").strip("/")
                associated = key in primary_album_keys or path in credited_tracks.get(key, ())
                if associated and str(item["title"]) not in top_tracks:
                    top_tracks.append(str(item["title"]))
                if len(top_tracks) == 10:
                    break
            if cached_tracks is not None:
                top_tracks = list(cached_tracks)
            elif top_track_cache_key is not None:
                with self.lock:
                    self.overview_tracks[top_track_cache_key] = tuple(top_tracks)
                    self.overview_tracks.move_to_end(top_track_cache_key)
                    if len(self.overview_tracks) > 64:
                        self.overview_tracks.popitem(last=False)
            comp_statuses = indexed["comp_statuses"]
            if directory := self.navidrome_directory:
                comp_statuses = {k: "" for k in indexed_tracks if self.is_fallback_album(directory.album_row(k))}
            comp_by_path = {
                entry["path"]: entry["status"]
                for entry in self._saved_comp_classifications(db, list(comp_statuses)).values()
            }
        featured_keys = set(appearance.get("featured_album_keys", set()))
        primary_keys = {str(row["album_key"]) for row in primary_rows}
        rows = [*primary_rows, *(row for row in appearance_rows if str(row["album_key"]) not in primary_keys)]
        rows.sort(
            key=lambda row: (
                str(row["album_name"] or "").casefold(),
                str(row["album_key"] or "").casefold(),
            )
        )
        targets = self._artist_art_targets_for_identity(
            artist, aliases, primary_rows,
            allow_managed_without_owned_album=bool(appearance_rows),
        )
        store = OverviewStore(self.storage, str(artist["artist_name"])) if materialize else None
        document = store.read() if store else None
        prior_card = (document or {}).get("card") or {}
        candidate_meta = {}
        if materialize:
            artist_images, card_art = self._overview_artwork(targets, prior_card.get("art"), refresh=refresh_card)
            portrait = next((path for role, path, _ in artist_images if role == "artist"), None)
            banner = next((path for role, path, _ in artist_images if role == "banner"), None)
            candidate_meta = {path: meta for _, path, meta in artist_images}
            choices = ((role, path) for role, path, _ in artist_images)
        else:
            package = saved_package(targets)
            portrait, banner = package.portrait, package.banner
            choices = local_candidates(targets)
        if document is not None:
            local = document["local"]
            portrait = portrait or store.artwork(local["portrait"])
            banner = banner or store.artwork(local["banner"])
        if materialize:
            portrait = portrait or banner
        saved_art = portrait or banner
        if saved_art is None:
            saved_art = next((
                path for row in [artist, *(item for item in aliases if item is not artist)]
                if (path := self.artist_thumbnail_path(row, local_only=True))
            ), None)
        missing_artist_art = self._missing_saved_artist_art(targets, saved_art)
        if missing_artist_art is not None:
            self._remember_classification(WEB_ARTIST_CLASSIFICATION, artist["selection_id"], missing_artist_art)
        if portrait is None:
            for candidate in [artist, *(row for row in aliases if row is not artist)]:
                portrait = self.artist_thumbnail_path(candidate)
                if portrait is not None:
                    break
        candidates = []
        candidate_handles = {}
        for label, path in choices:
            if inside(path, self.music) or inside(path, self.artist_art):
                handle = self.image(path)
                candidate_handles[path] = handle
                candidates.append({"source": "Local", "kind": label.lower(), "acceptable": True,
                                   "image": handle, **(candidate_meta.get(path) or image_metadata(path))})
        albums = []
        card_albums = {}
        cover_evidence = []
        for position, row in enumerate(rows):
            folder = Path(row["path"])
            if not inside(folder, self.music):
                continue
            library_group = self.album_library_group(row, artist_catalog=True)
            fallback = library_group in FALLBACK_LIBRARY_GROUPS
            title, year = str(row["album_name"]), str(row["release_year"] or "")
            mbid = str(row["musicbrainz_albumid"] or "")
            if materialize:
                folder_ref = portable_reference(folder, self.music, self.storage)
                prior = prior_card.get("albums", {}).get(folder_ref)
                cover, art = self._overview_album_cover(row, library_group, None if refresh_card else prior)
                compatible = bool(mbid and prior and prior["mbid"] == mbid)
                if compatible and not year:
                    year = prior["year"]
                if folder_ref:
                    card_albums[folder_ref] = {
                        **art, "title": title, "year": year, "mbid": mbid, "category": library_group,
                        "display_title": title if len(title) <= 12 else title[:10].rstrip() + "..",
                        "featured": str(row["album_key"]) in featured_keys,
                        "rating": prior.get("rating") if compatible else None,
                    }
            else:
                cover = None if fallback else self.album_cover_path(row)
            album_id = str(row["album_key"])
            cover_confirmed = not fallback and (
                cover is not None or (art["directory_stamp"] is not None if materialize else folder.is_dir())
            )
            known_static = not fallback and self._static_cover_for_classification(row)
            static_cover = (cover is not None and cover.suffix.casefold() != ".webp"
                            if cover_confirmed else known_static)
            if cover_confirmed:
                rows[position] = {**row, "static_cover_classification": static_cover}
                if isinstance(self.database, Database) and static_cover != known_static:
                    cover_evidence.append((album_id, {
                        "basis": self._cover_classification_basis(row), "present": static_cover,
                    }, album_id))
            # Navidrome imports can lack the WebP flag even after a still is
            # saved. Check just the canonical sibling on this Artist overview.
            animated = (cover is not None or bool(row["webp_found"])) and animated_canonical_cover(folder)
            albums.append({
                "id": row["album_key"], "name": title,
                "tracks": row["track_count"], "status": row["status"],
                "compilation": bool(row["compilation"]),
                "featured": str(row["album_key"]) in featured_keys,
                "album_artist": row["album_artist"] or "",
                "various_artists": normalized_artist_identity(row["album_artist"] or "")
                    == "variousartists",
                "embedded": int(row["embedded_tracks"] or 0) if "embedded_tracks" in row.keys() else 0,
                "embedded_validation": str(row["embedded_validation_status"] or "unknown")
                    if "embedded_validation_status" in row else "unknown",
                "embedded_classification_cached": "embedded_classification_cached" in row,
                "album_mbid": row["musicbrainz_albumid"] or "",
                "library_group": library_group,
                "manual_category": row.get(
                    "art004_manual_category", self.categories.get(str(row["album_key"]), "")
                ) or "",
                "fallback": library_group in FALLBACK_LIBRARY_GROUPS,
                "year": year,
                "soundtrack": (
                    any(part.casefold() in {"[soundtracks]", "soundtracks"} for part in folder.parts)
                    or "soundtrack" in row["album_name"].casefold()
                    or "original motion picture" in row["album_name"].casefold()
                    or "music from the motion picture" in row["album_name"].casefold()
                    or row["album_name"].casefold().endswith(" ost")
                ),
                "webp_found": not fallback and (bool(row["webp_found"]) or animated),
                "animated_webp": animated,
                "animated_cover": self.image(folder / "cover.webp") if animated and not fallback else None,
                "cover_found": cover is not None,
                # A readable cover.webp remains previewable but cannot satisfy
                # ordinary static cover.* completeness.
                "static_cover_found": static_cover,
                "cover": self.image(cover),
                "comp_thumbnail": self.album_thumbnail_url(str(row["album_key"])) if fallback else None,
            })
        self._remember_classifications(WEB_COVER_CLASSIFICATION, cover_evidence)
        albums.sort(
            key=lambda album: (
                str(album["name"] or "").casefold(),
                str(album["id"] or "").casefold(),
            )
        )
        if store:
            card = dict(version=1, mbid=str(artist["musicbrainz_artistid"] or ""),
                        roles=list(appearance.get("roles", [])), genres=list(appearance.get("genres", [])),
                        indexed_tracks=top_tracks, albums=card_albums, art=card_art or prior_card.get("art"))
            if card != prior_card:
                store.save_card((document or {}).get("card_revision", 0), card, seen=seen)
        status_group = [
            {
                "status": self._effective_album_status(
                    row
                ),
                "conditions": self._artist_album_state_conditions(
                    row
                ),
            }
            for row in rows
            if not self.is_fallback_album(row)
        ]
        status_group.extend(
            {
                "status": status,
                "conditions": self._comp_rollup_conditions(
                    status, indexed_tracks.get(album_key, ()), comp_by_path,
                ),
            }
            for album_key, status in comp_statuses.items()
        )
        artist_evidence = self._aggregate_album_evidence(status_group)
        return {
            "id": artist["selection_id"], "name": artist["artist_name"],
            **({"classification_observation": observation} if observation else {}),
            "mbid": artist["musicbrainz_artistid"] or "",
            "navidrome_connected": self.navidrome_directory is not None,
            "status": self._artist_status_from_evidence(artist_evidence), "albums": albums,
            "has_processing_error": "incomplete_tracks" in artist_evidence,
            "missing_artist_art": missing_artist_art,
            "all_albums_complete": "all_albums_complete" in artist_evidence,
            "has_missing_album_art": "missing_artist_art" in artist_evidence,
            "has_album_cover": any(album["static_cover_found"] for album in albums),
            "has_album_webp": any(album["webp_found"] for album in albums if not album["fallback"]),
            "has_album_without_webp": any(not album["webp_found"] for album in albums if not album["fallback"]),
            "has_albums_remaining": "albums_remaining" in artist_evidence,
            "has_embedding_issues": "embedding_issues" in artist_evidence,
            "top_tracks": top_tracks,
            "genres": list(appearance.get("genres", [])),
            "roles": list(appearance.get("roles", [])),
            **{role + "_source": "Navidrome" for role, path in (("portrait", portrait), ("banner", banner))
               if self._is_navidrome_artwork(path)},
            "portrait": candidate_handles[portrait] if portrait in candidate_handles else self.image(portrait),
            "banner": candidate_handles[banner] if banner in candidate_handles else self.image(banner),
            "portrait_meta": (candidate_meta.get(portrait) or image_metadata(portrait)) if portrait and portrait.is_file() else None,
            "banner_meta": (candidate_meta.get(banner) or image_metadata(banner)) if banner and banner.is_file() else None,
            "local_candidates": candidates,
        }

    @staticmethod
    def album_release_id(row, files) -> str:
        """Verify a blank indexed release from this Album's current local tags."""
        indexed = str(row["musicbrainz_albumid"] or "").strip()
        if indexed:
            return valid_mbid(indexed) or ""
        expected = int(row["track_count"] or 0)
        if not 0 < expected == len(files):
            return ""
        folder = Path(row["path"])
        title = str(row["album_name"]).strip().casefold()
        title_key = normalized_album_identity(title)
        owner = normalized_artist_identity(row["artist_name"])
        if not owner:
            return ""
        primary_owner = None
        releases = set()
        for path in files:
            if path.parent != folder or path.is_symlink() or path.suffix.casefold() not in AUDIO_EXTENSIONS:
                return ""
            try:
                before = path.stat()
                fields = read_album_tags(path, include_album_artist_credits=True)
                after = path.stat()
            except (OSError, ValueError):
                return ""
            release = valid_mbid(fields["album_mbid"])
            tagged_title = fields["album"].strip().casefold()
            # A catalog title derived from a folder can omit punctuation
            # retained in the track tags, such as a colon in a subtitle.
            title_matches = tagged_title == title or (
                title_key and normalized_album_identity(tagged_title) == title_key
            )
            # The catalog can retain a combined display credit. Accept it
            # only when the current file's ordered native credits establish it.
            credits = fields["album_artist_credits"] or fields["album_artist"]
            tagged_owner = normalized_artist_identity(first_artist_value(credits))
            credit_owner = normalized_artist_identity(credits)
            if (
                not release or not title_matches or not tagged_owner
                or owner not in {tagged_owner, credit_owner}
                or (primary_owner is not None and tagged_owner != primary_owner)
                or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
            ):
                return ""
            primary_owner = tagged_owner
            releases.add(release.casefold())
            if len(releases) > 1:
                return ""
        return releases.pop()

    def album(self, album_id: str, *, part: str = "full") -> dict[str, object]:
        """Paint local files first. Save Album still requires a fresh embedded-art readback."""
        if isinstance(self.database, Database):
            self.reload_categories()
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT albums.*, artists.artist_name FROM albums "
                "JOIN artists ON artists.artist_key=albums.artist_key "
                "WHERE albums.album_key=?", (album_id,),
            ).fetchone()
            if row is not None:
                row = self._restore_album_classifications(db, [row])[0]
            track_rows = db.execute(
                "SELECT track_key,title,path FROM tracks WHERE album_key=? ORDER BY path COLLATE NOCASE", (album_id,),
            ).fetchall()
            if directory := self.navidrome_directory:
                track_rows = [item for item in track_rows if directory.contains_track(
                    album_id, item["track_key"], item["path"]
                )]
            track_titles = [item["title"] for item in track_rows[:12]]
        if row is None:
            raise KeyError("Album not found")
        library_group = self.album_library_group(row)
        fallback = library_group in FALLBACK_LIBRARY_GROUPS
        folder = Path(row["path"])
        if not inside(folder, self.music):
            raise KeyError("Album is outside the configured library")
        cover = None if fallback else self.album_cover_path(row)
        static_cover = (
            cover if cover is not None and cover.suffix.casefold() != ".webp" else None
        )
        # COMP validates its tracks individually. Indexed releases need no
        # per-file access at all until the separate readback request.
        deferred = part == "preview" and not fallback and bool(track_rows)
        embedded_paths = [] if fallback or (deferred and row["musicbrainz_albumid"]) else [
            Path(item["path"])
            for item in track_rows
            if inside(Path(item["path"]), folder)
        ]
        embedded_meta = None if deferred else embedded_album_artwork_summary(
            embedded_paths, self.comp_thumbnail_side, album_id=album_id,
            cover=static_cover if not fallback and len(embedded_paths) == row["track_count"] else None,
        )
        if part == "embedded":
            return {"id": album_id, "cover": self.image(cover), "embedded_meta": embedded_meta}
        candidates = []
        entries = [] if fallback else sorted(folder.iterdir(), key=lambda path: path.name.casefold())
        for file in entries:
            if file.suffix.casefold() in IMAGE_EXTENSIONS and file.is_file() and not file.is_symlink():
                try:
                    candidates.append({"source": "Album folder", "kind": "cover",
                                       "image": self.image(file), **image_metadata(file)})
                except (OSError, ValueError):
                    pass
        # Use the same signed handle and decoded frame evidence as the
        # local candidate. A numbered backup is never the default preview.
        animation = next((item["image"] for item in candidates
                          if item["name"].casefold() == "cover.webp" and item["animated"]), None)
        hydrated_status = [] if fallback else self.album_artist_art_status([album_id])
        artist_art = hydrated_status[0] if hydrated_status else {
            "applicable_artist_art": False,
            "missing_artist_art": False,
        }
        current_evidence = {
            **dict(row),
            "cover_path": str(static_cover or ""),
            "cover_found": static_cover is not None,
        }
        artist_art["list_status_key"] = self._album_list_status_key(
            current_evidence,
            missing_artist_art=bool(artist_art["missing_artist_art"]),
        )
        artist_art["artist_art_pending"] = False
        return {
            "id": album_id, "name": row["album_name"], "status": row["status"],
            "artist_id": row["artist_key"], "artist_name": row["artist_name"],
            "tracks": row["track_count"], "compilation": bool(row["compilation"]),
            "album_mbid": (row["musicbrainz_albumid"] or ""
                           or (self.album_release_id(row, embedded_paths) if not fallback else "")),
            "year": row["release_year"] or "",
            "library_group": library_group,
            "manual_category": self.categories.get(album_id, ""),
            "fallback": library_group in FALLBACK_LIBRARY_GROUPS,
            "embedded": int(row["embedded_tracks"] or 0) if "embedded_tracks" in row.keys() else 0,
            "embedded_validation": str(row["embedded_validation_status"] or "unknown")
                if "embedded_validation_status" in row else "unknown",
            "embedded_classification_cached": "embedded_classification_cached" in row.keys(),
            "cover_found": cover is not None,
            "cover_file_present": cover is not None or self.has_cover_file(entries),
            "static_cover_found": cover is not None and cover.suffix.casefold() != ".webp",
            "webp_found": not fallback and bool(row["webp_found"] or animation),
            "animated_webp": bool(animation) or (fallback and bool(row["webp_found"]) and animated_canonical_cover(folder)),
            "animated_cover": animation,
            **artist_art,
            "cover": self.image(cover),
            "comp_thumbnail": self.album_thumbnail_url(album_id) if fallback else None,
            # V/A OST Album Overview backgrounds are intentionally static.
            # Keep cover.webp available to the animation workflow without
            # presenting it as this Album's requested cover.* background.
            "static_cover": self.image(static_cover),
            "cover_meta": image_metadata(cover) if cover else None,
            "embedded_meta": embedded_meta,
            "candidates": candidates, "track_titles": track_titles,
        }

    def fallback_tracks(self, album_id: str) -> list[dict[str, object]]:
        return self._fallback_rows(album_id)

    def _fallback_rows(self, album_id: str, *, track_key: str | None = None) -> list[dict[str, object]]:
        """Apply the same report eligibility checks to the list or to one selected row."""
        with closing(self.connect()) as db:
            album = db.execute(
                "SELECT albums.album_key,albums.path,albums.compilation,albums.musicbrainz_albumid,"
                "artists.artist_name FROM albums JOIN artists ON "
                "artists.artist_key=albums.artist_key WHERE albums.album_key=?",
                (album_id,),
            ).fetchone()
            if album is None:
                raise KeyError("Album not found")
            if not self.is_fallback_album(album):
                raise ValueError("This Album is not in a Fallback compilation category")
            folder = Path(album["path"])
            if not inside(folder, self.music):
                raise ValueError("Fallback Album is outside the configured music library")
            has_ledger = db.execute("SELECT 1 FROM (SELECT table_name AS name, 'table' AS type FROM information_schema.tables WHERE table_schema=current_schema()) AS local_tables WHERE type='table' AND name='compilation_track_artwork'").fetchone() is not None
            query = "SELECT track_key, path, title, artist_name FROM tracks WHERE album_key=?"
            if track_key is None:
                rows = db.execute(query + " ORDER BY path COLLATE NOCASE", (album_id,)).fetchall()
            else:
                rows = db.execute(query + " AND track_key=?", (album_id, track_key)).fetchall()
                # Only a genuinely unindexed standalone folder has path keys.
                # A missing key must never fall through to another file in an indexed album.
                if not rows and (self.navidrome_connected or db.execute(
                    "SELECT 1 FROM tracks WHERE album_key=? LIMIT 1", (album_id,)
                ).fetchone()):
                    return []
            completed = set()
            if has_ledger:
                ledger = "SELECT track_path FROM compilation_track_artwork WHERE outcome IN ('embedded-replaced','embedded-existing')"
                records = db.execute(ledger) if track_key is None else db.execute(
                    ledger + " AND track_path=?", (rows[0]["path"] if rows else track_key,)
                )
                completed = {str(row[0]).casefold() for row in records}
            saved = self._saved_comp_classifications(db, [album_id], track_key=track_key)
        directory = self.navidrome_directory
        tracks = [
            {
                "key": row["track_key"], "path": row["path"],
                "title": row["title"], "artist": row["artist_name"],
                "file": Path(row["path"]).name,
                "completed": str(row["path"]).casefold() in completed,
                "status": (
                    "checking"
                    if str(row["path"]).casefold() in completed
                    else "blue"
                ),
                "thumbnail": None,
                **self._saved_comp_track_presentation(
                    saved.get(row["track_key"]) if str(row["path"]).casefold() in completed else None,
                    self.fallback_thumbnail_url(album_id, row["track_key"]),
                ),
            }
            for row in rows
            if (not directory or directory.contains_track(album_id, row["track_key"], row["path"]))
            and inside(Path(row["path"]), folder)
        ]
        if not tracks and not self.navidrome_connected and (track_key is None or not rows):
            if track_key is None:
                paths = sorted(folder.iterdir(), key=lambda item: item.name.casefold())
            else:
                candidate = folder / Path(track_key).name
                paths = [candidate] if str(candidate) == track_key and inside(candidate, folder) else []
            tracks = [
                {
                    "key": str(path), "path": str(path), "title": path.stem,
                    "artist": "", "file": path.name,
                    "completed": str(path).casefold() in completed,
                    "status": (
                        "checking" if str(path).casefold() in completed else "blue"
                    ),
                    "thumbnail": None,
                }
                for path in paths
                if path.is_file()
                and not path.is_symlink()
                and path.suffix.casefold() in AUDIO_EXTENSIONS
            ]
        return tracks

    def fallback_track_preview(self, album_id: str, track_key: str) -> dict[str, object]:
        rows = self._fallback_rows(album_id, track_key=track_key)
        if not rows:
            raise KeyError("COMP track not found")
        track = rows[0]
        folder = self.storage.path("comp_report") if self.storage else None
        artwork = embedded_track_image(Path(track["path"]), cache=folder)
        metadata: dict[str, object] = {"image": None, "width": 0, "height": 0, "bytes": 0}
        if artwork:
            with Image.open(BytesIO(artwork)) as opened:
                metadata = {"image": self.image(artwork), "width": opened.width,
                            "height": opened.height, "bytes": len(artwork)}
        return {**track, **metadata}

    def fallback_thumbnail(self, album_id: str, track_key: str) -> bytes:
        """Read one recorded embedded thumbnail for a lazy fallback album card."""
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT albums.album_key,albums.path AS album_path,albums.path,albums.compilation,"
                "albums.musicbrainz_albumid,artists.artist_name,tracks.path AS track_path "
                "FROM albums JOIN tracks ON tracks.album_key=albums.album_key "
                "JOIN artists ON artists.artist_key=albums.artist_key "
                "WHERE albums.album_key=? AND tracks.track_key=?",
                (album_id, track_key),
            ).fetchone()
            if row is None or not self.is_fallback_album(row):
                raise KeyError("Recorded COMP thumbnail not found")
            recorded = db.execute(
                "SELECT 1 FROM compilation_track_artwork WHERE track_path=? "
                "AND outcome IN ('embedded-replaced','embedded-existing')",
                (str(row["track_path"]),),
            ).fetchone()
        folder, path = Path(row["album_path"]), Path(row["track_path"])
        if not recorded or not inside(folder, self.music) or not inside(path, folder):
            raise KeyError("Recorded COMP thumbnail not found")
        artwork = embedded_track_artwork_bytes(path)
        thumbnail = comp_preview_jpeg(artwork) if artwork else None
        if not thumbnail:
            raise KeyError("Recorded COMP thumbnail is unavailable")
        return thumbnail

    def artist_comp_albums(self, artist_id: str, *, overview=False) -> list[dict[str, object]]:
        """Return indexed COMP cards without touching every track on disk."""
        if isinstance(self.database, Database):
            self.reload_categories()
        album_ids = self.artist_comp_album_ids(artist_id, overview=overview)
        return self._artist_comp_groups(
            artist_id, verify_tracks=False, album_ids=album_ids, overview=overview
        )

    def artist_comp_album_ids(self, artist_id: str, *, overview=False) -> list[str]:
        """Return only fallback albums that can belong to the selected Artist.

        Owned albums are included before their tracks are indexed. Albums owned
        by another catalog identity require an indexed exact credit or an
        already-projected appearance, so opening one Artist never scans every
        fallback directory in the library.
        """
        if directory := self.navidrome_directory:
            return sorted(key for key in directory.appearances.get(artist_id, {})
                          if self.is_fallback_album(directory.album_row(key)))
        with closing(self.connect()) as db:
            if overview:
                artist, aliases, token, _ = self._overview_identity(db, artist_id)
            else:
                artist, aliases = self._artist_identity_rows(db, artist_id)
            name = str(artist["artist_name"]).strip()
            alias_ids = [str(row["artist_key"]) for row in aliases]
            placeholders = ",".join("?" for _ in alias_ids)
            appearance = self._artist_appearance_context(artist, aliases, db)
            appearance_ids = sorted(set(appearance.get("album_keys", set())))
            scope = (artist_id, token, tuple(appearance_ids)) if overview and token else None
            if scope is not None:
                with self.lock:
                    if scope in self.overview_comp_ids:
                        self.overview_comp_ids.move_to_end(scope)
                        return list(self.overview_comp_ids[scope])
            appearance_clause = ""
            if appearance_ids:
                appearance_clause = (
                    "OR albums.album_key IN (" + ",".join("?" for _ in appearance_ids) + ") "
                )
            # The SQL predicate is only a bounded candidate lookup.  Include
            # the shared-policy identity beside the display spelling so a
            # selected Artist such as ``*NSYNC`` can retrieve an indexed
            # ``NSYNC`` credit.  Exact membership is still decided below by
            # the shared COMP policy, so this cannot turn a substring hit into
            # an Artist appearance.
            search_names = list(dict.fromkeys(
                value for value in (name, normalize_artist_name(name)) if value
            ))
            escaped_names = [
                "%"
                + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                + "%"
                for value in search_names
            ]
            credit_clause = " OR ".join(
                "tracks.artist_name LIKE ? ESCAPE '\\' "
                "OR tracks.title LIKE ? ESCAPE '\\' "
                "OR tracks.path LIKE ? ESCAPE '\\'"
                for _ in escaped_names
            )
            credit_parameters = tuple(
                parameter
                for escaped in escaped_names
                for parameter in (escaped, escaped, escaped)
            )
            rows = db.execute(
                "SELECT albums.album_key,albums.artist_key,albums.path,"
                "albums.musicbrainz_albumid,tracks.artist_name,tracks.title,"
                "tracks.path AS track_path "
                "FROM albums LEFT JOIN tracks ON tracks.album_key=albums.album_key "
                f"WHERE (albums.artist_key IN ({placeholders}) "
                f"OR {credit_clause} "
                f"{appearance_clause})",
                (*alias_ids, *credit_parameters, *appearance_ids),
            ).fetchall()
        matching = set()
        for row in rows:
            if not self.is_fallback_album(row):
                continue
            if (
                str(row["album_key"]) in appearance_ids
                or str(row["artist_key"]) in alias_ids
                or indexed_comp_track_matches_artist(
                    indexed_track_credit_values(
                        str(row["artist_name"] or ""),
                        str(row["title"] or ""),
                        str(row["track_path"] or ""),
                        self.artist_separator_regex,
                    ),
                    name,
                )
            ):
                matching.add(str(row["album_key"]))
        result = sorted(matching)
        if scope is not None:
            with self.lock:
                self.overview_comp_ids[scope] = tuple(result)
                self.overview_comp_ids.move_to_end(scope)
                if len(self.overview_comp_ids) > 64:
                    self.overview_comp_ids.popitem(last=False)
        return result

    def artist_comp_report(
        self, artist_id: str, album_ids: list[str] | None = None, *, verify_tracks: bool = True
    ) -> list[dict[str, object]]:
        """Project a focused artist's verified tracks for an opened COMP report."""
        selected = (
            self.artist_comp_album_ids(artist_id)
            if album_ids is None
            else list(dict.fromkeys(str(value) for value in album_ids if str(value)))
        )
        return self._artist_comp_groups(
            artist_id, verify_tracks=verify_tracks, album_ids=selected
        )

    def _artist_comp_groups(
        self,
        artist_id: str,
        *,
        verify_tracks: bool,
        album_ids: list[str],
        overview=False,
    ) -> list[dict[str, object]]:
        if not album_ids:
            return []
        with closing(self.connect()) as db:
            if overview:
                artist, aliases, _, _ = self._overview_identity(db, artist_id)
            else:
                artist, aliases = self._artist_identity_rows(db, artist_id)
            name = str(artist["artist_name"]).strip()
            alias_ids = [str(row["artist_key"]) for row in aliases]
            appearance = self._artist_appearance_context(artist, aliases, db)
            appearance_paths = appearance.get("song_paths", {})
            membership = None
            if directory := self.navidrome_directory:
                membership = {(key, str(self.music / path)) for key, paths in appearance_paths.items()
                              if key in album_ids and self.is_fallback_album(directory.album_row(key))
                              for path in paths}
                if not membership:
                    return []
            track_scope = "AND tracks.path = ANY(?) " if membership else ""
            parameters = (*album_ids, [path for _, path in membership]) if membership else tuple(album_ids)
            album_placeholders = ",".join("?" for _ in album_ids)
            rows = db.execute(
                "SELECT albums.album_key, albums.album_name, albums.path AS album_path, "
                "albums.path, albums.musicbrainz_albumid, albums.cover_path, "
                "albums.release_year, albums.artist_key, tracks.track_key, "
                "tracks.path AS track_path, "
                "tracks.title, tracks.artist_name FROM albums "
                "JOIN tracks ON tracks.album_key=albums.album_key "
                f"WHERE albums.album_key IN ({album_placeholders}) {track_scope}"
                "ORDER BY albums.album_name COLLATE NOCASE, tracks.path COLLATE NOCASE",
                parameters,
            ).fetchall()
            has_ledger = db.execute(
                "SELECT 1 FROM (SELECT table_name AS name, 'table' AS type FROM information_schema.tables WHERE table_schema=current_schema()) AS local_tables WHERE type='table' AND name='compilation_track_artwork'"
            ).fetchone() is not None
            ledger_scope = " AND lower(track_path) = ANY(?)" if membership else ""
            completed = {str(row[0]).casefold() for row in db.execute(
                "SELECT track_path FROM compilation_track_artwork "
                "WHERE outcome IN ('embedded-replaced','embedded-existing')" + ledger_scope,
                ([path.lower() for _, path in membership],) if membership else (),
            )} if has_ledger else set()
            saved = self._saved_comp_classifications(db, album_ids)
        groups: dict[str, dict[str, object]] = {}
        seen: set[str] = set()
        for row in rows:
            if membership is not None:
                if (str(row["album_key"]), str(row["track_path"])) not in membership:
                    continue
                if not directory.contains_track(row["album_key"], row["track_key"], row["track_path"]):
                    continue
            else:
                if not self.is_fallback_album(row):
                    continue
                credits = indexed_track_credit_values(
                    str(row["artist_name"] or ""),
                    str(row["title"] or ""),
                    str(row["track_path"] or ""),
                    self.artist_separator_regex,
                )
                row_path = str(row["track_path"]).replace("\\", "/").strip("/")
                expected_paths = [
                    str(value).replace("\\", "/").strip("/")
                    for value in appearance_paths.get(str(row["album_key"]), [])
                ]
                appearance_match = any(
                    row_path == expected or row_path.endswith("/" + expected)
                    or expected.endswith("/" + row_path)
                    for expected in expected_paths if expected
                )
                if not (
                    appearance_match
                    or (not credits and row["artist_key"] in alias_ids)
                    or indexed_comp_track_matches_artist(credits, name)
                ):
                    continue
            folder, track_path = Path(row["album_path"]), Path(row["track_path"])
            if verify_tracks and (
                not inside(folder, self.music)
                or not inside(track_path, folder)
                or not track_path.is_file()
            ):
                continue
            path_key = str(track_path)
            if path_key in seen:
                continue
            seen.add(path_key)
            key = str(row["album_key"])
            if key not in groups:
                groups[key] = {
                    "id": key, "name": row["album_name"], "year": row["release_year"] or "",
                    "cover": None,
                    "comp_thumbnail": self.album_thumbnail_url(key),
                    "compilation": True,
                    "album_mbid": row["musicbrainz_albumid"] or "",
                    "tracks": [],
                }
            completed_track = str(track_path).casefold() in completed
            groups[key]["tracks"].append({
                "key": row["track_key"], "file": track_path.name, "title": row["title"],
                "artist": row["artist_name"],
                "completed": completed_track,
                "status": "checking" if completed_track else "blue",
                "thumbnail": None,
                **self._saved_comp_track_presentation(
                    saved.get(row["track_key"]) if completed_track else None,
                    self.fallback_thumbnail_url(key, row["track_key"]),
                ),
            })
        return list(groups.values())

    @staticmethod
    def _comp_cover_entries(folder: Path, *, fresh=False):
        try:
            directory = folder.stat()
            # Two rapid renames can share a directory timestamp. Do not
            # cache a transient listing while a folder is being updated.
            recent = abs(time.time_ns() - directory.st_mtime_ns) < 1_000_000_000
            files = _comp_cover_files if fresh or recent else _cached_comp_cover_files
            paths = files(folder, (directory.st_ino, directory.st_mtime_ns))
        except OSError:
            return
        for path in paths:
            try:
                stat = path.lstat()
                if not S_ISREG(stat.st_mode):
                    continue
                yield path, (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            except OSError:
                continue

    def comp_cover_digests(self, folder: Path, *, fresh=False) -> set[str]:
        """Return the current folder cover fingerprints for reset revalidation."""
        digests = set()
        digest = _comp_cover_digest if fresh else _cached_comp_cover_digest
        for path, stamp in self._comp_cover_entries(folder, fresh=fresh):
            try:
                digests.add(digest(path, stamp))
            except OSError:
                continue
        return digests

    @classmethod
    def comp_album_front(cls, folder: Path, artwork: bytes, digest: str, *, entries=None) -> bool:
        """A compilation front is a placeholder, never a Save COMP resize source."""
        if entries is None:
            entries = list(cls._comp_cover_entries(folder))
        if not entries or not artwork:
            return False
        if any(_cached_comp_cover_digest(path, stamp) == digest for path, stamp in entries):
            return True
        sample = _comp_cover_sample(BytesIO(artwork))
        for path, stamp in entries:
            try:
                if _same_comp_front(sample, _comp_folder_sample(path, stamp)):
                    return True
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
                continue
        return False

    def _remember_comp_front(self, path, stamp, digest):
        # Status probes have already read the front. Retain only the digest
        # so partial Artist reports can check siblings without re-reading tags.
        with self.lock:
            self.comp_front_digests[path] = (stamp, digest)
            self.comp_front_digests.move_to_end(path)
            if len(self.comp_front_digests) > 4096:
                self.comp_front_digests.popitem(last=False)

    @staticmethod
    def _comp_front_stamp(stat):
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns

    def shared_comp_fronts(self, album_id, folder, wanted):
        """Identify the same embedded picture across different credits in one COMP.

        A subset, search or Artist report may include only one of the copies.
        Check the indexed album once before writing, without changing the
        folder-cover classification or a previously verified track.
        """
        if not wanted or not inside(folder, self.music):
            return set()
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT track_key, path, artist_name FROM tracks WHERE album_key=?", (album_id,)
            ).fetchall()
        first_credit, shared = {}, set()
        directory = self.navidrome_directory
        for row in rows:
            path = Path(row["path"])
            if directory and not directory.contains_track(album_id, row["track_key"], str(path)):
                continue
            credit = " ".join((row["artist_name"] or "").casefold().split())
            if not credit or (path.parent != folder and not inside(path, folder)):
                continue
            # Most tracks are direct children of the validated album root.
            # One stat is enough to reject symlinks and check the cache.
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if not S_ISREG(info.st_mode):
                continue
            stamp = self._comp_front_stamp(info)
            with self.lock:
                cached = self.comp_front_digests.get(path)
            if cached and cached[0] == stamp:
                digest = cached[1]
            else:
                body = embedded_track_artwork_bytes(path, strict=True)
                digest = sha256(body).hexdigest() if body else ""
                self._remember_comp_front(path, stamp, digest)
            if digest in wanted and first_credit.setdefault(digest, credit) != credit:
                shared.add(digest)
                if shared == wanted:
                    break
        return shared

    def comp_track_status(
        self, album_id: str, track_key: str, *, expected_artwork_sha256: str = "",
    ) -> dict[str, object]:
        """Check one COMP thumbnail and its current presentation evidence."""
        states = {
            rule["condition"]: key
            for key, rule in comp_report_policy()["classification"]["track_rows"].items()
        }
        stamp_columns = ",tracks.file_size,tracks.file_mtime_ns" if isinstance(self.database, Database) else ""
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT albums.album_key,albums.path AS album_path,albums.path,"
                "albums.musicbrainz_albumid,tracks.path AS track_path" + stamp_columns +
                " FROM albums JOIN tracks ON tracks.album_key=albums.album_key "
                "WHERE albums.album_key=? AND tracks.track_key=?", (album_id, track_key),
            ).fetchone()
            if row is None or not self.is_fallback_album(row):
                raise KeyError("COMP track not found")
            path, folder = Path(row["track_path"]), Path(row["album_path"])
            if not inside(folder, self.music) or not inside(path, folder) or not path.is_file():
                raise ValueError("COMP track is outside the configured music library")
            recorded = db.execute(
                "SELECT artwork_sha256,outcome,source_locator FROM compilation_track_artwork "
                "WHERE track_path=?", (str(path),),
            ).fetchone()

        stamp = self._comp_front_stamp(path.stat())
        artwork = embedded_track_artwork_bytes(path, strict=True)
        digest = hashlib.sha256(artwork).hexdigest() if artwork else ""
        self._remember_comp_front(path, stamp, digest)
        width = height = 0
        if artwork:
            try:
                with Image.open(BytesIO(artwork)) as opened:
                    opened.verify()
                    width, height = opened.size
            except (OSError, ValueError, SyntaxError):
                pass
        side = self.comp_thumbnail_side
        preferred = width == height == side
        if not recorded or recorded["outcome"] not in ("embedded-replaced", "embedded-existing"):
            album_front = bool(width and height and self.comp_album_front(folder, artwork, digest))
            reset = bool(recorded and recorded["outcome"] == "embedded-unresolved"
                         and recorded["source_locator"] == "comp-cover-reset"
                         and digest and recorded["artwork_sha256"] == digest)
            return {"status": states["pending_artwork"], "completed": False, "repairable": False,
                    "artwork_present": bool(width and height), "width": width, "height": height,
                    "thumbnail": _comp_row_thumbnail(artwork) if width and height else None,
                    "cover_match_sha256": digest if album_front and not reset else "", "reapply_matching": reset,
                    "album_cover_match": album_front, "front_sha256": digest,
                    "save_existing_sha256": digest if width and height and not reset and not album_front else "",
                    "side": side}

        # A repair verifies the newly written bytes before updating the saved
        # digest. Ordinary report reads must match the existing verified cover.
        matches = bool(digest and digest == (expected_artwork_sha256 or recorded["artwork_sha256"]))
        condition = "verified_complete_at_preferred_size" if preferred and matches else "embedding_issues"
        if stamp_columns:
            self._remember_classification(WEB_COMP_CLASSIFICATION, track_key, {
                "path": str(path), "file_size": row["file_size"], "file_mtime_ns": row["file_mtime_ns"],
                "artwork_sha256": expected_artwork_sha256 or recorded["artwork_sha256"],
                "status": states[condition], "width": width, "height": height, "side": self.comp_thumbnail_side,
            }, album_id)
        # Cover Match requires the actual saved bytes and a matching folder
        # image. A change to the preferred size cannot change picture identity.
        album_front = bool(width and height and self.comp_album_front(folder, artwork, digest))
        repairable = bool(matches and width and height and not preferred and not album_front)
        return {"status": states[condition], "completed": True,
                "cover_match_sha256": digest if matches and album_front else "",
                "reapply_matching": False, "album_cover_match": album_front and not (preferred and matches),
                "front_sha256": digest,
                "repairable": repairable,
                "width": width, "height": height, "side": side,
                "artwork_present": bool(width and height), "save_existing_sha256": digest if repairable else "",
                "thumbnail": self.fallback_thumbnail_url(album_id, track_key) if width and height else None}

    @staticmethod
    def prepare_comp_resize(opened, side):
        """Use the same square and encoding policy for Save COMP and Repair."""
        image_format = "png" if opened.format == "PNG" else "jpeg"
        thumbnail = imaging.prepare_embedded_thumbnail(opened, side)
        output = BytesIO()
        options = {"quality": 92} if image_format == "jpeg" else {}
        thumbnail.save(output, format=image_format.upper(), optimize=True, **options)
        return output.getvalue(), image_format

    def backup_comp_artwork(self, path, artwork):
        state_directory = self.cache or (self.database.parent if isinstance(self.database, Path) else self.artist_art.parent)
        backup_dir = self.storage.path("comp_repair") if self.storage else state_directory / "comp-repair-backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_id = sha256(str(path).casefold().encode("utf-8")).hexdigest()[:20]
        backup = backup_dir / f"{backup_id}.original-image"
        if not backup.exists():
            backup.write_bytes(artwork)

    def repair_comp_track(
        self,
        album_id: str,
        track_key: str,
        artist_id: str = "",
        *,
        on_verified=None,
    ) -> dict[str, object]:
        """Repair one recorded, readable purple thumbnail in the isolated music copy."""
        if not self.allow_comp_repairs:
            raise ValueError("COMP repair is disabled for this browser service")
        if artist_id:
            allowed = any(
                group["id"] == album_id
                and any(track["key"] == track_key for track in group["tracks"])
                for group in self.artist_comp_report(artist_id)
            )
        else:
            allowed = any(
                track["key"] == track_key for track in self.fallback_tracks(album_id)
            )
        if not allowed:
            raise ValueError(
                "Track is not in this Artist's COMP report"
                if artist_id
                else "Track is not in this full Fallback COMP report"
            )
        repair_rule = comp_report_policy()["classification"]["actions"]["repair_comp"]
        current = self.comp_track_status(album_id, track_key)
        if current["status"] != repair_rule["from"] or not current["repairable"]:
            raise ValueError("Only readable purple COMP thumbnails can be repaired")
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT tracks.path, albums.path AS album_path FROM tracks "
                "JOIN albums ON albums.album_key=tracks.album_key "
                "WHERE tracks.album_key=? AND tracks.track_key=?", (album_id, track_key),
            ).fetchone()
        if row is None:
            raise KeyError("COMP track not found")
        path = Path(row["path"])
        if not inside(path, self.music):
            raise ValueError("COMP track is outside the configured music library")
        artwork = embedded_track_artwork_bytes(path)
        if not artwork:
            raise ValueError("The completed COMP track has no readable embedded art")
        if self.shared_comp_fronts(album_id, Path(row["album_path"]), {sha256(artwork).hexdigest()}):
            raise ValueError("Shared COMP artwork needs review before resizing")
        with Image.open(BytesIO(artwork)) as opened:
            body, image_format = self.prepare_comp_resize(opened, self.comp_thumbnail_side)
        self.backup_comp_artwork(path, artwork)
        digest = sha256(body).hexdigest()
        replace_embedded_artwork(path, body, image_format,
                                 {"width": self.comp_thumbnail_side, "height": self.comp_thumbnail_side})
        verified = self.comp_track_status(album_id, track_key, expected_artwork_sha256=digest)
        if verified["status"] != repair_rule["current"]:
            raise ValueError("Repaired COMP thumbnail did not verify at the requested size")
        if on_verified:
            on_verified(path, digest)
        log = (self.storage.path("postgres_run") if self.storage else state_directory) / "comp-repair.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"artist_id": artist_id, "album_id": album_id,
                                     "track_key": track_key, "path": str(path),
                                     "original_width": current["width"],
                                     "original_height": current["height"],
                                     "repaired_side": self.comp_thumbnail_side,
                                     "original_image_backup": str(backup)}) + "\n")
        return {**verified, "backup": str(backup)}

    def repair_artist_comp_track(
        self,
        artist_id: str,
        album_id: str,
        track_key: str,
    ) -> dict[str, object]:
        return self.repair_comp_track(album_id, track_key, artist_id)

    def _stored_artist_profile(self, artist_id: str) -> dict[str, str] | None:
        if not isinstance(self.database, Database):
            return None
        with closing(self.database.connect()) as db:
            row = db.execute(
                "SELECT lookup_name,musicbrainz_artistid,biography,external_url,source "
                "FROM artist_profiles WHERE artist_key=?",
                (artist_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def _save_artist_profile(self, artist_id: str, profile: dict[str, str], *, connection=None) -> None:
        if not isinstance(self.database, Database):
            return
        if connection is None:
            with closing(self.database.connect()) as db, db:
                self._save_artist_profile(artist_id, profile, connection=db)
            return
        with nullcontext(connection) as db:
            if db.execute(
                "SELECT 1 FROM artists WHERE artist_key=?", (artist_id,)
            ).fetchone() is None:
                # Appearance-only Artists remain a read-only projection over
                # another owner's Album. Their provider metadata stays in the
                # live cache without weakening Windows catalog authority.
                return
            db.execute(
                "INSERT INTO artist_profiles(artist_key,lookup_name,musicbrainz_artistid,biography,external_url,source) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(artist_key) DO UPDATE SET "
                "lookup_name=excluded.lookup_name,musicbrainz_artistid=excluded.musicbrainz_artistid,"
                "biography=excluded.biography,external_url=excluded.external_url,source=excluded.source,updated_at=now()",
                (
                    artist_id,
                    profile.get("lookup_name", ""),
                    profile.get("musicbrainz_id", ""),
                    profile.get("biography", ""),
                    profile.get("external_url", ""),
                    profile.get("source", ""),
                ),
            )

    def _unknown_artist_biography(self, artist_id: str, artist_name: str = "", *, connection=None):
        if not isinstance(getattr(self, "database", None), Database):
            return None
        shared_key = "biography:" + normalized_artist_identity(artist_name) if artist_name else artist_id
        with (nullcontext(connection) if connection is not None else closing(self.database.connect())) as db:
            return db.execute(
                "SELECT *,xmin::text AS revision FROM unknown_artist_biographies WHERE selection_id IN (?,?) "
                "ORDER BY CASE WHEN selection_id=? THEN 0 ELSE 1 END LIMIT 1"
                + (" FOR UPDATE" if connection is not None else ""),
                (shared_key, artist_id, shared_key),
            ).fetchone()

    @staticmethod
    def _lock_unknown_biography(db, artist_name):
        # Windows uses the same transaction-scoped lock. No provider work
        # runs under it, including for Artists whose biography row is absent.
        key = "biography:" + normalized_artist_identity(artist_name)
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?,0))", (key,))
        return key

    @staticmethod
    def _biography_revision(profile):
        return (profile["selection_id"], profile["revision"]) if profile else None

    @contextmanager
    def _artist_metadata_commit(self, artist_name):
        if not isinstance(getattr(self, "database", None), Database):
            yield None
            return
        with closing(self.database.connect()) as db, db:
            self._lock_unknown_biography(db, artist_name)
            yield db

    @staticmethod
    def _with_unknown_biography(metadata, profile):
        if not profile:
            return metadata
        if not profile["active"]:
            return {**(metadata or {}), "biography": profile["original"] or (metadata or {}).get("biography", "")}
        return {
            **(metadata or {}),
            "biography": profile["generated"],
            "biography_related_id": profile["related_artist_id"],
            "biography_related_name": profile["related_artist_name"],
        }

    def _unknown_biography_evidence(self, artist_id: str):
        with closing(self._connect_artist_catalog()) as db:
            albums = self._artist_owner_inputs(db)
            artist, aliases = self._artist_identity_rows(
                db, artist_id, require_eligible=True, album_inputs=albums,
            )
            owned = {str(row["art004_album_key"]) for row in aliases if "art004_album_key" in row}
            credited = self._indexed_artist_appearances(db, artist, aliases)
            own_releases = [row for row in albums if str(row["album_key"]) in owned and self.artist_album_allowed(row)]
            appearances = [row for row in albums if str(row["album_key"]) in credited["album_keys"] - owned]
            related = {}
            if not own_releases:
                owners = Counter(
                    str(row["artist_key"]) for row in appearances
                    if str(row["album_key"]) in credited["featured_album_keys"]
                )
                for owner, _ in sorted(owners.items(), key=lambda item: (-item[1], item[0])):
                    try:
                        match, _ = self._artist_identity_rows(db, owner, require_eligible=True, album_inputs=albums)
                    except (KeyError, ValueError):
                        continue
                    if match["selection_id"] != artist["selection_id"]:
                        related = {
                            "id": match["selection_id"], "name": match["artist_name"], "owner_key": owner,
                        }
                        break
        return str(artist["artist_name"]), own_releases, appearances, related

    @staticmethod
    def _compose_unknown_biography(name, owned, appearances, related):
        def titles(releases):
            labels = {}
            for row in sorted(releases, key=lambda item: (str(item["release_year"] or ""), str(item["album_name"]).casefold())):
                title = str(row["album_name"] or "").strip()
                year = str(row["release_year"] or "").strip()
                if title and title.casefold() not in labels:
                    labels[title.casefold()] = f"{title} ({year})" if re.fullmatch(r"[0-9]{4}", year) else title
            return ", ".join(list(labels.values())[:6])

        own_titles, credits = titles(owned), titles(appearances)
        intro = []
        if own_titles:
            intro.append(f"{name}'s Artist Albums include {own_titles}.")
        if credits:
            if related and all(str(row["artist_key"]) == related["owner_key"] for row in appearances):
                intro.append(f"{name} is a credited Artist with appearances on releases associated with {related['name']}, including {credits}.")
            else:
                intro.append(f"{name} is a credited Artist with appearances on {credits}.")
        intro.append(f"Biographical information for {name} is currently limited.")
        if credits and not own_titles:
            intro[-1] += " Additional information may be available from music databases, artist websites and other reference sources."
        return "\n\n".join(intro)

    def unknown_artist_profile(self, artist_id: str, *, replace: bool):
        artist = self.artist(artist_id, require_eligible=True)
        artist_id = str(artist["id"])
        artist_name = str(artist["name"])
        before = self._unknown_artist_biography(artist_id, artist_name)
        seed = self.artist_metadata_seed(artist_id, artist_name)
        if seed is None:
            seed = self.artist_metadata(artist_id)
        existing = str(seed.get("biography") or "")
        if existing.strip() and not replace:
            return {"review_required": True}
        name, owned, appearances, related = self._unknown_biography_evidence(artist_id)
        original = before["original"] if before and before["active"] else existing
        generated = self._compose_unknown_biography(name, owned, appearances, related)
        with closing(self.database.connect()) as db, db:
            key = self._lock_unknown_biography(db, artist_name)
            current = self._unknown_artist_biography(artist_id, artist_name, connection=db)
            if self._biography_revision(current) == self._biography_revision(before):
                if before:
                    db.execute(
                        "UPDATE unknown_artist_biographies SET generated=?,original=?,related_artist_id=?,"
                        "related_artist_name=?,active=TRUE WHERE selection_id=? AND xmin::text=?",
                        (generated, original, related.get("id", ""), related.get("name", ""),
                         before["selection_id"], before["revision"]),
                    )
                else:
                    db.execute(
                        "INSERT INTO unknown_artist_biographies "
                        "(selection_id,generated,original,related_artist_id,related_artist_name) VALUES(?,?,?,?,?) "
                        "ON CONFLICT(selection_id) DO NOTHING",
                        (key, generated, original, related.get("id", ""), related.get("name", "")),
                    )
            elif not replace and current:
                return {"review_required": True}
        return {"review_required": False, "metadata": self.artist_metadata_seed(artist_id, artist_name)}

    def _overview_projection(self, store, profile, key, artist_id, artist=None, *, stored=None):
        provider = store.provider_for(profile, key)
        local = profile["local"] if profile else overview()
        original = stored or {}
        similar = []
        with self.lock:
            membership = self.eligible_artist_ids
        provider_online = bool(profile and profile["provider_key"] == key and
                               profile["provider_revision"] == profile["attempt_revision"] and not profile["refreshing"])
        for item in provider["similar"]:
            remote = {"coverArt": item.get("cover_id", ""), "name": item["name"],
                      "id": item.get("provider_id", "")}
            portrait = store.artwork(item.get("artwork", ""))
            if portrait is None and remote["coverArt"]:
                portrait = self._navidrome_similar_thumbnail_path(remote)
            identity = normalized_artist_identity(item["name"])
            local_id = membership.get(identity, "")
            provider_image = self.image(portrait) if portrait is not None else (
                self._navidrome_similar_thumbnail_url(remote) if provider_online else None
            )
            similar.append({
                "name": item["name"], "identity": identity, "local_id": local_id,
                "image": self.artist_thumbnail_url(local_id) if local_id else provider_image,
                "image_fallback": provider_image if local_id else None, "provider_id": remote["id"],
            })
        result = {
            "source": "Navidrome" if provider != overview() else original.get("source") or "Local",
            "biography": original.get("biography") or local["biography"] or provider["biography"],
            "external_url": original.get("external_url") or local["external_url"] or provider["external_url"],
            "similar": similar, "genres": provider["genres"],
            "top_songs": provider["top_songs"],
            "top_songs_source": "Navidrome" if provider["top_songs"] else "",
            "pending": not store.delay(profile, key) if key else not (profile or original),
            "overview_retry_seconds": max(3, store.delay(profile, key)) if key else 0,
        }
        if artist is not None:
            for role in ("portrait", "banner"):
                if not artist.get(role):
                    path = store.artwork(local[role]) or store.artwork(provider[role])
                    if path is not None:
                        artist[role] = self.image(path)
                        if self._is_navidrome_artwork(path):
                            artist[role + "_source"] = "Navidrome"
                        artist[role + "_meta"] = image_metadata(path)
            artist["genres"] = sorted(set(artist.get("genres", [])) | set(provider["genres"]))
            result["artist"] = artist
        return result

    def artist_overview_seed(self, artist, *, seen=None):
        name, artist_id = str(artist["name"]), str(artist["id"])
        return self.artist_metadata_seed(artist_id, name, artist=artist, seen=seen)

    def artist_metadata_seed(self, artist_id: str, artist_name: str = "", *, artist=None, seen=None) -> dict[str, object] | None:
        """Return immediately displayable cached biography data for Artist Overview."""
        if self.storage is not None and artist_name:
            store = OverviewStore(self.storage, artist_name)
            document = store.read()
            key = provider_key(str(self._read_thumbnail_credential().get("server_url") or ""))
            stored = self._stored_artist_profile(artist_id)
            if stored or artist is not None:
                self._remember_local_overview(store, artist, stored, seen or observation(), document)
            result = self._overview_projection(store, document, key, artist_id, artist, stored=stored)
            return self._with_unknown_biography(result, self._unknown_artist_biography(artist_id, artist_name))
        with self.lock:
            cached = self.metadata_cache.get(artist_id)
        if cached is not None:
            return self._with_unknown_biography({**cached, "pending": False}, self._unknown_artist_biography(artist_id, artist_name))
        stored = self._stored_artist_profile(artist_id)
        profile = self._unknown_artist_biography(artist_id, artist_name)
        if not stored and not profile:
            return None
        return self._with_unknown_biography({
            **(stored or {}),
            "similar": [],
            "top_songs": [],
            "similar_reason": "Loading genuine Similar Artists from the configured provider",
            "pending": True,
        }, profile)

    def _remember_local_overview(self, store, artist, stored, seen, prior):
        stored = stored or {}
        fields = {}
        for role in ("portrait", "banner"):
            if artist and artist.get(role):
                try:
                    reference = store.reference(self.image_source(artist[role]))
                    # The apparent Artist portrait can already be a provider image.
                    if reference and not reference.startswith("_shared/navidrome/"):
                        fields[role] = reference
                except (KeyError, OSError, ValueError):
                    pass
        saved = prior["local"] if prior else overview()
        candidate = overview(**{
            **saved, **fields, **({"biography": stored["biography"],
                                  "biography_source": stored.get("source") or "",
                                  "external_url": stored.get("external_url") or ""}
                                 if stored.get("biography") else {}),
            **({"genres": list(artist.get("genres", []))} if artist and artist.get("genres") else {}),
        })
        if candidate != saved:
            store.save_local(seen, candidate)

    def _artist_metadata_lock(self, artist_id: str) -> Lock:
        """Return the selected Artist's single-flight metadata lock.

        Artist selection, a post-write refresh, and a delayed browser request
        can otherwise enter the provider-backed metadata path together.  The
        appearance projection replaces one Artist's rows transactionally, so
        duplicate refreshes are both wasteful and capable of racing the table's
        primary key.
        """
        with self.lock:
            locks = getattr(self, "metadata_locks", None)
            if locks is None:
                locks = {}
                self.metadata_locks = locks
            return locks.setdefault(artist_id, Lock())

    def artist_metadata(self, artist_id: str, *, refresh: bool = False) -> dict[str, object]:
        # Recheck the cache after acquiring the per-Artist lock. A concurrent
        # request may have completed the same expensive provider refresh while
        # this caller was waiting.
        seen = observation()
        artist = self.artist(artist_id, require_eligible=True, materialize=True, refresh_card=refresh)
        artist_name = str(artist["name"])
        before = self._unknown_artist_biography(artist_id, artist_name)
        with self._artist_metadata_lock(artist_id):
            with self.lock:
                if refresh:
                    self.appearance_cache.pop(artist_id, None)
                cached = self.metadata_cache.get(artist_id)
            store = OverviewStore(self.storage, artist_name) if self.storage is not None else None
            key = provider_key(str(self._read_thumbnail_credential().get("server_url") or "")) if store else ""
            slot = bool(key and self.overview_provider_slots.acquire(blocking=False))
            revision = store.begin(key, force=refresh) if slot else None
            if slot and revision is None:
                self.overview_provider_slots.release()
            if store and key and revision is None and not refresh:
                stored = self._stored_artist_profile(artist_id)
                result = self._overview_projection(store, store.read(), key, artist_id, artist, stored=stored)
                return self._with_unknown_biography(result, self._unknown_artist_biography(artist_id, artist_name))
            if not refresh and cached is not None and store is None:
                current = self._unknown_artist_biography(artist_id, artist_name)
                return self._with_unknown_biography({**cached, "artist": artist}, current)

            needs_provider_biography = refresh and before and (
                not before["active"] or not before["original"].strip()
            )
            if store:
                try:
                    result = self._load_artist_metadata(
                        artist_id, prefer_provider=bool(needs_provider_biography),
                        selected_artist=artist, allow_navidrome=revision is not None,
                    )
                except Exception:
                    if revision is not None:
                        store.finish(key, revision, None)
                    raise
                finally:
                    if revision is not None:
                        self.overview_provider_slots.release()
                evidence = result.pop("_overview_provider", None)
                if revision is not None:
                    store.finish(key, revision, evidence)
                if evidence is None and not result.get("biography"):
                    old_provider = store.provider_for(store.read(), key)
                    result["biography"] = old_provider["biography"]
            else:
                result = self._load_artist_metadata(
                    artist_id, prefer_provider=bool(needs_provider_biography),
                    selected_artist=artist,
                )
            provider_biography = result.pop("_provider_biography", "")
            with self._artist_metadata_commit(artist_name) as db:
                current = self._unknown_artist_biography(artist_id, artist_name, connection=db)
                if self._biography_revision(current) != self._biography_revision(before):
                    # Keep non-biography metadata in the response while using
                    # the newer decision for biography and leaving caches alone.
                    if store:
                        result = self._overview_projection(store, store.read(), key, artist_id, artist)
                    return self._with_unknown_biography({**result, "biography": ""}, current)
                if refresh and current:
                    original = current["original"] if current["active"] else ""
                    restored = original if original.strip() else provider_biography
                    if restored:
                        updated = db.execute(
                            "UPDATE unknown_artist_biographies SET active=FALSE,original=? "
                            "WHERE selection_id=? AND xmin::text=?",
                            (restored, current["selection_id"], current["revision"]),
                        ).rowcount
                        current = self._unknown_artist_biography(artist_id, artist_name, connection=db)
                        if not updated:
                            return self._with_unknown_biography({**result, "biography": ""}, current)
                        provider_biography = restored
                        result["biography"] = restored
                if db is not None and provider_biography and not (current and current["active"]):
                    self._save_artist_profile(artist_id, {
                        **result, "biography": provider_biography,
                        "musicbrainz_id": str(result.get("musicbrainz_id") or artist.get("mbid") or ""),
                        "lookup_name": str(result.get("lookup_name") or artist_name),
                    }, connection=db)
            if store:
                current_profile = self._stored_artist_profile(artist_id)
                document = store.read()
                self._remember_local_overview(store, artist, current_profile, seen, document)
                projected = self._overview_projection(store, document, key, artist_id, artist, stored=current_profile)
                if not projected["biography"]:
                    projected["biography"] = result.get("biography", "")
                if not projected["similar"]:
                    projected["similar_reason"] = result.get("similar_reason", "")
                return self._with_unknown_biography(projected, current)
            with self.lock:
                self.metadata_cache[artist_id] = result
            return self._with_unknown_biography(result, current)

    def _load_artist_metadata(
        self, artist_id: str, *, prefer_provider: bool = False, selected_artist=None, allow_navidrome=True,
    ) -> dict[str, object]:
        artist = dict(selected_artist) if selected_artist is not None else self.artist(artist_id, require_eligible=True)
        store = OverviewStore(self.storage, str(artist["name"])) if self.storage is not None else None
        stored_profile = self._stored_artist_profile(artist_id)
        result: dict[str, object] = {"source": "unavailable", "biography": "", "similar": [], "top_songs": []}
        credential_path = self.credentials / "navidrome.json"
        if not credential_path.is_file():
            result["reason"] = "Navidrome credentials are unavailable"
        elif allow_navidrome:
            try:
                credential = json.loads(credential_path.read_text(encoding="utf-8"))
                base = str(credential.get("server_url") or "").rstrip("/")
                if urlsplit(base).scheme not in {"http", "https"}:
                    raise ValueError("Invalid Navidrome URL")

                def call(method: str, parameters: dict[str, str]) -> dict[str, object]:
                    query = {"v": "1.16.1", "c": "SPLINED-web-preview", "f": "json", **parameters}
                    if credential.get("auth_method") == "api_key" and credential.get("api_key"):
                        query["apiKey"] = credential["api_key"]
                    else:
                        salt = secrets.token_hex(6)
                        query.update({"u": credential["username"], "s": salt,
                                      "t": hashlib.md5((credential["password"] + salt).encode(), usedforsecurity=False).hexdigest()})
                    response = requests.get(base + "/rest/" + method + ".view", params=query,
                                            timeout=5, allow_redirects=False)
                    if response.status_code != 200:
                        raise ValueError("Navidrome did not return artist metadata")
                    envelope = response.json().get("subsonic-response", {})
                    if envelope.get("status") != "ok":
                        raise ValueError("Navidrome did not return artist metadata")
                    return envelope

                search = call("search3", {"query": str(artist["name"]), "artistCount": "20", "albumCount": "0", "songCount": "0"})
                matches = search.get("searchResult3", {}).get("artist", [])
                if isinstance(matches, dict):
                    matches = [matches]
                match = next(
                    (
                        item for item in matches
                        if normalized_artist_identity(item.get("name", ""))
                        == normalized_artist_identity(artist["name"])
                    ),
                    None,
                )
                if match:
                    info = call("getArtistInfo2", {"id": str(match["id"])}).get("artistInfo2", {})
                    biography = re.sub(r"<[^>]+>", " ", str(info.get("biography") or ""))
                    result["biography"] = " ".join(unescape(biography).split())
                    # Navidrome/OpenSubsonic exposes the selected Artist's
                    # indexed genres with getArtist. Fetching this bounded
                    # object avoids the old twenty-page song traversal merely
                    # to populate the overview heading.
                    try:
                        artist_detail = call("getArtist", {"id": str(match["id"])}).get("artist", {})
                    except (OSError, ValueError, KeyError, TypeError, requests.RequestException):
                        artist_detail = {}
                    # OpenSubsonic ArtistWithAlbumsID3 commonly publishes
                    # genres on its nested AlbumID3 rows rather than on the
                    # Artist object. Read both shapes from the same bounded
                    # request so the Overview does not need a song-page walk.
                    result["genres"] = provider_artist_genres(artist_detail)
                    similar = info.get("similarArtist", [])
                    if isinstance(similar, dict):
                        similar = [similar]
                    if store is not None:
                        result["_overview_provider"] = self._navidrome_overview_resources(
                            store, credential, call, match, info, similar, result,
                        )
                        projected = result["_overview_provider"]["similar"]
                    else:
                        local_rows = {}
                        with closing(self.connect()) as db:
                            for row in db.execute(
                                "SELECT artist_key,artist_name,musicbrainz_artistid,primary_path FROM artists"
                            ):
                                local_rows.setdefault(normalized_artist_identity(row["artist_name"]), row)
                        projected = []
                        for item in similar:
                            if not isinstance(item, dict) or not str(item.get("name") or "").strip():
                                continue
                            name = str(item["name"]).strip()
                            local = local_rows.get(normalized_artist_identity(name))
                            portrait = self.artist_thumbnail_path(local) if local is not None else None
                            if portrait is None:
                                # Similar names must not wait behind as many as ten
                                # sequential 20-second artwork downloads.  Reuse an
                                # authorized cached provider image when one exists;
                                # the browser supplies an initial-letter fallback.
                                portrait = self._navidrome_similar_thumbnail_path(item)
                            portrait_url = self.image(portrait) if portrait is not None else self._navidrome_similar_thumbnail_url(item)
                            projected.append(
                                {
                                    "name": name,
                                    "local_id": str(local["artist_key"]) if local is not None else "",
                                    "image": portrait_url,
                                    "provider_id": str(item.get("id") or ""),
                                }
                            )
                            if len(projected) >= 10:
                                break
                        result["similar"] = projected
                    result["similar"] = projected
                    if not projected:
                        result["similar_reason"] = "Navidrome returned no Similar Artists for this Artist"
                    result["source"] = "Navidrome"
                    result["_provider_biography"] = result["biography"]
                    result["external_url"] = str(info.get("lastFmUrl") or "")
                else:
                    result["reason"] = "Artist was not found in Navidrome"
            except (OSError, ValueError, KeyError, TypeError, AttributeError, requests.RequestException):
                result["reason"] = "Navidrome metadata is unavailable for this artist"
        if not result["similar"] and not result.get("similar_reason"):
            result["similar_reason"] = result.get("reason") or "Similar Artists are unavailable"
        if not prefer_provider and not str(result.get("biography") or "").strip() and stored_profile:
            result.update(stored_profile)
            result.pop("reason", None)
        if (allow_navidrome or not credential_path.is_file()) and not str(result.get("biography") or "").strip():
            try:
                query = self.artist_query(artist_id)
                profile = discover_artist_profile(
                    query["search_name"],
                    query["search_mbid"],
                    self.credentials,
                    musicbrainz_settings=self.musicbrainz_settings,
                    musicbrainz_headers=self.musicbrainz_headers,
                )
            except (OSError, ValueError, KeyError, TypeError, requests.RequestException):
                profile = None
            if profile:
                result.update(profile)
                result.pop("reason", None)
                result["_provider_biography"] = str(profile.get("biography") or "").strip()
        if prefer_provider and not str(result.get("biography") or "").strip() and stored_profile:
            result.update(stored_profile)
            result.pop("reason", None)
        # Biography presentation must not wait behind the optional provider
        # song/appearance traversal. Indexed/stored appearances already feed
        # the Overview; a deliberate appearance refresh remains independent
        # instead of holding this response for as many as twenty song pages.
        projected_artist = artist
        if result.get("genres"):
            projected_artist["genres"] = sorted(set(projected_artist.get("genres", [])) | set(result["genres"]))
        return {
            **result,
            "artist": projected_artist,
        }

    def _navidrome_overview_resources(self, store, credential, call, match, info, similar, result):
        def optional_artwork(fetch):
            try:
                return store.reference(fetch())
            except (OSError, ValueError, KeyError, requests.RequestException):
                return ""
        title = str(match["name"])
        try:
            songs = call("getTopSongs", {"artist": title, "count": "12"}).get("topSongs", {}).get("song") or []
            if isinstance(songs, dict):
                songs = [songs]
            top_songs = list(dict.fromkeys(
                str(song["title"]).strip() for song in songs if isinstance(song, dict) and song.get("title")
                and (not any(field in song for field in ("artistId", "artist", "artists"))
                     or self._navidrome_song_has_artist(song, str(match["id"]), title))
            ))[:12]
        except (OSError, ValueError, KeyError, TypeError, AttributeError, requests.RequestException):
            top_songs = []
        portrait = optional_artwork(lambda: self._cache_shared_navidrome_thumbnail(credential, match, 192)
                                   if match.get("coverArt") else self._cache_navidrome_image_url(
                                       match.get("artistImageUrl"), 192,
                                   ))
        banner = optional_artwork(lambda: self._cache_navidrome_image_url(
            info.get("largeImageUrl") or info.get("mediumImageUrl") or info.get("smallImageUrl"), 1500,
        ))
        entries = [
            {"name": str(item["name"]).strip(), "provider_id": str(item.get("id") or ""),
             "cover_id": str(item.get("coverArt") or ""),
             "artwork": store.reference(self._navidrome_similar_thumbnail_path(item))}
            for item in similar if isinstance(item, dict) and str(item.get("name") or "").strip()
            and normalized_artist_identity(item["name"]) != normalized_artist_identity(title)
        ][:10]
        return overview(
            portrait=portrait, banner=banner, biography=result.get("biography", ""),
            biography_source="Navidrome", external_url=str(info.get("lastFmUrl") or info.get("externalUrl") or ""),
            similar=entries, genres=result.get("genres", []), top_songs=top_songs,
        )

    def artist_query(self, artist_id, changes=None):
        """User search terms never replace the library identity used for artwork writes."""
        with closing(self.connect()) as db, db:
            artist, _ = self._artist_identity_rows(db, artist_id, require_eligible=True)
            key = artist["artist_key"]
            name = artist["artist_name"]
            mbid = valid_mbid(artist["musicbrainz_artistid"]) or ""
            if not mbid and key.startswith("mbid:"):
                mbid = valid_mbid(key[5:]) or ""
            profile = db.execute(
                "SELECT biography,musicbrainz_artistid FROM artist_profiles WHERE artist_key=?", (key,)
            ).fetchone()
            if not mbid and profile:
                mbid = valid_mbid(profile["musicbrainz_artistid"]) or ""
            if changes is not None:
                if changes.get("reset") is True:
                    db.execute("DELETE FROM artist_search_queries WHERE artist_key=?", (key,))
                else:
                    term, value = changes.get("search_name"), changes.get("search_mbid")
                    if (not isinstance(term, str) or not term.strip() or len(term) > 300 or
                            not term.isprintable() or not isinstance(value, str)):
                        raise ValueError("Enter a valid artist name and optional MusicBrainz Artist ID")
                    value = value.strip()
                    if value and not valid_mbid(value):
                        raise ValueError("Enter a MusicBrainz artist ID or artist link")
                    db.execute("""INSERT INTO artist_search_queries(artist_key,search_name,search_mbid)
                        VALUES(?,?,?) ON CONFLICT(artist_key) DO UPDATE SET
                        search_name=excluded.search_name, search_mbid=excluded.search_mbid""",
                        (key, term.strip() if term.strip() != name else None,
                         value.lower() if value.lower() != mbid else None))
            query = db.execute("SELECT search_name,search_mbid FROM artist_search_queries WHERE artist_key=?",
                               (key,)).fetchone()
        return dict(name=name, mbid=mbid, biography=profile["biography"] if profile else "",
                    search_name=query["search_name"] if query and query["search_name"] else name,
                    search_mbid=query["search_mbid"] if query and query["search_mbid"] is not None else mbid)

    def _rediscover_navidrome_artist(self, credential, directory, artist_id):
        # A rename can replace the provider ID. Follow the selected artist's
        # songs, including appearances where the album owner is someone else.
        with closing(self._connect_artist_catalog()) as db:
            tracks = db.execute("""
                SELECT t.source_track, t.recording, t.album_key, array_agg(c.artist_id) AS credits
                FROM public.credits selected JOIN public.tracks t USING(path)
                JOIN public.credits c USING(path)
                WHERE selected.artist_id=?
                GROUP BY t.path
                ORDER BY count(*), (t.recording <> '') DESC, t.path LIMIT 3
            """, (artist_id,)).fetchall()
        candidates = set()
        for track in tracks:
            try:
                song = self._navidrome_call(credential, "getSong", {"id": track["source_track"]})["song"]
            except NavidromeNotFound:
                continue
            if song.get("id") != track["source_track"]:
                continue
            recording = valid_mbid(track["recording"])
            if recording:
                if valid_mbid(song.get("musicBrainzId")) != recording:
                    continue
            elif track["album_key"] != f"nd:{directory.scope}:{song.get('albumId')}":
                continue
            # Credit order can change. Require a single replacement with
            # every other participant still accounted for.
            before = set(track["credits"])
            after = {entry["id"] for entry in song.get("artists") or []}
            if before - after != {artist_id} or len(after - before) != 1:
                return None
            candidates.update(after - before)
        if len(candidates) != 1:
            return None
        key = candidates.pop()
        if not key or key in directory.primary:
            return None
        remote = self._navidrome_call(credential, "getArtist", {"id": key})["artist"]
        expected = valid_mbid(directory.artists[artist_id].get("musicBrainzId"))
        if remote.get("id") != key or (expected and valid_mbid(remote.get("musicBrainzId")) != expected):
            return None
        return remote

    def refresh_navidrome_artist(self, artist_id):
        directory = self.navidrome_directory
        if directory is None or artist_id not in directory.artists:
            raise ValueError("Select a connected Navidrome artist")
        credential = self._read_thumbnail_credential()
        old = directory.artists[artist_id]
        previous_id = remote_id = old.get("navidrome_id") or artist_id
        try:
            try:
                remote = self._navidrome_call(credential, "getArtist", {"id": remote_id})["artist"]
            except NavidromeNotFound:
                remote = self._rediscover_navidrome_artist(credential, directory, artist_id)
                if not remote:
                    raise NavidromeNotFound()
                remote_id = remote["id"]
                LOGGER.info("Navidrome artist refresh resolved a changed ID through imported track credits")
        except NavidromeNotFound:
            LOGGER.info("Navidrome artist refresh could not resolve the missing artist ID")
            raise ValueError("Navidrome no longer has this artist ID. Refresh the library to update its credits.") from None
        except (requests.RequestException, KeyError, TypeError, AttributeError, ValueError) as exc:
            LOGGER.warning("Navidrome artist request failed (%s)", type(exc).__name__)
            raise ValueError("Navidrome artist request failed. Check Connections.") from None
        if not isinstance(remote, dict) or remote.get("id") != remote_id or not str(remote.get("name") or "").strip():
            raise ValueError("Navidrome returned an incomplete or different artist. Try refreshing the library.")
        try:
            info = self._navidrome_call(credential, "getArtistInfo2",
                {"id": remote_id, "count": "0", "includeNotPresent": "false"}).get("artistInfo2") or {}
        except (requests.RequestException, ValueError):
            info = {}
        biography = " ".join(unescape(re.sub(r"<[^>]+>", " ", str(info.get("biography") or ""))).split())
        mbid = (valid_mbid(remote.get("musicBrainzId")) or valid_mbid(info.get("musicBrainzId"))
                or valid_mbid(old.get("musicBrainzId")) or "")
        item = dict(old, name=remote["name"], musicBrainzId=mbid, navidrome_id=remote_id,
                    sortName=remote.get("sortName") or remote["name"],
                    coverArt=remote.get("coverArt") or (old.get("coverArt", "") if remote_id == previous_id else ""))
        # Fetch fresh pixels only as a selectable candidate. Keep the current
        # portrait, banner and any in-progress adjustments in place.
        candidates = []
        if item["coverArt"]:
            try:
                response = self._navidrome_cover_response(credential, item["coverArt"], 0)
                if response.status_code == 200 and 0 < len(response.content) <= 8 * 1024 * 1024:
                    candidates = self._artist_candidates([ArtistImage.read("Navidrome portrait", response.content)])
            except (OSError, ValueError, Image.DecompressionBombError, requests.RequestException):
                pass
        with closing(self.connect()) as db, db:
            db.execute("SELECT pg_advisory_xact_lock(741520205)")
            if self.navidrome_directory is not directory:
                raise ValueError("The library changed. Refresh this artist again.")
            updated = db.execute("""UPDATE artists SET artist_name=?,musicbrainz_artistid=?,navidrome_sort_name=?,
                          navidrome_cover=?,navidrome_artist_id=? WHERE artist_key=?""",
                       (item["name"], mbid, item["sortName"], item["coverArt"], remote_id, artist_id))
            if updated.rowcount != 1:
                raise ValueError("The library changed. Refresh this artist again.")
            if biography:
                self._save_artist_profile(artist_id, dict(lookup_name=item["name"], biography=biography,
                    musicbrainz_id=mbid, source="Navidrome"), connection=db)
        directory.artists[artist_id] = item
        with self.lock:
            self.metadata_cache.pop(artist_id, None)
            self.portrait_cache.pop(artist_id, None)
        return dict(name=item["name"], mbid=mbid, biography=biography, candidates=candidates)

    def search_artist(self, artist_id: str) -> dict[str, object]:
        settings = self.artist_art_settings
        query = self.artist_query(artist_id)
        with closing(self._connect_artist_catalog()) as db:
            artist_row, _aliases = self._artist_identity_rows(db, artist_id, require_eligible=True)
        found, warnings = discover_artist_images(
            query["search_name"], query["search_mbid"], self.credentials, enabled=self.artist_sources,
        )
        if "navidrome" in self.artist_sources:
            try:
                navidrome = self._navidrome_thumbnail_path(
                    artist_row, ARTIST_SEARCH_NAVIDROME_VARIANT,
                )
                if navidrome is None:
                    remote = self._navidrome_artist(artist_row["artist_key"], query["search_name"])
                    credential_path = self.credentials / "navidrome.json"
                    if remote is not None and credential_path.is_file():
                        credential = json.loads(credential_path.read_text(encoding="utf-8"))
                        navidrome = self._cache_navidrome_thumbnail(
                            artist_row,
                            credential,
                            remote,
                            size=0,
                            variant=ARTIST_SEARCH_NAVIDROME_VARIANT,
                        )
                if navidrome is not None:
                    found.append(ArtistImage.read("Navidrome portrait", navidrome))
            except (OSError, ValueError, KeyError, TypeError, Image.DecompressionBombError, requests.RequestException) as error:
                warnings.append(f"Navidrome: request failed ({type(error).__name__})")
        ranked = order_artist_images(
            found, rank=bool(settings["rank_native_resolution"]), group=bool(settings["group_duplicates"]),
        )
        return {
            "candidates": self._artist_candidates(ranked), "warnings": warnings,
            "page_sizes": {"artist": settings["portrait_limit"], "banner": settings["banner_limit"]},
        }

    def _artist_candidates(self, ranked):
        candidates = []
        for art in ranked:
            image = self.image(art.data)
            if image is None:
                continue
            data = art.data.read_bytes() if isinstance(art.data, Path) else art.data
            candidates.append({
                "source": art.source, "kind": art.kind, "acceptable": True,
                "name": art.label, "width": art.width, "height": art.height,
                "bytes": len(data), "digest": sha256(data).hexdigest(),
                "image": image, "other_sources": sorted(art.providers - {art.source}),
            })
        return candidates
