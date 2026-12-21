from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from slowapi.errors import RateLimitExceeded

from app.api.auth import router as auth_router
from app.api.admin import router as admin_router
from app.api.jobs import router as jobs_router
from app.api.maintenance import router as maintenance_router
from app.api.matching import router as matching_router
from app.api.users import router as users_router
from app.infra.cache.cache_service import close_cache_service, get_redis
from app.infra.config import get_settings
from app.infra.db import async_engine, dispose_engines
from app.infra.http_client import close_http_client
from app.middleware.logging import RequestLoggingMiddleware
from app.middleware.query_timing import setup_query_timing
from app.middleware.security import SecurityHeadersMiddleware
from app.middleware.upload_limit import UploadSizeLimitMiddleware
from app.infra.rate_limiter import RATE_LIMITS, limiter
from app.services.errors import APIError
from app.infra.http_client import quiet_http_client_logs

logger = logging.getLogger(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    handlers=[logging.StreamHandler()],
)
quiet_http_client_logs()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifespan events."""
    setup_query_timing(async_engine)
    try:
        yield
    finally:
        await close_cache_service()
        await close_http_client()
        await dispose_engines()


def create_app(*, enable_docs: bool) -> FastAPI:
    """Build the bare application; the interactive docs and schema are opt-in."""
    return FastAPI(
        title="InternNexus API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if enable_docs else None,
        redoc_url="/redoc" if enable_docs else None,
        openapi_url="/openapi.json" if enable_docs else None,
    )


# The setting itself is optional so the MCP server can run without the
# secret; the API signs and verifies logins and must not start without it.
get_settings().require_auth_secret()

app = create_app(enable_docs=get_settings().enable_api_docs)

app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={
            "detail": "Rate limit exceeded. Please try again later.",
            "retry_after": getattr(exc, "retry_after", None),
        },
        headers={"Retry-After": str(getattr(exc, "retry_after", 60))},
    )


@app.exception_handler(APIError)
async def api_error_handler(request: Request, exc: APIError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.to_dict()})


origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000,http://localhost:8000").split(",")
    if origin.strip()
]
if "*" in origins:
    # allow_credentials=True with a wildcard origin would let any site read
    # authenticated responses.
    raise RuntimeError("CORS_ORIGINS must list explicit origins; '*' is not allowed")
app.add_middleware(UploadSizeLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestLoggingMiddleware)
# Middleware is executed in reverse registration order. Keep CORS last so it
# wraps error responses as well as normal routes and preflight requests.
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(auth_router)
app.include_router(users_router)
app.include_router(jobs_router, tags=["jobs"])
app.include_router(matching_router, tags=["matching"])
app.include_router(admin_router, tags=["admin"])
app.include_router(maintenance_router)


@app.get("/health")
@limiter.limit(RATE_LIMITS["health"])
def health_check(request: Request) -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
@limiter.limit(RATE_LIMITS["health"])
async def readiness_check(request: Request) -> dict[str, str | dict[str, str]]:
    checks: dict[str, str] = {}
    try:
        async with async_engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001  # readiness: any database failure means not ready
        logger.exception("Readiness check failed: database unavailable")
        checks["database"] = "error"
        raise APIError(error="DATABASE_UNAVAILABLE", message="Database unavailable", status_code=503, details=checks) from exc

    settings = get_settings()
    if settings.redis_url:
        try:
            client = get_redis()
            await client.ping()
            await client.aclose()
            checks["redis"] = "ok"
        except Exception as exc:  # noqa: BLE001  # readiness: any Redis failure means not ready
            checks["redis"] = "error"
            raise APIError(error="REDIS_UNAVAILABLE", message="Redis unavailable", status_code=503, details=checks) from exc
    else:
        checks["redis"] = "not_configured"

    return {"status": "ready", "checks": checks}
