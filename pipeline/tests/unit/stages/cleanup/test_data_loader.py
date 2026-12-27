"""Tests for cleanup/data/loader.py — validated JSON loader for cleanup lookup data."""

from __future__ import annotations

import json

import pytest

from pipeline.stages.cleanup import location_parser as parser_mod
from pipeline.stages.cleanup.data import loader as loader_mod


def test_committed_cleanup_data_wired_into_parser():
    assert parser_mod.PLAIN_REMOTE_PATTERNS == loader_mod._PATTERNS
    assert parser_mod.LOCATION_OVERRIDES == loader_mod._OVERRIDES
    assert len(loader_mod._PATTERNS) >= 10
    assert r"^remote$" in loader_mod._PATTERNS
    assert loader_mod._OVERRIDES["nyc"] == {"city": "New York", "state": "New York", "country": "United States"}
    assert loader_mod._OVERRIDES["sf"] == {"city": "San Francisco", "state": "California", "country": "United States"}
    assert loader_mod._OVERRIDES["vancouver"] == {"city": "Vancouver", "state": None, "country": "Canada"}


def test_rejects_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        loader_mod._load_from_path(tmp_path / "nope.json")


# (case id, file contents, expected exception, message fragment)
MALFORMED = [
    ("malformed_json", "not json", json.JSONDecodeError, ""),
    ("non_dict_top_level", "[1, 2, 3]", ValueError, "must be a dict"),
    ("missing_patterns_key", '{"location_overrides": {}}', ValueError, "plain_remote_patterns"),
    ("missing_overrides_key", '{"plain_remote_patterns": []}', ValueError, "location_overrides"),
    (
        "patterns_not_list",
        '{"plain_remote_patterns": "not a list", "location_overrides": {}}',
        ValueError,
        "plain_remote_patterns",
    ),
    (
        "overrides_not_dict",
        '{"plain_remote_patterns": [], "location_overrides": "not a dict"}',
        ValueError,
        "location_overrides",
    ),
    (
        "invalid_regex",
        '{"plain_remote_patterns": ["^remote$", "[invalid"], "location_overrides": {}}',
        ValueError,
        "Invalid regex",
    ),
    ("pattern_not_string", '{"plain_remote_patterns": [42], "location_overrides": {}}', ValueError, "must be a string"),
    (
        "override_not_dict",
        '{"plain_remote_patterns": [], "location_overrides": {"bad": "not a dict"}}',
        ValueError,
        "must be a dict",
    ),
    (
        "override_missing_fields",
        '{"plain_remote_patterns": [], "location_overrides": {"bad": {"city": "X"}}}',
        ValueError,
        "missing fields",
    ),
    (
        "override_extra_fields",
        '{"plain_remote_patterns": [], "location_overrides": '
        '{"bad": {"city": "X", "state": null, "country": null, "extra": 1}}}',
        ValueError,
        "unexpected fields",
    ),
    (
        "override_wrong_field_type",
        '{"plain_remote_patterns": [], "location_overrides": '
        '{"bad": {"city": 123, "state": null, "country": null}}}',
        ValueError,
        "must be string or null",
    ),
]


@pytest.mark.parametrize(
    ("contents", "exc_type", "match"),
    [(c, e, m) for _id, c, e, m in MALFORMED],
    ids=[case[0] for case in MALFORMED],
)
def test_loader_rejects_malformed(tmp_path, contents, exc_type, match):
    bad = tmp_path / "bad.json"
    bad.write_text(contents)
    with pytest.raises(exc_type, match=match or None):
        loader_mod._load_from_path(bad)
