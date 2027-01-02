"""Selected-track cover suggestions, never Recording or Release authority."""
import math
import re
import unicodedata
from urllib.parse import urlsplit

import requests
import splined as core

from . import library, provider_requests


PREVIEW_SIZE = 10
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


_join = re.compile(r"\s*(?:[;,&+•]|(?:and|with|x|featuring|feat|ft)\b\.?)\s*", re.I)
_guests = re.compile(r"\s*[\[(]\s*(?:feat(?:uring)?|ft)\.?\s+([^()\[\]]+)[\])]\s*$", re.I)


def _complete_credit(names, *parts):
    """Consume whole credited names, including bands with punctuation in their names."""
    remaining = sorted((unicodedata.normalize("NFC", n).casefold() for n in names), key=len, reverse=True)
    for part in parts:
        text = unicodedata.normalize("NFC", part).strip().casefold()
        if not text:
            return False
        while text:
            name = next((n for n in remaining if n and text.startswith(n)), None)
            if not name:
                return False
            remaining.remove(name)
            text = text[len(name):]
            if text:
                join = _join.match(text)
                if not join or join.end() == len(text):
                    return False
                text = text[join.end():]
    return not remaining


def _matches(track, artist, song, credits=()):
    norm = library.song_title
    title = norm(_version.sub("", track.title))
    if not title or not norm(artist):
        return False
    if norm(track.artist) == norm(artist) and title == norm(_version.sub("", song)):
        return True
    if not credits:
        return False
    base = _version.sub("", song)
    guests = _guests.search(base)
    if guests and norm(base[:guests.start()]) == title:
        return _complete_credit(credits, artist, guests[1])
    return title == norm(base) and _complete_credit(credits, artist)


def album_group(row, album, owner, song=""):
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


def collections(rows, track, duration, market, *, credits=()):
    """Keep every distinct collection for the song, even those with no picture."""
    ranked = []
    for row in rows[:50]:
        if not isinstance(row, dict) or row.get("kind", "song") != "song":
            continue
        artist, song = _name(row.get("artistName")), _name(row.get("trackName"))
        album, key = _name(row.get("collectionName")), str(row.get("collectionId", ""))
        if not album:
            continue
        exact_credit = _matches(track, artist, song)
        if not exact_credit:
            if credits:
                if not _matches(track, artist, song, credits):
                    continue
            elif not (core.itunes_credit_variant(artist, track.artist) and _matches(track, track.artist, song)):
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
        if not exact_credit:
            labels.append("Credit variant · review")
        if alternate:
            labels.append("Alternate version")
        if different:
            labels.append(f"{delta:+.1f}s · review")
        rank = 1 if delta is None else 2 if different else 0
        single = library.song_title(album) == library.song_title(track.title + " - Single")
        label = dict(title=album, artist=owner, edition=" · ".join(labels), album_key="itunes:" + key,
                     group=album_group(row, album, owner, song), rank=(rank, alternate, not url, not exact_credit, not single))
        ranked.append(dict(label, ref=core.Ref("itunes", key, core.itunes_artwork_url(url))))
    return [(choice.pop("ref"), choice) for choice in album_choices(ranked)]


def find(runtime, http, track, duration, sources, market, *, retry=False, credits=()):
    if market not in ("US", "NL") or not track.title or not track.artist:
        return [], None
    # A manual retry starts with the base title. Always rank against the
    # unchanged original, including version and duration differences.
    title = (_version.sub("", track.title).strip() or track.title) if retry else track.title
    if retry:
        core.debug_log(f"comp.song retry market={market} base_title={title != track.title}")
    # A primary name is only a search term. Require the full credited lineup
    # in the response. Never infer guests from a single artist's display name.
    if len(credits) < 2 or not _complete_credit(credits, track.artist):
        credits = ()
    artist = credits[0] if credits else track.artist
    if "itunes" in sources:
        searches = [dict(term=f"{artist} {title}")]
        if market == "US" and "lastfm" in sources and not retry:
            # An album title alone cannot establish that it contains this
            # song. Try one different song query, then check the same full
            # credits and original title before offering any collections.
            base = _version.sub("", title).strip()
            if base and base != title:
                searches.append(dict(term=f"{artist} {base}"))
            else:
                searches.append(dict(term=title, attribute="songTerm"))
        offers = []
        for index, params in enumerate(searches):
            try:
                step = "Searching iTunes" if index == 0 else "Checking iTunes artist albums"
                core.emit_ui("activity", category="provider", state="start", source="candidates",
                             message=f"{step} {market} · {title}")
                body = _read(http, "itunes", "https://itunes.apple.com/search", **params,
                             media="music", entity="song", country=market, limit=50)
                rows = body.get("results")
                if not isinstance(rows, list):
                    break
                hits = collections(rows, track, duration, market, credits=credits)
                core.debug_log(f"comp.song itunes_rows={len(rows)} joint_credits={len(credits)} "
                               f"matched_collections={len(hits)}")
                offers.extend(dict(label, ref=ref) for ref, label in hits)
                if any(label["group"] == "Artist Releases" for _, label in hits):
                    break
            except (OSError, ValueError, requests.RequestException, core.SplinedError):
                core.debug_log("comp.song itunes unavailable")
                break
        if offers:
            return [(item.pop("ref"), item) for item in album_choices(offers)], None
    if "lastfm" in sources and market == "US":
        try:
            path = core.credential_file(runtime.config_file, runtime.cfg, "lastfm")
            key = _name(core.load_json(path, "Last.fm").get("api_key"))
            if key:
                core.emit_ui("activity", category="provider", state="start", source="candidates",
                             message="Searching Last.fm · " + title)
                body = _read(http, "lastfm", "https://ws.audioscrobbler.com/2.0/", method="track.getInfo",
                             artist=artist, track=title, autocorrect=0, api_key=key, format="json")
                item = body.get("track")
                if isinstance(item, dict) and _matches(track, _name(item.get("artist")), _name(item.get("name")), credits):
                    album = item.get("album")
                    if isinstance(album, dict) and (title := _name(album.get("title"))):
                        owner = _name(album.get("artist")) or track.artist
                        variant = credits and not _matches(track, _name(item.get("artist")), _name(item.get("name")))
                        edition = "Last.fm · Credit variant · review" if variant else "Last.fm"
                        return [], dict(title=title, artist=owner, edition=edition, album_key="lastfm",
                                        group=album_group({}, title, owner, track.title), rank=(1, False, True))
        except (OSError, ValueError, requests.RequestException, core.SplinedError):
            core.debug_log("comp.song lastfm unavailable")
    return [], None
