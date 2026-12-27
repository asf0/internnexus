"""One malformed posting must be skipped, not fail the whole board."""

from __future__ import annotations

from pipeline.stages.ingest.sources.ashby import AshbyClient
from pipeline.stages.ingest.sources.greenhouse import GreenhouseClient
from pipeline.stages.ingest.sources.lever import LeverClient

DESC = "A sufficiently detailed internship description."


def _client(cls):
    return object.__new__(cls)


def test_lever_skips_null_fields_and_empty_apply_url() -> None:
    jobs = _client(LeverClient)._normalize_jobs(
        "acme",
        [
            {"text": "Null location", "categories": {"location": None, "commitment": None}, "applyUrl": "https://x/1", "description": DESC},
            {"text": "Null categories", "categories": None, "applyUrl": "https://x/2", "description": DESC},
            {"text": "No apply url", "categories": {}, "applyUrl": "", "description": DESC},
            {"text": None, "applyUrl": "https://x/3", "description": None},
            {"text": "   ", "applyUrl": "https://x/5", "description": DESC},
            {"text": "Good", "categories": {"location": "Remote"}, "applyUrl": "https://x/4", "description": DESC},
        ],
    )
    assert [j.title for j in jobs] == ["Null location", "Null categories", "Good"]


def test_greenhouse_skips_only_bad_posting() -> None:
    jobs = _client(GreenhouseClient)._normalize_jobs(
        "acme",
        [
            {"title": None, "absolute_url": None, "content": None},
            {"title": "   ", "absolute_url": "https://x/2", "content": DESC},
            {"title": "Good", "absolute_url": "https://x/1", "content": DESC, "location": None},
            {"title": "No url", "absolute_url": "", "content": DESC},
        ],
    )
    assert [j.title for j in jobs] == ["Good"]


def test_ashby_skips_only_bad_posting() -> None:
    jobs = _client(AshbyClient)._normalize_jobs(
        "acme",
        [
            {"title": None, "applyUrl": "https://x/0"},
            {"title": "   ", "applyUrl": "https://x/2", "descriptionPlain": DESC},
            {"title": "No url", "applyUrl": None, "jobUrl": None, "descriptionPlain": DESC},
            {"title": "Good", "applyUrl": "https://x/1", "descriptionPlain": DESC, "location": None, "employmentType": None},
        ],
    )
    assert [j.title for j in jobs] == ["Good"]
