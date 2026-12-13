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
