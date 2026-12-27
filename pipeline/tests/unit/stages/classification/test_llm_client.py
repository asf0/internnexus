"""Targeted provider strategy tests for classification requests."""

from __future__ import annotations

import json as json_module
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from pipeline.stages.classification.llm_client import ClassificationAuthError, ClassificationClient


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        resolved_classification_model="test-model",
        openai_classification_url=None,
        openai_base_url="http://provider",
        classification_timeout_seconds=1,
        classification_max_concurrent=1,
        classification_batch_size=10,
        classification_temperature=0.0,
        classification_openai_max_tokens=64,
        classification_openai_batch_min_tokens=256,
        classification_openai_batch_tokens_per_job=48,
        classification_parse_retry_attempts=0,
        classification_disable_thinking=False,
        classification_api_key=None,
    )


class _Response:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("batch", "response_payload"),
    [
        (
            False,
            {"choices": [{"message": {"content": "software_engineering"}}]},
        ),
        (
            True,
            {
                "choices": [
                    {
                        "message": {
                            "content": json_module.dumps(
                                [
                                    {
                                        "id": "0",
                                        "category": "software_engineering",
                                    },
                                    {"id": "1", "category": "finance"},
                                ]
                            )
                        }
                    }
                ]
            },
        ),
    ],
)
async def test_provider_strategy_single_and_batch_paths(
    batch: bool,
    response_payload: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    class _Client:
        async def post(self, url: str, json: dict[str, Any]) -> _Response:
            calls.append((url, json))
            return _Response(response_payload)

    client = ClassificationClient(settings=_settings())

    def get_client() -> _Client:
        return _Client()

    monkeypatch.setattr(client, "_get_client", get_client)
    jobs = [
        ("Software Engineer", "Build APIs"),
        ("Finance Analyst", "Analyze budgets"),
    ]

    if batch:
        result = await client.classify_prompt_batch_with_reasons(jobs)
        assert [item[0] for item in result] == ["software_engineering", "finance"]
    else:
        result = await client.classify_job_with_reason(*jobs[0])
        assert result[0] == "software_engineering"

    assert len(calls) == 1
    url, body = calls[0]
    assert url == "http://provider/v1/chat/completions"
    assert "max_tokens" in body


@pytest.mark.asyncio
async def test_openai_request_parameters_come_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings()
    settings.classification_temperature = 0.25
    settings.classification_openai_max_tokens = 48
    settings.classification_openai_batch_min_tokens = 192
    bodies: list[dict[str, Any]] = []

    class _Client:
        async def post(self, _url: str, json: dict[str, Any]) -> _Response:
            bodies.append(json)
            if len(bodies) == 1:
                return _Response({"choices": [{"message": {"content": "software_engineering"}}]})
            return _Response(
                {
                    "choices": [
                        {
                            "message": {
                                "content": json_module.dumps(
                                    [
                                        {
                                            "id": "0",
                                            "category": "software_engineering",
                                        },
                                        {"id": "1", "category": "finance"},
                                    ]
                                )
                            }
                        }
                    ]
                }
            )

    def get_client() -> _Client:
        return _Client()

    client = ClassificationClient(settings=settings)
    monkeypatch.setattr(client, "_get_client", get_client)

    await client.classify_job_with_reason("Software Engineer", "Build APIs")
    await client.classify_prompt_batch_with_reasons(
        [
            ("Software Engineer", "Build APIs"),
            ("Finance Analyst", "Analyze budgets"),
        ]
    )

    assert bodies[0]["temperature"] == 0.25
    assert bodies[0]["max_tokens"] == 48
    assert bodies[1]["temperature"] == 0.25
    assert bodies[1]["max_tokens"] == 192


@pytest.mark.asyncio
async def test_single_job_retries_on_unparseable_response_then_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings()
    settings.classification_parse_retry_attempts = 2
    responses = [
        {"choices": [{"message": {"content": "not json at all"}}]},
        {"choices": [{"message": {"content": '{"category":"finance"}'}}]},
    ]

    class _Client:
        async def post(self, _url: str, json: dict[str, Any]) -> _Response:
            return _Response(responses.pop(0))

    def get_client() -> _Client:
        return _Client()

    client = ClassificationClient(settings=settings)
    monkeypatch.setattr(client, "_get_client", get_client)

    category, reason, _raw = await client.classify_job_with_reason("Finance Analyst", "Analyze budgets")

    assert category == "finance"
    assert reason == "ok"
    assert responses == []


@pytest.mark.asyncio
async def test_single_job_gives_up_after_exhausting_parse_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings()
    settings.classification_parse_retry_attempts = 1
    calls = 0

    class _Client:
        async def post(self, _url: str, json: dict[str, Any]) -> _Response:
            nonlocal calls
            calls += 1
            return _Response({"choices": [{"message": {"content": "still not json"}}]})

    def get_client() -> _Client:
        return _Client()

    client = ClassificationClient(settings=settings)
    monkeypatch.setattr(client, "_get_client", get_client)

    category, reason, _raw = await client.classify_job_with_reason("Finance Analyst", "Analyze budgets")

    assert category is None
    assert reason == "no_mappable_token"
    assert calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("disable_thinking", [True, False])
async def test_disable_thinking_controls_chat_template_kwargs(
    disable_thinking: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings()
    settings.classification_disable_thinking = disable_thinking
    bodies: list[dict[str, Any]] = []

    class _Client:
        async def post(self, _url: str, json: dict[str, Any]) -> _Response:
            bodies.append(json)
            if len(bodies) == 1:
                return _Response({"choices": [{"message": {"content": "software_engineering"}}]})
            return _Response(
                {"choices": [{"message": {"content": json_module.dumps([{"id": "0", "category": "finance"}])}}]}
            )

    def get_client() -> _Client:
        return _Client()

    client = ClassificationClient(settings=settings)
    monkeypatch.setattr(client, "_get_client", get_client)

    await client.classify_job_with_reason("Software Engineer", "Build APIs")
    await client.classify_prompt_batch_with_reasons([("Finance Analyst", "Analyze budgets")])

    assert len(bodies) == 2
    for body in bodies:
        if disable_thinking:
            assert body["chat_template_kwargs"] == {"enable_thinking": False}
        else:
            assert "chat_template_kwargs" not in body


@pytest.mark.asyncio
async def test_api_key_is_sent_as_bearer_token() -> None:
    settings = _settings()
    settings.classification_api_key = SecretStr("s3cret")
    client = ClassificationClient(settings=settings)
    try:
        assert client._get_client().headers["Authorization"] == "Bearer s3cret"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_no_api_key_sends_no_authorization_header() -> None:
    client = ClassificationClient(settings=_settings())
    try:
        assert "Authorization" not in client._get_client().headers
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_blank_api_key_sends_no_authorization_header() -> None:
    settings = _settings()
    settings.classification_api_key = SecretStr("  ")
    client = ClassificationClient(settings=settings)
    try:
        assert "Authorization" not in client._get_client().headers
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_api_key_whitespace_is_stripped_from_header() -> None:
    settings = _settings()
    settings.classification_api_key = SecretStr("s3cret\r\n")
    client = ClassificationClient(settings=settings)
    try:
        assert client._get_client().headers["Authorization"] == "Bearer s3cret"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_api_key_survives_client_recreation_after_close() -> None:
    settings = _settings()
    settings.classification_api_key = SecretStr("s3cret")
    client = ClassificationClient(settings=settings)
    client._get_client()
    await client.close()
    try:
        assert client._get_client().headers["Authorization"] == "Bearer s3cret"
    finally:
        await client.close()


@pytest.mark.parametrize(
    "bad_key",
    [
        "sk-supersecret\nline2",
        "sk-supersecret\rline2",
        "sk-supersecret\tline2",
        "sk-supersecret\x00line2",
        "sk-s\u00e9cret",
    ],
)
def test_malformed_api_key_rejected_at_construction_without_leaking_secret(
    bad_key: str,
) -> None:
    settings = _settings()
    settings.classification_api_key = SecretStr(bad_key)

    with pytest.raises(ClassificationAuthError) as exc_info:
        ClassificationClient(settings=settings)

    message = str(exc_info.value)
    assert "CLASSIFICATION_API_KEY" in message
    assert "sk-supersecret" not in message
    assert "sk-s" not in message
    assert bad_key not in message
