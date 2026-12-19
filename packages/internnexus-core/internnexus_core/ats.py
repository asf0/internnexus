"""Shared synchronous HTTP plumbing for ATS source adapters."""

from __future__ import annotations

import hashlib
import logging
import math
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, Self

import httpx
import pydantic_core
from tenacity import RetryCallState, Retrying, retry_if_exception

logger = logging.getLogger(__name__)

#: Attempts for a request the provider rate-limited (429). Rate limits clear
#: within seconds to a minute, so these wait longer and try more often than
#: other transient failures; giving up early loses the whole board for a run.
RATE_LIMITED_ATTEMPTS = 6
#: Attempts for other transient failures (timeouts, transport errors, 5xx).
TRANSIENT_ATTEMPTS = 3
#: Longest single wait before retrying a 429, including a ``Retry-After`` value.
MAX_RATE_LIMIT_WAIT_SECONDS = 60.0
#: Largest response body accepted for one request. The biggest real boards are
#: a few MiB; the cap only stops a hostile or broken endpoint from exhausting memory.
DEFAULT_MAX_RESPONSE_BYTES = 64 * 1024 * 1024
#: Wall-clock limit for one request, headers and body together. The client's
#: ``timeout`` applies to each network operation, so a server trickling bytes
#: could otherwise hold a worker thread for as long as it likes.
DEFAULT_REQUEST_DEADLINE_SECONDS = 120.0
#: How much of an error response's body is kept (for logging); the rest is dropped unread.
_ERROR_BODY_LIMIT = 64 * 1024


class ATSResponseError(httpx.HTTPError):
    """A response was too large or too slow to read.

    Not retried (it is neither a transport error nor a retryable status): a
    second attempt would only repeat the download. Callers treat it like any
    other failed fetch, so the board is failed, never read as empty.
    """


def is_retryable_ats_error(exc: BaseException) -> bool:
    """Return whether an ATS request failure is safe to retry."""
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return False


def is_rate_limited(exc: BaseException | None) -> bool:
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429


def retry_after_seconds(response: httpx.Response) -> float | None:
    """Parse a positive ``Retry-After`` header in seconds (HTTP-dates and non-positive values are ignored)."""
    value = response.headers.get("retry-after")
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


class AdaptivePacer:
    """Spaces out request starts for one client, adapting to rate limits.

    Starts with no spacing. Every 429 doubles the gap between request starts
    (up to ``max_interval``) and pauses all requests briefly, or for the
    provider's ``Retry-After``; every success shrinks the gap a little, so the
    rate climbs back once the provider stops throttling. Thread-safe: board
    fetches and per-job detail requests run in worker threads and share one
    client per source.
    """

    def __init__(
        self,
        *,
        min_interval: float = 0.05,
        max_interval: float = 2.0,
        decay: float = 0.98,
        default_pause: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._min_interval = min_interval
        self._max_interval = max_interval
        self._decay = decay
        self._default_pause = default_pause
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._interval = 0.0
        self._next_start = 0.0
        self._paused_until = 0.0
        self._last_throttle = float("-inf")

    @property
    def interval(self) -> float:
        return self._interval

    def wait_turn(self) -> None:
        """Block until this request may start."""
        with self._lock:
            now = self._clock()
            start = max(now, self._next_start, self._paused_until)
            self._next_start = start + self._interval
        if start > now:
            self._sleep(start - now)
        # A 429 recorded while this request waited for its slot pauses it too.
        while True:
            with self._lock:
                remaining = self._paused_until - self._clock()
            if remaining <= 0:
                return
            self._sleep(remaining)

    def record_success(self) -> None:
        with self._lock:
            self._interval *= self._decay
            # Well below the first throttle's interval, so spacing lasts for
            # dozens of successes after a 429 instead of vanishing after one.
            if self._interval < self._min_interval / 4:
                self._interval = 0.0

    def record_throttle(self, retry_after: float | None = None) -> None:
        with self._lock:
            now = self._clock()
            # Concurrent requests rejected in one burst are one signal: widen
            # the gap once per interval, not once per 429, or a single burst
            # jumps straight to ``max_interval``.
            if now - self._last_throttle >= max(self._interval, self._min_interval):
                self._interval = min(self._max_interval, max(self._interval * 2, self._min_interval))
                self._last_throttle = now
            pause = self._default_pause if retry_after is None else min(retry_after, MAX_RATE_LIMIT_WAIT_SECONDS)
            self._paused_until = max(self._paused_until, now + pause)


def _stop(retry_state: RetryCallState) -> bool:
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    limit = RATE_LIMITED_ATTEMPTS if is_rate_limited(exc) else TRANSIENT_ATTEMPTS
    return retry_state.attempt_number >= limit


def _wait(retry_state: RetryCallState) -> float:
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    attempt = retry_state.attempt_number
    if is_rate_limited(exc):
        assert isinstance(exc, httpx.HTTPStatusError)
        retry_after = retry_after_seconds(exc.response)
        if retry_after is not None:
            return min(retry_after, MAX_RATE_LIMIT_WAIT_SECONDS)
        return min(2.0**attempt, 30.0)  # 2, 4, 8, 16, 30 s
    return min(max(0.5 * 2 ** (attempt - 1), 0.5), 2.0)  # 0.5, 1 s


def _decode_json_response(response: httpx.Response) -> Any:
    content = response.content
    if isinstance(content, (bytes, bytearray, memoryview)):
        return pydantic_core.from_json(content)
    return response.json()


#: Response headers that describe the wire encoding, not the body handed back.
_WIRE_HEADERS = frozenset({"content-length", "content-encoding", "transfer-encoding"})


class BaseATSClient:
    """Lifecycle and retry policy shared by synchronous ATS adapters.

    A client instance owns one HTTPX connection pool and one
    :class:`AdaptivePacer` for the duration of a source run. Rate-limited
    requests (429) retry up to ``RATE_LIMITED_ATTEMPTS`` times with long
    waits, and slow every later request on the client; other transient
    failures retry up to ``TRANSIENT_ATTEMPTS`` times; other client errors
    surface immediately.
    """

    _max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES
    _request_deadline_seconds: float = DEFAULT_REQUEST_DEADLINE_SECONDS

    def __init__(
        self,
        timeout_seconds: float = 20.0,
        *,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        request_deadline_seconds: float = DEFAULT_REQUEST_DEADLINE_SECONDS,
    ) -> None:
        self._max_response_bytes = max_response_bytes
        self._request_deadline_seconds = request_deadline_seconds
        self._client = httpx.Client(
            timeout=timeout_seconds,
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=64),
        )
        self._pacer = AdaptivePacer()

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        self.close()

    def _fetch(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """GET ``url`` streaming the body, enforcing the size cap and the overall deadline.

        Returns a fully read response (status, headers, ``content``). Raises
        :class:`ATSResponseError` when the body exceeds ``max_response_bytes`` or
        reading it outlasts ``request_deadline_seconds``.
        """
        deadline = time.monotonic() + self._request_deadline_seconds
        cap = self._max_response_bytes
        with self._client.stream("GET", url, params=params, headers=headers) as response:
            status = response.status_code
            # An error body is only worth a short sample; a 304 has none.
            limit = _ERROR_BODY_LIMIT if status >= 400 else cap
            declared = response.headers.get("content-length", "")
            if status < 400 and declared.isdigit() and int(declared) > cap:
                raise ATSResponseError(f"response from {url} declares {declared} bytes, over the {cap} byte limit")
            chunks: list[bytes] = []
            size = 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > limit:
                    if status >= 400:
                        break
                    raise ATSResponseError(f"response from {url} exceeded the {cap} byte limit")
                if time.monotonic() > deadline:
                    raise ATSResponseError(f"reading {url} exceeded the {self._request_deadline_seconds:g}s deadline")
                chunks.append(chunk)
            headers_out = [(k, v) for k, v in response.headers.multi_items() if k.lower() not in _WIRE_HEADERS]
            return httpx.Response(status, headers=headers_out, content=b"".join(chunks), request=response.request)

    def _get_json(self, url: str, params: Mapping[str, Any] | None = None) -> Any:
        pacer = self._pacer

        def request_json() -> Any:
            pacer.wait_turn()
            response = self._fetch(url, params)
            if response.status_code == 429:
                pacer.record_throttle(retry_after_seconds(response))
            response.raise_for_status()
            pacer.record_success()
            return _decode_json_response(response)

        def log_retry(retry_state: RetryCallState) -> None:
            exc = retry_state.outcome.exception() if retry_state.outcome else None
            logger.debug(
                "Retrying ATS request to %s after %s (attempt %d)",
                url,
                exc or "unknown error",
                retry_state.attempt_number,
            )

        return Retrying(
            stop=_stop,
            wait=_wait,
            retry=retry_if_exception(is_retryable_ats_error),
            before_sleep=log_retry,
            sleep=self._retry_sleep,
            reraise=True,
        )(request_json)

    def _get_json_conditional(
        self,
        url: str,
        params: Mapping[str, Any] | None = None,
        *,
        etag: str | None = None,
        body_sha256: str | None = None,
    ) -> tuple[bool, Any, str | None, str | None]:
        """GET JSON with ETag (304) and raw-body SHA-256 unchanged short-circuit.

        Returns ``(not_modified, payload, new_etag, new_body_sha256)``. When
        ``not_modified`` is ``True``, ``payload`` is ``None`` and JSON decoding
        was skipped completely.
        """
        pacer = self._pacer
        headers = {"If-None-Match": etag} if etag else None

        def request_conditional() -> tuple[bool, Any, str | None, str | None]:
            pacer.wait_turn()
            response = self._fetch(url, params, headers)
            if response.status_code == 304:
                pacer.record_success()
                return True, None, response.headers.get("etag") or etag, body_sha256
            if response.status_code == 429:
                pacer.record_throttle(retry_after_seconds(response))
            response.raise_for_status()
            pacer.record_success()
            content = response.content
            digest = hashlib.sha256(content).hexdigest()
            new_etag = response.headers.get("etag")
            if body_sha256 is not None and digest == body_sha256:
                return True, None, new_etag or etag, digest
            return False, pydantic_core.from_json(content), new_etag, digest

        def log_retry(retry_state: RetryCallState) -> None:
            exc = retry_state.outcome.exception() if retry_state.outcome else None
            logger.debug(
                "Retrying ATS request to %s after %s (attempt %d)",
                url,
                exc or "unknown error",
                retry_state.attempt_number,
            )

        return Retrying(
            stop=_stop,
            wait=_wait,
            retry=retry_if_exception(is_retryable_ats_error),
            before_sleep=log_retry,
            sleep=self._retry_sleep,
            reraise=True,
        )(request_conditional)

    def _retry_sleep(self, seconds: float) -> None:
        time.sleep(seconds)
