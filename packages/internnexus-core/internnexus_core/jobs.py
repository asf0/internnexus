"""Shared job domain enums — single source of truth."""

from __future__ import annotations

import enum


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
