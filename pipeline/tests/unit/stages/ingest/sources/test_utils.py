"""Shared helpers used by the ATS source adapters."""

from __future__ import annotations

import pytest

from pipeline.stages.ingest.sources.utils import (
    detect_job_type_from_title,
    detect_work_mode_from_text,
    parse_job_type,
    parse_unix_timestamp,
    parse_work_mode,
    resolve_job_type,
)


def test_parse_unix_timestamp_returns_timezone_aware_utc():
    parsed = parse_unix_timestamp(0)
    assert parsed is None

    parsed = parse_unix_timestamp(1_700_000_000_000)
    assert parsed is not None
    assert parsed.tzinfo is not None
    assert parsed.utcoffset().total_seconds() == 0


@pytest.mark.parametrize(
    "title",
    [
        "Senior Director, International Expansion",
        "Staff Engineer, Internal Tools",
        "Internal Auditor",
        "Internist",
        "Software Engineer",
    ],
)
def test_senior_titles_are_not_internships(title: str) -> None:
    assert detect_job_type_from_title(title) is None
    assert parse_job_type(title) is None


@pytest.mark.parametrize(
    "title",
    ["Software Engineer Intern", "Summer Internship 2027", "Data Interns", "Engineering Intern (Remote)", "intern-ml"],
)
def test_intern_words_are_internships(title: str) -> None:
    assert detect_job_type_from_title(title) == "internship"
    assert parse_job_type(title) == "internship"


def test_remote_is_matched_as_a_word_not_in_remote_sensing() -> None:
    assert detect_work_mode_from_text("Remote Sensing Scientist", "Boulder, CO") is None
    assert detect_work_mode_from_text("Remote Control Systems Engineer", "Austin") is None
    assert detect_work_mode_from_text("Remote Sensing Scientist", "Remote") == "remote"
    assert detect_work_mode_from_text("Engineer (Remote)", "US") == "remote"
    assert detect_work_mode_from_text("Engineer", "Fully Remote - EU") == "remote"
    assert parse_work_mode("Remote Sensing") is None
    assert parse_work_mode("Remote") == "remote"


def test_underscore_separates_words_and_remotely_matches() -> None:
    assert detect_job_type_from_title("Intern_Software_Engineering") == "internship"
    assert detect_work_mode_from_text("Engineer", "Remote_US") == "remote"
    assert detect_work_mode_from_text("Work remotely", "Anywhere") == "remote"
    assert detect_job_type_from_title("Internal_Tools Engineer") is None


@pytest.mark.parametrize(
    ("title", "employment", "expected"),
    [
        # An intern title wins over whatever the ATS employment field says.
        ("Software Engineer Intern", "Full-time", "internship"),
        ("Software Engineer Intern", "Part-time", "internship"),
        ("Summer Internship 2027", None, "internship"),
        # Known false positives of the title match. They follow the backend's
        # internship filter, which lists these titles as internships too.
        ("Internship Program Manager", "Full-time", "internship"),
        # Otherwise the field decides, then the title.
        ("Software Engineer", "Intern", "internship"),
        ("Internal Tools Engineer", "FullTime", "full_time"),
        ("Director, International Sales", "Full-time", "full_time"),
        ("Barista (part-time)", "Full-time", "full_time"),
        ("Barista (part-time)", "Contract", "part_time"),
        ("Software Engineer", "Contract", None),
        ("Software Engineer", None, None),
        ("", None, None),
        # Dutch and German "intern" means "internal": the field decides.
        ("Intern Accountmanager", "fulltime_permanent", "full_time"),
        ("Intern / Stage Accountmanager", "Full-time", "internship"),
        ("Meewerkstage intern accountmanager", "Full-time", "internship"),
        ("HR Intern - Mitarbeiterentwicklung", "Full-time", "internship"),
        ("Intern Mitarbeiterkommunikation", "Full-time", "internship"),
        ("Interne Mitarbeiterinnen intern", "Full-time", "full_time"),
        ("Commercieel medewerker intern", "Full-time", "full_time"),
        ("Intern Transport Medewerker", "Full-time", "full_time"),
        ("Intern Begeleider", "Part-time", "part_time"),
        ("Vertriebsmitarbeiter intern (m/w/d)", "Full-time", "full_time"),
        # ...and without a usable field the title still does.
        ("Commercieel medewerker intern", None, "internship"),
        ("Medewerker Marketing (stagiair / intern)", "Full-time", "internship"),
        ("Internship Medewerker Marketing", "Full-time", "internship"),
        ("Marketing Intern", "Full-time", "internship"),
        ("Intern, Data Science", "Full-time", "internship"),
        ("Praktikant/Intern", "Full-time", "internship"),
        ("Praktikant/Intern als Mitarbeiter im Vertrieb", "Full-time", "internship"),
        ("Marketing Intern (m/w/d)", "Full-time", "internship"),
        ("Account Manager Intern", "Full-time", "internship"),
    ],
)
def test_resolve_job_type(title: str, employment: str | None, expected: str | None) -> None:
    assert resolve_job_type(title, employment) == expected
