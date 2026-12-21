"""Unit tests for the Recruitee adapter."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from pipeline.stages.ingest.sources.recruitee import RecruiteeClient, _parse_recruitee_datetime

DESC = "<p>A sufficiently long internship description.</p>"


def _offer(**overrides):
    offer = {
        "title": "Software Engineer Intern",
        "company_name": "Acme B.V.",
        "location": "Amsterdam, North Holland, Netherlands",
        "city": "Amsterdam",
        "state_name": "North Holland",
        "country": "Netherlands",
        "careers_url": "https://acme.recruitee.com/o/swe-intern",
        "careers_apply_url": "https://acme.recruitee.com/o/swe-intern/c/new",
        "description": DESC,
        "requirements": "<p>Python.</p>",
        "published_at": "2026-11-09 15:11:23 UTC",
        "employment_type_code": "internship",
        "remote": False,
        "hybrid": True,
        "on_site": False,
    }
    offer.update(overrides)
    return offer


def test_recruitee_fetches_company_subdomain_and_normalizes(fake_http) -> None:
    calls = []

    def router(url, params):
        calls.append(url)
        return 200, {"offers": [_offer()]}

    fake_http(router)
    with RecruiteeClient() as client:
        jobs = client.fetch_jobs("acme")

    assert calls == ["https://acme.recruitee.com/api/offers"]
    [job] = jobs
    assert job.source == "recruitee"
    assert job.company == "Acme B.V."
    assert job.apply_url == "https://acme.recruitee.com/o/swe-intern"
    assert job.description_text == f"{DESC}\n\n<p>Python.</p>"
    assert (job.city, job.state, job.country) == ("Amsterdam", "North Holland", "Netherlands")
    assert job.posted_at == datetime(2026, 11, 9, 15, 11, 23, tzinfo=timezone.utc)
    assert job.job_type == "internship"
    assert job.work_mode == "hybrid"


def test_recruitee_falls_back_to_parts_and_slug_and_skips_malformed(fake_http) -> None:
    fake_http(
        lambda url, params: (
            200,
            {
                "offers": [
                    _offer(location="", company_name=None, remote=True, hybrid=False),
                    _offer(careers_url="", careers_apply_url=""),  # no apply URL -> skipped
                ]
            },
        )
    )
    with RecruiteeClient() as client:
        [job] = client.fetch_jobs("acme")

    assert job.location == "Amsterdam, North Holland, Netherlands"
    assert job.company == "acme"
    assert job.work_mode == "remote"


@pytest.mark.parametrize("value", [None, "", "not a date"])
def test_recruitee_datetime_tolerates_bad_values(value) -> None:
    assert _parse_recruitee_datetime(value) is None


def _client_with(handler) -> RecruiteeClient:
    client = RecruiteeClient()
    client._client.close()
    client._client = httpx.Client(transport=httpx.MockTransport(handler))
    return client


def test_recruitee_follows_redirect_to_renamed_subdomain() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "old.recruitee.com":
            return httpx.Response(302, headers={"location": "https://new.recruitee.com/api/offers"})
        return httpx.Response(200, json={"offers": [_offer()]})

    with _client_with(handler) as client:
        assert len(client.fetch_jobs("old")) == 1


@pytest.mark.parametrize(
    "location",
    ["https://careers.acme.com/jobs", "http://new.recruitee.com/api/offers", "https://recruitee.com.evil.io/x"],
)
def test_recruitee_redirect_off_recruitee_is_reported_as_404(location: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(301, headers={"location": location})

    with _client_with(handler) as client, pytest.raises(httpx.HTTPStatusError) as excinfo:
        client.fetch_jobs("old")
    assert excinfo.value.response.status_code == 404


def test_recruitee_non_redirect_errors_propagate_unchanged() -> None:
    with _client_with(lambda request: httpx.Response(403)) as client, pytest.raises(httpx.HTTPStatusError) as excinfo:
        client.fetch_jobs("acme")
    assert excinfo.value.response.status_code == 403


@pytest.mark.parametrize("location", ["/api/offers/", "//new.recruitee.com/api/offers"])
def test_recruitee_resolves_relative_redirects(location: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/offers" and request.url.host == "old.recruitee.com":
            return httpx.Response(302, headers={"location": location})
        return httpx.Response(200, json={"offers": [_offer()]})

    with _client_with(handler) as client:
        assert len(client.fetch_jobs("old")) == 1


def test_recruitee_redirect_loop_is_reported_as_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://loop.recruitee.com/api/offers"})

    with _client_with(handler) as client, pytest.raises(httpx.HTTPStatusError) as excinfo:
        client.fetch_jobs("old")
    assert excinfo.value.response.status_code == 404


@pytest.mark.parametrize("slug", ["evil.example", "a/b", "a b", "a@b", "under_score", ""])
def test_recruitee_refuses_slugs_that_would_change_the_host(slug: str) -> None:
    with RecruiteeClient() as client:
        with pytest.raises(ValueError, match="invalid recruitee slug"):
            client._jobs_url(slug)


def test_recruitee_intern_title_wins_over_the_employment_type(fake_http) -> None:
    fake_http(lambda url, params: (200, {"offers": [_offer(employment_type_code="fulltime_permanent")]}))
    with RecruiteeClient() as client:
        [job] = client.fetch_jobs("acme")

    assert job.job_type == "internship"
