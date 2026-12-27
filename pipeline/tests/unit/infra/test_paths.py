"""Unit tests for pipeline filesystem path anchors."""

from __future__ import annotations

from pathlib import Path

import pytest

from pipeline.infra import paths


def test_output_dir_uses_runtime_data_dir() -> None:
    assert paths.OUTPUT_DIR == paths.runtime_data_dir() / "output"
    assert paths.OUTPUT_DIR != paths.PACKAGE_ROOT / "output"


def test_runtime_data_dir_honours_env_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert paths.runtime_data_dir() == tmp_path
