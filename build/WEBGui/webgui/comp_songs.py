"""Selected-track cover suggestions, never Recording or Release authority."""
import math
import re
from urllib.parse import urlsplit

import requests
import splined as core

from . import library, provider_requests


_pauses = provider_requests.Backoff()
_version = re.compile(r"(?i)\s*(?:\(|\[| - | – | — )[^()\[\]]*?\b(?:live|mix|remix|edit|demo|"
                      r"re-?recorded|remaster(?:ed)?|mono|stereo|version)\b.*$")


def _name(value):
    if isinstance(value, dict):
        value = value.get("name")
    return value.strip() if isinstance(value, str) else ""


def _seconds(value):
    try:
        n = float(value)
        return n if math.isfinite(n) and n > 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def _read(http, source, url, **params):
    core._check_request_cancelled()
    _pauses.check(source)
    response = http.get(url, params=params, allow_redirects=False)
    core._check_request_cancelled()
    if delay := provider_requests.retry_after(response):
        _pauses.defer(source, delay, "Provider pause")
    core.debug_log(f"comp.song source={source} status={response.status_code}")
    if response.status_code != 200:
        raise ValueError("Song metadata unavailable")
    result = response.json()
    if not isinstance(result, dict) or result.get("error"):
        raise ValueError("Invalid song metadata")
    return result


def _matches(track, artist, song):
    norm = library.song_title
    return (norm(artist) and norm(track.artist) == norm(artist) and norm(_version.sub("", track.title))
            and norm(_version.sub("", track.title)) == norm(_version.sub("", song)))


def _group(row, album, owner, song):
    # Presentation only. A provider may omit type, genre or album artist.
    tags = " ".join([album, _name(row.get("primaryGenreName")), _name(row.get("collectionType"))])
    if re.search(r"\b(soundtrack|ost|motion picture score)\b", tags, re.I):
        return "Soundtracks"
    if library.song_title(owner) in {"various", "variousartists", "va"}:
        return "Various Artists"
    if (row.get("isCompilation") is True or re.search(
            r"\b(live|compilation|anthology|greatest hits|best of|collection)\b", tags, re.I)
            or re.search(r"(?i)(?:\(|\[| - )live\b", song)):
        return "Live / Compilations"
    return "Artist Releases"


def album_choices(items):
    """One bounded list across manual market searches. Keep distinct editions."""
    groups = ("Artist Releases", "Soundtracks", "Various Artists", "Live / Compilations")
    ordered = sorted(items, key=lambda a: (groups.index(a["group"]), a["rank"]))
    choices = {}
    for item in ordered:
        choices.setdefault(item["album_key"], item)
        if len(choices) == 50:
            break
    return list(choices.values())


def collections(rows, track, duration, market):
    """Keep every distinct collection for the song, even those with no picture."""
    ranked = []
    for row in rows[:50]:
        if not isinstance(row, dict) or row.get("kind", "song") != "song":
            continue
        artist, song = _name(row.get("artistName")), _name(row.get("trackName"))
        album, key = _name(row.get("collectionName")), str(row.get("collectionId", ""))
        if not album or not _matches(track, artist, song):
            continue
        owner = _name(row.get("collectionArtistName")) or artist
        if not key.isdecimal():
            key = library.song_title(owner + " " + album)
        url = _name(row.get("artworkUrl100"))
        try:
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not (parsed.hostname or "").endswith(".mzstatic.com")
                    or parsed.username is not None or parsed.port not in (None, 443)):
                url = ""
        except ValueError:
            url = ""
        alternate = library.song_title(song) != library.song_title(track.title)
        actual, expected = _seconds(row.get("trackTimeMillis")), _seconds(duration)
        delta = actual / 1000 - expected if actual and expected else None
        different = delta is not None and abs(delta) > 3
        labels = [market, song]
        if alternate:
            labels.append("Alternate version")
        if different:
            labels.append(f"{delta:+.1f}s · review")
        rank = 1 if delta is None else 2 if different else 0
        label = dict(title=album, artist=owner, edition=" · ".join(labels), album_key="itunes:" + key,
                     group=_group(row, album, owner, song), rank=(rank, alternate, not url))
        ranked.append(dict(label, ref=core.Ref("itunes", key, core.itunes_artwork_url(url))))
    return [(choice.pop("ref"), choice) for choice in album_choices(ranked)]


def find(runtime, http, track, duration, sources, market, *, retry=False):
    if market not in ("US", "NL") or not track.title or not track.artist:
        return [], None
    # Only broaden an explicit retry, using the edition suffix already
    # recognized by the matcher. Rank against the unchanged original title.
    title = (_version.sub("", track.title).strip() or track.title) if retry else track.title
    if retry:
        core.debug_log(f"comp.song retry market={market} base_title={title != track.title}")
    if "itunes" in sources:
        try:
            body = _read(http, "itunes", "https://itunes.apple.com/search", term=f"{track.artist} {title}",
                         media="music", entity="song", country=market, limit=50)
            rows = body.get("results", [])
            hits = collections(rows, track, duration, market) if isinstance(rows, list) else []
            if hits:
                return hits, None
        except (OSError, ValueError, requests.RequestException, core.SplinedError):
            core.debug_log("comp.song itunes unavailable")
    if "lastfm" in sources and market == "US":
        try:
            path = core.credential_file(runtime.config_file, runtime.cfg, "lastfm")
            key = _name(core.load_json(path, "Last.fm").get("api_key"))
            if key:
                body = _read(http, "lastfm", "https://ws.audioscrobbler.com/2.0/", method="track.getInfo",
                             artist=track.artist, track=title, autocorrect=0, api_key=key, format="json")
                item = body.get("track")
                if isinstance(item, dict) and _matches(track, _name(item.get("artist")), _name(item.get("name"))):
                    album = item.get("album")
                    if isinstance(album, dict) and (title := _name(album.get("title"))):
                        owner = _name(album.get("artist")) or track.artist
                        return [], dict(title=title, artist=owner, edition="Last.fm", album_key="lastfm",
                                        group=_group({}, title, owner, track.title), rank=(1, False, True))
        except (OSError, ValueError, requests.RequestException, core.SplinedError):
            core.debug_log("comp.song lastfm unavailable")
    return [], None
