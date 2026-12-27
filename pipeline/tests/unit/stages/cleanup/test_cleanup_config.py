"""Tests for cleanup config threading and default values."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from pipeline.stages.cleanup import batch_updater as bp
from pipeline.stages.cleanup import exporter as ex_mod
from pipeline.infra.pipeline_config import CleanupConfig, Config
import pipeline.runtime.orchestrator.steps as runner_module
from pipeline.runtime.orchestrator import PipelineRunner


class TestDefaultConfigValues:
    def test_parse_concurrency_default(self):
        assert CleanupConfig().parse_concurrency == 12

    def test_chunk_size_default(self):
        assert CleanupConfig().chunk_size == 5000

    def test_location_cache_max_size_default(self):
        assert CleanupConfig().location_cache_max_size == 10_000

    def test_warm_batch_default(self):
        assert CleanupConfig().warm_batch == 500

    def test_warm_batch_ge_1(self):
        with pytest.raises(ValueError):
            CleanupConfig(warm_batch=0)


class TestWarmBatchForwarded:
    """warm_batch is passed from PipelineRunner.step_cleanup through to cleanup_locations."""

    @pytest.mark.asyncio
    async def test_warm_batch_reaches_cleanup_locations(self, monkeypatch):
        captured_kwargs: dict = {}

        async def _fake_cleanup(**kwargs):
            captured_kwargs.update(kwargs)
            return 0

        monkeypatch.setattr(runner_module, "cleanup_locations", _fake_cleanup)

        config = Config()
        config.cleanup.warm_batch = 77
        runner = PipelineRunner(
            get_last_completed_run_started_at_func=AsyncMock(return_value=None)
        )
        runner.config = config

        await runner.step_cleanup(state=None)

        assert captured_kwargs.get("warm_batch") == 77
        assert captured_kwargs.get("chunk_size") == 5000
        assert captured_kwargs.get("parse_concurrency") == 12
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


class TestNonDefaultWarmBatch:
    """warm_batch controls concurrent parse grouping in production mode."""

    @pytest.mark.asyncio
    async def test_warm_batch_3_groups_parsing(self, monkeypatch, fake_location_cache, make_fake_job_repo):
        gather_sizes: list[int] = []

        async def _tracked_gather(*coros):
            gather_sizes.append(len(coros))
            results = []
            for c in coros:
                results.append(await c)
            return results

        monkeypatch.setattr(bp.asyncio, "gather", _tracked_gather)

        jobs = [
            SimpleNamespace(
                id=UUID(f"00000000-0000-0000-0000-{i:012d}"),
                source="test",
                location=f"City{i}",
                city=None,
                state=None,
                country=None,
            )
            for i in range(6)
        ]

        repo = make_fake_job_repo()
        repo.load(jobs, 6)
        monkeypatch.setattr(bp, "SQLAlchemyJobRepository", lambda _s: repo)

        fake_session = SimpleNamespace(expunge_all=lambda: None)

        await bp._process_production_mode_chunked(
            fake_session,  # pyright: ignore[reportArgumentType]
            since=None,
            process_all=True,
            limit=None,
            parse_concurrency=1,
            chunk_size=5000,
            location_cache_max_size=10_000,
            warm_batch=3,
        )

        assert gather_sizes == [3, 3], f"Expected gather batches [3, 3], got {gather_sizes}"
