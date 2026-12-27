"""State/country normalization for cleanup module."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import case, func, or_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import Update

from pipeline.stages.cleanup.location.constants import (
    COUNTRIES_AS_STATES,
    CITIES_AS_STATES,
    CITY_STATE_NAMES,
    INVALID_STATES,
    COUNTRIES_AS_CITIES,
    STATES_AS_CITIES,
    STATE_CODE_PATTERN,
    INVALID_CITY_PATTERN_STRINGS,
    MAJOR_CITY_STATE_NAMES,
    STATE_MAPPINGS,
)
from pipeline.infra.models import Job
from pipeline.repositories.job_text_sql import rowcount as _rowcount


def _statements(since: datetime | None) -> list[Update]:
    """Build the normalization statements, scoped to `last_seen >= since` when given.

    Statements are composed with SQLAlchemy Core (bound parameters only, no
    string interpolation) so identifiers can never be injected and the
    `since` scoping is applied uniformly.
    """

    def scoped(stmt: Update) -> Update:
        if since is not None:
            return stmt.execution_options(synchronize_session=False).where(Job.last_seen >= since)
        return stmt.execution_options(synchronize_session=False)

    statements: list[Update] = []

    for column in (Job.state, Job.city, Job.country):
        statements.append(
            scoped(
                update(Job)
                .where(column.isnot(None), column.is_distinct_from(func.trim(column)))
                .values({column.key: func.trim(column)})
            )
        )

    if COUNTRIES_AS_STATES:
        statements.append(
            scoped(
                update(Job)
                .where(Job.state.in_(list(COUNTRIES_AS_STATES)))
                .values(country=case(COUNTRIES_AS_STATES, value=Job.state), state=None)
            )
        )

    if CITIES_AS_STATES:
        statements.append(
            scoped(update(Job).where(Job.state.in_(list(CITIES_AS_STATES))).values(state=None))
        )

    if INVALID_STATES:
        statements.append(
            scoped(update(Job).where(Job.state.in_(list(INVALID_STATES))).values(state=None))
        )

    # Identity entries (e.g. "North Holland" -> "North Holland") would emit
    # no-op UPDATEs that still rewrite rows, WAL, and search_vector indexes.
    # STATE_MAPPINGS is acyclic (verified by unit tests), so all non-identity
    # remaps can run in a single CASE UPDATE.
    state_mappings_with_values = {k: v for k, v in STATE_MAPPINGS.items() if v is not None and k != v}
    state_mappings_null = [k for k, v in STATE_MAPPINGS.items() if v is None]

    if state_mappings_with_values:
        statements.append(
            scoped(
                update(Job)
                .where(Job.state.in_(list(state_mappings_with_values)))
                .values(state=case(state_mappings_with_values, value=Job.state))
            )
        )

    if state_mappings_null:
        statements.append(
            scoped(update(Job).where(Job.state.in_(state_mappings_null)).values(state=None))
        )

    # A city named after a state or country is real when its state is a different
    # place ("Victoria, British Columbia", "Peru, Indiana"), as in the parser
    # (``_is_state_named_city``) and at ingest (``_drop_city``).
    only_a_region = or_(
        Job.state.is_(None),
        func.lower(Job.state) == func.lower(Job.city),
        Job.state.op("~")(STATE_CODE_PATTERN),
        func.lower(Job.country) == func.lower(Job.city),
    )

    lower_countries = [c.lower() for c in COUNTRIES_AS_CITIES if c.lower() not in CITY_STATE_NAMES]
    if lower_countries:
        statements.append(
            scoped(update(Job).where(func.lower(Job.city).in_(lower_countries), only_a_region).values(city=None))
        )

    # Same exception as the parser (``is_country_or_state_name``): New York,
    # Washington, Delhi... are cities as well as states.
    lower_states = [s.lower() for s in STATES_AS_CITIES if s.lower() not in MAJOR_CITY_STATE_NAMES]
    if lower_states:
        statements.append(
            scoped(update(Job).where(func.lower(Job.city).in_(lower_states), only_a_region).values(city=None))
        )

    if INVALID_CITY_PATTERN_STRINGS:
        combined_pattern = "|".join(INVALID_CITY_PATTERN_STRINGS)
        statements.append(
            scoped(update(Job).where(Job.city.op("~*")(combined_pattern)).values(city=None))
        )

    return statements


async def _normalize_existing_states(
    session: AsyncSession, since: datetime | None = None
) -> int:
    total_updated = 0
    for statement in _statements(since):
        result = await session.execute(statement)
        total_updated += _rowcount(result)

    await session.commit()
    return total_updated
