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

# Same words as _INTERN_TITLE_REGEX in backend/app/services/jobs/search.py.
_INTERN_RE = re.compile(r"\bintern(ship)?s?\b", re.IGNORECASE)
# "full-time", "Full Time", "full/part-time". Tighter than the backend's
# '%full%time%', which also accepts "Full Stack Engineer (Part-time)".
_FULL_TIME_RE = re.compile(r"\bfull[\W_]*(?:(?:or|and)?[\W_]*part[\W_]*)?time", re.IGNORECASE)
_PART_TIME_RE = re.compile(r"\bpart[\W_]*(?:(?:or|and)?[\W_]*full[\W_]*)?time", re.IGNORECASE)
# "Remote Sensing Scientist" is a field of work, not a work mode (the source
# adapters make the same exception).
_REMOTE_RE = re.compile(r"remote(?!\s+(?:sensing|control)\b)", re.IGNORECASE)


def job_type_from_title(title: str, stored: JobType | None) -> JobType | None:
    """An intern title wins over any stored type; the rest only fills a missing one."""
    if _INTERN_RE.search(title):
        return "internship"
    if stored is not None:
        return stored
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
    if _REMOTE_RE.search(text):
        return "remote"
    if "hybrid" in text:
        return "hybrid"
    if "on-site" in title.lower() or "in-office" in location.lower():
        return "on_site"
    return None
