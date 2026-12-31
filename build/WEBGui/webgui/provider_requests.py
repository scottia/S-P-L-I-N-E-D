"""Process-local request pacing and short, bounded provider failure backoffs."""

from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import math
import re
from email.utils import parsedate_to_datetime
from hashlib import sha256
from threading import Lock
import time
from urllib.parse import urljoin

import requests


_RECORDING_URL = re.compile(
    r"https://musicbrainz\.org/ws/2/recording/([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})"
)


def recording_url_id(url):
    """Only a direct MusicBrainz recording endpoint can establish an alias."""
    match = _RECORDING_URL.fullmatch(url.partition("?")[0]) if isinstance(url, str) else None
    return match[1].lower() if match else ""


class ProviderRejected(requests.HTTPError):
    """An HTTP rejection with a safe message suitable for operator logs."""


class ProviderDeferred(requests.RequestException):
    """An earlier request failed. No cached payload is used as evidence."""

    def __init__(self, message, *, transient=False):
        super().__init__(message)
        self.transient = transient


def retry_after(response):
    value = (getattr(response, "headers", {}) or {}).get("Retry-After")
    if not isinstance(value, str):
        return 0
    try:
        seconds = int(value)
        return min(86400, max(0, seconds))
    except ValueError:
        try:
            return min(86400, max(0, parsedate_to_datetime(value).timestamp() - time.time()))
        except (TypeError, ValueError, OverflowError, OSError, AttributeError):
            return 0


class Backoff:
    """Remember only expiry and a safe diagnostic, never response bodies."""

    def __init__(self):
        self.lock = Lock()
        self.failures = OrderedDict()

    def remaining(self, key):
        with self.lock:
            if key in self.failures:
                return max(0, self.failures[key][0] - time.monotonic())
            return 0

    def check(self, key, *, retry=False):
        with self.lock:
            if key in self.failures:
                expiry, reason, transient = self.failures[key]
                if time.monotonic() < expiry and not (retry and transient):
                    raise ProviderDeferred(f"{reason} (retry deferred)", transient=transient)
                del self.failures[key]

    def defer(self, key, seconds, reason, *, transient=False):
        with self.lock:
            self.failures[key] = time.monotonic() + seconds, reason, transient
            self.failures.move_to_end(key)
            if len(self.failures) > 256:
                self.failures.popitem(last=False)


@dataclass(frozen=True)
class MusicBrainzOptions:
    retry_max: int
    min_delay: float
    recording_timeout: float

    @classmethod
    def from_credentials(cls, credential):
        options = credential.get("options")
        if not isinstance(options, dict):
            raise ValueError("musicbrainz.json requires options for retry_max, min_delay and recording_timeout")
        missing = [name for name in ("retry_max", "min_delay", "recording_timeout") if name not in options]
        if missing:
            raise ValueError("Missing musicbrainz.json options: " + ", ".join(missing))
        attempts = options["retry_max"]
        if isinstance(attempts, str) and attempts.strip().isdecimal():
            attempts = int(attempts)
        if type(attempts) is not int or attempts < 0:
            raise ValueError("musicbrainz.json retry_max must be a nonnegative integer")

        def seconds(name):
            value = options[name]
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                number = None
            if isinstance(value, bool) or number is None or not math.isfinite(number) or number <= 0:
                raise ValueError(f"musicbrainz.json {name} must be a positive finite number")
            return number

        return cls(attempts, seconds("min_delay"), seconds("recording_timeout"))


@dataclass
class MusicBrainzLookup:
    retry: bool
    failure: str = ""
    refresh_failed: bool = False
    # Count dispatched metadata attempts only, never headers or responses.
    attempts: dict[bytes, int] = field(default_factory=dict, repr=False)
    exhausted_503: bool = False

    @property
    def candidate_failover(self):
        return self.exhausted_503 and bool(self.failure) and not self.refresh_failed

    def retry_info(self):
        if not self.failure:
            return None
        remaining = max(musicbrainz.failures.remaining("server"),
                        musicbrainz.failures.remaining("retry-after"))
        return {"message": self.failure, "retry_at": time.time() + remaining if remaining else 0}


_active_lookup = ContextVar("musicbrainz_lookup", default=None)


def current_musicbrainz_lookup():
    """Return the current operation's Retry state, if discovery owns one."""
    return _active_lookup.get()


@contextmanager
def musicbrainz_lookup(retry=False):
    """Keep operator retries and temporary failures scoped to one search."""
    lookup = MusicBrainzLookup(retry is True)
    token = _active_lookup.set(lookup)
    try:
        yield lookup
    finally:
        _active_lookup.reset(token)


class MusicBrainzRequests:
    """Share the rate limit across jobs even when each creates a new session."""

    def __init__(self):
        self.lock = Lock()
        self.refresh_lock = Lock()
        self.last_start = None
        self.failures = Backoff()

    @staticmethod
    def _wait_until(deadline, check_cancelled):
        # Recheck after every wake, including early wakes and STOP checks.
        while (remaining := deadline - time.perf_counter()) > 0:
            time.sleep(min(remaining, 1.0))
            check_cancelled()

    def _send(self, key, lookup, options, check_cancelled, timing, send):
        """One start-to-start interval across WebGUI requests, including retries."""
        try:
            self.failures.check("server")
            self.failures.check(key, retry=lookup.retry and not lookup.refresh_failed)
        except ProviderDeferred as exc:
            if exc.transient:
                lookup.failure = str(exc)
            raise
        previous = self.last_start
        # Short Retry-After pauses govern the next start across queries and
        # sessions. A 429 or excessive pause still defers the operation above.
        pause = self.failures.remaining("retry-after")
        deadline = time.perf_counter() + pause
        if previous is not None:
            deadline = max(deadline, previous + options.min_delay)
        if deadline > time.perf_counter():
            check_cancelled()
            self._wait_until(deadline, check_cancelled)
        check_cancelled()
        self.last_start = time.perf_counter()
        response = None
        try:
            response = send()
            return response
        finally:
            timing(None if previous is None else self.last_start - previous,
                   time.perf_counter() - self.last_start, response)

    def renew(self, url, *, data, headers, options, check_cancelled, timing):
        """Pace the token exchange too. Never replay a potentially rotated token automatically."""
        if not options.retry_max:
            raise ProviderDeferred("MusicBrainz attempt budget is zero")
        lookup = _active_lookup.get() or MusicBrainzLookup(False)
        key = ("renew", sha256(repr((data, options)).encode()).digest())

        def before_redirect(response, **kwargs):
            # Keep a successful in-flight rotation. Only a redirect would
            # dispatch a further request inside requests.post().
            if response.is_redirect:
                try:
                    check_cancelled()
                    # requests drains this body before following Location.
                    # STOP can arrive while that read is still blocked.
                    _ = response.content
                    check_cancelled()
                except Exception:
                    response.close()
                    raise

        check_cancelled()
        with self.lock:
            try:
                response = self._send(
                    key, lookup, options, check_cancelled, timing,
                    lambda: requests.post(url, data=data, headers=headers, timeout=options.recording_timeout,
                                          hooks={"response": before_redirect}),
                )
            except requests.exceptions.SSLError:
                raise
            except (requests.Timeout, requests.ConnectionError) as exc:
                reason = f"MusicBrainz OAuth renewal failed ({type(exc).__name__})"
                delay = 0
            else:
                status = response.status_code
                if status != 429 and not 500 <= status <= 599:
                    return response
                reason = f"MusicBrainz OAuth renewal returned HTTP {status}"
                delay = retry_after(response)
                if status == 429 or delay:
                    self.failures.defer("server", delay or options.recording_timeout, reason, transient=True)
            lookup.failure = reason
            lookup.refresh_failed = True
            self.failures.defer(key, delay or options.recording_timeout, reason, transient=True)
            raise ProviderDeferred(reason, transient=True)

    def get(self, http, url, *, params, headers, options, report, check_cancelled, timing):
        attempts = options.retry_max
        if attempts <= 0:
            raise ProviderDeferred("MusicBrainz attempt budget is zero")
        # Remember no raw query, header or response. A changed policy may retry.
        key = sha256(repr((url, sorted(params.items()), sorted(headers.items()),
                           options)).encode()).digest()
        lookup = _active_lookup.get() or MusicBrainzLookup(False)
        # Share pacing across the process, but only the identical request
        # within this operation can have consumed any of its own allowance.
        used = lookup.attempts.get(key, 0)
        if used >= attempts:
            raise ProviderDeferred(lookup.failure or "MusicBrainz attempt budget exhausted", transient=True)
        # requests follows redirects inside get(), outside our pacing lock's
        # start accounting. Follow permanent recording moves ourselves, using
        # the same timeout, query, failure budget and timer for every hop.
        recording = recording_url_id(url)
        redirects = []
        seen = {recording}
        request_options = {"allow_redirects": False} if recording else {}
        for attempt in range(used + 1, attempts + 1):
            check_cancelled()
            with self.lock:
                try:
                    while True:
                        response = self._send(
                            key, lookup, options, check_cancelled, timing,
                            lambda: http.get(url, params=params, headers=headers,
                                             timeout=options.recording_timeout, **request_options),
                        )
                        # A permitted redirect continues the same logical
                        # attempt. Its outbound start is still paced by _send.
                        lookup.attempts[key] = attempt
                        check_cancelled()
                        if not recording or response.status_code not in (301, 308):
                            break
                        destination = urljoin(url, response.headers.get("Location", "")).partition("?")[0]
                        target = recording_url_id(destination)
                        if not target or target in seen or len(redirects) >= requests.models.DEFAULT_REDIRECT_LIMIT:
                            raise ProviderDeferred("Invalid MusicBrainz recording redirect")
                        seen.add(target)
                        redirects.append(response)
                        url = destination
                    if redirects:
                        response.history = redirects
                except (requests.Timeout, requests.ConnectionError) as exc:
                    lookup.attempts[key] = attempt
                    check_cancelled()
                    if isinstance(exc, requests.exceptions.SSLError):
                        raise
                    reason = f"MusicBrainz transport failure: {type(exc).__name__}"
                    if attempt == attempts:
                        lookup.failure = reason
                        self.failures.defer(key, options.min_delay, reason, transient=True)
                        report(attempt, attempts, reason, 0, options.min_delay)
                        raise
                    delay = 0
                else:
                    status = int(response.status_code)
                    if status == 404:
                        self.failures.defer(key, options.min_delay, "MusicBrainz returned HTTP 404")
                        return response
                    if status != 429 and not 500 <= status <= 599:
                        return response
                    reason = f"MusicBrainz returned HTTP {status}"
                    delay = retry_after(response)
                    # A provider pause applies across sessions. Return control
                    # for a 429 or a pause longer than the configured timeout.
                    cooldown = delay or options.min_delay
                    if status == 429 or delay > options.recording_timeout:
                        self.failures.defer("server", cooldown, reason, transient=True)
                    elif delay:
                        self.failures.defer("retry-after", delay, reason, transient=True)
                    if status == 429 or delay > options.recording_timeout or attempt == attempts:
                        lookup.failure = reason
                        if status == 503 and attempt == attempts:
                            lookup.exhausted_503 = True
                        if not delay and status != 429:
                            self.failures.defer(key, cooldown, reason, transient=True)
                        report(attempt, attempts, reason, 0, cooldown)
                        return response

                # Count time already spent on this attempt. The next _send
                # also checks for intervening requests from another job.
                deadline = max(self.last_start + options.min_delay, time.perf_counter() + delay)
            report(attempt, attempts, reason, max(0, deadline - time.perf_counter()))
            self._wait_until(deadline, check_cancelled)


musicbrainz = MusicBrainzRequests()
deezer_failures = Backoff()
cover_failures = Backoff()


def deezer_search(http, kind, query, limit):
    # A denied endpoint should not delay the remaining providers on every
    # album. Artist and album access can differ. Probe again after expiry.
    deezer_failures.check(kind)
    response = http.get(f"https://api.deezer.com/search/{kind}",
                        params={"q": query, "limit": limit}, timeout=15,
                        headers={"Accept": "application/json"})
    status = response.status_code
    if status != 200:
        mime = response.headers.get("Content-Type", "").lower()
        body = "json" if "json" in mime else "html" if "html" in mime else "other"
        reason = f"Deezer returned HTTP {status} (search/{kind}, {body})"
        if status in (403, 429):
            seconds = retry_after(response) or (300 if status == 403 else 30)
            reason += f". Pausing {kind} searches for {seconds:.0f}s"
            deezer_failures.defer(kind, seconds, reason)
        raise ProviderRejected(reason)
    payload = response.json()
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        # Deezer also returns API errors inside HTTP 200. Never use server
        # messages here as they may echo the query or credentials.
        code = payload["error"].get("code")
        raise ProviderRejected(f"Deezer search/{kind} API error {code if isinstance(code, int) else 'unknown'}")
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("Deezer returned an invalid search response")
    return payload["data"]
