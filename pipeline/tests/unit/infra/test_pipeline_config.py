"""Tests for final classification and embedding cleanup contracts."""

from __future__ import annotations

from pathlib import Path

import pytest

from pipeline.infra.settings import Settings
from pipeline.infra.pipeline_config import LoggingConfig


def test_logging_config_default_lives_under_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert LoggingConfig().logs_dir == (tmp_path / "logs").resolve()


def test_logging_config_relative_override_resolves_against_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert LoggingConfig(logs_dir=Path("var/pipeline-logs")).logs_dir == (tmp_path / "var" / "pipeline-logs").resolve()


def test_logging_config_preserves_absolute_override(tmp_path: Path) -> None:
    assert LoggingConfig(logs_dir=tmp_path).logs_dir == tmp_path.resolve()


def test_classification_request_parameter_defaults_are_preserved() -> None:
    fields = Settings.model_fields
    assert fields["classification_temperature"].default == 0.0
    assert fields["classification_openai_max_tokens"].default == 64
    assert fields["classification_openai_batch_min_tokens"].default == 256
    assert fields["classification_openai_batch_tokens_per_job"].default == 48
    assert fields["classification_parse_retry_attempts"].default == 2
