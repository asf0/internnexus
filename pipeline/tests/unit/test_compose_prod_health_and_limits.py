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
