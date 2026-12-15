"""Graceful handling of corrupt or missing data files."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

import pipeline.stages.ingest.slug_cooldown as ingest_core
from pipeline.stages.ingest.slug_cooldown import (
    load_slug_404_cache as _load_slug_404_cache,
    prune_slug_404_cache as _prune_slug_404_cache,
    save_slug_404_cache as _save_slug_404_cache,
)
from pipeline.stages.ingest.sources import registry as registry_module


@pytest.fixture
def temp_dir(tmp_path: Path) -> Path:
    return tmp_path


def test_load_slug_404_cache_missing_file_returns_empty(
    temp_dir: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("DATA_DIR", str(temp_dir))
    assert _load_slug_404_cache() == {}


def test_load_slug_404_cache_corrupt_json_returns_empty(
    temp_dir: Path,
    monkeypatch,
) -> None:
    corrupt = temp_dir / "slug_404_cache.json"
    corrupt.write_text("not json", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(temp_dir))
    assert _load_slug_404_cache() == {}


def test_load_slug_404_cache_invalid_values_are_ignored(
    temp_dir: Path,
    monkeypatch,
) -> None:
    cache_file = temp_dir / "slug_404_cache.json"
    cache_file.write_text(
        json.dumps({"greenhouse": {"valid": 12345.0, "invalid": "not-a-number"}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("DATA_DIR", str(temp_dir))
    result = _load_slug_404_cache()
    assert "greenhouse" in result
    assert "valid" in result["greenhouse"]
    assert "invalid" not in result["greenhouse"]


def test_slug_cache_prune_removes_entries_past_retention() -> None:
    now = time.time()
    retention = ingest_core.SLUG_404_RETENTION_SECONDS
    cache = {
        "greenhouse": {
            "active": now + 3600,
            "expired_recently": now - 3 * 24 * 3600,
            "confirmed_expired_recently": -(now - 3 * 24 * 3600),
            "forgotten": now - retention - 1,
        }
    }
    pruned = _prune_slug_404_cache(cache)
    assert set(pruned["greenhouse"]) == {"active", "expired_recently", "confirmed_expired_recently"}


def test_entry_from_a_run_days_ago_still_confirms_the_next_404(temp_dir: Path, monkeypatch) -> None:
    """Runs are manual and often more than a cooldown apart; confirmation must survive that."""
    monkeypatch.setenv("DATA_DIR", str(temp_dir))
    expired_two_days_ago = time.time() - 2 * 24 * 3600
    ingest_core.save_source_404_cache("lever", {"deadco": expired_two_days_ago})
    # Another source saving in between must not drop lever's entry.
    ingest_core.save_source_404_cache("greenhouse", {"other": time.time() + 3600})

    assert "deadco" in _load_slug_404_cache()["lever"]


def test_saving_one_source_keeps_other_sources_as_stored(temp_dir: Path, monkeypatch) -> None:
    monkeypatch.setenv("DATA_DIR", str(temp_dir))
    _save_slug_404_cache({"lever": {"a": 1.0}, "greenhouse": {"b": time.time() + 3600}})

    ingest_core.save_source_404_cache("greenhouse", {})

    assert _load_slug_404_cache() == {"lever": {"a": 1.0}}


def test_slug_cache_prune_caps_per_source() -> None:
    now = time.time()
    cache = {"greenhouse": {f"slug_{i}": now + i for i in range(10)}}
    pruned = _prune_slug_404_cache(cache, max_entries=3)
    assert len(pruned["greenhouse"]) == 3
    # Most-recently expiring entries should be retained.
    assert set(pruned["greenhouse"]) == {"slug_7", "slug_8", "slug_9"}


def test_slug_cache_prune_drops_empty_sources() -> None:
    now = time.time()
    cache = {
        "greenhouse": {"expired": now - ingest_core.SLUG_404_RETENTION_SECONDS - 1},
        "lever": {"active": now + 3600},
    }
    pruned = _prune_slug_404_cache(cache)
    assert "greenhouse" not in pruned
    assert "lever" in pruned


def test_slug_cache_atomic_write_saves_target_and_cleans_tmp(
    temp_dir: Path,
    monkeypatch,
) -> None:
    cache_file = temp_dir / "slug_404_cache.json"
    monkeypatch.setenv("DATA_DIR", str(temp_dir))
    cache = {"greenhouse": {"slug": 12345.0}}

    _save_slug_404_cache(cache)

    assert cache_file.exists()
    assert json.loads(cache_file.read_text()) == cache
    assert not (temp_dir / "slug_404_cache.json.tmp").exists()


def test_slug_cache_load_after_atomic_write_round_trips(
    temp_dir: Path,
    monkeypatch,
) -> None:
    cache_file = temp_dir / "slug_404_cache.json"
    monkeypatch.setenv("DATA_DIR", str(temp_dir))
    cache = {"greenhouse": {"slug": 12345.0}}

    _save_slug_404_cache(cache)
    loaded = _load_slug_404_cache()

    assert loaded == {"greenhouse": {"slug": 12345.0}}


def test_slug_cache_path_follows_data_dir(temp_dir: Path, monkeypatch) -> None:
    """The cache must live on the persistent data volume, not inside the image."""
    monkeypatch.setenv("DATA_DIR", str(temp_dir))
    assert ingest_core.slug_404_cache_path() == temp_dir / "slug_404_cache.json"


def test_slug_cache_save_failure_is_logged_as_warning(temp_dir: Path, monkeypatch, caplog) -> None:
    blocker = temp_dir / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(blocker))

    with caplog.at_level("WARNING", logger=ingest_core.__name__):
        _save_slug_404_cache({"greenhouse": {"slug": 1.0}})

    assert any("Failed to save slug 404 cache" in r.message for r in caplog.records)
