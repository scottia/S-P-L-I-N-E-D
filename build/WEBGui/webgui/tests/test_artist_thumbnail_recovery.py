"""Artist thumbnail lookup remains recoverable and API access stays protected."""

from __future__ import annotations

from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
from hashlib import sha256
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image
import requests

from webgui.catalog import Catalog
from splined_artist_art import saved_package
from webgui.server import create_app


def _png() -> bytes:
    output = BytesIO()
    Image.new("RGB", (12, 12), "teal").save(output, format="PNG")
    return output.getvalue()


class ArtistThumbnailRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.music = self.root / "music"
        self.artist_path = self.music / "Test Artist"
        self.artist_path.mkdir(parents=True)
        self.credentials = self.root / "credentials"
        self.credentials.mkdir()
        self.database = self.root / "catalog.sqlite"
        with closing(sqlite3.connect(self.database)) as database:
            database.execute(
                "CREATE TABLE artists (artist_key TEXT PRIMARY KEY,artist_name TEXT,"
                "musicbrainz_artistid TEXT,primary_path TEXT,status TEXT)"
            )
            database.execute(
                "INSERT INTO artists VALUES (?,?,?,?,?)",
                ("artist-1", "Test Artist", "", str(self.artist_path), "unprocessed"),
            )
            database.execute(
                "CREATE TABLE albums (album_key TEXT PRIMARY KEY,artist_key TEXT,path TEXT)"
            )
            database.execute(
                "INSERT INTO albums VALUES (?,?,?)",
                ("album-1", "artist-1", str(self.artist_path / "Test Album")),
            )
            database.commit()
        self.catalog = Catalog(
            self.music,
            self.database,
            self.root / "artist-art",
            self.credentials,
            cache=self.root / "cache",
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _save_credentials(self) -> None:
        (self.credentials / "navidrome.json").write_text(
            json.dumps(
                {
                    "server_url": "https://navidrome.invalid",
                    "auth_method": "api_key",
                    "api_key": "test-only",
                }
            ),
            encoding="utf-8",
        )

    @staticmethod
    def _directory(name: str = "Test Artist") -> dict:
        return {
            "artists": {
                "index": [
                    {
                        "artist": [
                            {"id": "remote-artist", "name": name, "coverArt": "cover-1"}
                        ]
                    }
                ]
            }
        }

    def test_failed_remote_thumbnail_does_not_hide_later_local_art(self) -> None:
        self._save_credentials()
        remote = {"id": "remote-artist", "name": "Test Artist", "coverArt": "cover-1"}
        with mock.patch.object(
            self.catalog, "_navidrome_artists_by_name", return_value={"testartist": remote}
        ), mock.patch.object(self.catalog, "_cache_navidrome_thumbnail", return_value=None):
            with self.assertRaisesRegex(KeyError, "unavailable"):
                self.catalog.artist_thumbnail("artist-1")

        self.assertNotIn("artist-1", self.catalog.portrait_cache)
        portrait = self.artist_path / "artist.png"
        portrait.write_bytes(_png())
        self.assertEqual(self.catalog.artist_thumbnail("artist-1"), portrait)

    def test_cached_provider_thumbnail_yields_to_external_local_artist_art(self) -> None:
        provider = self.root / "cache" / "navidrome-thumbnails" / "artists" / "provider.png"
        provider.parent.mkdir(parents=True)
        provider.write_bytes(_png())
        identity = self.catalog._artist_portrait_identity(
            {
                "artist_key": "artist-1",
                "artist_name": "Test Artist",
            }
        )
        self.catalog.portrait_cache["artist-1"] = (identity, provider)
        portrait = self.artist_path / "artist.png"
        portrait.write_bytes(_png())

        self.assertEqual(self.catalog.artist_thumbnail("artist-1"), portrait)
        self.assertEqual(self.catalog.portrait_cache["artist-1"][1], portrait)

    def test_persistent_provider_thumbnail_is_bound_to_visible_artist_identity(self) -> None:
        reused_key = "artist-1"
        bette = {
            "artist_key": reused_key,
            "artist_name": "Bette Midler",
        }
        rahman = {
            "artist_key": reused_key,
            "artist_name": "A. R. Rahman",
            "musicbrainz_artistid": "",
            "primary_path": "",
        }
        bette.update({"musicbrainz_artistid": "", "primary_path": ""})
        bette_identity = sha256(
            (reused_key + "\0" + "bettemidler").encode("utf-8")
        ).hexdigest()[:32]
        stale = (
            self.root
            / "cache"
            / "navidrome-thumbnails"
            / "artists"
            / ("web-v1-" + bette_identity + ".png")
        )
        stale.parent.mkdir(parents=True)
        stale.write_bytes(_png())
        self.catalog.portrait_cache[reused_key] = (
            self.catalog._artist_portrait_identity(bette), stale
        )

        self.assertEqual(self.catalog._navidrome_thumbnail_path(bette), stale)
        self.assertIsNone(self.catalog._navidrome_thumbnail_path(rahman))
        self.assertIsNone(self.catalog.artist_thumbnail_path(rahman))
        self.assertNotIn(reused_key, self.catalog.portrait_cache)

    def test_shared_soundtrack_root_artist_art_cannot_cross_artist_identity(self) -> None:
        soundtrack_root = self.music / "[Soundtracks]"
        soundtrack_root.mkdir(parents=True)
        bette = soundtrack_root / "artist.png"
        bette.write_bytes(_png())
        rahman_id = "e0bba708-bdd3-478d-84ea-c706413bedab"
        rahman = {
            "artist_key": "mbid:" + rahman_id,
            "artist_name": "A. R. Rahman",
            "musicbrainz_artistid": rahman_id,
            "primary_path": str(soundtrack_root),
        }

        self.assertIsNone(
            self.catalog.artist_thumbnail_path(rahman),
            "[Soundtracks]/artist.* belongs to no individual projected Artist",
        )

        managed = self.root / "artist-art" / f"artist-mbid-{rahman_id}.png"
        managed.parent.mkdir(parents=True)
        managed.write_bytes(_png())
        self.assertEqual(self.catalog.artist_thumbnail_path(rahman), managed)

    def test_group_mbid_package_outranks_stale_name_package_for_read_and_write(self) -> None:
        soundtrack_root = self.music / "[Soundtracks]"
        album = soundtrack_root / "Slumdog Millionaire"
        album.mkdir(parents=True)
        rahman_id = "e0bba708-bdd3-478d-84ea-c706413bedab"
        canonical = {
            "artist_key": "credit:rahman",
            "artist_name": "A. R. Rahman",
            "musicbrainz_artistid": "",
            "primary_path": "",
        }
        alias = {**canonical, "artist_key": "mbid:" + rahman_id,
                 "musicbrainz_artistid": rahman_id}
        row = {
            "path": str(album),
            "musicbrainz_albumid": "cf1da014-7b14-4ace-b231-271013d04625",
            "musicbrainz_artistid": rahman_id,
        }
        name_hash = sha256(b"a. r. rahman").digest()[:16].hex()
        stale = self.root / "artist-art" / f"artist-name-{name_hash}.png"
        managed = self.root / "artist-art" / f"artist-mbid-{rahman_id}.png"
        stale.parent.mkdir(parents=True)
        stale.write_bytes(_png())
        managed.write_bytes(_png())

        targets = self.catalog._artist_art_targets_for_identity(
            canonical, [canonical, alias], [row],
            allow_managed_without_owned_album=True,
        )

        self.assertEqual(targets[0].stem, f"artist-mbid-{rahman_id}")
        self.assertEqual(saved_package(targets).portrait, managed)

    def test_album_status_finds_differently_named_mbid_alias_folder_art(self) -> None:
        artist_id = "e0bba708-bdd3-478d-84ea-c706413bedab"
        primary_folder = self.music / "Primary Name"
        alias_folder = self.music / "Local Alias"
        primary_album = primary_folder / "Primary Album"
        alias_album = alias_folder / "Alias Album"
        primary_album.mkdir(parents=True)
        alias_album.mkdir(parents=True)
        portrait = alias_folder / "artist.png"
        portrait.write_bytes(_png())
        primary = {
            "artist_key": "primary",
            "artist_name": "Primary Name",
            "musicbrainz_artistid": artist_id,
            "primary_path": str(primary_folder),
        }
        alias = {
            "artist_key": "alias",
            "artist_name": "Local Alias",
            "musicbrainz_artistid": artist_id,
            "primary_path": str(alias_folder),
        }
        rows = [
            {
                "artist_key": "primary", "artist_name": "Primary Name",
                "path": str(primary_album), "musicbrainz_albumid": "release-primary",
                "musicbrainz_artistid": artist_id,
            },
            {
                "artist_key": "alias", "artist_name": "Local Alias",
                "path": str(alias_album), "musicbrainz_albumid": "release-alias",
                "musicbrainz_artistid": artist_id,
            },
        ]
        request_row = {
            **rows[0],
            "art_list_artist_mbid": artist_id,
            "art_list_artist_primary_path": str(primary_folder),
        }

        self.assertEqual(len(Catalog._artist_groups([primary, alias])), 1)
        evidence = self.catalog._album_artist_art_evidence(
            request_row, [primary, alias], rows
        )
        self.assertTrue(evidence["applicable_artist_art"])
        self.assertFalse(evidence["missing_artist_art"])

    def test_direct_artist_folder_still_owns_its_unqualified_package(self) -> None:
        portrait = self.artist_path / "artist.png"
        portrait.write_bytes(_png())
        artist = {
            "artist_key": "artist-1",
            "artist_name": "Test Artist",
            "musicbrainz_artistid": "",
            "primary_path": str(self.artist_path),
        }

        self.assertEqual(self.catalog.artist_thumbnail_path(artist), portrait)

    def test_projected_artist_mbid_still_finds_name_scoped_shared_art(self) -> None:
        artist_name = "Rob Wasserman"
        identity = sha256(artist_name.casefold().encode("utf-8")).digest()[:16].hex()
        portrait = self.root / "artist-art" / f"artist-name-{identity}.png"
        portrait.parent.mkdir(parents=True)
        portrait.write_bytes(_png())
        projected = {
            "artist_key": "credit:rob-wasserman",
            "artist_name": artist_name,
            "musicbrainz_artistid": "e0bba708-bdd3-478d-84ea-c706413bedab",
            "primary_path": "",
        }

        self.assertEqual(self.catalog.artist_thumbnail_path(projected), portrait)

    def test_empty_remote_thumbnail_is_bounded_then_can_recover(self) -> None:
        self._save_credentials()
        remote = {"id": "remote-artist", "name": "Test Artist", "coverArt": "cover-1"}
        cached = self.root / "cache" / "navidrome-thumbnails" / "artists" / "cached.png"
        cached.parent.mkdir(parents=True)
        cached.write_bytes(_png())
        with mock.patch.object(
            self.catalog, "_navidrome_artists_by_name", return_value={"testartist": remote}
        ), mock.patch.object(
            self.catalog, "_cache_navidrome_thumbnail", side_effect=[None, cached]
        ) as download:
            with self.assertRaisesRegex(KeyError, "unavailable"):
                self.catalog.artist_thumbnail("artist-1")
            with self.assertRaisesRegex(KeyError, "unavailable"):
                self.catalog.artist_thumbnail("artist-1")
            self.assertEqual(download.call_count, 1, "retry backoff must suppress repeated downloads")
            self.catalog.portrait_retry_at["artist-1"] = 0
            self.assertEqual(self.catalog.artist_thumbnail("artist-1"), cached)
            self.assertEqual(self.catalog.artist_thumbnail("artist-1"), cached)
        self.assertEqual(download.call_count, 2)
        self.assertEqual(self.catalog.portrait_cache["artist-1"][1], cached)

    def test_active_index_defers_remote_thumbnail_then_reuses_persistent_cache(self) -> None:
        self._save_credentials()
        remote = {"id": "remote-artist", "name": "Test Artist", "coverArt": "cover-1"}
        cached = self.root / "cache" / "navidrome-thumbnails" / "artists" / "cached.png"
        cached.parent.mkdir(parents=True)
        cached.write_bytes(_png())
        with mock.patch.object(
            self.catalog,
            "_navidrome_artists_by_name",
            return_value={"testartist": remote},
        ) as directory, mock.patch.object(
            self.catalog, "_cache_navidrome_thumbnail", return_value=cached
        ) as download, mock.patch.object(
            self.catalog, "index_maintenance_active", return_value=True
        ):
            with self.assertRaisesRegex(KeyError, "paused while indexing"):
                self.catalog.artist_thumbnail("artist-1")
        directory.assert_not_called()
        download.assert_not_called()

        with mock.patch.object(
            self.catalog,
            "_navidrome_artists_by_name",
            return_value={"testartist": remote},
        ), mock.patch.object(
            self.catalog, "_cache_navidrome_thumbnail", return_value=cached
        ) as download, mock.patch.object(
            self.catalog, "index_maintenance_active", return_value=False
        ):
            self.assertEqual(self.catalog.artist_thumbnail("artist-1"), cached)
            self.assertEqual(self.catalog.artist_thumbnail("artist-1"), cached)
        self.assertEqual(download.call_count, 1)
        slots = self.catalog.thumbnail_download_slots
        self.assertTrue(slots.acquire(blocking=False))
        self.assertTrue(slots.acquire(blocking=False))
        self.assertTrue(slots.acquire(blocking=False))
        self.assertFalse(slots.acquire(blocking=False))
        slots.release()
        slots.release()
        slots.release()

    def test_missing_credentials_can_recover_without_restart(self) -> None:
        self.assertEqual(self.catalog._navidrome_artists_by_name(), {})
        self._save_credentials()
        with mock.patch.object(
            self.catalog, "_navidrome_call", return_value=self._directory()
        ) as call:
            result = self.catalog._navidrome_artists_by_name()
        self.assertEqual(result["testartist"]["id"], "remote-artist")
        call.assert_called_once()

    def test_transient_failure_is_bounded_then_can_retry(self) -> None:
        self._save_credentials()
        with mock.patch.object(
            self.catalog,
            "_navidrome_call",
            side_effect=[requests.RequestException("offline"), self._directory()],
        ) as call:
            self.assertEqual(self.catalog._navidrome_artists_by_name(), {})
            self.assertEqual(self.catalog._navidrome_artists_by_name(), {})
            self.assertEqual(call.call_count, 1, "retry backoff must suppress an immediate request loop")
            self.catalog.navidrome_directory_retry_at = 0
            result = self.catalog._navidrome_artists_by_name()
        self.assertEqual(result["testartist"]["id"], "remote-artist")
        self.assertEqual(call.call_count, 2)

    def test_empty_directory_result_can_refresh_later(self) -> None:
        self._save_credentials()
        with mock.patch.object(
            self.catalog,
            "_navidrome_call",
            side_effect=[{"artists": {"index": []}}, self._directory()],
        ) as call:
            self.assertEqual(self.catalog._navidrome_artists_by_name(), {})
            self.assertEqual(self.catalog._navidrome_artists_by_name(), {})
            self.assertEqual(call.call_count, 1)
            self.catalog.navidrome_directory_retry_at = 0
            result = self.catalog._navidrome_artists_by_name()
        self.assertEqual(result["testartist"]["id"], "remote-artist")
        self.assertEqual(call.call_count, 2)


    def test_provider_thumbnail_does_not_count_as_saved_artist_art(self) -> None:
        cached = self.root / "cache" / "provider.png"
        cached.parent.mkdir(exist_ok=True)
        cached.write_bytes(_png())
        self.catalog.artist_art.mkdir()
        with mock.patch.object(self.catalog, "_navidrome_thumbnail_path", return_value=cached):
            self.assertEqual(
                self.catalog.artist_thumbnail("artist-1", include_evidence=True),
                (cached, True),
            )
            banner = self.artist_path / "banner.png"
            banner.write_bytes(_png())
            self.assertEqual(
                self.catalog.artist_thumbnail("artist-1", include_evidence=True),
                (banner, False),
            )
            banner.unlink()
            self.catalog.artist_art.rmdir()
            self.assertEqual(
                self.catalog.artist_thumbnail("artist-1", include_evidence=True),
                (cached, None),
            )


    def test_navidrome_rating_uses_verified_album_and_configured_account(self):
        release = "efcdfdf1-662e-4832-b23a-45a7493544c1"
        row = dict(album_key="album-1", album_name="Test Album", musicbrainz_albumid=release,
                   path=str(self.artist_path / "Test Album"))
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("CREATE TABLE artist_album_appearances (album_key TEXT, navidrome_album_id TEXT)")
            db.commit()
        self.catalog._read_thumbnail_credential = mock.Mock(return_value={"server_url": "https://example.invalid"})
        current = dict(id="remote", musicBrainzId=release, userRating=2)
        changes = []

        def call(account, method, args):
            self.assertEqual(account["server_url"], "https://example.invalid")
            if method == "search3":
                return {"searchResult3": {"album": [current]}}
            if method == "getAlbum":
                return {"album": current}
            self.assertEqual(method, "setRating")
            changes.append(args)
            current["userRating"] = int(args["rating"])
            return {}

        self.catalog._navidrome_call = mock.Mock(side_effect=call)
        self.assertEqual(self.catalog.album_rating(row), {"target": "remote", "rating": 2})
        app = create_app(self.root / "missing.toml", token="", start_worker=False)
        with TestClient(app, raise_server_exceptions=False) as client:
            csrf = client.get("/api/status").json()["csrf"]
            service = SimpleNamespace(catalog=self.catalog, album_row=mock.Mock(return_value=row),
                                      runtime=mock.Mock(), audit=mock.Mock())
            app.state.context.services = service
            body = dict(id="album-1", target="remote", previous=2, rating=5)
            url = "/api/album/rating"
            self.assertEqual(client.post(url, json=body).status_code, 403)
            headers = {"X-SPLINED-CSRF": csrf}
            service.runtime.require_write.side_effect = PermissionError("Read only")
            self.assertEqual(client.post(url, json=body, headers=headers).status_code, 403)
            service.runtime.require_write.side_effect = None
            for invalid in (dict(target="different"), dict(previous=3), dict(rating=True),
                            dict(rating=1.5), dict(rating=6), dict(rating=-1)):
                self.assertEqual(client.post(url, json={**body, **invalid}, headers=headers).status_code, 400)
            self.assertFalse(changes)
            response = client.post(url, json=body, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), {"rating": 5, "target": "remote"})
            self.assertEqual(client.get(url + "?id=album-1").json()["rating"], 5)
            self.assertEqual(changes, [{"id": "remote", "rating": "5"}])
            app.state.context.services = None
        current["musicBrainzId"] = "efcdfdf1-662e-4832-b23a-45a7493544c2"
        with self.assertRaisesRegex(ValueError, "unique Navidrome Album"):
            self.catalog.album_rating(row, change=body)
        self.catalog._navidrome_call.side_effect = requests.Timeout("private-auth-url")
        with self.assertRaisesRegex(ValueError, "Navidrome rating unavailable") as error:
            self.catalog.album_rating(row)
        self.assertNotIn("private-auth-url", str(error.exception))

    def test_comp_rating_without_release_uses_verified_whole_navidrome_album(self):
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("CREATE TABLE artist_album_appearances (album_key TEXT, navidrome_album_id TEXT)")
            db.commit()
        self.catalog._read_thumbnail_credential = mock.Mock(return_value={"server_url": "https://example.invalid"})
        row = dict(album_key="tag:fixture", album_name="Year Collection", musicbrainz_albumid="",
                   path=str(self.music / "Curated" / "Year Collection"))
        remote = dict(id="collection", name="Year Collection", userRating=1,
                      song=[dict(id="track", path="Curated/Year Collection/01.flac")])
        writes = []

        def respond(account, method, params):
            if method == "search3":
                self.assertEqual(params["query"], row["album_name"])
                return {"searchResult3": {"album": [remote]}}
            if method == "getAlbum":
                return {"album": remote}
            self.assertEqual(method, "setRating")
            writes.append(params)
            remote["userRating"] = int(params["rating"])
            return {}

        self.catalog._navidrome_call = mock.Mock(side_effect=respond)
        result = self.catalog.album_rating(row, change=dict(target="collection", previous=1, rating=4))
        self.assertEqual(result, dict(target="collection", rating=4))
        self.assertEqual(writes, [dict(id="collection", rating="4")])

    def test_rating_requires_matching_path_without_release_id(self):
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("CREATE TABLE artist_album_appearances (album_key TEXT, navidrome_album_id TEXT)")
            db.execute("INSERT INTO artist_album_appearances VALUES ('album-1','remote')")
            db.commit()
        self.catalog._read_thumbnail_credential = mock.Mock(return_value={"server_url": "https://example.invalid"})
        row = dict(album_key="album-1", album_name="Test Album", musicbrainz_albumid="",
                   path=str(self.artist_path / "Test Album"))
        album = dict(id="remote", song=[dict(path="Unrelated/Test Album/track.mp3")])
        self.catalog._navidrome_call = mock.Mock(return_value={"album": album})
        with self.assertRaisesRegex(ValueError, "verify"):
            self.catalog.album_rating(row, change=dict(previous=0, rating=4, target="remote"))
        album["song"][0]["path"] = "Test Artist/Test Album/track.mp3"
        self.assertEqual(self.catalog.album_rating(row)["rating"], 0)
        self.assertTrue(all(call.args[1] == "getAlbum" for call in self.catalog._navidrome_call.call_args_list))


class ArtistThumbnailEndpointTests(unittest.TestCase):
    def _app(self, root: Path, *, token: str):
        app = create_app(root / "missing.toml", token=token, start_worker=False)
        catalog = SimpleNamespace(
            artist_thumbnails=mock.Mock(
                return_value=[{"id": "artist-1", "portrait": "/api/artist/thumbnail?id=artist-1"}]
            )
        )
        app.state.context.services = SimpleNamespace(catalog=catalog)
        return app, catalog

    def test_thumbnail_list_endpoint_returns_catalog_projection(self) -> None:
        with TemporaryDirectory() as temporary:
            app, catalog = self._app(Path(temporary), token="")
            with TestClient(app) as client:
                response = client.get("/api/artists/thumbnails")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["id"], "artist-1")
        catalog.artist_thumbnails.assert_called_once_with()

    def test_visible_thumbnail_returns_verified_art_evidence_without_a_second_lookup(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            app, catalog = self._app(root, token="")
            portrait = root / "artist.png"
            catalog.artist_thumbnail = mock.Mock(side_effect=[
                (portrait, False), (portrait, True), KeyError("Index maintenance"),
            ])
            catalog.image = mock.Mock(return_value="/api/image/verified-portrait")
            with TestClient(app) as client:
                evidence = [
                    client.get("/api/artist/thumbnail", params={"id": artist, "evidence": True}).json()
                    for artist in ("present", "missing", "deferred")
                ]
        self.assertEqual(evidence, [
            {"portrait": "/api/image/verified-portrait", "missing_artist_art": False},
            {"portrait": "/api/image/verified-portrait", "missing_artist_art": True},
            {"portrait": "", "missing_artist_art": None},
        ])
        self.assertEqual(catalog.artist_thumbnail.call_count, 3)
        self.assertEqual(catalog.image.call_args_list, [mock.call(portrait)] * 2)

    def test_thumbnail_list_endpoint_requires_authenticated_session(self) -> None:
        with TemporaryDirectory() as temporary:
            app, catalog = self._app(Path(temporary), token="owner-token")
            with TestClient(app) as client:
                response = client.get("/api/artists/thumbnails")
        self.assertEqual(response.status_code, 401)
        catalog.artist_thumbnails.assert_not_called()

    def test_thumbnail_list_endpoint_retains_local_network_restriction(self) -> None:
        with TemporaryDirectory() as temporary:
            app, catalog = self._app(Path(temporary), token="")
            with TestClient(app, base_url="http://pc.invalid") as client:
                response = client.get("/api/artists/thumbnails")
        self.assertEqual(response.status_code, 403)
        catalog.artist_thumbnails.assert_not_called()

    def test_health_endpoint_is_a_database_independent_liveness_probe(self) -> None:
        with TemporaryDirectory() as temporary:
            app, catalog = self._app(Path(temporary), token="owner-token")
            with TestClient(app) as client:
                response = client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "service": "SPLINED WebGUI"})
        self.assertNotIn("splined_session", response.cookies)
        catalog.artist_thumbnails.assert_not_called()


if __name__ == "__main__":
    unittest.main()
