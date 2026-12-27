"""Health check regressions for OpenAI-compatible embedding responses."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from pipeline.runtime import health


class _Response:
    def __init__(self, embedding: Any) -> None:
        self._embedding = embedding

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {"data": [{"embedding": self._embedding}]}


class _Client:
    def __init__(self, embedding: Any) -> None:
        self._embedding = embedding

    async def __aenter__(self) -> _Client:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def post(self, _url: str, **_kwargs: object) -> _Response:
        return _Response(self._embedding)


def _settings(dimensions: int) -> SimpleNamespace:
    return SimpleNamespace(
        openai_base_url="http://embed/v1",
        embedding_model="model",
        embedding_dimensions=dimensions,
        embedding_api_key=None,
    )


async def test_check_embedding_service_truncates_oversize_matryoshka_vectors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health, "get_settings", lambda: _settings(4))
    monkeypatch.setattr(health.httpx, "AsyncClient", lambda **_kwargs: _Client([0.1] * 8))

    result = await health.check_embedding_service()

    assert result.healthy is True
    assert result.details == {"url": "http://embed/v1/embeddings", "dimensions": 4}


async def test_check_embedding_service_rejects_undersize_vectors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health, "get_settings", lambda: _settings(4))
    monkeypatch.setattr(health.httpx, "AsyncClient", lambda **_kwargs: _Client([0.1] * 2))

    result = await health.check_embedding_service()

    assert result.healthy is False
    assert "expected at least 4 dimensions, received 2" in result.message


def _result(name: str, healthy: bool, critical: bool) -> health.HealthCheckResult:
    return health.HealthCheckResult(name=name, healthy=healthy, message="m", critical=critical)


def test_report_passes_when_only_non_critical_checks_fail() -> None:
    results = [
        _result("Database", True, True),
        _result("Embedding Service", False, False),
        _result("Job APIs", False, False),
    ]
    assert health.print_health_report(results) is True


def test_report_fails_when_a_critical_check_fails() -> None:
    results = [_result("Database", False, True), _result("Embedding Service", True, False)]
    assert health.print_health_report(results) is False


async def test_embedding_check_is_non_critical(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "get_settings", lambda: _settings(4))
    monkeypatch.setattr(health.httpx, "AsyncClient", lambda **_kwargs: _Client([0.1] * 2))

    result = await health.check_embedding_service()

    assert result.healthy is False
    assert result.critical is False


class _ProbeClient:
    def __init__(self, outcome: object, seen: list[str]) -> None:
        self._outcome = outcome
        self._seen = seen

    async def __aenter__(self) -> _ProbeClient:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def get(self, url: str) -> object:
        self._seen.append(url)
        if isinstance(self._outcome, BaseException):
            raise self._outcome
        return self._outcome


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (SimpleNamespace(status_code=200), True),
        (SimpleNamespace(status_code=404), True),  # any HTTP answer means reachable
        (health.httpx.ConnectError("refused"), False),
        (health.httpx.ConnectTimeout("timeout"), False),
        (health.httpx.UnsupportedProtocol("no scheme"), False),
        (health.httpx.ProxyError("proxy cannot reach it"), False),
        (health.httpx.InvalidURL("bad"), False),
        # Connected but slow: the server is up, so the step should run.
        (health.httpx.ReadTimeout("slow"), True),
    ],
)
async def test_ai_endpoint_reachable(monkeypatch: pytest.MonkeyPatch, outcome: object, expected: bool) -> None:
    seen: list[str] = []
    monkeypatch.setattr(health.httpx, "AsyncClient", lambda **_kwargs: _ProbeClient(outcome, seen))

    assert await health.ai_endpoint_reachable("http://ai/v1/", timeout=1.0) is expected
    assert seen == ["http://ai/v1/models"]


@pytest.mark.parametrize(
    ("base", "url"),
    [("http://ai", "http://ai/v1/models"), ("http://ai/v1", "http://ai/v1/models")],
)
def test_models_url(base: str, url: str) -> None:
    assert health._models_url(base) == url


def test_strict_report_fails_on_non_critical_failure() -> None:
    """`--check` keeps reporting a dead AI endpoint in its exit code."""
    results = [_result("Database", True, True), _result("Embedding Service", False, False)]
    assert health.print_health_report(results, strict=True) is False
    assert health.print_health_report(results) is True


async def test_job_api_check_is_non_critical(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FailingClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def get(self, *_args: object, **_kwargs: object):
            raise health.httpx.ConnectError("down")

    settings = SimpleNamespace(
        greenhouse_api_url="http://gh",
        lever_api_url="http://lever",
        ashby_api_url="http://ashby",
        lever_eu_api_url="http://lever-eu",
        recruitee_api_url="http://{slug}.recruitee",
        workable_api_url="http://workable",
        rippling_api_url="http://rippling",
        smartrecruiters_api_url="http://smartrecruiters",
        simplify_jobs_intern_url="http://s1",
        simplify_jobs_new_grad_url="http://s2",
    )
    monkeypatch.setattr(health, "get_settings", lambda: settings)
    monkeypatch.setattr(health.httpx, "AsyncClient", lambda **_kwargs: _FailingClient())

    result = await health.check_job_apis()

    assert result.healthy is False
    assert result.critical is False


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (None, {}),
        ("  ", {}),
        ("secret\n", {"Authorization": "Bearer secret"}),
    ],
)
async def test_check_embedding_service_sends_the_embedding_api_key(
    monkeypatch: pytest.MonkeyPatch, key: str | None, expected: dict[str, str]
) -> None:
    from pydantic import SecretStr

    settings = _settings(4)
    settings.embedding_api_key = SecretStr(key) if key is not None else None
    sent: list[object] = []

    class _RecordingClient(_Client):
        async def post(self, _url: str, **kwargs: object) -> _Response:
            sent.append(kwargs.get("headers"))
            return await super().post(_url, **kwargs)

    monkeypatch.setattr(health, "get_settings", lambda: settings)
    monkeypatch.setattr(health.httpx, "AsyncClient", lambda **_kwargs: _RecordingClient([0.1] * 4))

    result = await health.check_embedding_service()

    assert result.healthy is True
    assert sent == [expected]


async def test_check_embedding_service_reports_an_unusable_key_without_echoing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import SecretStr

    settings = _settings(4)
    settings.embedding_api_key = SecretStr("sk-line\nbreak")
    monkeypatch.setattr(health, "get_settings", lambda: settings)
    monkeypatch.setattr(health.httpx, "AsyncClient", lambda **_kwargs: _Client([0.1] * 4))

    result = await health.check_embedding_service()

    assert result.healthy is False
    assert "EMBEDDING_API_KEY" in result.message
    assert "sk-line" not in result.message


async def test_job_api_check_skips_unconfigured_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    requested: list[str] = []

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def get(self, url: str, **_kwargs: object):
            requested.append(url)
            return SimpleNamespace(status_code=200)

    settings = SimpleNamespace(
        greenhouse_api_url="http://gh",
        lever_api_url="http://lever",
        ashby_api_url="http://ashby",
        lever_eu_api_url="http://lever-eu",
        recruitee_api_url="http://{slug}.recruitee",
        workable_api_url="http://workable",
        rippling_api_url="http://rippling",
        smartrecruiters_api_url="http://smartrecruiters",
        simplify_jobs_intern_url="",
        simplify_jobs_new_grad_url="http://s2",
    )
    monkeypatch.setattr(health, "get_settings", lambda: settings)
    monkeypatch.setattr(health.httpx, "AsyncClient", lambda **_kwargs: _Client())

    result = await health.check_job_apis()

    assert result.healthy is True
    assert "" not in requested and "http://s2" in requested
    assert set(result.details) == {
        "greenhouse", "lever", "lever_eu", "ashby", "recruitee", "workable", "rippling", "smartrecruiters",
        "simplify_new_grad",
    }


async def test_check_embedding_service_uses_configured_health_check_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_timeouts: list[object] = []

    def _fake_client(**kwargs: object) -> _Client:
        seen_timeouts.append(kwargs.get("timeout"))
        return _Client([0.1] * 4)

    monkeypatch.setattr(health, "get_settings", lambda: _settings(4))
    monkeypatch.setattr(health, "get_config", lambda: SimpleNamespace(health_check=SimpleNamespace(timeout=25)))
    monkeypatch.setattr(health.httpx, "AsyncClient", _fake_client)

    result = await health.check_embedding_service()

    assert result.healthy is True
    assert seen_timeouts == [25.0]
