"""Unit tests for core embedding service."""

from __future__ import annotations

import asyncio

from dataclasses import dataclass

import pytest

from internnexus_core import embedding as core_embedding
from internnexus_core.embedding import (
    EmbeddingAuthError,
    EmbeddingConfig,
    EmbeddingError,
    QueryEmbeddingService,
    RateLimitError,
    SettingsBoundQueryEmbeddingService,
    _is_retryable_exception,
    embedding_auth_headers,
)


@dataclass(frozen=True)
class _CapturedRequest:
    url: str
    json: dict[str, object]
    timeout: float
    headers: dict[str, str] | None


def _stub_embedding_http(
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, object],
) -> list[_CapturedRequest]:
    calls: list[_CapturedRequest] = []

    class _Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return payload

    class _Client:
        async def post(
            self,
            url: str,
            json: dict[str, object],
            timeout: float,
            headers: dict[str, str] | None = None,
        ) -> _Response:
            calls.append(_CapturedRequest(url=url, json=json, timeout=timeout, headers=headers))
            return _Response()

    monkeypatch.setattr(core_embedding, "get_http_client", lambda: _Client())
    return calls


class TestEmbeddingConfig:
    def test_defaults(self):
        cfg = EmbeddingConfig()
        assert cfg.model == "qwen3-embedding-4b"
        assert cfg.dimensions == 1024
        assert cfg.base_url == "http://localhost:8080/v1"
        assert cfg.timeout_seconds == 60.0

    def test_custom_values(self):
        cfg = EmbeddingConfig(
            model="custom-model",
            dimensions=1024,
            base_url="http://custom:8080",
        )
        assert cfg.model == "custom-model"
        assert cfg.dimensions == 1024
        assert cfg.base_url == "http://custom:8080"

class TestRetryableException:
    def test_embedding_error_retryable(self):
        assert _is_retryable_exception(EmbeddingError("fail", retryable=True)) is True

    def test_embedding_error_non_retryable(self):
        assert _is_retryable_exception(EmbeddingError("fail", retryable=False)) is False

    def test_cancelled_error_not_retryable(self):
        assert _is_retryable_exception(asyncio.CancelledError()) is False


class TestQueryEmbeddingService:
    def test_init_uses_default_config(self):
        service = QueryEmbeddingService()
        assert service._model == "qwen3-embedding-4b"
        assert service._dimensions == 1024
        assert service._base_url == "http://localhost:8080/v1"

    def test_init_uses_custom_config(self):
        cfg = EmbeddingConfig(
            model="test-model",
            dimensions=512,
            base_url="http://test:8080",
        )
        service = QueryEmbeddingService(config=cfg)
        assert service._model == "test-model"
        assert service._dimensions == 512
        assert service._base_url == "http://test:8080"

    def test_init_model_override(self):
        cfg = EmbeddingConfig(model="default-model")
        service = QueryEmbeddingService(config=cfg, model="override-model")
        assert service._model == "override-model"

    def test_base_url_trailing_stripped(self):
        cfg = EmbeddingConfig(base_url="http://test:8080/")
        service = QueryEmbeddingService(config=cfg)
        assert service._base_url == "http://test:8080"


@pytest.mark.asyncio
async def test_openai_compatible_embedding_request_includes_dimensions(monkeypatch):
    calls = _stub_embedding_http(monkeypatch, {"data": [{"embedding": [0.1, 0.2, 0.3]}]})

    cfg = EmbeddingConfig(
        model="qwen3-embedding-4b",
        dimensions=2,
        base_url="http://192.168.0.4:8080",
    )
    service = QueryEmbeddingService(config=cfg)
    result = await service._embed_openai_compatible_impl("software engineer intern")

    assert result == [0.1, 0.2]
    assert [(call.url, call.json, call.timeout) for call in calls] == [
        (
            "http://192.168.0.4:8080/v1/embeddings",
            {
                "model": "qwen3-embedding-4b",
                "input": "software engineer intern",
                "dimensions": 2,
            },
            60.0,
        )
    ]


@pytest.mark.asyncio
async def test_openai_compatible_embed_many_uses_one_index_ordered_request(monkeypatch):
    calls = _stub_embedding_http(
        monkeypatch,
        {
            "data": [
                {"index": 1, "embedding": [2.0, 2.1, 2.2]},
                {"index": 0, "embedding": [1.0, 1.1, 1.2]},
                {"index": 2, "embedding": [3.0, 3.1, 3.2]},
            ]
        },
    )

    cfg = EmbeddingConfig(
        model="qwen3-embedding-4b",
        dimensions=2,
        base_url="http://192.168.0.4:8080",
    )
    service = QueryEmbeddingService(config=cfg)
    result = await service.embed_many(["first", "second", "third"], batch_size=3)

    assert result == [[1.0, 1.1], [2.0, 2.1], [3.0, 3.1]]
    assert [(call.url, call.json, call.timeout) for call in calls] == [
        (
            "http://192.168.0.4:8080/v1/embeddings",
            {
                "model": "qwen3-embedding-4b",
                "input": ["first", "second", "third"],
                "dimensions": 2,
            },
            60.0,
        )
    ]


@pytest.mark.asyncio
async def test_openai_v1_base_url_is_not_duplicated(monkeypatch):
    calls = _stub_embedding_http(monkeypatch, {"data": [{"index": 0, "embedding": [0.1, 0.2]}]})
    service = QueryEmbeddingService(
        config=EmbeddingConfig(
            model="qwen3-embedding-4b",
            dimensions=2,
            base_url="http://192.168.0.4:8080/v1",
        )
    )

    assert await service.embed("software engineer intern") == [0.1, 0.2]
    assert [call.url for call in calls] == ["http://192.168.0.4:8080/v1/embeddings"]


class TestEmbeddingError:
    def test_base_error_retryable_default(self):
        err = EmbeddingError("test")
        assert err.retryable is False

    def test_base_error_retryable_true(self):
        err = EmbeddingError("test", retryable=True)
        assert err.retryable is True

    def test_rate_limit_error(self):
        err = RateLimitError("rate limited", retry_after=5.0)
        assert err.retryable is True
        assert err.retry_after == 5.0


@pytest.mark.asyncio
async def test_openai_compatible_request_uses_configured_timeout(monkeypatch):
    calls = _stub_embedding_http(monkeypatch, {"data": [{"embedding": [0.1, 0.2]}]})

    cfg = EmbeddingConfig(
        model="qwen3-embedding-4b",
        dimensions=2,
        base_url="http://192.168.0.120:8080",
        timeout_seconds=180.0,
    )
    service = QueryEmbeddingService(config=cfg)
    await service._embed_openai_compatible_impl("software engineer intern")

    assert [call.timeout for call in calls] == [180.0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        RateLimitError("429", retry_after=None),
        EmbeddingError("timeout", retryable=True),
        EmbeddingError("5xx", retryable=True),
    ],
)
async def test_transient_batch_failure_does_not_fall_back_to_per_item(error):
    calls: list[list[str]] = []

    async def _no_sleep(_delay: float) -> None:
        return None

    service = QueryEmbeddingService(sleep=_no_sleep)

    async def _once(texts):
        calls.append(list(texts))
        raise error

    service._embed_openai_compatible_many_once = _once  # type: ignore[method-assign]

    with pytest.raises(type(error)):
        await service.embed_many(["a", "b", "c"], batch_size=3)

    # Only the 3 attempts of the single batch request; no per-text requests.
    assert calls == [["a", "b", "c"]] * 3


@pytest.mark.asyncio
async def test_permanent_batch_failure_still_falls_back_to_per_item():
    calls: list[list[str]] = []

    service = QueryEmbeddingService()

    async def _once(texts):
        calls.append(list(texts))
        if len(texts) > 1:
            raise EmbeddingError("bad request", retryable=False)
        return [[0.0] * 1024]

    service._embed_openai_compatible_many_once = _once  # type: ignore[method-assign]

    result = await service.embed_many(["a", "b"], batch_size=2)
    assert len(result) == 2
    assert calls == [["a", "b"], ["a"], ["b"]]


@pytest.mark.asyncio
async def test_single_item_permanent_batch_failure_does_not_retry_individually():
    calls: list[list[str]] = []
    service = QueryEmbeddingService()

    async def _once(texts):
        calls.append(list(texts))
        raise EmbeddingError("HTTP 400 bad input", retryable=False)

    service._embed_openai_compatible_many_once = _once  # type: ignore[method-assign]

    with pytest.raises(EmbeddingError, match="HTTP 400 bad input"):
        await service.embed_many(["only-one"], batch_size=1)

    assert calls == [["only-one"]]


@pytest.mark.asyncio
async def test_trailing_single_item_batch_permanent_failure_does_not_retry_individually():
    calls: list[list[str]] = []
    service = QueryEmbeddingService()

    async def _once(texts):
        calls.append(list(texts))
        if texts == ["c"]:
            raise EmbeddingError("HTTP 400 bad tail", retryable=False)
        return [[0.0] * 1024 for _ in texts]

    service._embed_openai_compatible_many_once = _once  # type: ignore[method-assign]

    with pytest.raises(EmbeddingError, match="HTTP 400 bad tail"):
        await service.embed_many(["a", "b", "c"], batch_size=2)

    assert calls == [["a", "b"], ["c"]]


@pytest.mark.asyncio
async def test_per_item_fallback_preserves_rate_limit_error():
    calls: list[list[str]] = []

    async def _no_sleep(_delay: float) -> None:
        return None

    service = QueryEmbeddingService(sleep=_no_sleep)

    async def _once(texts):
        calls.append(list(texts))
        if len(texts) > 1:
            raise EmbeddingError("HTTP 400 batch rejected", retryable=False)
        raise RateLimitError("HTTP 429 rate limited", retry_after=12.5)

    service._embed_openai_compatible_many_once = _once  # type: ignore[method-assign]

    with pytest.raises(RateLimitError) as exc_info:
        await service.embed_many(["a", "b"], batch_size=2)

    assert exc_info.value.retry_after == 12.5
    assert calls == [["a", "b"], ["a"], ["a"], ["a"]]


class TestQueryPrefix:
    def _service(self, prefix: str) -> tuple[QueryEmbeddingService, list[object]]:
        service = QueryEmbeddingService(config=EmbeddingConfig(query_prefix=prefix))
        sent: list[object] = []

        async def _one(text: str) -> list[float]:
            sent.append(text)
            return [0.0]

        async def _many(texts: list[str], batch_size: int = 3) -> list[list[float]]:
            sent.append(texts)
            return [[0.0] for _ in texts]

        service._embed_openai_compatible_impl = _one  # type: ignore[method-assign]
        service._embed_many_openai_compatible = _many  # type: ignore[method-assign]
        return service, sent

    def test_default_has_no_prefix(self):
        assert EmbeddingConfig().query_prefix == ""

    @pytest.mark.asyncio
    async def test_prefix_is_prepended_after_cleaning_and_keeps_its_newline(self):
        service, sent = self._service("Instruct: find jobs\nQuery: ")
        await service.embed("  <p>Python   developer</p>  ")
        await service.embed_many(["Data\n\nanalyst", "Nurse"])
        assert sent == [
            "Instruct: find jobs\nQuery: Python developer",
            ["Instruct: find jobs\nQuery: Data analyst", "Instruct: find jobs\nQuery: Nurse"],
        ]

    @pytest.mark.asyncio
    async def test_empty_prefix_sends_cleaned_text_unchanged(self):
        service, sent = self._service("")
        await service.embed("  Python   developer ")
        assert sent == ["Python developer"]


class TestApiKey:
    """EMBEDDING_API_KEY: Bearer header when set, nothing when unset."""

    @staticmethod
    def _capture(monkeypatch: pytest.MonkeyPatch) -> list[_CapturedRequest]:
        return _stub_embedding_http(monkeypatch, {"data": [{"embedding": [0.1, 0.2]}]})

    @pytest.mark.asyncio
    async def test_sends_bearer_header_when_key_set(self, monkeypatch):
        sent = self._capture(monkeypatch)
        service = QueryEmbeddingService(config=EmbeddingConfig(dimensions=2, api_key=" secret-key\n"))
        await service.embed("x")
        assert [call.headers for call in sent] == [{"Authorization": "Bearer secret-key"}]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("key", ["", "   "])
    async def test_sends_no_authorization_when_key_blank(self, monkeypatch, key):
        sent = self._capture(monkeypatch)
        service = QueryEmbeddingService(config=EmbeddingConfig(dimensions=2, api_key=key))
        await service.embed("x")
        assert [call.headers for call in sent] == [{}]

    def test_key_is_not_in_config_repr(self):
        assert "secret-key" not in repr(EmbeddingConfig(api_key="secret-key"))

    def test_settings_bound_service_reads_secret(self):
        from pydantic import SecretStr

        class _Settings:
            embedding_model = "m"
            embedding_dimensions = 2
            openai_base_url = "http://x/v1"
            embedding_timeout_seconds = 1.0
            embedding_api_key = SecretStr("abc")

        service = SettingsBoundQueryEmbeddingService(lambda: _Settings())
        assert isinstance(service, QueryEmbeddingService)
        assert service._headers == {"Authorization": "Bearer abc"}

        _Settings.embedding_api_key = None
        assert SettingsBoundQueryEmbeddingService(lambda: _Settings())._headers == {}

    @pytest.mark.asyncio
    async def test_settings_bound_service_supports_direct_method_patching(self):
        class _Settings:
            embedding_model = "m"
            embedding_dimensions = 2
            openai_base_url = "http://x/v1"
            embedding_timeout_seconds = 1.0
            embedding_api_key = None

        service = SettingsBoundQueryEmbeddingService(lambda: _Settings(), query_prefix="Q: ")
        seen: list[str] = []

        async def _fake_impl(text: str) -> list[float]:
            seen.append(text)
            return [0.5, 0.6]

        service._embed_openai_compatible_impl = _fake_impl  # type: ignore[method-assign]

        assert await service.embed("hello") == [0.5, 0.6]
        assert seen == ["Q: hello"]


class TestAuthErrors:
    @pytest.mark.parametrize("status", [401, 403])
    def test_auth_status_raises_auth_error(self, status):
        import httpx

        service = QueryEmbeddingService(config=EmbeddingConfig(api_key="k"))
        request = httpx.Request("POST", "http://x/v1/embeddings")
        response = httpx.Response(status, request=request, text="invalid api key")
        exc = httpx.HTTPStatusError("denied", request=request, response=response)
        with pytest.raises(EmbeddingAuthError) as info:
            service._handle_openai_compatible_http_status(exc)
        assert info.value.retryable is False
        assert "EMBEDDING_API_KEY" in str(info.value)
        assert "Bearer" not in str(info.value)
        # The body may echo the credential; it must not reach the stored message.
        assert "invalid api key" not in str(info.value)

    @pytest.mark.asyncio
    async def test_auth_failure_is_not_retried_or_split_per_item(self):
        calls: list[list[str]] = []
        service = QueryEmbeddingService()

        async def _once(texts):
            calls.append(list(texts))
            raise EmbeddingAuthError("401")

        service._embed_openai_compatible_many_once = _once  # type: ignore[method-assign]

        with pytest.raises(EmbeddingAuthError):
            await service.embed_many(["a", "b", "c"], batch_size=3)
        assert calls == [["a", "b", "c"]]


class TestEmbeddingAuthHeaders:
    @pytest.mark.parametrize("key", [None, "", "  \n"])
    def test_no_key_means_no_header(self, key):
        assert embedding_auth_headers(key) == {}

    def test_strips_surrounding_whitespace(self):
        assert embedding_auth_headers("  abc123\n") == {"Authorization": "Bearer abc123"}

    @pytest.mark.parametrize("key", ["sk-a\nb", "sk-a\rb", "sk-a\x00b", "sk-ä", "sk a\tb"])
    def test_rejects_values_httpx_cannot_send_without_echoing_them(self, key):
        with pytest.raises(EmbeddingAuthError) as info:
            embedding_auth_headers(key)
        assert "sk-" not in str(info.value)

    def test_service_construction_rejects_a_bad_key(self):
        with pytest.raises(EmbeddingAuthError):
            QueryEmbeddingService(config=EmbeddingConfig(api_key="line\nbreak"))


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403])
async def test_real_auth_response_through_embed_many_stops_after_one_request(monkeypatch, status):
    import httpx

    from internnexus_core import embedding as core_embedding

    requests: list[object] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.headers.get("authorization"))
        return httpx.Response(status, text="invalid api key")

    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    monkeypatch.setattr(core_embedding, "get_http_client", lambda: client)

    service = QueryEmbeddingService(config=EmbeddingConfig(api_key="k1"))
    with pytest.raises(EmbeddingAuthError):
        await service.embed_many(["a", "b", "c"], batch_size=3)
    await client.aclose()

    assert requests == ["Bearer k1"]  # no retries, no per-item fallback


@pytest.mark.asyncio
async def test_provider_retry_after_is_capped():
    """An unbounded Retry-After held a web request (and its connection) open."""
    from internnexus_core.embedding import MAX_RETRY_AFTER_SECONDS

    delays: list[float] = []

    async def _record_sleep(delay: float) -> None:
        delays.append(delay)

    service = QueryEmbeddingService(sleep=_record_sleep, random_value=lambda: 0.0)

    async def _once(_texts):
        raise RateLimitError("429", retry_after=86_400.0)

    service._embed_openai_compatible_many_once = _once  # type: ignore[method-assign]

    with pytest.raises(RateLimitError):
        await service.embed_many(["a"], batch_size=1)

    assert delays and all(delay <= MAX_RETRY_AFTER_SECONDS for delay in delays)
