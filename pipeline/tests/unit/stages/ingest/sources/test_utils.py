"""Shared helpers used by the ATS source adapters."""

from __future__ import annotations

import pytest

from pipeline.stages.ingest.sources.utils import (
    detect_job_type_from_title,
    detect_work_mode_from_text,
    parse_job_type,
    parse_unix_timestamp,
    parse_work_mode,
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
