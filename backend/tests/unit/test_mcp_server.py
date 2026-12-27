import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from sqlalchemy.exc import MissingGreenlet
from starlette.testclient import TestClient

from app import mcp_server
from app.mcp_server import MCPAuthContext, _error_category, _job_detail_dict, _search_result_dict, mcp, tracked_tool


@pytest.mark.asyncio
async def test_mcp_exposes_only_v1_job_tools():
    tools = {tool.name: tool for tool in await mcp.list_tools()}
    assert set(tools) == {
        "search_jobs",
        "get_job",
        "list_saved_jobs",
        "save_job",
        "unsave_job",
        "list_applied_jobs",
        "get_application_link",
        "apply_to_job",
        "unmark_applied",
    }
    assert tools["search_jobs"].annotations.read_only_hint is True
    assert tools["get_job"].annotations.read_only_hint is True
    assert tools["save_job"].annotations.read_only_hint is False
    assert tools["apply_to_job"].annotations.idempotent_hint is False
    assert tools["get_application_link"].annotations.idempotent_hint is False
    search_schema = tools["search_jobs"].input_schema["properties"]
    assert search_schema["page_size"]["default"] == 50
    assert search_schema["match_mode"]["default"] == "all"


def test_mcp_is_stateless_streamable_http():
    assert mcp_server.MCP_STATELESS_HTTP is True
    assert mcp_server.MCP_JSON_RESPONSE is True
    assert mcp_server.MCP_STREAMABLE_HTTP_PATH == "/mcp"
    assert "localhost" in mcp_server.TRANSPORT_SECURITY.allowed_hosts
    assert "localhost:*" in mcp_server.TRANSPORT_SECURITY.allowed_hosts
    assert "Do not retry an unchanged failed tool call more than once" in mcp.instructions


def test_sqlalchemy_errors_are_reported_as_database_errors():
    assert _error_category(MissingGreenlet("async attribute load attempted")) == "database_error"


@pytest.mark.asyncio
async def test_database_tool_failure_is_logged_and_recorded(monkeypatch, caplog):
    user_id, key_id, job_id = uuid4(), uuid4(), uuid4()
    context = MCPAuthContext(user_id=user_id, key_id=key_id)
    record_invocation = AsyncMock()
    monkeypatch.setattr(mcp_server, "_current_context", AsyncMock(return_value=context))
    monkeypatch.setattr(mcp_server, "record_mcp_invocation", record_invocation)

    @tracked_tool("failing_tool")
    async def failing_tool(job_id):
        raise MissingGreenlet("async attribute load attempted")

    with caplog.at_level(logging.ERROR, logger="app.mcp_server"):
        with pytest.raises(MissingGreenlet):
            await failing_tool(job_id)

    assert "MCP tool invocation failed" in caplog.text
    event = record_invocation.await_args.kwargs
    assert event["success"] is False
    assert event["error_category"] == "database_error"
    assert event["user_id"] == user_id
    assert event["key_id"] == key_id
    assert event["job_id"] == job_id


def test_compact_search_payload_has_continuation_metadata_and_no_sensitive_fields():
    job = SimpleNamespace(
        id=uuid4(),
        title="Software Intern",
        company="Acme",
        location="Denver, CO",
        job_category="software",
        job_type="internship",
        work_mode="hybrid",
        posted_at=datetime(2026, 7, 1, tzinfo=timezone.utc),
        apply_url="https://employer.example/apply",
        description_text="Full description",
    )

    payload = _search_result_dict(
        SimpleNamespace(items=[job], total=101, page=2, page_size=50)
    )

    assert payload["total_pages"] == 3
    assert payload["has_more"] is True
    assert payload["next_page"] == 3
    assert payload["default_recency_days"] == 120
    assert "apply_url" not in payload["items"][0]
    assert "description_text" not in payload["items"][0]


def test_get_job_detail_keeps_description_but_removes_employer_url():
    job = SimpleNamespace(
        id=uuid4(),
        source="greenhouse",
        title="Software Intern",
        company="Acme",
        location="Denver, CO",
        city="Denver",
        state="CO",
        country="USA",
        apply_url="https://employer.example/apply",
        description_text="Full description",
        job_category="software",
        job_type="internship",
        work_mode="hybrid",
        posted_at=datetime(2026, 7, 1, tzinfo=timezone.utc),
        is_active=True,
    )

    payload = _job_detail_dict(job)

    assert payload["description_html"] == "Full description"
    assert payload["description_truncated"] is False
    assert "apply_url" not in payload


@pytest.mark.asyncio
async def test_rate_limit_uses_redis_counter_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace
    from uuid import uuid4

    from app import mcp_server

    class FakeRedis:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}

        async def incr(self, key: str) -> int:
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

        async def expire(self, key: str, seconds: int) -> bool:
            return True

    fake = FakeRedis()
    monkeypatch.setattr(mcp_server, "get_settings", lambda: SimpleNamespace(redis_url="redis://x"))
    monkeypatch.setattr(mcp_server, "get_redis", lambda: fake)
    user_id = uuid4()

    await mcp_server._enforce_rate_limit(user_id, limit=2)
    await mcp_server._enforce_rate_limit(user_id, limit=2)
    with pytest.raises(RuntimeError, match="rate limit"):
        await mcp_server._enforce_rate_limit(user_id, limit=2)
    assert not mcp_server._rate_windows.get(user_id)


@pytest.mark.asyncio
async def test_rate_limit_falls_back_to_memory_when_redis_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace
    from uuid import uuid4

    from app import mcp_server

    def broken() -> object:
        raise RuntimeError("redis down")

    monkeypatch.setattr(mcp_server, "get_settings", lambda: SimpleNamespace(redis_url="redis://x"))
    monkeypatch.setattr(mcp_server, "get_redis", broken)
    user_id = uuid4()

    await mcp_server._enforce_rate_limit(user_id, limit=1)
    with pytest.raises(RuntimeError, match="rate limit"):
        await mcp_server._enforce_rate_limit(user_id, limit=1)


@pytest.mark.asyncio
async def test_tools_refuse_during_maintenance_without_touching_the_database(monkeypatch):
    from app.schemas.maintenance import MaintenanceStatus
    from app.services.maintenance import MaintenanceModeError

    current_context = AsyncMock()
    record_invocation = AsyncMock()
    monkeypatch.setattr(
        mcp_server,
        "get_cached_status",
        AsyncMock(return_value=MaintenanceStatus(enabled=True, message="Migrating")),
    )
    monkeypatch.setattr(mcp_server, "_current_context", current_context)
    monkeypatch.setattr(mcp_server, "record_mcp_invocation", record_invocation)

    @tracked_tool("some_tool")
    async def some_tool():
        return {"items": []}

    with pytest.raises(ToolError, match="Migrating") as exc_info:
        await some_tool()
    assert isinstance(exc_info.value.__cause__, MaintenanceModeError)
    current_context.assert_not_awaited()
    record_invocation.assert_not_awaited()


class _FakeSessionFactory:
    """Stands in for AsyncSessionLocal: tools only use it as an async context manager."""

    def __call__(self) -> "_FakeSessionFactory":
        return self

    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_exc: object) -> None:
        return None


@pytest.fixture
def signed_in(monkeypatch):
    """A resolved caller, no maintenance, analytics captured; returns (context, recorder)."""
    from app.schemas.maintenance import MaintenanceStatus

    context = MCPAuthContext(user_id=uuid4(), key_id=uuid4())
    recorder = AsyncMock()
    monkeypatch.setattr(mcp_server, "get_cached_status", AsyncMock(return_value=MaintenanceStatus(enabled=False)))
    monkeypatch.setattr(mcp_server, "_current_context", AsyncMock(return_value=context))
    monkeypatch.setattr(mcp_server, "record_mcp_invocation", recorder)
    monkeypatch.setattr(mcp_server, "get_settings", lambda: SimpleNamespace(redis_url=""))
    monkeypatch.setattr(mcp_server.db_runtime, "AsyncSessionLocal", _FakeSessionFactory())
    mcp_server._rate_windows.pop(context.user_id, None)
    return context, recorder


@pytest.mark.asyncio
async def test_missing_job_reaches_the_client_as_a_readable_tool_error(signed_in, monkeypatch):
    """Through the SDK entry point: only ToolError text is shown to the calling agent."""
    _, recorder = signed_in
    monkeypatch.setattr(
        mcp_server, "JobRepository", lambda _session: SimpleNamespace(get_detail_by_id=AsyncMock(return_value=None))
    )

    with pytest.raises(ToolError, match="Job not found") as exc_info:
        await mcp.call_tool("get_job", {"job_id": str(uuid4())})

    assert not isinstance(exc_info.value, UnexpectedToolError)
    assert recorder.await_args.kwargs["error_category"] == "validation_error"


@pytest.mark.asyncio
async def test_maintenance_reaches_the_client_with_its_message(signed_in, monkeypatch):
    from app.schemas.maintenance import MaintenanceStatus

    monkeypatch.setattr(
        mcp_server,
        "get_cached_status",
        AsyncMock(return_value=MaintenanceStatus(enabled=True, message="Back at 14:00 UTC")),
    )

    with pytest.raises(ToolError, match="Back at 14:00 UTC") as exc_info:
        await mcp.call_tool("list_saved_jobs", {})

    assert not isinstance(exc_info.value, UnexpectedToolError)


@pytest.mark.asyncio
async def test_authentication_failure_is_readable_and_hides_details(monkeypatch, signed_in):
    monkeypatch.setattr(
        mcp_server, "_current_context", AsyncMock(side_effect=PermissionError("MCP key context missing"))
    )

    with pytest.raises(ToolError, match="Authentication failed") as exc_info:
        await mcp.call_tool("list_saved_jobs", {})

    assert not isinstance(exc_info.value, UnexpectedToolError)
    assert "context missing" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_unexpected_failures_stay_opaque_to_the_client(signed_in, monkeypatch):
    secret_detail = "password authentication failed for user internnexus"
    monkeypatch.setattr(
        mcp_server,
        "JobRepository",
        lambda _session: SimpleNamespace(get_detail_by_id=AsyncMock(side_effect=RuntimeError(secret_detail))),
    )

    with pytest.raises(UnexpectedToolError) as exc_info:
        await mcp.call_tool("get_job", {"job_id": str(uuid4())})

    assert secret_detail not in str(exc_info.value)


@pytest.mark.asyncio
async def test_rate_limited_call_is_readable_and_attributed_to_the_caller(signed_in, monkeypatch):
    context, recorder = signed_in
    monkeypatch.setattr(mcp_server, "_enforce_rate_limit", AsyncMock(side_effect=mcp_server._RateLimitExceeded()))

    with pytest.raises(ToolError, match="rate limit exceeded; retry in one minute"):
        await mcp.call_tool("list_saved_jobs", {})

    event = recorder.await_args.kwargs
    assert event["user_id"] == context.user_id  # was None: the limit ran before the caller was known
    assert event["key_id"] == context.key_id
    assert event["error_category"] == "rate_limit_error"
    assert event["success"] is False


@pytest.mark.asyncio
async def test_environment_key_is_not_a_fallback_identity_over_http(monkeypatch):
    """INTERNNEXUS_MCP_API_KEY set on an HTTP server must not authenticate anonymous requests."""
    authenticate = AsyncMock(return_value=SimpleNamespace(user=SimpleNamespace(id=uuid4()), key_id=uuid4()))
    monkeypatch.setattr(mcp_server, "_stdio_secret", "inx_environment_key")
    monkeypatch.setattr(mcp_server, "get_access_token", lambda: None)
    monkeypatch.setattr(mcp_server.db_runtime, "AsyncSessionLocal", _FakeSessionFactory())
    monkeypatch.setattr(
        mcp_server, "MCPApiKeyService", lambda _session: SimpleNamespace(authenticate_principal=authenticate)
    )

    monkeypatch.setattr(mcp_server, "_stdio_transport", False)
    with pytest.raises(PermissionError):
        await mcp_server._current_context()
    authenticate.assert_not_awaited()

    monkeypatch.setattr(mcp_server, "_stdio_transport", True)
    context = await mcp_server._current_context()
    assert context.key_id == authenticate.return_value.key_id


@pytest.mark.asyncio
async def test_http_access_token_context_avoids_extra_db_lookup_and_never_falls_back(monkeypatch):
    user_id, key_id = uuid4(), uuid4()
    authenticate = AsyncMock()
    session_factory = AsyncMock(side_effect=AssertionError("HTTP access token must not open a DB session"))
    monkeypatch.setattr(mcp_server, "_stdio_secret", "inx_environment_key")
    monkeypatch.setattr(mcp_server, "_stdio_transport", True)
    monkeypatch.setattr(mcp_server.db_runtime, "AsyncSessionLocal", session_factory)
    monkeypatch.setattr(
        mcp_server, "MCPApiKeyService", lambda _session: SimpleNamespace(authenticate_principal=authenticate)
    )

    # Valid verified token resolves directly without touching the database.
    monkeypatch.setattr(
        mcp_server,
        "get_access_token",
        lambda: SimpleNamespace(subject=str(user_id), claims={"mcp_key_id": str(key_id)}),
    )
    context = await mcp_server._current_context()
    assert context == MCPAuthContext(user_id=user_id, key_id=key_id)
    authenticate.assert_not_awaited()

    # Token missing mcp_key_id must fail without falling back to the environment key.
    monkeypatch.setattr(
        mcp_server,
        "get_access_token",
        lambda: SimpleNamespace(subject=str(user_id), claims={}),
    )
    with pytest.raises(PermissionError):
        await mcp_server._current_context()
    authenticate.assert_not_awaited()


def test_next_page_stops_at_the_deepest_page_search_serves():
    """Search clamps the page; next_page used to point past the clamp, looping agents forever."""
    from app.schemas.jobs import JobListResponse
    from app.services.jobs.search import MAX_PAGINATION_OFFSET

    page_size = 50
    deepest = MAX_PAGINATION_OFFSET // page_size + 1
    huge_total = (deepest + 500) * page_size

    at_clamp = _search_result_dict(JobListResponse(items=[], total=huge_total, page=deepest, page_size=page_size))
    assert at_clamp["has_more"] is False
    assert at_clamp["next_page"] is None

    before = _search_result_dict(JobListResponse(items=[], total=huge_total, page=deepest - 1, page_size=page_size))
    assert before["next_page"] == deepest

    small = _search_result_dict(JobListResponse(items=[], total=120, page=2, page_size=page_size))
    assert (small["has_more"], small["next_page"]) == (True, 3)
    assert _search_result_dict(JobListResponse(items=[], total=120, page=3, page_size=page_size))["next_page"] is None


async def test_identical_searches_are_answered_from_the_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.infra.cache import InMemoryCacheService
    from app.schemas.jobs import JobListResponse
    from app.services.jobs.search import JobSearchService

    context = MCPAuthContext(user_id=uuid4(), key_id=uuid4())
    monkeypatch.setattr(mcp_server, "_current_context", AsyncMock(return_value=context))
    monkeypatch.setattr(mcp_server, "record_mcp_invocation", AsyncMock())
    cache = InMemoryCacheService()
    monkeypatch.setattr(mcp_server, "get_search_cache_store", lambda: cache)
    executed: list[tuple[str | None, int]] = []

    async def execute(self, params):
        executed.append((params.search, params.page))
        return JobListResponse(items=[], total=0, page=params.page, page_size=params.page_size)

    monkeypatch.setattr(JobSearchService, "_execute_search", execute)

    first = await mcp_server.search_jobs(keyword="python")
    assert await mcp_server.search_jobs(keyword="python") == first
    await mcp_server.search_jobs(keyword="python", page=2)
    await mcp_server.search_jobs(keyword="rust")

    assert executed == [("python", 1), ("python", 2), ("rust", 1)]


@pytest.mark.parametrize(
    ("status_code", "expected_category"),
    [
        (503, "service_unavailable"),
        (429, "rate_limit_error"),
    ],
)
async def test_a_busy_database_is_explained_to_the_agent(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    status_code: int,
    expected_category: str,
) -> None:
    import logging

    from fastapi import HTTPException
    from mcp.server.mcpserver.exceptions import ToolError

    context = MCPAuthContext(user_id=uuid4(), key_id=uuid4())
    record = AsyncMock()
    monkeypatch.setattr(mcp_server, "_current_context", AsyncMock(return_value=context))
    monkeypatch.setattr(mcp_server, "record_mcp_invocation", record)

    @tracked_tool("busy_tool")
    async def busy_tool():
        raise HTTPException(
            status_code=status_code,
            detail="The server is busy. Please try again in a moment.",
        )

    with caplog.at_level(logging.ERROR, logger="app.mcp_server"):
        with pytest.raises(ToolError, match="server is busy"):
            await busy_tool()

    assert record.await_args is not None
    assert record.await_args.kwargs["error_category"] == expected_category
    assert caplog.records == []


def _get_ready(client_host: str):
    app = mcp_server.mcp.streamable_http_app()
    return TestClient(app, client=(client_host, 50000)).get("/ready")


class _FakeEngine:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.connects = 0

    @asynccontextmanager
    async def connect(self):
        self.connects += 1
        if self.error:
            raise self.error
        yield SimpleNamespace(execute=AsyncMock())


def test_ready_reports_a_working_database(monkeypatch):
    engine = _FakeEngine()
    monkeypatch.setattr(mcp_server.db_runtime, "async_engine", engine, raising=False)
    assert _get_ready("127.0.0.1").status_code == 200
    assert engine.connects == 1


def test_ready_fails_without_leaking_details_when_the_database_is_down(monkeypatch):
    engine = _FakeEngine(OSError("password authentication failed for internnexus_app"))
    monkeypatch.setattr(mcp_server.db_runtime, "async_engine", engine, raising=False)
    response = _get_ready("127.0.0.1")
    assert response.status_code == 503
    assert "internnexus_app" not in response.text


def test_ready_is_hidden_from_other_hosts_and_never_opens_a_connection(monkeypatch):
    engine = _FakeEngine()
    monkeypatch.setattr(mcp_server.db_runtime, "async_engine", engine, raising=False)
    assert _get_ready("172.18.0.5").status_code == 404
    assert engine.connects == 0
