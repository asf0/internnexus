"""Regression test locking in the pgbouncer routing invariant.

`backend` and `mcp` are long-lived services that may safely route through the
transaction-mode `pgbouncer` service. `migrate` (runs DDL) and `pipeline`
(holds a session-level Postgres advisory lock for the whole run; see
pipeline/runtime/sync_lock.py) are INCOMPATIBLE with transaction pooling and
MUST keep connecting directly to `db`. This test parses docker-compose.yml
and asserts the effective POSTGRES_HOST resolved for each service, so a
future compose edit that reroutes pipeline/migrate through pgbouncer (or
stops routing backend/mcp through it) fails loudly.
"""

from __future__ import annotations

from typing import Any

import pytest
import yaml

from pipeline.tests.paths import PROJECT_ROOT

COMPOSE_PATH = PROJECT_ROOT / "docker-compose.yml"


def _load_compose() -> dict[str, Any]:
    """Load docker-compose.yml, relying on PyYAML's native `<<` merge-key
    support to resolve the `x-db-env` anchor merge (later same-key entries
    in a service's own `environment` block override the merged-in anchor
    value, per YAML merge-key semantics)."""
    with COMPOSE_PATH.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _effective_postgres_host(services: dict[str, Any], service_name: str) -> str:
    environment = services[service_name]["environment"]
    assert isinstance(environment, dict), (
        f"expected '{service_name}.environment' to resolve to a mapping "
        f"(merge keys expanded), got {type(environment)!r}"
    )
    assert "POSTGRES_HOST" in environment, f"'{service_name}' has no POSTGRES_HOST set"
    return environment["POSTGRES_HOST"]


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    return _load_compose()


@pytest.fixture(scope="module")
def services(compose: dict[str, Any]) -> dict[str, Any]:
    return compose["services"]


def test_merge_key_anchor_actually_expands_to_a_mapping(services: dict[str, Any]) -> None:
    """Sanity-check the YAML anchor/merge assumption the other assertions rely on."""
    for name in ("pipeline", "migrate", "backend", "mcp"):
        assert isinstance(services[name]["environment"], dict)
    # The shared anchor sets these on every merging service.
    for name in ("pipeline", "migrate", "backend", "mcp"):
        env = services[name]["environment"]
        assert env.get("POSTGRES_PORT") in ("5432", "6432")


def test_pipeline_connects_directly_to_db(services: dict[str, Any]) -> None:
    assert _effective_postgres_host(services, "pipeline") == "db"


def test_migrate_connects_directly_to_db(services: dict[str, Any]) -> None:
    assert _effective_postgres_host(services, "migrate") == "db"


def test_backend_routes_through_pgbouncer(services: dict[str, Any]) -> None:
    assert _effective_postgres_host(services, "backend") == "pgbouncer"


def test_mcp_routes_through_pgbouncer(services: dict[str, Any]) -> None:
    assert _effective_postgres_host(services, "mcp") == "pgbouncer"


def test_pgbouncer_service_runs_in_transaction_pool_mode(services: dict[str, Any]) -> None:
    assert "pgbouncer" in services
    pgbouncer_env = services["pgbouncer"]["environment"]
    assert pgbouncer_env.get("POOL_MODE") == "transaction"


@pytest.mark.parametrize("name", ["backend", "mcp"])
def test_pooled_services_wire_db_statement_cache_size(services: dict[str, Any], name: str) -> None:
    env = services[name]["environment"]
    assert env.get("DB_STATEMENT_CACHE_SIZE") == "${DB_STATEMENT_CACHE_SIZE:-}"


@pytest.mark.parametrize("name", ["pipeline", "migrate"])
def test_direct_db_services_omit_db_statement_cache_size(services: dict[str, Any], name: str) -> None:
    env = services[name]["environment"]
    assert "DB_STATEMENT_CACHE_SIZE" not in env


def test_job_cache_revalidation_secret_is_optional_in_dev_compose(services: dict[str, Any]) -> None:
    for name in ("backend", "pipeline"):
        assert services[name]["environment"].get("JOB_CACHE_REVALIDATION_SECRET") == "${JOB_CACHE_REVALIDATION_SECRET:-}"
    frontend_env = services["frontend"]["environment"]
    assert "JOB_CACHE_REVALIDATION_SECRET=${JOB_CACHE_REVALIDATION_SECRET:-}" in frontend_env
