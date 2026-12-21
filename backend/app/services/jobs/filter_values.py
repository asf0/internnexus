"""Normalisation of job-type and work-mode filter values.

The database and API responses say ``full_time`` / ``on_site``; the site's
filters and most people write ``full-time`` / ``on-site``. Everything that
compares the two goes through here.
"""

from __future__ import annotations

import re
from enum import Enum

from internnexus_core.jobs import JobType, WorkMode

from app.services.jobs.query_parser import split_pipe_values

# Stands in for values that name nothing, so a filter made only of them stays a
# filter (and selects no job) instead of turning into "no filter".
UNKNOWN_VALUE = "unknown"


def _key(value: str) -> str:
    return re.sub(r"[\s_-]+", "", value).lower()


_JOB_TYPES = {_key(member.value): member for member in JobType} | {"intern": JobType.internship}
_WORK_MODES = {_key(member.value): member for member in WorkMode}


def parse_job_type(value: str | None) -> JobType | None:
    return _JOB_TYPES.get(_key(value or ""))


def parse_work_mode(value: str | None) -> WorkMode | None:
    return _WORK_MODES.get(_key(value or ""))


def job_types_in(filter_value: str | None) -> set[JobType] | None:
    """Job types named by a pipe-separated filter; None if it is empty (no filter).

    Unknown names are ignored, so an empty set means "a filter nothing matches".
    """
    return _members_in(filter_value, _JOB_TYPES)


def work_modes_in(filter_value: str | None) -> set[WorkMode] | None:
    """``job_types_in`` for work modes."""
    return _members_in(filter_value, _WORK_MODES)


def _members_in[E: Enum](filter_value: str | None, members: dict[str, E]) -> set[E] | None:
    names = split_pipe_values(filter_value, drop_empty=True)
    if not names:
        return None
    return {member for name in names if (member := members.get(_key(name))) is not None}


def canonical_filter(members: set[JobType] | set[WorkMode] | None) -> str | None:
    """The one spelling of a parsed filter, for cache keys and for parsing again."""
    if members is None:
        return None
    return "|".join(sorted(member.value for member in members)) or UNKNOWN_VALUE
