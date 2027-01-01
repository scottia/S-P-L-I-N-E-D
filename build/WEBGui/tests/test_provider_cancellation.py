"""STOP at provider dispatch boundaries. No provider or credential service is contacted."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from unittest import TestCase
from unittest.mock import Mock, patch

import requests

from webgui import provider_requests as providers
from webgui.services import core, scan
from webgui.jobs import AlbumSearchActivity, JobAdapter
from interaction.status import use_adapter


def response(status=200, **data):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(data).encode()
    result._content_consumed = True
    return result


class ProviderCancellation(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.release = core.Release("release", "Title", "Artist", "group", None)
        self.mb = self.enterContext(patch.object(providers, "musicbrainz", providers.MusicBrainzRequests()))
        self.credential = self.root / "musicbrainz.json"
        self.enterContext(patch.object(core, "credential_file", return_value=self.credential))
        self.options = dict(min_delay=1.07, recording_timeout=7, retry_max=4)
        self.credential.write_text(json.dumps(dict(options=self.options)))
        self.send = self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send"))
        self.stopped = Event()

    def job(self, kind):
        queue = Mock()
        queue.cancel_requested.side_effect = lambda job_id: self.stopped.is_set()
        adapter = JobAdapter(queue, "fixture", kind)
        adapter.progress = Mock()
        return adapter

    def test_artist_albums_stop_in_apple_sibling_retry_interval(self):
        clock = self.enterContext(patch.object(providers, "time"))
        clock.perf_counter.return_value = 100
        clock.monotonic.return_value = 100

        def wait(seconds):
            self.stopped.set()
            clock.perf_counter.return_value += seconds

        clock.sleep.side_effect = wait
        self.send.side_effect = [response(results=[]) for _ in range(3)] + [response(503), response()]
        with use_adapter(self.job("scan")), self.assertRaises(core.InteractionCancelled):
            core.discover_all(core.Http(), self.root, {}, self.release, ["itunes"])
        self.assertTrue(self.stopped.is_set())
        self.assertEqual(self.send.call_count, 4)
        self.assertIn("release-group=group", self.send.call_args.args[0].url)

    def test_stop_queued_secondary_renewal_or_metadata_leaves_authority_unused(self):
        waiting = Event()
        lock = Lock()

        class Authority:
            def __enter__(self):
                waiting.set()
                lock.acquire()

            def __exit__(self, *args):
                lock.release()

        def run(activity):
            with use_adapter(activity):
                core.discover_all(core.Http(), self.root, {}, self.release, ["itunes"])

        self.mb.lock = Authority()
        self.send.return_value = response(results=[])
        for expired in (True, False):
            with self.subTest(expired=expired), ThreadPoolExecutor(1) as pool:
                waiting.clear()
                self.send.reset_mock()
                original = json.dumps(dict(options=self.options, oauth_enabled=True, client_id="id",
                                           client_secret="secret", refresh_token="rotate", access_token="token",
                                           expires_at_unix=1 if expired else 4102444800))
                self.credential.write_text(original)
                activity = AlbumSearchActivity()
                with lock:
                    future = pool.submit(run, activity)
                    self.assertTrue(waiting.wait(5))
                    activity.stop_event.set()
                with self.assertRaises(core.InteractionCancelled):
                    future.result(timeout=5)
                self.assertEqual(self.send.call_count, 3)  # Apple text requests only
                self.assertIsNone(self.mb.last_start)
                self.assertEqual(self.credential.read_text(), original)

    def test_comp_stop_blocks_download_redirect_and_next_candidate(self):
        self.enterContext(patch.object(core, "CANDIDATE_DOWNLOAD_WORKERS", 1))
        images = [dict(image=f"https://fixture.invalid/{n}", front=True, approved=True) for n in range(2)]

        def send(request, **kwargs):
            if "coverartarchive.org" in request.url:
                return response(images=images)
            if self.stopped.is_set():
                return response(404)
            self.stopped.set()
            redirect = response(302)
            redirect.request = request
            redirect.url = request.url
            redirect.headers["Location"] = "https://fixture.invalid/redirect"
            return redirect

        self.send.side_effect = send
        with use_adapter(self.job("comp")), self.assertRaises(core.InteractionCancelled):
            cfg = {"output": {"file_formats": ["jpeg"]}}
            scan._manual_remote_candidates(core.Http(), self.root, cfg, self.release,
                                           ["coverartarchive"], self.root / "cache", set(), {})
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(self.send.call_args.args[0].url, images[0]["image"])

    def test_concurrent_provider_workers_observe_only_their_own_stop(self):
        entered, resume = Event(), Event()

        def send(request, **kwargs):
            entered.set()
            if not resume.wait(5):
                raise requests.ReadTimeout()
            return response(results=[])

        def run(adapter):
            with use_adapter(adapter):
                return core.discover_all(core.Http(), self.root, {}, self.release, ["itunes"])

        self.send.side_effect = send
        with ThreadPoolExecutor(2) as pool:
            stopped = pool.submit(run, self.job("scan"))
            try:
                self.assertTrue(entered.wait(5))
                self.stopped.set()
                independent = pool.submit(run, AlbumSearchActivity())
            finally:
                resume.set()
            with self.assertRaises(core.InteractionCancelled):
                stopped.result(timeout=5)
            self.assertEqual(independent.result(timeout=5), ([], []))
        self.assertEqual(self.send.call_count, 5)  # One stopped call, then three Apple and one MB.

    def test_stop_during_itunes_prevents_lastfm_assistance(self):
        def send(request, **kwargs):
            self.stopped.set()
            return response(results=[])

        self.send.side_effect = send
        with patch.object(core, "discover_lastfm") as lastfm, use_adapter(self.job("scan")), \
                self.assertRaises(core.InteractionCancelled):
            core.discover_all(core.Http(), self.root, {}, self.release, ["lastfm", "itunes"])
        self.assertEqual(self.send.call_count, 1)
        lastfm.assert_not_called()

    def test_stop_blocks_next_provider_and_followup_in_same_provider(self):
        self.enterContext(patch.object(core, "PROVIDER_DISCOVERY_WORKERS", 1))

        def send(request, **kwargs):
            self.stopped.set()
            return response(results=[])

        self.send.side_effect = send
        for fallback in (False, True):
            self.stopped.clear()
            self.send.reset_mock()
            sources = ["itunes", "coverartarchive"]
            with self.subTest(fallback=fallback), use_adapter(self.job("comp")), \
                    self.assertRaises(core.InteractionCancelled):
                if fallback:
                    core.discover_fallback(core.Http(), self.root, {}, "Artist", "Title", sources, "release")
                else:
                    core.discover_all(core.Http(), self.root, {}, self.release, sources)
            self.send.assert_called_once()

    def test_inflight_renewal_can_rotate_token_but_cannot_redirect_or_start_metadata(self):
        for status, slow_redirect in ((200, False), (307, False), (307, True)):
            with self.subTest(status=status, slow_redirect=slow_redirect):
                self.stopped.clear()
                self.mb.last_start = None
                self.send.reset_mock()
                self.credential.write_text(json.dumps(dict(
                    options=self.options, oauth_enabled=True, client_id="id", client_secret="secret",
                    refresh_token="old", access_token="expired", expires_at_unix=1)))

                def body(*args, **kwargs):
                    self.stopped.set()
                    yield b"redirect"

                def send(request, **kwargs):
                    if request.method == "GET":
                        return response(results=[])
                    if self.stopped.is_set():
                        return response(400)
                    result = response(status, access_token="new", refresh_token="rotated", expires_in=3600)
                    result.request = request
                    result.url = request.url
                    if status == 307:
                        result.headers["Location"] = request.url
                    if slow_redirect:
                        result._content = result._content_consumed = False
                        result.raw = Mock(spec=[])
                        result.iter_content = body
                    else:
                        self.stopped.set()
                    return result

                self.send.side_effect = send
                with use_adapter(self.job("comp")), self.assertRaises(core.InteractionCancelled):
                    core.discover_all(core.Http(), self.root, {}, self.release, ["itunes"])
                self.assertTrue(self.stopped.is_set())
                self.assertEqual([call.args[0].method for call in self.send.call_args_list],
                                 ["GET", "GET", "GET", "POST"])
                self.assertEqual(json.loads(self.credential.read_text())["refresh_token"],
                                 "rotated" if status == 200 else "old")
