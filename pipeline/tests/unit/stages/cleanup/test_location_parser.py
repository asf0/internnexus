"""Unit tests for pipeline/stages/cleanup/location_parser.py."""

from unittest.mock import MagicMock, patch

import pytest

from pipeline.stages.cleanup.location.cache import ParsedLocation
from pipeline.stages.cleanup.location_parser import (
    _is_plain_remote,
    _parse_location_only,
)

_CACHE_TARGET = "pipeline.stages.cleanup.location_parser.get_location_cache"


@pytest.fixture
def mock_cache():
    cache = MagicMock()
    cache.get = MagicMock(return_value=None)
    cache.set = MagicMock(return_value=None)
    return cache


# ---------------------------------------------------------------------------
# _is_plain_remote
# ---------------------------------------------------------------------------

PLAIN_REMOTE = [
    "Remote", "remote", "REMOTE",
    "Work from home", "work from home", "WFH", "wfh",
    "Distributed", "distributed",
    "Virtual", "virtual",
    "Telecommute", "telecommute",
    "Anywhere", "anywhere",
    "  remote  ", "\tremote\t",
]

NOT_PLAIN_REMOTE = [
    "San Francisco", "New York", "London",
    "Remote - US", "Remote, USA",
]


@pytest.mark.parametrize("value", PLAIN_REMOTE)
def test_is_plain_remote_accepts(value):
    assert _is_plain_remote(value) is True


@pytest.mark.parametrize("value", NOT_PLAIN_REMOTE)
def test_is_plain_remote_rejects(value):
    assert _is_plain_remote(value) is False


# ---------------------------------------------------------------------------
# _parse_location_only
# ---------------------------------------------------------------------------

# (raw location, expected city, expected state, expected country)
# Covers all LOCATION_OVERRIDES keys plus unique non-golden inputs.
PARSE_CASES = [
    ("Remote", None, None, None),
    ("San Francisco, CA", "San Francisco", "California", "United States"),
    ("Mountain View", "Mountain View", None, "United States"),
    ("Singapore", "Singapore", None, "Singapore"),
    ("Belgrade", "Belgrade", None, "Serbia"),
    ("Mexico City", "Mexico City", None, "Mexico"),
    ("Vancouver", "Vancouver", None, "Canada"),
    ("NYC", "New York", "New York", "United States"),
    ("SF", "San Francisco", "California", "United States"),
    ("Amsterdam", "Amsterdam", None, "Netherlands"),
    ("Bengaluru", "Bengaluru", None, "India"),
    ("Dublin", "Dublin", None, "Ireland"),
    ("Barcelona", "Barcelona", None, "Spain"),
    ("Tel Aviv", "Tel Aviv", None, "Israel"),
    ("Sao Paulo", "Sao Paulo", None, "Brazil"),
    ("Montreal", "Montreal", None, "Canada"),
]


@pytest.mark.parametrize(
    ("raw", "city", "state", "country"),
    PARSE_CASES,
    ids=[case[0] for case in PARSE_CASES],
)
def test_parse_location_only(raw, city, state, country, mock_cache):
    with patch(_CACHE_TARGET, return_value=mock_cache):
        result = _parse_location_only(raw)

    assert result["city"] == city
    assert result["state"] == state
    assert result["country"] == country


def test_parse_returns_cached_result_without_rewriting(mock_cache):
    mock_cache.get = MagicMock(
        return_value=ParsedLocation(city="Cached City", state="Cached State", country="Cached Country")
    )

    with patch(_CACHE_TARGET, return_value=mock_cache):
        result = _parse_location_only("Any Location")

    assert result["city"] == "Cached City"
    assert result["state"] == "Cached State"
    assert result["country"] == "Cached Country"
    mock_cache.set.assert_not_called()


def test_parse_caches_result(mock_cache):
    with patch(_CACHE_TARGET, return_value=mock_cache):
        _parse_location_only("Seattle, WA")

    mock_cache.set.assert_called_once_with(
        "Seattle, WA",
        ParsedLocation(city="Seattle", state="Washington", country="United States", is_remote=False),
    )
