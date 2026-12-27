"""Shared job domain enums and operational defaults — single source of truth."""

from __future__ import annotations

import enum

#: Pipeline steps that can be triggered individually via CLI ``--step`` or admin commands.
#: ``delete_inactive`` is excluded because it requires run-scoped sightings.
TRIGGERABLE_PIPELINE_STEPS: tuple[str, ...] = ("ingest", "cleanup", "classify", "embed")

#: Default recency window (days) for matching and public job listings.
DEFAULT_MATCHABLE_WITHIN_DAYS: int = 120

#: Default days without verification before a board is treated as stale by orphan sweep.
DEFAULT_BOARD_STALE_DAYS: int = 14

#: Default days without verification before a board is flagged overdue in admin views.
#: Kept just above the longest settled-board refresh cadence (10 days).
DEFAULT_BOARD_OVERDUE_DAYS: int = 11


@enum.unique
class JobSource(enum.Enum):
    greenhouse = "greenhouse"
    lever = "lever"
    ashby = "ashby"
    recruitee = "recruitee"
    workable = "workable"
    rippling = "rippling"
    smartrecruiters = "smartrecruiters"
    manual = "manual"


@enum.unique
class JobType(enum.Enum):
    internship = "internship"
    full_time = "full_time"
    part_time = "part_time"


@enum.unique
class WorkMode(enum.Enum):
    remote = "remote"
    hybrid = "hybrid"
    on_site = "on_site"
