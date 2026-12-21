"""FastAPI logging middleware for structured request logging."""

from __future__ import annotations

import json
import logging
import time
from typing import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.infra.ip_pseudonym import pseudonymize_ip
from app.infra.rate_limiter import get_real_client_ip

logger = logging.getLogger("internnexus.access")

EXCLUDED_PATHS = {"/health", "/ready", "/docs", "/redoc", "/openapi.json"}


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Middleware to log all HTTP requests with structured JSON output."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        start_time = time.time()

        response = await call_next(request)

        duration_ms = round((time.time() - start_time) * 1000, 2)

        if request.url.path in EXCLUDED_PATHS:
            return response

        # The same proxy-aware address the rate limiter uses (the raw
        # X-Forwarded-For header is caller-controlled), stored as a keyed
        # pseudonym: enough to follow one client through the log without
        # keeping visitor addresses in container logs.
        client_ip = get_real_client_ip(request)

        log_entry = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "method": request.method,
            "path": request.url.path,
            "query_params": str(request.query_params) if request.query_params else None,
            "status_code": response.status_code,
            "duration_ms": duration_ms,
            "client": pseudonymize_ip(client_ip, purpose="access-log:v1") if client_ip else None,
            "user_agent": request.headers.get("user-agent"),
        }

        if any(request.url.path.startswith(path) for path in ["/auth", "/login", "/register"]):
            log_entry.pop("query_params", None)

        logger.info(json.dumps(log_entry))

        return response
