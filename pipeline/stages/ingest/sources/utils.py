"""Shared utilities for ATS API clients."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Literal


# Word matches ("_" separates words here): "intern" as a substring also hits
# "International", "Internal" and "Internist"; "remote" also hits "Remote Sensing Scientist".
_WORD_START = r"(?<![^\W_])"
_WORD_END = r"(?![^\W_])"
_INTERN_RE = re.compile(rf"{_WORD_START}interns?(?:hips?)?{_WORD_END}")
_REMOTE_RE = re.compile(rf"{_WORD_START}remote(?:ly)?{_WORD_END}(?!\s+(?:sensing|control){_WORD_END})")


def parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_unix_timestamp(value: int | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    except TypeError, ValueError, OSError:
        return None


def parse_job_type(value: str | None) -> Literal["internship", "full_time", "part_time"] | None:
    if not value:
        return None
    value_lower = value.lower().strip()
    if _INTERN_RE.search(value_lower):
        return "internship"
    if "part" in value_lower and "time" in value_lower:
        return "part_time"
    if "full" in value_lower and "time" in value_lower:
        return "full_time"
    if value_lower in ("full-time", "fulltime", "permanent"):
        return "full_time"
    if value_lower in ("part-time", "parttime"):
        return "part_time"
    return None


def parse_work_mode(value: str | None) -> Literal["remote", "hybrid", "on_site"] | None:
    if not value:
        return None
    value_lower = value.lower().strip()
    if _REMOTE_RE.search(value_lower):
        return "remote"
    if "hybrid" in value_lower:
        return "hybrid"
    if any(p in value_lower for p in ["on-site", "onsite", "in-office", "inoffice"]):
        return "on_site"
    return None


def detect_job_type_from_title(
    title: str,
) -> Literal["internship", "full_time", "part_time"] | None:
    if not title:
        return None
    title_lower = title.lower()
    if _INTERN_RE.search(title_lower):
        return "internship"
    if re.search(r"part[\s-]?time", title_lower):
        return "part_time"
    return None


#: Dutch and German titles in which a bare "intern" means "internal", not a
#: trainee: "Intern Accountmanager", "Vertriebsmitarbeiter intern". Only clear
#: job nouns of those languages count, and never beside a trainee word. Written
#: so PostgreSQL (``~*``) reads it the same way.
INTERNAL_ROLE_TITLE_PATTERN = (
    r"^(?!.*(internship|praktik|stage|stagiair|student))"
    r".*(medewerk(st)?er|mitarbeiter|begeleider|accountmanager|verkoper|adviseur|sachbearbeiter)(in|innen|s)?(?![a-z])"
)
_INTERNAL_ROLE_TITLE_RE = re.compile(INTERNAL_ROLE_TITLE_PATTERN, re.IGNORECASE)


def resolve_job_type(
    title: str, employment: str | None = None
) -> Literal["internship", "full_time", "part_time"] | None:
    """Job type of a posting from its title and the ATS employment field.

    An intern title wins, because ATSs commonly label internships "Full-time".
    Otherwise the field decides, then the rest of the title. Titles about
    internships ("Internship Program Manager") match too, as they do in the
    backend's internship filter (``_INTERN_TITLE_REGEX``). Where "intern" means
    "internal" (``INTERNAL_ROLE_TITLE_PATTERN``) the field goes first.
    """
    title_type = detect_job_type_from_title(title)
    if title_type == "internship" and not _INTERNAL_ROLE_TITLE_RE.search(title):
        return title_type
    return parse_job_type(employment) or title_type


def detect_work_mode_from_text(title: str, location: str) -> Literal["remote", "hybrid", "on_site"] | None:
    combined = f"{title} {location}".lower()
    if _REMOTE_RE.search(combined):
        return "remote"
    if "hybrid" in combined:
        return "hybrid"
    if any(p in combined for p in ["on-site", "onsite", "in-office"]):
        return "on_site"
    return None


def join_location(*parts: str | None) -> str:
    """Join non-empty location parts with ", " (e.g. city, region, country)."""
    return ", ".join(part.strip() for part in parts if part and part.strip())
