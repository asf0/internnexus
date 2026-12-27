"""Facet counts and the country/state/city hierarchy for a match session."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from app.schemas.matching import FacetItem, LocationFacetItem, MatchFacetsResponse, MatchResult


def _count_facets(values: Iterable[str]) -> list[FacetItem]:
    return [FacetItem(value=value, label=value, count=count) for value, count in Counter(values).most_common()]


def calculate_facets(matches: list[MatchResult]) -> MatchFacetsResponse:
    """Calculate facet values and counts from a list of matches.

    Args:
        matches: List of MatchResult objects to analyze

    Returns:
        MatchFacetsResponse with companies, categories, job_types, work_modes, and locations
    """
    return MatchFacetsResponse(
        companies=_count_facets(match.company for match in matches),
        categories=_count_facets(match.job_category for match in matches if match.job_category),
        job_types=_count_facets(match.job_type for match in matches if match.job_type),
        work_modes=_count_facets(match.work_mode for match in matches if match.work_mode),
        locations=build_location_hierarchy(matches),
        total_matches=len(matches),
    )


def build_location_hierarchy(matches: list[MatchResult]) -> list[LocationFacetItem]:
    """Build location hierarchy from match location data.

    Args:
        matches: List of MatchResult objects

    Returns:
        Hierarchical list of LocationFacetItem objects
    """
    # Track counts per location path
    country_counts: dict[str, int] = {}
    state_counts: dict[tuple[str, str], int] = {}  # (country, state) -> count
    city_counts: dict[tuple[str, str | None, str], int] = {}  # (country, state, city) -> count

    for match in matches:
        country = match.country
        state = match.state
        city = match.city

        if country:
            country_counts[country] = country_counts.get(country, 0) + 1

        if country and state:
            state_key = (country, state)
            state_counts[state_key] = state_counts.get(state_key, 0) + 1

        if country and city:
            city_key = (country, state, city)
            city_counts[city_key] = city_counts.get(city_key, 0) + 1

    # Build hierarchy
    locations: list[LocationFacetItem] = []

    for country, country_count in sorted(country_counts.items(), key=lambda x: x[1], reverse=True):
        # Get states for this country
        country_states = [(state, count) for (c, state), count in state_counts.items() if c == country]

        state_items: list[LocationFacetItem] = []
        for state, state_count in sorted(country_states, key=lambda x: x[1], reverse=True):
            # Get cities for this state
            state_cities = [(city, count) for (c, s, city), count in city_counts.items() if c == country and s == state]

            city_items: list[LocationFacetItem] = []
            for city, city_count in sorted(state_cities, key=lambda x: x[1], reverse=True):
                city_items.append(
                    LocationFacetItem(
                        value=city,
                        label=city,
                        count=city_count,
                        type="city",
                        country=country,
                        state=state,
                        children=None,
                    )
                )

            state_items.append(
                LocationFacetItem(
                    value=state,
                    label=state,
                    count=state_count,
                    type="state",
                    country=country,
                    state=state,
                    children=city_items if city_items else None,
                )
            )

        # Include cities without a state (e.g. London, Paris, Singapore).
        stateless_cities = [
            (city, count) for (c, s, city), count in city_counts.items() if c == country and s is None
        ]
        stateless_city_items: list[LocationFacetItem] = [
            LocationFacetItem(
                value=city,
                label=city,
                count=city_count,
                type="city",
                country=country,
                state=None,
                children=None,
            )
            for city, city_count in sorted(stateless_cities, key=lambda x: x[1], reverse=True)
        ]

        children = [*state_items, *stateless_city_items]
        locations.append(
            LocationFacetItem(
                value=country,
                label=country,
                count=country_count,
                type="country",
                country=country,
                state=None,
                children=children if children else None,
            )
        )

    return locations
