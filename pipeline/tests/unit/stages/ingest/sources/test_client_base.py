"""Unit tests for PipelineATSClient._fetch_details."""

from __future__ import annotations

import time
from typing import ClassVar

import httpx
import pytest

from pipeline.stages.ingest.sources.client_base import PartialJobList, PipelineATSClient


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


def test_failed_detail_is_skipped_counted_and_marks_the_board_partial() -> None:
    client, _ = _client({"b": 403})
    with client:
        details = client._fetch_details(["a", "b", "c"], _url)
    assert [item for item, _detail in details] == ["a", "c"]
    assert details.failed == 1
    jobs = client._board_jobs(details, [])
    assert isinstance(jobs, PartialJobList)


def test_gone_only_board_is_not_partial() -> None:
    client, _ = _client({"b": 404})
    with client:
        details = client._fetch_details(["a", "b"], _url)
    assert details.failed == 0
    assert not isinstance(client._board_jobs(details, []), PartialJobList)


def test_many_failures_do_not_fail_the_board() -> None:
    items = [str(i) for i in range(40)]
    client, _ = _client({str(i): 500 for i in range(10)})
    with client:
        details = client._fetch_details(items, _url)
    assert len(details) == 30
    assert details.failed == 10


def test_empty_items_make_no_requests() -> None:
    client, requested = _client({})
    with client:
        assert client._fetch_details([], _url) == []
    assert requested == []
