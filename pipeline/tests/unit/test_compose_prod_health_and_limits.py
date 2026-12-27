"""Production compose: healthchecks must prove the database works, and the
memory limits documented in .env.example must not be silently ignored."""

from __future__ import annotations

from typing import Any

import pytest
import yaml
from pipeline.tests.paths import PROJECT_ROOT


@pytest.fixture(scope="module")
def services() -> dict[str, Any]:
    text = (PROJECT_ROOT / "deploy" / "compose.prod.yml").read_text(encoding="utf-8")
    return yaml.safe_load(text)["services"]


@pytest.mark.parametrize("name", ["backend", "mcp"])
def test_healthcheck_queries_the_database(services: dict[str, Any], name: str) -> None:
    assert "/ready" in " ".join(services[name]["healthcheck"]["test"])


def test_mcp_probe_survives_compose_interpolation_and_old_images(services: dict[str, Any]) -> None:
    command = services["mcp"]["healthcheck"]["test"][1]
    # A single "$" would be interpolated by Compose to an empty string.
    assert "$" not in command.replace("$$", "")
    assert '[ "$$code" = 404 ] && curl -fsS -m 1 http://localhost:8001/health' in command


@pytest.mark.parametrize(
    ("name", "variable"),
    [
        ("db", "DB_MEMORY_LIMIT"),
        ("pgbouncer", "PGBOUNCER_MEMORY_LIMIT"),
        ("migrate", "BACKEND_MEMORY_LIMIT"),
        ("backend", "BACKEND_MEMORY_LIMIT"),
        ("mcp", "MCP_MEMORY_LIMIT"),
        ("frontend", "FRONTEND_MEMORY_LIMIT"),
        ("pipeline", "PIPELINE_MEMORY_LIMIT"),
    ],
)
def test_memory_limit_is_configurable(services: dict[str, Any], name: str, variable: str) -> None:
    assert services[name]["mem_limit"].startswith(f"${{{variable}:-")


@pytest.mark.parametrize("name", ["backend", "mcp"])
def test_pooled_services_wire_db_statement_cache_size(services: dict[str, Any], name: str) -> None:
    assert services[name]["environment"].get("DB_STATEMENT_CACHE_SIZE") == "${DB_STATEMENT_CACHE_SIZE:-}"


@pytest.mark.parametrize("name", ["pipeline", "migrate"])
def test_direct_db_services_omit_db_statement_cache_size(services: dict[str, Any], name: str) -> None:
    assert "DB_STATEMENT_CACHE_SIZE" not in services[name]["environment"]


@pytest.mark.parametrize("name", ["backend", "frontend", "pipeline"])
def test_job_cache_revalidation_secret_is_optional(services: dict[str, Any], name: str) -> None:
    assert services[name]["environment"].get("JOB_CACHE_REVALIDATION_SECRET") == "${JOB_CACHE_REVALIDATION_SECRET:-}"


def test_removed_legacy_env_vars_are_absent_from_prod_compose(services: dict[str, Any]) -> None:
    for removed in ("BENCHMARK_COUNTERS_ENABLED", "BENCHMARK_COUNTERS_SECRET"):
        assert removed not in services["backend"]["environment"]
    for removed in ("SIMPLIFY_JOBS_INTERN_URL", "SIMPLIFY_JOBS_NEW_GRAD_URL"):
        assert removed not in services["pipeline"]["environment"]
