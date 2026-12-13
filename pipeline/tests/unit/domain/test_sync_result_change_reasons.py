"""change_reasons survives persistence and never breaks a resume."""

from __future__ import annotations

from uuid import uuid4

import pytest

from pipeline.domain.sync_result import IngestResult


def test_change_reasons_round_trip() -> None:
    result = IngestResult(
        sync_id=uuid4(),
        total_fetched=3,
        source_counts={"greenhouse": 3},
        fetch_error_counts={},
        source_complete={"greenhouse": True},
        change_reasons={"posted_at": 2, "inserted": 1},
    )

    restored = IngestResult.from_metadata(result.to_metadata())

    assert restored is not None
    assert restored.change_reasons == {"posted_at": 2, "inserted": 1}


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        (["x"], {}),
        ("abc", {}),
        (None, {}),
        ({"posted_at": "x", "inserted": 4}, {"inserted": 4}),
    ],
)
def test_bad_change_reasons_do_not_invalidate_the_result(stored, expected) -> None:
    metadata = IngestResult.empty(uuid4()).to_metadata()
    metadata["jobs_changed"] = 7
    metadata["change_reasons"] = stored

    restored = IngestResult.from_metadata(metadata)

    assert restored is not None
    assert restored.jobs_changed == 7
    assert restored.change_reasons == expected
