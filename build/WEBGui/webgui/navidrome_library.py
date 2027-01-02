"""Navidrome supplies the directory. Only track/album evidence goes to local matching."""
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from hashlib import sha256
from io import BytesIO
import json
import os
import logging
import re
import threading
import time
from typing import NamedTuple

import splined as core
from PIL import Image, ImageChops, ImageOps

from . import database, library
from .comp_report_policy import artist_names_compatible
from .navidrome_api import LiveSongError, Navidrome, song_record
from .setup import settings


def _review_title(title):
    # A trailing version can suggest a cover, never certify the recording.
    return library.song_title(re.sub(r"\s*(?:\([^()]+\)|\[[^\[\]]+\])\s*$", "", title))


def _symbol_title(title):
    """Pair a standalone peace sign and letter O for cover review only."""
    token = re.search(r"(?<!\w)(☮[\ufe0e\ufe0f]?|[oO])(?!\w)", title)
    if token:
        before = library.song_title(title[:token.start()])
        after = library.song_title(title[token.end():])
        if before and after:
            return before, after, token[0].startswith("☮")


def _credit_text(text):
    return tuple(part.strip().casefold() for part in re.split(r"[;•\\]+|//", text or "") if part.strip())


def _distinct_front(path, raw):
    from .catalog import Catalog
    from splined_scan import _distinct_comp_artwork
    covers = list(Catalog._comp_cover_entries(path.parent, fresh=True))
    return (not Catalog.comp_album_front(path.parent, raw, sha256(raw).hexdigest(), entries=covers)
            and _distinct_comp_artwork(BytesIO(raw), path.parent, "cover"))


def _same_artwork(front, reference):
    """Accept identical pixels or the exact standard embedding of the reference."""
    from . import imaging
    if front == reference:
        return True
    with Image.open(BytesIO(front)) as actual, Image.open(BytesIO(reference)) as original:
        if actual.size == original.size:
            left = ImageOps.exif_transpose(actual).convert("RGBA")
            right = ImageOps.exif_transpose(original).convert("RGBA")
            if left.size == right.size and not ImageChops.difference(left, right).getbbox(alpha_only=False):
                return True
        if actual.width != actual.height:
            return False
        # Reproduce the existing transformation at the observed size. Never
        # change the configured output size or accept a perceptual near match.
        thumbnail = imaging.prepare_embedded_thumbnail(original, actual.width)
        return front == imaging.encode(thumbnail, "jpeg")


class _CompSong(NamedTuple):
    identity: tuple[str, frozenset[str]]
    review_title: str
    recording: str
    artist_key: str


class Directory:
    def __init__(self, cfg, metadata, tracks, *, conflicting_credits=()):
        self.scope = cfg["navidrome"]
        self.music = Path(cfg["music"])
        self.artists = metadata["artists"]
        self.fingerprint = metadata.get("fingerprint") or sha256(
            json.dumps([metadata["sha256"], cfg["comp_folder"]]).encode()).hexdigest()
        self.appearances = defaultdict(lambda: defaultdict(list))
        self.owned = defaultdict(set)
        self.album_credits = defaultdict(set)
        self.comp_folder = cfg["comp_folder"]
        self.song_keys = defaultdict(set)
        # Preserve the distinct Navidrome artist rows. Only matching uses
        # shared artist identifiers that the server already supplied.
        self.identities = {k: library.mbid(v.get("musicBrainzId") or "") or k
                           for k, v in self.artists.items()}
        self.albums = {}
        self.track_locations = {}
        self.comp = set()
        self.primary = set()
        credit_ids = defaultdict(set)
        pending = defaultdict(set)
        self.comp_song = {}
        for t in tracks:
            self.track_locations[t.source_track] = (t.album_key, t.path)
            data = json.loads(t.participants)
            roles = data["roles"]
            primary = data.get("artist_id")
            if not primary or primary not in self.artists or t.credits != [c["id"] for c in roles["artist"]]:
                raise ValueError("Invalid Navidrome track credits")
            # Some servers supply the artist MBID only on song credits.
            # Never assign a multi-artist tag to one of its participants.
            for credit in roles["artist"]:
                key = credit["id"]
                if self.identities.get(key) != key:
                    continue
                values = [credit.get("mbzArtistId")]
                if len(t.credits) == 1 and key == primary:
                    values.append(data.get("mbz_artist_id"))
                for value in values:
                    if isinstance(value, str) and (mbid := library.mbid(value)):
                        credit_ids[key].add(mbid)
            self.primary.add(primary)
            if t.song_key:
                self.song_keys[_review_title(t.title)].add(t.song_key)
            owners = roles.get("albumartist") or []
            owner = data.get("album_artist_id") or (owners[0]["id"] if owners else "")
            if not owner or owner not in self.artists:
                raise ValueError("Navidrome album owner missing from the selected library")
            if t.album_key not in self.albums:
                self.albums[t.album_key] = (owner, t, data)
            # A guest can occur in both role lists on one track. Only the
            # primary album artist owns the album and its artist art folder.
            self.owned[owner].add(t.album_key)
            for ref in [*owners, {"id": owner}]:
                if ref["id"] not in self.artists:
                    raise ValueError("Unknown Navidrome album credit")
                self.album_credits[ref["id"]].add(t.album_key)
            for credit in t.credits:
                if credit not in self.artists:
                    raise ValueError("Unknown Navidrome track credit")
                self.appearances[credit][t.album_key].append(t.path)
            if t.compilation:
                self.comp.add(t.album_key)
        # Resolve once after seeing the whole import, so conflicting credits
        # cannot join distinct artist rows or depend on track order.
        self.conflicting_credits = set(conflicting_credits)
        for key, ids in credit_ids.items():
            if len(ids) > 1:
                self.conflicting_credits.add(key)
            elif key not in self.conflicting_credits:
                self.identities[key] = next(iter(ids))
        review_targets = defaultdict(set)
        self.title_reviews = defaultdict(dict)
        for t in tracks:
            if t.compilation and t.song_key and not t.release_id:
                song = self._song_identity(t)
                pending[song].add(t.source_track)
                if variant := _symbol_title(t.title):
                    before, after, symbol = variant
                    review_targets[before, after, not symbol, song[1]].add(t.source_track)
                self.comp_song[t.source_track] = _CompSong(
                    song, _review_title(t.title), t.recording,
                    self._linked_artist_key(json.loads(t.participants), t.artist) if len(t.credits) == 1 else "",
                )
        # Artist albums can supply several songs. A verified embedded cover
        # can only supply the same song and artist credits in another COMP.
        self.comp_by_song = pending
        self.comp_by_album = defaultdict(set)
        for t in tracks:
            if t.song_key and (not t.compilation or t.release_id):
                identity = self._song_identity(t)
                keys = pending.get(identity)
                if keys and (not t.compilation or self._collection(
                        t.path, self.albums[t.album_key][0], {self.identities[c] for c in t.credits})):
                    self.comp_by_album[t.album_key].update(keys)
                # Keep title suggestions out of exact song keys and album preferences.
                if (review_targets and not t.compilation and t.release_id
                        and self.identities[self.albums[t.album_key][0]] in identity[1]
                        and (variant := _symbol_title(t.title))):
                    for target in review_targets.get((*variant, identity[1]), ()):
                        self.title_reviews[target][t.source_track] = t.song_key
        self.updated = ""
        self.restoring_artwork = False

    def _song_identity(self, track):
        return library.song_title(track.title), frozenset(self.identities[c] for c in track.credits)

    def _linked_artist_key(self, data, track_artist):
        """Only a single track credit can supply the catalog Artist focus."""
        credits = data.get("roles", {}).get("artist", [])
        if len(credits) != 1:
            return ""
        credit = credits[0]
        key = credit["id"]
        if key != data.get("artist_id"):
            return ""
        artist = self.artists.get(key)
        if not artist or not artist_names_compatible(track_artist, artist["name"]):
            return ""
        mbid = library.mbid(artist.get("musicBrainzId") or "")
        if not mbid:
            return ""
        for value in (credit.get("mbzArtistId"), data.get("mbz_artist_id")):
            if value and (not isinstance(value, str) or library.mbid(value) != mbid):
                return ""
        if credit.get("name") and not artist_names_compatible(credit["name"], artist["name"]):
            return ""
        return key

    def comp_artist_mbid(self, album_id, key, track):
        """A scoped search hint only. Never confer Recording or write authority."""
        song = self.comp_song.get(key)
        if not song or not song.artist_key or not self.contains_track(album_id, key, str(track.path)):
            return ""
        artist = self.artists[song.artist_key]
        mbid = self.identities[song.artist_key]
        if (not song.recording or song.recording != library.mbid(track.recording_mbid or "")
                or song.identity[0] != library.song_title(track.title)
                or mbid != library.mbid(track.artist_mbid or "")
                or not artist_names_compatible(track.artist, artist["name"])):
            return ""
        return mbid

    def _collection(self, path, owner, artists):
        return (self.identities.get(owner) in artists
                and not (self.comp_folder and Path(path).is_relative_to(self.comp_folder)))

    def identity(self, artist_id):
        item = self.artists[artist_id]
        owned = self.owned.get(artist_id, set())
        path = next((self.music / self.albums[k][1].path for k in sorted(owned - self.comp)), None)
        artist = dict(artist_key=artist_id, selection_id=artist_id, artist_name=item["name"],
                      musicbrainz_artistid=item.get("musicBrainzId", ""), status="unprocessed",
                      primary_path=str(path.parent.parent) if path else "", album_count=len(owned))
        aliases = [{**artist, "art004_album_key": k} for k in sorted(owned)] or [artist]
        return artist, aliases

    def contains_track(self, album_id, key, path):
        """An older artwork refresh could add a second, path-keyed workspace row."""
        location = self.track_locations.get(key)
        return bool(location and location[0] == album_id and str(self.music / location[1]) == path)

    def appearance(self, artist_id):
        paths = self.appearances.get(artist_id, {})
        featured = (set(paths) | self.album_credits.get(artist_id, set())) - self.owned.get(artist_id, set())
        return dict(album_keys=set(paths) | featured, song_paths=paths, comp_statuses={},
                    featured_album_keys=featured)

    def album_row(self, key):
        _, track, _ = self.albums[key]
        return dict(album_key=key, path=(self.music / track.path).parent,
                    musicbrainz_albumid=track.release_id)

    def matching_artists(self, keys, matches):
        for key in keys:
            artist = self.artists[key]
            if not matches or matches(artist["name"]) or matches(artist.get("sortName")):
                yield key, artist

    def album_matches(self, matches):
        keys = {key for key, (_, track, _) in self.albums.items() if matches(track.album)}
        for key, _ in self.matching_artists(self.album_credits.keys() | self.appearances.keys(), matches):
            keys.update(self.album_credits.get(key, ()))
            keys.update(self.appearances.get(key, ()))
        return keys

    def listing(self, catalog, matches):
        result = []
        for key, artist in self.matching_artists(self.primary, matches):
            name = artist["name"]
            result.append(dict(id=key, identity=key, identity_aliases=[], name=name,
                               albums=len(self.owned.get(key, set())),
                               roles=artist["roles"], status="unprocessed",
                               portrait=catalog.artist_thumbnail_url(key), projection_pending=self.restoring_artwork))
        return sorted(result, key=lambda row: (row["name"].casefold(), row["id"])), len(self.primary)

    def matches_import(self, track, row):
        return not self._identity_mismatch(track, row)

    def _identity_mismatch(self, track, row):
        from .backend.splined_compilation_authority_policy import _mbids
        data = json.loads(row["participants"])
        artists = _mbids(data.get("mbz_artist_id"))
        # Some imports carry the MBID only on the linked artist. A complete
        # single credit must still agree with the actual file's Artist tag.
        if not artists and getattr(track, "artist_mbid", ""):
            key = self._linked_artist_key(data, row["artist"])
            if key and _mbids(track.artist_mbid) != {self.identities[key]}:
                return "linked-artist"
        if library.song_title(track.title or "") != library.song_title(row["title"]):
            return "title"
        if row["recording"] and row["recording"] != str(track.recording_mbid or "").lower():
            return "recording"
        if artists:
            if artists != _mbids(getattr(track, "artist_mbid", "")):
                return "artist-id"
        elif _credit_text(track.artist) != _credit_text(row["artist"]):
            return "artist-credit"
        return ""

    def _report_target_valid(self, row):
        """Apply the destination checks before offering a local match, including counts."""
        from .backend.splined_compilation_authority_policy import manual_track_eligible
        try:
            path = library.media({"music": self.music}, row["path"])
            if not self.contains_track(row["album_key"], row["source_track"], str(path)):
                reason = "location"
            else:
                track = core.read_track(path)
                reason = self._identity_mismatch(track, row)
                if not manual_track_eligible(track)[0]:
                    reason = "album-id"
        except (OSError, ValueError, core.SplinedError):
            reason = "unreadable"
        if reason:
            core.debug_log(f"comp.local.excluded track={row['source_track']!r} reason={reason}")
        return not reason

    @staticmethod
    def _song_sources(connection, keys, exclude_album=""):
        return connection.raw.execute("""
            SELECT s.*, a.release_mbid AS saved_release, a.outcome, a.source_kind,
                   a.artist_mbid AS saved_artists, a.recording_mbid AS saved_recording,
                   CASE WHEN a.outcome IN ('embedded-existing','embedded-replaced')
                        AND a.source_kind <> 'operator-accepted-existing-artwork'
                        AND (s.recording='' OR lower(a.recording_mbid)=s.recording)
                        THEN a.artwork_sha256 END AS artwork_sha256
            FROM public.tracks s
            LEFT JOIN splined_workspace.tracks t ON t.track_key=s.source_track
            LEFT JOIN splined_workspace.compilation_track_artwork a ON a.track_path=t.path
            WHERE s.song_key=ANY(%s) AND s.album_key<>%s
            ORDER BY s.compilation, s.album_key, s.path
        """, (sorted(keys), exclude_album)).fetchall()

    def _checked_song_path(self, row, credits):
        """Require the physical file to confirm every imported credit, including guests."""
        from .backend.splined_compilation_authority_policy import _mbids
        try:
            path = library.media({"music": self.music}, row["path"])
            if not self.contains_track(row["album_key"], row["source_track"], str(path)):
                return None
            track = core.read_track(path)
        except (OSError, ValueError, core.SplinedError):
            return None
        if (not self.matches_import(track, row) or _mbids(track.artist_mbid) != credits
                or library.mbid(track.recording_mbid or "") != row["recording"]
                or (track.album_mbid and library.mbid(track.album_mbid) != row["release_id"])):
            return None
        return path

    def _local_front_matches(self, rows, targets):
        """Corroborate a pending front against independent evidence for this song only.

        Results belong to this scan. Never add them to the completion ledger or use
        one pending picture to validate another, even within the same report.
        """
        from .backend.splined_compilation_authority_policy import _mbids
        from .catalog import embedded_track_artwork_bytes
        wanted = {(song.identity, song.recording) for k in targets
                  if (song := self.comp_song.get(k)) and song.recording}
        groups = defaultdict(list)
        for row in rows:
            if not row["recording"]:
                continue
            data = json.loads(row["participants"])
            roles = data["roles"]["artist"]
            credits = frozenset(self.identities[c["id"]] for c in roles)
            song = (library.song_title(row["title"]), credits)
            if ((song, row["recording"]) not in wanted or not credits
                    or data.get("artist_id") not in {c["id"] for c in roles}
                    or len(roles) != len(credits)
                    or not all(library.mbid(c) for c in credits)
                    or any(c.get("mbzArtistId") and _mbids(c["mbzArtistId"]) != {self.identities[c["id"]]}
                           for c in roles)):
                continue
            groups[song, row["recording"]].append(row)
        result = {}
        for ((_, credits), recording), group in groups.items():
            destinations = [r for r in group if r["source_track"] in targets]
            pending = [r for r in group if r["source_track"] in self.comp_song and not r["outcome"]
                       and any(d["album_key"] != r["album_key"] for d in destinations)]
            if not pending:
                continue
            references = []
            for row in group:
                if row["release_id"] and self._collection(
                        row["path"], self.albums[row["album_key"]][0], credits):
                    references.append(dict(row, compilation=0))
                elif (row["compilation"] and row["artwork_sha256"]
                      and row["source_kind"] != "navidrome-existing-artwork"
                      and library.mbid(row["saved_recording"] or "") == recording
                      and _mbids(row["saved_artists"]) == credits):
                    references.append(row)
            if not references:
                continue
            checked = {r["source_track"] for r in destinations if self._checked_song_path(r, credits)}
            if not checked:
                continue
            evidence = []
            for ref in references:
                try:
                    path = self._checked_song_path(ref, credits)
                    if not path:
                        continue
                    if not ref["compilation"]:
                        album, = self.local_covers(None, self.music, "", "", matches=[ref])
                        if album["cover_path"]:
                            evidence.append((ref["album_key"], Path(album["cover_path"]).read_bytes()))
                    else:
                        raw = embedded_track_artwork_bytes(path, strict=True)
                        if (raw and sha256(raw).hexdigest() == ref["artwork_sha256"]
                                and _distinct_front(path, raw)):
                            evidence.append((ref["album_key"], raw))
                except (OSError, ValueError, core.SplinedError, Image.DecompressionBombError):
                    continue
            if not evidence:
                continue
            for row in pending:
                keys = {k for k in checked if self.track_locations[k][0] != row["album_key"]}
                if not keys:
                    continue
                try:
                    path = self._checked_song_path(row, credits)
                    raw = embedded_track_artwork_bytes(path, strict=True) if path else None
                    if raw and _distinct_front(path, raw) and any(
                            album != row["album_key"] and _same_artwork(raw, image) for album, image in evidence):
                        result[row["source_track"]] = dict(row, artwork_sha256=sha256(raw).hexdigest(),
                                                          corroborated_keys=sorted(keys))
                except (OSError, ValueError, core.SplinedError, Image.DecompressionBombError):
                    continue
        return result

    def report_song_keys(self, targets):
        keys = {key for k in targets if (song := self.comp_song.get(k))
                for key in self.song_keys[song.review_title]}
        for target in targets:
            keys.update(self.title_reviews.get(target, {}).values())
        return keys

    def report_sources(self, connection, targets, *, check_targets=False):
        """One indexed read. Check each matching destination at most once per scan."""
        wanted = {song.identity for k in targets if (song := self.comp_song.get(k))}
        keys = self.report_song_keys(targets)
        reviews = defaultdict(set)
        for target in targets:
            for source in self.title_reviews.get(target, {}):
                reviews[source].add(target)
        if not keys:
            return
        rows = self._song_sources(connection, keys)
        additional = self._local_front_matches(rows, targets)
        destinations = {r["source_track"]: r for r in rows if r["source_track"] in targets}
        checked = {}

        def confirmed(matches):
            if not check_targets:
                return matches
            for key in matches:
                if key not in checked:
                    core._check_request_cancelled()
                    checked[key] = key in destinations and self._report_target_valid(destinations[key])
            return {key for key in matches if checked[key]}

        missing = verified = 0
        for source in rows:
            source = additional.get(source["source_track"], source)
            if related := confirmed(reviews.get(source["source_track"], set())):
                yield dict(source, related="title variant"), related
            data = json.loads(source["participants"])
            credits = frozenset(self.identities[c["id"]] for c in data["roles"]["artist"])
            song = (library.song_title(source["title"]), credits)
            if song not in wanted:
                continue
            matched = {k for k in self.comp_by_song[song] if k in targets
                       and self.track_locations[k][0] != source["album_key"]}
            if source.get("corroborated_keys"):
                matched.intersection_update(source["corroborated_keys"])
            if not matched:
                continue
            if source["compilation"]:
                if source["release_id"] and self._collection(source["path"], data.get("album_artist_id"), credits):
                    source = dict(source, compilation=0)
                elif len(source["artwork_sha256"] or "") != 64:
                    missing += 1
                    continue
                else:
                    verified += 1
            if confirmed_keys := confirmed(matched):
                yield source, confirmed_keys
        if missing or verified:
            core.debug_log(f"comp.local.sources indexed_comp={verified + missing} "
                           f"eligible_evidence={verified} no_eligible_evidence={missing} "
                           f"corroborated={len(additional)}")

    def _destination(self, connection, relative):
        return connection.raw.execute(
            "SELECT title, artist, recording, album_key, participants, song_key, source_track FROM public.tracks "
            "WHERE path=%s AND compilation=1", (relative,)
        ).fetchone()

    def song_matches(self, connection, track, *, review=False):
        """Look up this song, with artist albums before saved COMP fronts."""
        dest = self._destination(connection, Path(track.path).relative_to(self.music).as_posix())
        if not dest:
            return None
        meta = json.loads(dest["participants"])
        key = dest["song_key"]
        if not key:
            return None
        # Check the target against its own import. A different source recording
        # is fine, but never use another file's identity to bless a retagged one.
        if reason := self._identity_mismatch(track, dest):
            core.debug_log(f"comp.local.excluded track={dest['source_track']!r} reason={reason}")
            return []
        title = library.song_title(dest["title"])
        credits = {self.identities[c["id"]] for c in meta["roles"]["artist"]}
        keys = self.song_keys.get(_review_title(dest["title"]), {key})
        reviews = self.title_reviews.get(dest["source_track"], {}) if review else {}
        if reviews:
            keys = keys.union(reviews.values())
        rows = self._song_sources(connection, keys, "" if review else dest["album_key"])
        additional = self._local_front_matches(rows, {dest["source_track"]}) if review else {}
        albums, collections, verified, related = [], [], [], []
        for row in rows:
            if row["album_key"] == dest["album_key"]:
                continue
            row = additional.get(row["source_track"], row)
            source = json.loads(row["participants"])
            artists = {self.identities[c["id"]] for c in source["roles"]["artist"]}
            same_title = library.song_title(row["title"]) == title
            same_credits = credits == artists
            # A single artist's retrospective may carry Navidrome's generic
            # compilation flag. Never treat a curated or V/A cover as theirs.
            collection = (row["compilation"] and row["release_id"]
                          and self._collection(row["path"], source.get("album_artist_id"), artists))
            if row["compilation"] and not collection:
                if same_credits and same_title:
                    eligible = len(row["artwork_sha256"] or "") == 64
                    core.debug_log(f"comp.local.source track={row['source_track']!r} eligible_evidence={eligible}")
                    if eligible:
                        verified.append(row)
                continue
            if collection:
                row = dict(row, compilation=0)
            if same_title and same_credits:
                (collections if collection else albums).append(row)
            elif row["source_track"] in reviews and same_credits:
                related.append(dict(row, related="title variant"))
            elif review and ((same_title and credits < artists)
                             or (same_credits and _review_title(row["title"]) == title)):
                related.append(dict(row, related="extra credits" if same_title else "alternate version"))
        if not review:
            return (albums or collections) + verified
        related.sort(key=lambda r: r["related"] != "extra credits")
        return albums + collections + verified + related

    def corroborates(self, connection, track, read_front):
        rows = self.song_matches(connection, track) or []
        albums = {s["album_key"] for s in rows if not s["compilation"]}
        if albums:
            return len(albums) == 1
        # COMP-only evidence must still be present and byte-for-byte verified.
        if len({s["artwork_sha256"] for s in rows}) != 1:
            return False
        for s in rows:
            try:
                front = read_front(library.media({"music": self.music}, s["path"]), strict=True)
                if front and sha256(front).hexdigest() == s["artwork_sha256"]:
                    return True
            except (ValueError, OSError):
                continue
        return False

    def local_covers(self, connection, target, recording, release, *, matches=None):
        relative = target.relative_to(self.music).as_posix()
        by_song = matches is not None
        if matches is None:
            # If title or artist evidence is incomplete, try exact recording evidence.
            matches = connection.raw.execute("""
                SELECT DISTINCT ON (s.album_key) s.* FROM public.tracks d
                JOIN public.tracks s ON s.recording=d.recording AND s.compilation=0
                WHERE d.path=%s AND d.compilation=1 AND d.recording<>''
                  AND s.album_key<>d.album_key
                  AND EXISTS (SELECT 1 FROM public.credits a JOIN public.credits b
                    ON a.artist_id=b.artist_id WHERE a.path=d.path AND b.path=s.path)
                ORDER BY s.album_key,s.path""", (relative,))
            matches = [s for s in matches if not recording or s["recording"] == recording]
        results, seen = [], set()
        for source in matches:
            if source["album_key"] in seen:
                continue
            path = library.media({"music": self.music}, source["path"])
            if not path.is_file():
                continue
            if source["compilation"]:
                if release and source["saved_release"] != release:
                    continue
                credits = json.loads(source["participants"])["roles"]["artist"]
                song = (library.song_title(source["title"]), frozenset(self.identities[c["id"]] for c in credits))
                keys = self.comp_by_song.get(song, ())
                results.append(dict(track_path=str(path), track_title=source["title"],
                    track_artist=source["artist"], album_path=str(path.parent), album_name=source["album"],
                    album_artist=source["artist"], musicbrainz_albumid=source["saved_release"] or "",
                    source_album_key=source["album_key"], source_track_key=source["source_track"],
                    corroborated=bool(source.get("corroborated_keys")),
                    match_keys=source.get("corroborated_keys") or sorted(
                        k for k in keys if self.track_locations[k][0] != source["album_key"]),
                    embedded_track=True, artwork_sha256=source["artwork_sha256"], comp_match="navidrome"))
                continue
            if release and source["release_id"] != release:
                continue
            if source.get("related") == "title variant":
                try:
                    track = core.read_track(path)
                except core.SplinedError:
                    continue
                if (not self.matches_import(track, source)
                        or (track.album_mbid and library.mbid(track.album_mbid) != source["release_id"])):
                    continue
            # The import describes the songs. Artwork can be added or converted
            # between imports, so look in this specific album folder now.
            folder = Path(source["path"]).parent
            cover = None
            try:
                with os.scandir(path.parent) as files:
                    names = [f.name for f in files if f.name.casefold() in library.COVERS
                             and f.is_file(follow_symlinks=False)]
            except OSError:
                names = []
            for name in sorted(names, key=lambda n: (library.COVERS.index(n.casefold()), n != n.casefold(), n)):
                try:
                    candidate = library.media({"music": self.music}, (folder / name).as_posix())
                    if candidate.parent == path.parent and candidate.is_file():
                        cover = candidate
                        break
                except (ValueError, OSError):
                    continue
            seen.add(source["album_key"])
            related = source.get("related", "")
            exact = by_song and not related
            metadata = json.loads(source["participants"])
            results.append(dict(track_path=str(path), track_title=source["title"],
                track_artist=source["artist"], album_path=str(path.parent), album_name=source["album"],
                album_artist=metadata.get("album_artist") or source["artist"],
                source_album_key=source["album_key"], year=str(metadata.get("date") or "")[:4],
                match_keys=sorted(self.comp_by_album.get(source["album_key"], ())) if exact else [],
                musicbrainz_albumid=source["release_id"],
                musicbrainz_releasegroupid=metadata.get("mbz_release_group_id") or "",
                cover_path=str(cover) if cover else "",
                embedded_track=not cover, kind="artist-album-cover-title" if related else "artist-album-cover",
                related=related, comp_match="navidrome" if exact else ""))
        return results

    def publish(self, db, tracks):
        # The UI's existing artwork operations use scoped album and file rows.
        # Keep their mutable state on repeated imports. Don't reuse standalone data.
        db.execute("SELECT pg_advisory_xact_lock(741520205)")
        db.execute("""CREATE TABLE IF NOT EXISTS public.navidrome_import (
            singleton BOOLEAN PRIMARY KEY CHECK(singleton), scope TEXT NOT NULL,
            music TEXT NOT NULL, fingerprint TEXT NOT NULL, refreshed TIMESTAMPTZ NOT NULL)""")
        old = db.execute("SELECT * FROM public.navidrome_import").fetchone()
        if old and (old["scope"] != self.scope or old["music"] != str(self.music)):
            raise ValueError("Choose a fresh workspace for a different Navidrome library")
        if not old and db.execute("""SELECT EXISTS(SELECT FROM splined_workspace.albums)
            OR EXISTS(SELECT FROM public.tracks) AS used""").fetchone()["used"]:
            raise ValueError("Start a fresh v4 workspace before connecting Navidrome")
        if old and old["fingerprint"] == self.fingerprint and db.execute(
                "SELECT count(*) AS n FROM public.tracks").fetchone()["n"] == len(tracks):
            self.updated = old["refreshed"].isoformat()
            return
        if db.execute("""SELECT EXISTS(SELECT FROM splined_workspace.web_jobs WHERE kind<>'index'
                AND state IN ('queued','running','waiting','paused','staged')) AS busy""").fetchone()["busy"]:
            raise ValueError("Finish pending work before refreshing the Navidrome library")
        now = datetime.now(timezone.utc).isoformat()
        db.execute("SET LOCAL search_path=splined_workspace,public")
        with db.cursor() as cur:
            for table in ("artists", "albums", "tracks"):
                cur.execute(f"CREATE TEMP TABLE nd_{table} (LIKE {table} INCLUDING DEFAULTS) ON COMMIT DROP")
            counts = defaultdict(int)
            for t in tracks:
                counts[t.album_key] += 1
            with cur.copy("""COPY nd_artists(artist_key,artist_name,musicbrainz_artistid,primary_path,
                    album_count,created_at,updated_at,last_seen_at,splined_version,
                    navidrome_sort_name,navidrome_roles,navidrome_cover) FROM STDIN""") as copy:
                for key in self.album_credits.keys() | self.appearances.keys() | self.primary:
                    item = self.artists[key]
                    artist, _ = self.identity(key)
                    copy.write_row((key, item["name"], artist["musicbrainz_artistid"], artist["primary_path"],
                                    artist["album_count"], now, now, now, core.VERSION,
                                    item.get("sortName", ""), item["roles"], item.get("coverArt", "")))
            with cur.copy("""COPY nd_albums(album_key,artist_key,album_name,musicbrainz_albumid,
                    musicbrainz_releasegroupid,release_year,compilation,path,representative_file,
                    tag_signature,track_count,cover_found,cover_path,created_at,updated_at,
                    last_seen_at,splined_version) FROM STDIN""") as copy:
                for key, (owner, t, data) in self.albums.items():
                    file = self.music / t.path
                    copy.write_row((key, owner, t.album, t.release_id, data.get("mbz_release_group_id") or "",
                                    str(data.get("date") or "")[:4], int(key in self.comp), str(file.parent),
                                    str(file), t.source_track, counts[key], int(bool(t.cover)),
                                    str(self.music / t.cover) if t.cover else "", now, now, now, core.VERSION))
            with cur.copy("""COPY nd_tracks(track_key,album_key,path,title,artist_name,
                    musicbrainz_recordingid,musicbrainz_artistid,file_size,file_mtime_ns,
                    updated_at,splined_version) FROM STDIN""") as copy:
                for t in tracks:
                    data = json.loads(t.participants)
                    copy.write_row((t.source_track, t.album_key, str(self.music / t.path), t.title,
                                    t.artist, t.recording, data.get("mbz_artist_id") or "",
                                    data.get("size") or 0, 0, now, core.VERSION))
            for table, key, fields in (
                ("artists", "artist_key", "artist_name musicbrainz_artistid primary_path album_count navidrome_sort_name navidrome_roles navidrome_cover navidrome_artist_id"),
                ("albums", "album_key", "artist_key album_name musicbrainz_albumid musicbrainz_releasegroupid release_year compilation path representative_file tag_signature track_count cover_found cover_path"),
                ("tracks", "track_key", "album_key path title artist_name musicbrainz_recordingid musicbrainz_artistid file_size"),
            ):
                update = ", ".join(f"{f}=excluded.{f}" for f in fields.split())
                cur.execute(f"INSERT INTO {table} SELECT * FROM nd_{table} ON CONFLICT({key}) DO UPDATE SET {update}, updated_at=excluded.updated_at")
            # Retire the temporary provider mapping when the full inventory
            # adopts the new ID. Carry forward only unambiguous, absent settings.
            for table in ("artist_search_queries", "artist_profiles"):
                cur.execute(f"""
                    UPDATE {table} p SET artist_key=changed.new_key
                    FROM (
                        SELECT min(a.artist_key) AS old_key, n.artist_key AS new_key
                        FROM artists a JOIN nd_artists n ON n.artist_key=a.navidrome_artist_id
                        WHERE a.artist_key<>n.artist_key
                          AND NOT EXISTS (SELECT FROM nd_artists x WHERE x.artist_key=a.artist_key)
                        GROUP BY n.artist_key HAVING count(*)=1
                    ) changed
                    WHERE p.artist_key=changed.old_key
                      AND NOT EXISTS (SELECT FROM {table} saved WHERE saved.artist_key=changed.new_key)
                """)
            for table, key in (("tracks", "track_key"), ("albums", "album_key"), ("artists", "artist_key")):
                cur.execute(f"DELETE FROM {table} t WHERE NOT EXISTS (SELECT 1 FROM nd_{table} n WHERE n.{key}=t.{key})")
        db.execute("""UPDATE catalog_index_state SET active_generation_id=%s,
                      catalog_state='ready',updated_at=now() WHERE singleton""", (self.fingerprint,))
        db.execute("SET LOCAL search_path=public")
        database.refresh(db, tracks)
        db.execute("""INSERT INTO navidrome_import VALUES (true,%s,%s,%s,%s)
                      ON CONFLICT(singleton) DO UPDATE SET fingerprint=excluded.fingerprint,
                      refreshed=excluded.refreshed""", (self.scope, str(self.music), self.fingerprint, now))
        self.updated = now


class _LiveSongs(Directory):
    """Operation-scoped Navidrome rows. Only completion evidence comes from SPLINED."""

    def __init__(self, cfg, artists, tracks, conflicting_credits):
        # A partial artist response cannot clear an already known ambiguity.
        super().__init__(cfg, {"artists": artists, "sha256": ""}, tracks,
                         conflicting_credits=conflicting_credits)
        self.rows = {t.path: vars(t) for t in tracks}

    def _destination(self, connection, relative):
        row = self.rows.get(relative)
        return row if row and row["compilation"] else None

    def song_credit_names(self, track, participants):
        """Names for remote artwork suggestions only, after matches_import."""
        from .backend.splined_compilation_authority_policy import _mbids
        roles = participants["roles"]["artist"]
        if len(roles) < 2 or roles[0]["id"] != participants.get("artist_id"):
            return ()
        ids = {self.identities[c["id"]] for c in roles}
        names = tuple((c.get("name") or "").strip() for c in roles)
        if (len(ids) != len(roles) or not all(names)
                or len(set(map(library.song_title, names))) != len(roles)
                or any(c["id"] in self.conflicting_credits for c in roles)
                or any(c.get("mbzArtistId") and _mbids(c["mbzArtistId"]) != {self.identities[c["id"]]}
                       for c in roles)):
            return ()
        # Reject a conflicting artist link even if the display names match.
        known = {value for value in ids if library.mbid(value)}
        tagged = _mbids(track.artist_mbid)
        if tagged and (len(tagged) != len(roles) or not known.issubset(tagged)):
            return ()
        return names

    def saved_fronts(self, connection, track, recording, title):
        """Keep recording and ISRC review scoped to files returned by Navidrome."""
        target = self._destination(connection, Path(track.path).relative_to(self.music).as_posix())
        if not target or target["song_key"]:
            return []
        paths = [str(self.music / row["path"]) for row in self.rows.values() if row["compilation"]]
        same_title = [str(self.music / row["path"]) for row in self.rows.values()
                      if title and row["title"].casefold() == title.casefold()]
        return connection.raw.execute("""
            SELECT track_path, recording_mbid, artist_mbid, release_mbid, artwork_sha256, source_kind
            FROM splined_workspace.compilation_track_artwork
            WHERE outcome IN ('embedded-replaced','embedded-existing') AND track_path=ANY(%s)
              AND (lower(recording_mbid)=%s OR track_path=ANY(%s))
            ORDER BY (lower(recording_mbid)=%s) DESC, applied_at DESC, track_path
        """, (paths, recording, same_title, recording)).fetchall()

    def _song_sources(self, connection, keys, exclude_album=""):
        rows = [r for r in self.rows.values() if r["song_key"] in keys and r["album_key"] != exclude_album]
        paths = [str(self.music / r["path"]) for r in rows if r["compilation"]]
        saved = {r["track_path"]: r for r in connection.raw.execute("""
            SELECT track_path, release_mbid AS saved_release, outcome, source_kind,
                   artist_mbid AS saved_artists, recording_mbid AS saved_recording, artwork_sha256
            FROM splined_workspace.compilation_track_artwork WHERE track_path=ANY(%s)
        """, (paths,))} if paths else {}
        results = []
        for row in sorted(rows, key=lambda r: (r["compilation"], r["album_key"], r["path"])):
            evidence = saved.get(str(self.music / row["path"]), {})
            valid = (evidence.get("outcome") in ("embedded-existing", "embedded-replaced")
                     and evidence["source_kind"] != "operator-accepted-existing-artwork"
                     and (not row["recording"] or row["recording"] == (evidence["saved_recording"] or "").lower()))
            results.append(dict(
                row, outcome=evidence.get("outcome"), source_kind=evidence.get("source_kind"),
                saved_release=evidence.get("saved_release"), saved_artists=evidence.get("saved_artists"),
                saved_recording=evidence.get("saved_recording"),
                artwork_sha256=evidence["artwork_sha256"] if valid else None))
        return results


def _target_credits(live, keys):
    return {artist for key in keys for artist in live.rows[live.track_locations[key][1]]["credits"]}


def _batch_directory(client, cfg, index, keys, batch):
    """Reuse the live credit index, never an approval, file check or saved front."""
    now = time.monotonic()
    connection = sha256(json.dumps(client.credential, sort_keys=True).encode()).digest()
    if (batch.get("index") is not index or now >= batch.get("expires", 0)
            or batch.get("connection") != connection):
        batch.clear()
        batch.update(index=index, connection=connection, expires=now + 120)

    # A scan can introduce credit conflicts even on unrelated songs. If a
    # generation cannot be identified, keep doing a full live lookup.
    try:
        status = client.status()
        stamp = (status["lastScan"], status["count"]) if not status["scanning"] and status.get("lastScan") else None
    except (AttributeError, KeyError, TypeError, ValueError):
        stamp = None
    live = batch.pop("directory", None)
    previous = batch.get("stamp")
    batch["stamp"] = stamp
    if (not live or not stamp or stamp != previous or not keys.issubset(live.comp_song)
            or any(live.track_locations[k] != index.track_locations.get(k) for k in keys)
            or batch.get("credits") != _target_credits(live, keys)):
        return None
    # Recheck every destination and every possible source of evidence, even
    # when the offer was corroborated by a third track or is a title variant.
    possible = live.report_song_keys(keys)
    ids = keys | {r["source_track"] for r in live.rows.values() if r["song_key"] in possible}
    if len(ids) > 50:
        return None
    for row in client.comp_songs(ids, index.identities, core._check_request_cancelled,
                                 batch=batch, targets_only=True):
        track = library.track_record(cfg, row["path"], song_record(row))
        if live.rows.get(track.path) != vars(track):
            return None
    return live


def comp_directory(catalog, keys, *, batch=None):
    index = catalog.navidrome_directory
    if not index or not catalog.navidrome_connected:
        return index
    keys = set(keys)
    cfg = {"music": index.music, "comp_folder": index.comp_folder, "navidrome": index.scope}
    artists, tracks, paths = {}, {}, set()
    started = time.monotonic()
    try:
        client = Navidrome(catalog, cfg)
        if batch is not None:
            live = _batch_directory(client, cfg, index, keys, batch)
            if live:
                batch["directory"] = live
                core.debug_log(f"comp.local.navidrome revalidated targets={len(keys)} "
                               f"elapsed_ms={round((time.monotonic() - started) * 1000)}")
                return live
        for row in client.comp_songs(keys, index.identities, core._check_request_cancelled,
                                     **({"batch": batch} if batch is not None else {})):
            key = row["id"]
            if key in tracks:
                continue
            if key in keys and index.track_locations.get(key) != (f'nd:{index.scope}:{row["albumId"]}', row["path"]):
                raise ValueError("Navidrome target changed")
            if row["path"] in paths:
                raise ValueError("Ambiguous track")
            if Path(row["path"]).suffix.lower() not in library.FORMATS:
                continue
            # Keep the full credit set (including conflicts on other songs).
            # Only open files for matches, through the existing mapped-path checks.
            rel = row["path"]
            if (not rel or ":" in rel or "\\" in rel or Path(rel).anchor or ".." in Path(rel).parts
                    or Path(rel).as_posix() != rel):
                raise ValueError("Invalid track path")
            record = song_record(row)
            for credit in [*row["participants"]["artist"], *row["participants"].get("albumartist", []),
                           {"id": row["artistId"], "name": row["artist"]},
                           {"id": row["albumArtistId"], "name": row.get("albumArtist")}]:
                artist = credit["id"]
                artists.setdefault(artist, index.artists.get(artist) or {"name": credit.get("name") or ""})
            tracks[key] = library.track_record(cfg, rel, record)
            paths.add(row["path"])
        if not keys.issubset(tracks):
            raise ValueError("Navidrome track unavailable")
        live = _LiveSongs(cfg, artists, list(tracks.values()), index.conflicting_credits)
        if batch is not None and batch.get("stamp") and len(tracks) <= 5000:
            batch["directory"] = live
            batch["credits"] = _target_credits(live, keys)
        core.debug_log(f"comp.local.navidrome live targets={len(keys)} relevant_songs={len(tracks)} "
                       f"elapsed_ms={round((time.monotonic() - started) * 1000)}")
        return live
    except (AttributeError, KeyError, TypeError, OSError, ValueError) as error:
        if batch is not None:
            batch.clear()
        detail = (f"stage={error.stage} http={error.status} reason={error.reason}"
                  if isinstance(error, LiveSongError) else "stage=directory")
        core.debug_log(f"comp.local.navidrome unavailable targets={len(keys)} error={type(error).__name__} "
                       f"{detail} elapsed_ms={round((time.monotonic() - started) * 1000)}")
        raise ValueError("Live Navidrome song search unavailable. Check the connection and refresh the library.") from None


def saved_directory(db, cfg):
    """Reopen the last committed directory, even while Navidrome is offline."""
    if not db.execute("SELECT to_regclass('public.navidrome_import') AS id").fetchone()["id"]:
        return None
    saved = db.execute("SELECT * FROM public.navidrome_import").fetchone()
    if not saved or saved["scope"] != cfg["navidrome"] or saved["music"] != str(Path(cfg["music"])):
        return None
    artists = {row["artist_key"]: dict(name=row["artist_name"], musicBrainzId=row["musicbrainz_artistid"],
                sortName=row["navidrome_sort_name"], roles=row["navidrome_roles"], coverArt=row["navidrome_cover"],
                navidrome_id=row["navidrome_artist_id"])
               for row in db.execute("""SELECT artist_key,artist_name,musicbrainz_artistid,navidrome_sort_name,
                    navidrome_roles,navidrome_cover,navidrome_artist_id FROM splined_workspace.artists""")}
    tracks = []
    for row in db.execute("SELECT * FROM public.tracks ORDER BY source_track"):
        credits = [c["id"] for c in json.loads(row["participants"])["roles"]["artist"]]
        tracks.append(library.Track(**row, credits=credits))
    if not tracks:
        return None
    directory = Directory(cfg, {"artists": artists, "fingerprint": saved["fingerprint"]}, tracks)
    directory.updated = saved["refreshed"].isoformat()
    return directory, len(tracks)


SCAN_MINUTES = (0, 30, 60, 360, 1440)


class Imports:
    def __init__(self, storage, context):
        self.storage = storage
        self.context = context
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.message = ""

    def _install(self, catalog, directory, count):
        catalog.appearance_cache.clear()
        catalog.metadata_cache.clear()
        catalog.portrait_cache.clear()
        # The browser can show the directory immediately and retry its
        # existing artist-list request while old evidence is being repaired.
        directory.restoring_artwork = True
        catalog.navidrome_directory = directory
        self.message = f"Navidrome · {count} tracks · {directory.updated}"

    def _restore_artwork(self, directory):
        # Manual refresh can already hold the processing lock. Release the
        # import lock before taking it here on the background worker.
        try:
            service = self.context.require()
            if service.catalog.navidrome_directory is directory:
                service.reconcile_navidrome_artwork(
                    lambda: self.stop.is_set() or service.catalog.navidrome_directory is not directory
                )
        except Exception as exc:
            logging.getLogger(__name__).warning("Artwork verification deferred (%s)", type(exc).__name__)
        finally:
            directory.restoring_artwork = False

    def restore(self):
        with self.lock:
            cfg = settings(self.storage)
            catalog = self.context.require().catalog
            if catalog.music != Path(cfg["music"]):
                raise ValueError("The Navidrome mapping must match the WebGUI music folder")
            with database.connect(self.storage) as db:
                database.assert_owner(db, cfg["installation"])
                previous = saved_directory(db, cfg)
            if previous:
                self._install(catalog, *previous)
        if previous:
            self._restore_artwork(previous[0])
        return bool(previous)

    def schedule(self, minutes=None):
        if not self.context.navidrome_connected:
            return {"available": False}
        if minutes is not None and (type(minutes) is not int or minutes not in SCAN_MINUTES):
            raise ValueError("Choose a Navidrome scan schedule")
        cfg = settings(self.storage)
        try:
            Navidrome(self.context.require().catalog, cfg).check()
        except (ValueError, PermissionError):
            if minutes is not None:
                raise
            return {"available": False}
        with database.connect(self.storage) as db:
            database.assert_owner(db, cfg["installation"])
            if minutes is None:
                row = db.execute("SELECT minutes FROM splined_workspace.navidrome_schedule").fetchone()
                return {"available": True, "minutes": row["minutes"]}
            db.execute("""UPDATE splined_workspace.navidrome_schedule SET minutes=%s,
                next_scan=CASE WHEN %s=0 THEN NULL ELSE now() END""", (minutes, minutes))
        self.wake.set()
        return {"available": True, "minutes": minutes}

    def claim_scan(self):
        with database.connect(self.storage) as db:
            database.assert_owner(db, settings(self.storage)["installation"])
            return bool(db.execute("""UPDATE splined_workspace.navidrome_schedule
                SET next_scan=now()+make_interval(mins => minutes)
                WHERE minutes>0 AND next_scan<=now() RETURNING minutes""").fetchone())

    def refresh(self, *, manual=False, scan=False):
        with self.lock:
            cfg = settings(self.storage)
            connected = cfg.get("navidrome_api", False)
            if connected != self.context.navidrome_connected:
                raise ValueError("Reopen WebGUI after changing the library source")
            if not connected:
                if not manual:
                    return
                directory = None
                tracks = library.index(self.storage, cfg)
            else:
                catalog = self.context.require().catalog
                if catalog.music != Path(cfg["music"]):
                    raise ValueError("The Navidrome mapping must match the WebGUI music folder")
                if self.storage.root.is_relative_to(catalog.music) or catalog.music.is_relative_to(self.storage.root):
                    raise ValueError("Keep music and setup directories separate")
                api = Navidrome(catalog, cfg)
                if scan:
                    api.scan(self.stop)
                metadata, tracks = api.read(self.stop)
                directory = Directory(cfg, metadata, tracks)
                if self.stop.is_set() or catalog is not self.context.require().catalog:
                    raise ValueError("Workspace changed during import")
            with database.connect(self.storage) as db:
                database.assert_owner(db, cfg["installation"])
                if directory:
                    directory.publish(db, tracks)
                else:
                    database.refresh(db, tracks)
            if directory:
                self._install(catalog, directory, len(tracks))
        if directory:
            self._restore_artwork(directory)
        return len(tracks)

    def run(self):
        try:
            self.restore()
        except Exception as exc:
            self.message = f"Navidrome directory unavailable ({type(exc).__name__})"
        while not self.stop.is_set():
            self.wake.clear()
            try:
                due = self.claim_scan()
                if due or self.context.require().catalog.navidrome_directory is None:
                    self.refresh(scan=due)
            except Exception as exc:
                self.message = f"Navidrome import deferred ({type(exc).__name__}). Previous data retained."
                logging.getLogger(__name__).warning(self.message)
            self.wake.wait(60)
