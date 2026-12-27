"""Tests for shared ORM model ownership and schema contract."""

from __future__ import annotations

from internnexus_core.models import (
    Base,
    Job,
    JobBoardMembership,
    JobBoardSnapshot,
    PipelineCommand,
    PipelineJobSighting,
    PipelineRun,
    PipelineSyncState,
)

EXPECTED_SHARED_MODELS = {
    "jobs": Job,
    "pipeline_job_sightings": PipelineJobSighting,
    "pipeline_runs": PipelineRun,
    "pipeline_commands": PipelineCommand,
    "job_board_snapshots": JobBoardSnapshot,
    "job_board_memberships": JobBoardMembership,
    "pipeline_sync_state": PipelineSyncState,
}


def test_core_metadata_matches_exact_shared_table_contract() -> None:
    assert set(Base.metadata.tables) == set(EXPECTED_SHARED_MODELS)
    for table_name, model_cls in EXPECTED_SHARED_MODELS.items():
        assert model_cls.__tablename__ == table_name


def test_job_board_membership_cascades_from_snapshot_composite_key() -> None:
    fks = list(JobBoardMembership.__table__.foreign_key_constraints)
    assert len(fks) == 1
    fk = fks[0]
    assert [col.name for col in fk.columns] == ["source", "company_slug"]
    assert fk.referred_table.name == "job_board_snapshots"
    assert fk.ondelete == "CASCADE"


def test_pipeline_sync_state_uses_non_autoincrement_singleton_pk() -> None:
    id_col = PipelineSyncState.__table__.c.id
    assert id_col.primary_key is True
    assert id_col.autoincrement is False
