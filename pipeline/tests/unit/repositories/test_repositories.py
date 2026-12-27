"""Unit tests for pipeline/repositories/__init__.py."""

from uuid import uuid4

import pytest

from pipeline.repositories import LocationUpdate


def test_sqlalchemy_repo_exports_boundary_symbols():
    from pipeline.repositories.sqlalchemy_repo import __all__

    assert set(__all__) == {"SQLAlchemyJobRepository"}


class TestStaleCountAndLocationGuards:
    @pytest.mark.asyncio
    async def test_count_stale_jobs_counts_only_active_rows(self):
        from sqlalchemy.dialects import postgresql

        from pipeline.repositories import sightings

        captured = []

        class _Res:
            def scalar(self):
                return 0

        class _Sess:
            async def execute(self, stmt):
                captured.append(str(stmt.compile(dialect=postgresql.dialect())))
                return _Res()

        await sightings.count_stale_jobs(_Sess(), uuid4())
        assert "jobs.is_active IS true" in captured[0]

    @pytest.mark.asyncio
    async def test_guarded_location_update_is_conditional_on_location(self):
        from sqlalchemy.dialects import postgresql

        from pipeline.repositories.sqlalchemy_repo import SQLAlchemyJobRepository

        executed = []

        class _Sess:
            async def execute(self, stmt, params=None, **kw):
                executed.append((str(stmt.compile(dialect=postgresql.dialect())), params))

            async def commit(self):
                pass

        job_id = uuid4()
        repo = SQLAlchemyJobRepository(_Sess())
        n = await repo.update_job_locations(
            [
                LocationUpdate(
                    job_id=job_id,
                    city="Denver",
                    state="CO",
                    country="US",
                    is_remote=False,
                    expected_location="Denver, CO",
                )
            ]
        )
        assert n == 1
        sql, params = executed[0]
        assert "jobs.location = " in sql
        assert params[0]["b_location"] == "Denver, CO"
