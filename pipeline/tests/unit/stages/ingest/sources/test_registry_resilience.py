"""Graceful handling of corrupt or missing data files."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pipeline.stages.ingest.sources import registry as registry_module


@pytest.fixture(autouse=True)
def _isolate_logged_rejects(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep warning-dedup state isolated across tests and repeat runs."""
    monkeypatch.setattr(registry_module, "_logged_rejects", set())


def test_load_roster_missing_file_returns_defaults(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(registry_module, "ROSTER_FILE", tmp_path / "missing.json")
    assert registry_module.load_roster() == {"greenhouse": [], "lever": [], "ashby": []}


def test_load_roster_corrupt_json_returns_defaults(
    tmp_path: Path,
    monkeypatch,
) -> None:
    corrupt = tmp_path / "discovered_companies.json"
    corrupt.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(registry_module, "ROSTER_FILE", corrupt)
    assert registry_module.load_roster() == {"greenhouse": [], "lever": [], "ashby": []}


def test_load_common_companies_missing_file_returns_empty(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(registry_module, "COMMON_COMPANIES_FILE", tmp_path / "missing.json")
    assert registry_module.load_common_companies() == []


def test_load_common_companies_corrupt_json_returns_empty(
    tmp_path: Path,
    monkeypatch,
) -> None:
    corrupt = tmp_path / "companies.json"
    corrupt.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(registry_module, "COMMON_COMPANIES_FILE", corrupt)
    assert registry_module.load_common_companies() == []


BAD_SLUGS = ["a/b", "a b", "a?x=1", "a#f", "user@host", "a\nb", "", "..", ".", "http://evil", "a:80", "é", 7, None]


def _write_roster(tmp_path: Path, monkeypatch, data: dict) -> None:
    path = tmp_path / "discovered_companies.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(registry_module, "ROSTER_FILE", path)


def test_roster_slugs_that_are_unsafe_in_a_url_are_skipped_and_logged(tmp_path: Path, monkeypatch, caplog) -> None:
    _write_roster(
        tmp_path,
        monkeypatch,
        {"greenhouse": ["stripe", *BAD_SLUGS, "Acme_Inc.2-x"], "ashby": ["notion"], "lever_eu": ["x/y", "ok"]},
    )

    with caplog.at_level("WARNING"):
        roster = registry_module.load_roster()

    assert roster["greenhouse"] == ["stripe", "Acme_Inc.2-x"]
    assert roster["ashby"] == ["notion"]
    assert roster["lever_eu"] == ["ok"]
    assert "invalid slug" in caplog.text
    assert "'a/b'" in caplog.text


def test_getters_only_return_valid_slugs(tmp_path: Path, monkeypatch) -> None:
    _write_roster(tmp_path, monkeypatch, {"greenhouse": ["stripe", "a/../b"], "workable": ["ok", "x y"]})
    monkeypatch.setattr(registry_module, "COMMON_COMPANIES_FILE", tmp_path / "missing.json")

    assert registry_module.get_greenhouse_slugs() == ["stripe"]
    assert registry_module.get_roster_slugs("workable") == ["ok"]


def test_recruitee_slugs_are_host_labels_without_dots(tmp_path: Path, monkeypatch) -> None:
    _write_roster(
        tmp_path,
        monkeypatch,
        {"recruitee": ["acme", "acme.evil", "under_score", "a-b", "-", "-a"], "workable": ["acme.dotted"]},
    )

    assert registry_module.get_roster_slugs("recruitee") == ["a-b", "acme"]
    assert registry_module.get_roster_slugs("workable") == ["acme.dotted"]  # a dot is fine in a path segment


def test_common_companies_are_filtered_too(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "companies.json"
    path.write_text(json.dumps({"common_slugs": ["good", "bad/slug"]}), encoding="utf-8")
    monkeypatch.setattr(registry_module, "COMMON_COMPANIES_FILE", path)

    assert registry_module.load_common_companies() == ["good"]


def test_slugs_are_stripped_before_validation_and_rejects_logged_once(tmp_path: Path, monkeypatch, caplog) -> None:
    _write_roster(tmp_path, monkeypatch, {"greenhouse": [" acme ", "bad/slug"]})

    with caplog.at_level("WARNING"):
        first = registry_module.load_roster()
        registry_module.load_roster()

    assert first["greenhouse"] == ["acme"]
    assert caplog.text.count("invalid slug") == 1
