"""One meaning for the location filter, in SQL (`/jobs`, MCP) and in memory (resume matches).

A value the location facet offers (a stored country, state or city) selects
exactly the jobs the facet counted: equality on those columns. "India" does not
match "Indiana", and the covering facet index can answer it. Anything else
("NYC", "Austin, TX", "bay area") is free text, matched case-insensitively as
whole words in any of the four location columns.

Free text cannot use an index, so every value costs a pass over the table. Only
the first ``MAX_FREE_TEXT_VALUES`` of a request are used; like the values beyond
``MAX_FILTER_VALUES``, the rest are ignored.
"""

from __future__ import annotations

import re
from collections.abc import Collection

from sqlalchemy import and_, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models import Job
from app.repositories.job import JobRepository
from app.schemas.matching import MatchResult
from app.services.jobs.location import MIN_CITY_COUNT, MIN_STATE_COUNT
from app.services.jobs.query_parser import split_pipe_values


MAX_FREE_TEXT_VALUES = 10


def _title_cased(value: str) -> str:
    """How a stored place is usually written, for callers who type "san francisco"."""
    return value.title()


async def find_known_places(session: AsyncSession, location: str | None) -> frozenset[str]:
    """The stored places named by a raw location filter. A few index probes, no scan."""
    # PostgreSQL text cannot hold NUL bytes; match requests arrive with them unstripped.
    values = split_pipe_values((location or "").replace("\x00", ""), drop_empty=True)
    names = sorted({name for value in values for name in (value, _title_cased(value))})
    if not names:
        return frozenset()
    return frozenset(
        await JobRepository(session).find_known_places(
            names, min_state_count=MIN_STATE_COUNT, min_city_count=MIN_CITY_COUNT
        )
    )


def _split(location: str, known_places: Collection[str]) -> tuple[list[str], list[str]]:
    """Split a raw filter into (known places, free-text values), without repeats."""
    known: list[str] = []
    free_text: list[str] = []
    for value in split_pipe_values(location, drop_empty=True):
        if value in known_places:
            known.append(value)
        elif _title_cased(value) in known_places:
            known.append(_title_cased(value))
        else:
            free_text.append(value)
    return list(dict.fromkeys(known)), list(dict.fromkeys(free_text))[:MAX_FREE_TEXT_VALUES]


def _whole_words_pattern(value: str, boundary: str) -> str:
    """A regex matching ``value`` literally, as whole words.

    ``boundary`` is the engine's word-boundary escape. It is only added next to
    a word character: beside punctuation it would demand a letter there.
    """
    start = boundary if re.match(r"\w", value) else ""
    end = boundary if re.search(r"\w\Z", value) else ""
    return f"{start}{re.escape(value)}{end}"


def location_condition(location: str, known_places: Collection[str]) -> ColumnElement[bool] | None:
    """The SQL condition for a raw filter, or None when it names nothing."""
    known, free_text = _split(location, known_places)
    conditions: list[ColumnElement[bool]] = []
    if known:
        conditions.append(
            and_(
                # Implied by the facet (it groups by country), and the predicate
                # of idx_jobs_active_location_facet: without it the planner
                # cannot use that index.
                Job.country.is_not(None),
                or_(Job.country.in_(known), Job.state.in_(known), Job.city.in_(known)),
            )
        )
    columns = (Job.location, Job.city, Job.state, Job.country)
    for value in free_text:
        pattern = _whole_words_pattern(value, r"\y")
        conditions.append(
            and_(
                # Decides almost every row. A case-insensitive regex over many
                # distinct characters is some 25 times slower, and anyone can
                # send one, so it must only see rows that contain the text.
                func.concat_ws("\n", *columns).icontains(value, autoescape=True),
                or_(*(column.regexp_match(pattern, flags="i") for column in columns)),
            )
        )
    return or_(*conditions) if conditions else None


def filter_matches_by_location(
    matches: list[MatchResult], location: str, known_places: Collection[str]
) -> list[MatchResult]:
    """``location_condition`` for match results already in memory."""
    known, free_text = _split(location, known_places)
    if not known and not free_text:
        return matches
    known_set = set(known)
    pattern = re.compile("|".join(_whole_words_pattern(value, r"\b") for value in free_text), re.IGNORECASE)

    def selected(match: MatchResult) -> bool:
        if match.country is not None and not known_set.isdisjoint((match.country, match.state, match.city)):
            return True
        return bool(free_text) and any(
            pattern.search(field) for field in (match.location, match.city, match.state, match.country) if field
        )

    return [match for match in matches if selected(match)]
