from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import httpx
from internnexus_core.embedding import embedding_auth_headers
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.infra.settings import get_settings
from pipeline.infra.db import AsyncSessionLocal
from pipeline.infra.pipeline_config import get_config

logger = logging.getLogger(__name__)


@dataclass
class HealthCheckResult:
    """Outcome of one check.

    ``critical`` checks gate the whole run. Non-critical ones only warn: the
    AI endpoint gates classify/embed at step time (``ai_endpoint_reachable``),
    and ingest already tolerates per-board API failures, so neither should
    stop ingest and the job lifecycle from running.
    """

    name: str
    healthy: bool
    message: str
    details: dict[str, Any] | None = None
    critical: bool = True


async def check_database(session: AsyncSession | None = None) -> HealthCheckResult:
    should_close = session is None
    active_session = session if session is not None else AsyncSessionLocal()

    try:
        result = await active_session.execute(text("SELECT 1"))
        row = result.scalar()
        if row == 1:
            return HealthCheckResult(
                name="Database",
                healthy=True,
                message="Database connection successful",
            )
        return HealthCheckResult(
            name="Database",
            healthy=False,
            message="Database query returned unexpected result",
        )
    except Exception as e:  # noqa: BLE001  # health check: any DB failure means unhealthy
        return HealthCheckResult(
            name="Database",
            healthy=False,
            message=f"Database connection failed: {e}",
        )
    finally:
        if should_close:
            await active_session.close()


async def check_embedding_service() -> HealthCheckResult:
    settings = get_settings()
    base_url = settings.openai_base_url.rstrip("/")
    embeddings_url = f"{base_url}/embeddings" if base_url.endswith("/v1") else f"{base_url}/v1/embeddings"
    timeout = float(get_config().health_check.timeout)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                embeddings_url,
                json={
                    "model": settings.embedding_model,
                    "input": "health check",
                    "dimensions": settings.embedding_dimensions,
                },
                headers=embedding_auth_headers(
                    secret.get_secret_value() if (secret := settings.embedding_api_key) else None
                ),
            )
            response.raise_for_status()
        payload = response.json()
        items = payload.get("data") if isinstance(payload, dict) else None
        embedding = (
            items[0].get("embedding") if isinstance(items, list) and items and isinstance(items[0], dict) else None
        )
        if not isinstance(embedding, list) or len(embedding) < settings.embedding_dimensions:
            actual = len(embedding) if isinstance(embedding, list) else 0
            raise ValueError(f"expected at least {settings.embedding_dimensions} dimensions, received {actual}")
        # Matryoshka embedding models may return their full native width even
        # when the request asks for fewer dimensions. The runtime embedding
        # client truncates those vectors to the configured width, so the health
        # check must accept the same responses instead of reporting a failure.
        embedding = embedding[: settings.embedding_dimensions]
        return HealthCheckResult(
            name="Embedding Service",
            healthy=True,
            critical=False,
            message=f"Embedding endpoint returned {len(embedding)} dimensions",
            details={"url": embeddings_url, "dimensions": len(embedding)},
        )
    except Exception as exc:  # noqa: BLE001  # any API failure means unhealthy
        return HealthCheckResult(
            name="Embedding Service",
            healthy=False,
            critical=False,
            message=f"Embedding endpoint check failed: {exc}",
            details={"url": embeddings_url},
        )


async def check_job_apis() -> HealthCheckResult:
    settings = get_settings()
    config = get_config()
    timeout = float(config.health_check.timeout)

    endpoints: dict[str, tuple[str, dict[str, str] | None, set[int]]] = {
        "greenhouse": (f"{settings.greenhouse_api_url.rstrip('/')}/example/jobs", None, {200, 404}),
        "lever": (f"{settings.lever_api_url.rstrip('/')}/bluesight", {"mode": "json"}, {200, 404}),
        "lever_eu": (f"{settings.lever_eu_api_url.rstrip('/')}/bluesight", {"mode": "json"}, {200, 404}),
        "ashby": (f"{settings.ashby_api_url.rstrip('/')}/example", None, {200, 404}),
        "recruitee": (settings.recruitee_api_url.format(slug="example"), None, {200, 404}),
        "workable": (f"{settings.workable_api_url}/example", None, {200, 404}),
        "rippling": (f"{settings.rippling_api_url}/example/jobs", None, {200, 404}),
        "smartrecruiters": (f"{settings.smartrecruiters_api_url}/example/postings", {"limit": "1"}, {200, 404}),
        "simplify_intern": (settings.simplify_jobs_intern_url, None, {200}),
        "simplify_new_grad": (settings.simplify_jobs_new_grad_url, None, {200}),
    }

    # An unset URL (the optional Simplify lists) has nothing to check.
    endpoints = {name: endpoint for name, endpoint in endpoints.items() if endpoint[0]}

    async def _probe(
        client: httpx.AsyncClient,
        name: str,
        url: str,
        params: dict[str, str] | None,
        accepted: set[int],
    ) -> tuple[str, dict[str, Any]]:
        try:
            response = await client.get(url, params=params)
            return name, {
                "healthy": response.status_code in accepted,
                "status_code": response.status_code,
                "url": url,
            }
        except Exception as exc:  # noqa: BLE001  # health report preserves each service failure
            logger.debug("%s health check failed: %s", name, exc)
            return name, {"healthy": False, "url": url, "error": str(exc)}

    async with httpx.AsyncClient(timeout=timeout) as client:
        probed = await asyncio.gather(
            *(_probe(client, name, url, params, accepted) for name, (url, params, accepted) in endpoints.items())
        )
    details: dict[str, Any] = dict(probed)

    failed = [name for name, detail in details.items() if not detail["healthy"]]
    return HealthCheckResult(
        name="Job APIs",
        healthy=not failed,
        critical=False,
        message="All APIs reachable" if not failed else f"Failed: {', '.join(failed)}",
        details=details,
    )


async def run_health_checks() -> list[HealthCheckResult]:
    return list(
        await asyncio.gather(
            check_database(),
            check_embedding_service(),
            check_job_apis(),
        )
    )


def print_health_report(results: list[HealthCheckResult], *, strict: bool = False) -> bool:
    """Log every result; return whether all critical checks passed.

    With ``strict`` (the ``--check`` command) every check must pass, so a
    dead AI endpoint still shows up in the exit code.
    """
    critical_healthy = True
    for r in results:
        if r.healthy:
            logger.info(f"  [OK] {r.name}: {r.message}")
        elif r.critical:
            logger.error(f"  [FAIL] {r.name}: {r.message}")
            critical_healthy = False
        else:
            logger.warning(f"  [WARN] {r.name}: {r.message} (non-critical; dependent steps may be skipped)")

    if strict:
        return all(r.healthy for r in results)
    return critical_healthy


def _models_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    return f"{base}/models" if base.endswith("/v1") else f"{base}/v1/models"


async def ai_endpoint_reachable(base_url: str, timeout: float | None = None) -> bool:
    """Whether an OpenAI-compatible endpoint can be connected to at all.

    Only a failure to *connect* (refused, DNS, connect timeout, bad URL) means
    unreachable, which is the case while the AI box is offline or behind a
    missing VPN. Any HTTP response, even an error status, and a slow answer
    after connecting count as reachable: the step's own error handling deals
    with a misbehaving or busy server.
    """
    url = _models_url(base_url)
    if timeout is None:
        timeout = float(get_config().health_check.timeout)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            await client.get(url)
    except (
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.ProxyError,
        httpx.UnsupportedProtocol,
        httpx.InvalidURL,
    ) as exc:
        logger.warning("AI endpoint %s unreachable: %s", url, exc)
        return False
    except httpx.HTTPError as exc:
        logger.info("AI endpoint %s connected but did not answer cleanly (%s); treating as reachable", url, exc)
    return True


async def run_and_report_health(*, strict: bool = False) -> bool:
    """Run all checks and log the report; see :func:`print_health_report`."""
    return print_health_report(await run_health_checks(), strict=strict)
