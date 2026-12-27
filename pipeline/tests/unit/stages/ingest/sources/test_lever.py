"""Unit tests for the Lever adapter."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from pipeline.stages.ingest.sources import lever as lever_module
from pipeline.stages.ingest.sources import client_base
from pipeline.stages.ingest.sources.lever import LeverClient


@pytest.fixture
def lever_settings(monkeypatch):
    settings = SimpleNamespace(
        lever_api_url="https://us.example/postings", lever_eu_api_url="https://eu.example/postings"
    )
    monkeypatch.setattr(client_base, "get_settings", lambda: settings)
    monkeypatch.setattr(lever_module, "get_settings", lambda: settings)


def test_lever_routes_eu_slugs_to_eu_api(lever_settings) -> None:
    client = LeverClient(eu_slugs=["AaveLabs"])
    try:
        assert client._jobs_url("aavelabs") == "https://eu.example/postings/aavelabs"
        assert client._jobs_url("stripe") == "https://us.example/postings/stripe"
    finally:
        client.close()


def test_lever_defaults_to_us_api_without_eu_slugs(lever_settings) -> None:
    client = LeverClient()
    try:
        assert client._jobs_url("aavelabs") == "https://us.example/postings/aavelabs"
    finally:
        client.close()


def test_lever_normalizer_populates_posted_at_from_created_at() -> None:
    client = object.__new__(LeverClient)
    created_at = 1_700_000_000_000  # ms timestamp

    jobs = client._normalize_jobs(
        "example",
        [
            {
                "id": "job-1",
                "text": "Software Engineer Intern",
                "categories": {"location": "Remote"},
                "applyUrl": "https://jobs.lever.co/example/job-1",
                "description": "A sufficiently long internship description.",
                "createdAt": created_at,
            }
        ],
    )

    assert len(jobs) == 1
    assert jobs[0].posted_at is not None
    assert jobs[0].posted_at.year == 2023
    assert jobs[0].source == "lever"
    assert jobs[0].company == "example"


def test_lever_rejects_unexpected_non_list_json_payload() -> None:
    client = object.__new__(LeverClient)

    with pytest.raises(ValueError, match="Expected JSON list"):
        client._extract_jobs({"ok": False, "error": "rate limit"})
