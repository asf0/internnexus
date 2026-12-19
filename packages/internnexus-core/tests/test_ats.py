"""Tests for shared synchronous ATS HTTP behavior."""

from __future__ import annotations

import contextlib
import time
from unittest.mock import MagicMock

import httpx
import pytest

from internnexus_core.ats import (
    AdaptivePacer,
    BaseATSClient,
    RATE_LIMITED_ATTEMPTS,
    TRANSIENT_ATTEMPTS,
    is_retryable_ats_error,
    retry_after_seconds,
)


def _response_error(status_code: int) -> httpx.HTTPStatusError:
    response = httpx.Response(status_code, request=httpx.Request("GET", "https://example.test"))
    return httpx.HTTPStatusError("request failed", request=response.request, response=response)


@pytest.mark.parametrize("status_code", [429, 500, 503])
def test_retryable_ats_statuses(status_code: int) -> None:
    assert is_retryable_ats_error(_response_error(status_code)) is True


@pytest.mark.parametrize("status_code", [400, 401, 404])
def test_non_retryable_ats_statuses(status_code: int) -> None:
    assert is_retryable_ats_error(_response_error(status_code)) is False


def _streams(items: list[httpx.Response | Exception]):
    """Side effect for ``httpx.Client.stream``: hand out each response (or raise each error) in turn."""
    remaining = list(items)

    def stream(_method: str, _url: str, **_kwargs: object):
        item = remaining.pop(0)
        if isinstance(item, Exception):
            raise item
        return contextlib.nullcontext(item)

    return stream


def test_get_json_retries_transient_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    client = object.__new__(BaseATSClient)
    response = httpx.Response(200, json={"jobs": []}, request=httpx.Request("GET", "https://example.test/jobs"))
    client._client = MagicMock()
    client._client.stream.side_effect = _streams([httpx.ConnectError("offline"), response])
    client._pacer = AdaptivePacer()

    monkeypatch.setattr(client, "_retry_sleep", lambda _seconds: None, raising=False)

    assert client._get_json("https://example.test/jobs") == {"jobs": []}
    assert client._client.stream.call_count == 2


def _client_with_responses(monkeypatch: pytest.MonkeyPatch, responses: list[httpx.Response]):
    client = object.__new__(BaseATSClient)
    client._client = MagicMock()
    client._client.stream.side_effect = _streams(list(responses))
    clock = _Clock()
    client._pacer = AdaptivePacer(clock=clock, sleep=clock.sleep)
    sleeps: list[float] = []
    monkeypatch.setattr(client, "_retry_sleep", sleeps.append, raising=False)
    return client, sleeps


def _response(status: int, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status, headers=headers, json={"jobs": []}, request=httpx.Request("GET", "https://example.test/jobs")
    )


def test_rate_limited_request_waits_longer_and_retries_more(monkeypatch: pytest.MonkeyPatch) -> None:
    client, sleeps = _client_with_responses(
        monkeypatch, [_response(429)] * (RATE_LIMITED_ATTEMPTS - 1) + [_response(200)]
    )

    assert client._get_json("https://example.test/jobs") == {"jobs": []}
    assert client._client.stream.call_count == RATE_LIMITED_ATTEMPTS
    assert sleeps == [2.0, 4.0, 8.0, 16.0, 30.0]


def test_rate_limit_gives_up_after_its_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = _client_with_responses(monkeypatch, [_response(429)] * RATE_LIMITED_ATTEMPTS)

    with pytest.raises(httpx.HTTPStatusError):
        client._get_json("https://example.test/jobs")
    assert client._client.stream.call_count == RATE_LIMITED_ATTEMPTS


def test_retry_after_header_sets_the_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    client, sleeps = _client_with_responses(monkeypatch, [_response(429, {"Retry-After": "7"}), _response(200)])

    client._get_json("https://example.test/jobs")

    assert sleeps == [7.0]


def test_retry_after_zero_uses_backoff_and_default_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    client, sleeps = _client_with_responses(monkeypatch, [_response(429, {"Retry-After": "0"}), _response(200)])

    client._get_json("https://example.test/jobs")

    assert sleeps == [2.0]
    assert client._pacer._clock() >= 101.0  # default_pause=1.0 applied instead of 0.0


def test_server_errors_keep_the_short_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    client, sleeps = _client_with_responses(monkeypatch, [_response(503)] * TRANSIENT_ATTEMPTS)

    with pytest.raises(httpx.HTTPStatusError):
        client._get_json("https://example.test/jobs")
    assert client._client.stream.call_count == TRANSIENT_ATTEMPTS
    assert sleeps == [0.5, 1.0]


def test_a_429_slows_later_requests_on_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = _client_with_responses(monkeypatch, [_response(429), _response(200)])

    client._get_json("https://example.test/jobs")

    assert client._pacer.interval > 0


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("12", 12.0),
        ("0.5", 0.5),
        ("0", None),
        ("-5", None),
        ("nan", None),
        ("inf", None),
        ("Wed, 21 Oct 2026 07:28:00 GMT", None),
    ],
)
def test_retry_after_parsing(header: str, expected: float | None) -> None:
    assert retry_after_seconds(_response(429, {"Retry-After": header})) == expected


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_pacer_spaces_requests_after_a_throttle_and_recovers() -> None:
    clock = _Clock()
    pacer = AdaptivePacer(
        min_interval=0.1, max_interval=1.0, decay=0.5, default_pause=2.0, clock=clock, sleep=clock.sleep
    )

    pacer.wait_turn()
    assert clock.slept == []  # no spacing until the provider throttles

    pacer.record_throttle()
    pacer.wait_turn()  # waits out the pause
    pacer.wait_turn()  # then one interval after the previous start
    assert clock.slept == pytest.approx([2.0, 0.1])

    clock.now += 1.0
    pacer.record_throttle()
    clock.now += 1.0
    pacer.record_throttle()
    assert pacer.interval == pytest.approx(0.4)
    clock.now += 1.0
    pacer.record_throttle(retry_after=500)
    assert pacer.interval == pytest.approx(0.8)

    for _ in range(5):
        pacer.record_success()
    assert pacer.interval == pytest.approx(0.025)  # still spaced after several successes
    pacer.record_success()
    assert pacer.interval == 0.0  # decayed below min_interval: back to full speed


def test_a_burst_of_429s_widens_the_gap_once() -> None:
    clock = _Clock()
    pacer = AdaptivePacer(min_interval=0.1, max_interval=2.0, clock=clock, sleep=clock.sleep)

    for _ in range(8):  # concurrent requests rejected together
        pacer.record_throttle()
    assert pacer.interval == pytest.approx(0.1)

    clock.now += 0.2
    pacer.record_throttle()
    assert pacer.interval == pytest.approx(0.2)


def test_a_pause_recorded_while_waiting_for_a_slot_still_applies() -> None:
    clock = _Clock()
    pacer = AdaptivePacer(min_interval=0.1, default_pause=5.0, clock=clock)

    def sleep(seconds: float) -> None:
        clock.slept.append(seconds)
        clock.now += seconds
        if len(clock.slept) == 1:
            pacer.record_throttle()  # another thread's request gets a 429 meanwhile

    pacer._sleep = sleep
    pacer.record_throttle()
    clock.now += 0.5  # first pause partly over; this request books its slot
    pacer.wait_turn()

    assert clock.now >= 100.0 + 0.5 + 0.5 + 5.0


def test_get_json_conditional_handles_304_and_body_digest() -> None:
    import hashlib

    import pydantic_core

    from internnexus_core.ats import BaseATSClient

    body = pydantic_core.to_json({"jobs": [1, 2]})
    digest = hashlib.sha256(body).hexdigest()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("if-none-match") == 'W/"hit"':
            return httpx.Response(304, headers={"ETag": 'W/"hit"'})
        return httpx.Response(200, content=body, headers={"ETag": 'W/"fresh"'})

    with BaseATSClient() as client:
        client._client = httpx.Client(transport=httpx.MockTransport(handler))

        not_mod, payload, etag, sha = client._get_json_conditional(
            "https://example.test/jobs", etag='W/"hit"', body_sha256=digest
        )
        assert not_mod is True
        assert payload is None
        assert etag == 'W/"hit"'
        assert sha == digest

        not_mod2, payload2, etag2, sha2 = client._get_json_conditional(
            "https://example.test/jobs", etag=None, body_sha256=digest
        )
        assert not_mod2 is True
        assert payload2 is None
        assert etag2 == 'W/"fresh"'
        assert sha2 == digest

        not_mod3, payload3, etag3, sha3 = client._get_json_conditional(
            "https://example.test/jobs", etag=None, body_sha256="other"
        )
        assert not_mod3 is False
        assert payload3 == {"jobs": [1, 2]}
        assert etag3 == 'W/"fresh"'
        assert sha3 == digest


# -- response size cap and overall deadline --


def _transport_client(handler, **kwargs):
    client = BaseATSClient(**kwargs)
    client._client = httpx.Client(transport=httpx.MockTransport(handler))
    client._retry_sleep = lambda _seconds: None  # type: ignore[method-assign]
    return client


def _chunked(total: int, chunk: int = 1000, pause: float = 0.0):
    def body():
        sent = 0
        while sent < total:
            if pause:
                time.sleep(pause)
            yield b"x" * min(chunk, total - sent)
            sent += chunk

    return body()


def test_a_body_over_the_cap_fails_the_fetch_instead_of_buffering_it() -> None:
    from internnexus_core.ats import ATSResponseError

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, content=_chunked(10_000))  # no Content-Length: chunked

    with _transport_client(handler, max_response_bytes=4_000) as client:
        with pytest.raises(ATSResponseError, match="exceeded"):
            client._get_json("https://example.test/jobs")
    assert calls == [1]  # not retried: a second download would be just as large


def test_a_declared_length_over_the_cap_is_rejected_before_reading() -> None:
    from internnexus_core.ats import ATSResponseError

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Length": "999999"}, content=b"{}")

    with _transport_client(handler, max_response_bytes=1_000) as client:
        with pytest.raises(ATSResponseError, match="declares"):
            client._get_json_conditional("https://example.test/jobs")


def test_a_slow_body_hits_the_overall_deadline() -> None:
    from internnexus_core.ats import ATSResponseError

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_chunked(1_000, chunk=10, pause=0.02))

    with _transport_client(handler, request_deadline_seconds=0.1) as client:
        with pytest.raises(ATSResponseError, match="deadline"):
            client._get_json("https://example.test/jobs")


def test_a_normal_body_under_the_limits_still_decodes_and_hashes() -> None:
    import hashlib

    import pydantic_core

    body = pydantic_core.to_json({"jobs": list(range(50))})

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"ETag": '"v1"'})

    with _transport_client(handler, max_response_bytes=len(body)) as client:
        assert client._get_json("https://example.test/jobs") == {"jobs": list(range(50))}
        not_mod, payload, etag, sha = client._get_json_conditional("https://example.test/jobs")
    assert (not_mod, etag, sha) == (False, '"v1"', hashlib.sha256(body).hexdigest())
    assert payload == {"jobs": list(range(50))}


def test_a_gzip_body_is_capped_after_decompression() -> None:
    import gzip

    from internnexus_core.ats import ATSResponseError

    bomb = gzip.compress(b"[" + b"0," * 100_000 + b"0]")  # tiny on the wire, ~200 KB decoded

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=bomb, headers={"Content-Encoding": "gzip"})

    assert len(bomb) < 10_000
    with _transport_client(handler, max_response_bytes=10_000) as client:
        with pytest.raises(ATSResponseError):
            client._get_json("https://example.test/jobs")


def test_an_oversized_error_body_is_truncated_and_still_a_status_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=_chunked(1_000_000, chunk=100_000))

    with _transport_client(handler, max_response_bytes=1_000) as client:
        with pytest.raises(httpx.HTTPStatusError):
            client._get_json("https://example.test/jobs")


def test_limits_are_not_retryable_and_default_generously() -> None:
    from internnexus_core.ats import (
        DEFAULT_MAX_RESPONSE_BYTES,
        DEFAULT_REQUEST_DEADLINE_SECONDS,
        ATSResponseError,
    )

    assert is_retryable_ats_error(ATSResponseError("too big")) is False
    assert DEFAULT_MAX_RESPONSE_BYTES == 64 * 1024 * 1024
    assert DEFAULT_REQUEST_DEADLINE_SECONDS == 120.0
    with BaseATSClient() as client:
        assert client._max_response_bytes == DEFAULT_MAX_RESPONSE_BYTES
        assert client._request_deadline_seconds == DEFAULT_REQUEST_DEADLINE_SECONDS
