"""Shared utilities for ATS API clients."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pipeline.domain.filter_fields import INTERN_RE, job_type_from_title, work_mode_from_text


def parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_unix_timestamp(value: int | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    except TypeError, ValueError, OSError:
        return None


def parse_job_type(value: str | None) -> Literal["internship", "full_time", "part_time"] | None:
    if not value:
        return None
    value_lower = value.lower().strip()
    if INTERN_RE.search(value_lower):
        return "internship"
    if "part" in value_lower and "time" in value_lower:
        return "part_time"
    if "full" in value_lower and "time" in value_lower:
        return "full_time"
    if value_lower == "permanent":
        return "full_time"
    return None


def parse_work_mode(value: str | None) -> Literal["remote", "hybrid", "on_site"] | None:
    if not value:
        return None
    return work_mode_from_text(value, "", None)


def detect_job_type_from_title(
    title: str,
) -> Literal["internship", "full_time", "part_time"] | None:
    if not title:
        return None
    return job_type_from_title(title, None)


def resolve_job_type(
    title: str, employment: str | None = None
) -> Literal["internship", "full_time", "part_time"] | None:
    """Job type of a posting from its title and the ATS employment field.

    ``apply_intern_title`` weighs the two when the title says "intern".
    Otherwise the field decides, then the rest of the title.
    """
    return job_type_from_title(title, parse_job_type(employment))


def detect_work_mode_from_text(title: str, location: str) -> Literal["remote", "hybrid", "on_site"] | None:
    return work_mode_from_text(title, location, None)


def join_location(*parts: str | None) -> str:
    """Join non-empty location parts with ", " (e.g. city, region, country)."""
    return ", ".join(part.strip() for part in parts if part and part.strip())
