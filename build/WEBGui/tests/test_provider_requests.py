"""Provider backoff uses simulated responses and a monotonic clock."""
from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image
import requests

from webgui import provider_requests as providers
from webgui.services import Services, core, compilation
from interaction.artist_search import _deezer_references


def reply(status, data=None, **headers):
    result = Mock(status_code=status, headers=headers)
    result.json.return_value = data or {}
    return result


class ProviderRequests(TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(providers, "time"))
        self.now = 100
        self.clock.monotonic.side_effect = lambda: self.now
        self.clock.sleep.side_effect = self.advance
        self.enterContext(patch.object(providers, "musicbrainz", providers.MusicBrainzRequests()))
        self.enterContext(patch.object(providers, "deezer_failures", providers.Backoff()))
        self.enterContext(patch.object(providers, "cover_failures", providers.Backoff()))
        self.http = Mock()
        self.options = compilation.MusicBrainzOptions(4, 1.05, 7)

    def advance(self, seconds):
        self.now += seconds

    def lookup(self, entity="a", headers=None):
        return compilation._request_musicbrainz_entity(
            self.http, f"{core.MB_BASE}/recording/{entity}",
            {"inc": "artist-credits", "fmt": "json"}, headers or {}, self.options, "Recording",
        )

    def test_retry_is_bounded_and_duplicate_failures_expire(self):
        self.http.get.side_effect = [reply(503), reply(503), reply(200, {"id": "b"}),
                                     reply(200, {"id": "a"})]
        self.assertIn("503", self.lookup()[1])
        self.assertEqual(self.http.get.call_count, 2)
        self.clock.sleep.assert_called_once_with(1.05)
        # A second request for the same parameters must still back off.
        self.assertIn("deferred", self.lookup()[1])
        self.assertEqual(self.http.get.call_count, 2)
        self.assertEqual(self.lookup("b"), ({"id": "b"}, ""))
        self.advance(31)
        self.assertEqual(self.lookup(), ({"id": "a"}, ""))
        self.assertEqual(self.http.get.call_count, 4)

    def test_retry_after_applies_to_other_sessions_without_blocking_local_work(self):
        self.http.get.return_value = reply(503, **{"Retry-After": "60"})
        self.assertIn("503", self.lookup()[1])
        self.http.get.assert_called_once()
        self.http = Mock()
        self.assertIn("deferred", self.lookup("other")[1])
        self.http.get.assert_not_called()
        self.clock.sleep.assert_not_called()
        self.advance(61)
        self.http.get.return_value = reply(200, {"id": "other"})
        self.assertEqual(self.lookup("other"), ({"id": "other"}, ""))

    def test_timeout_does_not_multiply_and_zero_budget_stays_zero(self):
        self.http.get.side_effect = requests.Timeout("private transport details")
        self.assertIn("Timeout", self.lookup()[1])
        self.assertIn("deferred", self.lookup()[1])
        self.http.get.assert_called_once()
        self.options = compilation.MusicBrainzOptions(0, 1.05, 7)
        self.assertIn("zero", self.lookup("b")[1])
        self.http.get.assert_called_once()

    def test_failed_lookup_never_supplies_artist_authority(self):
        key = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
        artist = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
        self.http.get.side_effect = [reply(429), reply(200, {"id": key, "artist-credit": [
            {"artist": {"id": artist}}]})]
        def credits():
            return compilation.lookup_recording_artist_ids(core, self.http, {}, self.options, key)
        self.assertFalse(credits())
        self.assertFalse(credits())
        self.http.get.assert_called_once()
        self.advance(31)
        self.assertEqual(credits(), {artist})

    def test_not_found_backoff_is_scoped_to_the_exact_request(self):
        self.http.get.side_effect = [reply(404), reply(200, {"id": "a"})]
        self.assertIn("not found", self.lookup()[1])
        self.assertIn("deferred", self.lookup()[1])
        self.assertEqual(self.lookup(headers={"Authorization": "new"}), ({"id": "a"}, ""))
        self.assertEqual(self.http.get.call_count, 2)

    def test_retry_after_date_and_invalid_header(self):
        self.clock.time.return_value = 0
        self.assertEqual(providers.retry_after(reply(429, **{
            "Retry-After": "Thu, 01 Jan 1970 00:00:20 GMT"})), 20)
        self.assertEqual(providers.retry_after(reply(503, **{"Retry-After": "later"})), 0)

    def test_manual_release_search_retries_once_and_returns_success(self):
        key = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
        self.http.get.side_effect = [reply(503), reply(200, {"releases": [
            {"id": key, "title": "Original", "artist-credit": [{"name": "Artist"}]}]})]
        with patch.object(core, "musicbrainz_settings", return_value={"enabled": True, "retry_max": 4}), \
             patch.object(core, "mb_headers", return_value=({}, "public")):
            items = core.musicbrainz_search_releases(self.http, None, {}, "Artist", "Original")
        self.assertEqual(items[0]["id"], key)
        self.assertEqual(self.http.get.call_count, 2)

    def test_denied_deezer_album_search_resumes_and_artist_search_remains_available(self):
        self.http.get.side_effect = [reply(403, **{"Content-Type": "text/html"}),
                                     reply(200, {"data": []}),
                                     reply(200, {"data": [{"id": 42, "title": "Title",
                                                           "artist": {"name": "Artist"}}]})]
        album = core.Release("id", "Title", "Artist", None, None)
        with self.assertRaisesRegex(providers.ProviderRejected, "403 .*album, html"):
            core.discover_deezer(self.http, album)
        with self.assertRaisesRegex(providers.ProviderDeferred, "deferred"):
            core.discover_deezer(self.http, album)
        self.http.get.assert_called_once()
        self.assertEqual(_deezer_references("Artist", self.http), [])
        self.advance(301)
        self.assertEqual([r.id for r in core.discover_deezer(self.http, album)], ["42"])

    def test_deezer_denial_does_not_suppress_another_provider(self):
        self.http.get.return_value = reply(403, **{"Content-Type": "application/json"})
        album = core.Release("id", "Title", "Artist", None, None)
        candidate = core.Ref("itunes", "42", "https://example.invalid/cover.jpg")
        with patch.object(core, "discover_itunes", return_value=[candidate]):
            for reason in ("403", "deferred"):
                refs, issues = core.discover_all(self.http, None, {}, album, ["deezer", "itunes"])
                self.assertIn(candidate, refs)
                self.assertIn(reason, str(issues))
        self.http.get.assert_called_once()

    def test_missing_front_skips_repeat_but_preserves_group_fallback(self):
        image = BytesIO()
        Image.new("RGB", (32, 32)).save(image, "PNG")
        ok = reply(200)
        ok.content = image.getvalue()
        self.http.get.side_effect = [reply(404), ok, ok, ok]
        value = {"release_id": "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb",
                 "release_group_id": "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"}
        with patch.object(core, "Http", return_value=self.http):
            for entity in ("release-group", "release-group", "release"):
                result = Services.musicbrainz_artwork_preview(Mock(), value)
                self.assertEqual(result["entity"], entity)
                if self.http.get.call_count == 3:
                    self.advance(61)
        self.assertEqual(self.http.get.call_count, 4)
