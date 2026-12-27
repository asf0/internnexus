"""Contract tests for the three source adapter clients.

Each adapter is exercised through its real normalization path, but HTTP is
mocked locally with real ``httpx.Request``/``httpx.Response`` objects so no
live ATS endpoint is contacted.
"""

from __future__ import annotations

import importlib
from typing import Any

import pytest

from pipeline.domain import JobSchema


_GREENHOUSE_PAYLOAD: dict[str, Any] = {
    "jobs": [
        {
            "id": 123,
            "title": "Software Engineer Intern",
            "company_name": "Stripe",
            "location": {"name": "San Francisco, CA"},
            "absolute_url": "https://boards.greenhouse.io/stripe/jobs/123",
            "content": "<p>A sufficiently long internship description.</p>",
            "first_published": "2026-01-01T00:00:00.000Z",
            "updated_at": "2026-01-01T00:00:00.000Z",
        }
    ]
}


_LEVER_PAYLOAD: list[dict[str, Any]] = [
    {
        "id": "job-1",
        "text": "Software Engineer Intern",
        "categories": {"location": "San Francisco, CA", "commitment": "Full-time"},
        "country": "US",
        "applyUrl": "https://jobs.lever.co/stripe/job-1",
        "description": "<p>A sufficiently long internship description.</p>",
        "createdAt": 1_700_000_000_000,
        "workplaceType": "remote",
        "hostedUrl": "https://jobs.lever.co/stripe/job-1",
    }
]


_ASHBY_PAYLOAD: dict[str, Any] = {
    "jobs": [
        {
            "id": "uuid-1",
            "title": "Software Engineer Intern",
            "companyName": "Notion",
            "department": "Engineering",
            "team": "Engineering",
            "employmentType": "FullTime",
            "location": "San Francisco, California",
            "publishedAt": "2026-01-01T00:00:00.000Z",
            "updatedAt": "2026-01-01T00:00:00.000Z",
            "isListed": True,
            "isRemote": False,
            "address": {
                "postalAddress": {
                    "addressRegion": "California",
                    "addressCountry": "United States",
                    "addressLocality": "San Francisco",
                }
            },
            "jobUrl": "https://jobs.ashbyhq.com/notion/uuid-1",
            "applyUrl": "https://jobs.ashbyhq.com/notion/uuid-1/application",
            "descriptionHtml": "<p>A sufficiently long internship description.</p>",
            "descriptionPlain": "A sufficiently long internship description.",
        }
    ]
}


@pytest.mark.parametrize(
    "module_name, class_name, slug, expected_path_suffix, expected_params, payload, expected",
    [
        pytest.param(
            "pipeline.stages.ingest.sources.greenhouse",
            "GreenhouseClient",
            "stripe",
            "/stripe/jobs",
            {"content": "true"},
            _GREENHOUSE_PAYLOAD,
            {
                "source": "greenhouse",
                "company": "Stripe",
                "title": "Software Engineer Intern",
                "job_type": "internship",
                "location": "San Francisco, CA",
                "apply_url": "https://boards.greenhouse.io/stripe/jobs/123",
                "description_text": "<p>A sufficiently long internship description.</p>",
            },
            id="greenhouse",
        ),
        pytest.param(
            "pipeline.stages.ingest.sources.lever",
            "LeverClient",
            "stripe",
            "/stripe",
            {"mode": "json"},
            _LEVER_PAYLOAD,
            {
                "source": "lever",
                "company": "stripe",
                "title": "Software Engineer Intern",
                "job_type": "internship",
                "location": "San Francisco, CA",
                "apply_url": "https://jobs.lever.co/stripe/job-1",
                "description_text": "<p>A sufficiently long internship description.</p>",
            },
            id="lever",
        ),
        pytest.param(
            "pipeline.stages.ingest.sources.ashby",
            "AshbyClient",
            "notion",
            "/notion",
            {"includeCompensation": "true"},
            _ASHBY_PAYLOAD,
            {
                "source": "ashby",
                "company": "Notion",
                "title": "Software Engineer Intern",
                "job_type": "internship",
                "location": "San Francisco, California, United States",
                "apply_url": "https://jobs.ashbyhq.com/notion/uuid-1/application",
                "description_text": "A sufficiently long internship description.",
            },
            id="ashby",
        ),
    ],
)
def test_source_client_contract(
    module_name: str,
    class_name: str,
    slug: str,
    expected_path_suffix: str,
    expected_params: dict[str, str],
    payload: dict[str, Any] | list[dict[str, Any]],
    expected: dict[str, Any],
    fake_http,
) -> None:
    module = importlib.import_module(module_name)
    client_class = getattr(module, class_name)

    requests_seen: list[tuple[str, dict[str, Any] | None]] = []

    def router(url: str, params: dict[str, Any] | None) -> tuple[int, Any]:
        requests_seen.append((url, params))
        return 200, payload

    fake_http(router)

    with client_class(timeout_seconds=20.0) as client:
        jobs = client.fetch_jobs(slug)

    assert len(requests_seen) == 1
    req_url, req_params = requests_seen[0]
    assert req_url.endswith(expected_path_suffix)
    assert req_params == expected_params
    assert isinstance(jobs, list)
    assert len(jobs) == 1
    job = jobs[0]
    assert isinstance(job, JobSchema)
    assert job.source == expected["source"]
    assert job.company == expected["company"]
    assert job.title == expected["title"]
    assert job.job_type == expected["job_type"]
    assert job.location == expected["location"]
    assert job.apply_url == expected["apply_url"]
    assert job.description_text == expected["description_text"]


@pytest.mark.parametrize(
    ("extra", "expected_mode"),
    [
        ({"isRemote": False, "workplaceType": "Hybrid", "location": "San Francisco, CA"}, "hybrid"),
        ({"isRemote": False, "location": "San Francisco, CA (Hybrid)"}, "hybrid"),
        ({"isRemote": False, "workplaceType": "OnSite", "location": "San Francisco, CA"}, "on_site"),
        ({"isRemote": True, "workplaceType": "Remote", "location": "San Francisco, CA"}, "remote"),
    ],
)
def test_ashby_work_mode_handles_hybrid_and_workplace_type(extra: dict[str, Any], expected_mode: str) -> None:
    from pipeline.stages.ingest.sources.ashby import AshbyClient

    client = object.__new__(AshbyClient)
    raw = {**_ASHBY_PAYLOAD["jobs"][0], "address": {}, **extra}
    job = client._normalize_job("notion", raw)
    assert job is not None
    assert job.work_mode == expected_mode


def test_ashby_location_fields_preserves_partial_postal_address_when_location_empty() -> None:
    from pipeline.stages.ingest.sources.ashby import AshbyClient

    client = object.__new__(AshbyClient)
    raw = {
        **_ASHBY_PAYLOAD["jobs"][0],
        "location": "",
        "address": {"postalAddress": {"addressLocality": "London", "addressCountry": "United Kingdom"}},
    }
    job = client._normalize_job("notion", raw)
    assert job is not None
    assert job.location == "London, United Kingdom"
    assert job.city == "London"
    assert job.country == "United Kingdom"


def test_greenhouse_is_content_empty_handles_escaped_html_and_numeric_entities() -> None:
    from pipeline.stages.ingest.sources.greenhouse import GreenhouseClient

    client = object.__new__(GreenhouseClient)
    escaped_empty = "&lt;div class=&quot;content-intro&quot;&gt;&lt;p&gt;&amp;nbsp;&lt;/p&gt;&lt;/div&gt;"
    numeric_empty = "<p>&#160;&#160;&#160;</p>"
    assert client._is_content_empty(escaped_empty) is True
    assert client._is_content_empty(numeric_empty) is True
    assert client._is_content_empty("<p>Real description text here.</p>") is False
    # Unclosed '<' characters must not trigger quadratic backtracking.
    assert client._is_content_empty("<" * 50_000) is False

    raw = {
        **_GREENHOUSE_PAYLOAD["jobs"][0],
        "content": escaped_empty,
        "metadata": [{"name": "Your mission", "value": "Build great software."}],
    }
    job = client._normalize_job("stripe", raw)
    assert "## Your mission" in job.description_text
    assert "Build great software." in job.description_text
