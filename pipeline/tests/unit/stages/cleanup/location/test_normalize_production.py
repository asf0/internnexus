"""Location strings from production that the parser used to get wrong.

Taken from a sample of live jobs (Dec 2026). Each was misparsed before: a
country picked from a two-letter word inside the string, a country missing
from the country list, or an arrangement word kept as the city.
"""

from __future__ import annotations

import pytest

from pipeline.stages.cleanup.location_parser import _parse_location_only


def _parse(location: str) -> tuple[str | None, str | None, str | None]:
    final = _parse_location_only(location)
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
        # One remote segment names the country; several may disagree.
        ("Hybrid; Remote - US", (None, None, "United States")),
        ("Hybrid | Remote, US", (None, None, "United States")),
        ("Onsite; Remote - Canada", (None, None, "Canada")),
        ("US Remote; Anywhere", (None, None, "United States")),
        ("Remote - US; Remote - Canada", (None, None, None)),
        # Employment and office labels are not places.
        ("Remote | Full-time", (None, None, None)),
        ("Full-time | London, UK", ("London", None, "United Kingdom")),
        ("Fully Remote; Headquarters", (None, None, None)),
        ("HQ; Remote - US", (None, None, "United States")),
        ("Contract; Remote; Austin, TX", ("Austin", "Texas", "United States")),
        # Singapore is a city as well as a country.
        ("Singapore", ("Singapore", None, "Singapore")),
        ("Singapore, Singapore", ("Singapore", None, "Singapore")),
        ("Singapore; London", ("Singapore", None, "Singapore")),
        ("Singapore; Remote", ("Singapore", None, "Singapore")),
        ("Singapore - Orchard", ("Orchard", None, "Singapore")),
        ("Anywhere; Remote", (None, None, None)),
        # Another country's region code is not a US state or Canadian province.
        ("Milano, MI, Italy", ("Milano", None, "Italy")),  # was Michigan
        ("Florianópolis, SC, Brazil", ("Florianópolis", None, "Brazil")),  # was South Carolina
        ("Perth, WA, Australia", ("Perth", None, "Australia")),  # was Washington
        ("Perth, WA (Australia)", ("Perth", None, "Australia")),
        ("Catania, CT, Italy", ("Catania", None, "Italy")),  # was Connecticut
        ("Bogota, DC, Colombia", ("Bogota", None, "Colombia")),
        # ...but region names, and codes with no or a North American country, still parse.
        ("Milan, Lombardy, Italy", ("Milan", "Lombardy", "Italy")),
        ("Sydney, NSW, Australia", ("Sydney", "New South Wales", "Australia")),
        ("Vancouver, WA, USA", ("Vancouver", "Washington", "United States")),
        ("Vancouver, BC, Canada", ("Vancouver", "British Columbia", "Canada")),
        ("Bangalore, KA, India", ("Bangalore", "Karnataka", "India")),
        # A US or Canadian town sharing a foreign city's name keeps its state:
        # the country guessed from the city is not a country hint.
        ("London, ON", ("London", "Ontario", "Canada")),
        ("Paris, TX", ("Paris", "Texas", "United States")),
        ("Paris TX", ("Paris", "Texas", "United States")),
        ("Birmingham AL", ("Birmingham", "Alabama", "United States")),
        ("Vancouver, WA", ("Vancouver", "Washington", "United States")),
        ("Vancouver WA", ("Vancouver", "Washington", "United States")),
        # Without commas, a refused code must not turn the whole text into a city.
        ("Perth WA Australia", (None, None, "Australia")),
        ("Australia - WA - Perth", (None, None, "Australia")),
        ("Bangalore KA India", (None, "Karnataka", "India")),
        # "Lebanon" is the town here, not the country the code belongs to.
        ("Lebanon NH", ("Lebanon", "New Hampshire", "United States")),
        ("Peru IN", ("Peru", "Indiana", "United States")),
        ("Holland MI", ("Holland", "Michigan", "United States")),
        ("Panama City FL", ("Panama City", "Florida", "United States")),
        # ...but a country beside its own city or code is the country.
        ("Berlin Germany DE", ("Berlin Germany", None, "Germany")),
        ("Toronto Canada CA", ("Toronto Canada", None, "Canada")),
        ("Canada CA", (None, None, "Canada")),
        ("India IN", (None, None, "India")),
        ("Tel Aviv Israel IL", ("Tel Aviv Israel", None, "Israel")),
        ("Bogota Colombia CO", ("Bogota Colombia", None, "Colombia")),
        ("Panama City PA", ("Panama City", None, "Panama")),
        ("Perth Australia WA", ("Perth Australia", None, "Australia")),
        # Continents and non-city regions are not cities, whatever the state.
        ("Americas, New York", (None, "New York", "United States")),
        ("Greater Manchester, NH", (None, "New Hampshire", "United States")),
        # A country written first is not the city.
        ("Italy, Lombardy", (None, "Lombardy", "Italy")),
        ("Spain, Catalonia", (None, "Catalonia", "Spain")),
        # Real places the invalid-city patterns used to drop.
        ("Central Islip, NY", ("Central Islip", "New York", "United States")),
        ("Greater Noida, India", ("Greater Noida", None, "India")),
        ("Greater Noida, Uttar Pradesh, India", ("Greater Noida", "Uttar Pradesh", "India")),
        ("Anyang, South Korea", ("Anyang", None, "South Korea")),
        # Country-only aliases (B-0184) must normalize to country with city=None.
        ("Türkiye", (None, None, "Turkey")),
        ("Turkiye", (None, None, "Turkey")),
        ("The Netherlands", (None, None, "Netherlands")),
        ("Russian Federation", (None, None, "Russia")),
        ("Republic of Korea", (None, None, "South Korea")),
        ("Deutschland", (None, None, "Germany")),
        ("gb", (None, None, "United Kingdom")),
    ],
)
def test_production_location(location: str, expected) -> None:
    assert _parse(location) == expected
