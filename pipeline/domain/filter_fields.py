"""Job type and work mode implied by a posting's title and location.

The jobs toolbar filters on ``job_type`` and ``work_mode``. Many boards send
neither and say "Intern" or "Remote" in the title instead, so the backend's
query also matches the text, which no index can serve. These rules put the
answer in the columns: ingest applies them to every row it writes
(``build_job_rows``) and cleanup to rows stored earlier, so the two always
agree and never undo each other.
"""

from __future__ import annotations

import re

from pipeline.domain.schemas import JobType, WorkMode

# The one definition of "the title says intern" in the pipeline; the source
# adapters import it. A word match ("_" separates words here): as a substring
# "intern" also hits "International", "Internal" and "Internist". The backend's
# filter (_INTERN_TITLE_REGEX in backend/app/services/jobs/search.py) looks for
# the same words, but counts "_" as a letter and so misses "intern_2027".
INTERN_RE = re.compile(r"(?<![^\W_])intern(?:ship)?s?(?![^\W_])", re.IGNORECASE)

#: Dutch and German titles in which a bare "intern" means "internal", not a
#: trainee: "Intern Accountmanager", "Vertriebsmitarbeiter intern". Only clear
#: job nouns of those languages count, and never beside a trainee word. Written
#: so PostgreSQL (``~*``) reads it the same way.
INTERNAL_ROLE_TITLE_PATTERN = (
    r"^(?!.*(internship|praktik|stage|stagiair|student))"
    r".*(medewerk(st)?er|mitarbeiter|begeleider|accountmanager|verkoper|adviseur|sachbearbeiter)(in|innen|s)?(?![a-z])"
)
_INTERNAL_ROLE_TITLE_RE = re.compile(INTERNAL_ROLE_TITLE_PATTERN, re.IGNORECASE)

# "full-time", "Full Time", "full/part-time". Tighter than the backend's
# '%full%time%', which also accepts "Full Stack Engineer (Part-time)".
_FULL_TIME_RE = re.compile(r"\bfull[\W_]*(?:(?:or|and)?[\W_]*part[\W_]*)?time", re.IGNORECASE)
_PART_TIME_RE = re.compile(r"\bpart[\W_]*(?:(?:or|and)?[\W_]*full[\W_]*)?time", re.IGNORECASE)
# "Remote Sensing Scientist" is a field of work, not a work mode (the source
# adapters share this rule). "_" separates words here.
_WORD_START = r"(?<![^\W_])"
_WORD_END = r"(?![^\W_])"
REMOTE_RE = re.compile(
    rf"{_WORD_START}remote(?:ly)?{_WORD_END}(?!\s+(?:sensing|control){_WORD_END})",
    re.IGNORECASE,
)
_ON_SITE_MARKERS = ("on-site", "onsite", "in-office", "inoffice")


def apply_intern_title(title: str, stored: JobType | None) -> JobType | None:
    """``stored``, unless the title says the job is an internship.

    An intern title wins, because ATSs commonly label internships "Full-time".
    Titles about internships ("Internship Program Manager") count too, as they
    do in the backend's filter. Where "intern" means "internal"
    (``INTERNAL_ROLE_TITLE_PATTERN``) it only fills a missing type.
    """
    if INTERN_RE.search(title) and (stored is None or not _INTERNAL_ROLE_TITLE_RE.search(title)):
        return "internship"
    return stored


def job_type_from_title(title: str, stored: JobType | None) -> JobType | None:
    """``apply_intern_title``, then the rest of the title if the type is still missing."""
    job_type = apply_intern_title(title, stored)
    if job_type is not None:
        return job_type
    if _FULL_TIME_RE.search(title):
        return "full_time"
    if _PART_TIME_RE.search(title):
        return "part_time"
    return None


def work_mode_from_text(title: str, location: str, stored: WorkMode | None) -> WorkMode | None:
    """Fill a missing work mode, in the source adapters' order: remote, hybrid, on-site."""
    if stored is not None:
        return stored
    text = f"{title}\n{location}".lower()
    if REMOTE_RE.search(text):
        return "remote"
    if "hybrid" in text:
        return "hybrid"
    if any(marker in text for marker in _ON_SITE_MARKERS):
        return "on_site"
    return None
