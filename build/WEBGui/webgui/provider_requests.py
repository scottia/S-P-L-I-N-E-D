"""Process-local request pacing and short, bounded provider failure backoffs."""

from collections import OrderedDict
from email.utils import parsedate_to_datetime
from hashlib import sha256
from threading import Lock
import time

import requests


class ProviderRejected(requests.HTTPError):
    """An HTTP rejection with a safe message suitable for operator logs."""


class ProviderDeferred(requests.RequestException):
    """An earlier request failed. No cached payload is used as evidence."""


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

    def check(self, key):
        with self.lock:
            if key in self.failures:
                expiry, reason = self.failures[key]
                if time.monotonic() < expiry:
                    raise ProviderDeferred(f"{reason} (retry deferred)")
                del self.failures[key]

    def defer(self, key, seconds, reason):
        with self.lock:
            self.failures[key] = time.monotonic() + seconds, reason
            self.failures.move_to_end(key)
            if len(self.failures) > 256:
                self.failures.popitem(last=False)


class MusicBrainzRequests:
    """Share the rate limit across jobs even when each creates a new session."""

    def __init__(self):
        self.lock = Lock()
        self.last_start = None
        self.failures = Backoff()

    def get(self, http, url, *, params, headers, attempts, timeout, min_delay, on_retry=None):
        if attempts <= 0:
            raise ProviderDeferred("MusicBrainz attempt budget is zero")
        # Fingerprint the request so searches and credentials stay out of the cache.
        key = sha256(repr((url, sorted(params.items()), sorted(headers.items()))).encode()).digest()
        # At most one retry for a transient server error. A full timeout has
        # already used the interactive wait budget. Never sleep through a 429.
        limit = min(attempts, 2)
        for attempt in range(limit):
            with self.lock:
                self.failures.check("server")
                self.failures.check(key)
                if self.last_start is not None:
                    wait = max(1.0, min_delay) - (time.monotonic() - self.last_start)
                    if wait > 0:
                        time.sleep(wait)
                self.last_start = time.monotonic()
                try:
                    response = http.get(url, params=params, headers=headers, timeout=timeout)
                except requests.RequestException as exc:
                    self.failures.defer(key, 15, f"MusicBrainz transport failure: {type(exc).__name__}")
                    raise
                status = int(response.status_code)
                if status == 404:
                    self.failures.defer(key, 30, "MusicBrainz returned HTTP 404")
                    return response
                if status != 429 and not 500 <= status <= 599:
                    return response
                reason = f"MusicBrainz returned HTTP {status}"
                delay = retry_after(response)
                if delay or status == 429:
                    self.failures.defer("server", delay or 30, reason)
                    return response
                if attempt + 1 == limit or time.monotonic() - self.last_start >= timeout:
                    self.failures.defer(key, 30, reason)
                    return response
            if on_retry:
                on_retry(attempt, limit - 1, f"HTTP {status}")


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
