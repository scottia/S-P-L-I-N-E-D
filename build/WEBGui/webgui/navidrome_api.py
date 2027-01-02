"""Read the mapped Navidrome library directly, without a host export."""
from hashlib import sha256
import json
from pathlib import Path
import time

import requests
from requests import Session

from . import library
from .navidrome_inventory import inventory, libraries


class LiveSongError(ValueError):
    """Safe diagnostic fields only. Never include authentication or response text."""

    def __init__(self, stage, status, reason):
        super().__init__("Live Navidrome COMP search unavailable. Check Connections.")
        self.stage, self.status, self.reason = stage, status, reason


class Navidrome:
    def __init__(self, catalog, cfg):
        self.catalog = catalog
        self.cfg = cfg
        self.library_id = int(cfg["navidrome"].rsplit(":", 1)[-1])
        self.credential = catalog._read_thumbnail_credential()
        self.base = str(self.credential.get("server_url", "")).rstrip("/")

    def call(self, method, **params):
        try:
            return self.catalog._navidrome_call(self.credential, method, params)
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            # Authenticated URLs and response bodies must never reach logs.
            raise ValueError(f"Navidrome {method} unavailable. Check Connections.") from None

    def check(self):
        if self.library_id not in libraries(self.call):
            raise ValueError("Navidrome library unavailable for this account")
        if self.credential.get("auth_method") == "api_key" or not all(
                self.credential.get(k) for k in ("username", "password")):
            raise ValueError("Navidrome file paths require a saved username and password")

    def status(self):
        return self.call("getScanStatus")["scanStatus"]

    def scan(self, stop):
        self.check()
        state = self.status()
        if not state["scanning"]:
            state = self.call("startScan")["scanStatus"]
        deadline = time.monotonic() + 1800
        while state["scanning"]:
            if stop.wait(3) or time.monotonic() >= deadline:
                raise ValueError("Navidrome scan did not finish")
            state = self.status()

    def _login(self, session):
        response = session.post(self.base + "/auth/login", timeout=15, allow_redirects=False,
            json={k: self.credential[k] for k in ("username", "password")})
        if response.status_code != 200 or not (token := response.json().get("token")):
            raise LiveSongError("login", response.status_code, "rejected")
        session.headers["X-ND-Authorization"] = "Bearer " + token

    def comp_songs(self, keys, identities, check, *, batch=None, targets_only=False):
        """Read selected songs, then songs by their live credits, without an import."""
        with Session() as session:
            stage, status = "login", 0
            reused = bool(batch and batch.get("authorization"))

            def selected(field, values):
                nonlocal stage, status, reused
                # Repeated REST filters avoid long URLs for large reports.
                ids = sorted(values)
                for start in range(0, len(ids), 50):
                    group = ids[start:start + 50]
                    offset, total = 0, None
                    while total is None or offset < total:
                        check()
                        stage, status = field, 0
                        params = {"library_id": self.library_id, field: group, "_start": offset,
                                  "_end": offset + 500, "_sort": "id", "_order": "ASC"}
                        response = session.get(self.base + "/api/song", allow_redirects=False, timeout=45, params=params)
                        if response.status_code in (401, 403) and reused:
                            reused = False
                            check()
                            session.headers.pop("X-ND-Authorization", None)
                            self._login(session)
                            batch["authorization"] = session.headers.get("X-ND-Authorization")
                            response = session.get(self.base + "/api/song", allow_redirects=False, timeout=45, params=params)
                        status = response.status_code
                        check()
                        if response.status_code != 200:
                            raise ValueError()
                        count = int(response.headers["X-Total-Count"])
                        rows = response.json()
                        if (not isinstance(rows, list) or count < 0 or (not rows and count)
                                or (field == "id" and count > len(group))
                                or len(rows) > min(500, count - offset) or total not in (None, count)):
                            raise ValueError()
                        total = count
                        for row in rows:
                            if row["libraryId"] != self.library_id or (field == "id" and row["id"] not in group):
                                raise ValueError()
                            if not row.get("missing"):
                                yield row
                        offset += len(rows)

            try:
                check()
                if reused:
                    session.headers["X-ND-Authorization"] = batch["authorization"]
                else:
                    self._login(session)
                targets = {r["id"]: r for r in selected("id", keys)}
                if targets.keys() != keys:
                    raise ValueError()
                if batch is not None:
                    batch["authorization"] = session.headers.get("X-ND-Authorization")
                if targets_only:
                    yield from targets.values()
                    return
                artists = {c["id"] for r in targets.values() for c in r["participants"]["artist"]}
                # An incomplete credit cannot form a song key. The primary
                # artist can still locate files for the existing ISRC check.
                artists.update(r["artistId"] for r in targets.values() if not r["participants"]["artist"])
                # Keep aliases that the library already links to the same Artist ID.
                linked = {identities.get(k) for k in artists}
                artists.update(k for k, v in identities.items() if v in linked)
                yield from targets.values()
                for row in selected("artists_id", artists):
                    if row["id"] not in keys and any(c["id"] in artists for c in row["participants"]["artist"]):
                        yield row
            except LiveSongError:
                raise
            except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError) as error:
                raise LiveSongError(stage, status, type(error).__name__) from None

    def songs(self, stop, page_size=500):
        # Subsonic song.path can be a synthetic display path. The native song
        # endpoint supplies the real library-relative path and ordered credits.
        with Session() as session:
            try:
                self._login(session)
                offset, total = 0, None
                while total is None or offset < total:
                    if stop.is_set():
                        raise ValueError()
                    response = session.get(self.base + "/api/song", allow_redirects=False, timeout=45,
                        params={"library_id": self.library_id, "_start": offset, "_end": offset + page_size,
                                "_sort": "id", "_order": "ASC"})
                    if response.status_code != 200:
                        raise ValueError()
                    count = int(response.headers["X-Total-Count"])
                    rows = response.json()
                    if (not isinstance(rows, list) or not rows or count <= 0 or
                            (total is not None and total != count) or
                            len(rows) > min(page_size, count - offset)):
                        raise ValueError()
                    total = count
                    for row in rows:
                        if row["libraryId"] != self.library_id:
                            raise ValueError()
                        yield row
                    offset += len(rows)
            except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError):
                raise ValueError("Incomplete Navidrome song inventory. Check the saved connection and library.") from None

    def read(self, stop):
        self.check()
        before = self.status()
        if before["scanning"]:
            raise ValueError("Wait for Navidrome to finish scanning")
        artists = inventory(self.call, self.library_id)
        tracks, ids, paths, covers = [], set(), set(), {}
        digest = sha256()
        digest.update(json.dumps(artists, sort_keys=True).encode())
        for row in self.songs(stop):
            if row.get("missing"):
                continue
            rel = row["path"]
            if Path(rel).suffix.lower() not in library.FORMATS:
                continue
            if row["id"] in ids or rel in paths:
                raise ValueError("Duplicate Navidrome song or path")
            ids.add(row["id"])
            paths.add(rel)
            item = song_record(row)
            track = library.read_track(self.cfg, rel, item, covers=covers)
            tracks.append(track)
            digest.update(json.dumps(track.row()).encode())
        after = self.status()
        if (not tracks or after["scanning"] or before.get("lastScan") != after.get("lastScan")
                or before.get("count") != after.get("count") or self.library_id not in libraries(self.call)):
            raise ValueError("Navidrome inventory changed or was incomplete")
        return {"artists": artists, "sha256": digest.hexdigest()}, tracks


def song_record(row):
    # Retain the relationships supplied by Navidrome. Don't copy playback,
    # lyrics, user annotations, server paths or unfiltered tags.
    roles = {role: [{k: credit[k] for k in ("id", "name", "subRole", "mbzArtistId") if k in credit}
                    for credit in credits] for role, credits in row["participants"].items()}
    participants = dict(roles=roles, artist_id=row["artistId"], album_artist_id=row["albumArtistId"],
                        album_artist=row.get("albumArtist", ""), disc=row.get("discNumber", 0),
                        track=row.get("trackNumber", 0), date=row.get("date") or row.get("year"),
                        genre=row.get("genre", ""), size=row.get("size", 0), duration=row.get("duration"),
                        mbz_artist_id=row.get("mbzArtistId", ""), mbz_album_artist_id=row.get("mbzAlbumArtistId", ""),
                        mbz_release_group_id=row.get("mbzReleaseGroupId", ""),
                        mbz_release_track_id=row.get("mbzReleaseTrackId", ""))
    return dict(album_id=row["albumId"], track_id=row["id"], artist=row["artist"],
                album=row["album"], title=row["title"], recording=row.get("mbzRecordingID", ""),
                release_id=row.get("mbzAlbumId", ""), compilation=bool(row.get("compilation")),
                credits=[c["id"] for c in roles["artist"]], participants=participants)
