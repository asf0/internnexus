"""Unit tests for the focused location parser submodules."""

from __future__ import annotations

from pipeline.stages.cleanup.location.city_parser import extract_city_from_street_address
from pipeline.stages.cleanup.location.normalize import normalize_location
from pipeline.stages.cleanup.location.state_parser import extract_state, infer_country_from_state


class TestExtractState:
    def test_us_state_abbreviation(self) -> None:
        assert extract_state("Austin, TX") == "Texas"

    def test_canadian_province_abbreviation(self) -> None:
        assert extract_state("Toronto, ON") == "Ontario"

    def test_us_state_full_name(self) -> None:
        assert extract_state("California") == "California"

    def test_german_state_full_name(self) -> None:
        assert extract_state("Bavaria") == "Bavaria"

    def test_special_state_mapping(self) -> None:
        assert extract_state("NSW") == "New South Wales"

    def test_strips_zip_code(self) -> None:
        assert extract_state("Austin, TX 78701") == "Texas"

    def test_rejects_country_names(self) -> None:
        assert extract_state("Germany") is None

    def test_returns_none_for_empty(self) -> None:
        assert extract_state("") is None


class TestInferCountryFromState:
    def test_us_state(self) -> None:
        assert infer_country_from_state("California") == "United States"

    def test_canadian_province(self) -> None:
        assert infer_country_from_state("Ontario") == "Canada"

    def test_german_state(self) -> None:
        assert infer_country_from_state("Bavaria") == "Germany"

    def test_none_returns_none(self) -> None:
        assert infer_country_from_state(None) is None


class TestNormalizeLocation:
    def test_trailing_remote_indicator(self) -> None:
        # Trailing "(Remote)" is not in the remote keyword list, so it stays in the
        # last comma-split segment and is treated as a fake city indicator.
        assert normalize_location("Austin, TX (Remote)") == {
            "full": "Austin, Texas, United States",
            "city": "Austin",
            "state": "Texas",
            "country": "United States",
            "all_cities": "Austin",
            "is_remote": False,
            "is_multi_location": False,
        }

    def test_two_different_us_states_returns_country_only(self) -> None:
        assert normalize_location("California, Washington") == {
            "full": "United States",
            "city": None,
            "state": None,
            "country": "United States",
            "all_cities": None,
            "is_remote": False,
            "is_multi_location": False,
        }


class TestStreetTypeBldg:
    """PR5 regression — bldv→bldg typo fix."""

    def test_street_type_bldg_recognized(self) -> None:
        assert extract_city_from_street_address("123 Main Bldg Springfield") == "Springfield"
