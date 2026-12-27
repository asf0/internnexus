"""Golden fixture tests for cleanup loops.

Captures current behavior of:
- _parse_location_only over 15 representative location strings
- _process_production_mode_chunked over 10 job sets
- _process_test_mode_chunked over 10 job sets with CSV byte comparison
- _normalize_existing_states over 8 representative rows
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from pipeline.tests.paths import FIXTURES_DIR
from pipeline.stages.cleanup import batch_updater as bp
from pipeline.stages.cleanup import exporter as ex_mod
from pipeline.stages.cleanup import normalizer as norm_mod
from pipeline.stages.cleanup.location_parser import _parse_location_only
from pipeline.stages.cleanup.location.constants import (
    CITY_STATE_NAMES,
    MAJOR_CITY_STATE_NAMES,
)

# ---------------------------------------------------------------------------
# Fixture loading
# ---------------------------------------------------------------------------

_FIXTURE_PATH = FIXTURES_DIR / "cleanup_golden_cases.json"


def _load_fixture():
    with open(_FIXTURE_PATH) as f:
        return json.load(f)


def _make_job(entry):
    return SimpleNamespace(
        id=UUID(entry["id"]),
        source=entry.get("source", ""),
        location=entry.get("location"),
        city=entry.get("city"),
        state=entry.get("state"),
        country=entry.get("country"),
    )


class _CaptureNormalizerSession:
    """Minimal session recording compiled SQL + bound params from _normalize_existing_states."""

    def __init__(self, rowcount_per_call: int = 1) -> None:
        self._rowcount = rowcount_per_call
        self.executed: list[tuple[str, dict]] = []
        self.commits = 0

    async def execute(self, statement, parameters=None):
        compiled = statement.compile(dialect=postgresql.dialect())
        self.executed.append((str(compiled), parameters or dict(compiled.params)))
        return SimpleNamespace(rowcount=self._rowcount)

    async def commit(self) -> None:
        self.commits += 1


# ============================================================================
# Section A — Parser golden tests
# ============================================================================


@pytest.mark.parametrize("case", _load_fixture()["parser_cases"], ids=lambda c: c["name"])
def test_parser_golden(case, fake_location_cache):
    if "preload" in case:
        for loc, fields in case["preload"].items():
            fake_location_cache.preload(
                loc,
                {
                    "city": fields.get("city"),
                    "state": fields.get("state"),
                    "country": fields.get("country"),
                },
            )
    result = _parse_location_only(case["input"])
    expected = case["expected"]
    assert result["city"] == expected["city"], f"{case['name']}: city mismatch"
    assert result["state"] == expected["state"], f"{case['name']}: state mismatch"
    assert result["country"] == expected["country"], f"{case['name']}: country mismatch"


# ============================================================================
# Section B — Production loop golden tests
# ============================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize("case", _load_fixture()["production_cases"], ids=lambda c: c["name"])
async def test_production_golden(case, monkeypatch, fake_location_cache, make_fake_job_repo):
    params = case["params"]
    jobs = [_make_job(e) for e in params["jobs"]]
    total_count = params["total_count"]
    limit = params.get("limit")
    chunk_size = params.get("chunk_size", 5000)
    location_cache_max_size = params.get("location_cache_max_size", 10_000)

    repo = make_fake_job_repo()
    repo.load(jobs, total_count)

    monkeypatch.setattr(bp, "SQLAlchemyJobRepository", lambda _s: repo)
    fake_session = SimpleNamespace(expunge_all=lambda: None)

    updated = await bp._process_production_mode_chunked(
        fake_session,  # pyright: ignore[reportArgumentType]
        since=None,
        process_all=True,
        limit=limit,
        chunk_size=chunk_size,
        location_cache_max_size=location_cache_max_size,
    )

    expected = case["expected"]
    assert updated == expected["updated"], f"{case['name']}: updated mismatch"

    # Snapshot: every job must have an expected entry
    expected_snapshot = expected["snapshot"]
    for job in repo._jobs:
        jid = str(job.id)
        exp = expected_snapshot.get(jid)
        assert exp is not None, f"{case['name']}: no expected snapshot for job {jid}"
        assert job.city == exp.get("city"), f"{case['name']}: city mismatch for {jid}"
        assert job.state == exp.get("state"), f"{case['name']}: state mismatch for {jid}"
        assert job.country == exp.get("country"), f"{case['name']}: country mismatch for {jid}"
    assert len(repo._jobs) == len(expected_snapshot), f"{case['name']}: job count mismatch"

    # Pagination calls
    if "expected_pagination_calls" in expected:
        _assert_pagination(repo.pagination_calls, expected["expected_pagination_calls"], case["name"])

    # Update batches: assert exact job IDs
    if "expected_update_batches" in expected:
        exp_batches = expected["expected_update_batches"]
        assert len(repo.captured_updates) == len(exp_batches), (
            f"{case['name']}: batch count mismatch {len(repo.captured_updates)} vs {len(exp_batches)}"
        )
        for bi, (actual_updates, exp_ids) in enumerate(zip(repo.captured_updates, exp_batches)):
            actual_ids = [str(u.job_id) for u in actual_updates]
            assert actual_ids == exp_ids, f"{case['name']}: batch [{bi}] IDs mismatch"


def _assert_pagination(actual_calls, expected_calls, case_name):
    assert len(actual_calls) == len(expected_calls), (
        f"{case_name}: pagination call count mismatch {len(actual_calls)} vs {len(expected_calls)}"
    )
    for i, (act, exp) in enumerate(zip(actual_calls, expected_calls)):
        assert act["last_id"] == exp["last_id"], f"{case_name}: page [{i}] last_id mismatch"
        assert act["limit"] == exp["limit"], f"{case_name}: page [{i}] limit mismatch"
        assert act["returned_count"] == exp["returned_count"], f"{case_name}: page [{i}] returned_count mismatch"
        assert act["returned_ids"] == exp["returned_ids"], f"{case_name}: page [{i}] returned_ids mismatch"


# ============================================================================
# Section C — Test mode loop golden tests
# ============================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize("case", _load_fixture()["test_mode_cases"], ids=lambda c: c["name"])
async def test_testmode_golden(case, monkeypatch, tmp_path, fake_location_cache, make_fake_job_repo):
    params = case["params"]
    jobs = [_make_job(e) for e in params["jobs"]]
    total_count = params["total_count"]
    limit = params.get("limit")
    max_page_size = params.get("max_page_size", 0)

    repo = make_fake_job_repo()
    repo.load(jobs, total_count, max_page_size=max_page_size)

    monkeypatch.setattr(ex_mod, "SQLAlchemyJobRepository", lambda _s: repo)
    output_dir = tmp_path / "output"
    monkeypatch.setattr(ex_mod, "OUTPUT_DIR", output_dir)

    result = await ex_mod._process_test_mode_chunked(
        SimpleNamespace(),  # pyright: ignore[reportArgumentType]
        since=None,
        process_all=True,
        limit=limit,
        location_cache_max_size=10_000,
    )

    expected = case["expected"]
    assert result == expected["processed"], f"{case['name']}: processed mismatch"

    csv_path = output_dir / "location_test_results.csv"
    actual_bytes = csv_path.read_bytes()
    expected_bytes = expected["csv"].encode("utf-8")
    assert actual_bytes == expected_bytes, f"{case['name']}: CSV mismatch"

    # Pagination calls for multi-chunk cases
    if "expected_pagination_calls" in expected:
        _assert_pagination(repo.pagination_calls, expected["expected_pagination_calls"], case["name"])


# ============================================================================
# Section D — State normalizer SQL invariant tests
# ============================================================================


@pytest.mark.asyncio
async def test_normalizer_sql_invariants() -> None:
    session = _CaptureNormalizerSession(rowcount_per_call=2)
    total = await norm_mod._normalize_existing_states(session)  # pyright: ignore[reportArgumentType]

    assert session.commits == 1
    assert total == 2 * len(session.executed)

    # 1. Trimming skips already-trimmed rows via IS DISTINCT FROM trim(...)
    for (sql, _params), col in zip(session.executed[:3], ("state", "city", "country")):
        assert f"SET {col}=trim(jobs.{col})" in sql
        assert f"jobs.{col} IS DISTINCT FROM trim(jobs.{col})" in sql

    # 2. Countries-as-states and non-identity state remaps are batched into CASE updates
    case_updates = [(sql, params) for sql, params in session.executed if "CASE jobs.state" in sql]
    assert len(case_updates) == 2
    assert "SET state=%(state)s::VARCHAR, country=CASE jobs.state" in case_updates[0][0]
    assert "SET state=CASE jobs.state" in case_updates[1][0]
    # Verify no identity WHEN x THEN x pairs exist in the state remap CASE statement
    state_case_sql, state_case_params = case_updates[1]
    assert "jobs.state IN" in state_case_sql
    # Even-indexed CASE params are WHEN keys, odd-indexed are THEN values
    case_items = [v for k, v in state_case_params.items() if k.startswith("param_")]
    assert case_items and len(case_items) % 2 == 0
    for old_val, new_val in zip(case_items[::2], case_items[1::2]):
        assert old_val != new_val

    # 3. Region-named city clearing guards real cities and exempts city-states & major city-states
    city_in_calls = [(sql, params) for sql, params in session.executed if "lower(jobs.city) IN" in sql]
    assert len(city_in_calls) == 2
    for sql, _params in city_in_calls:
        assert "jobs.state IS NULL" in sql
        assert "lower(jobs.state) = lower(jobs.city)" in sql
        assert "lower(jobs.country) = lower(jobs.city)" in sql
    country_cities_cleared = set(city_in_calls[0][1]["lower_1"])
    state_cities_cleared = set(city_in_calls[1][1]["lower_1"])
    assert country_cities_cleared.isdisjoint(CITY_STATE_NAMES)
    assert state_cities_cleared.isdisjoint(MAJOR_CITY_STATE_NAMES)

    # 4. Invalid city patterns use case-insensitive regex (~*)
    regex_sql, regex_params = session.executed[-1]
    assert "jobs.city ~* %(city_1)s::VARCHAR" in regex_sql
    assert regex_params["city"] is None and regex_params["city_1"]


@pytest.mark.asyncio
async def test_normalizer_scopes_statements_when_since_provided() -> None:
    since = datetime(2026, 1, 1, tzinfo=timezone.utc)
    session = _CaptureNormalizerSession()
    await norm_mod._normalize_existing_states(session, since=since)  # pyright: ignore[reportArgumentType]

    assert session.executed
    for sql, params in session.executed:
        assert "jobs.last_seen >=" in sql
        assert since in params.values()
