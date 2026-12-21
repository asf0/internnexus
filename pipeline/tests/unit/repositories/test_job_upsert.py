"""Statement shape and change-reason accounting for the changed-only upsert."""

from __future__ import annotations

from sqlalchemy.dialects import postgresql

from pipeline.domain import JobSchema
from pipeline.domain.board_snapshot import job_content_hash
from pipeline.repositories.job_upsert import (
    CHANGE_REASONS,
    build_job_rows,
    changed_only_job_upsert,
    count_change_reasons,
)


def _compiled() -> str:
    job = JobSchema(
        source="greenhouse",
        title="Intern",
        company="Acme",
        location="Remote",
        apply_url="https://example.invalid/job",
        description_text="A description long enough to be a job posting.",
    )
    rows, _ = build_job_rows([job])
    return str(changed_only_job_upsert(rows).compile(dialect=postgresql.dialect()))


def test_unchanged_description_keeps_the_stored_value() -> None:
    sql = " ".join(_compiled().split())
    assert "description_text = CASE WHEN" in sql
    assert "ELSE jobs.description_text END" in sql


def test_returning_carries_one_flag_per_reason() -> None:
    sql = _compiled()
    returning = sql[sql.index("RETURNING") :]
    assert "jobs.id" in returning
    for reason in CHANGE_REASONS:
        assert f"changed_{reason}" in returning
    assert "old.id IS NULL" in returning


def test_count_change_reasons_tallies_flags() -> None:
    def row(**flags: bool) -> tuple:
        return ("id", *(flags.get(reason, False) for reason in CHANGE_REASONS))

    counts = count_change_reasons([row(inserted=True), row(posted_at=True, location=True), row(posted_at=True)])

    assert counts == {"inserted": 1, "posted_at": 2, "location": 1}


def test_count_change_reasons_ignores_id_only_rows() -> None:
    assert count_change_reasons([("id",), ("id2",)]) == {}


def test_rows_carry_the_type_and_mode_the_title_and_location_imply() -> None:
    job = JobSchema(
        source="lever",
        title="Data Intern",
        company="Acme",
        location="Remote, Germany",
        apply_url="https://example.invalid/job",
        description_text="A description long enough to be a job posting.",
        job_type="full_time",
    )
    before = job_content_hash(job)

    rows, _ = build_job_rows([job])

    assert (rows[0]["job_type"], rows[0]["work_mode"]) == ("internship", "remote")
    # The snapshot hash covers what the source sent, so no board looks changed.
    assert job.job_type == "full_time"
    assert job_content_hash(job) == before
