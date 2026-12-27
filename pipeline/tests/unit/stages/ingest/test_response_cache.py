"""Unit tests for the ETag / raw-body response cache and fast-path ingest."""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pydantic_core
import pytest

from pipeline.stages.ingest.board_processing import IngestTotals, process_ingest_board
from pipeline.stages.ingest.response_cache import (
    filter_verified_cache,
    load_response_cache,
    save_response_cache,
)
from pipeline.stages.ingest.source_stream import BoardFetchResult
from pipeline.stages.ingest.sources.client_base import FetchedJobs, UnchangedBoard
from pipeline.stages.ingest.sources.greenhouse import GreenhouseClient
from pipeline.stages.ingest.sources.recruitee import RecruiteeClient
from pipeline.stages.ingest.sources.workable import WorkableClient


def test_response_cache_round_trip_and_filter_verified(tmp_path: Path) -> None:
    cache_path = tmp_path / "board_response_cache.json"
    cache = {
        "greenhouse": {
            "stripe": {"etag": 'W/"abc"', "body_sha256": "deadbeef", "board_hash": "bh1", "job_count": 42},
            "stale": {"etag": 'W/"old"', "body_sha256": "cafebabe", "board_hash": "bh_old", "job_count": 5},
            "pending_board": {"etag": 'W/"p"', "body_sha256": "1234", "board_hash": "bh_p", "job_count": 3},
        }
    }
    save_response_cache(cache, path=cache_path)
    loaded = load_response_cache(path=cache_path)
    assert loaded == cache

    settled = {
        ("greenhouse", "stripe"): "bh1",
        ("greenhouse", "stale"): "bh_new",
    }
    filtered = filter_verified_cache(loaded, settled)
    assert filtered == {"greenhouse": {"stripe": cache["greenhouse"]["stripe"]}}


def test_greenhouse_304_and_body_hash_short_circuit(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "jobs": [
            {
                "id": 1,
                "title": "Software Engineer",
                "company_name": "Stripe",
                "location": {"name": "Remote"},
                "absolute_url": "https://boards.greenhouse.io/stripe/jobs/1",
                "content": "<p>Build systems.</p>",
            }
        ]
    }
    raw_bytes = pydantic_core.to_json(payload)
    digest = hashlib.sha256(raw_bytes).hexdigest()
    sent_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent_headers.append(dict(request.headers))
        if request.headers.get("if-none-match") == 'W/"v1"':
            return httpx.Response(304, headers={"ETag": 'W/"v1"'})
        return httpx.Response(200, content=raw_bytes, headers={"ETag": 'W/"v2"'})

    with GreenhouseClient() as client:
        client._client = httpx.Client(transport=httpx.MockTransport(handler))
        client.enable_response_cache(
            {
                "stripe": {"etag": 'W/"v1"', "body_sha256": digest, "board_hash": "bh_stripe", "job_count": 1},
                "notion": {"etag": None, "body_sha256": digest, "board_hash": "bh_notion", "job_count": 1},
                "linear": {"etag": 'W/"old"', "body_sha256": "different", "board_hash": "bh_lin", "job_count": 1},
            }
        )

        # 1. HTTP 304 hit
        res_304 = client.fetch_jobs("stripe")
        assert isinstance(res_304, UnchangedBoard)
        assert res_304.expected_board_hash == "bh_stripe"
        assert res_304.job_count == 1
        assert sent_headers[0].get("if-none-match") == 'W/"v1"'

        # 2. HTTP 200 with matching body SHA-256 hit (no JSON parse)
        res_200_same = client.fetch_jobs("notion")
        assert isinstance(res_200_same, UnchangedBoard)
        assert res_200_same.expected_board_hash == "bh_notion"
        assert res_200_same.etag == 'W/"v2"'

        # 3. Cache miss -> parsed FetchedJobs with new fingerprint
        res_miss = client.fetch_jobs("linear")
        assert isinstance(res_miss, FetchedJobs)
        assert len(res_miss) == 1
        assert res_miss.etag == 'W/"v2"'
        assert res_miss.body_sha256 == digest


def test_workable_and_recruitee_support_304_fast_path() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("if-none-match") == 'W/"same"'
        return httpx.Response(304, headers={"ETag": 'W/"same"'})

    for cls in (WorkableClient, RecruiteeClient):
        with cls() as client:
            client._client = httpx.Client(transport=httpx.MockTransport(handler))
            client.enable_response_cache(
                {"acme": {"etag": 'W/"same"', "body_sha256": "abc", "board_hash": "bh_acme", "job_count": 7}}
            )
            res = client.fetch_jobs("acme")
            assert isinstance(res, UnchangedBoard)
            assert res.expected_board_hash == "bh_acme"
            assert res.job_count == 7


@pytest.mark.asyncio
async def test_process_ingest_board_takes_unchanged_fast_path(monkeypatch: pytest.MonkeyPatch) -> None:
    import pipeline.stages.ingest.board_processing as bp

    reconcile_unchanged = AsyncMock(return_value=(True, 12))
    monkeypatch.setattr(bp, "reconcile_unchanged_board", reconcile_unchanged)
    monkeypatch.setattr(bp, "reconcile_board", AsyncMock(side_effect=AssertionError("must not full-reconcile")))

    totals = IngestTotals()
    cache: dict[str, dict[str, dict]] = {}
    board = BoardFetchResult(
        source="greenhouse",
        slug="stripe",
        jobs=[],
        unchanged_board_hash="bh_stripe",
        unchanged_job_count=12,
        response_etag='W/"v2"',
        response_body_sha256="deadbeef",
    )

    listed = await process_ingest_board(
        MagicMock(),
        board,
        bootstrap=False,
        sync_id=uuid4(),
        upsert_batch_size=100,
        suspicious_drop_ratio=0.5,
        suspicious_drop_min_count=20,
        totals=totals,
        response_cache=cache,
    )

    assert listed == 12
    assert totals.total_fetched == 12
    assert totals.boards_unchanged == 1
    assert totals.boards_fast_path == 1
    assert cache["greenhouse"]["stripe"]["etag"] == 'W/"v2"'
    assert cache["greenhouse"]["stripe"]["board_hash"] == "bh_stripe"


def _entry() -> dict:
    return {"etag": None, "body_sha256": "ab", "board_hash": "bh", "job_count": 1}


def test_cache_is_discarded_when_the_normalization_version_changes(tmp_path: Path, monkeypatch) -> None:
    from pipeline.stages.ingest import response_cache

    path = tmp_path / "cache.json"
    cache = {"greenhouse": {"stripe": _entry()}}
    save_response_cache(cache, path=path)
    assert load_response_cache(path=path) == cache

    monkeypatch.setattr(response_cache, "NORMALIZATION_VERSION", response_cache.NORMALIZATION_VERSION + 1)

    assert load_response_cache(path=path) == {}


def test_cache_records_the_normalization_version_it_was_built_with(tmp_path: Path) -> None:
    from pipeline.stages.ingest import response_cache

    path = tmp_path / "cache.json"
    save_response_cache({"greenhouse": {"stripe": _entry()}}, path=path)

    stored = pydantic_core.from_json(path.read_bytes())
    assert stored["normalization_version"] == response_cache.NORMALIZATION_VERSION


def test_a_cache_written_before_the_normalization_version_existed_counts_as_version_1(
    tmp_path: Path, monkeypatch
) -> None:
    from pipeline.stages.ingest import response_cache

    path = tmp_path / "cache.json"
    path.write_bytes(pydantic_core.to_json({"version": 1, "sources": {"greenhouse": {"stripe": _entry()}}}))

    # Built before intern titles won and locations were fixed: boards must be parsed again.
    assert load_response_cache(path=path) == {}

    monkeypatch.setattr(response_cache, "NORMALIZATION_VERSION", 1)
    assert load_response_cache(path=path) == {"greenhouse": {"stripe": _entry()}}


@pytest.mark.asyncio
async def test_response_cache_mismatch_marks_source_incomplete_and_reverses_jobs_fetched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pipeline.stages.ingest.board_processing as bp
    from pipeline.domain.sync_result import SourceFetchStats

    monkeypatch.setattr(bp, "reconcile_unchanged_board", AsyncMock(return_value=(False, 0)))

    totals = IngestTotals()
    cache = {"greenhouse": {"stripe": _entry()}}
    stats = SourceFetchStats(source="greenhouse", configured_slugs=1, jobs_fetched=42)
    board = BoardFetchResult(
        source="greenhouse",
        slug="stripe",
        jobs=[],
        unchanged_board_hash="bh_stripe",
        unchanged_job_count=42,
    )

    listed = await process_ingest_board(
        MagicMock(),
        board,
        bootstrap=False,
        sync_id=uuid4(),
        upsert_batch_size=100,
        suspicious_drop_ratio=0.5,
        suspicious_drop_min_count=20,
        totals=totals,
        response_cache=cache,
        stats=stats,
    )

    assert listed == 0
    assert totals.total_fetched == 0
    assert totals.boards_incomplete == 1
    assert "stripe" not in cache["greenhouse"]
    assert stats.jobs_fetched == 0
    assert stats.complete is False
    assert stats.fetch_errors == 1
