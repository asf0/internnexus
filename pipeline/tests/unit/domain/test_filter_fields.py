"""Job type and work mode derived from a posting's own text."""

from __future__ import annotations

import pytest

from pipeline.domain.filter_fields import job_type_from_title, work_mode_from_text


@pytest.mark.parametrize(
    ("title", "stored", "expected"),
    [
        ("Software Engineer Intern", "full_time", "internship"),
        ("Summer Internships 2027", None, "internship"),
        # Dutch and German "intern" is "internal": what the source says goes first.
        ("Intern Accountmanager", "full_time", "full_time"),
        ("Vertriebsmitarbeiter intern (m/w/d)", "part_time", "part_time"),
        ("Intern Accountmanager", None, "internship"),
        ("Praktikant / Intern Mitarbeiter", "full_time", "internship"),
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
        ("Engineer", "On-site, New York", None, "on_site"),
        ("In-office Engineer", "New York", None, "on_site"),
        ("Onsite Engineer", "New York", None, "on_site"),
        ("Engineer", "In-Office: London", None, "on_site"),
        ("Nonremote Engineer", "New York", None, None),
        ("Remote Sensing Scientist", "Boulder", None, None),
        ("Engineer", "", None, None),
    ],
)
def test_work_mode_from_text(title, location, stored, expected) -> None:
    assert work_mode_from_text(title, location, stored) == expected


def test_rules_are_stable_when_applied_to_their_own_result() -> None:
    """Ingest and cleanup both apply them; neither may undo the other."""
    for title in ("Data Intern (Full-time)", "Intern Accountmanager", "Nurse Full/Part Time", "Clerk"):
        first = job_type_from_title(title, None)
        assert job_type_from_title(title, first) == first


def test_the_adapters_and_the_stored_columns_share_one_intern_rule() -> None:
    from pipeline.stages.ingest.sources import utils

    for title in (
        "Data Intern",
        "Intern Accountmanager",
        "Accountant",
        "Summer Internships",
        "intern_2027",
        "Software Internhip",
    ):
        for field, stored in (("Full-time", "full_time"), (None, None)):
            assert utils.resolve_job_type(title, field) == job_type_from_title(title, stored), title
    assert job_type_from_title("Software Internhip", None) is None


def test_the_adapters_and_the_stored_columns_share_one_work_mode_rule() -> None:
    from pipeline.stages.ingest.sources import utils

    cases = [
        ("Engineer", "On-site, New York"),
        ("In-office Engineer", "New York"),
        ("Onsite Engineer", "New York"),
        ("Nonremote Engineer", "New York"),
        ("Work remotely", "Anywhere"),
        ("Remote Sensing Scientist", "Boulder, CO"),
    ]
    for title, location in cases:
        assert utils.detect_work_mode_from_text(title, location) == work_mode_from_text(title, location, None)
