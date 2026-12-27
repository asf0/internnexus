from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.models import Job
from app.services.jobs import search as search_module
from app.services.jobs.catalog_version import CatalogVersion
from app.services.jobs.posted_within import DEFAULT_JOB_POSTED_WITHIN_DAYS, POSTED_WITHIN_VALUES
from app.services.jobs.search import JobSearchParams, JobSearchService, parse_match_ids


@pytest.mark.parametrize(
    ("value", "expected_delta"),
    [
        ("24h", timedelta(hours=24)),
        ("7d", timedelta(days=7)),
        ("30d", timedelta(days=30)),
    ],
)
def test_posted_within_canonical_values_are_supported(
    value: str, expected_delta: timedelta
) -> None:
    assert set(POSTED_WITHIN_VALUES) == {"24h", "7d", "30d"}
    service = JobSearchService()
    now = datetime.now(timezone.utc)

    stmt = service._apply_filters(
        select(Job),
        JobSearchParams(posted_within=value, saved_only=False),
        valid_ids=[],
    )
    compiled = stmt.compile(dialect=postgresql.dialect())
    sql = str(compiled).lower()

    assert "where jobs.posted_at >=" in sql
    cutoff = compiled.params["posted_at_1"]
    assert abs((now - expected_delta) - cutoff) < timedelta(seconds=5)


def test_legacy_posted_within_values_fall_back_to_default_window() -> None:
    service = JobSearchService()
    default_params = JobSearchParams(posted_within=None, saved_only=False)

    for value in ("week", "month", "invalid", "   "):
        params = JobSearchParams(posted_within=value, saved_only=False)
        assert params.posted_within is None
        stmt = service._apply_filters(select(Job), params, valid_ids=[])
        sql = str(stmt.compile(dialect=postgresql.dialect())).lower()
        assert "posted_at >=" in sql
        assert service._cache_key(params) == service._cache_key(default_params)


@pytest.mark.asyncio
async def test_keyword_search_stays_in_sql_without_expanding_matching_ids() -> None:
    service = JobSearchService()

    stmt, valid_ids = service.build_filtered_stmt(JobSearchParams(search="software"))
    compiled = stmt.compile(dialect=postgresql.dialect())
    sql = str(compiled)

    assert valid_ids == []
    assert "jobs.search_vector @@ to_tsquery" in sql
    assert "ts_rank_cd" in sql
    assert "jobs.id IN" not in sql
    assert len(compiled.params) < 10


def test_embedding_is_deferred_from_normal_job_queries() -> None:
    assert Job.description_embedding.property.deferred is True
    sql = str(select(Job).compile(dialect=postgresql.dialect()))
    assert "description_embedding" not in sql


@pytest.mark.asyncio
async def test_search_page_projects_summary_columns_only() -> None:
    service = JobSearchService()
    service.build_filtered_stmt = Mock(return_value=(select(Job), []))
    service._count_results = AsyncMock(return_value=1)
    captured: list[object] = []

    async def capture(stmt, params):  # noqa: ANN001, ARG001
        captured.append(stmt)
        return []

    service._paginate = capture  # type: ignore[method-assign]

    await service._execute_search(JobSearchParams())

    sql = str(captured[0].compile(dialect=postgresql.dialect()))
    assert "description_text" not in sql
    assert "description_embedding" not in sql
    assert service._cache_key(JobSearchParams()).startswith("jobs:v2:")


def test_large_ranked_id_filter_uses_one_array_parameter() -> None:
    service = JobSearchService()
    ids = [UUID(int=index + 1) for index in range(40_000)]

    stmt = service._apply_filters(
        select(Job),
        JobSearchParams(),
        valid_ids=ids,
    )
    stmt = service._apply_ordering(stmt, valid_ids=ids)
    compiled = stmt.compile(dialect=postgresql.dialect())
    sql = str(compiled)

    assert "= ANY" in sql
    assert "array_position" in sql
    assert compiled.params["filter_job_ids"] == ids
    assert set(compiled.params) <= {"filter_job_ids", "posted_at_1"}


def test_default_recency_filter_when_no_posted_within_and_not_saved_only() -> None:
    service = JobSearchService()
    stmt = service._apply_filters(
        select(Job),
        JobSearchParams(posted_within=None, saved_only=False),
        valid_ids=[],
    )
    compiled = stmt.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "posted_at >=" in sql.lower() or "posted_at >" in sql.lower()


def test_no_default_recency_filter_for_saved_only() -> None:
    service = JobSearchService()
    stmt = service._apply_filters(
        select(Job),
        JobSearchParams(posted_within=None, saved_only=True),
        valid_ids=[],
    )
    compiled = stmt.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "posted_at >=" not in sql.lower() and "posted_at >" not in sql.lower()


def test_explicit_posted_within_overrides_default() -> None:
    service = JobSearchService()
    now = datetime.now(timezone.utc)
    default_compiled = service._apply_filters(
        select(Job),
        JobSearchParams(posted_within=None, saved_only=False),
        valid_ids=[],
    ).compile(dialect=postgresql.dialect())
    explicit_compiled = service._apply_filters(
        select(Job),
        JobSearchParams(posted_within="7d", saved_only=False),
        valid_ids=[],
    ).compile(dialect=postgresql.dialect())

    assert "posted_at >=" in str(explicit_compiled).lower()
    default_cutoff = default_compiled.params["posted_at_1"]
    explicit_cutoff = explicit_compiled.params["posted_at_1"]
    assert abs((now - timedelta(days=7)) - explicit_cutoff) < timedelta(seconds=5)
    assert abs((now - timedelta(days=DEFAULT_JOB_POSTED_WITHIN_DAYS)) - default_cutoff) < timedelta(
        seconds=5
    )
    assert explicit_cutoff > default_cutoff


def test_posted_within_all_bypasses_filter() -> None:
    service = JobSearchService()
    stmt = service._apply_filters(
        select(Job),
        JobSearchParams(posted_within="all", saved_only=False),
        valid_ids=[],
    )
    compiled = stmt.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "posted_at >=" not in sql.lower() and "posted_at >" not in sql.lower()


def test_ordinary_keyword_match_modes_build_all_or_any_queries() -> None:
    service = JobSearchService()

    assert service._build_fulltext_query("python backend", "all") == "python:* & backend:*"
    assert service._build_fulltext_query("python backend", "any") == "python:* | backend:*"


@pytest.mark.parametrize("match_mode", ["all", "any"])
def test_explicit_boolean_operators_override_match_mode(match_mode: str) -> None:
    def tsquery(search: str) -> object:
        stmt, _ = JobSearchService().build_filtered_stmt(JobSearchParams(search=search, match_mode=match_mode))
        return stmt.compile(dialect=postgresql.dialect()).params["to_tsquery_2"]

    assert tsquery("python OR backend") == "((python:*) | (backend:*))"
    assert tsquery("python AND backend") == "(python:* & backend:*)"


def test_match_mode_is_normalized_and_included_in_cache_key() -> None:
    service = JobSearchService()
    invalid = JobSearchParams(search="python", match_mode="invalid")
    all_params = JobSearchParams(search="python", match_mode="all")
    any_params = JobSearchParams(search="python", match_mode="any")

    assert invalid.match_mode == "all"
    assert service._cache_key(all_params) != service._cache_key(any_params)


def test_count_cache_key_is_shared_across_pages() -> None:
    service = JobSearchService(cache=object())  # type: ignore[arg-type]
    page_one = JobSearchParams(page=1, company="Acme")
    page_two = JobSearchParams(page=2, company="Acme")
    other_company = JobSearchParams(page=1, company="Other")

    assert service._count_cache_key(page_one) == service._count_cache_key(page_two)
    assert service._count_cache_key(page_one) != service._count_cache_key(other_company)
    assert service._count_cache_key(page_one).startswith("jobs:count:v1:")


class _FakeCache:
    """Minimal CacheService stand-in for count-sharing tests."""

    def __init__(self) -> None:
        self.data: dict[str, object] = {}

    async def get(self, key: str) -> object | None:
        return self.data.get(key)

    async def set(self, key: str, value: object, ttl: int = 3600) -> bool:
        self.data[key] = value
        return True


@pytest.mark.asyncio
async def test_count_is_cached_across_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_get_version = AsyncMock(return_value=CatalogVersion("v1", settled=True))
    monkeypatch.setattr(search_module, "get_catalog_version", mock_get_version)

    cache = _FakeCache()
    service = JobSearchService(cache=cache)  # type: ignore[arg-type]
    service.build_filtered_stmt = Mock(return_value=(select(Job), []))  # type: ignore[method-assign]
    service._apply_ordering = Mock(side_effect=lambda stmt, valid_ids: stmt)  # type: ignore[method-assign]
    service._count_results = AsyncMock(return_value=42)  # type: ignore[method-assign]

    async def fake_paginate(stmt, params):  # noqa: ANN001, ARG001
        return []

    service._paginate = fake_paginate  # type: ignore[method-assign]

    await service._execute_search(JobSearchParams(page=1, company="Acme"))
    await service._execute_search(JobSearchParams(page=2, company="Acme"))

    assert service._count_results.await_count == 1
    assert mock_get_version.await_count >= 1
    assert cache.data


def test_listing_defaults_to_newest_first_with_id_tiebreak() -> None:
    """OFFSET pagination needs a total order, or pages repeat or skip jobs."""
    service = JobSearchService()

    stmt = service._apply_ordering(select(Job), valid_ids=[])
    sql = str(stmt.compile(dialect=postgresql.dialect()))

    assert "ORDER BY jobs.posted_at DESC, jobs.id" in sql


def test_ranked_ids_keep_their_order_before_the_default_tiebreak() -> None:
    service = JobSearchService()
    ids = [UUID(int=1), UUID(int=2)]

    stmt = service._apply_ordering(select(Job), valid_ids=ids)
    sql = str(stmt.compile(dialect=postgresql.dialect()))

    order_by = sql.split("ORDER BY", 1)[1]
    assert order_by.index("array_position") < order_by.index("jobs.posted_at DESC")


def test_nul_bytes_are_stripped_from_free_text_params() -> None:
    params = JobSearchParams(
        search="a\x00b", company="a\x00b", location="a\x00b", category="c\x00", job_type="\x00internship"
    )
    assert (params.search, params.company, params.location) == ("ab", "ab", "ab")
    assert (params.category, params.job_type) == ("c", "internship")


def test_internship_filter_uses_word_boundary_title_match() -> None:
    service = JobSearchService()
    stmt = service._apply_job_type_filter(select(Job.id), "internship")
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    assert "~*" in sql
    assert "%intern%" not in sql


def test_location_filter_is_bounded_however_many_values_are_sent() -> None:
    """An anonymous caller must not be able to compile thousands of conditions."""
    service = JobSearchService()
    params = JobSearchParams(location="|".join(f"zq{index}" for index in range(8_000)))

    stmt = service._apply_filters(select(Job), params, valid_ids=[])
    compiled = stmt.compile(dialect=postgresql.dialect())

    # Ten free-text values, each one substring and a pattern per column, plus the
    # separator of each and the default recency cutoff.
    assert len(compiled.params) <= 10 * (1 + 1 + 4) + 1
    assert "zq9" in compiled.params.values() and "zq10" not in compiled.params.values()
    assert len(params.location or "") <= 50 * 101


def test_company_and_category_filters_are_bounded() -> None:
    service = JobSearchService()
    many = "|".join(f"value{index}" for index in range(8_000))
    stmt = service._apply_filters(select(Job), JobSearchParams(company=many, category=many), valid_ids=[])
    compiled = stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"render_postcompile": True})

    assert len(compiled.params) <= 50 * 2 + 1


def test_free_text_location_is_escaped_and_tried_as_a_substring_first() -> None:
    """The regex alone is what let one request run into the statement timeout."""
    service = JobSearchService()
    stmt = service._apply_filters(select(Job), JobSearchParams(location="a.c (x)|50%_b\\d"), valid_ids=[])
    compiled = stmt.compile(dialect=postgresql.dialect())

    values = {value for value in compiled.params.values() if isinstance(value, str)}
    assert values == {"\n", "a.c (x)", r"\ya\.c\ \(x\)", r"50/%/_b\d", r"\y50%_b\\d\y"}
    sql = str(compiled)
    assert sql.count("~*") == 8
    assert sql.index("LIKE") < sql.index("~*")


def test_known_places_do_not_count_towards_the_free_text_limit() -> None:
    from app.services.jobs.location_filter import _split

    known = [f"Place {index}" for index in range(20)]
    typed = [f"typed {index}" for index in range(15)]
    assert _split("|".join([*typed, typed[0], *known]), set(known)) == (known, typed[:10])


@pytest.mark.parametrize(
    ("filters", "listing", "facet"),
    [
        ({}, False, False),
        ({"company": "Acme"}, False, False),
        ({"category": "software"}, False, True),
        ({"location": "India"}, True, False),
        ({"search": "x"}, True, True),
        ({"job_type": "internship"}, True, True),
        ({"work_mode": "remote"}, True, True),
        ({"search": "x", "saved_only": True}, False, False),
        ({"search": "x", "category": "y", "match_ids": str(UUID(int=1))}, False, False),
        ({"search": "x", "match_ids": f"junk|{UUID(int=1)}"}, False, False),
        # No valid id means no id filter at all.
        ({"search": "x", "match_ids": "junk"}, True, True),
    ],
)
def test_which_requests_may_read_much_of_the_table(filters, listing, facet) -> None:
    params = JobSearchParams(**filters)
    assert (params.may_scan, params.facet_may_scan) == (listing, facet)


@pytest.mark.parametrize(("page", "total", "fetched"), [(1, 0, False), (1, 1, True), (2, 20, False), (2, 21, True)])
async def test_no_page_query_when_the_count_leaves_nothing_to_show(page, total, fetched) -> None:
    service = JobSearchService()
    service._count_results = AsyncMock(return_value=total)  # type: ignore[method-assign]
    service._paginate = AsyncMock(return_value=[])  # type: ignore[method-assign]

    result = await service._execute_search(JobSearchParams(page=page, page_size=20))

    assert result.total == total
    assert service._paginate.await_count == fetched


def test_known_places_are_compared_by_equality_and_keep_the_facet_index_predicate() -> None:
    service = JobSearchService()
    params = JobSearchParams(location="India", active_only=True)
    stmt, _ = service.build_filtered_stmt(params, known_places={"India"})
    sql = str(stmt.compile(dialect=postgresql.dialect()))

    assert "~*" not in sql and "ILIKE" not in sql
    assert "jobs.is_active IS true" in sql
    assert "jobs.country IS NOT NULL AND (jobs.country IN" in sql


def test_cache_keys_ignore_how_a_filter_value_is_spelled() -> None:
    service = JobSearchService()

    def key(**filters: str) -> str:
        return service._count_cache_key(JobSearchParams(**filters))

    assert key(job_type="full-time", work_mode="on-site") == key(job_type="full_time", work_mode="Onsite")
    assert key(job_type="part_time|full-time") == key(job_type="full_time|part-time")
    # A filter naming nothing known selects nothing; it must not share the unfiltered entry.
    assert key(job_type="contract") != key()


def test_match_ids_are_bounded() -> None:
    raw = "|".join(str(UUID(int=index + 1)) for index in range(5_000))

    assert len(parse_match_ids(JobSearchParams(match_ids=raw).match_ids)) <= 2_000


@pytest.mark.parametrize(
    ("params", "page", "count", "facet"),
    [
        ({"search": "python"}, 10800, 10800, 10800),
        ({"search": "python", "posted_within": "24h"}, 864, 864, 864),
        # Looked up in an index; crawlers read all of these.
        ({"company": "Acme"}, 300, 300, 900),
        ({"company": "Acme", "search": "python"}, 10800, 10800, 10800),
        ({"category": "design"}, 300, 10800, 10800),
        ({}, 300, 10800, 10800),
        # One person's own results.
        ({"search": "python", "saved_only": True}, 300, 300, 900),
        ({"search": "python", "match_ids": str(UUID(int=1))}, 300, 300, 900),
    ],
)
def test_how_long_results_are_kept(params, page, count, facet) -> None:
    search = JobSearchParams(**params)
    settled, changing = CatalogVersion("v", settled=True), CatalogVersion("v", settled=False)

    assert (search.page_ttl(settled), search.count_ttl(settled), search.facet_ttl(settled)) == (page, count, facet)
    assert (search.page_ttl(changing), search.count_ttl(changing), search.facet_ttl(changing)) == (300, 300, 900)


def test_the_ranking_decision_outlives_every_count() -> None:
    assert search_module._RANKING_TTL_SECONDS > JobSearchParams(search="x").count_ttl(CatalogVersion("v", settled=True))


def test_pipe_characters_cannot_cause_cross_field_cache_key_collisions() -> None:
    service = JobSearchService()
    first = JobSearchParams(search="python|company:Google", company=None)
    second = JobSearchParams(search="python", company="Google|company:")

    assert service._cache_key(first) != service._cache_key(second)
    assert service._count_cache_key(first) != service._count_cache_key(second)
    assert service._filter_digest(first) != service._filter_digest(second)


@pytest.mark.parametrize("punct", ["%", "_", "\\"])
def test_punctuation_keyword_fallback_escapes_like_wildcards(punct: str) -> None:
    service = JobSearchService()
    stmt, _ = service.build_filtered_stmt(JobSearchParams(search=punct))
    compiled = stmt.compile(dialect=postgresql.dialect())
    sql = str(compiled)

    assert "ESCAPE" in sql
    assert "%%%" not in compiled.params.values()
    assert "%_%" not in compiled.params.values()


def test_keyword_ordering_breaks_ties_by_newest_first_without_duplicate_order_by() -> None:
    service = JobSearchService()

    ranked_stmt, valid_ids = service.build_filtered_stmt(JobSearchParams(search="python"), ranked=True)
    ranked_sql = str(service._apply_ordering(ranked_stmt, valid_ids).compile(dialect=postgresql.dialect()))
    ranked_order = ranked_sql.split("ORDER BY", 1)[1]
    assert ranked_order.index("ts_rank_cd") < ranked_order.index("jobs.posted_at DESC NULLS LAST")
    assert ranked_order.index("jobs.posted_at DESC NULLS LAST") < ranked_order.index("jobs.id")
    assert ranked_order.count("jobs.posted_at") == 1
    assert ranked_order.count("jobs.id") == 1

    punct_stmt, punct_ids = service.build_filtered_stmt(JobSearchParams(search="%"), ranked=True)
    punct_sql = str(service._apply_ordering(punct_stmt, punct_ids).compile(dialect=postgresql.dialect()))
    punct_order = punct_sql.split("ORDER BY", 1)[1]
    assert punct_order.index("jobs.posted_at DESC NULLS LAST") < punct_order.index("jobs.id")
    assert punct_order.count("jobs.posted_at") == 1

    unranked_stmt, unranked_ids = service.build_filtered_stmt(JobSearchParams(search="python"), ranked=False)
    unranked_sql = str(service._apply_ordering(unranked_stmt, unranked_ids).compile(dialect=postgresql.dialect()))
    unranked_order = unranked_sql.split("ORDER BY", 1)[1]
    assert unranked_order.count("jobs.posted_at") == 1
    assert unranked_order.count("jobs.id") == 1


def test_job_type_and_work_mode_text_fallbacks_do_not_override_populated_columns() -> None:
    service = JobSearchService()

    full_time_sql = str(
        service._apply_job_type_filter(select(Job.id), "full_time").compile(dialect=postgresql.dialect())
    )
    assert "jobs.job_type IS NULL" in full_time_sql
    assert "%full%time%" not in full_time_sql

    internship_sql = str(
        service._apply_job_type_filter(select(Job.id), "internship").compile(dialect=postgresql.dialect())
    )
    assert "jobs.title !~*" in internship_sql
    assert "jobs.job_type IS NULL" in internship_sql

    remote_sql = str(
        service._apply_work_mode_filter(select(Job.id), "remote").compile(dialect=postgresql.dialect())
    )
    assert "jobs.work_mode IS NULL" in remote_sql
    assert "%remote%" not in remote_sql

    hybrid_sql = str(
        service._apply_work_mode_filter(select(Job.id), "hybrid").compile(dialect=postgresql.dialect())
    )
    assert "jobs.work_mode IS NULL" in hybrid_sql

    onsite_sql = str(
        service._apply_work_mode_filter(select(Job.id), "on_site").compile(dialect=postgresql.dialect())
    )
    assert "jobs.work_mode IS NULL" in onsite_sql
