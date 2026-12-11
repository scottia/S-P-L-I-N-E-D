from __future__ import annotations

from io import BytesIO
from pathlib import Path
import json
import tempfile
import unittest

from PIL import Image

from interaction.artist_search import (
    ArtistImage,
    _allowed_image_url,
    discover_artist_images,
    discover_artist_profile,
    order_artist_images,
)


def _png(color: str) -> bytes:
    output = BytesIO()
    Image.new("RGB", (40, 40), color).save(output, format="PNG")
    return output.getvalue()


class _Response:
    def __init__(self, payload=None, content=b"", status_code=200, text=""):
        self.payload, self.content, self.status_code, self.text = payload, content, status_code, text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise ValueError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


class _Http:
    def __init__(self):
        self.headers = {}
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if url.startswith("https://webservice.fanart.tv/"):
            return _Response({"artistbackground": [{"url": "https://assets.fanart.tv/banner.png"}],
                              "artistthumb": [{"url": "https://assets.fanart.tv/portrait.png"}]})
        if url == "https://api.deezer.com/search/artist":
            return _Response({"data": [
                {"id": 1, "name": "3 Doors Down", "picture_xl": "https://e-cdns-images.dzcdn.net/deezer.jpg"},
                {"id": 2, "name": "Another Artist", "picture_xl": "https://e-cdns-images.dzcdn.net/wrong.jpg"},
            ]})
        if url == "https://itunes.apple.com/search":
            return _Response({"results": [{
                "artistId": 123,
                "artistName": "3 Doors Down",
                "artistLinkUrl": "https://music.apple.com/us/artist/3-doors-down/123",
            }]})
        if url == "https://music.apple.com/us/artist/3-doors-down/123":
            return _Response(text='<meta property="og:image" content="https://is1-ssl.mzstatic.com/image/thumb/Features/portrait.png/1200x630cw.png">')
        if "mzstatic.com" in url:
            return _Response(content=_png("orange"))
        if url.endswith("banner.png"):
            return _Response(content=_png("blue"))
        if url.endswith("portrait.png"):
            return _Response(content=_png("red"))
        if url.endswith("deezer.jpg"):
            return _Response(content=_png("green"))
        raise AssertionError(f"Unexpected request: {url}")


class _ProfileHttp:
    def __init__(self):
        self.headers = {}
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if url.endswith("/artist"):
            return _Response({"artists": [{
                "id": "0330a83d-f61e-4989-adb3-afce3943c3ba",
                "name": ".38 Special",
                "score": 100,
            }]})
        if url == "https://ws.audioscrobbler.com/2.0/":
            return _Response({"artist": {
                "name": ".38 Special",
                "url": "https://www.last.fm/music/.38+Special",
                "bio": {"content": "Southern &amp; classic rock. <a>Read more</a>"},
            }})
        raise AssertionError(f"Unexpected request: {url}")


class _ManyFanartHttp:
    def __init__(self):
        self.headers = {}

    def get(self, url, **_kwargs):
        if url.startswith("https://webservice.fanart.tv/"):
            return _Response(
                {
                    "artistbackground": [
                        {"url": f"https://assets.fanart.tv/background-{index}.png"}
                        for index in range(4)
                    ],
                    "artistthumb": [
                        {"url": f"https://assets.fanart.tv/portrait-{index}.png"}
                        for index in range(12)
                    ],
                }
            )
        if url.startswith("https://assets.fanart.tv/"):
            return _Response(content=_png("purple"))
        raise AssertionError(f"Unexpected request: {url}")


class _AdditionalProviderHttp:
    def __init__(self):
        self.headers = {}
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if url == "https://ws.audioscrobbler.com/2.0/":
            return _Response({"artist": {"name": "3 Doors Down", "image": [
                {"size": "extralarge", "#text": "https://lastfm.freetls.fastly.net/i/u/artist.png"}
            ]}})
        if url == "https://api.discogs.com/database/search":
            return _Response({"results": [
                {"id": 42, "title": "3 Doors Down", "cover_image": "https://i.discogs.com/artist.jpg"},
                {"id": 99, "title": "Wrong Artist", "cover_image": "https://i.discogs.com/wrong.jpg"},
            ]})
        if url == "https://api.discogs.com/artists/42":
            return _Response({"name": "3 Doors Down", "images": [
                {"id": 7, "type": "primary", "uri": "https://i.discogs.com/artist.jpg"},
            ]})
        if url.endswith("artist.png") or url.endswith("artist.jpg"):
            return _Response(content=_png("purple"))
        raise AssertionError(f"Unexpected request: {url}")


class _ParityLimitHttp:
    def __init__(self):
        self.headers = {}

    def get(self, url, **_kwargs):
        if url.startswith("https://webservice.fanart.tv/"):
            return _Response({
                "artistbackground": [
                    {"url": f"https://assets.fanart.tv/background-{index}.png"}
                    for index in range(4)
                ],
                "artistthumb": [
                    {"url": f"https://assets.fanart.tv/portrait-{index}.png"}
                    for index in range(12)
                ],
            })
        if url == "https://api.deezer.com/search/artist":
            return _Response({"data": [
                {
                    "id": index + 1,
                    "name": "3 Doors Down",
                    "picture_xl": f"https://e-cdns-images.dzcdn.net/deezer-{index}.jpg",
                }
                for index in range(7)
            ]})
        if url.startswith("https://assets.fanart.tv/") or url.startswith("https://e-cdns-images.dzcdn.net/"):
            return _Response(content=_png("purple"))
        raise AssertionError(f"Unexpected request: {url}")


class ArtistSearchTests(unittest.TestCase):
    def test_image_downloads_are_limited_to_provider_hosts(self):
        self.assertTrue(_allowed_image_url("https://assets.fanart.tv/art.png"))
        self.assertTrue(_allowed_image_url("https://e-cdns-images.dzcdn.net/art.jpg"))
        self.assertTrue(_allowed_image_url("https://lastfm.freetls.fastly.net/i/u/art.jpg"))
        self.assertTrue(_allowed_image_url("https://i.discogs.com/art.jpg"))
        self.assertTrue(_allowed_image_url("https://is1-ssl.mzstatic.com/image/thumb/art.jpg"))
        self.assertFalse(_allowed_image_url("https://fanart.tv.evil.example/art.png"))
        self.assertFalse(_allowed_image_url("http://assets.fanart.tv/art.png"))

    def test_search_combines_verified_portraits_and_banner_without_wrong_artist(self):
        with tempfile.TemporaryDirectory() as temporary:
            credentials = Path(temporary)
            (credentials / "fanarttv.json").write_text(json.dumps({"api_key": "fixture-key"}), encoding="utf-8")
            http = _Http()
            found, warnings = discover_artist_images(
                "3 Doors Down", "03cd9e6d-0a23-4c52-876f-0e909c84c653", credentials, http=http,
            )
            self.assertEqual([image.label for image in found],
                             ["Fanart banner", "Fanart portrait", "Deezer portrait", "iTunes portrait"])
            self.assertEqual(warnings, [])
            self.assertNotIn("wrong.jpg", [url for url, _ in http.calls])
            self.assertEqual(http.calls[0][1]["headers"]["api-key"], "fixture-key")
            self.assertTrue(all(Image.open(BytesIO(image.data)).format == "PNG" for image in found))

    def test_fanart_downloads_past_the_first_page_for_both_roles(self):
        with tempfile.TemporaryDirectory() as temporary:
            credentials = Path(temporary)
            (credentials / "fanarttv.json").write_text(
                json.dumps({"api_key": "fixture-key"}), encoding="utf-8"
            )
            found, warnings = discover_artist_images(
                "3 Doors Down",
                "03cd9e6d-0a23-4c52-876f-0e909c84c653",
                credentials,
                http=_ManyFanartHttp(),
                enabled=("fanarttv",),
            )
            self.assertEqual(
                [image.label for image in found],
                ["Fanart banner"] * 4 + ["Fanart portrait"] * 12,
            )
            self.assertEqual(warnings, [])

    def test_provider_bounds_match_windows_without_a_global_candidate_truncation(self):
        with tempfile.TemporaryDirectory() as temporary:
            credentials = Path(temporary)
            (credentials / "fanarttv.json").write_text(
                json.dumps({"api_key": "fixture-key"}), encoding="utf-8"
            )
            found, warnings = discover_artist_images(
                "3 Doors Down",
                "03cd9e6d-0a23-4c52-876f-0e909c84c653",
                credentials,
                http=_ParityLimitHttp(),
                enabled=("fanarttv", "deezer"),
            )
            self.assertEqual(len(found), 21)
            self.assertEqual(
                [image.label for image in found],
                ["Fanart banner"] * 4 + ["Fanart portrait"] * 12 + ["Deezer portrait"] * 5,
            )
            self.assertEqual(warnings, [])

    def test_search_without_credentials_still_uses_deezer(self):
        with tempfile.TemporaryDirectory() as temporary:
            found, warnings = discover_artist_images("3 Doors Down", "", Path(temporary), http=_Http())
            self.assertEqual([image.label for image in found], ["Deezer portrait", "iTunes portrait"])
            self.assertEqual(warnings, [])

    def test_bad_fanart_credentials_do_not_block_deezer(self):
        with tempfile.TemporaryDirectory() as temporary:
            credentials = Path(temporary)
            (credentials / "fanarttv.json").write_text("[]", encoding="utf-8")
            found, warnings = discover_artist_images(
                "3 Doors Down", "03cd9e6d-0a23-4c52-876f-0e909c84c653", credentials, http=_Http(),
            )
            self.assertEqual([image.label for image in found], ["Deezer portrait", "iTunes portrait"])
            self.assertEqual(len(warnings), 1)
            self.assertTrue(warnings[0].startswith("Fanart.tv:"))

    def test_configured_lastfm_and_discogs_artist_images_are_included(self):
        with tempfile.TemporaryDirectory() as temporary:
            credentials = Path(temporary)
            (credentials / "lastfm.json").write_text(
                json.dumps({"api_key": "lastfm-secret"}), encoding="utf-8"
            )
            (credentials / "discogs.json").write_text(
                json.dumps({"token": "discogs-secret"}), encoding="utf-8"
            )
            http = _AdditionalProviderHttp()
            found, warnings = discover_artist_images(
                "3 Doors Down", "", credentials, http=http,
                enabled=("lastfm", "discogs"),
            )
            self.assertEqual(
                [image.label for image in found],
                ["Last.fm portrait", "Discogs portrait"],
            )
            self.assertEqual(warnings, [])
            discogs = next(call for call in http.calls if call[0].endswith("database/search"))
            self.assertEqual(
                discogs[1]["headers"]["Authorization"],
                "Discogs token=discogs-secret",
            )
            self.assertNotIn("wrong.jpg", [url for url, _ in http.calls])

    def test_native_resolution_ranking_groups_resized_copies_and_preserves_crop_color_and_role(self):
        original = Image.new("RGB", (3500, 1750), (155, 60, 25))
        original.paste((40, 65, 130), (0, 0, 1600, 1750))

        def artwork(label, image, format="PNG"):
            data = BytesIO()
            image.save(data, format=format)
            return ArtistImage.read(label, data.getvalue())

        low = artwork("iTunes banner", original.resize((700, 350)), "JPEG")
        high = artwork("Fanart banner", original)
        portrait = artwork("Navidrome portrait", original.resize((900, 450)))
        crop = artwork("Fanart banner", original.crop((900, 0, 3500, 1750)))
        alternate = artwork("Fanart banner", Image.new("RGB", (640, 320), "blue"))
        images = [low, portrait, crop, alternate, high]
        self.assertEqual(order_artist_images(images, rank=True, group=False), [high, crop, portrait, low, alternate])
        self.assertEqual(order_artist_images(images, rank=True, group=True), [high, crop, portrait, alternate])
        self.assertEqual(high.providers, {"Fanart", "iTunes"})
        self.assertEqual((high.width, high.height), (3500, 1750))
        self.assertEqual(Image.open(BytesIO(high.data)).size, (3500, 1750))
        self.assertEqual(order_artist_images([portrait, low, crop, high], rank=False, group=True), [portrait, high, crop])

    def test_profile_matches_musicbrainz_then_uses_lastfm_when_navidrome_is_missing(self):
        with tempfile.TemporaryDirectory() as temporary:
            credentials = Path(temporary)
            (credentials / "lastfm.json").write_text(
                json.dumps({"api_key": "fixture-key"}), encoding="utf-8"
            )
            http = _ProfileHttp()
            profile = discover_artist_profile(
                "38 Special", "", credentials, http=http
            )
            self.assertEqual(profile["lookup_name"], ".38 Special")
            self.assertEqual(
                profile["musicbrainz_id"],
                "0330a83d-f61e-4989-adb3-afce3943c3ba",
            )
            self.assertEqual(
                profile["biography"], "Southern & classic rock. Read more"
            )
            self.assertEqual(
                http.calls[-1][1]["params"]["mbid"],
                "0330a83d-f61e-4989-adb3-afce3943c3ba",
            )
