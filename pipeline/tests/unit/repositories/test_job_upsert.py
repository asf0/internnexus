"""Statement shape and change-reason accounting for the changed-only upsert."""

from __future__ import annotations

from sqlalchemy.dialects import postgresql

from pipeline.domain import JobSchema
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
