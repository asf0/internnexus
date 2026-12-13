"""Reject API traffic with 503 while maintenance mode is on.

Pure ASGI (not ``BaseHTTPMiddleware``) so allowed requests stream through
untouched. Health checks, the public status endpoint, the admin API and the
sign-in endpoints stay reachable, so an admin can still log in and switch
maintenance off.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.schemas.maintenance import MaintenanceStatus
from app.services.maintenance import get_cached_status

DEFAULT_RETRY_AFTER_SECONDS = 300
DEFAULT_MESSAGE = "InternNexus is undergoing maintenance. Please try again shortly."

_EXEMPT_EXACT = frozenset(
    {
        "/health",
        "/ready",
        "/maintenance",
        "/admin",
        "/auth/login",
        "/auth/oauth/callback",
        "/auth/logout",
    }
)
_EXEMPT_PREFIXES = ("/admin/",)


def is_exempt_path(path: str) -> bool:
    normalized = path.rstrip("/") or "/"
    return normalized in _EXEMPT_EXACT or path.startswith(_EXEMPT_PREFIXES)


class MaintenanceMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        status_provider: Callable[[], Awaitable[MaintenanceStatus]] = get_cached_status,
        retry_after_seconds: int = DEFAULT_RETRY_AFTER_SECONDS,
    ) -> None:
        self.app = app
        self.status_provider = status_provider
        self.retry_after_seconds = retry_after_seconds

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") == "OPTIONS"
            or is_exempt_path(scope.get("path", ""))
        ):
            await self.app(scope, receive, send)
            return

        status = await self.status_provider()
        if not status.enabled:
            await self.app(scope, receive, send)
            return

        response = JSONResponse(
            status_code=503,
            content={
                "detail": {
                    "error": "MAINTENANCE",
                    "message": status.message or DEFAULT_MESSAGE,
                }
            },
            headers={"Retry-After": str(self.retry_after_seconds)},
        )
        await response(scope, receive, send)
