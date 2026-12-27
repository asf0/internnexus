from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services.matching.ranking import return_cached_first_page


def _cached_match(index: int) -> dict[str, object]:
    return {
        "job_id": str(uuid4()),
        "score": 0.8,
        "match_percentage": 80.0,
        "title": f"Job {index}",
        "company": "Example",
        "location": "Remote",
        "apply_url": "https://example.com/apply",
        "description_html": "<p>Description</p>",
        "posted_at": datetime(2020, 1, 1, tzinfo=timezone.utc).isoformat(),
    }


@pytest.mark.asyncio
async def test_cached_first_page_preserves_page_and_full_total() -> None:
    cache = AsyncMock()
    cache.get_cached_session_for_resume.return_value = "session-1"
    cache.validate_match_session.return_value = True
    cache.get_paginated_matches.return_value = ([_cached_match(index) for index in range(20)], 45)

    response = await return_cached_first_page(
        cache_service=cache,
        user_id=uuid4(),
        cache_hash="resume-hash",
        min_score=0.5,
        page_size=20,
    )

    assert response is not None
    assert len(response.matches) == 20
    assert response.total == 45
    assert response.total_pages == 3
    assert "description_text" not in response.matches[0].model_dump()


def _row(score: float, *, days_old: int | None):
    from datetime import timedelta
    from types import SimpleNamespace

    posted_at = None if days_old is None else datetime.now(timezone.utc) - timedelta(days=days_old)
    return (score, SimpleNamespace(posted_at=posted_at), {})


def test_fallback_is_decided_after_the_recency_window() -> None:
    from app.services.matching.ranking import select_ranked_rows

    old_strong = _row(0.9, days_old=400)
    recent_weak = _row(0.3, days_old=5)
    undated_weak = _row(0.2, days_old=None)

    recent, chosen, used_fallback = select_ranked_rows([old_strong, recent_weak, undated_weak], 0.5, 20)

    # Before: the old job passed the threshold, no fallback, then recency emptied the result.
    assert recent == [recent_weak, undated_weak]
    assert chosen == [recent_weak, undated_weak]
    assert used_fallback is True


def test_threshold_applies_to_recent_rows_without_fallback() -> None:
    from app.services.matching.ranking import select_ranked_rows

    strong, weak = _row(0.8, days_old=3), _row(0.4, days_old=3)

    _, chosen, used_fallback = select_ranked_rows([strong, weak], 0.5, 20)

    assert chosen == [strong]
    assert used_fallback is False
    assert select_ranked_rows([], 0.5, 20) == ([], [], False)


@pytest.mark.parametrize("all_stale", [True, False])
async def test_only_eligible_candidates_are_scored(monkeypatch, all_stale):
    from datetime import timedelta
    from types import SimpleNamespace
    from unittest.mock import Mock

    from app.services.matching import ranking

    cutoff = datetime.now(timezone.utc)
    cutoff_fn = Mock(return_value=cutoff)
    monkeypatch.setattr(ranking, "_recency_cutoff", cutoff_fn)
    score = Mock(return_value=0.4)
    monkeypatch.setattr(ranking, "skill_title_score", score)
    monkeypatch.setattr(ranking, "job_to_match_result", lambda job, **kwargs: job.title)
    stale = SimpleNamespace(posted_at=cutoff - timedelta(microseconds=1))
    rows = [(stale, 1.0)]
    if not all_stale:
        for title, posted_at in [("boundary", cutoff), ("undated", None)]:
            job = SimpleNamespace(posted_at=posted_at, title=title, description_text="text", work_mode=None)
            rows.append((job, 0.1))
    result = Mock()
    result.tuples.return_value.all.return_value = rows
    db = AsyncMock()
    db.execute.side_effect = [None, result]

    matches, fallback = await ranking.rank_matches(db, [0.1] * 1024, "Python", 1.0)

    cutoff_fn.assert_called_once()
    expected = [] if all_stale else ["boundary", "undated"]
    assert [call.args[1] for call in score.call_args_list] == expected
    assert sorted(matches) == expected
    assert fallback == bool(expected)
