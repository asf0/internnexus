"""`/ready` gates production deploys (deploy/compose.prod.yml), so a broken
database has to turn into a 503 there."""

import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import main


def _engine(error: Exception | None = None):
    @asynccontextmanager
    async def connect():
        if error:
            raise error
        yield SimpleNamespace(execute=AsyncMock())

    return SimpleNamespace(connect=connect)


@pytest.fixture(autouse=True)
def without_redis(monkeypatch):
    monkeypatch.setattr(main, "get_settings", lambda: SimpleNamespace(redis_url=""))


def test_ready_when_the_database_answers(monkeypatch):
    monkeypatch.setattr(main, "async_engine", _engine())
    response = TestClient(main.app).get("/ready")
    assert response.status_code == 200
    assert response.json()["checks"]["database"] == "ok"


def test_not_ready_and_logged_when_the_database_is_down(monkeypatch, caplog):
    monkeypatch.setattr(main, "async_engine", _engine(OSError("password authentication failed for app_role")))
    with caplog.at_level(logging.ERROR, logger="app.main"):
        response = TestClient(main.app).get("/ready")
    assert response.status_code == 503
    assert "app_role" not in response.text
    assert "Readiness check failed" in caplog.text
