from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin import maintenance as admin_maintenance
from app.api.admin import router
from app.models import Admin
from app.schemas.maintenance import MaintenanceStatus, MaintenanceUpdateRequest


def test_admin_maintenance_routes_are_registered() -> None:
    app = FastAPI()
    app.include_router(router)
    methods = {m.upper() for m in app.openapi()["paths"]["/admin/maintenance"]}
    assert {"GET", "PUT"} <= methods


def test_admin_maintenance_requires_authentication() -> None:
    from app.main import app

    client = TestClient(app)
    assert client.put("/admin/maintenance", json={"enabled": True}).status_code == 401
    assert client.get("/admin/maintenance").status_code == 401


@pytest.mark.asyncio
async def test_update_sets_flag_audits_commits_and_invalidates(monkeypatch) -> None:
    calls: list[str] = []
    actor = uuid4()
    set_mock = AsyncMock(side_effect=lambda *a, **k: calls.append("set"))
    audit_mock = AsyncMock(side_effect=lambda *a, **k: calls.append("audit"))
    commit_mock = AsyncMock(side_effect=lambda *a, **k: calls.append("commit"))
    monkeypatch.setattr(admin_maintenance, "set_maintenance", set_mock)
    monkeypatch.setattr(admin_maintenance, "_add_admin_audit_log", audit_mock)
    monkeypatch.setattr(admin_maintenance, "commit_or_500", commit_mock)
    monkeypatch.setattr(
        admin_maintenance, "invalidate_cache", lambda: calls.append("invalidate")
    )
    monkeypatch.setattr(
        admin_maintenance,
        "load_status",
        AsyncMock(
            side_effect=[
                MaintenanceStatus(enabled=False),
                MaintenanceStatus(enabled=True, message="Migrating"),
            ]
        ),
    )

    endpoint = inspect.unwrap(admin_maintenance.update_admin_maintenance)
    result = await endpoint(
        request=cast(Request, object()),
        data=MaintenanceUpdateRequest(enabled=True, message="  Migrating  "),
        admin=cast(Admin, SimpleNamespace(user_id=actor)),
        db=cast(AsyncSession, object()),
    )

    assert result.enabled is True
    assert calls == ["set", "audit", "commit", "invalidate"]
    assert set_mock.await_args.kwargs == {
        "enabled": True,
        "message": "Migrating",
        "actor_user_id": actor,
    }
    audit = audit_mock.await_args.kwargs
    assert audit["action"] == "maintenance.enable"
    assert audit["target_type"] == "site"
    assert audit["actor_user_id"] == actor


@pytest.mark.asyncio
async def test_disable_is_audited_as_disable(monkeypatch) -> None:
    audit_mock = AsyncMock()
    monkeypatch.setattr(admin_maintenance, "set_maintenance", AsyncMock())
    monkeypatch.setattr(admin_maintenance, "_add_admin_audit_log", audit_mock)
    monkeypatch.setattr(admin_maintenance, "commit_or_500", AsyncMock())
    monkeypatch.setattr(admin_maintenance, "invalidate_cache", lambda: None)
    monkeypatch.setattr(
        admin_maintenance, "load_status", AsyncMock(return_value=MaintenanceStatus(enabled=False))
    )

    endpoint = inspect.unwrap(admin_maintenance.update_admin_maintenance)
    await endpoint(
        request=cast(Request, object()),
        data=MaintenanceUpdateRequest(enabled=False),
        admin=cast(Admin, SimpleNamespace(user_id=uuid4())),
        db=cast(AsyncSession, object()),
    )
    assert audit_mock.await_args.kwargs["action"] == "maintenance.disable"


@pytest.mark.asyncio
async def test_message_change_while_enabled_is_audited_as_update(monkeypatch) -> None:
    audit_mock = AsyncMock()
    monkeypatch.setattr(admin_maintenance, "set_maintenance", AsyncMock())
    monkeypatch.setattr(admin_maintenance, "_add_admin_audit_log", audit_mock)
    monkeypatch.setattr(admin_maintenance, "commit_or_500", AsyncMock())
    monkeypatch.setattr(admin_maintenance, "invalidate_cache", lambda: None)
    monkeypatch.setattr(
        admin_maintenance, "load_status", AsyncMock(return_value=MaintenanceStatus(enabled=True))
    )

    endpoint = inspect.unwrap(admin_maintenance.update_admin_maintenance)
    await endpoint(
        request=cast(Request, object()),
        data=MaintenanceUpdateRequest(enabled=True, message="New ETA"),
        admin=cast(Admin, SimpleNamespace(user_id=uuid4())),
        db=cast(AsyncSession, object()),
    )
    assert audit_mock.await_args.kwargs["action"] == "maintenance.update_message"


def test_length_limit_applies_after_trimming() -> None:
    padded = "  " + "x" * 500 + "  "
    assert MaintenanceUpdateRequest(enabled=True, message=padded).message == "x" * 500


def test_update_request_rejects_overlong_message() -> None:
    with pytest.raises(ValueError):
        MaintenanceUpdateRequest(enabled=True, message="x" * 501)


def test_update_request_blank_message_becomes_none() -> None:
    assert MaintenanceUpdateRequest(enabled=True, message="   ").message is None
