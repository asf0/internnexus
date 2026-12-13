"""Unit tests for PipelineATSClient._fetch_details."""

from __future__ import annotations

import time
from typing import Any, ClassVar

import httpx
import pytest

from pipeline.stages.ingest.sources.client_base import PipelineATSClient


class _DetailClient(PipelineATSClient):
    settings_attr: ClassVar[str] = "rippling_api_url"
    detail_concurrency: ClassVar[int] = 1  # deterministic ordering of requests


def _client(statuses: dict[str, int], delay: float = 0.0) -> tuple[_DetailClient, list[str]]:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        item = request.url.path.rsplit("/", 1)[1]
        requested.append(item)
        time.sleep(delay)
        status = statuses.get(item, 200)
        return httpx.Response(status, json={"id": item}, request=request)

    client = _DetailClient()
    client._client.close()
    client._client = httpx.Client(transport=httpx.MockTransport(handler))
    return client, requested


def _url(item: str) -> str:
    return f"https://detail.example/{item}"


def test_gone_postings_are_dropped_and_order_is_kept() -> None:
    client, _ = _client({"b": 404, "c": 410})
    with client:
        result = client._fetch_details(["a", "b", "c", "d"], _url)
    assert [item for item, _detail in result] == ["a", "d"]
    assert result[0][1] == {"id": "a"}


def test_one_failed_detail_is_tolerated_and_dropped() -> None:
    client, _ = _client({"b": 403})
    with client:
        result = client._fetch_details(["a", "b", "c"], _url)
    assert [item for item, _detail in result] == ["a", "c"]


def test_failures_beyond_tolerance_fail_the_board_and_cancel_queued_requests() -> None:
    items = [str(i) for i in range(40)]
    # tolerance for 40 items is 2; the delay stands in for network latency so
    # queued requests are still pending when the third failure is seen
    client, requested = _client({"0": 403, "1": 403, "2": 403}, delay=0.02)
    with client, pytest.raises(httpx.HTTPStatusError):
        client._fetch_details(items, _url)
    assert len(requested) < len(items)


def test_empty_items_make_no_requests() -> None:
    client, requested = _client({})
    with client:
        assert client._fetch_details([], _url) == []
    assert requested == []


def test_tolerance_scales_with_board_size(monkeypatch: pytest.MonkeyPatch) -> None:
    items: list[Any] = [str(i) for i in range(100)]
    client, _ = _client({str(i): 403 for i in range(5)})
    with client:
        assert len(client._fetch_details(items, _url)) == 95
