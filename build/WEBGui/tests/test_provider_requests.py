"""Provider backoff uses simulated responses and a monotonic clock."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image
import requests

from webgui import provider_requests as providers
from webgui.services import Services, _RecentArtwork, core, compilation
from interaction.artist_search import _deezer_references, _musicbrainz_artist_match


def reply(status, data=None, **headers):
    result = Mock(status_code=status, headers=headers)
    if status >= 400:
        result.raise_for_status.side_effect = requests.HTTPError()
    result.json.return_value = data or {}
    return result


class LiveBatchEvidence(TestCase):
    def test_live_reuse_rechecks_each_related_song_and_discards_changed_scope(self):
        from webgui import navidrome_api, navidrome_library as nd

        rows = [
            dict(id=key, libraryId=1, albumId=key, path=key + "/track.mp3", album=key, title=title,
                 artistId="a", artist="Singer", albumArtistId="a", albumArtist="Singer",
                 participants={"artist": [{"id": "a", "name": "Singer"}]}, compilation=key != "source")
            for key, title in [("first", "Song"), ("other", "Song"), ("source", "Song"), ("third", "Unrelated")]
        ]
        catalog = Mock(navidrome_connected=True)
        catalog.navidrome_directory = Mock(
            music=Path("music"), scope="house:1", comp_folder="Comp", identities={"a": "a"},
            artists={"a": {"name": "Singer"}}, conflicting_credits=set(),
            track_locations={r["id"]: ("nd:house:1:" + r["id"], r["path"]) for r in rows})
        catalog._read_thumbnail_credential.return_value = dict(server_url="https://fixture.invalid",
                                                           username="test", password="private")
        scan = {"scanning": False, "lastScan": 10, "count": 4}
        catalog._navidrome_call.return_value = {"scanStatus": scan}
        session = self.enterContext(patch.object(navidrome_api, "Session")).return_value.__enter__.return_value
        session.headers = {}
        session.post.return_value = reply(200, {"token": "temporary"})
        requests_made = []

        def songs(url, params, **kwargs):
            ids = params.get("id")
            requests_made.append(ids)
            result = [r for r in rows if not ids or r["id"] in ids]
            return reply(200, result, **{"X-Total-Count": str(len(result))})

        session.get.side_effect = songs
        batch = {}
        initial = nd.comp_directory(catalog, ["first"], batch=batch)
        self.assertIs(nd.comp_directory(catalog, ["other"], batch=batch), initial)
        self.assertEqual(requests_made, [["first"], None, ["first", "other", "source"]])
        self.assertEqual(session.post.call_count, 1)
        rows[2]["title"] = "Different song"
        refreshed = nd.comp_directory(catalog, ["other"], batch=batch)
        self.assertIsNot(refreshed, initial)
        self.assertEqual(refreshed.rows["source/track.mp3"]["title"], "Different song")
        scan["lastScan"] += 1
        self.assertIsNot(nd.comp_directory(catalog, ["first"], batch=batch), refreshed)
        nd.comp_directory(catalog, ["other"], batch={})
        self.assertEqual(session.post.call_count, 2)
        session.get.side_effect = None
        session.get.return_value = reply(503, {"error": "private"})
        with patch.object(nd.core, "debug_log") as debug, self.assertRaises(ValueError):
            nd.comp_directory(catalog, ["other"], batch=batch)
        self.assertFalse(batch)
        message = debug.call_args.args[0]
        self.assertIn("stage=id http=503", message)
        self.assertNotIn("private", message)
        self.assertNotIn("temporary", message)

    def test_incoming_download_metadata_is_bounded_to_its_album(self):
        from webgui.jobs import ScanPreview

        services = Mock()
        services.catalog.image.side_effect = lambda path: "/api/image/" + path
        preview = ScanPreview("scan", services)
        preview.begin("album", 0)
        candidate = Mock(width=1500, height=1200, format="jpg")
        for i in range(60):
            preview.finish("iTunes", str(i), candidate=candidate)
        result = preview.snapshot(0)
        self.assertEqual(len(result["images"]), 8)
        self.assertEqual(len(result["available"]), 50)
        self.assertEqual(set(result["available"][0]), {"image", "width", "height", "kind", "format", "source"})
        preview.begin("next", 1)
        self.assertIsNone(preview.snapshot(0))
        self.assertEqual(preview.snapshot(1)["available"], [])


class ProviderRequests(TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(providers, "time"))
        self.now = 100
        self.clock.monotonic.side_effect = lambda: self.now
        self.clock.perf_counter.side_effect = lambda: self.now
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

    def test_json_controls_comp_album_and_artist_requests(self):
        # Use the actual readers with disposable JSON. Change it between lookups
        # to catch both a fixed ceiling and a stale negative cache.
        cfg = {"source_policies": {"musicbrainz": {"source_override": True}}}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "musicbrainz.json"
            with patch.object(core, "credential_file", return_value=path):
                for count, minimum, timeout in [(4, 1.05, 7), (10, 1.7, 3.25), (1, 2, 8), (0, 1, 5)]:
                    options = {"retry_max": count, "min_delay": minimum, "recording_timeout": timeout}
                    original = json.dumps({"options": options})
                    path.write_text(original, encoding="utf-8")
                    self.options = compilation.credential_options(core, None, cfg)
                    for kind in ("comp", "album", "artist"):
                        with self.subTest(count=count, kind=kind):
                            times = []

                            def denied(url, **kwargs):
                                times.append(self.now)
                                self.assertEqual(kwargs["timeout"], timeout)
                                self.assertEqual(kwargs["params"]["fmt"], "json")
                                return reply(503)

                            self.http.get.side_effect = denied
                            if kind == "comp":
                                self.assertIn("503" if count else "zero", self.lookup()[1])
                            elif kind == "album":
                                with self.assertRaisesRegex(core.SplinedError, "503" if count else "zero"):
                                    core.lookup_release(self.http, None, cfg, "release-id")
                            else:
                                with self.assertRaises(requests.HTTPError) if count else nullcontext():
                                    _musicbrainz_artist_match("Name", "", self.http,
                                                              lambda: core.musicbrainz_settings(None, cfg))
                            self.assertEqual(len(times), count)
                            for start, end in zip(times, times[1:]):
                                self.assertAlmostEqual(end - start, minimum)
                    self.assertEqual(path.read_text(encoding="utf-8"), original)

    def expired_credentials(self, attempts=10):
        path = Path(self.enterContext(TemporaryDirectory())) / "musicbrainz.json"
        self.enterContext(patch.object(core, "credential_file", return_value=path))
        path.write_text(json.dumps(dict(
            oauth_enabled=True, client_id="client", client_secret="secret",
            access_token="expired", refresh_token="rotate", expires_at_unix=1,
            options=dict(retry_max=attempts, min_delay=1.75, recording_timeout=3.25),
        )), encoding="utf-8")
        return path, {"source_policies": {"musicbrainz": {"source_override": True}}}

    def test_renewal_uses_json_pacing_coalesces_and_only_retries_on_demand_during_backoff(self):
        path, cfg = self.expired_credentials()
        original = path.read_bytes()
        started = []
        def renew(url, **kwargs):
            started.append(self.now)
            self.assertEqual(kwargs["timeout"], 3.25)
            if len(started) == 1:
                raise requests.Timeout("private diagnostic")
            return reply(200, dict(access_token="fresh", refresh_token="next", expires_in=3600))

        self.options = core.musicbrainz_settings(None, cfg)
        self.http.get.return_value = reply(404)
        self.lookup()
        with patch.object(requests, "post", side_effect=renew):
            for _ in range(2):
                with providers.musicbrainz_lookup() as lookup:
                    with self.assertRaisesRegex(core.MusicBrainzUnavailable, "Timeout"):
                        core.mb_headers(None, cfg)
                    self.assertNotIn("private", lookup.retry_info()["message"])
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(started, [101.75])
            with providers.musicbrainz_lookup(True):
                self.assertEqual(core.mb_headers(None, cfg)[0]["Authorization"], "Bearer fresh")
            self.assertEqual(started, [101.75, 103.5])
            self.lookup("b")
            self.assertEqual(self.now, 105.25)
        saved = json.loads(path.read_bytes())
        self.assertEqual(saved["refresh_token"], "next")
        self.assertEqual(saved["options"], json.loads(original)["options"])

    def test_shared_renewal_reloads_the_rotated_credential_for_waiters(self):
        _, cfg = self.expired_credentials()
        with patch.object(requests, "post", return_value=reply(200, dict(
                access_token="fresh", expires_in=3600))) as post, ThreadPoolExecutor(3) as workers:
            results = list(workers.map(lambda _: core.mb_headers(None, cfg)[0], range(3)))
        self.assertEqual(results, [{"Authorization": "Bearer fresh"}] * 3)
        post.assert_called_once()

    def test_renewal_honors_zero_budget_retry_after_and_hard_rejections(self):
        with patch.object(requests, "post") as post:
            _, cfg = self.expired_credentials(0)
            with self.assertRaisesRegex(core.SplinedError, "zero"):
                core.mb_headers(None, cfg)
            post.assert_not_called()
            path, cfg = self.expired_credentials()
            original = path.read_bytes()
            post.return_value = reply(503, **{"Retry-After": "40"})
            for retry in (False, True):
                with providers.musicbrainz_lookup(retry) as lookup:
                    with self.assertRaisesRegex(core.MusicBrainzRefreshUnavailable, "503"):
                        core.mb_headers(None, cfg)
                    self.assertTrue(lookup.retry_info()["retry_at"])
            post.assert_called_once()
            self.advance(40)
            post.return_value = reply(401)
            post.return_value.ok = False
            with providers.musicbrainz_lookup(True) as lookup:
                with self.assertRaisesRegex(core.SplinedError, "rejected"):
                    core.mb_headers(None, cfg)
                self.assertIsNone(lookup.retry_info())
            self.assertEqual(original, path.read_bytes())

    def test_invalid_or_missing_options_do_not_fall_back_to_constants(self):
        for name, bad in [("retry_max", -1), ("retry_max", 1.5), ("min_delay", False),
                          ("min_delay", 0), ("recording_timeout", "NaN")]:
            options = dict(retry_max=10, min_delay=1.5, recording_timeout=8)
            options.pop(name)
            with self.assertRaisesRegex(ValueError, name):
                providers.MusicBrainzOptions.from_credentials({"options": options})
            with self.assertRaisesRegex(ValueError, name):
                providers.MusicBrainzOptions.from_credentials({"options": {**options, name: bad}})
        with patch.object(core, "credential_file") as path:
            cfg = {"source_policies": {"musicbrainz": {"enabled": False}}}
            self.assertIsNone(core.musicbrainz_settings(None, cfg))
            path.assert_not_called()

    def test_multiple_sessions_and_manual_retries_share_minimum_interval(self):
        starts = []
        def query(index):
            http = Mock()
            def send(*args, **kwargs):
                starts.append(self.now)
                return reply(200)
            http.get.side_effect = send
            with providers.musicbrainz_lookup(retry=bool(index % 2)):
                core.musicbrainz_request(
                    http, core.MB_BASE + "/artist/" + str(index), params={"fmt": "json"},
                    headers={}, options=self.options,
                )
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(query, range(12)))
        self.assertEqual(len(starts), 12)
        for start, end in zip(starts, starts[1:]):
            self.assertAlmostEqual(end - start, self.options.min_delay)

    def test_json_interval_includes_time_spent_in_api_and_never_stacks(self):
        # A slow response consumes the interval. A quick timeout leaves the remainder.
        self.options = providers.MusicBrainzOptions(1, 1.07, 3.75)
        arrivals = []
        def send(*args, **kwargs):
            self.assertEqual(kwargs["timeout"], 3.75)
            arrivals.append(self.now)
            self.advance(0.4 if len(arrivals) == 2 else 1.6)
            if len(arrivals) == 2:
                raise requests.Timeout("private failure")
            return reply(200, {"id": "ok"})
        self.http.get.side_effect = send
        with patch.object(core, "runtime_log") as log:
            self.lookup("private-query", {"Authorization": "private-token"})
            self.lookup("other")
            with providers.musicbrainz_lookup(True):
                self.lookup("other")
        self.assertEqual(len(arrivals), 3)
        self.assertAlmostEqual(arrivals[1] - arrivals[0], 1.6)
        self.assertAlmostEqual(arrivals[2] - arrivals[1], self.options.min_delay)
        messages = str(log.call_args_list)
        self.assertIn("status=transport-error", messages)
        self.assertIn("start_gap_ms=1070.00", messages)
        self.assertIn("min_delay=1.07 recording_timeout=3.75 retry_max=1", messages)
        self.assertNotIn("private", messages)

    def test_artist_and_album_use_bearer_without_leaking_it_to_biography(self):
        from interaction.artist_search import discover_artist_profile
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "musicbrainz.json"
        path.write_text(json.dumps(dict(oauth_enabled=True, access_token="test-only",
            options=dict(retry_max=4, min_delay=1.07, recording_timeout=7))), encoding="utf-8")
        (root / "lastfm.json").write_text('{"api_key":"test"}', encoding="utf-8")
        cfg = {"source_policies": {"musicbrainz": {"enabled": True}}}
        self.http.headers = {}
        self.http.get.side_effect = [
            reply(200, {"artists": []}), reply(200, {"artist": {"bio": {"summary": "Bio"}}}),
            reply(200, {"releases": []}),
        ]
        with patch.object(core, "credential_file", return_value=path), patch.object(core, "runtime_log") as log:
            profile = discover_artist_profile("Artist", "", root, http=self.http,
                musicbrainz_settings=lambda: core.musicbrainz_settings(None, cfg),
                musicbrainz_headers=lambda: core.mb_headers(None, cfg)[0])
            self.assertEqual(profile["biography"], "Bio")
            core.musicbrainz_search_releases(self.http, None, cfg, "Artist", "Album")
        messages = str(log.call_args_list)
        self.assertEqual(messages.count("auth=bearer"), 2)
        self.assertNotIn("test-only", messages)
        artist, biography, album = self.http.get.call_args_list
        for call in (artist, album):
            self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer test-only")
            self.assertEqual(call.kwargs["timeout"], 7)
        self.assertNotIn("Authorization", self.http.headers)
        self.assertNotIn("test-only", str(biography))
        self.assertAlmostEqual(self.now, 101.07)

    def test_release_search_retries_keep_json_interval_and_server_pause(self):
        starts = []
        def send(url, **kwargs):
            starts.append(self.now)
            self.assertIn("query", kwargs["params"])
            self.assertEqual(kwargs["timeout"], 7)
            self.advance(0.35)
            return reply(503, **({"Retry-After": "2"} if len(starts) == 2 else {}))
        self.http.get.side_effect = send
        with patch.object(core, "musicbrainz_settings", return_value=providers.MusicBrainzOptions(4, 1.07, 7)), \
             patch.object(core, "mb_headers", return_value=({}, None)):
            with self.assertRaisesRegex(core.MusicBrainzUnavailable, "503"):
                core.musicbrainz_search_releases(self.http, None, {}, "Collin Raye", "In This Life")
        self.assertEqual(len(starts), 4)
        self.assertAlmostEqual(starts[1] - starts[0], 1.07)
        self.assertAlmostEqual(starts[2] - starts[1], 2.35)
        self.assertAlmostEqual(starts[3] - starts[2], 1.07)

    def test_stop_while_waiting_for_another_session_prevents_dispatch(self):
        from threading import Event
        waiting, stopped = Event(), Event()
        def cancelled():
            result = stopped.is_set()
            waiting.set()
            return result

        with patch.object(core, "ui_cancelled", side_effect=cancelled), ThreadPoolExecutor(1) as worker:
            with providers.musicbrainz.lock:
                queued = worker.submit(self.lookup)
                self.assertTrue(waiting.wait(timeout=5))
                stopped.set()
            with self.assertRaises(core.InteractionCancelled):
                queued.result(timeout=5)
        self.http.get.assert_not_called()

    def test_early_wake_cannot_shorten_minimum_delay(self):
        self.http.get.return_value = reply(200)
        self.lookup()
        start = self.now
        self.clock.sleep.side_effect = lambda seconds: self.advance(min(seconds, 0.4))
        self.lookup("second")
        self.assertAlmostEqual(self.now - start, self.options.min_delay)
        self.assertGreater(self.clock.sleep.call_count, 1)

    def test_connection_test_uses_the_same_json_and_request_clock(self):
        import splined_oauth_validation as validation
        options = {"min_delay": 2.3, "retry_max": 3, "recording_timeout": 7.5}
        starts = []
        def send(url, **kwargs):
            starts.append(self.now)
            self.assertEqual(kwargs["timeout"], options["recording_timeout"])
            self.assertEqual(kwargs["headers"], {"Authorization": "Bearer test"})
            return reply(503) if len(starts) in (2, 3) else reply(200, {"id": "test"})
        self.http.get.side_effect = send
        with TemporaryDirectory() as folder:
            path = Path(folder) / "musicbrainz.json"
            path.write_text(json.dumps({"options": options, "access_token": "test"}), encoding="utf-8")
            with patch.object(core, "credential_file", return_value=path), patch.object(core, "Http", return_value=self.http):
                self.assertEqual(validation._validate_musicbrainz(None, {}), validation.PASS)
        self.assertEqual(len(starts), 4)
        for first, second in zip(starts, starts[1:]):
            self.assertGreaterEqual(second - first + 1e-8, options["min_delay"])

    def test_only_an_exhausted_503_enables_candidate_failover(self):
        for index, (responses, expected) in enumerate([
            ([reply(503), reply(200)], False), ([reply(503)] * 4, True),
            ([reply(429)], False), ([requests.ReadTimeout()] * 4, False),
            ([reply(503, **{"Retry-After": "9"})], False),
        ]):
            with self.subTest(index=index), providers.musicbrainz_lookup() as lookup:
                self.http.get.reset_mock()
                self.http.get.side_effect = responses
                self.lookup(str(index))
                self.assertEqual(self.http.get.call_count, len(responses))
                self.assertEqual(lookup.candidate_failover, expected)
                self.advance(10)

    def test_album_503_uses_enabled_sources_after_last_attempt_and_retains_retry(self):
        service = object.__new__(Services)
        service.catalog = Mock()
        service.catalog.is_fallback_album.return_value = False
        service.runtime = Mock()
        service.runtime.cfg = {"sources": {"cover_sources": ["itunes", "musicbrainz", "deezer"],
                                           "exclude_cover_sources": ["deezer"]}}
        release = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
        service.album_row = Mock(return_value=dict(musicbrainz_albumid=release, musicbrainz_releasegroupid="",
                                                  album_name="Record", artist_name="Artist", track_count=7))
        for action in (service.musicbrainz, service.search_album):
            self.http.get.reset_mock()
            self.http.get.side_effect = [reply(503)] * 4
            with patch.object(core, "Http", return_value=self.http), \
                    patch.object(core, "musicbrainz_settings", return_value=self.options), \
                    patch.object(core, "mb_headers", return_value=({}, None)), \
                    patch.object(core, "discover_itunes", return_value=[]), \
                    patch.object(service, "_album_candidates", return_value={"candidates": []}) as search, \
                    providers.musicbrainz_lookup():
                result = action("a")
            self.assertEqual(self.http.get.call_count, 4)
            self.assertEqual(search.call_args.args[1].mbid, release)
            self.assertEqual(search.call_args.args[2], ["itunes", "musicbrainz"])
            self.assertTrue(search.call_args.kwargs["mb_failover"])
            self.assertIn("503", result["musicbrainz_retry"]["message"])

    def test_itunes_album_precedes_lastfm_even_with_reversed_source_settings(self):
        service = object.__new__(Services)
        service.runtime = Mock()
        service.catalog = Mock()
        service.catalog.is_fallback_album.return_value = False
        sources = ["lastfm", "itunes", "navidrome"]
        service.runtime.cfg = {"sources": {"cover_sources": sources}}
        service.album_row = Mock(return_value=dict(musicbrainz_albumid="", musicbrainz_releasegroupid="",
                                                  album_name="Still on My Mind", artist_name="Dido", track_count=12))
        events = []

        def live(http, credential, method, params):
            events.append((method, params["query"]))
            return reply(200, {"subsonic-response": {"status": "ok", "searchResult3": {"album": []}}})

        def send(url, **kwargs):
            params = kwargs["params"]
            if url == "https://itunes.apple.com/search":
                events.append((params["entity"], params["term"]))
                return reply(200, {"results": [dict(collectionId=9, artistName="Dido",
                    collectionName="Still on My Mind", artworkUrl100="https://is1.mzstatic.com/100x100bb.jpg")]})
            self.assertIn("audioscrobbler.com", url)
            events.append(params["method"])
            return reply(200, {"error": 6})

        self.http.get.side_effect = send
        with patch.object(core, "Http", return_value=self.http), patch.object(core, "credential_file"), \
                patch.object(core, "load_navidrome_credentials", return_value={}), \
                patch.object(core, "_navidrome_get", side_effect=live), \
                patch.object(core, "load_json", return_value={"api_key": "test"}), \
                patch.object(service, "_musicbrainz_results", side_effect=lambda *a: events.append("mb") or []), \
                patch.object(service, "_album_candidates", return_value={"candidates": [{"source": "iTunes"}]}) as present:
            result = service.musicbrainz("album")
        self.assertEqual(events, [("search3", "Dido Still on My Mind"), ("album", "Dido Still on My Mind"),
                                  "album.getinfo", "mb"])
        self.assertEqual(result["candidates"][0]["source"], "iTunes")
        self.assertEqual([ref.id for ref in present.call_args.kwargs["assist"][2]], ["9"])

    def test_album_assistance_precedes_mb_and_survives_exhausted_503_once(self):
        service = object.__new__(Services)
        service.runtime = Mock()
        service.runtime.temporary_files.workspace.side_effect = lambda _: TemporaryDirectory()
        service.catalog = Mock()
        service.catalog.is_fallback_album.return_value = False
        release = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
        service.album_row = Mock(return_value=dict(musicbrainz_albumid=release, musicbrainz_releasegroupid="",
                                                  album_name="Still on My Mind", artist_name="Dido", track_count=12))
        enabled = ["lastfm", "itunes", "navidrome"]
        service.runtime.cfg = {"sources": {"cover_sources": enabled}, "output": {"file_formats": ["jpeg"]}}
        for action in ("musicbrainz", "search_album"):
            calls = []
            originals = {s: core.Ref(s, s, "fixture-" + s) for s in enabled}

            def discover(http, path, cfg, rel, sources, **kwargs):
                calls.append(tuple(sources))
                self.assertEqual((rel.artist_credit, rel.title), ("Dido", "Still on My Mind"))
                return [originals[s] for s in sources], []

            def unavailable(*args):
                calls.append("mb")
                lookup.exhausted_503 = True
                lookup.failure = "MusicBrainz returned HTTP 503"
                raise core.MusicBrainzUnavailable(lookup.failure)

            with self.subTest(action=action), providers.musicbrainz_lookup() as lookup, \
                    patch.object(service, "_musicbrainz_results", side_effect=unavailable), \
                    patch.object(core, "lookup_release", side_effect=unavailable), \
                    patch.object(core, "discover_all", side_effect=discover), \
                    patch.object(core, "download_candidates", return_value=([], [])) as download, \
                    patch.object(core, "select_best", return_value=None):
                result = getattr(service, action)("album")
                self.assertEqual(calls, [("navidrome", "itunes", "lastfm"), "mb"])
                download.assert_called_once()
                self.assertEqual([ref.source for ref in download.call_args.args[1]], enabled)
                for ref in download.call_args.args[1]:
                    self.assertIs(ref, originals[ref.source])
                self.assertIn("503", result["musicbrainz_retry"]["message"])

    def test_apple_artist_prefix_and_numbered_volume_are_cover_suggestions_only(self):
        artist, title = "Reba McEntire", "Greatest Hits, Volume 2"
        edition = dict(artistName=artist, collectionName="Reba McEntire: Greatest Hits, Vol. 2",
                       collectionId=1440760875, releaseDate="1993-01-01T00:00:00Z", trackCount=10,
                       artworkUrl100="https://is1.mzstatic.com/100x100bb.jpg")
        other = [dict(edition, collectionId=n, collectionName=name) for n, name in enumerate([
            "Other Artist: Greatest Hits, Vol. 2", "Reba McEntire: Greatest Hits, Vol. 20",
            "Reba McEntire: Greatest Hits, Vol. 1", "Reba McEntire: Greatest Hits, Vol. 2 Live"])]
        self.http.get.return_value = reply(200, {"results": [*other, edition]})
        album = core.Release("library", title, artist, None, None)
        refs = core.discover_itunes(self.http, None, {}, album, allow_siblings=False)
        self.assertEqual([r.id for r in refs], ["1440760875"])
        self.assertEqual(self.http.get.call_count, 1)
        self.assertEqual(refs[0].itunes_album, dict(id="1440760875", title=edition["collectionName"],
                                                  artist=artist, year="1993", tracks="10"))
        self.assertEqual((album.title, album.artist_credit, album.mbid), (title, artist, "library"))
        self.assertFalse(core.itunes_album_match("Other", edition["collectionName"], artist, title))

    def test_edition_search_reuses_previews_and_only_falls_back_on_no_new_covers(self):
        service = object.__new__(Services)
        service._recent_artwork = _RecentArtwork()
        service.runtime = Mock()
        service.runtime.temporary_files.workspace.side_effect = lambda _: TemporaryDirectory()
        service.catalog = Mock()
        service.catalog.is_fallback_album.return_value = False
        service.album_row = Mock(return_value={})
        sources = ["lastfm", "itunes", "navidrome", "musicbrainz"]
        service.runtime.cfg = {"sources": {"cover_sources": sources}, "output": {"file_formats": ["jpeg"]}}
        original = [dict(source="iTunes", image="picture-" + key,
                         itunes_album=dict(id=key, artist="Dido", title="Still on My Mind (Deluxe)"))
                    for key in ("42", "43")]
        original.append(dict(source="Navidrome", image="local"))
        service._remember_itunes_editions("a", {"candidates": original})
        events = []

        def discover(http, config, cfg, release, enabled, **kw):
            self.assertEqual((release.artist_credit, release.title, release.mbid),
                             ("Dido", "Still on My Mind (Deluxe)", ""))
            events.append(enabled)
            return [core.Ref("itunes", key, "fixture") for key in ("42", "43")], []

        def unavailable(*args):
            events.append("mb")
            lookup = providers.current_musicbrainz_lookup()
            lookup.failure = "MusicBrainz returned HTTP 503"
            raise core.MusicBrainzUnavailable(lookup.failure)

        with patch.object(core, "musicbrainz_search_releases", side_effect=unavailable), \
                patch.object(core, "discover_all", side_effect=discover), \
                patch.object(core, "download_candidates", return_value=([], [])) as download, \
                patch.object(core, "select_best", return_value=None):
            with self.assertRaises(ValueError):
                service.search_itunes_edition("b", "42")
            result = service.search_itunes_edition("a", "42")
            self.assertEqual(events, [["navidrome", "itunes", "lastfm"], "mb"])
            self.assertEqual(download.call_args.args[1], [])
            self.assertEqual(result["candidates"], [])
            self.assertIn("503", result["musicbrainz_retry"]["message"])
            with patch.object(service, "_album_candidates", return_value=dict(
                    candidates=[original[-1], dict(source="Last.fm", image="new")], warnings=[])):
                result = service.search_itunes_edition("a", "43")
            self.assertEqual(events[-1], ["navidrome", "itunes", "lastfm"])
            self.assertEqual(result["candidates"], [dict(source="Last.fm", image="new")])
            self.assertNotIn("release_mbid", result)
            service.runtime.cfg["sources"]["exclude_cover_sources"] = ["itunes"]
            with self.assertRaises(ValueError):
                service.search_itunes_edition("a", "42")

    def test_manual_nl_album_expansion_skips_existing_us_editions_and_never_calls_mb(self):
        service = object.__new__(Services)
        service.runtime = Mock()
        service.runtime.cfg = {"sources": {"cover_sources": ["itunes", "musicbrainz"]}}
        service.catalog = Mock()
        service.catalog.is_fallback_album.return_value = False
        service.album_row = Mock(return_value=dict(musicbrainz_albumid="", musicbrainz_releasegroupid="",
                                                  album_name="Record", artist_name="Artist", track_count=7))
        self.http.get.return_value = reply(200, {"results": [
            dict(collectionId=n, artistName="Artist", collectionName="Record",
                 artworkUrl100="https://is1.mzstatic.com/100x100bb.jpg") for n in range(1, 5)]})
        with patch.object(core, "Http", return_value=self.http), \
                patch.object(service, "_album_candidates", return_value=dict(candidates=[])) as download:
            service.search_itunes_nl("album", {"1", "3"})
        self.http.get.assert_called_once()
        self.assertEqual(self.http.get.call_args.kwargs["params"]["country"], "NL")
        self.assertEqual(download.call_args.args[2], ["itunes"])
        refs = download.call_args.kwargs["song_refs"]
        self.assertEqual([(r.id, r.itunes_album["market"]) for r in refs], [("2", "NL"), ("4", "NL")])

    def test_new_apple_relationship_is_checked_without_repeating_title_search(self):
        service = object.__new__(Services)
        service.runtime = Mock()
        service.runtime.temporary_files.workspace.side_effect = lambda _: TemporaryDirectory()
        service.runtime.cfg = {"output": {"file_formats": ["jpeg"]}}
        release = core.Release("id", "Title", "Artist", None, None)
        edition = core.Release("id", "Title", "Artist", "group", None,
                               external_urls=["https://music.apple.com/us/album/title/123456789"])
        self.http.get.side_effect = [reply(200, {"results": []}) for _ in range(3)] + [
            reply(200, {"results": [dict(collectionId=123456789, collectionName="Title", artistName="Artist",
                                         artworkUrl100="https://is1.mzstatic.com/100x100bb.jpg")]})]
        with patch.object(core, "download_candidates", return_value=([], [])) as download, \
                patch.object(core, "select_best", return_value=None):
            assist = service._album_assist(self.http, release, ["itunes"])
            service._album_candidates(self.http, edition, ["itunes"], assist=assist)
        self.assertEqual([c.args[0].split("/")[-1] for c in self.http.get.call_args_list],
                         ["search", "search", "search", "lookup"])
        self.assertEqual([ref.id for ref in download.call_args.args[1]], ["123456789"])
        self.assertEqual(download.call_args.args[1][0].itunes_album["title"], "Title")

    def test_album_button_keeps_edition_choices_alongside_live_candidates(self):
        service = object.__new__(Services)
        service.runtime = Mock()
        service.catalog = Mock()
        service.catalog.is_fallback_album.return_value = False
        service.runtime.cfg = {"sources": {"cover_sources": ["lastfm", "navidrome"],
                                           "exclude_cover_sources": ["lastfm"]}}
        service.album_row = Mock(return_value=dict(musicbrainz_albumid="", musicbrainz_releasegroupid="",
                                                  album_name="Record", artist_name="Artist", track_count=1))
        releases = [{"id": "edition"}]
        with patch.object(core, "discover_all", return_value=([core.Ref("navidrome", "id", "art")], [])) as find, \
                patch.object(service, "_musicbrainz_results", return_value=releases), \
                patch.object(service, "_album_candidates", return_value={"candidates": [{"source": "Navidrome"}]}):
            result = service.musicbrainz("album")
            self.assertEqual(result["releases"], releases)
            self.assertEqual(result["candidates"][0]["source"], "Navidrome")
            self.assertEqual(find.call_args.args[4], ["navidrome"])
            self.assertIs(service.musicbrainz("album", advanced={"link": "explicit"}), releases)
            find.assert_called_once()

    def test_album_picture_search_obeys_sources_without_authorizing_the_track(self):
        service = object.__new__(Services)
        service.runtime = Mock()
        enabled = ["itunes", "deezer", "lastfm", "fanarttv", "coverartarchive", "musicbrainz"]
        service.runtime.cfg = {"sources": {"cover_sources": enabled, "exclude_cover_sources": ["deezer"]}}
        album = dict(title="First", artist="Artist", album_key="itunes:1")
        release = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
        group = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
        rows = [dict(title="First", artist="Other"), dict(title="First (Deluxe)", artist="Artist",
                                                         id=release, release_group_id=group)]
        with patch.object(core, "musicbrainz_search_releases", return_value=rows) as mb, \
                patch.object(service, "_album_candidates", side_effect=lambda *a, **k: dict(candidates=[], warnings=[])) as find:
            service._selected_song_album(album, {}, enabled, allow_mb=False)
            mb.assert_not_called()
            self.assertEqual(find.call_args.args[2], ["itunes"])
            result = service._selected_song_album(album, {}, enabled, allow_mb=True)
            mb.assert_called_once()
            self.assertEqual(find.call_args.args[1].mbid, release)
            self.assertEqual([c.args[2] for c in find.call_args_list[1:]],
                             [["itunes"], ["fanarttv", "coverartarchive", "musicbrainz"]])
            self.assertNotIn("recording_mbid", result)
            self.assertNotIn("release_mbid", result)

    def test_song_album_choices_group_all_matches_without_requiring_parent_title(self):
        from webgui import comp_songs
        track = Mock(artist="Prince", title="Song", album="Annual chart")
        def row(i, title, **overrides):
            return dict(dict(collectionId=i, kind="song", artistName="Prince", trackName="Song",
                             trackTimeMillis=243000, collectionName=title,
                             artworkUrl100=f"https://is1.mzstatic.com/a{i}/100x100bb.jpg"), **overrides)
        rows = [row(1, "Greatest Hits"), row(2, "In Concert", trackName="Song (Live)"),
                row(3, "Pop", collectionArtistName="Various Artists"),
                row(4, "Different title", primaryGenreName="Soundtrack"), row(5, "First", trackTimeMillis=245000),
                row(6, "Second"), row(6, "Second"), row(7, "No picture", artworkUrl100=""),
                row(8, "Wrong credit", artistName="Other"), row(9, "Wrong song", trackName="Another Song")]
        choices = comp_songs.collections(rows, track, 240, "US")
        self.assertEqual([ref.id for ref, _ in choices], ["6", "7", "5", "4", "3", "1", "2"])
        self.assertIn("review", choices[2][1]["edition"])
        self.assertNotIn("review", choices[0][1]["edition"])
        self.assertEqual(choices[1][0].url, "")
        us = [label for _, label in choices]
        nl = [label for _, label in comp_songs.collections(
            [row(i, "Edition " + str(i)) for i in range(10, 65)], track, 240, "NL")]
        self.assertEqual(len(nl), 50)
        combined = comp_songs.album_choices(us + nl)
        self.assertEqual(len(combined), 50)
        self.assertTrue(all(item["group"] == "Artist Releases" for item in combined))

    def test_comp_linked_album_search_precedes_identity_and_keeps_retry(self):
        import splined_scan as scan
        compilation.install(core)
        release = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
        recording = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
        artist = "cccccccc-cccc-4ccc-accc-cccccccccccc"
        self.http.get.side_effect = [reply(503)] * 8
        with TemporaryDirectory() as folder:
            path = Path(folder)
            track = core.Track(path / "chart.mp3", "Song", "Artist", "Chart", None, None, recording, "1", artist)
            local = dict(track_path=str(path / "Artist" / "song.mp3"), album_name="First release",
                         kind="artist-album-cover", comp_match="navidrome", album_artist="Artist",
                         musicbrainz_albumid=release)
            def resolve(http, config, cfg, current, options, **kwargs):
                _, error = compilation._request_musicbrainz_entity(
                    http, core.MB_BASE + "/recording/" + recording, {"fmt": "json"}, {}, options, "Recording")
                return compilation.DiscoveryResolution((), error)
            def candidates(album, lookup, **kwargs):
                self.http.get.assert_not_called()
                self.assertEqual((album.title, album.mbid), ("First release", release))
                self.assertIsNone(lookup)
                return {"candidates": [{"image": "early"}], "warnings": [], "album": album.title}
            find = Mock(side_effect=candidates)
            with patch.object(scan, "_manual_musicbrainz_options", return_value=self.options), \
                    patch.object(core, "compilation_resolve_interactive_identity", side_effect=resolve), \
                    patch.object(core, "read_input", side_effect=["m", "__retry_musicbrainz__", "__manual_album_exit__"]) as prompt:
                scan.run_manual_compilation_album(
                    core.AlbumDir(path, [track.path]), [track], http=self.http,
                    config_file=path / "settings", cfg={"mode": "read"}, sources=["itunes"], cache=path,
                    format_order=[], summary=core.Summary(), api_queried=set(), unresolved_items=[],
                    state={}, local_artwork_lookup=lambda *a, **kw: [local], musicbrainz_results_first=True,
                    song_candidates=Mock(side_effect=AssertionError("already linked")), candidate_failover=find,
                )
            find.assert_called_once()
            self.assertEqual(self.http.get.call_count, 8)
            first, *rest = prompt.call_args_list
            self.assertTrue(first.kwargs["local_first"])
            self.assertIsNone(first.kwargs["musicbrainz_retry"])
            self.assertFalse(first.kwargs["identity"]["verified_recording_id"])
            self.assertEqual(first.kwargs["candidate_results"]["candidates"][0]["image"], "early")
            for call in rest:
                self.assertIn("503", call.kwargs["musicbrainz_retry"]["message"])
                self.assertEqual(call.kwargs["candidate_results"]["album"], "First release")
                self.assertFalse(call.kwargs["identity"]["verified_recording_id"])

    def test_find_artwork_uses_live_album_after_empty_song_search(self):
        import splined_scan as scan
        compilation.install(core)
        with TemporaryDirectory() as folder:
            path = Path(folder)
            title, artist = "Bridge Over Troubled Water", "Simon and Garfunkel"
            track = core.Track(path / "19.mp3", title, artist, "Jaar", None, None, "", "19", "")
            local = dict(track_path=str(path / "Artist" / "song.mp3"), album_name=title,
                         kind="artist-album-cover", comp_match="navidrome", album_artist=artist,
                         musicbrainz_albumid="aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa")
            for pictures in ([dict(image="cover")], []):
                events = []
                def songs(item, enabled, market):
                    events.append("songs")
                    return dict(albums=[], candidates=[], warnings=[], offer_nl=True)
                def linked(release, lookup):
                    self.assertEqual((release.title, release.artist_credit), (title, artist))
                    self.assertIsNone(lookup)
                    events.append("album")
                    return dict(album=title, artist=artist, candidates=pictures, warnings=[])
                def resolve(*args, **kwargs):
                    events.append("mb")
                    return compilation.DiscoveryResolution((), "")
                with patch.object(scan, "_manual_emit_existing_artwork", return_value=[local]), \
                        patch.object(scan, "_manual_musicbrainz_options", return_value=self.options), \
                        patch.object(core, "compilation_resolve_interactive_identity", side_effect=resolve), \
                        patch.object(core, "read_input", return_value="__manual_album_exit__") as prompt:
                    scan.run_manual_compilation_album(
                        core.AlbumDir(path, [track.path]), [track], http=self.http,
                        config_file=path / "settings", cfg={"mode": "read"}, sources=["itunes", "lastfm"], cache=path,
                        format_order=[], summary=core.Summary(), api_queried=set(), unresolved_items=[],
                        state={}, local_artwork_lookup=lambda *a, **kw: [local], musicbrainz_results_first=True,
                        song_candidates=songs, candidate_failover=linked, find_artwork=True)
                self.assertEqual(events, ["songs", "album"] + ([] if pictures else ["mb"]))
                first = prompt.call_args_list[0].kwargs
                self.assertEqual(first["local_first"], bool(pictures))
                self.assertEqual(first["candidate_results"]["candidates"], pictures)
                self.assertTrue(first["candidate_results"]["offer_nl"])
                self.assertTrue(first["can_retry_sources"])
                self.assertFalse(first["identity"]["verified_recording_id"])

    def test_linked_album_without_art_still_checks_itunes_songs_before_lastfm(self):
        import splined_scan as scan
        compilation.install(core)
        with TemporaryDirectory() as folder:
            path = Path(folder)
            track = core.Track(path / "chart.mp3", "Song", "Artist", "Chart", None, None, "", "1", "")
            local = dict(track_path=str(path / "Artist" / "song.mp3"), album_name="First release",
                         kind="artist-album-cover", comp_match="navidrome", album_artist=track.artist,
                         musicbrainz_albumid="aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa")
            linked = Mock(return_value=dict(candidates=[], warnings=[]))
            def songs(item, enabled, market):
                linked.assert_called_once()
                self.assertIn("itunes", enabled)
                self.assertIn("lastfm", enabled)
                return dict(albums=[{"title": "Another edition"}], candidates=[], warnings=[])
            with patch.object(scan, "_manual_musicbrainz_options", return_value=self.options), \
                    patch.object(core, "compilation_resolve_interactive_identity", side_effect=AssertionError("MB")), \
                    patch.object(scan, "_manual_choose_release", return_value=("exit-album", None, {})) as prompt:
                scan.run_manual_compilation_album(
                    core.AlbumDir(path, [track.path]), [track], http=self.http,
                    config_file=path / "settings", cfg={"mode": "read"}, sources=["itunes", "lastfm"], cache=path,
                    format_order=[], summary=core.Summary(), api_queried=set(), unresolved_items=[],
                    state={}, local_artwork_lookup=lambda *a, **kw: [local], musicbrainz_results_first=True,
                    song_candidates=songs, candidate_failover=linked)
            self.assertTrue(prompt.call_args.kwargs["local_first"])
            self.assertEqual(prompt.call_args.kwargs["candidate_results"]["albums"][0]["title"], "Another edition")
            self.http.get.assert_not_called()

    def test_live_credits_are_complete_and_only_broaden_cover_suggestions(self):
        from webgui import comp_songs, navidrome_library
        live = object.__new__(navidrome_library._LiveSongs)
        names = ("DJ Khaled", "Drake", "Rick Ross", "Lil Wayne")
        roles = [dict(id=str(i), name=name) for i, name in enumerate(names)]
        participants = dict(roles={"artist": roles}, artist_id="0")
        live.identities = {r["id"]: r["id"] for r in roles}
        live.conflicting_credits = set()
        track = Mock(title="I'm on One", artist="; ".join(names), artist_mbid="")
        credits = live.song_credit_names(track, participants)
        self.assertEqual(credits, names)
        def row(n, artist, title):
            return dict(collectionId=n, collectionName="Album", artistName=artist, trackName=title)
        rows = [row(1, "DJ Khaled", "I'm On One (feat. Drake, Rick Ross & Lil Wayne)"),
                row(2, "Drake, DJ Khaled, Lil Wayne & Rick Ross", "I'm on One"),
                row(3, "DJ Khaled", "I'm on One"),
                row(4, "DJ Khaled", "I'm on One (feat. Drake, Someone Else & Lil Wayne)"),
                row(5, "DJ Khaled", "I'm on One (feat. Drake, Drake & Lil Wayne)"),
                row(6, "Drake, DJ Khaled, Lil Wayne & Rick Ross", "Another Song")]
        self.assertFalse(comp_songs.collections(rows, track, 240, "US"))
        self.http.get.return_value = reply(200, {"results": rows})
        offers, hint = comp_songs.find(None, self.http, track, 240, ["itunes", "lastfm"], "US", credits=credits)
        self.http.get.assert_called_once()
        self.assertEqual(self.http.get.call_args.kwargs["params"]["term"], "DJ Khaled I'm on One")
        self.assertEqual({album["album_key"] for _, album in offers}, {"itunes:1", "itunes:2"})
        self.assertTrue(all("Credit variant" in album["edition"] for _, album in offers))
        self.assertIsNone(hint)
        self.assertEqual(track.artist, "; ".join(names))
        self.assertFalse(live.song_credit_names(track, dict(participants, artist_id="2")))
        live.conflicting_credits.add("1")
        self.assertFalse(live.song_credit_names(track, participants))
        live.conflicting_credits.clear()
        roles[1]["mbzArtistId"] = "cccccccc-cccc-4ccc-accc-cccccccccccc"
        self.assertFalse(live.song_credit_names(track, participants))
        roles[1].pop("mbzArtistId")
        track.artist_mbid = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
        self.assertFalse(live.song_credit_names(track, participants))

    def test_lastfm_uses_live_lead_but_checks_all_guest_names(self):
        from webgui import comp_songs
        track = Mock(artist="DJ Khaled; Drake", title="For Free")
        credits = ("DJ Khaled", "Drake")
        info = dict(artist={"name": "DJ Khaled"}, album={"title": "Major Key", "artist": "DJ Khaled"})
        with patch.object(core, "credential_file"), patch.object(core, "load_json", return_value={"api_key": "test"}):
            for name, ok in [("For Free (feat. Drake)", True), ("For Free (feat. Other)", False)]:
                self.http.get.return_value = reply(200, {"track": dict(info, name=name)})
                _, hint = comp_songs.find(Mock(), self.http, track, 240, ["lastfm"], "US", credits=credits)
                self.assertEqual(bool(hint), ok)
                self.assertEqual(self.http.get.call_args.kwargs["params"]["artist"], "DJ Khaled")
        self.assertTrue(comp_songs._complete_credit(("Earth, Wind & Fire", "Guest"), "Guest & Earth, Wind & Fire"))
        self.assertFalse(comp_songs._matches(track, "Drake & DJ Khaled", "For Free"))

    def test_chosen_song_album_offers_independent_results_before_optional_mb(self):
        import splined_scan as scan
        service = object.__new__(Services)
        service.runtime = Mock()
        enabled = ["itunes", "musicbrainz", "fanarttv"]
        service.runtime.cfg = {"sources": {"cover_sources": enabled}}
        first = dict(title="Onderweg", artist="Marco Borsato", album_key="lastfm")
        results = dict(albums=[first], candidates=[], warnings=[])
        def find(album, allow_mb, **kw):
            return service._selected_song_album(album, {}, enabled, allow_mb=allow_mb, **kw)
        def pick(message, **kw):
            pictures = kw["candidate_results"]["candidates"]
            if len(pictures) < 2:
                mb.assert_not_called()
                if pictures:
                    self.assertTrue(kw["candidate_results"]["more_album_sources"])
                return "__comp_album_1__"
            return "__manual_album_exit__"
        rows = [dict(first, id="aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa",
                     release_group_id="bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb")]
        with patch.object(core, "musicbrainz_search_releases", return_value=rows) as mb, \
                patch.object(service, "_album_candidates", side_effect=[
                    dict(candidates=[{"image": "early"}], warnings=[]),
                    dict(candidates=[{"image": "extra"}], warnings=[])]) as providers, \
                patch.object(core, "read_input", side_effect=pick):
            scan._manual_choose_release([], candidate_results=results, search_album=find)
        mb.assert_called_once()
        self.assertEqual([c.args[2] for c in providers.call_args_list], [["itunes"], ["musicbrainz", "fanarttv"]])
        self.assertEqual([i["image"] for i in results["candidates"]], ["early", "extra"])

    def test_explicit_source_retry_uses_base_title_without_repeating_mb(self):
        import splined_scan as scan
        from webgui import comp_songs
        track = Mock(title="Sailing to Philadelphia (Dolby Atmos mix)", artist="Mark Knopfler")
        self.http.get.side_effect = [reply(200), reply(200, {"results": [
            dict(collectionId=22, collectionName="Album", artistName=track.artist,
                 trackName="Sailing to Philadelphia"),
            dict(collectionId=23, collectionName="Other", artistName="Other",
                 trackName="Sailing to Philadelphia"),
        ]})]
        self.assertEqual(comp_songs.find(None, self.http, track, 200, ["itunes"], "US"), ([], None))

        def retry():
            hits, _ = comp_songs.find(None, self.http, track, 200, ["itunes"], "US", retry=True)
            self.assertEqual(len(hits), 1)
            self.assertIn("Alternate version", hits[0][1]["edition"])
            return dict(albums=[hits[0][1]], warnings=[], candidates=[])

        search = Mock(return_value=dict(candidates=[{"image": "selected"}]))
        responses = ["__retry_sources__", "__comp_album_1__", "__manual_album_exit__"]
        with patch.object(core, "read_input", side_effect=responses) as prompt:
            scan._manual_choose_release([], retry_sources=retry, search_album=search,
                                        musicbrainz_retry={"message": "HTTP 503"})
        self.assertEqual([c.kwargs["params"]["term"] for c in self.http.get.call_args_list],
                         [track.artist + " " + track.title, "Mark Knopfler Sailing to Philadelphia"])
        self.assertEqual(search.call_args.args[0]["title"], "Album")
        self.assertFalse(search.call_args.args[1])
        self.assertEqual(prompt.call_args.kwargs["musicbrainz_retry"]["message"], "HTTP 503")

    def test_comp_song_progress_reports_independent_searches_before_mb(self):
        from interaction.status import use_adapter
        from webgui.jobs import JobAdapter
        queue = Mock()
        queue.cancel_requested.return_value = False
        job = JobAdapter(queue, "fixture", "comp")
        job.context["track_title"] = "Memories"
        messages = []
        job.progress = lambda progress: messages.append(progress.get("message"))
        track = Mock(artist="Earth and Fire", title="Memories")
        hint = dict(name=track.title, artist=track.artist, album={"title": "Earth & Fire"})
        service = object.__new__(Services)
        service.runtime = Mock()
        enabled = ["itunes", "lastfm", "musicbrainz"]
        service.runtime.cfg = {"sources": {"cover_sources": enabled}}
        self.http.get.side_effect = [reply(200), reply(200, {"track": hint}), reply(200, {"track": hint})]
        with use_adapter(job), patch.object(core, "Http", return_value=self.http), \
                patch.object(core, "credential_file"), patch.object(core, "load_json", return_value={"api_key": "test"}), \
                patch.object(service, "_album_candidates", return_value=dict(candidates=[], warnings=[])) as search:
            result = service._song_candidates(track, 120, enabled, "US", {})
            self.assertEqual(messages, ["Searching iTunes US · Memories", "Searching Last.fm · Memories",
                                        "Searching artwork sources · Earth & Fire"])
            self.assertTrue(result["more_album_sources"])
            self.assertEqual(search.call_args.args[2], ["itunes"])
            # An explicit MusicBrainz action requests metadata assistance only.
            service._song_candidates(track, 120, ["lastfm"], "US", {})
            search.assert_called_once()
            self.assertEqual(messages[3:], ["Searching Last.fm · Memories"])

    def test_itunes_recovers_artist_album_before_lastfm_compilation(self):
        from webgui import comp_songs
        track = Mock(artist="Mark Knopfler", title="Sailing to Philadelphia (Dolby Atmos mix)")
        song = "Sailing to Philadelphia"
        def row(artist, title, key):
            return dict(artistName=artist, trackName=title, collectionId=key, collectionName="Studio record")
        self.http.get.side_effect = [reply(200, {"results": []}), reply(200, {"results": [
            row("Other", song, 1), row(track.artist, "Other", 2), row(track.artist, song, 3)]})]
        with patch.object(core, "credential_file", side_effect=AssertionError("Last.fm before iTunes recovery")):
            offers, hint = comp_songs.find(Mock(), self.http, track, 220, ["lastfm", "itunes"], "US")
        self.assertEqual([c.kwargs["params"]["term"] for c in self.http.get.call_args_list],
                         [track.artist + " " + track.title, track.artist + " " + song])
        self.assertIsNone(hint)
        self.assertEqual([(ref.id, item["group"]) for ref, item in offers], [("3", "Artist Releases")])
        self.assertIn("Alternate version", offers[0][1]["edition"])

    def test_itunes_title_search_keeps_compilation_but_ranks_artist_release_first(self):
        from webgui import comp_songs
        track = Mock(artist="Dido", title="Hurricanes")
        song = dict(artistName="Dido", trackName="Hurricanes", collectionId=1, collectionName="Charts",
                    collectionArtistName="Various Artists")
        artist = dict(song, collectionName="Still on My Mind", collectionArtistName="Dido", collectionId=2)
        self.http.get.side_effect = [reply(200, {"results": [song]}),
                                     reply(200, {"results": [song, artist, dict(artist, artistName="Other",
                                                                                collectionId=3)]})]
        hits, hint = comp_songs.find(None, self.http, track, 220, ["itunes", "lastfm"], "US")
        self.assertEqual(self.http.get.call_args.kwargs["params"]["attribute"], "songTerm")
        self.assertEqual([label["title"] for _, label in hits], ["Still on My Mind", "Charts"])
        self.assertIsNone(hint)

    def test_shotgun_itunes_junior_credit_is_artwork_only_on_search_and_retry(self):
        from webgui import comp_songs

        artist, apple = "Jr. Walker & the All Stars", "Junior Walker & The All Stars"
        track = Mock(artist=artist, title="Shotgun")
        song = dict(artistName=apple, collectionName="Shotgun", collectionId=1611669231,
                    trackName="Shotgun", trackTimeMillis=176627,
                    artworkUrl100="https://is1.mzstatic.com/100x100bb.jpg")
        comp = dict(song, artistName=artist, collectionId=1, collectionName="Sports Jams",
                    collectionArtistName="Various Artists", trackTimeMillis=184267)
        wrong = [dict(song, collectionId=2, artistName="Junior Walker"),
                 dict(song, collectionId=3, artistName=apple + " & Guest"),
                 dict(song, collectionId=4, artistName="Jrue Walker & The All Stars"),
                 dict(song, collectionId=5, trackName="Shoot Your Shot")]
        self.http.get.return_value = reply(200, {"results": [comp, song, *wrong]})
        with patch.object(core, "credential_file", side_effect=AssertionError("unexpected Last.fm")):
            for retry in (False, True):
                hits, hint = comp_songs.find(None, self.http, track, 179.827, ["itunes", "lastfm"], "US", retry=retry)
                self.assertEqual([ref.id for ref, _ in hits], ["1611669231", "1"])
                self.assertEqual(hits[0][1]["group"], "Artist Releases")
                self.assertIn("Credit variant · review", hits[0][1]["edition"])
                self.assertIn("-3.2s", hits[0][1]["edition"])
                self.assertIsNone(hint)
        self.assertEqual(self.http.get.call_count, 2)
        self.assertFalse(comp_songs._matches(track, apple, track.title))
        self.assertFalse(comp_songs.collections([song], track, 177, "US", credits=(artist, "Guest")))
        self.assertFalse(core.itunes_album_match(apple, "Shotgun Live", artist, "Shotgun"))
        self.assertFalse(core.itunes_album_match("Junior Walker", "Shotgun", artist, "Shotgun"))
        self.http.get.return_value = reply(200, {"results": [song]})
        release = core.Release("", track.title, track.artist, None, None)
        refs = core.discover_itunes(self.http, None, {}, release, allow_siblings=False)
        self.assertEqual([ref.id for ref in refs], ["1611669231"])
        self.assertEqual((release.artist_credit, track.artist), (artist, artist))

    def test_zombies_single_is_available_from_both_album_and_comp_discovery(self):
        from webgui import comp_songs
        title = "Time of the Season"
        track = Mock(artist="Zombies", title=title)
        single = dict(artistName="The Zombies", collectionName=title + " - Single", collectionId=1719879837,
                      artworkUrl100="https://is1.mzstatic.com/100x100bb.jpg")
        song = dict(single, kind="song", trackName=title + " (Mono Version)", trackTimeMillis=214040)
        albums = [dict(song, collectionId=n, collectionName="Studio Vol. " + str(n)) for n in range(1, 5)]
        wrong = [dict(song, collectionId=6, artistName="The Zombies & Guests"),
                 dict(song, collectionId=7, artistName="Zombie"),
                 dict(song, collectionId=8, trackName="Other")]
        self.http.get.side_effect = [reply(200, {"results": [single]}),
                                     reply(200, {"results": albums + wrong + [song]})]
        release = core.Release("", title, track.artist, None, None)
        self.assertFalse(core.itunes_album_match("The Zombies", title + " Remixes", track.artist, title))
        refs = core.discover_itunes(self.http, None, {}, release, allow_siblings=False)
        with patch.object(core, "credential_file", side_effect=AssertionError("unexpected Last.fm")):
            hits, hint = comp_songs.find(None, self.http, track, 212.8, ["lastfm", "itunes"], "US")
        self.assertEqual([c.kwargs["params"]["entity"] for c in self.http.get.call_args_list], ["album", "song"])
        self.assertEqual([ref.id for ref in refs], ["1719879837"])
        self.assertEqual(self.http.get.call_args.kwargs["params"]["term"], "Zombies Time of the Season")
        self.assertEqual(len(hits), 5)
        ref, label = hits[0]
        self.assertEqual((ref.id, label["title"]), ("1719879837", single["collectionName"]))
        self.assertIn("Alternate version", label["edition"])
        self.assertIn("Credit variant · review", label["edition"])
        self.assertEqual(track.artist, "Zombies")
        self.assertFalse(comp_songs._matches(track, "The Zombies", title))
        self.assertFalse(comp_songs.collections([song], track, 212.8, "US", credits=("Zombies", "Guest")))
        self.assertIsNone(hint)

    def test_song_pages_only_download_ten_ranked_covers_and_keep_selection_page_local(self):
        import splined_scan as scan
        from webgui import comp_songs
        service = object.__new__(Services)
        track = Mock(title="Song", artist="Artist")
        rows = [dict(collectionId=i, collectionName="Edition " + str(i), trackName="Song",
                     artistName="Artist", isCompilation=i < 20,
                     artworkUrl100=f"https://is1.mzstatic.com/{i}/100x100bb.jpg") for i in range(50)]
        hits = comp_songs.collections(rows, track, 210, "US")
        albums = [a for _, a in hits]
        pictures = {a["album_key"]: ref for ref, a in hits}
        downloads = []
        def download(http, release, sources, *, song_refs, labels):
            downloads.append([int(r.id) for r in song_refs])
            return dict(candidates=[dict(labels[r.id], image=r.id, provider="itunes", source="iTunes")
                                    for r in song_refs], warnings=[])
        def load(items, offset):
            return service._song_previews(items, pictures, ["itunes"], offset)
        with patch.object(service, "_album_candidates", side_effect=download), \
                patch.object(core, "read_input", side_effect=["__comp_next__"] * 4 +
                             ["__comp_previous__", "__comp_next__", "__manual_album_exit__"]):
            result = dict(load(albums, 0), albums=albums)
            self.assertEqual(downloads, [list(range(20, 30))])
            scan._manual_choose_release([], candidate_results=result, preview_songs=load)
            self.assertEqual(downloads, [list(range(i, i + 10)) for i in (20, 30, 40, 0, 10)])
            self.assertEqual(result["preview_range"]["first"], 41)
            self.assertEqual(result["candidates"][0]["album_key"], "itunes:10")

    def test_lastfm_song_hint_contains_names_only(self):
        from webgui import comp_songs
        runtime = Mock()
        track = Mock(artist="Artist", title="Song")
        self.http.get.return_value = reply(200, {"track": {"name": "Song", "artist": {"name": "Artist"},
            "mbid": "ignore", "album": {"title": "Other title", "artist": "Artist", "mbid": "ignore"}}})
        with patch.object(core, "credential_file"), patch.object(core, "load_json", return_value={"api_key": "test"}):
            self.assertEqual(comp_songs.find(runtime, self.http, track, 60, [], "US"), ([], None))
            hits, hint = comp_songs.find(runtime, self.http, track, 60, ["lastfm"], "US")
        self.http.get.assert_called_once()
        self.assertFalse(hits)
        self.assertEqual(hint["title"], "Other title")
        self.assertNotIn("ignore", str(hint))

    def test_retry_can_repeat_but_never_bypasses_provider_pause(self):
        self.http.get.side_effect = [reply(503)] * 8 + [reply(429, **{"Retry-After": "8"}), reply(200)]
        for index in range(2):
            with providers.musicbrainz_lookup(retry=index > 0) as lookup:
                self.assertIn("503", self.lookup()[1])
                self.assertIn("503", lookup.retry_info()["message"])
                self.assertEqual(self.http.get.call_count, 4 * (index + 1))
        with providers.musicbrainz_lookup(retry=True) as lookup:
            self.assertIn("429", self.lookup()[1])
            self.assertIn("deferred", self.lookup()[1])
            self.assertEqual(self.http.get.call_count, 9)
            self.assertTrue(lookup.retry_info()["retry_at"])
        self.advance(9)
        with providers.musicbrainz_lookup(retry=True) as lookup:
            self.assertEqual(self.lookup(), ({}, ""))
            self.assertIsNone(lookup.retry_info())

    def test_comp_retry_reloads_json_and_stays_on_the_same_prompt_target(self):
        import splined_scan as scan
        compilation.install(core)
        artist = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
        recording = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
        prompts = []
        budgets = []
        self.http.get.side_effect = [reply(503)] * 6 + [reply(200, {"id": artist})]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "musicbrainz.json"
            def configure(count):
                path.write_text(json.dumps({"options": dict(retry_max=count, min_delay=1.05,
                                                             recording_timeout=7)}), encoding="utf-8")
            configure(4)
            track = core.Track(path.with_suffix(".mp3"), "Song", "Artist", "Album", None,
                               None, recording, "1", artist)
            def resolve(http, config, cfg, current, options, *, selected_artist_mbid="", resume=None):
                self.assertEqual(current.recording_mbid, recording)
                budgets.append(options.retry_max)
                _, error = compilation._request_musicbrainz_entity(
                    http, core.MB_BASE + "/artist/" + artist, {"fmt": "json"}, {}, options, "Artist")
                return compilation.DiscoveryResolution((), error)
            def answer(prompt, **context):
                prompts.append(context)
                if len(prompts) <= 2:
                    self.assertIn("503", context["musicbrainz_retry"]["message"])
                    configure(2)
                    return "__retry_musicbrainz__"
                self.assertIsNone(context["musicbrainz_retry"])
                return "__manual_album_exit__"
            with patch.object(core, "credential_file", return_value=path), \
                 patch.object(core, "compilation_resolve_interactive_identity", side_effect=resolve), \
                 patch.object(core, "read_input", side_effect=answer):
                scan.run_manual_compilation_album(
                    core.AlbumDir(path.parent, [track.path]), [track], http=self.http,
                    config_file=path, cfg={"mode": "read"}, sources=[], cache=path.parent,
                    format_order=[], summary=core.Summary(), api_queried=set(), unresolved_items=[],
                    state={}, local_artwork_lookup=lambda *a, **kw: [], musicbrainz_results_first=True,
                )
        self.assertEqual(budgets, [4, 2, 2])
        self.assertEqual(self.http.get.call_count, 7)
        self.assertFalse(track.path.exists())

    def test_last_allowed_attempt_succeeds_and_logs_no_private_fields(self):
        self.http.get.side_effect = [reply(503), requests.Timeout("private-url"),
                                     reply(503), reply(200, {"id": "a"})]
        with patch.object(core, "debug_log") as log:
            result = self.lookup("private-query", {"Authorization": "private-token"})
        self.assertEqual(result, ({"id": "a"}, ""))
        self.assertEqual(self.http.get.call_count, 4)
        messages = str(log.call_args_list)
        self.assertIn("endpoint=recording attempt=3/4", messages)
        self.assertIn("HTTP 503", messages)
        self.assertNotIn("private", messages)

    def test_duplicate_failures_expire(self):
        self.http.get.side_effect = [reply(503)] * 4 + [reply(200, {"id": "b"}), reply(200, {"id": "a"})]
        self.assertIn("503", self.lookup()[1])
        self.assertIn("deferred", self.lookup()[1])
        self.assertEqual(self.http.get.call_count, 4)
        self.assertEqual(self.lookup("b"), ({"id": "b"}, ""))
        self.advance(31)
        self.assertEqual(self.lookup(), ({"id": "a"}, ""))
        self.assertEqual(self.http.get.call_count, 6)

    def test_short_retry_after_and_stop_during_backoff(self):
        self.http.get.side_effect = [reply(503, **{"Retry-After": "5"}), reply(200), reply(503)]
        start = self.now
        self.assertEqual(self.lookup(), ({}, ""))
        self.assertEqual(self.now - start, 5)
        self.advance(2)
        with patch.object(core, "ui_cancelled", side_effect=lambda: self.now > start + 7):
            with self.assertRaises(core.InteractionCancelled):
                self.lookup("cancel")
        self.assertEqual(self.http.get.call_count, 3)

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

    def test_timeouts_use_configured_attempts_and_zero_budget_stays_zero(self):
        self.http.get.side_effect = requests.Timeout("private transport details")
        self.assertIn("Timeout", self.lookup()[1])
        self.assertIn("deferred", self.lookup()[1])
        self.assertEqual(self.http.get.call_count, 4)
        self.options = compilation.MusicBrainzOptions(0, 1.05, 7)
        self.assertIn("zero", self.lookup("b")[1])
        self.assertEqual(self.http.get.call_count, 4)

    def test_recording_redirect_keeps_one_timer_and_checks_the_destination(self):
        old, current, artist = [f"{c*8}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for c in "abc"]
        start, end = [f"{core.MB_BASE}/recording/{key}" for key in (old, current)]
        credit = [{"artist": {"id": artist, "name": "Artist"}}]
        def credits():
            return compilation.lookup_recording_artist_ids(core, self.http, {}, self.options, old)

        def destination(key):
            result = reply(200, {"id": key, "artist-credit": credit})
            result.url = end + "?fmt=json&inc=artist-credits"
            return result

        moved = reply(301, Location=end + "?fmt=json&inc=artist-credits")
        self.http.get.side_effect = [moved, destination(current)]
        self.assertEqual(credits(), {artist})
        first, second = self.http.get.call_args_list
        self.assertEqual((first.args[0], second.args[0]), (start, end))
        self.assertFalse(first.kwargs["allow_redirects"])
        self.assertEqual(first.kwargs, second.kwargs)
        self.assertAlmostEqual(self.now - 100, self.options.min_delay)
        for sequence in ([destination(current)], [moved, destination(old)],
                         [reply(301, Location=start)], [reply(302, Location=end)],
                         [reply(301, Location=end.replace("musicbrainz.org", "example.com"))],
                         [reply(301, Location=end.replace("/recording/", "/release/"))]):
            self.http.get.side_effect = sequence
            self.assertFalse(credits())

    def test_release_requires_redirected_recording_and_matching_credits(self):
        from types import SimpleNamespace
        old, current, artist, release = [f"{c*8}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for c in "abcd"]
        track = SimpleNamespace(recording_mbid=old, artist_mbid=artist, title="Song", artist="Artist")
        end = f"{core.MB_BASE}/recording/{current}"
        credit = [{"artist": {"id": artist, "name": "Artist"}}]
        edition = {"id": release, "status": "Official", "title": "Album",
                   "release-group": {"primary-type": "Album"}, "media": [{"tracks": [
                       {"recording": {"id": current, "artist-credit": credit}}]}]}
        self.enterContext(patch.object(core, "mb_headers", return_value=({}, None)))
        for credits in (credit, [{"artist": {"id": release}}]):
            recording = reply(200, {"id": current, "artist-credit": credits, "releases": [edition]})
            recording.url = end
            self.http.get.side_effect = [reply(200, edition), reply(301, Location=end), recording]
            result = compilation.resolve_release_by_id(core, self.http, None, {}, track, release, self.options)
            self.assertEqual(bool(result.candidates), credits == credit)
        recording = reply(200, {"id": current, "artist-credit": credit, "releases": [edition]})
        recording.url = end
        self.http.get.side_effect = [reply(301, Location=end), recording]
        result = compilation.resolve_advanced_interactive_matches(
            core, self.http, None, {}, track, self.options, {"recording_id": old, "artist_id": artist})
        self.assertEqual([c.recording_mbid for c in result.candidates], [current])
        self.assertEqual(track.recording_mbid, old)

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
        with patch.object(core, "musicbrainz_settings", return_value=self.options), \
             patch.object(core, "mb_headers", return_value=({}, "public")):
            items = core.musicbrainz_search_releases(self.http, None, {}, "Artist", "Original")
        self.assertEqual(items[0]["id"], key)
        self.assertEqual(self.http.get.call_count, 2)

    def test_slow_release_timeout_reports_retry_even_when_no_extra_wait_is_due(self):
        from interaction.status import use_adapter
        from webgui.jobs import AlbumSearchActivity

        activity = AlbumSearchActivity()
        observed = []

        def release(url, **kwargs):
            observed.append((self.now, activity.message))
            if len(observed) == 1:
                self.advance(kwargs["timeout"])
                raise requests.ReadTimeout()
            return reply(200, {"title": "Recovered"})

        self.http.get.side_effect = release
        with use_adapter(activity), patch.object(core, "mb_headers", return_value=({}, "public")), \
                patch.object(core, "musicbrainz_settings", return_value=self.options):
            result = core.lookup_release(self.http, None, {}, "release-id")
        self.assertEqual(result.title, "Recovered")
        self.assertEqual(observed, [(100, None), (107, "MusicBrainz retry 2/4")])
        self.assertEqual(activity.message, "")

    def test_comp_activity_covers_search_and_slow_recording_retry(self):
        from interaction.status import use_adapter
        from webgui.jobs import AlbumSearchActivity
        activity = AlbumSearchActivity()
        seen = []

        def recording(url, **kwargs):
            seen.append(activity.message)
            if len(seen) == 1:
                self.advance(kwargs["timeout"])
                raise requests.ReadTimeout()
            return reply(200)

        self.http.get.side_effect = recording
        with use_adapter(activity):
            core.emit_ui("activity", category="authority", state="searching", source="musicbrainz")
            core.musicbrainz_request(self.http, core.MB_BASE + "/recording/",
                                     params={"query": "track"}, headers={}, options=self.options)
        self.assertEqual(seen, ["Searching MusicBrainz…", "MusicBrainz retry 2/4"])

    def test_indexed_album_search_does_not_substitute_other_editions_or_mask_errors(self):
        service = Mock()
        service.runtime.cfg = {"sources": {"cover_sources": ["itunes"]}}
        service.album_row.return_value = {
            "musicbrainz_albumid": "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa",
            "album_name": "Record", "artist_name": "Artist",
        }
        other = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
        lookup = providers.MusicBrainzLookup(False, failure="MusicBrainz returned HTTP 503")
        transient = core.MusicBrainzUnavailable("503")
        with patch.object(core, "lookup_release") as fetch, patch.object(core, "discover_all") as discover:
            for reason, interactive, edition, comp in [
                (transient, None, None, False),
                (transient, lookup, other, False),
                (transient, lookup, None, True),
                (core.MusicBrainzRefreshUnavailable("OAuth unavailable"), lookup, None, False),
                (core.SplinedError("OAuth rejected"), lookup, None, False),
                (core.SplinedError("Release not found"), lookup, None, False),
            ]:
                with self.subTest(reason=reason, edition=edition, comp=comp):
                    fetch.side_effect = reason
                    service.catalog.is_fallback_album.return_value = comp
                    with self.assertRaises(type(reason)) as error:
                        Services.search_album(service, "record", edition, interactive_lookup=interactive)
                    self.assertIs(error.exception, reason)
                    discover.assert_not_called()

    def test_artist_batch_leaves_temporary_failures_pending_and_continues(self):
        service, adapter = Mock(), Mock()
        adapter.cancelled.return_value = False
        service.runtime.cfg = {"mode": "write"}
        service.catalog.album_cover_path.return_value = None
        service.catalog.has_cover_file.return_value = False
        service.catalog.artist_album_review_rows.side_effect = lambda rows: rows
        service.album_row.side_effect = lambda key: {
            "album_key": key, "album_name": key, "artist_name": "Artist", "path": ".",
            "musicbrainz_albumid": "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb",
        }
        service.search_album.side_effect = [
            core.MusicBrainzUnavailable("MusicBrainz lookup returned HTTP 503"),
            {"candidates": [{"image": "second", "acceptable": True}]},
        ]
        adapter.read.return_value = "1"
        payload = {"artist_id": "artist", "album_ids": ["first", "second"]}
        result = Services.run_scan(service, payload, adapter)
        self.assertEqual(result["deferred_albums"], ["first"])
        self.assertEqual(result["reviewed"], 1)
        service.write_cover.assert_called_once_with({"album_id": "second", "image": "second"})
        service.search_album.side_effect = core.SplinedError("Authentication failed")
        with self.assertRaisesRegex(core.SplinedError, "Authentication failed"):
            Services.run_scan(service, payload, adapter)

    def test_artist_batch_keeps_only_unresolved_indexed_results_for_retry(self):
        service, adapter = Mock(), Mock()
        adapter.cancelled.return_value = False
        service.runtime.cfg = {"mode": "write"}
        service.catalog.album_cover_path.return_value = None
        service.catalog.has_cover_file.return_value = False
        service.catalog.artist_album_review_rows.side_effect = lambda rows: rows
        service.album_row.side_effect = lambda key: {
            "album_key": key, "album_name": key, "artist_name": "Artist", "path": ".",
            "musicbrainz_albumid": "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb",
        }
        retry = {"message": "MusicBrainz transport failure: ReadTimeout", "retry_at": 0}
        service.search_album.side_effect = [
            {"musicbrainz_retry": retry, "candidates": []},
            {"musicbrainz_retry": retry, "candidates": [{"image": "skipped", "acceptable": True}]},
            {"musicbrainz_retry": retry, "candidates": [{"image": "confirmed", "acceptable": True}]},
            {"musicbrainz_retry": retry, "candidates": [{"image": "staged", "acceptable": True}]},
        ]
        adapter.read.side_effect = ["k", "1", "__batch_return__"]
        result = Services.run_scan(service, {"artist_id": "a", "album_ids": ["empty", "skip", "pick", "staged"]}, adapter)
        self.assertEqual(result["deferred_albums"], ["empty", "skip"])
        self.assertEqual(result["musicbrainz_retry"], retry)
        self.assertEqual(adapter.read.call_count, 3)
        self.assertIn("indexed", adapter.read.call_args.args[0])
        service.write_cover.assert_called_once_with({"album_id": "pick", "image": "confirmed"})

    def test_sign_in_outage_defers_remote_albums_once_and_still_checks_local_covers(self):
        service, adapter = Mock(), Mock()
        adapter.cancelled.return_value = False
        service.runtime.cfg = {"mode": "write"}
        service.runtime.processing = nullcontext()
        service.catalog.album_cover_path.side_effect = [None, None, Path("cover.jpg")]
        service.catalog.has_cover_file.return_value = False
        service.catalog.artist_album_review_rows.side_effect = lambda rows: rows
        service.album_row.side_effect = lambda key: {
            "album_key": key, "album_name": key, "artist_name": "Artist", "path": ".",
            "musicbrainz_albumid": "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb",
        }
        service._accept_existing_album.return_value = {"id": "local"}
        service.search_album.side_effect = core.MusicBrainzRefreshUnavailable("OAuth renewal failed")
        result = Services.run_scan(service, {
            "artist_id": "artist", "album_ids": ["first", "second", "local"], "musicbrainz_retry": True,
        }, adapter)
        self.assertEqual(result["deferred_albums"], ["first", "second"])
        self.assertEqual(result["verified_existing"], 1)
        self.assertIn("renewal", result["musicbrainz_retry"]["message"])
        service.search_album.assert_called_once()
        service.write_cover.assert_not_called()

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

    def test_comp_discovery_stops_when_recording_has_an_artist_album(self):
        from types import SimpleNamespace
        artist, recording, release = [f"{letter*8}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for letter in "abc"]
        track = SimpleNamespace(artist="Artist", title="Song", artist_mbid=artist, recording_mbid=recording)
        credit = [{"artist": {"id": artist, "name": "Artist"}}]
        self.http.get.side_effect = [
            reply(503),
            reply(200, {"id": recording, "title": "Song", "artist-credit": credit,
                        "releases": [{"id": release, "title": "Only album", "status": "Official",
                                      "release-group": {"primary-type": "Album"}}]}),
        ]
        with patch.object(core, "mb_headers", return_value=({}, None)), \
             providers.musicbrainz_lookup():
            result = compilation.resolve_interactive_identity_matches(core, self.http, None, {}, track, self.options)
        self.assertEqual([c.release_mbid for c in result.candidates], [release])
        self.assertEqual(self.http.get.call_count, 2)
        self.assertTrue(all(call.args[0].endswith("/recording/" + recording)
                            for call in self.http.get.call_args_list))

    def test_comp_uses_recording_credit_once_and_still_checks_aliases_and_conflicts(self):
        from types import SimpleNamespace
        artist, recording, release, other = [f"{letter*8}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for letter in "abcd"]
        track = SimpleNamespace(artist="Artist", title="Song", artist_mbid=artist, recording_mbid=recording)
        for name, credit_id, expected, requests in [
            ("Artist", artist, "valid", ["recording"]),
            ("Stage Name", artist, "valid", ["recording", "artist"]),
            ("Artist", other, "invalid", ["recording", "artist"]),
        ]:
            with self.subTest(name=name, credit=credit_id), patch.object(core, "mb_headers", return_value=({}, None)):
                self.http.get.reset_mock()
                credit = [{"artist": {"id": credit_id, "name": name}}]
                data = {"id": recording, "title": "Song", "artist-credit": credit,
                        "releases": [{"id": release, "title": "Record", "status": "Official",
                                      "release-group": {"primary-type": "Album"}}]}
                self.http.get.side_effect = [reply(200, data), reply(200, {
                    "id": artist, "name": name, "aliases": [{"name": "Artist"}]})]
                with patch.object(compilation, "_compilation_artist_albums", return_value=([], "")), \
                     patch.object(compilation, "_search_recording_candidates", return_value=([], "")):
                    result = compilation.resolve_interactive_identity_matches(
                        core, self.http, None, {}, track, self.options)
                self.assertEqual(result.recording_status, expected)
                self.assertEqual([call.args[0].split("/")[-2] for call in self.http.get.call_args_list], requests)
                if expected == "invalid":
                    self.assertFalse(result.candidates)

    def test_comp_artist_title_precedes_work_when_tagged_edition_is_ineligible(self):
        from types import SimpleNamespace
        artist, tagged, other, work, album, second = [
            f"{i:08x}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for i in range(1, 7)]
        track = SimpleNamespace(artist="Irene Cara", title="Flashdance... What a Feeling",
                                artist_mbid=artist, recording_mbid=tagged)
        credit = [{"artist": {"id": artist, "name": track.artist}}]
        release = {"id": album, "title": "Artist LP", "status": "Official",
                   "artist-credit": credit, "release-group": {"primary-type": "Album"}}
        recording = {"id": tagged, "title": track.title, "artist-credit": credit,
                     "relations": [{"work": {"id": work}}],
                     "releases": [{**release, "release-group": {"primary-type": "Single"}}]}
        indexed = {"recordings": [dict(recording, id=other, score=100,
                                       releases=[release, dict(release, id=second, title="Second LP")])]}
        self.http.get.side_effect = [reply(200, recording),
                                    reply(503), reply(200, indexed)]
        with patch.object(core, "mb_headers", return_value=({}, None)), providers.musicbrainz_lookup():
            result = compilation.resolve_interactive_identity_matches(core, self.http, None, {}, track, self.options)
        self.assertEqual({c.release_mbid for c in result.candidates}, {album, second})
        self.assertTrue(all(c.artist_album and c.match_basis == "same-artist-title" for c in result.candidates))
        self.assertEqual(track.recording_mbid, tagged)
        self.assertEqual(result.identity_status, "valid")
        self.assertEqual(self.http.get.call_count, 3)
        for call in self.http.get.call_args_list[1:]:
            self.assertIn("arid:" + artist, call.kwargs["params"]["query"])
            self.assertIn("recording:", call.kwargs["params"]["query"])

    def test_comp_work_fallback_survives_missing_artist_albums(self):
        from types import SimpleNamespace
        artist, tagged, other, work, release = [
            f"{i:08x}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for i in range(1, 6)]
        track = SimpleNamespace(artist="Artist", title="Song", artist_mbid=artist, recording_mbid=tagged)
        credit = [{"artist": {"id": artist, "name": track.artist}}]
        missing = {"id": tagged, "artist-credit": credit, "relations": [{"work": {"id": work}}]}
        related = {"id": other, "artist-credit": credit, "title": track.title}
        hits = {"id": release, "title": "Hits", "status": "Official", "artist-credit": credit,
                "release-group": {"primary-type": "Album", "secondary-types": ["Compilation"]}}
        self.http.get.side_effect = [
            reply(200, missing), reply(200, {"recordings": []}),
            reply(200, {"id": work, "relations": [{"recording": related}]}),
            reply(200, dict(related, releases=[hits])),
        ]
        with patch.object(core, "mb_headers", return_value=({}, None)), providers.musicbrainz_lookup():
            result = compilation.resolve_interactive_identity_matches(core, self.http, None, {}, track, self.options)
        self.assertEqual([(c.release_mbid, c.match_basis) for c in result.candidates], [(release,"related-work")])
        self.assertEqual(self.http.get.call_count, 4)
        self.assertIn("query", self.http.get.call_args_list[1].kwargs["params"])
        self.assertIn("/work/", self.http.get.call_args_list[2].args[0])

    def test_comp_picker_prioritizes_artist_album_without_replacing_recording_evidence(self):
        from dataclasses import replace
        from types import SimpleNamespace
        import splined_scan as scan
        artist, tagged, alt, other, album, collection, anthology = [
            f"{i:08x}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for i in range(1, 8)]
        track = SimpleNamespace(artist="Mary Wells", title="The One Who Really Loves You",
                                artist_mbid=artist, recording_mbid=tagged)
        mary = dict(id=artist, name=track.artist, score=100)
        credit = [{"artist": mary}]
        various = [{"artist": dict(id=other, name="Various Artists")}]
        original = {"id": album, "title": track.title, "status": "Official",
                    "artist-credit": credit, "release-group": {"primary-type": "Album"}}
        hits = {**original, "id": anthology, "title": "Early Classics",
                "release-group": {"primary-type": "Album", "secondary-types": ["Compilation"]}}
        compilation_release = {**hits, "id": collection, "title": "Love Songs", "artist-credit": various}
        exact = {"id": tagged, "title": track.title, "artist-credit": credit, "releases": [compilation_release]}
        indexed = {"recordings": [
            dict(exact, score=100),
            dict(exact, id=alt, score=100, releases=[hits, original]),
            {**exact, "id": other, "score": 100, "artist-credit": various, "releases": [dict(original, id=other)]},
        ]}
        self.http.get.side_effect = [
            reply(200, exact), reply(200, indexed),
            reply(200, {"artists": [mary]}), reply(200, indexed),
            reply(200, exact), reply(200, indexed),
            reply(200, dict(exact, releases=[compilation_release, original])),
        ]
        with patch.object(core, "mb_headers", return_value=({}, None)):
            automatic = compilation.resolve_interactive_identity_matches(
                core, self.http, None, {}, track, self.options)
            self.assertEqual(self.http.get.call_count, 2)
            def apply(fields):
                return compilation.resolve_advanced_interactive_matches(
                    core, self.http, None, {}, track, self.options, fields)
            by_name = apply({"artist": track.artist})
            by_id = apply({"artist_id": artist, "recording_id": tagged})
            mixed = apply({"recording_id": tagged})
        self.assertEqual(self.http.get.call_count, 7)
        for i in (1, 3, 5):
            request = self.http.get.call_args_list[i].kwargs
            self.assertEqual(request["params"]["query"], f'recording:"{track.title}" AND arid:{artist}')
            self.assertEqual(request["timeout"], self.options.recording_timeout)
        self.assertEqual(automatic.identity_status, "valid")
        self.assertEqual(automatic.candidates[0].recording_mbid, tagged)
        self.assertEqual({c.release_mbid: (c.recording_mbid, c.match_basis, c.score)
                          for c in automatic.candidates}, {
            collection: (tagged, "exact-recording", 100),
            album: (alt, "same-artist-title", 94),
            anthology: (alt, "same-artist-title", 94),
        })
        self.assertEqual({c.release_mbid for c in by_name.candidates}, {album, anthology, collection})
        self.assertEqual([(c.match_basis, c.score) for c in by_id.candidates],
                         [("exact-recording", 100), ("same-artist-title", 94)])
        for result in (automatic, by_name, by_id, mixed):
            rows = scan._manual_discovery_options(result.candidates, current_release_id=collection)
            self.assertEqual(rows[0]["id"], album)
            self.assertEqual([row["id"] for row in rows if row["artist_album"] == "1"], [album])
            with patch.object(core, "read_input", return_value="1"):
                action, chosen, _ = scan._manual_choose_release(list(result.candidates), current_release_id=collection)
            self.assertEqual((action, chosen.release_mbid), ("selected", album))
        self.assertEqual((track.recording_mbid, track.artist_mbid), (tagged, artist))

        # Keep both kinds of release even when the edition limit cuts off
        # the lower score, or a large set of artist albums crowds out the ID.
        exact_hit, suggestion = by_id.candidates
        for repeated, single in ((exact_hit, suggestion), (suggestion, exact_hit)):
            many = [replace(repeated, release_mbid=str(i)) for i in range(5)]
            limited = compilation._advanced_discovery_candidates([*many, single])
            self.assertEqual(len(limited), 5)
            self.assertIn(single, limited)
            self.assertEqual(scan._manual_discovery_options(limited)[0]["release_class"], "Album")

    def test_comp_artist_families_survive_tagged_compilation_and_sparse_hits(self):
        from types import SimpleNamespace
        import splined_scan as scan
        artist, tagged, alt, other, album, comp, hits, original_group, hits_group, comp_group = [
            f"{i:08x}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for i in range(1, 11)]
        track = SimpleNamespace(artist="The Duprees", title="You Belong to Me",
                                artist_mbid=artist, recording_mbid=tagged)
        person = dict(id=artist, name=track.artist, score=100)
        credit = [{"artist": person}]
        various = [{"artist": {"id": other, "name": "Various Artists"}}]
        original = {"id": album, "title": track.title, "status": "Official", "artist-credit": credit,
                    "release-group": {"id": original_group, "primary-type": "Album"}}
        best = {**original, "id": hits, "title": "Artist anthology", "release-group": {
            "id": hits_group, "primary-type": "Album", "secondary-types": ["Compilation"]}}
        collection = {**best, "id": comp, "title": "Billboard", "artist-credit": various,
                      "release-group": dict(best["release-group"], id=comp_group)}
        exact = {"id": tagged, "title": track.title, "artist-credit": credit, "releases": [collection]}
        sparse = dict(exact, id=alt, score=100, releases=[])
        detailed = dict(sparse, releases=[original, best])
        expected = {(album, original_group, "Album"), (hits, hits_group, "Compilation")}

        def choices(result):
            rows = scan._manual_discovery_options(result.candidates, current_release_id=comp)
            self.assertEqual(rows[0]["id"], album)
            self.assertEqual([r["id"] for r in rows if r["artist_album"] == "1"], [album])
            return {(r["id"], r["family_id"], r["release_class"]) for r in rows}

        with patch.object(core, "mb_headers", return_value=({}, None)):
            self.http.get.side_effect = [reply(200, {"artists": [person]}),
                                         reply(200, {"recordings": [sparse]}), reply(200, detailed)]
            manual = compilation.resolve_advanced_interactive_matches(
                core, self.http, None, {}, track, self.options, {"artist": track.artist})
            self.assertEqual(choices(manual), expected)
            query = self.http.get.call_args_list[1].kwargs["params"]
            for tagged_result, hit, extra in (
                (exact, sparse, [reply(200, detailed)]),
                (exact, detailed, []),
                (dict(exact, releases=[]), sparse, [reply(200, detailed)]),
            ):
                with self.subTest(sparse=bool(extra), direct=bool(tagged_result["releases"])), \
                        providers.musicbrainz_lookup() as lookup:
                    self.http.get.reset_mock()
                    self.http.get.side_effect = [reply(200, tagged_result), reply(503),
                                                 reply(200, {"recordings": [dict(exact, score=100), hit]}), *extra]
                    result = compilation.resolve_interactive_identity_matches(
                        core, self.http, None, {}, track, self.options)
                    self.assertEqual(choices(result), expected | {(comp, comp_group, "Compilation")})
                    self.assertEqual(result.candidates[0].recording_mbid, tagged)
                    self.assertEqual(result.identity_status, "valid")
                    self.assertFalse(result.warnings)
                    self.assertIsNone(lookup.retry_info())
                    self.assertEqual(self.http.get.call_count, 3 + len(extra))
                    for request in self.http.get.call_args_list[1:3]:
                        self.assertEqual(request.kwargs["params"], query)
                    if extra:
                        self.assertTrue(self.http.get.call_args.args[0].endswith("/recording/" + alt))

    def test_comp_supplement_checks_release_and_detail_credits_and_keeps_retry(self):
        from types import SimpleNamespace
        artist, tagged, alt, other, album, comp = [
            f"{i:08x}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for i in range(1, 7)]
        track = SimpleNamespace(artist="Barbara George", title="I Know",
                                artist_mbid=artist, recording_mbid=tagged)
        credit = [{"artist": {"id": artist, "name": track.artist}}]
        wrong = [{"artist": {"id": other, "name": track.artist}}]
        group = {"primary-type": "Album", "secondary-types": ["Compilation"]}
        collection = {"id": comp, "title": "Billboard", "status": "Official", "release-group": group}
        exact = {"id": tagged, "title": track.title, "artist-credit": credit, "releases": [collection]}
        sparse = dict(exact, id=alt, score=100, releases=[])
        original = {**collection, "id": album, "title": "Original", "artist-credit": credit,
                    "release-group": {"primary-type": "Album"}}
        conflicts = [
            {**collection, "id": album, "artist-credit": wrong},
            {**collection, "id": other, "artist-credit": [{}]},
            dict(original, id=alt, status="Bootleg"),
        ]
        for label, details in (
            ("conflicting credit", [reply(200, {**sparse, "artist-credit": wrong, "releases": [original]})]),
            ("wrong recording", [reply(200, dict(sparse, id=other, releases=[original]))]),
            ("exhausted", [reply(503)] * self.options.retry_max),
        ):
            with self.subTest(label=label), patch.object(core, "mb_headers", return_value=({}, None)), \
                    providers.musicbrainz_lookup() as lookup:
                self.http.get.reset_mock()
                self.http.get.side_effect = [reply(200, exact), reply(200, {
                    "recordings": [dict(exact, score=100, releases=conflicts), sparse],
                }), *details]
                result = compilation.resolve_interactive_identity_matches(
                    core, self.http, None, {}, track, self.options)
                self.assertEqual(self.http.get.call_count, 2 + len(details))
                self.assertEqual([(c.release_mbid, c.recording_mbid) for c in result.candidates],
                                 [(comp, tagged)])
                self.assertEqual(result.identity_status, "valid")
                if label == "exhausted":
                    self.assertIn("Artist album search incomplete", result.identity_message)
                    self.assertIn("503", lookup.retry_info()["message"])
                else:
                    self.assertIsNone(lookup.retry_info())

    def test_selected_embed_never_requeries_or_grants_unverified_identity(self):
        import splined_scan as scan
        compilation.install(core)
        item, tagged, album = self._browse_fixture()
        for condition in ("verified", "unknown", "changed", "conflict", "partial", "linked-only"):
            with self.subTest(condition=condition), TemporaryDirectory() as folder:
                path = Path(folder) / "song.mp3"
                path.touch()
                track = core.Track(path, item.title, item.artist, "Album", None,
                                   None, item.recording_mbid, "1", item.artist_mbid)
                hit = dict(tagged, releases=[album])
                if condition == "changed":
                    hit["id"] = "88888888-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
                if condition == "partial":
                    hit["artist-credit"] = [*hit["artist-credit"], {"artist": {"id": album["id"]}}]
                original = dict(tagged, **{"artist-credit": [{"artist": {"id": album["id"]}}]})
                first = [reply(200, original)] if condition == "conflict" else [reply(503)] * 4
                self.http.get.reset_mock()
                identify = [] if condition == "linked-only" else [reply(200, tagged["artist-credit"][0]["artist"])]
                self.http.get.side_effect = [
                    *first, *identify,
                    reply(200, {"recordings": [dict(hit, score=100)]}), reply(404),
                ]
                def select(*args, **kwargs):
                    self.http.get.reset_mock()
                    return "selected-embed", args[0][0], {"webgui_artwork": {"image": "fixture"}}
                verify = Mock(return_value=condition != "unknown")
                with patch.object(scan, "_manual_musicbrainz_options", return_value=self.options), \
                     patch.object(scan, "_manual_choose_release", side_effect=select), \
                     patch.object(core, "compilation_replace_embedded"), \
                     patch.object(core, "compilation_record_application") as save:
                    scan.run_manual_compilation_album(
                        core.AlbumDir(path.parent, [path]), [track], http=self.http,
                        config_file=path, cfg={"mode": "write"}, sources=[], cache=path.parent,
                        format_order=[], summary=core.Summary(), api_queried=set(), unresolved_items=[],
                        state={}, local_artwork_lookup=lambda *a, **kw: [], musicbrainz_results_first=True,
                        local_artist_lookup=(lambda _: item.artist_mbid) if condition == "linked-only" else None,
                        verify_comp_identity=verify, persist_track_authority=Mock(),
                        verify_embedded_artwork=Mock(),
                        prepare_selected_artwork=lambda _: (b"pixels", {"width": 100, "height": 100}, "jpeg"),
                    )
                self.http.get.assert_not_called()
                self.assertTrue(save.call_args.kwargs["operator_accepted"])
                self.assertEqual(save.call_args.kwargs["authority_validated"], condition == "verified")
                if condition in ("verified", "unknown"):
                    verify.assert_called_once_with(track, local_only=True)
                else:
                    verify.assert_not_called()
                self.advance(10)

    def test_comp_progress_reports_actual_recovery_and_only_stop_cancels(self):
        from interaction.status import use_adapter
        from webgui.jobs import JobAdapter
        queue = Mock()
        queue.cancel_requested.return_value = False
        job = JobAdapter(queue, "fixture", "comp")
        job.context["track_title"] = "Whole Wide World"
        messages = []
        job.progress = lambda progress: messages.append(progress["message"])
        starts = []
        def respond(*args, **kwargs):
            starts.append(self.now)
            return reply(503, **{"Retry-After": "2"}) if len(starts) < 3 else reply(200)
        self.http.get.side_effect = respond
        def request():
            return core.musicbrainz_request(self.http, core.MB_BASE + "/recording",
                                            params={"query": "song"}, headers={}, options=self.options)

        with use_adapter(job), providers.musicbrainz_lookup() as lookup:
            self.assertEqual(request().status_code, 200)
            self.assertFalse(lookup.failure)
        self.assertEqual(starts, [100, 102, 104])
        self.assertEqual(len(messages), 3)
        self.assertIn("retry 2/4", messages[0])
        self.assertIn("retry 3/4", messages[1])
        self.assertIn("HTTP 200 on attempt 3/4 · Whole Wide World", messages[2])
        messages.clear()
        self.http.get.side_effect = [reply(503)] * 4
        with use_adapter(job), providers.musicbrainz_lookup() as lookup:
            self.assertEqual(request().status_code, 503)
            self.assertIn("503", lookup.failure)
        self.assertFalse(any("HTTP 200" in m for m in messages))
        self.advance(10)
        self.http.get.side_effect = [reply(503), reply(200)]
        job.progress = lambda progress: setattr(queue.cancel_requested, "return_value", True)
        with use_adapter(job), providers.musicbrainz_lookup(retry=True), self.assertRaises(core.InteractionCancelled):
            request()
        self.assertEqual(self.http.get.call_count, 3 + 4 + 1)

    def test_comp_artist_focus_on_recording_503_never_certifies_the_recording(self):
        track, tagged, album = self._browse_fixture()
        track.title = "Whole Wide World"
        track.artist = "A'me Lorain"
        options = compilation.MusicBrainzOptions(5, 2.05, 7)
        self.http.get.side_effect = [reply(503, **{"Retry-After": "1"})] * 20
        result = None
        for retry in (False, True):
            with providers.musicbrainz_lookup(retry=retry) as lookup:
                result = compilation.resolve_interactive_identity_matches(
                    core, self.http, None, {}, track, options, selected_artist_mbid=track.artist_mbid, resume=result)
                self.assertIn("503", lookup.failure)
            self.assertEqual(result.recording_status, "unresolved")
            self.assertFalse(result.candidates)
            self.assertEqual(result.artist_status, "unresolved")
            self.assertFalse(result.retry_artists)
            self.assertIsNone(result.retry_recording)
            self.advance(5)
        self.assertEqual(self.http.get.call_count, 20)
        for index, call in enumerate(self.http.get.call_args_list):
            if index % 10 < 5:
                self.assertTrue(call.args[0].endswith("/recording/" + track.recording_mbid))
            else:
                self.assertTrue(call.args[0].rstrip("/").endswith("/recording"))
                self.assertIn("arid:" + track.artist_mbid, call.kwargs["params"]["query"])

        # The same manual release-group link and final credit lookup as the RC.234 run.
        link = {"link": "https://musicbrainz.org/release-group/" + album["release-group"]["id"]}
        releases = [dict(album, id=f"{i:08x}" + album["id"][8:]) for i in (10, 11, 12)]
        tagged["artist-credit"][0]["artist"]["name"] = track.artist
        tagged["title"] = track.title
        self.http.get.side_effect = [*[reply(503)] * 5, reply(200, {"releases": releases}), reply(200, tagged)]
        with providers.musicbrainz_lookup():
            group = compilation.resolve_advanced_interactive_matches(core, self.http, None, {}, track, options, link)
        self.advance(5)
        with providers.musicbrainz_lookup(retry=True):
            choices = compilation.resolve_advanced_interactive_matches(
                core, self.http, None, {}, track, options, link, resume=group)
        self.assertEqual({c.release_mbid for c in choices.candidates}, {r["id"] for r in releases})
        with providers.musicbrainz_lookup():
            artists = compilation.lookup_recording_artist_ids(core, self.http, {}, options, track.recording_mbid)
        self.assertEqual(artists, {track.artist_mbid})
        self.assertEqual(self.http.get.call_count, 27)

        # Neither an unrelated Artist context nor a definitive miss confers authority.
        for failures, focus in (([reply(503)] * 5, album["id"]), ([reply(404)], track.artist_mbid)):
            self.http.get.reset_mock()
            self.http.get.side_effect = [*failures, reply(404), reply(200, {"artists": []})]
            with providers.musicbrainz_lookup(retry=True):
                result = compilation.resolve_interactive_identity_matches(
                    core, self.http, None, {}, track, options, selected_artist_mbid=focus)
            self.assertFalse(result.candidates)
            self.assertTrue(self.http.get.call_args_list[-2].args[0].endswith("/artist/" + track.artist_mbid))
            self.assertTrue(self.http.get.call_args_list[-1].args[0].rstrip("/").endswith("/artist"))
            self.advance(5)

    def test_comp_retry_resumes_failed_browse_offset_with_prior_choices(self):
        track, tagged, album = self._browse_fixture()
        earlier = dict(tagged["releases"][0], id="66666666-bbbb-4bbb-bbbb-bbbbbbbbbbbb",
                       title="Artist Collection", **{"artist-credit": tagged["artist-credit"]})
        busy = [reply(503, **{"Retry-After": "1"})] * 4
        self.http.get.side_effect = [
            reply(200, tagged), *busy, reply(200, {"releases": [earlier], "release-count": 2}), *busy,
            *busy, reply(200, {"releases": [album], "release-count": 2}),
        ]
        args = (core, self.http, None, {}, track, self.options)
        with providers.musicbrainz_lookup() as lookup:
            failed = compilation.resolve_interactive_identity_matches(*args)
            self.assertIn("503", lookup.failure)
        self.assertIn(earlier["id"], [c.release_mbid for c in failed.candidates])
        self.advance(5)
        with providers.musicbrainz_lookup(retry=True) as lookup:
            result = compilation.resolve_interactive_identity_matches(*args, resume=failed)
            self.assertFalse(lookup.failure)
        self.assertIsNone(result.retry_browse)
        self.assertTrue(result.candidates[0].artist_album)
        self.assertEqual({c.release_mbid for c in result.candidates},
                         {earlier["id"], album["id"], tagged["releases"][0]["id"]})
        pages = [c.kwargs["params"]["offset"] for c in self.http.get.call_args_list if c.args[0].endswith("/release")]
        self.assertEqual(pages, ["0"] + ["1"] * 5)
        self.assertEqual(self.http.get.call_count, 15)

    def test_comp_retry_keeps_completed_browse_scoped_to_one_search(self):
        track, tagged, album = self._browse_fixture()
        busy = [reply(503, **{"Retry-After": "1"})] * 4
        empty = reply(200, {"releases": []})
        self.http.get.side_effect = [reply(200, tagged), *busy, empty, empty, *busy,
                                     reply(200, tagged), *busy, reply(200, {"releases": [album]})]
        args = (core, self.http, None, {}, track, self.options)
        with providers.musicbrainz_lookup():
            result = compilation.resolve_interactive_identity_matches(*args)
        self.advance(5)
        with providers.musicbrainz_lookup(retry=True) as lookup:
            retry = compilation.resolve_interactive_identity_matches(*args, resume=result)
            self.assertIn("503", lookup.failure)
        self.assertEqual(retry.candidates, result.candidates)
        self.assertEqual(self.http.get.call_count, 7 + 4)
        self.advance(5)
        with providers.musicbrainz_lookup():
            fresh = compilation.resolve_interactive_identity_matches(*args)
        self.assertEqual(fresh.candidates[0].release_mbid, album["id"])
        self.assertEqual(self.http.get.call_count, 17)

    def test_comp_work_reprojects_successful_title_detail_once(self):
        track, tagged, album = self._browse_fixture()
        work = "99999999-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
        alternate = "77777777-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
        original = dict(tagged, releases=[], relations=[{"work": {"id": work}}])
        hit = dict(tagged, id=alternate, releases=[], score=100)
        detail = dict(tagged, id=alternate)
        self.http.get.side_effect = [reply(200, value) for value in (
            original, {"recordings": [hit]}, detail, {"relations": [{"recording": hit}]})]
        with providers.musicbrainz_lookup():
            result = compilation.resolve_interactive_identity_matches(core, self.http, None, {}, track, self.options)
        self.assertEqual(self.http.get.call_count, 4)
        self.assertEqual(sum(c.args[0].endswith(alternate) for c in self.http.get.call_args_list), 1)
        self.assertEqual(result.candidates[0].recording_mbid, alternate)
        self.assertEqual(result.candidates[0].match_basis, "related-work")

    def test_navidrome_comp_artist_requires_the_same_imported_song_and_single_credit(self):
        from dataclasses import replace
        from webgui import library
        from webgui.navidrome_library import Directory
        item, _, album = self._browse_fixture()
        artist, other = item.artist_mbid, album["id"]
        cfg = dict(music="library", navidrome="fixture", comp_folder="COMP")
        artists = {"A": dict(name=item.artist, musicBrainzId=artist),
                   "B": dict(name="Guest", musicBrainzId=other)}
        roles = {"artist": [{"id": "A", "name": item.artist}], "albumartist": [{"id": "B"}]}
        data = dict(roles=roles, artist_id="A", album_artist_id="B", mbz_artist_id="")
        item.path = Path("library/COMP/song.mp3")

        def imported(credits, **changes):
            keys = [c["id"] for c in credits["roles"]["artist"]]
            row = library.Track("COMP/song.mp3", "album", "COMP", item.artist, item.title, item.recording_mbid,
                                "", 1, "", "key", json.dumps(credits), library.song_key(item.title, keys), keys)
            return Directory(cfg, dict(artists=artists, fingerprint="fixture"), [replace(row, **changes)])

        directory = imported(data)
        self.assertEqual(directory.comp_artist_mbid("album", "key", item), artist)
        self.assertFalse(directory.comp_artist_mbid("other", "key", item))
        self.assertFalse(directory.comp_artist_mbid("album", "missing", item))
        for field, bad in (("path", Path("library/other/song.mp3")), ("artist", "Guest"),
                           ("artist_mbid", other), ("artist_mbid", artist + "; " + other),
                           ("artist_mbid", ""), ("recording_mbid", other), ("title", "Live version")):
            with self.subTest(field=field, bad=bad), patch.object(item, field, bad):
                self.assertFalse(directory.comp_artist_mbid("album", "key", item))
        for mismatch in (dict(data, artist_id="B"), dict(data, mbz_artist_id=other),
                         dict(data, roles=dict(roles, artist=[dict(id="A", mbzArtistId=other)])),
                         dict(data, roles=dict(roles, artist=[dict(id="A"), dict(id="B")]))):
            self.assertFalse(imported(mismatch).comp_artist_mbid("album", "key", item))
        self.assertFalse(imported(data, recording="").comp_artist_mbid("album", "key", item))
        with patch.dict(artists["A"], musicBrainzId=""):
            self.assertFalse(imported(data).comp_artist_mbid("album", "key", item))
        row = dict(title=item.title, artist=item.artist, recording=item.recording_mbid, participants=json.dumps(data))
        self.assertTrue(directory.matches_import(item, row))
        with patch.object(item, "artist_mbid", other):
            self.assertFalse(directory.matches_import(item, row))

    def _browse_fixture(self):
        from types import SimpleNamespace
        artist, recording, hits, album, group = [f"{i:08x}-bbbb-4bbb-bbbb-bbbbbbbbbbbb" for i in range(1, 6)]
        track = SimpleNamespace(artist="Bobby Vinton", title="Blue Velvet",
                                artist_mbid=artist, recording_mbid=recording)
        credit = [{"artist": {"id": artist, "name": track.artist}}]
        collection = {"id": hits, "title": "Billboard", "status": "Official",
                      "release-group": {"primary-type": "Album", "secondary-types": ["Compilation"]}}
        tagged = {"id": recording, "title": track.title, "artist-credit": credit, "releases": [collection]}
        edition = {"id": album, "title": "Blue Velvet", "status": "Official", "artist-credit": credit,
                   "release-group": {"id": group, "primary-type": "Album"}}
        self.enterContext(patch.object(core, "mb_headers", return_value=({}, None)))
        return track, tagged, edition

    def test_comp_exhausted_search_browses_verified_recording_with_shared_pacing(self):
        track, tagged, album = self._browse_fixture()
        starts = []
        replies = iter([reply(200, tagged), *[reply(503)] * 3, reply(503, **{"Retry-After": "2"}),
                        reply(200, {"release-count": 2, "releases": tagged["releases"]}),
                        reply(200, {"release-count": 2, "releases": [album]})])

        def respond(url, **kwargs):
            starts.append(self.now)
            self.assertEqual(kwargs["timeout"], self.options.recording_timeout)
            return next(replies)

        self.http.get.side_effect = respond
        with providers.musicbrainz_lookup() as lookup:
            result = compilation.resolve_interactive_identity_matches(
                core, self.http, None, {}, track, self.options)
        calls = self.http.get.call_args_list
        self.assertEqual(len(calls), 7)
        self.assertEqual([c.args[0].split("/ws/2/")[1] for c in calls],
                         ["recording/" + track.recording_mbid] + ["recording/"] * 4 + ["release"] * 2)
        self.assertTrue(all(c.kwargs["params"] == calls[1].kwargs["params"] for c in calls[1:5]))
        for offset, call in enumerate(calls[5:]):
            self.assertEqual(call.kwargs["params"], {
                "recording": track.recording_mbid, "inc": "artist-credits+release-groups",
                "fmt": "json", "status": "official", "type": "album", "limit": "100", "offset": str(offset)})
        for i in range(1, len(starts)):
            self.assertAlmostEqual(starts[i] - starts[i - 1], 2 if i == 5 else self.options.min_delay)
        self.assertEqual([(c.release_mbid, c.recording_mbid, c.artist_album) for c in result.candidates],
                         [(album["id"], tagged["id"], True), (tagged["releases"][0]["id"], tagged["id"], False)])
        self.assertEqual(result.candidates[0].release_group_mbid, album["release-group"]["id"])
        self.assertFalse(result.warnings)
        self.assertNotIn("incomplete", result.identity_message)
        self.assertIsNone(lookup.retry_info())

    def test_comp_artist_browse_requires_track_and_credit_evidence(self):
        track, tagged, album = self._browse_fixture()
        alternate = "66666666-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
        wrong = [{"artist": {"id": alternate, "name": track.artist}}]
        song = {"id": alternate, "title": track.title, "artist-credit": tagged["artist-credit"]}

        def edition(index, recording, **fields):
            return {**album, "id": f"{index:08x}" + album["id"][8:],
                    "media": [{"tracks": [{"recording": recording}]}], **fields}

        rows = [edition(10, dict(song, title="Other song")), edition(11, {**song, "artist-credit": wrong}),
                edition(12, song, **{"artist-credit": wrong}), edition(13, song, status="Bootleg"),
                edition(14, dict(song, id="")), edition(15, song)]
        self.http.get.side_effect = [
            reply(200, tagged), *[reply(503)] * 4,
            reply(200, {"releases": [{**album, "artist-credit": wrong}]}),
            reply(200, {"releases": rows})]
        with providers.musicbrainz_lookup() as lookup:
            result = compilation.resolve_interactive_identity_matches(
                core, self.http, None, {}, track, self.options)
        params = self.http.get.call_args.kwargs["params"]
        self.assertEqual(params["artist"], track.artist_mbid)
        self.assertIn("recordings", params["inc"].split("+"))
        self.assertEqual(result.identity_status, "valid")
        self.assertEqual([(c.release_mbid, c.recording_mbid, c.match_basis, c.score) for c in result.candidates],
                         [(tagged["releases"][0]["id"], tagged["id"], "exact-recording", 100),
                          (rows[-1]["id"], alternate, "same-artist-title", 94)])
        self.assertIsNone(lookup.retry_info())
        import splined_scan as scan
        options = scan._manual_discovery_options(result.candidates)
        self.assertEqual((options[0]["id"], options[0]["match_basis"]), (rows[-1]["id"], "same-artist-title"))
        self.assertEqual(track.recording_mbid, tagged["id"])

    def test_comp_browse_uses_confirmed_redirect_and_keeps_unrelated_retry(self):
        track, tagged, album = self._browse_fixture()
        new_id = "88888888-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
        destination = core.MB_BASE + "/recording/" + new_id
        success = reply(200, dict(tagged, id=new_id))
        success.url = destination
        self.http.get.side_effect = [reply(301, Location=destination), success, *[reply(503)] * 4,
                                     reply(200, {"releases": [album]})]
        with providers.musicbrainz_lookup() as lookup:
            lookup.failure = "Earlier unrelated failure"
            result = compilation.resolve_interactive_identity_matches(
                core, self.http, None, {}, track, self.options)
        self.assertEqual(self.http.get.call_args.kwargs["params"]["recording"], new_id)
        self.assertEqual([(c.release_mbid, c.recording_mbid) for c in result.candidates if c.artist_album],
                         [(album["id"], new_id)])
        self.assertEqual(lookup.retry_info()["message"], "Earlier unrelated failure")
        self.assertEqual(list(lookup.attempts.values()), [1, 4, 1])

    def test_comp_browse_failure_keeps_original_choice_and_retry(self):
        track, tagged, album = self._browse_fixture()
        self.http.get.side_effect = [reply(200, tagged), *[reply(503)] * 8]
        with providers.musicbrainz_lookup() as lookup:
            result = compilation.resolve_interactive_identity_matches(
                core, self.http, None, {}, track, self.options)
        self.assertEqual(self.http.get.call_count, 9)
        self.assertIn("503", lookup.retry_info()["message"])
        self.assertIn("incomplete", result.identity_message)
        self.assertEqual([c.release_mbid for c in result.candidates], [tagged["releases"][0]["id"]])
        self.assertEqual(result.retry_recording, tagged)
        self.http.get.side_effect = [reply(200, {"recordings": [dict(tagged, releases=[album], score=100)]})]
        with providers.musicbrainz_lookup(retry=True) as lookup:
            resumed = compilation.resolve_interactive_identity_matches(
                core, self.http, None, {}, track, self.options, resume=result)
        self.assertEqual(self.http.get.call_count, 10)
        self.assertTrue(self.http.get.call_args.args[0].endswith("/recording/"))
        self.assertTrue(any(c.artist_album for c in resumed.candidates))
        self.assertIsNone(lookup.retry_info())

    def test_comp_browse_skips_auth_timeouts_server_pause_and_unverified_credits(self):
        track, tagged, _ = self._browse_fixture()
        for label, replies in (
            ("401", [reply(401)]), ("403", [reply(403)]),
            ("timeout", [requests.ReadTimeout()] * 4),
            ("server pause", [reply(503, **{"Retry-After": "60"})]),
            ("throttled", [reply(429)]),
        ):
            with self.subTest(label=label), providers.musicbrainz_lookup(), patch.object(
                    providers, "musicbrainz", providers.MusicBrainzRequests()):
                self.http.get.reset_mock()
                self.http.get.side_effect = [reply(200, tagged), *replies]
                result = compilation.resolve_interactive_identity_matches(
                    core, self.http, None, {}, track, self.options)
                self.assertEqual(self.http.get.call_count, 1 + len(replies))
                self.assertIn("incomplete", result.identity_message)
        self.http.get.reset_mock()
        self.http.get.side_effect = [reply(200, {**tagged, "artist-credit": []}),
                                     reply(200, tagged["artist-credit"][0]["artist"]), *[reply(503)] * 4,
                                     reply(200, {"recordings": []})]
        with providers.musicbrainz_lookup():
            result = compilation.resolve_interactive_identity_matches(
                core, self.http, None, {}, track, self.options)
        self.assertEqual(result.recording_status, "invalid")
        self.assertFalse(any(c.args[0].endswith("/release") for c in self.http.get.call_args_list))

    def test_comp_browse_stops_before_followup_and_bounds_large_discographies(self):
        track, tagged, _ = self._browse_fixture()
        more = reply(200, {"release-count": 1000, "releases": tagged["releases"]})
        self.http.get.side_effect = [reply(200, tagged), *[reply(503)] * 4, *[more] * 4]
        with providers.musicbrainz_lookup() as lookup:
            result = compilation.resolve_interactive_identity_matches(
                core, self.http, None, {}, track, self.options)
        params = [call.kwargs["params"] for call in self.http.get.call_args_list[5:]]
        self.assertEqual([(p.get("recording") or p.get("artist"), p["offset"]) for p in params],
                         [(tagged["id"], "0"), (tagged["id"], "1"),
                          (track.artist_mbid, "0"), (track.artist_mbid, "1")])
        self.assertIn("503", lookup.retry_info()["message"])
        self.assertEqual(len(result.candidates), 1)

        self.http.get.reset_mock()
        self.http.get.side_effect = [reply(200, tagged), *[reply(503)] * 4, more]
        with providers.musicbrainz_lookup(retry=True), patch.object(
                core, "ui_cancelled", side_effect=lambda: self.http.get.call_count >= 6):
            with self.assertRaises(core.InteractionCancelled):
                compilation.resolve_interactive_identity_matches(
                    core, self.http, None, {}, track, self.options)
        self.assertEqual(self.http.get.call_count, 6)

    def test_comp_supplement_is_bounded_and_optional_for_identity_checks(self):
        from types import SimpleNamespace
        artist, recording, release = [f"{c*8}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for c in "abc"]
        track = SimpleNamespace(artist="Artist", title="Song", artist_mbid=artist, recording_mbid=recording)
        credit = [{"artist": {"id": artist, "name": track.artist}}]
        hits = {"id": release, "title": "Hits", "status": "Official", "artist-credit": credit,
                "release-group": {"primary-type": "Album", "secondary-types": ["Compilation"]}}
        tagged = {"id": recording, "title": track.title, "artist-credit": credit, "releases": [hits]}
        partial = dict(tagged, score=100, releases=[])
        options = compilation.MusicBrainzOptions(1, 1.37, 5)
        for extra in (None, reply(200, {"recordings": [partial]}), reply(503)):
            with self.subTest(extra=extra), patch.object(core, "mb_headers", return_value=({}, None)), \
                 providers.musicbrainz_lookup() as lookup:
                self.http.get.reset_mock()
                responses = [reply(200, tagged)]
                if extra:
                    responses.append(extra)
                    if extra.status_code == 503:
                        responses.extend([reply(200, {"releases": []}) for _ in range(2)])
                self.http.get.side_effect = responses
                started = self.now
                result = compilation.resolve_interactive_identity_matches(
                    core, self.http, None, {}, track, options, include_artist_albums=extra is not None)
                self.assertEqual(self.http.get.call_count, len(responses))
                if extra:
                    self.assertGreaterEqual(self.now - started + 1e-6, options.min_delay)
                    self.assertEqual(self.http.get.call_args.kwargs["timeout"], options.recording_timeout)
                self.assertEqual([c.release_mbid for c in result.candidates], [release])
                self.assertEqual(result.identity_status, "valid")
                self.assertFalse(result.error)
                if extra and extra.status_code == 503:
                    self.assertIn("503", str(result.warnings))
                    self.assertIn("503", lookup.failure)
                    self.assertIn("Artist album search incomplete", result.identity_message)
                    self.assertIn("503", lookup.retry_info()["message"])
                else:
                    self.assertNotIn("incomplete", result.identity_message)
                    self.assertIsNone(lookup.retry_info())

        # Checking an embedded file does not need release search or Work
        # recovery even when its recording has no usable album at all.
        self.http.get.reset_mock()
        self.http.get.side_effect = [reply(200, partial)]
        with patch.object(core, "mb_headers", return_value=({}, None)):
            checked = compilation.resolve_interactive_identity_matches(
                core, self.http, None, {}, track, options, include_artist_albums=False)
        self.assertEqual(checked.identity_status, "valid")
        self.assertEqual(self.http.get.call_count, 1)

    def test_recording_search_uses_complete_hits_before_requesting_missing_details(self):
        artist, recording, release = [f"{letter*8}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for letter in "abc"]
        hit = {"id": recording, "artist-credit": [{"artist": {"id": artist, "name": "Artist"}}],
               "title": "Song", "score": 100}
        album = {"id": release, "title": "Only album", "status": "Official",
                 "release-group": {"primary-type": "Album"}}
        self.http.get.side_effect = [reply(200, {"recordings": [
            dict(hit, id="dddddddd-aaaa-4aaa-aaaa-aaaaaaaaaaaa"), dict(hit, releases=[album])]})]
        found, error = compilation._search_recording_candidates(
            core, self.http, {}, self.options, "Song", artist_mbid=artist, tagged_recording_mbid=recording)
        self.assertFalse(error)
        self.assertEqual([c.release_mbid for c in found], [release])
        self.assertEqual(self.http.get.call_count, 1)

    def test_comp_retry_keeps_identification_for_the_current_track_only(self):
        import splined_scan as scan
        compilation.install(core)
        artist, recording, release, alt, collection = [
            f"{i:08x}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for i in range(1, 6)]
        for name, title, advanced in (
            ("Andy Williams", "Can't Get Used to Losing You", False),
            ("Bobby Vinton", "Blue Velvet", True),
        ):
            with self.subTest(title=title), TemporaryDirectory() as folder:
                providers.musicbrainz = providers.MusicBrainzRequests()
                path = Path(folder) / "musicbrainz.json"
                path.write_text(json.dumps({"options": vars(self.options)}), encoding="utf-8")
                track = core.Track(path.with_suffix(".mp3"), title, name, "Billboard", None,
                                   None, recording, "1", artist)
                person = dict(id=artist, name=name, score=100)
                credit = [{"artist": person}]
                group = {"primary-type": "Album"}
                album = {"id": release, "title": title, "artist-credit": credit,
                         "release-group": group, "status": "Official"}
                comp = dict(album, id=collection, title="Billboard", **{
                    "release-group": dict(group, **{"secondary-types": ["Compilation"]})})
                tagged = {"id": recording, "title": title, "artist-credit": credit, "releases": [comp]}
                indexed = dict(tagged, id=alt, score=100, releases=[album])
                sent, prompts = [], []

                def answer(url, **kwargs):
                    params = kwargs["params"]
                    sent.append((url, params.get("query")))
                    if url.endswith("/artist/"):
                        return reply(200, {"artists": [person]})
                    if url.endswith("/recording/" + recording):
                        return reply(200, dict(tagged, releases=[album]) if advanced else tagged)
                    if url.endswith("/release"):
                        self.assertFalse(advanced)
                        return reply(200, {"releases": []})
                    self.assertEqual(params["query"], f'recording:"{title}" AND arid:{artist}')
                    count = sent.count(sent[-1])
                    if count <= 4:
                        return reply(503, **{"Retry-After": "1"})
                    return reply(200, {"recordings": [indexed]})

                def choose(results, **kwargs):
                    prompts.append(kwargs)
                    if advanced and len(prompts) == 1:
                        return "advanced-search", None, {"artist": name}
                    if len(prompts) == 1 + advanced:
                        self.assertIn("503", kwargs["musicbrainz_retry"]["message"])
                        self.advance(2)
                        return "retry-musicbrainz", None, {}
                    self.assertIsNone(kwargs["musicbrainz_retry"])
                    self.assertTrue(any(c.release_mbid == release and c.artist_album for c in results))
                    if not advanced:
                        self.assertTrue(any(c.release_mbid == collection for c in results))
                    return "exit-album", None, {}

                self.http.get.side_effect = answer
                with patch.object(core, "credential_file", return_value=path), \
                     patch.object(scan, "_manual_choose_release", side_effect=choose):
                    scan.run_manual_compilation_album(
                        core.AlbumDir(path.parent, [track.path]), [track], http=self.http,
                        config_file=path, cfg={"mode": "read"}, sources=[], cache=path.parent,
                        format_order=[], summary=core.Summary(), api_queried=set(), unresolved_items=[],
                        state={}, local_artwork_lookup=lambda *a, **kw: [], musicbrainz_results_first=True)
                self.assertEqual(len(prompts), 2 + advanced)
                self.assertEqual([url.split("/ws/2/")[1] for url, _ in sent],
                                 ["recording/" + recording] + ["artist/"] * advanced + ["recording/"] * 4
                                 + ([] if advanced else ["release", "release"]) + ["recording/"])
                self.assertFalse(track.path.exists())

    def test_comp_exact_and_alias_search_share_recording_details(self):
        from types import SimpleNamespace
        artist, recording, alt = [f"{i:08x}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for i in range(1, 4)]
        track = SimpleNamespace(artist="Artist", title="Song", artist_mbid=artist, recording_mbid=recording)
        credit = [{"artist": {"id": artist, "name": track.artist}}]
        tagged = {"id": recording, "artist-credit": credit, "releases": []}
        sparse = dict(tagged, id=alt, score=100)
        def answer(url, **kwargs):
            if url.endswith("/recording/"):
                return reply(200, {"recordings": [] if "release:" in kwargs["params"]["query"]
                                   else [dict(tagged, score=100), sparse]})
            return reply(200, tagged if url.endswith(recording) else sparse)
        self.http.get.side_effect = answer
        with patch.object(core, "mb_headers", return_value=({}, None)):
            result = compilation.resolve_interactive_identity_matches(
                core, self.http, None, {}, track, self.options)
        self.assertEqual(result.identity_status, "valid")
        self.assertFalse(result.candidates)
        paths = [c.args[0] for c in self.http.get.call_args_list]
        self.assertEqual(sum(p.endswith(recording) for p in paths), 1)
        self.assertEqual(sum(p.endswith(alt) for p in paths), 1)
        self.assertEqual(sum(p.endswith("/recording/") for p in paths), 3)

        # A Single can be ineligible as an exact COMP edition and still
        # qualify through the normal Artist/title suggestion rules.
        single = {"id": alt, "title": "Song", "artist-credit": credit,
                  "status": "Official", "release-group": {"primary-type": "Single"}}
        self.http.get.reset_mock()
        self.http.get.side_effect = [reply(200, dict(tagged, releases=[single])),
                                     reply(200, {"recordings": [dict(tagged, score=100)]})]
        with patch.object(core, "mb_headers", return_value=({}, None)):
            result = compilation.resolve_interactive_identity_matches(
                core, self.http, None, {}, track, self.options)
        self.assertEqual([(c.release_mbid, c.release_class) for c in result.candidates], [(alt, "single")])
        self.assertEqual(self.http.get.call_count, 2)

    def test_andy_williams_recording_and_supplement_get_independent_attempts(self):
        from types import SimpleNamespace
        artist, recording, compilation_id, album_id = [
            f"{i:08x}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for i in range(1, 5)]
        track = SimpleNamespace(artist="Andy Williams", title="Can't Get Used to Losing You",
                                artist_mbid=artist, recording_mbid=recording)
        credit = [{"artist": {"id": artist, "name": track.artist}}]
        group = {"primary-type": "Album"}
        album = {"id": album_id, "title": "Artist album", "artist-credit": credit,
                 "release-group": group, "status": "Official"}
        comp = dict(album, id=compilation_id, title="Billboard", **{
            "release-group": dict(group, **{"secondary-types": ["Compilation"]})})
        exact = {"id": recording, "artist-credit": credit, "title": track.title, "releases": [comp]}
        indexed = {"recordings": [dict(exact, score=100, releases=[album])]}
        starts, requests_sent = [], []
        def send(url, **kwargs):
            starts.append(self.now)
            requests_sent.append((url, kwargs["params"]))
            self.assertEqual(kwargs["timeout"], 7)
            self.assertEqual(kwargs["headers"]["Authorization"], "Bearer disposable")
            self.advance(0.2)
            if len(starts) == 3:
                return reply(200, exact)
            if len(starts) == 7:
                return reply(200, indexed)
            return reply(503, **{"Retry-After": "2" if len(starts) == 5 else "1"})

        self.http.get.side_effect = send
        with TemporaryDirectory() as folder, providers.musicbrainz_lookup() as lookup, \
             patch.object(core, "debug_log") as log:
            path = Path(folder) / "musicbrainz.json"
            cfg = {"source_policies": {"musicbrainz": {"source_override": False}}}
            original = json.dumps(dict(options=vars(self.options), access_token="disposable", oauth_enabled=True))
            path.write_text(original, encoding="utf-8")
            with patch.object(core, "credential_file", return_value=path):
                result = compilation.resolve_interactive_identity_matches(
                    core, self.http, path, cfg, track, compilation.credential_options(core, path, cfg))
            self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertEqual(len(starts), 7)
        self.assertEqual(requests_sent, [requests_sent[0]] * 3 + [requests_sent[3]] * 4)
        self.assertTrue(requests_sent[0][0].endswith("/recording/" + recording))
        self.assertEqual(requests_sent[3][1]["query"], f'recording:"{track.title}" AND arid:{artist}')
        for start, expected in zip(starts, (0, 1.2, 2.4, 3.45, 4.65, 6.85, 8.05)):
            self.assertAlmostEqual(start - starts[0], expected)
        failures = [c.args[0].split("attempt=")[1].split()[0] for c in log.call_args_list
                    if "musicbrainz.request " in c.args[0]]
        self.assertEqual(failures, ["1/4", "2/4", "1/4", "2/4", "3/4"])
        self.assertIsNone(lookup.retry_info())
        self.assertEqual(result.identity_status, "valid")
        self.assertEqual({c.release_mbid for c in result.candidates}, {compilation_id, album_id})

    def test_blue_velvet_artist_then_recording_search_and_release_lookup(self):
        from types import SimpleNamespace
        artist, recording, release = [f"{i:08x}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for i in range(1, 4)]
        track = SimpleNamespace(artist="Bobby Vinton", title="Blue Velvet")
        person = dict(id=artist, name=track.artist, score=100)
        album = {"id": release, "title": track.title, "status": "Official",
                 "release-group": {"primary-type": "Album"}}
        hit = {"id": recording, "artist-credit": [{"artist": person}], "title": track.title,
               "score": 100, "releases": [album]}
        self.http.get.side_effect = [
            *[reply(503)] * 3, reply(200, {"artists": [person]}),
            *[reply(503)] * 3, reply(200, {"recordings": [hit]}),
            requests.ConnectTimeout(), requests.ReadTimeout(), reply(503), reply(200, album),
        ]
        with providers.musicbrainz_lookup() as lookup, \
             patch.object(core, "mb_headers", return_value=({}, None)):
            result = compilation.resolve_advanced_interactive_matches(
                core, self.http, None, {}, track, self.options, {"artist": track.artist})
            self.assertEqual([c.release_mbid for c in result.candidates], [release])
            self.assertEqual(compilation._request_musicbrainz_entity(
                self.http, core.MB_BASE + "/release/" + release, {"fmt": "json"}, {},
                self.options, "Release"), (album, ""))
            self.assertIsNone(lookup.retry_info())
        urls = [c.args[0].split("/ws/2/")[1] for c in self.http.get.call_args_list]
        self.assertEqual(urls, ["artist/"] * 4 + ["recording/"] * 4 + ["release/" + release] * 4)

    def test_exhaustion_is_per_query_and_does_not_bypass_server_pause(self):
        starts = []
        def unavailable(url, **kwargs):
            starts.append(self.now)
            self.advance(0.2)
            return reply(503, **{"Retry-After": "2"})

        self.http.get.side_effect = unavailable
        with providers.musicbrainz_lookup() as lookup:
            for entity in ("first", "second", "first"):
                self.assertIn("503", self.lookup(entity)[1])
            self.assertTrue(lookup.retry_info())
            self.assertEqual(len(starts), 8)
        with providers.musicbrainz_lookup(True):
            self.http.get.side_effect = [reply(200)]
            self.assertEqual(self.lookup("second"), ({}, ""))
        self.assertEqual(self.http.get.call_count, 9)
        for a, b in zip(starts, starts[1:] + [self.now]):
            self.assertAlmostEqual(b - a, 2.2)

    def test_same_endpoint_distinct_params_and_tracks_use_json_with_override_off(self):
        cfg = {"source_policies": {"musicbrainz": {"source_override": False}}}
        starts = []
        def send(url, **kwargs):
            self.assertEqual(kwargs["timeout"], 3.0)
            starts.append(self.now)
            return reply(200 if len(starts) % 2 == 0 else 503)

        self.http.get.side_effect = send
        with TemporaryDirectory() as folder:
            path = Path(folder) / "musicbrainz.json"
            original = json.dumps(dict(options=dict(min_delay=1.07, recording_timeout=3, retry_max=2)))
            path.write_text(original, encoding="utf-8")
            with patch.object(core, "credential_file", return_value=path):
                for _ in range(2):
                    with providers.musicbrainz_lookup() as lookup:
                        for name in ("title", "alias"):
                            self.assertEqual(compilation._request_musicbrainz_entity(
                                self.http, core.MB_BASE + "/recording/", {"query": name, "fmt": "json"},
                                {}, core.musicbrainz_settings(path, cfg), "Recording search"), ({}, ""))
                        self.assertEqual(list(lookup.attempts.values()), [2, 2])
                        self.assertIsNone(lookup.retry_info())
            self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertEqual(len(starts), 8)
        for first, second in zip(starts, starts[1:]):
            self.assertAlmostEqual(second - first, 1.07)

    def test_cancellation_counts_only_dispatched_metadata_and_redirects_share_an_attempt(self):
        old, new = [f"{i:08x}-aaaa-4aaa-aaaa-aaaaaaaaaaaa" for i in (1, 2)]
        destination = core.MB_BASE + "/recording/" + new
        moved = reply(301, Location=destination)
        success = reply(200, {"id": new})
        success.url = destination
        self.http.get.side_effect = [moved, reply(503), success]
        with providers.musicbrainz_lookup() as lookup:
            self.assertEqual(self.lookup(old), ({"id": new}, ""))
            self.assertEqual(list(lookup.attempts.values()), [2])
        self.assertEqual(self.http.get.call_count, 3)
        with providers.musicbrainz_lookup() as lookup:
            start = self.now
            with patch.object(core, "ui_cancelled", side_effect=lambda: self.now > start):
                with self.assertRaises(core.InteractionCancelled):
                    self.lookup("queued")
            self.assertFalse(lookup.attempts)
        self.assertEqual(self.http.get.call_count, 3)

        stopped = False
        def stop_while_in_flight(*args, **kwargs):
            nonlocal stopped
            stopped = True
            return reply(503)
        self.http.get.side_effect = stop_while_in_flight
        with providers.musicbrainz_lookup() as lookup, patch.object(
                core, "ui_cancelled", side_effect=lambda: stopped):
            with self.assertRaises(core.InteractionCancelled):
                self.lookup("inflight")
            self.assertEqual(list(lookup.attempts.values()), [1])
        self.assertEqual(self.http.get.call_count, 4)

    def test_caa_multipicture_jpeg_previews_only_the_main_picture(self):
        art = BytesIO()
        Image.new("RGB", (90, 70), "red").save(
            art, "MPO", save_all=True, append_images=[Image.new("RGB", (45, 35), "blue")])
        response = reply(200)
        response.content = art.getvalue()
        response.iter_content.return_value = [response.content]
        with Image.open(BytesIO(response.content)) as original:
            self.assertEqual((original.format, original.n_frames), ("MPO", 2))
            expected = original.convert("RGB").tobytes()
        from webgui.catalog import Catalog
        self.http.get.return_value = response
        root = Path(self.enterContext(TemporaryDirectory()))
        service = Mock()
        service._recent_artwork = _RecentArtwork()
        service.catalog = Catalog(root, root, root, root, cache=root)
        with patch.object(core, "Http", return_value=self.http):
            result = Services.musicbrainz_artwork_preview(service, {
                "release_id": "2f8df4a1-0d9f-44e1-8eee-54bac9a4c132"})
        with Image.open(service.catalog.image_source(result["image"])) as main:
            self.assertEqual((main.format, main.size), ("PNG", (90, 70)))
            self.assertEqual(main.convert("RGB").tobytes(), expected)
        self.assertEqual(self.http.get.call_count, 1)

    def test_mpo_candidate_conversion_is_provider_scoped_and_bounded(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        url = "https://example.invalid/cover.jpg"

        def download(provider, body):
            response = requests.Response()
            response.status_code = 200
            response.raw = BytesIO(body)
            self.http.get.return_value = response
            return core.download_candidates(self.http, [core.Ref(provider, "cover", url)], [provider], root)

        main = Image.new("RGB", (60, 40), "red")
        mpo = BytesIO()
        main.save(mpo, "MPO", save_all=True, append_images=[Image.new("RGB", (30, 20), "blue")])
        candidates, errors = download("deezer", mpo.getvalue())
        self.assertFalse(candidates)
        self.assertIn("unsupported", str(errors).lower())
        with patch.object(core, "MAX_IMAGE_PIXELS", 2000):
            candidates, errors = download("musicbrainz", mpo.getvalue())
            self.assertFalse(candidates)
            self.assertIn("decoded-image limit", str(errors))
        jpeg = BytesIO()
        main.save(jpeg, "JPEG")
        candidates, errors = download("coverartarchive", jpeg.getvalue())
        self.assertFalse(errors)
        self.assertEqual(candidates[0].path.read_bytes(), jpeg.getvalue())

    def test_group_art_converts_decodable_format_after_release_connection_failure(self):
        art = BytesIO()
        Image.new("RGB", (80, 60), "blue").save(art, "GIF")
        ok = reply(200)
        ok.content = art.getvalue()
        ok.iter_content.return_value = [ok.content]
        self.http.get.side_effect = [requests.ConnectionError(), ok]
        service = Mock()
        service._recent_artwork = _RecentArtwork()
        service.catalog.image.side_effect = lambda data: data
        with patch.object(core, "Http", return_value=self.http):
            result = Services.musicbrainz_artwork_preview(service, {
                "release_id": "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb",
                "release_group_id": "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"})
        self.assertEqual(result["entity"], "release-group")
        with Image.open(BytesIO(result["image"])) as image:
            self.assertEqual((image.format, image.size), ("PNG", (80, 60)))

    def test_missing_front_skips_repeat_but_preserves_group_fallback(self):
        image = BytesIO()
        Image.new("RGB", (32, 32)).save(image, "PNG")
        ok = reply(200)
        ok.content = image.getvalue()
        ok.iter_content.return_value = [ok.content]
        self.http.get.side_effect = [reply(404), ok, ok]
        service = Mock()
        service._recent_artwork = _RecentArtwork()
        value = {"release_id": "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb",
                 "release_group_id": "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"}
        with patch.object(core, "Http", return_value=self.http):
            for index, entity in enumerate(("release-group", "release-group", "release")):
                result = Services.musicbrainz_artwork_preview(service, value)
                self.assertEqual(result["entity"], entity)
                if index == 1:
                    self.assertEqual(self.http.get.call_count, 2)
                    self.advance(61)
        self.assertEqual(self.http.get.call_count, 3)

    def test_public_connections_reused_without_sharing_session_state(self):
        first, second = core.Http().s, core.Http().s
        first.cookies.set("test", "one")
        first.headers["Authorization"] = "test"
        self.assertNotIn("test", second.cookies)
        self.assertNotIn("Authorization", second.headers)
        for host in ("musicbrainz.org", "coverartarchive.org", "archive.org", "example.archive.org"):
            url = "https://" + host + "/"
            self.assertIs(first.get_adapter(url), second.get_adapter(url))
        for url in ("https://musicbrainz.org.invalid/", "https://local.example/"):
            self.assertIsNot(first.get_adapter(url), second.get_adapter(url))

    def test_stop_cover_before_group_fallback_and_mid_stream(self):
        from interaction.status import use_adapter
        from webgui.jobs import AlbumSearchActivity
        service = Mock()
        service._recent_artwork = _RecentArtwork()
        value = {"release_id": "cccccccc-cccc-4ccc-bccc-cccccccccccc",
                 "release_group_id": "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"}
        for status in (404, 200):
            activity = AlbumSearchActivity()
            response = reply(status)

            def chunks():
                yield b"first"
                activity.stop_event.set()
                yield b"second"
                self.fail("stream continued after STOP")

            def fetch(*args, **kwargs):
                if status == 404:
                    activity.stop_event.set()
                response.iter_content.return_value = chunks()
                return response

            with use_adapter(activity), patch.object(core.Http, "get", side_effect=fetch) as get:
                with self.assertRaises(core.InteractionCancelled):
                    Services.musicbrainz_artwork_preview(service, value)
                get.assert_called_once()
                response.close.assert_called_once()
                service.catalog.image.assert_not_called()
