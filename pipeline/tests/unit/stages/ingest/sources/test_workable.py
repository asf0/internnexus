"""Unit tests for the Workable adapter."""

from __future__ import annotations

from datetime import timedelta

from pipeline.stages.ingest.sources.workable import WorkableClient

DESC = "<p>A sufficiently long internship description.</p>"


def _job(**overrides):
    job = {
        "title": "Marketing Intern",
        "employment_type": "Internship",
        "telecommuting": False,
        "url": "https://apply.workable.com/j/ABC123",
        "application_url": "https://apply.workable.com/j/ABC123/apply",
        "published_on": "2026-11-23",
        "city": "New York",
        "state": "New York",
        "country": "United States",
        "description": DESC,
    }
    job.update(overrides)
    return job


def test_workable_uses_account_name_and_details_param(fake_http) -> None:
    seen = []

    def router(url, params):
        seen.append((url, params))
        return 200, {"name": "Acme Inc", "jobs": [_job()]}

    fake_http(router)
    with WorkableClient() as client:
        [job] = client.fetch_jobs("acme")

    assert seen == [("https://apply.workable.com/api/v1/widget/accounts/acme", {"details": "true"})]
    assert job.source == "workable"
    assert job.company == "Acme Inc"
    assert job.apply_url == "https://apply.workable.com/j/ABC123"
    assert job.location == "New York, New York, United States"
    assert job.description_text == DESC
    assert job.posted_at is not None and job.posted_at.date().isoformat() == "2026-11-23"
    assert job.job_type == "internship"
    assert job.work_mode is None


def test_workable_remote_flag_slug_fallback_and_malformed_skip(fake_http) -> None:
    fake_http(
        lambda url, params: (
            200,
            {"name": "", "jobs": [_job(telecommuting=True), _job(url=None, shortlink=None, application_url=None)]},
        )
    )
    with WorkableClient() as client:
        [job] = client.fetch_jobs("acme")

    assert job.company == "acme"
    assert job.work_mode == "remote"


def test_workable_merges_per_city_entries_of_one_job(fake_http) -> None:
    fake_http(
        lambda url, params: (
            200,
            {
                "name": "Acme",
                "jobs": [
                    _job(city="Los Angeles", state="California"),
                    _job(),
                    _job(),  # exact duplicate collapses too
                    _job(url="https://apply.workable.com/j/OTHER"),
                ],
            },
        )
    )
    with WorkableClient() as client:
        jobs = client.fetch_jobs("acme")

    assert [job.apply_url for job in jobs] == [
        "https://apply.workable.com/j/ABC123",
        "https://apply.workable.com/j/OTHER",
    ]
    merged = jobs[0]
    assert merged.location == "Los Angeles, California, United States; New York, New York, United States"
    assert (merged.city, merged.state, merged.country) == (None, None, "United States")


def test_workable_merge_is_independent_of_api_order(fake_http) -> None:
    la, ny = _job(city="Los Angeles", state="California"), _job()
    results = []
    for order in ([la, ny], [ny, la]):
        fake_http(lambda url, params, order=order: (200, {"name": "Acme", "jobs": order}))
        with WorkableClient() as client:
            results.append(client.fetch_jobs("acme")[0])
    assert results[0] == results[1]


def test_workable_dates_are_utc(fake_http) -> None:
    fake_http(lambda url, params: (200, {"name": "Acme", "jobs": [_job()]}))
    with WorkableClient() as client:
        [job] = client.fetch_jobs("acme")
    assert job.posted_at is not None and job.posted_at.utcoffset() == timedelta(0)


def test_workable_intern_title_wins_over_the_employment_type(fake_http) -> None:
    fake_http(lambda url, params: (200, {"name": "Acme", "jobs": [_job(employment_type="Full-time")]}))
    with WorkableClient() as client:
        [job] = client.fetch_jobs("acme")

    assert job.job_type == "internship"
