"""Integration tests for the admin-panel overhaul endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Admin,
    AdminAuditLog,
    AdminRole,
    Job,
    JobBoardSnapshot,
    JobSource,
    JobType,
    MCPApiKey,
    MCPInvocation,
    PipelineCommand,
    PipelineCommandStatus,
    User,
    WorkMode,
)
from app.services.jobs import catalog_counts
from tests.auth_helpers import oauth_sign_in

pytestmark = pytest.mark.integration

NOW = datetime.now(timezone.utc)


async def _register(client, db: AsyncSession, *, admin: bool) -> tuple[dict, UUID, str]:
    email = f"panel_{uuid4().hex[:8]}@example.com"
    response = await oauth_sign_in(client, email, name="Panel User")
    assert response.status_code == 200, response.text
    user_id = UUID(response.json()["user"]["id"])
    if admin:
        db.add(Admin(id=uuid4(), user_id=user_id, role=AdminRole.admin))
        await db.commit()
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, user_id, email


@pytest.fixture
async def admin(client, db_session):
    return await _register(client, db_session, admin=True)


def _job(**overrides) -> Job:
    tag = uuid4().hex
    values = dict(
        fingerprint=tag,
        source=JobSource.greenhouse,
        title=f"Title {tag[:6]}",
        company=f"Co {tag[:6]}",
        location="Remote",
        apply_url="https://example.com/apply",
        description_text="desc",
        is_active=True,
    )
    values.update(overrides)
    return Job(**values)


NEW_ENDPOINTS = [
    ("GET", "/admin/overview"),
    ("GET", "/admin/overview/daily"),
    ("GET", "/admin/boards/stats"),
    ("GET", "/admin/boards"),
    ("GET", "/admin/pipeline-commands"),
    ("GET", "/admin/audit-logs"),
    ("GET", "/admin/audit-logs/facets"),
    ("GET", "/admin/mcp-keys"),
    ("POST", f"/admin/mcp-keys/{uuid4()}/revoke"),
]


class TestAuth:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("method", "path"), NEW_ENDPOINTS)
    async def test_anonymous_rejected(self, client, method, path):
        response = await client.request(method, path)
        assert response.status_code in (401, 403)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("method", "path"), NEW_ENDPOINTS)
    async def test_non_admin_forbidden(self, client, db_session, method, path):
        headers, _, _ = await _register(client, db_session, admin=False)
        response = await client.request(method, path, headers=headers)
        assert response.status_code == 403


class TestOverview:
    @pytest.mark.asyncio
    async def test_shape_and_counts(self, client, db_session, admin):
        headers, user_id, _ = admin
        before = (await client.get("/admin/overview", headers=headers)).json()

        db_session.add(_job(posted_at=NOW, last_seen=NOW))
        db_session.add(_job(is_active=False))
        for days in (10, 20):
            db_session.add(
                JobBoardSnapshot(
                    source=JobSource.lever,
                    company_slug=f"ov-{uuid4().hex[:8]}",
                    board_hash="h",
                    last_verified_at=NOW - timedelta(days=days),
                )
            )
        db_session.add(
            MCPInvocation(user_id=user_id, tool_name="t", success=True, duration_ms=1, invoked_at=NOW)
        )
        db_session.add(
            MCPInvocation(user_id=user_id, tool_name="t", success=False, duration_ms=1, invoked_at=NOW)
        )
        db_session.add(PipelineCommand(status=PipelineCommandStatus.pending, requested_by=user_id))
        await db_session.commit()
        # Jobs written past the admin routes and the pipeline would show only hours later.
        catalog_counts.reset()

        response = await client.get("/admin/overview", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {
            "generated_at", "maintenance_enabled", "pipeline", "jobs", "boards", "users", "clicks", "mcp",
        }
        assert body["jobs"]["total"] == before["jobs"]["total"] + 2
        assert body["jobs"]["active"] == before["jobs"]["active"] + 1
        assert body["jobs"]["newest_seen_at"] is not None
        assert body["boards"]["total"] == before["boards"]["total"] + 2
        assert body["boards"]["unverified_14d"] == before["boards"]["unverified_14d"] + 1
        # The 10-day-old board is not overdue: the pipeline refreshes some only every 10 days.
        assert body["boards"]["unverified_11d"] == before["boards"]["unverified_11d"] + 1
        assert body["users"]["new_7d"] >= 1
        assert body["mcp"]["calls_7d"] == before["mcp"]["calls_7d"] + 2
        assert body["mcp"]["success_rate_7d"] is not None
        assert body["pipeline"]["pending_commands"] == before["pipeline"]["pending_commands"] + 1


class TestOverviewDaily:
    @pytest.mark.asyncio
    async def test_default_is_30_zero_filled_ascending_ending_today(self, client, admin):
        response = await client.get("/admin/overview/daily", headers=admin[0])
        assert response.status_code == 200
        points = response.json()
        assert len(points) == 30
        dates = [p["date"] for p in points]
        assert dates == sorted(dates)
        assert dates[-1] == datetime.now(timezone.utc).date().isoformat()
        assert set(points[0]) == {"date", "clicks", "signups", "mcp_calls"}

    @pytest.mark.asyncio
    async def test_counts_today(self, client, db_session, admin):
        headers, user_id, _ = admin
        before = (await client.get("/admin/overview/daily?days=3", headers=headers)).json()
        db_session.add(
            MCPInvocation(user_id=user_id, tool_name="t", success=True, duration_ms=1, invoked_at=datetime.now(timezone.utc))
        )
        await db_session.commit()
        after = (await client.get("/admin/overview/daily?days=3", headers=headers)).json()
        assert len(after) == 3
        assert after[-1]["mcp_calls"] == before[-1]["mcp_calls"] + 1
        assert after[-1]["signups"] >= 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("days", [0, 91, "x"])
    async def test_invalid_days(self, client, admin, days):
        response = await client.get(f"/admin/overview/daily?days={days}", headers=admin[0])
        assert response.status_code == 422


class TestBoards:
    @pytest.mark.asyncio
    async def test_stats_includes_manual_source_without_boards(self, client, db_session, admin):
        db_session.add(_job(source=JobSource.manual))
        before = (await client.get("/admin/boards/stats", headers=admin[0])).json()
        overdue_before = {s["source"]: s["unverified_11d"] for s in before["sources"]}.get("ashby", 0)
        for days in (10, 12):  # only the second is past the longest refresh cadence
            db_session.add(
                JobBoardSnapshot(
                    source=JobSource.ashby, company_slug=f"st-{uuid4().hex[:8]}", board_hash="h",
                    job_count=7, last_verified_at=NOW - timedelta(days=days),
                )
            )
        await db_session.commit()
        response = await client.get("/admin/boards/stats", headers=admin[0])
        assert response.status_code == 200, response.text
        body = response.json()
        by_source = {s["source"]: s for s in body["sources"]}
        assert by_source["manual"]["active_jobs"] >= 1
        assert by_source["ashby"]["boards"] >= 1
        assert by_source["ashby"]["jobs_listed"] >= 7
        assert by_source["ashby"]["unverified_11d"] == overdue_before + 1
        assert by_source["ashby"]["last_verified_at"] is not None
        assert body["total_boards"] == sum(s["boards"] for s in body["sources"])
        actives = [s["active_jobs"] for s in body["sources"]]
        assert actives == sorted(actives, reverse=True)

    @pytest.mark.asyncio
    async def test_list_filters_sorts_and_days(self, client, db_session, admin):
        tag = uuid4().hex[:8]
        for slug, days, count in (("a", 10, 3), ("b", 1, 9), ("c", 5, 1)):
            db_session.add(
                JobBoardSnapshot(
                    source=JobSource.recruitee, company_slug=f"{tag}-{slug}", board_hash="h",
                    job_count=count, last_verified_at=NOW - timedelta(days=days),
                )
            )
        await db_session.commit()
        headers = admin[0]

        response = await client.get(f"/admin/boards?search={tag}&source=recruitee", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 3
        assert [i["company_slug"] for i in body["items"]] == [f"{tag}-a", f"{tag}-c", f"{tag}-b"]
        item = body["items"][0]
        assert set(item) == {"source", "company_slug", "job_count", "last_verified_at", "changed_at", "days_since_verified"}
        assert 9.9 < item["days_since_verified"] < 10.1

        by_count = (await client.get(
            f"/admin/boards?search={tag}&sort_by=job_count&sort_order=desc", headers=headers
        )).json()
        assert [i["job_count"] for i in by_count["items"]] == [9, 3, 1]

        stale = (await client.get(
            f"/admin/boards?search={tag}&min_days_unverified=4", headers=headers
        )).json()
        assert stale["total"] == 2

        paged = (await client.get(f"/admin/boards?search={tag}&page_size=2&page=2", headers=headers)).json()
        assert len(paged["items"]) == 1 and paged["total_pages"] == 2

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "query",
        ["source=nope", "sort_by=manifest", "sort_order=sideways", "min_days_unverified=-1", "min_days_unverified=3651", "page_size=101"],
    )
    async def test_list_invalid_params(self, client, admin, query):
        response = await client.get(f"/admin/boards?{query}", headers=admin[0])
        assert response.status_code in (400, 422)
        if "source" in query or "sort_by" in query:
            assert response.status_code == 400


class TestPipelineCommands:
    @pytest.mark.asyncio
    async def test_list_with_requester_email_and_status_filter(self, client, db_session, admin):
        headers, user_id, email = admin
        db_session.add(PipelineCommand(status=PipelineCommandStatus.failed, requested_by=user_id, step="embed"))
        db_session.add(PipelineCommand(status=PipelineCommandStatus.pending, requested_by=None))
        await db_session.commit()

        response = await client.get("/admin/pipeline-commands?status=failed&page_size=100", headers=headers)
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        mine = [i for i in items if i["requested_by"] == str(user_id)]
        assert mine and mine[0]["requested_by_email"] == email
        assert mine[0]["status"] == "failed"
        assert all(i["status"] == "failed" for i in items)

        pending = (await client.get("/admin/pipeline-commands?status=pending&page_size=100", headers=headers)).json()
        assert any(i["requested_by_email"] is None and i["requested_by"] is None for i in pending["items"])
        created = [i["created_at"] for i in pending["items"]]
        assert created == sorted(created, reverse=True)

    @pytest.mark.asyncio
    async def test_invalid_status_is_400(self, client, admin):
        response = await client.get("/admin/pipeline-commands?status=bogus", headers=admin[0])
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_trigger_rejects_retired_discover_step(self, client, admin):
        for step in ("discover", "delete_inactive"):
            response = await client.post("/admin/pipeline-runs/trigger", json={"step": step}, headers=admin[0])
            assert response.status_code == 400
        ok = await client.post("/admin/pipeline-runs/trigger", json={"step": "ingest"}, headers=admin[0])
        assert ok.status_code == 202, ok.text
        assert ok.json()["status"] == "pending"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "body",
        [
            {"step": "classify", "process_all": True},
            {"step": "ingest", "process_all": True},
            {"step": None, "test_mode": True},
            {"step": "embed", "test_mode": True},
        ],
    )
    async def test_trigger_rejects_cleanup_only_options_elsewhere(self, client, admin, body):
        response = await client.post("/admin/pipeline-runs/trigger", json=body, headers=admin[0])
        assert response.status_code == 400, response.text

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "body",
        [
            {"step": None, "process_all": True},
            {"step": "cleanup", "process_all": True},
            {"step": "cleanup", "test_mode": True},
        ],
    )
    async def test_trigger_accepts_cleanup_options_where_they_apply(self, client, admin, body):
        response = await client.post("/admin/pipeline-runs/trigger", json=body, headers=admin[0])
        assert response.status_code == 202, response.text


class TestAuditLogs:
    @pytest.mark.asyncio
    async def test_filters_and_facets(self, client, db_session, admin):
        headers, user_id, email = admin
        tag = uuid4().hex[:8]
        target = uuid4()
        db_session.add(
            AdminAuditLog(
                actor_user_id=user_id, actor_email=email, action=f"x.{tag}",
                target_type=f"t_{tag}", target_id=target, metadata_={"k": "v"},
                created_at=datetime(2020, 1, 15, 23, 59, tzinfo=timezone.utc),
            )
        )
        db_session.add(AdminAuditLog(action=f"y.{tag}", target_type=f"t_{tag}", metadata_={}))
        await db_session.commit()

        by_action = (await client.get(f"/admin/audit-logs?action=x.{tag}", headers=headers)).json()
        assert by_action["total"] == 1
        item = by_action["items"][0]
        assert item["metadata"] == {"k": "v"}
        assert item["target_id"] == str(target)
        assert item["actor_email"] == email
        assert set(item) == {
            "id", "actor_user_id", "actor_email", "action", "target_type", "target_id", "metadata", "created_at",
        }

        by_type = (await client.get(f"/admin/audit-logs?target_type=t_{tag}", headers=headers)).json()
        assert by_type["total"] == 2
        assert by_type["items"][0]["action"] == f"y.{tag}"  # newest first

        assert (await client.get(f"/admin/audit-logs?target_id={target}", headers=headers)).json()["total"] == 1
        assert (await client.get(f"/admin/audit-logs?actor={email[:12]}&action=x.{tag}", headers=headers)).json()["total"] == 1
        inclusive = await client.get(
            f"/admin/audit-logs?date_from=2020-01-15&date_to=2020-01-15&target_type=t_{tag}", headers=headers
        )
        assert inclusive.json()["total"] == 1
        outside = await client.get(
            f"/admin/audit-logs?date_from=2020-01-16&target_type=t_{tag}", headers=headers
        )
        assert outside.json()["total"] == 1  # only the "now" row

        facets = (await client.get("/admin/audit-logs/facets", headers=headers)).json()
        assert f"x.{tag}" in facets["actions"] and f"t_{tag}" in facets["target_types"]
        assert facets["actions"] == sorted(facets["actions"])
        assert facets["target_types"] == sorted(set(facets["target_types"]))

    @pytest.mark.asyncio
    @pytest.mark.parametrize("query", ["target_id=nope", "date_from=2020-13-01", "page_size=0"])
    async def test_invalid_params(self, client, admin, query):
        response = await client.get(f"/admin/audit-logs?{query}", headers=admin[0])
        assert response.status_code == 422


async def _make_key(db: AsyncSession, user_id: UUID, **overrides) -> SimpleNamespace:
    """Create a key and return a plain snapshot (ORM attributes expire on commit)."""
    values = dict(
        user_id=user_id, name=f"key-{uuid4().hex[:6]}", key_hash=uuid4().hex + uuid4().hex,
        key_prefix=f"inx_mcp_{uuid4().hex[:8]}", expires_at=NOW + timedelta(days=30),
    )
    values.update(overrides)
    key = MCPApiKey(**values)
    db.add(key)
    await db.flush()
    snapshot = SimpleNamespace(id=key.id, name=key.name, key_prefix=key.key_prefix)
    await db.commit()
    return snapshot


class TestMcpKeys:
    @pytest.mark.asyncio
    async def test_list_status_search_and_usage(self, client, db_session, admin):
        headers, user_id, email = admin
        active = await _make_key(db_session, user_id, last_used_at=NOW)
        revoked = await _make_key(db_session, user_id, revoked_at=NOW)
        expired = await _make_key(db_session, user_id, expires_at=NOW - timedelta(days=1))
        db_session.add(MCPInvocation(user_id=user_id, mcp_api_key_id=active.id, tool_name="t", success=True, duration_ms=1, invoked_at=NOW))
        db_session.add(MCPInvocation(user_id=user_id, mcp_api_key_id=active.id, tool_name="t", success=False, duration_ms=1, invoked_at=NOW))
        db_session.add(MCPInvocation(user_id=user_id, mcp_api_key_id=active.id, tool_name="t", success=False, duration_ms=1, invoked_at=NOW - timedelta(days=40)))
        await db_session.commit()

        body = (await client.get(f"/admin/mcp-keys?search={email}", headers=headers)).json()
        assert body["total"] == 3
        by_id = {i["id"]: i for i in body["items"]}
        assert by_id[str(active.id)]["status"] == "active"
        assert by_id[str(revoked.id)]["status"] == "revoked"
        assert by_id[str(expired.id)]["status"] == "expired"
        assert by_id[str(active.id)]["calls_30d"] == 2
        assert by_id[str(active.id)]["failed_30d"] == 1
        assert by_id[str(active.id)]["user_email"] == email
        assert body["items"][0]["id"] == str(active.id)  # last_used_at desc nulls last
        assert all("key_hash" not in i for i in body["items"])

        for status, expected in (("active", active), ("revoked", revoked), ("expired", expired)):
            filtered = (await client.get(f"/admin/mcp-keys?status={status}&search={email}", headers=headers)).json()
            assert [i["id"] for i in filtered["items"]] == [str(expected.id)]

        by_name = (await client.get(f"/admin/mcp-keys?search={active.name}", headers=headers)).json()
        assert by_name["total"] == 1
        by_prefix = (await client.get(f"/admin/mcp-keys?search={active.key_prefix}", headers=headers)).json()
        assert by_prefix["total"] == 1

    @pytest.mark.asyncio
    async def test_invalid_status_is_400(self, client, admin):
        response = await client.get("/admin/mcp-keys?status=bogus", headers=admin[0])
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_revoke_then_already_revoked_and_audited(self, client, db_session, admin):
        headers, user_id, _ = admin
        key = await _make_key(db_session, user_id)

        response = await client.post(f"/admin/mcp-keys/{key.id}/revoke", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "revoked" and body["revoked_at"] is not None
        assert "key_hash" not in body

        again = await client.post(f"/admin/mcp-keys/{key.id}/revoke", headers=headers)
        assert again.status_code == 400
        assert again.json()["detail"] == "Key already revoked"

        log = (
            await db_session.scalars(
                select(AdminAuditLog).where(AdminAuditLog.action == "mcp_key.revoke", AdminAuditLog.target_id == key.id)
            )
        ).one()
        assert log.target_type == "mcp_key"
        assert log.metadata_ == {"user_id": str(user_id), "key_prefix": key.key_prefix}

    @pytest.mark.asyncio
    async def test_revoke_unknown_key_is_404(self, client, admin):
        response = await client.post(f"/admin/mcp-keys/{uuid4()}/revoke", headers=admin[0])
        assert response.status_code == 404


class TestMcpEventsAdditiveFields:
    @pytest.mark.asyncio
    async def test_events_include_user_and_key(self, client, db_session, admin):
        headers, user_id, email = admin
        key = await _make_key(db_session, user_id)
        db_session.add(MCPInvocation(user_id=user_id, mcp_api_key_id=key.id, tool_name="join_t", success=True, duration_ms=1))
        db_session.add(MCPInvocation(tool_name="join_t", success=True, duration_ms=1))
        await db_session.commit()

        items = (await client.get("/admin/mcp-usage/events?tool=join_t&page_size=100", headers=headers)).json()["items"]
        with_key = [i for i in items if i["mcp_key_id"] == str(key.id)]
        assert with_key[0]["user_email"] == email
        assert with_key[0]["mcp_key_name"] == key.name
        assert with_key[0]["mcp_key_prefix"] == key.key_prefix
        anonymous = [i for i in items if i["user_id"] is None]
        assert anonymous[0]["user_email"] is None and anonymous[0]["mcp_key_name"] is None


class TestMcpDailyIsDense:
    @pytest.mark.asyncio
    async def test_days_without_calls_are_zero_filled(self, client, db_session, admin):
        headers = admin[0]
        now = datetime.now(timezone.utc)  # not module now: the run may cross midnight
        # One call five days ago; the days either side must still appear.
        db_session.add(
            MCPInvocation(
                tool_name="dense_t", success=True, duration_ms=1, invoked_at=now - timedelta(days=5)
            )
        )
        await db_session.commit()

        response = await client.get("/admin/mcp-usage/daily?days=10", headers=headers)
        assert response.status_code == 200
        series = response.json()
        assert len(series) == 10
        dates = [day["date"] for day in series]
        assert dates == sorted(dates)
        assert dates[-1] == now.date().isoformat()
        assert dates[0] == (now - timedelta(days=9)).date().isoformat()
        five_ago = next(d for d in series if d["date"] == (now - timedelta(days=5)).date().isoformat())
        assert five_ago["total_calls"] >= 1
        assert all(d["failed_calls"] == d["total_calls"] - d["successful_calls"] for d in series)


class TestJobsSortAndFilter:
    @pytest.mark.asyncio
    async def test_sort_and_filters(self, client, db_session, admin):
        headers = admin[0]
        tag = uuid4().hex[:8]
        db_session.add(_job(title=f"{tag} B", company=f"{tag}-co", source=JobSource.lever, job_type=JobType.internship, work_mode=WorkMode.remote, posted_at=NOW - timedelta(days=2)))
        db_session.add(_job(title=f"{tag} A", company=f"{tag}-co", source=JobSource.greenhouse, job_type=JobType.full_time, posted_at=NOW))
        db_session.add(_job(title=f"{tag} C", company=f"{tag}-co", source=JobSource.greenhouse, posted_at=None))
        await db_session.commit()

        def titles(body):
            return [i["title"][-1] for i in body["items"]]

        base = f"/admin/jobs?search={tag}"
        assert titles((await client.get(base, headers=headers)).json()) == ["A", "B", "C"]  # nulls last, desc
        assert titles((await client.get(base + "&sort_by=posted_at&sort_order=asc", headers=headers)).json()) == ["B", "A", "C"]
        assert titles((await client.get(base + "&sort_by=title&sort_order=asc", headers=headers)).json()) == ["A", "B", "C"]
        assert titles((await client.get(base + "&sort_by=title&sort_order=desc", headers=headers)).json()) == ["C", "B", "A"]
        assert (await client.get(base + "&sort_by=click_count", headers=headers)).status_code == 200
        assert (await client.get(base + "&sort_by=last_seen&sort_order=asc", headers=headers)).status_code == 200
        assert (await client.get(base + "&sort_by=company", headers=headers)).status_code == 200

        assert titles((await client.get(base + "&source=lever", headers=headers)).json()) == ["B"]
        assert titles((await client.get(base + "&job_type=full_time", headers=headers)).json()) == ["A"]
        assert titles((await client.get(base + "&work_mode=remote", headers=headers)).json()) == ["B"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "query", ["sort_by=bogus", "sort_order=up", "source=nope", "job_type=nope", "work_mode=nope"]
    )
    async def test_invalid_params_are_400(self, client, admin, query):
        response = await client.get(f"/admin/jobs?{query}", headers=admin[0])
        assert response.status_code == 400


class TestUsersSort:
    @pytest.mark.asyncio
    async def test_sort_by_email_both_directions(self, client, db_session, admin):
        headers = admin[0]
        tag = uuid4().hex[:8]
        for prefix in ("b", "a", "c"):
            db_session.add(User(email=f"{prefix}-{tag}@example.com", name=f"N{prefix}"))
        await db_session.commit()

        asc = (await client.get(f"/admin/users?search={tag}&sort_by=email&sort_order=asc", headers=headers)).json()
        assert [u["email"][0] for u in asc["items"]] == ["a", "b", "c"]
        desc = (await client.get(f"/admin/users?search={tag}&sort_by=name&sort_order=desc", headers=headers)).json()
        assert [u["name"] for u in desc["items"]] == ["Nc", "Nb", "Na"]
        default = await client.get(f"/admin/users?search={tag}", headers=headers)
        assert default.status_code == 200 and default.json()["total"] == 3

    @pytest.mark.asyncio
    @pytest.mark.parametrize("query", ["sort_by=password", "sort_order=sideways"])
    async def test_invalid_params_are_400(self, client, admin, query):
        response = await client.get(f"/admin/users?{query}", headers=admin[0])
        assert response.status_code == 400
