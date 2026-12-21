"""Job type and work mode derived from a posting's own text."""

from __future__ import annotations

import pytest

from pipeline.domain.filter_fields import job_type_from_title, work_mode_from_text


@pytest.mark.parametrize(
    ("title", "stored", "expected"),
    [
        ("Software Engineer Intern", "full_time", "internship"),
        ("Summer Internships 2027", None, "internship"),
        ("International Sales Manager", None, None),
        ("Internal Tools Engineer", "full_time", "full_time"),
        ("Nurse (Full-Time)", None, "full_time"),
        ("Nurse, fulltime", None, "full_time"),
        ("Barista - Part Time", None, "part_time"),
        ("Barista - Part Time", "full_time", "full_time"),
        ("Cashier Full/Part Time", None, "full_time"),
        ("Cashier Part or Full-time", None, "full_time"),
        # Both matched the query's '%full%time%' or '%part%time%'.
        ("Full Stack Engineer (Part-time)", None, "part_time"),
        ("Partner Manager, Full-time", None, "full_time"),
        ("Full Stack Realtime Engineer", None, None),
    ],
)
def test_job_type_from_title(title, stored, expected) -> None:
    assert job_type_from_title(title, stored) == expected


@pytest.mark.parametrize(
    ("title", "location", "stored", "expected"),
    [
        ("Engineer (Remote)", "Berlin", None, "remote"),
        ("Engineer", "Remote - US", None, "remote"),
        ("Engineer", "Remote - US", "hybrid", "hybrid"),
        ("Engineer", "Hybrid, London", None, "hybrid"),
        ("Engineer, on-site", "London", None, "on_site"),
        ("Engineer", "In-Office: London", None, "on_site"),
        ("Remote Sensing Scientist", "Boulder", None, None),
        ("Engineer", "", None, None),
    ],
)
def test_work_mode_from_text(title, location, stored, expected) -> None:
    assert work_mode_from_text(title, location, stored) == expected


def test_rules_are_stable_when_applied_to_their_own_result() -> None:
    """Ingest and cleanup both apply them; neither may undo the other."""
    for title in ("Data Intern (Full-time)", "Nurse Full/Part Time", "Clerk"):
        first = job_type_from_title(title, None)
        assert job_type_from_title(title, first) == first
