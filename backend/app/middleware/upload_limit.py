"""Reject oversized resume uploads before the body is buffered."""

from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.services.users.resume import MAX_RESUME_FILE_BYTES

# (method, path) pairs that accept resume file uploads.
UPLOAD_ROUTES = frozenset({("POST", "/users/me/resume"), ("POST", "/match")})
# Multipart framing (boundaries, headers) adds a little on top of the file bytes.
_MULTIPART_OVERHEAD_BYTES = 64 * 1024
MAX_UPLOAD_BODY_BYTES = MAX_RESUME_FILE_BYTES + _MULTIPART_OVERHEAD_BYTES
_TOO_LARGE_DETAIL = "File too large (max 10MB)"


class _BodyTooLarge(Exception):
    pass


class UploadSizeLimitMiddleware:
    """Return 413 for upload routes whose body exceeds the resume size limit.

    Checks Content-Length up front and counts streamed bytes for bodies sent
    without one (chunked), so the limit holds before any buffering/parsing.
    """

    def __init__(self, app: ASGIApp, max_body_bytes: int = MAX_UPLOAD_BODY_BYTES) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (scope["method"], scope["path"]) not in UPLOAD_ROUTES:
            await self.app(scope, receive, send)
            return

        for name, value in scope["headers"]:
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = 0
                if declared > self.max_body_bytes:
                    await self._reject(scope, receive, send)
                    return
                break

        received = 0
        response_started = False
        too_large = False
        swallow = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    nonlocal too_large
                    too_large = True
                    raise _BodyTooLarge
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal response_started, swallow
            if swallow:
                return
            if message["type"] == "http.response.start":
                if too_large:
                    # FastAPI turns the aborted body read into a 400; report 413.
                    swallow = True
                    await self._reject(scope, receive, send)
                    return
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _BodyTooLarge:
            if swallow:
                return
            if response_started:
                raise
            await self._reject(scope, receive, send)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse({"detail": _TOO_LARGE_DETAIL}, status_code=413)
        await response(scope, receive, send)
