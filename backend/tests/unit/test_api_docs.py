from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app, create_app


def test_docs_and_schema_are_not_served_by_default() -> None:
    """The frontend's /api rewrite makes every backend path public, including the schema."""
    assert app.openapi_url is None
    assert app.docs_url is None
    assert app.redoc_url is None
    client = TestClient(create_app(enable_docs=False))
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(path).status_code == 404


def test_docs_can_be_enabled_for_development() -> None:
    client = TestClient(create_app(enable_docs=True))

    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200
