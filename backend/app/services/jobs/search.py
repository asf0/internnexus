"""Job search service with caching and full-text search."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import any_, bindparam, false, func, or_, select
from sqlalchemy.dialects.postgresql import ARRAY, UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only
from sqlalchemy.sql import Select

from app.schemas.mappers import job_to_summary
from app.schemas.jobs import JobListResponse
from app.infra.cache.cache_service import CacheService
from app.infra.cache.single_flight import get_or_compute
from app.infra.db import SessionFactory, get_session_factory, heavy_query_session, heavy_request_turns
from app.models import Job, JobType, WorkMode
from app.services.jobs.filter_values import canonical_filter, job_types_in, work_modes_in
from app.services.jobs.location_filter import find_known_places, location_condition
from app.services.jobs.posted_within import DEFAULT_JOB_POSTED_WITHIN_DAYS, posted_within_cutoff
from app.services.jobs.query_parser import (
    MAX_FILTER_LENGTH,
    ParsedSearch,
    SearchTerm,
    parse_search_query,
    split_pipe_values,
)

MAX_SEARCH_LENGTH = 100
MAX_PAGINATION_OFFSET = 100_000
JobSelect = Select[Job]


_FREE_TEXT_FIELDS = (
    "search",
    "company",
    "location",
    "category",
    "job_type",
    "work_mode",
    "posted_within",
    "match_ids",
)

_PIPE_FILTER_FIELDS = ("company", "location", "category", "job_type", "work_mode", "posted_within")
MAX_MATCH_IDS = 2000
MAX_MATCH_IDS_LENGTH = MAX_MATCH_IDS * 37  # 36-char UUID plus separator

# Whole-word "intern"/"interns"/"internship(s)"; avoids "International", "Internal".
_INTERN_TITLE_REGEX = r"\yintern(ship)?s?\y"


# Words of a search. Text search stores "C++", "C#" and "F#" as the bare letter,
# so those are looked up as that exact word: the usual prefix match would turn
# them into "every word starting with c".
_SEARCH_WORD_RE = re.compile(r"(\w+)([+#]+(?!\w))?")

# Weight of each field in jobs.search_vector (update_job_search_vector, migration
# 0005). "location" also covers the city, state, country and region.
_FIELD_WEIGHTS = {"title": "A", "company": "B", "location": "C", "description": "D"}


def _tsquery_word(word: str, symbol: str, weight: str = "") -> str:
    flags = weight if symbol else f"*{weight}"
    return f"{word}:{flags}" if flags else word


def parse_match_ids(match_ids: str | None) -> list[UUID]:
    """Parse match_ids parameter into list of UUIDs."""
    if not match_ids:
        return []
    valid_ids = []
    for raw_id in match_ids.split("|", MAX_MATCH_IDS)[:MAX_MATCH_IDS]:
        raw_id = raw_id.strip()
        if raw_id:
            try:
                valid_ids.append(UUID(raw_id))
            except ValueError:
                continue
    return valid_ids


@dataclass
class JobSearchParams:
    """Parameters for job search."""

    page: int = 1
    page_size: int = 20
    search: str | None = None
    company: str | None = None
    location: str | None = None
    category: str | None = None
    job_type: str | None = None
    work_mode: str | None = None
    posted_within: str | None = None
    match_ids: str | None = None
    saved_only: bool = False
    saved_job_ids: list[UUID] | None = None
    active_only: bool = False
    match_mode: str = "all"

    def __post_init__(self) -> None:
        self.page = max(1, self.page)
        self.page_size = min(max(1, self.page_size), 100)
        self.page = min(self.page, (MAX_PAGINATION_OFFSET // self.page_size) + 1)
        # PostgreSQL text cannot hold NUL bytes; they would raise DataError (HTTP 500).
        for name in _FREE_TEXT_FIELDS:
            value = getattr(self, name)
            if value and "\x00" in value:
                setattr(self, name, value.replace("\x00", ""))
        self.search = self.search[:MAX_SEARCH_LENGTH].strip() if self.search else None
        # Bound the raw filter strings too: they feed cache keys as well as SQL,
        # and every caller (REST, facets, MCP) builds its params through here.
        for name in _PIPE_FILTER_FIELDS:
            value = getattr(self, name)
            if value and len(value) > MAX_FILTER_LENGTH:
                setattr(self, name, value[:MAX_FILTER_LENGTH])
        if self.match_ids and len(self.match_ids) > MAX_MATCH_IDS_LENGTH:
            self.match_ids = self.match_ids[:MAX_MATCH_IDS_LENGTH]
        # One spelling per filter, so "full-time" and "full_time" share cache entries.
        self.job_type = canonical_filter(job_types_in(self.job_type))
        self.work_mode = canonical_filter(work_modes_in(self.work_mode))
        self.match_mode = self.match_mode if self.match_mode in {"all", "any"} else "all"

    @property
    def _selects_by_id(self) -> bool:
        return self.saved_only or bool(parse_match_ids(self.match_ids))

    @property
    def may_scan(self) -> bool:
        """Whether listing or counting these jobs can mean reading much of the table.

        The rest (no filter, company, category, given ids) is answered from an
        index, so it must not queue behind the slow ones.
        """
        return not self._selects_by_id and bool(self.search or self.location or self.job_type or self.work_mode)

    @property
    def facet_may_scan(self) -> bool:
        """``may_scan`` for the location facet, which ignores ``location``.

        Its covering index holds no category, and a category can have many rows.
        """
        return not self._selects_by_id and bool(self.search or self.category or self.job_type or self.work_mode)


class JobSearchService:
    """Service for job search with full-text search.

    It opens its own sessions and never takes the request's: concurrent callers
    share one computation, which can outlive the request that started it.
    """

    def __init__(self, cache: CacheService | None = None, session_factory: SessionFactory | None = None):
        self.cache = cache
        self._session_factory = session_factory

    def _filter_cache_parts(self, params: JobSearchParams) -> list[str]:
        """Return the filter-only key parts shared by lists and counts.

        Page and page size are deliberately excluded: the filtered count is
        identical for every page of the same result set. Keeping it out of the
        count key lets pages 2..N reuse the count computed for page 1.
        """
        return [
            f"search:{params.search or ''}",
            f"company:{params.company or ''}",
            f"location:{params.location or ''}",
            f"category:{params.category or ''}",
            f"type:{params.job_type or ''}",
            f"mode:{params.work_mode or ''}",
            f"posted:{params.posted_within or ''}",
            f"match:{params.match_ids or ''}",
            f"saved:{'1' if params.saved_only else '0'}",
            f"active:{'1' if params.active_only else '0'}",
            f"match_mode:{params.match_mode}",
            "saved_ids:"
            + (
                hashlib.sha256("|".join(str(job_id) for job_id in (params.saved_job_ids or [])).encode()).hexdigest()
                if params.saved_job_ids
                else ""
            ),
        ]

    def _cache_key(self, params: JobSearchParams) -> str:
        """Generate the response cache key (page-specific)."""
        key_parts = [
            f"page:{params.page}",
            f"size:{params.page_size}",
            *self._filter_cache_parts(params),
        ]
        return "jobs:v2:" + hashlib.sha256("|".join(key_parts).encode()).hexdigest()

    def _count_cache_key(self, params: JobSearchParams) -> str:
        """Generate the count cache key (shared across pages)."""
        return "jobs:count:v1:" + hashlib.sha256(
            "|".join(self._filter_cache_parts(params)).encode()
        ).hexdigest()

    async def search(self, params: JobSearchParams, client: str | None = None) -> JobListResponse:
        """Execute job search with given parameters.

        ``client`` identifies the caller, who gets only a few slow searches at a time.
        """
        if self.cache is None:
            return await self._execute_search(params)

        async def compute() -> dict[str, Any]:
            return (await self._execute_search(params)).model_dump()

        turns = heavy_request_turns(client) if client and params.may_scan else None
        return JobListResponse(
            **await get_or_compute(self.cache, self._cache_key(params), compute, ttl=300, turns=turns)
        )

    async def _execute_search(self, params: JobSearchParams) -> JobListResponse:
        """Execute the actual search query."""
        stmt, valid_ids = self.build_filtered_stmt(params, known_places=await self._known_places(params.location))
        stmt = self._apply_ordering(stmt, valid_ids)

        total = await self._get_total_count(stmt, params)
        summary_stmt = stmt.options(
            load_only(
                Job.id,
                Job.source,
                Job.title,
                Job.company,
                Job.location,
                Job.city,
                Job.state,
                Job.country,
                Job.apply_url,
                Job.job_category,
                Job.job_type,
                Job.work_mode,
                Job.posted_at,
                Job.is_active,
            )
        )
        # Looking for a page that cannot exist can cost another pass over the table.
        has_page = total > (params.page - 1) * params.page_size
        items = await self._paginate(summary_stmt, params) if has_page else []

        return JobListResponse(
            items=[job_to_summary(job) for job in items],
            total=total,
            page=params.page,
            page_size=params.page_size,
        )

    def _open_session(self) -> AbstractAsyncContextManager[AsyncSession]:
        return (self._session_factory or get_session_factory())()

    def _read_session(self, params: JobSearchParams) -> AbstractAsyncContextManager[AsyncSession]:
        return heavy_query_session(self._session_factory) if params.may_scan else self._open_session()

    async def _known_places(self, location: str | None) -> frozenset[str]:
        if not location:
            return frozenset()
        async with self._open_session() as session:
            return await find_known_places(session, location)

    def build_filtered_stmt(
        self, params: JobSearchParams, include_location: bool = True, known_places: Collection[str] = ()
    ) -> tuple[JobSelect, list[UUID]]:
        """Build the filtered base statement used by list and facet endpoints.

        Args:
            params: Search parameters
            include_location: Whether to apply the location filter (False for location facets)
            known_places: Location values to compare by equality (see ``location_filter``)
        """
        base_stmt: JobSelect = select(Job)

        valid_ids = parse_match_ids(params.match_ids)
        saved_job_ids = params.saved_job_ids or []

        if params.saved_only:
            if not saved_job_ids:
                return base_stmt.where(false()), []
            if valid_ids:
                saved_set = set(saved_job_ids)
                valid_ids = [job_id for job_id in valid_ids if job_id in saved_set]
                if not valid_ids:
                    return base_stmt.where(false()), []
            else:
                valid_ids = saved_job_ids

        search_ordering: tuple[Any, ...] = ()
        if params.search:
            parsed = parse_search_query(params.search)
            base_stmt, search_ordering = self._apply_keyword_search(
                base_stmt,
                params.search,
                parsed,
                params.match_mode,
            )

        stmt = self._apply_filters(
            base_stmt,
            params,
            valid_ids,
            include_location=include_location,
            known_places=known_places,
        )
        if search_ordering and not valid_ids:
            stmt = stmt.order_by(*search_ordering)
        return stmt, valid_ids

    def _apply_keyword_search(
        self,
        stmt: JobSelect,
        search: str,
        parsed: ParsedSearch,
        match_mode: str = "all",
    ) -> tuple[JobSelect, tuple[Any, ...]]:
        """Apply keyword search in SQL without materializing every matching ID."""
        tsquery = self._build_tsquery(search, parsed, match_mode)

        if tsquery:
            query = func.to_tsquery("english", tsquery)
            return (
                stmt.where(Job.search_vector.op("@@")(query)),
                (func.ts_rank_cd(Job.search_vector, query).desc(), Job.id.asc()),
            )

        search_term = f"%{search}%"
        return (
            stmt.where(
                or_(
                    Job.title.ilike(search_term),
                    Job.company.ilike(search_term),
                    Job.location.ilike(search_term),
                )
            ),
            (Job.id.asc(),),
        )

    def _build_tsquery(self, search: str, parsed: ParsedSearch, match_mode: str = "all") -> str:
        """Build PostgreSQL tsquery from search."""
        if parsed.is_boolean and parsed.expression:
            return self._build_expr_tsquery(parsed.expression)
        return self._build_fulltext_query(search, match_mode)

    def _build_fulltext_query(self, search: str, match_mode: str = "all") -> str:
        """Convert search terms to PostgreSQL tsquery format."""
        terms = _SEARCH_WORD_RE.findall(search.lower())
        if not terms:
            return ""
        operator = " | " if match_mode == "any" else " & "
        return operator.join(_tsquery_word(word, symbol) for word, symbol in terms[:10])

    def _build_term_tsquery(self, term: SearchTerm) -> str:
        words = _SEARCH_WORD_RE.findall(term.value.lower())[:5]
        if not words:
            return ""
        weight = _FIELD_WEIGHTS.get(term.field or "", "")
        if term.is_exact:
            return "(" + " <-> ".join(f"{word}:{weight}" if weight else word for word, _ in words) + ")"
        return " & ".join(_tsquery_word(word, symbol, weight) for word, symbol in words)

    def _build_expr_tsquery(self, expr: Any) -> str:
        if isinstance(expr, SearchTerm):
            return self._build_term_tsquery(expr)

        parts = [self._build_expr_tsquery(term) for term in expr.terms if term]
        parts = [part for part in parts if part]
        if not parts:
            return ""

        operator_map = {
            "NOT": lambda tokens: f"!({tokens[0]})",
            "AND": lambda tokens: "(" + " & ".join(tokens) + ")",
            "OR": lambda tokens: "(" + " | ".join(tokens) + ")",
        }
        formatter = operator_map.get(expr.operator)
        if formatter is None:
            return ""
        return formatter(parts)

    def _apply_filters(
        self,
        stmt: JobSelect,
        params: JobSearchParams,
        valid_ids: list[UUID],
        include_location: bool = True,
        known_places: Collection[str] = (),
    ) -> JobSelect:
        """Apply filters to the query."""
        if params.active_only:
            stmt = stmt.where(Job.is_active.is_(True))
        if valid_ids:
            stmt = stmt.where(Job.id == any_(self._uuid_array_parameter("filter_job_ids", valid_ids)))

        if params.company:
            companies = split_pipe_values(params.company, drop_empty=False)
            stmt = stmt.where(Job.company.in_(companies))

        if include_location and params.location:
            location = location_condition(params.location, known_places)
            if location is not None:
                stmt = stmt.where(location)

        if params.category:
            categories = split_pipe_values(params.category, drop_empty=False)
            stmt = stmt.where(Job.job_category.in_(categories))

        if params.job_type:
            stmt = self._apply_job_type_filter(stmt, params.job_type)

        if params.work_mode:
            stmt = self._apply_work_mode_filter(stmt, params.work_mode)

        if params.posted_within:
            cutoff = posted_within_cutoff(params.posted_within, datetime.now(timezone.utc))
            if cutoff is not None:
                stmt = stmt.where(Job.posted_at >= cutoff)
        elif not params.saved_only:
            cutoff = datetime.now(timezone.utc) - timedelta(days=DEFAULT_JOB_POSTED_WITHIN_DAYS)
            stmt = stmt.where(Job.posted_at >= cutoff)

        return stmt

    def _apply_job_type_filter(self, stmt: JobSelect, job_type: str) -> JobSelect:
        """Apply job type filter."""
        job_types = job_types_in(job_type)
        if job_types is None:
            return stmt
        # The title fallbacks stay until the pipeline has filled job_type on
        # every row that needs one. Dropping them also applies its exception for
        # Dutch and German titles where "intern" means "internal"
        # (pipeline/domain/filter_fields.py): "Intern Accountmanager" with a
        # full-time type then leaves the internship filter.
        conditions = []
        if JobType.internship in job_types:
            conditions.append(
                or_(Job.job_type == JobType.internship, Job.title.regexp_match(_INTERN_TITLE_REGEX, flags="i"))
            )
        if JobType.full_time in job_types:
            conditions.append(or_(Job.job_type == JobType.full_time, Job.title.ilike("%full%time%")))
        if JobType.part_time in job_types:
            conditions.append(or_(Job.job_type == JobType.part_time, Job.title.ilike("%part%time%")))
        return stmt.where(or_(false(), *conditions))

    def _apply_work_mode_filter(self, stmt: JobSelect, work_mode: str) -> JobSelect:
        """Apply work mode filter."""
        work_modes = work_modes_in(work_mode)
        if work_modes is None:
            return stmt
        # Same as above for work_mode and the title and location.
        conditions = []
        if WorkMode.remote in work_modes:
            conditions.append(
                or_(Job.work_mode == WorkMode.remote, Job.title.ilike("%remote%"), Job.location.ilike("%remote%"))
            )
        if WorkMode.hybrid in work_modes:
            conditions.append(
                or_(Job.work_mode == WorkMode.hybrid, Job.title.ilike("%hybrid%"), Job.location.ilike("%hybrid%"))
            )
        if WorkMode.on_site in work_modes:
            conditions.append(
                or_(
                    Job.work_mode == WorkMode.on_site,
                    Job.title.ilike("%on-site%"),
                    Job.location.ilike("%in-office%"),
                )
            )
        return stmt.where(or_(false(), *conditions))

    def _apply_ordering(
        self,
        stmt: JobSelect,
        valid_ids: list[UUID],
    ) -> JobSelect:
        """Apply ordering to the query.

        Match ids keep their ranked order and keyword search its relevance
        order (applied in `build_filtered_stmt`). Every listing then falls back
        to newest first with `id` as the tie-break: without a total order,
        OFFSET pagination can repeat or skip jobs between pages, and crawlers
        walk the paginated hub pages. `(posted_at DESC, id)` matches the
        partial read indexes from migration 0017, so the default order stays
        index-backed.
        """
        if valid_ids and len(valid_ids) > 0:
            stmt = stmt.order_by(
                func.array_position(
                    self._uuid_array_parameter("filter_job_ids", valid_ids),
                    Job.id,
                )
            )
        return stmt.order_by(Job.posted_at.desc(), Job.id)

    @staticmethod
    def _uuid_array_parameter(name: str, values: list[UUID]):
        """Bind an arbitrary UUID list as one PostgreSQL array parameter."""
        return bindparam(
            name,
            value=values,
            type_=ARRAY(PG_UUID(as_uuid=True)),
        )

    async def _get_total_count(self, stmt: JobSelect, params: JobSearchParams) -> int:
        """Return the filtered count, sharing it across pages when cached."""
        if self.cache is None:
            return await self._count_results(stmt, params)

        return int(
            await get_or_compute(
                self.cache, self._count_cache_key(params), lambda: self._count_results(stmt, params), ttl=300
            )
        )

    async def _count_results(self, stmt: JobSelect, params: JobSearchParams) -> int:
        """Count total results.

        Swaps the column list for `count(*)` rather than wrapping the statement
        in a subquery. Wrapping made the subquery select every `Job` column --
        including the TOASTed `description_text` -- purely to count rows, which
        measured 24.5M block reads and 2.1B buffer hits across 10,411 calls.
        `maintain_column_froms=True` preserves the FROM that the original
        columns clause implied, so the filters still apply unchanged.

        Plain `count(*)` is correct because the builder never joins: every
        filter in `_apply_filters` is on `jobs` itself. Revisit if a join is
        ever introduced -- a one-to-many join would need `count(DISTINCT id)`.
        """
        count_stmt = (
            stmt.order_by(None)
            .with_only_columns(func.count(), maintain_column_froms=True)
        )
        async with self._read_session(params) as session:
            result = await session.execute(count_stmt)
            return result.scalar() or 0

    async def _paginate(self, stmt: JobSelect, params: JobSearchParams) -> list[Job]:
        """Paginate results."""
        stmt = stmt.offset((params.page - 1) * params.page_size).limit(params.page_size)
        async with self._read_session(params) as session:
            result = await session.execute(stmt)
            return list(result.scalars().all())
