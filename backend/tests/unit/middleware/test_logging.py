from __future__ import annotations

import json
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.infra import rate_limiter
from app.middleware.logging import RequestLoggingMiddleware


def _client() -> TestClient:
    app = FastAPI()

    @app.get("/jobs")
    async def jobs() -> dict[str, bool]:
        return {"ok": True}

    app.add_middleware(RequestLoggingMiddleware)
    return TestClient(app, client=("198.51.100.4", 5000))


def _entries(caplog: pytest.LogCaptureFixture) -> list[dict]:
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == "internnexus.access"]


def test_access_log_keeps_no_raw_address_and_ignores_spoofed_header(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The direct peer is not a trusted proxy, so its X-Forwarded-For is noise.
    monkeypatch.setattr(rate_limiter, "_should_trust_proxy_headers", lambda _request: False)
    caplog.set_level(logging.INFO, logger="internnexus.access")
    client = _client()

    client.get("/jobs", headers={"X-Forwarded-For": "203.0.113.50"})
    client.get("/jobs", headers={"X-Forwarded-For": "203.0.113.99"})
    client.get("/jobs")

    entries = _entries(caplog)
    assert len(entries) == 3
    raw = json.dumps(entries)
    for address in ("203.0.113.50", "203.0.113.99", "198.51.100.4"):
        assert address not in raw
    assert "client_ip" not in entries[0]
    # One client, one pseudonym, whatever header it sends.
    assert len({entry["client"] for entry in entries}) == 1
    assert len(entries[0]["client"]) == 16


def test_access_log_pseudonym_differs_from_click_analytics(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.jobs import _hash_client_ip
    from app.infra.ip_pseudonym import pseudonymize_ip

    monkeypatch.setattr(rate_limiter, "_should_trust_proxy_headers", lambda _request: False)
    caplog.set_level(logging.INFO, logger="internnexus.access")

    _client().get("/jobs")
    (entry,) = _entries(caplog)

    assert entry["client"] == pseudonymize_ip("198.51.100.4", purpose="access-log:v1")
    assert entry["client"] != _hash_client_ip("198.51.100.4")
