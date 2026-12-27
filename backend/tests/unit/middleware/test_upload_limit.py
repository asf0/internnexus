from __future__ import annotations

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.testclient import TestClient

from app.middleware.upload_limit import UploadSizeLimitMiddleware

LIMIT = 1000


def _client() -> TestClient:
    app = FastAPI()

    @app.post("/match")
    async def upload(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.post("/users/me/resume")
    async def upload_file(file: UploadFile = File(...)) -> dict[str, int]:
        return {"size": len(await file.read())}

    @app.post("/other")
    async def other(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    app.add_middleware(UploadSizeLimitMiddleware, max_body_bytes=LIMIT)
    return TestClient(app)


def test_declared_content_length_over_limit_is_413() -> None:
    response = _client().post("/match", content=b"x" * (LIMIT + 1))
    assert response.status_code == 413


def test_body_within_limit_passes() -> None:
    response = _client().post("/match", content=b"x" * LIMIT)
    assert response.status_code == 200
    assert response.json() == {"size": LIMIT}


def test_chunked_body_without_content_length_is_capped() -> None:
    def chunks():
        for _ in range(5):
            yield b"x" * 400

    response = _client().post("/match", content=chunks())
    assert response.status_code == 413


def test_other_routes_are_not_limited() -> None:
    response = _client().post("/other", content=b"x" * (LIMIT * 5))
    assert response.status_code == 200


def test_chunked_file_upload_gets_413_not_400() -> None:
    def chunks():
        yield b"--b\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.txt\"\r\n\r\n"
        for _ in range(5):
            yield b"x" * 400
        yield b"\r\n--b--\r\n"

    response = _client().post(
        "/users/me/resume",
        content=chunks(),
        headers={"content-type": "multipart/form-data; boundary=b"},
    )
    assert response.status_code == 413


async def test_reraised_body_too_large_after_swallowed_error_sends_413_once() -> None:
    """If an inner error middleware sends a response and re-raises _BodyTooLarge, emit 413 only once."""
    from app.middleware.upload_limit import _BodyTooLarge

    async def inner_app(scope, receive, send):  # noqa: ANN001
        try:
            await receive()
        except _BodyTooLarge:
            await send({"type": "http.response.start", "status": 500, "headers": []})
            await send({"type": "http.response.body", "body": b"boom"})
            raise

    sent: list[dict[str, object]] = []

    async def receive():
        return {"type": "http.request", "body": b"x" * (LIMIT + 1), "more_body": False}

    async def send(message):  # noqa: ANN001
        sent.append(message)

    middleware = UploadSizeLimitMiddleware(inner_app, max_body_bytes=LIMIT)
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/match",
        "headers": [],
    }
    await middleware(scope, receive, send)

    starts = [m for m in sent if m["type"] == "http.response.start"]
    assert len(starts) == 1
    assert starts[0]["status"] == 413
