from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware.maintenance import DEFAULT_MESSAGE, MaintenanceMiddleware, is_exempt_path
from app.schemas.maintenance import MaintenanceStatus


def _client(status: MaintenanceStatus) -> TestClient:
    app = FastAPI()

    async def provider() -> MaintenanceStatus:
        return status

    for path in ("/jobs", "/health", "/maintenance", "/admin/jobs", "/auth/login", "/auth/register"):

        async def handler() -> dict[str, str]:
            return {"ok": "yes"}

        app.add_api_route(path, handler, methods=["GET", "POST"])

    app.add_middleware(MaintenanceMiddleware, status_provider=provider, retry_after_seconds=120)
    return TestClient(app)


def test_off_lets_every_request_through() -> None:
    client = _client(MaintenanceStatus(enabled=False))
    assert client.get("/jobs").status_code == 200


def test_on_blocks_public_api_with_503_and_retry_after() -> None:
    client = _client(MaintenanceStatus(enabled=True, message="Back at noon"))
    response = client.get("/jobs")
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "120"
    assert response.json() == {"detail": {"error": "MAINTENANCE", "message": "Back at noon"}}


def test_on_without_message_uses_default() -> None:
    response = _client(MaintenanceStatus(enabled=True)).post("/auth/register")
    assert response.status_code == 503
    assert response.json()["detail"]["message"] == DEFAULT_MESSAGE


@pytest.mark.parametrize("path", ["/health", "/maintenance", "/admin/jobs", "/auth/login"])
def test_on_keeps_exempt_paths_reachable(path: str) -> None:
    assert _client(MaintenanceStatus(enabled=True)).get(path).status_code == 200


def test_on_lets_cors_preflight_through() -> None:
    response = _client(MaintenanceStatus(enabled=True)).options("/jobs")
    assert response.status_code != 503


@pytest.mark.parametrize(
    ("path", "exempt"),
    [
        ("/admin", True),
        ("/admin/", True),
        ("/admin/maintenance", True),
        ("/administrator", False),
        ("/auth/oauth/callback", True),
        ("/auth/register", False),
        ("/maintenance/", True),
        ("/jobs", False),
    ],
)
def test_is_exempt_path(path: str, exempt: bool) -> None:
    assert is_exempt_path(path) is exempt
