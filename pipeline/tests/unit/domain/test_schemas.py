from __future__ import annotations

from pipeline.tests.paths import PROJECT_ROOT
import sys
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from internnexus_core.jobs import JobSource as CoreJobSource
from internnexus_core.jobs import JobType as CoreJobType
from internnexus_core.jobs import WorkMode as CoreWorkMode

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.domain import JobSchema
from pipeline.domain.schemas import JobSource as DomainJobSource
from pipeline.domain.schemas import JobType as DomainJobType
from pipeline.domain.schemas import WorkMode as DomainWorkMode
from pipeline.infra.models import JobSource as OrmJobSource


def test_job_schema_accepts_only_database_sources() -> None:
    for source in ("greenhouse", "lever", "ashby", "recruitee", "workable", "rippling", "smartrecruiters", "manual"):
        job = JobSchema(
            source=source,
            title="Software Engineer",
            company="Acme",
            location="Remote",
            apply_url=f"https://example.com/{source}",
            description_text="desc",
        )
        assert job.source == source


@pytest.mark.parametrize("source", ["linkedin_scrape", "indeed_scrape"])
def test_job_schema_rejects_scraper_sources(source: str) -> None:
    with pytest.raises(ValidationError):
        JobSchema(
            source=source,
            title="Software Engineer",
            company="Acme",
            location="Remote",
            apply_url="https://example.com/apply",
            description_text="desc",
        )


@pytest.mark.parametrize("apply_url", ["", "   "])
def test_job_schema_rejects_empty_apply_url(apply_url: str) -> None:
    with pytest.raises(ValidationError, match="apply_url must not be empty"):
        JobSchema(
            source="greenhouse",
            title="Software Engineer",
            company="Acme",
            location="Remote",
            apply_url=apply_url,
            description_text="desc",
        )


def test_domain_job_sources_match_orm_enum() -> None:
    domain_sources = set(DomainJobSource.__args__)
    orm_sources = {source.value for source in OrmJobSource}

    assert domain_sources == orm_sources
    for source in domain_sources:
        assert OrmJobSource(source).value == source


def test_job_schema_accepted_sources_convert_to_orm_enum() -> None:
    job = JobSchema(
        source="greenhouse",
        title="Software Engineer",
        company="Acme",
        location="Remote",
        apply_url="https://example.com/apply",
        description_text="desc",
    )

    assert OrmJobSource(job.source) is OrmJobSource.greenhouse


@pytest.mark.parametrize(
    ("domain_literal", "core_enum", "expected_size"),
    [
        (DomainJobSource, CoreJobSource, 8),
        (DomainJobType, CoreJobType, 3),
        (DomainWorkMode, CoreWorkMode, 3),
    ],
    ids=["JobSource", "JobType", "WorkMode"],
)
def test_domain_literals_match_core_enum(domain_literal, core_enum, expected_size) -> None:
    literal_values = set(get_args(domain_literal))
    assert literal_values == {m.value for m in core_enum}
    assert len(literal_values) == len(core_enum) == expected_size


def test_lone_surrogates_are_stripped_so_snapshots_and_the_database_can_encode_them() -> None:
    from pipeline.domain.board_snapshot import build_board_snapshot, job_content_hash

    job = JobSchema(
        source="greenhouse",
        title="Engineer \ud83d",
        company="Ex\udc00ample",
        location="Remote \ud800",
        city="\ud83dParis",
        apply_url="https://example.com/jobs/1\ud83d",
        description_text="desc \ud83d here",
    )

    assert (job.title, job.company, job.location, job.city) == ("Engineer ", "Example", "Remote ", "Paris")
    assert job.apply_url == "https://example.com/jobs/1"
    assert job.description_text == "desc  here"
    job_content_hash(job).encode()
    build_board_snapshot([job])


def test_valid_surrogate_pair_is_kept() -> None:
    job = JobSchema(
        source="greenhouse",
        title="Engineer \U0001f600",
        company="Example",
        location="Remote",
        apply_url="https://example.com/jobs/2",
        description_text="desc",
    )

    assert job.title == "Engineer \U0001f600"


def _job_with_url(url: str) -> JobSchema:
    return JobSchema(
        source="greenhouse",
        title="Software Engineer",
        company="Acme",
        location="Remote",
        apply_url=url,
        description_text="desc",
    )


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JavaScript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "vbscript:msgbox(1)",
        "ftp://example.com/job",
        "//example.com/job",
        "example.com/job",
        "/jobs/123",
        "https://",
        "http://",
        "https:/relative",
        "http:///path",
        " javascript:alert(1) ",
    ],
)
def test_apply_url_must_be_http_or_https(url: str) -> None:
    with pytest.raises(ValidationError):
        _job_with_url(url)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://boards.greenhouse.io/acme/jobs/1", "https://boards.greenhouse.io/acme/jobs/1"),
        ("http://example.com/job", "http://example.com/job"),
        ("HTTPS://Example.com/Job", "HTTPS://Example.com/Job"),
        ("  https://example.com/job  ", "https://example.com/job"),
    ],
)
def test_apply_url_accepts_http_and_https_case_insensitively(url: str, expected: str) -> None:
    assert _job_with_url(url).apply_url == expected
