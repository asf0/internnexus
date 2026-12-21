"""Location strings from production that the parser used to get wrong.

Taken from a sample of live jobs (Dec 2026). Each was misparsed before: a
country picked from a two-letter word inside the string, a country missing
from the country list, or an arrangement word kept as the city.
"""

from __future__ import annotations

import pytest

from pipeline.stages.cleanup.location_parser import _parse_location_only
from pipeline.stages.cleanup.metadata import _merge_location_results


def _parse(location: str) -> tuple[str | None, str | None, str | None]:
    final, _ = _merge_location_results(location, dict(_parse_location_only(location)))
    return final["city"], final["state"], final["country"]


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        # Two-letter state codes are not countries.
        ("Chicago, IL", ("Chicago", "Illinois", "United States")),  # was Israel
        ("Denver, CO", ("Denver", "Colorado", "United States")),  # was Colombia
        ("Indianapolis, IN", ("Indianapolis", "Indiana", "United States")),  # was India
        ("New York, NY; San Francisco, CA", ("New York", "New York", "United States")),  # was Canada
        ("Wilmington, DE", ("Wilmington", "Delaware", "United States")),
        # Unknown towns before a state code are US towns: every such ", IL"
        # location in production (about 1,600 jobs) was in Illinois.
        ("Schaumburg, IL", ("Schaumburg", "Illinois", "United States")),
        ("Plainfield, IN", ("Plainfield", "Indiana", "United States")),
        ("Hawthorne, CA", ("Hawthorne", "California", "United States")),
        # ...unless the city says otherwise.
        ("Haifa, IL", ("Haifa", None, "Israel")),
        ("Bonn, DE", ("Bonn", None, "Germany")),
        ("Kochi, IN", ("Kochi", None, "India")),
        ("Utrecht, NL", ("Utrecht", None, "Netherlands")),
        ("Lima, PE", ("Lima", None, "Peru")),
        ("Boise, ID", ("Boise", "Idaho", "United States")),  # was Indonesia
        ("Allentown, PA", ("Allentown", "Pennsylvania", "United States")),  # was Panama
        ("Bangalore, IN", ("Bangalore", None, "India")),
        ("Berlin, DE", ("Berlin", None, "Germany")),
        ("Amsterdam, NL", ("Amsterdam", None, "Netherlands")),
        ("Chennai, TN", ("Chennai", "Tamil Nadu", "India")),
        # Two-letter words inside names are not countries.
        ("Ciudad de México", (None, "Ciudad De México", "Mexico")),  # was Germany
        ("To Be Determined", ("To Be Determined", None, None)),  # was Belgium
        ("Mexico City, Mexico", ("Mexico City", None, "Mexico")),  # was United States
        # Countries missing from the old pattern list, and local-language names.
        ("Utrecht, Utrecht, Nederland", ("Utrecht", None, "Netherlands")),
        ("Heidelberg, Baden-Württemberg, Deutschland", ("Heidelberg", None, "Germany")),
        ("Sofia, Sofia City Province, Bulgaria", ("Sofia", None, "Bulgaria")),
        ("Beirut, Beirut Governorate, Lebanon", ("Beirut", None, "Lebanon")),
        ("Riga, Latvia", ("Riga", None, "Latvia")),
        ("St Peter Port, , Guernsey", ("St Peter Port", None, "Guernsey")),
        ("Japan, Tokyo", (None, None, "Japan")),
        # Cities named after a state or country keep their name.
        ("Washington, DC", ("Washington", "District of Columbia", "United States")),
        ("Lebanon, NH", ("Lebanon", "New Hampshire", "United States")),
        ("Victoria, BC", ("Victoria", "British Columbia", "Canada")),
        ("Albuquerque, New Mexico", ("Albuquerque", "New Mexico", "United States")),
        ("Sydney, New South Wales, Australia", ("Sydney", "New South Wales", "Australia")),
        # "City"/"Town" are part of real names.
        ("Redwood City, CA", ("Redwood City", "California", "United States")),
        ("Kansas City, MO", ("Kansas City", "Missouri", "United States")),
        ("Jersey City, NJ", ("Jersey City", "New Jersey", "United States")),
        ("Cape Town, South Africa", ("Cape Town", None, "South Africa")),
        # Work-arrangement words are not places.
        ("Homeoffice", (None, None, None)),
        ("Werken op afstand", (None, None, None)),
        ("On Site, Palo Alto, California", ("Palo Alto", "California", "United States")),
        ("Hybrid - Berlin", ("Berlin", None, "Germany")),
        ("Berlin, Germany (Hybrid)", ("Berlin", None, "Germany")),
        ("Hybrid | London", ("London", None, "United Kingdom")),
        # A remote segment does not hide the real places listed beside it.
        ("San Francisco, CA; New York, NY; Remote", ("San Francisco", "California", "United States")),
        ("London, UK | Remote", ("London", None, "United Kingdom")),
        ("Toronto, ON, Canada; Remote", ("Toronto", "Ontario", "Canada")),
        ("Remote - US; New York, NY", ("New York", "New York", "United States")),
        ("Remote, US | New York, NY", ("New York", "New York", "United States")),
        ("US Remote; London, UK", ("London", None, "United Kingdom")),
        ("Remote; London, UK", ("London", None, "United Kingdom")),
        ("Hybrid | London | Remote", ("London", None, "United Kingdom")),
        ("NYC | Remote", ("New York", "New York", "United States")),
        ("Remote; Remote - US", (None, None, None)),
        ("Hybrid; Remote", (None, None, None)),
        ("Anywhere; Remote", (None, None, None)),
    ],
)
def test_production_location(location: str, expected) -> None:
    assert _parse(location) == expected
