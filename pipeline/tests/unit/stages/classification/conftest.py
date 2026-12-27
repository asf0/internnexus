"""Shared settings stub factory for classification unit tests."""

from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture
def make_classification_settings():
    """Return a SimpleNamespace matching ClassificationClient's settings attributes."""

    def _build(**overrides: object) -> SimpleNamespace:
        values: dict[str, object] = {
            "resolved_classification_model": "model",
            "openai_classification_url": None,
            "openai_base_url": "http://localhost:8080/v1",
            "classification_timeout_seconds": 1.0,
            "classification_max_concurrent": 1,
            "classification_batch_size": 10,
            "classification_temperature": 0.0,
            "classification_openai_max_tokens": 64,
            "classification_openai_batch_min_tokens": 256,
            "classification_openai_batch_tokens_per_job": 48,
            "classification_parse_retry_attempts": 0,
            "classification_disable_thinking": False,
            "classification_api_key": None,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    return _build
