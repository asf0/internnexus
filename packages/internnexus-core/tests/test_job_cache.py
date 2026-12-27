"""Tests for safe public-job cache invalidation diagnostics."""

from __future__ import annotations

import logging

import pytest

from internnexus_core.job_cache import invalidate_public_job_cache


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("frontend_internal_url", "secret", "expected_missing", "expected_absent"),
    [
        ("", "", ("FRONTEND_INTERNAL_URL", "JOB_CACHE_REVALIDATION_SECRET"), ()),
        ("", "secret-token", ("FRONTEND_INTERNAL_URL",), ("JOB_CACHE_REVALIDATION_SECRET",)),
        ("http://frontend:3000", "", ("JOB_CACHE_REVALIDATION_SECRET",), ("FRONTEND_INTERNAL_URL",)),
    ],
)
async def test_missing_invalidation_config_names_only_missing_settings(
    caplog: pytest.LogCaptureFixture,
    frontend_internal_url: str,
    secret: str,
    expected_missing: tuple[str, ...],
    expected_absent: tuple[str, ...],
) -> None:
    with caplog.at_level(logging.WARNING):
        await invalidate_public_job_cache(
            ["job-1"],
            frontend_internal_url=frontend_internal_url,
            secret=secret,
        )

    for setting in expected_missing:
        assert setting in caplog.text
    for setting in expected_absent:
        assert setting not in caplog.text
