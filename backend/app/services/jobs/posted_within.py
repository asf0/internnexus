from __future__ import annotations

from datetime import datetime, timedelta

from internnexus_core.jobs import DEFAULT_MATCHABLE_WITHIN_DAYS

DEFAULT_JOB_POSTED_WITHIN_DAYS = DEFAULT_MATCHABLE_WITHIN_DAYS

POSTED_WITHIN_WINDOWS: dict[str, timedelta] = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
POSTED_WITHIN_VALUES = tuple(POSTED_WITHIN_WINDOWS)


def posted_within_cutoff(value: str, now: datetime) -> datetime | None:
    """Return the UTC cutoff timestamp for a relative window, or None for 'all'/unknown."""
    window = POSTED_WITHIN_WINDOWS.get(value)
    if window is None:
        return None
    return now - window
