"""Company registry used by ingestion."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from pipeline.infra.paths import PACKAGE_DATA_DIR, company_roster_dir

logger = logging.getLogger(__name__)

#: Curated per-ATS slug roster, maintained by hand and mounted from a
#: persistent volume in deployments. The path and filename are historical --
#: this file was originally produced by a company-discovery step that has since
#: been retired -- and are deliberately unchanged so existing deployments keep
#: resolving it. It is the *only* source of Ashby slugs beyond the small
#: hardcoded ASHBY_KNOWN_SLUGS list, so losing it silently shrinks ingestion.
ROSTER_FILE = company_roster_dir() / "discovered_companies.json"
COMMON_COMPANIES_FILE = PACKAGE_DATA_DIR / "companies.json"


#: Characters a board slug may contain. Slugs are interpolated into request URLs,
#: so anything else (``/``, ``?``, ``#``, ``@``, whitespace, ...) could redirect a
#: request to another path or host.
SLUG_PATTERN = re.compile(r"[A-Za-z0-9._-]+")
#: Recruitee puts the slug in the hostname (``{slug}.recruitee.com``), where a dot
#: would address a different host and an underscore is not valid.
HOST_LABEL_SLUG_PATTERN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?")
_HOST_LABEL_SOURCES = frozenset({"recruitee"})
_MAX_LOGGED_REJECTS = 5


def is_valid_slug(slug: object, *, host_label: bool = False) -> bool:
    """Whether ``slug`` is safe to put in a request URL (see :data:`SLUG_PATTERN`)."""
    if not isinstance(slug, str):
        return False
    pattern = HOST_LABEL_SLUG_PATTERN if host_label else SLUG_PATTERN
    # Only dots would be a path segment that climbs out of the board path ("..").
    return pattern.fullmatch(slug) is not None and bool(slug.strip("."))


_logged_rejects: set[tuple[str, tuple[str, ...]]] = set()


def _valid_slugs(roster_key: str, values: list[Any]) -> list[Any]:
    """Strip, then drop (and log once) entries that are not safe slugs; the rest keep their order."""
    host_label = roster_key in _HOST_LABEL_SOURCES
    stripped = [value.strip() if isinstance(value, str) else value for value in values]
    kept = [value for value in stripped if is_valid_slug(value, host_label=host_label)]
    if len(kept) != len(stripped):
        rejected = [value for value in stripped if not is_valid_slug(value, host_label=host_label)]
        samples = tuple(repr(value)[:60] for value in rejected[:_MAX_LOGGED_REJECTS])
        # The roster is loaded several times per run; say it once.
        if (roster_key, samples) not in _logged_rejects:
            _logged_rejects.add((roster_key, samples))
            logger.warning(
                "Skipping %d invalid slug(s) in roster %r (allowed: letters, digits, '.', '_', '-'): %s%s",
                len(rejected),
                roster_key,
                ", ".join(samples),
                ", ..." if len(rejected) > _MAX_LOGGED_REJECTS else "",
            )
    return kept


def _sanitized(data: dict[str, Any]) -> dict[str, Any]:
    return {key: _valid_slugs(key, value) if isinstance(value, list) else value for key, value in data.items()}


def load_roster() -> dict[str, list[str]]:
    """Load the curated per-ATS company slug roster.

    Returns:
        Dict mapping ATS platform names to lists of company slugs.
    """
    if ROSTER_FILE.exists():
        try:
            with open(ROSTER_FILE) as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return _sanitized(data)
        except (OSError, json.JSONDecodeError, AttributeError) as e:
            logger.warning(f"Could not load company roster: {e}")
    return {"greenhouse": [], "lever": [], "ashby": []}


def load_common_companies() -> list[str]:
    """Load common company slugs (companies not in discovered)."""
    if COMMON_COMPANIES_FILE.exists():
        try:
            with open(COMMON_COMPANIES_FILE) as f:
                data = json.load(f)
                common = data.get("common_slugs", [])
                return _valid_slugs("common_slugs", common) if isinstance(common, list) else []
        except (OSError, json.JSONDecodeError, AttributeError) as e:
            logger.warning(f"Could not load common companies: {e}")
    return []


def get_greenhouse_slugs() -> list[str]:
    """Get Greenhouse slugs."""
    discovered = load_roster().get("greenhouse", [])
    common = load_common_companies()
    return sorted(set(discovered + common))


def get_lever_slugs() -> list[str]:
    """Get Lever slugs served by the US API.

    Excludes anything listed under ``lever_eu``: an explicit EU entry wins over
    both the curated US list and the guessed common slugs, since a board lives
    in exactly one Lever data centre and is fetched once per run.
    """
    roster = load_roster()
    eu = {slug.lower() for slug in roster.get("lever_eu", []) if isinstance(slug, str)}
    discovered = roster.get("lever", [])
    overlap = sorted(slug for slug in discovered if slug.lower() in eu)
    if overlap:
        logger.warning("Lever slugs listed under both lever and lever_eu, using EU: %s", ", ".join(overlap))
    common = load_common_companies()
    return sorted({slug for slug in discovered + common if slug.lower() not in eu})


def get_lever_eu_slugs() -> list[str]:
    """Get Lever slugs hosted in Lever's EU data centre (``jobs.eu.lever.co``).

    These boards 404 on the US API, so they live under their own roster key and
    are removed from ``get_lever_slugs``. Case variants collapse to one entry.
    """
    return get_roster_slugs("lever_eu")


def get_roster_slugs(roster_key: str) -> list[str]:
    """Get a source's slugs straight from its roster key, without common slugs.

    Used for sources added after the original three. Like Ashby, their board
    slugs rarely match generic company names, so the shared common-slug list
    would only add 404s. Case variants collapse to one entry.
    """
    unique: dict[str, str] = {}
    for slug in load_roster().get(roster_key, []):
        if isinstance(slug, str) and slug.strip():
            unique.setdefault(slug.strip().lower(), slug.strip())
    return sorted(unique.values())


def get_ashby_slugs() -> list[str]:
    """Get Ashby slugs.

    Generic company names produce many false 404s on Ashby because Ashby board
    slugs are usually discovered-specific and do not match public company names.
    """
    discovered = load_roster().get("ashby", [])
    try:
        from pipeline.stages.ingest.sources.ashby import ASHBY_KNOWN_SLUGS
    except ImportError as exc:
        logger.warning("Could not load known Ashby slugs: %s", exc)
        known = []
    else:
        known = ASHBY_KNOWN_SLUGS
    return sorted(set(discovered + known))
