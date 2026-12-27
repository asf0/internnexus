"""Job search service with caching and full-text search."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import and_, any_, bindparam, false, func, or_, select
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
from app.services.jobs.catalog_version import LONG_TTL_SECONDS, CatalogVersion, get_catalog_version
from app.services.jobs.filter_values import canonical_filter, job_types_in, work_modes_in
from app.services.jobs.keyword_filter import (
    MAX_SEARCH_WORDS,
    KeywordSearch,
    keyword_filter,
    plain_search,
    search_words,
    title_matches,
    tsquery_word,
)
from app.services.jobs.location import LocationService
from app.services.jobs.location_filter import find_known_places, location_condition
from app.services.jobs.posted_within import (
    DEFAULT_JOB_POSTED_WITHIN_DAYS,
    POSTED_WITHIN_VALUES,
    posted_within_cutoff,
)
from app.services.jobs.query_parser import (
    MAX_FILTER_LENGTH,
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
)

_PIPE_FILTER_FIELDS = ("company", "location", "category", "job_type", "work_mode", "posted_within")

# Searches with more matches list title matches first, then the newest, instead of
# ranking every match. The rank needs each one's search vector, stored outside
# the row: with a cold cache 38,000 took 6 s on a fast disk.
MAX_RANKED_MATCHES = 20_000
# Longer than any count or page is cached, and renewed for every page, so that a
# count crossing the limit does not reorder the pages of a search somebody is
# reading: all pages of one catalog version agree.
_RANKING_TTL_SECONDS = LONG_TTL_SECONDS + 3600

# How long results are kept while jobs are changing, or when few people would
# read the same entry again.
_SHORT_TTL_SECONDS = 300
_SHORT_FACET_TTL_SECONDS = 900

# Aligned with pipeline/domain/filter_fields.py (PostgreSQL ARE syntax).
# Whole-word "intern"/"interns"/"internship(s)" treating "_" as a separator
# so "intern_2027" matches while "International"/"Internal"/"Internist" do not.
_INTERN_TITLE_REGEX = r"(^|[^[:alnum:]])intern(ship)?s?([^[:alnum:]]|$)"
_INTERNAL_ROLE_TITLE_REGEX = (
    r"^(?!.*(internship|praktik|stage|stagiair|student))"
    r".*(medewerk(st)?er|mitarbeiter|begeleider|accountmanager|verkoper|adviseur|sachbearbeiter)(in|innen|s)?(?![a-z])"
)
_FULL_TIME_TITLE_REGEX = r"\yfull[^[:alnum:]]*((or|and)?[^[:alnum:]]*part[^[:alnum:]]*)?time"
_PART_TIME_TITLE_REGEX = r"\ypart[^[:alnum:]]*((or|and)?[^[:alnum:]]*full[^[:alnum:]]*)?time"
_REMOTE_TEXT_REGEX = r"remote(?![[:space:]]+(sensing|control)([^[:alnum:]_]|$))"
_VALID_POSTED_WITHIN = frozenset((*POSTED_WITHIN_VALUES, "all"))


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
        # One spelling per filter, so "full-time" and "full_time" share cache entries.
        self.job_type = canonical_filter(job_types_in(self.job_type))
        self.work_mode = canonical_filter(work_modes_in(self.work_mode))
        posted_within = self.posted_within.strip() if self.posted_within else None
        self.posted_within = posted_within if posted_within in _VALID_POSTED_WITHIN else None
        self.match_mode = self.match_mode if self.match_mode in {"all", "any"} else "all"

    @property
    def _selects_by_id(self) -> bool:
        return self.saved_only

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

    # Seconds to cache the results. What is quick to look up in an index is kept
    # briefly where there are very many such entries: one person's saved jobs or
    # resume matches, every page of a listing and every company, which crawlers
    # walk. Kept for hours, those would push out the searches that are slow.

    def page_ttl(self, version: CatalogVersion) -> int:
        return version.ttl(_SHORT_TTL_SECONDS, self.posted_within) if self.may_scan else _SHORT_TTL_SECONDS

    def count_ttl(self, version: CatalogVersion) -> int:
        if self._selects_by_id or (self.company and not self.may_scan):
            return _SHORT_TTL_SECONDS
        return version.ttl(_SHORT_TTL_SECONDS, self.posted_within)

    def facet_ttl(self, version: CatalogVersion) -> int:
        if self._selects_by_id or (self.company and not self.facet_may_scan):
            return _SHORT_FACET_TTL_SECONDS
        return version.ttl(_SHORT_FACET_TTL_SECONDS, self.posted_within)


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

    def _cache_key(self, params: JobSearchParams, version: str = "") -> str:
        """Generate the response cache key (page-specific)."""
        key_parts = [
            f"version:{version}",
            f"page:{params.page}",
            f"size:{params.page_size}",
            *self._filter_cache_parts(params),
        ]
        payload = json.dumps(key_parts, separators=(",", ":"))
        return "jobs:v2:" + hashlib.sha256(payload.encode()).hexdigest()

    def _count_cache_key(self, params: JobSearchParams, version: str = "") -> str:
        """Generate the count cache key (shared across pages)."""
        return "jobs:count:v1:" + self._filter_digest(params, version)

    def _filter_digest(self, params: JobSearchParams, version: str = "") -> str:
        parts = [f"version:{version}", *self._filter_cache_parts(params)]
        payload = json.dumps(parts, separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()

    async def search(self, params: JobSearchParams, client: str | None = None) -> JobListResponse:
        """Execute job search with given parameters.

        ``client`` identifies the caller, who gets only a few slow searches at a time.
        """
        if self.cache is None:
            return await self._execute_search(params)

        async def compute() -> dict[str, Any]:
            return (await self._execute_search(params)).model_dump()

        version = await get_catalog_version(self._session_factory)
        key = self._cache_key(params, version.key)
        turns = heavy_request_turns(client) if client and params.may_scan else None
        return JobListResponse(
            **await get_or_compute(self.cache, key, compute, ttl=params.page_ttl(version), turns=turns)
        )

    async def _execute_search(self, params: JobSearchParams) -> JobListResponse:
        """Execute the actual search query."""
        known_places = await self._known_places(params.location)
        stmt, valid_ids = self.build_filtered_stmt(params, known_places=known_places)

        total = await self._get_total_count(stmt, params)
        if params.search and not valid_ids and not await self._ranks_matches(total, params):
            stmt, valid_ids = self.build_filtered_stmt(params, known_places=known_places, ranked=False)
        stmt = self._apply_ordering(stmt, valid_ids)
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
        if not params.may_scan:
            return self._open_session()
        return heavy_query_session(self._session_factory, text_search=bool(params.search))

    async def _known_places(self, location: str | None) -> frozenset[str]:
        if not location:
            return frozenset()
        async with self._open_session() as session:
            return await find_known_places(session, location)

    async def _ranks_matches(self, total: int, params: JobSearchParams) -> bool:
        """Whether this search is ranked exactly; remembered, so that all its pages agree."""

        async def decide() -> bool:
            return total <= MAX_RANKED_MATCHES

        if self.cache is None:
            return await decide()
        version = await get_catalog_version(self._session_factory)
        key = "jobs:ranked:v1:" + self._filter_digest(params, version.key)
        ranked = bool(await get_or_compute(self.cache, key, decide, ttl=_RANKING_TTL_SECONDS))
        # The page about to be cached must not outlive the decision it was made with.
        await self.cache.set(key, ranked, ttl=_RANKING_TTL_SECONDS)
        return ranked

    def build_filtered_stmt(
        self,
        params: JobSearchParams,
        include_location: bool = True,
        known_places: Collection[str] = (),
        ranked: bool = True,
    ) -> tuple[JobSelect, list[UUID]]:
        """Build the filtered base statement used by list and facet endpoints.

        Args:
            params: Search parameters
            include_location: Whether to apply the location filter (False for location facets)
            known_places: Location values to compare by equality (see ``location_filter``)
            ranked: Order a keyword search by rank; otherwise title matches first, then newest
        """
        base_stmt: JobSelect = select(Job)

        valid_ids: list[UUID] = []
        if params.saved_only:
            saved_job_ids = params.saved_job_ids or []
            if not saved_job_ids:
                return base_stmt.where(false()), []
            valid_ids = saved_job_ids

        keywords = self._keyword_search(params) if params.search else None
        if keywords is not None:
            base_stmt = base_stmt.where(keywords.condition)

        stmt = self._apply_filters(
            base_stmt,
            params,
            valid_ids,
            include_location=include_location,
            known_places=known_places,
        )
        if keywords is not None and not valid_ids:
            stmt = self._order_by_relevance(stmt, keywords, ranked)
        return stmt, valid_ids

    def _keyword_search(self, params: JobSearchParams) -> KeywordSearch:
        search = params.search or ""
        parsed = parse_search_query(search)
        if parsed.is_boolean and parsed.expression:
            if (keywords := keyword_filter(parsed.expression)) is not None:
                return keywords
        elif tsquery := self._build_fulltext_query(search, params.match_mode):
            return plain_search(tsquery)

        # Nothing text search would call a word ("-", "%").
        return KeywordSearch(
            condition=or_(
                Job.title.icontains(search, autoescape=True),
                Job.company.icontains(search, autoescape=True),
                Job.location.icontains(search, autoescape=True),
            ),
            rank=None,
            title_tsquery="",
        )

    def _order_by_relevance(self, stmt: JobSelect, keywords: KeywordSearch, ranked: bool) -> JobSelect:
        """Order a keyword search. Every order ends with newest first, then id, so paging neither repeats nor skips jobs."""
        if ranked:
            if keywords.rank is not None:
                stmt = stmt.order_by(keywords.rank.desc())
        elif keywords.title_tsquery:
            titled = title_matches(keywords.title_tsquery).subquery("titled")
            stmt = stmt.outerjoin(titled, titled.c.id == Job.id).order_by(titled.c.id.is_(None))
        return stmt.order_by(Job.posted_at.desc().nulls_last(), Job.id)

    def _build_fulltext_query(self, search: str, match_mode: str = "all") -> str:
        """Convert search terms to PostgreSQL tsquery format."""
        terms = search_words(search)
        if not terms:
            return ""
        operator = " | " if match_mode == "any" else " & "
        return operator.join(tsquery_word(word, symbol) for word, symbol in terms[:MAX_SEARCH_WORDS])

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
        # every row that needs one, matching pipeline/domain/filter_fields.py:
        # intern titles override non-internal roles, while full_time/part_time
        # text fallbacks only apply when job_type is NULL.
        conditions = []
        if JobType.internship in job_types:
            conditions.append(
                or_(
                    Job.job_type == JobType.internship,
                    and_(
                        Job.title.regexp_match(_INTERN_TITLE_REGEX, flags="i"),
                        or_(
                            Job.job_type.is_(None),
                            ~Job.title.regexp_match(_INTERNAL_ROLE_TITLE_REGEX, flags="i"),
                        ),
                    ),
                )
            )
        if JobType.full_time in job_types:
            conditions.append(
                or_(
                    Job.job_type == JobType.full_time,
                    and_(Job.job_type.is_(None), Job.title.regexp_match(_FULL_TIME_TITLE_REGEX, flags="i")),
                )
            )
        if JobType.part_time in job_types:
            conditions.append(
                or_(
                    Job.job_type == JobType.part_time,
                    and_(Job.job_type.is_(None), Job.title.regexp_match(_PART_TIME_TITLE_REGEX, flags="i")),
                )
            )
        return stmt.where(or_(false(), *conditions))

    def _apply_work_mode_filter(self, stmt: JobSelect, work_mode: str) -> JobSelect:
        """Apply work mode filter."""
        work_modes = work_modes_in(work_mode)
        if work_modes is None:
            return stmt
        # Same as above for work_mode: text fallbacks only apply when work_mode is NULL.
        conditions = []
        if WorkMode.remote in work_modes:
            conditions.append(
                or_(
                    Job.work_mode == WorkMode.remote,
                    and_(
                        Job.work_mode.is_(None),
                        or_(
                            Job.title.regexp_match(_REMOTE_TEXT_REGEX, flags="i"),
                            Job.location.regexp_match(_REMOTE_TEXT_REGEX, flags="i"),
                        ),
                    ),
                )
            )
        if WorkMode.hybrid in work_modes:
            conditions.append(
                or_(
                    Job.work_mode == WorkMode.hybrid,
                    and_(
                        Job.work_mode.is_(None),
                        or_(Job.title.ilike("%hybrid%"), Job.location.ilike("%hybrid%")),
                    ),
                )
            )
        if WorkMode.on_site in work_modes:
            conditions.append(
                or_(
                    Job.work_mode == WorkMode.on_site,
                    and_(
                        Job.work_mode.is_(None),
                        or_(Job.title.ilike("%on-site%"), Job.location.ilike("%in-office%")),
                    ),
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
        elif stmt._order_by_clauses:
            return stmt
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

        # Never older than the version the page is cached under, so neither is the count.
        version = await get_catalog_version(self._session_factory)
        return int(
            await get_or_compute(
                self.cache,
                self._count_cache_key(params, version.key),
                lambda: self._count_results(stmt, params),
                ttl=params.count_ttl(version),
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

        Plain `count(*)` is correct because no filter joins: all of them are on
        `jobs` itself. The one join, in `_order_by_relevance`, is for the order
        only and by primary key. A one-to-many join would need `count(DISTINCT id)`.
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

    async def get_location_hierarchy(
        self,
        params: JobSearchParams,
        *,
        client: str | None = None,
        user_id: str = "",
    ) -> list[dict]:
        """Return cached location hierarchy counts for the given non-location filters."""
        session_factory = self._session_factory or get_session_factory()
        filtered_stmt, _ = self.build_filtered_stmt(params, include_location=False)

        async def compute() -> list[dict]:
            heavy = heavy_query_session(session_factory, text_search=bool(params.search))
            async with heavy if params.facet_may_scan else session_factory() as session:
                return await LocationService(session).get_location_hierarchy_from_filtered_jobs(filtered_stmt)

        if self.cache is None:
            return await compute()

        version = await get_catalog_version(session_factory)
        facet_cache_payload = {
            "version": version.key,
            "search": params.search or "",
            "company": params.company or "",
            "category": params.category or "",
            "job_type": params.job_type or "",
            "work_mode": params.work_mode or "",
            "posted_within": params.posted_within or "",
            "saved_only": params.saved_only,
            "user_id": user_id,
            # The saved set itself, not just whose it is: keyed on the user alone,
            # saved-only counts stayed stale for the 15-minute TTL after a save.
            "saved_ids": hashlib.sha256(
                "|".join(sorted(str(job_id) for job_id in (params.saved_job_ids or []))).encode()
            ).hexdigest()
            if params.saved_only
            else "",
        }
        cache_key = (
            "filters:v2:locations_hierarchy:"
            + hashlib.sha256(json.dumps(facet_cache_payload, sort_keys=True).encode()).hexdigest()
        )
        turns = heavy_request_turns(client) if client and params.facet_may_scan else None
        return await get_or_compute(self.cache, cache_key, compute, ttl=params.facet_ttl(version), turns=turns)
