"""Tests for cleanup config threading and default values."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from pipeline.stages.cleanup import exporter as ex_mod
from pipeline.infra.pipeline_config import CleanupConfig, Config
import pipeline.runtime.orchestrator.steps as runner_module
from pipeline.runtime.orchestrator import PipelineRunner


class TestDefaultConfigValues:
    def test_chunk_size_default(self):
        assert CleanupConfig().chunk_size == 5000

    def test_location_cache_max_size_default(self):
        assert CleanupConfig().location_cache_max_size == 10_000


class TestCleanupConfigForwarded:
    """CleanupConfig values are passed from PipelineRunner.step_cleanup to cleanup_locations."""

    @pytest.mark.asyncio
    async def test_config_reaches_cleanup_locations(self, monkeypatch):
        captured_kwargs: dict = {}

        async def _fake_cleanup(**kwargs):
            captured_kwargs.update(kwargs)
            return 0

        monkeypatch.setattr(runner_module, "cleanup_locations", _fake_cleanup)

        config = Config()
        config.cleanup.chunk_size = 2500
        runner = PipelineRunner(
            get_last_completed_run_started_at_func=AsyncMock(return_value=None)
        )
        runner.config = config

        await runner.step_cleanup(state=None)

        assert captured_kwargs.get("chunk_size") == 2500
        assert captured_kwargs.get("location_cache_max_size") == 10_000


class TestNonDefaultTestChunkSize:
    """A non-default chunk_size reaches repository pagination."""

    @pytest.mark.asyncio
    async def test_chunk_size_100_reaches_pagination(
        self, monkeypatch, tmp_path, fake_location_cache, make_fake_job_repo
    ):
        output_dir = tmp_path / "output"
        monkeypatch.setattr(ex_mod, "OUTPUT_DIR", output_dir)

        repo = make_fake_job_repo()
        repo.load([], 1)
        monkeypatch.setattr(ex_mod, "SQLAlchemyJobRepository", lambda _s: repo)

        await ex_mod._process_test_mode_chunked(
            SimpleNamespace(),  # pyright: ignore[reportArgumentType]
            since=None,
            process_all=True,
            limit=None,
            chunk_size=100,
            location_cache_max_size=10_000,
        )

        assert (output_dir / "location_test_results.csv").exists()
        assert len(repo.pagination_calls) >= 1
        for call in repo.pagination_calls:
            assert call["limit"] == 100, f"Expected limit=100, got {call['limit']}"
