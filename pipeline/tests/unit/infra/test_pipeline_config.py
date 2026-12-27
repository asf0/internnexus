"""Tests for final classification and embedding cleanup contracts."""

from __future__ import annotations

from pathlib import Path

import pytest

from pipeline.infra.settings import Settings
from pipeline.infra.pipeline_config import Config, IngestConfig, LoggingConfig, get_config


def test_logging_config_default_lives_under_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert LoggingConfig().logs_dir == (tmp_path / "logs").resolve()
    assert Config().logging.logs_dir == (tmp_path / "logs").resolve()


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
    assert fields["classification_disable_thinking"].default is False
    assert fields["classification_api_key"].default is None


_REQUIRED_SETTINGS: dict[str, object] = {
    "postgres_db": "test_db",
    "postgres_user": "test",
    "postgres_password": "test",
    "postgres_host": "localhost",
    "postgres_port": 5432,
    "embedding_model": "qwen3-embedding-4b",
    "openai_base_url": "http://localhost:8080/v1",
    "greenhouse_api_url": "http://localhost/greenhouse",
    "lever_api_url": "http://localhost/lever",
    "ashby_api_url": "http://localhost/ashby",
    "simplify_jobs_intern_url": "http://localhost/intern",
    "simplify_jobs_new_grad_url": "http://localhost/new-grad",
}


@pytest.mark.parametrize("blank", ["", "  "])
def test_blank_classification_env_values_do_not_break_settings(blank: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLASSIFICATION_DISABLE_THINKING", blank)
    monkeypatch.setenv("CLASSIFICATION_API_KEY", blank)
    settings = Settings(**_REQUIRED_SETTINGS)  # type: ignore[arg-type]
    assert settings.classification_disable_thinking is False
    assert settings.classification_api_key is not None
    assert not settings.classification_api_key.get_secret_value().strip()


@pytest.mark.parametrize(("raw", "expected"), [("true", True), ("false", False), ("1", True)])
def test_classification_disable_thinking_parses_env(raw: str, expected: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLASSIFICATION_DISABLE_THINKING", raw)
    assert Settings(**_REQUIRED_SETTINGS).classification_disable_thinking is expected  # type: ignore[arg-type]


@pytest.mark.parametrize("ingest", [{"empty_board_refresh_days": 14}, {"source_board_refresh_days": {"workable": 20}}])
def test_a_refresh_cadence_must_be_shorter_than_the_staleness_window(ingest: dict) -> None:
    with pytest.raises(ValueError, match="must be below sync.board_stale_days"):
        Config(ingest=ingest)


def test_shipped_refresh_cadences_leave_room_before_staleness() -> None:
    config = get_config()
    assert config.ingest.empty_board_refresh_days == 10
    assert config.ingest.board_refresh_days_by_source == {"workable": 10}
    assert config.sync.board_stale_days == 14


def test_a_cadence_of_one_day_or_less_means_every_run() -> None:
    config = IngestConfig(source_board_refresh_days={"Workable": 5, "lever": 1, "ashby": 0})
    assert config.board_refresh_days_by_source == {"workable": 5}
