from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import urlsplit
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator


JobSource = Literal["greenhouse", "lever", "ashby", "recruitee", "workable", "rippling", "smartrecruiters", "manual"]
JobType = Literal["internship", "full_time", "part_time"]
WorkMode = Literal["remote", "hybrid", "on_site"]


_APPLY_URL_SCHEMES = frozenset({"http", "https"})

_LONE_SURROGATES = re.compile(r"[\ud800-\udfff]")


def strip_lone_surrogates(text: str) -> str:
    """Drop unpaired UTF-16 surrogates (e.g. from a JSON ``"\\ud83d"`` escape).

    ``json`` joins valid surrogate pairs into one code point, so any surrogate
    left in a ``str`` is lone. It cannot be encoded as UTF-8, which would make
    snapshot hashing and asyncpg both raise ``UnicodeEncodeError``.
    """
    return _LONE_SURROGATES.sub("", text)


class JobSchema(BaseModel):
    """Normalised job posting schema — fields persisted to the jobs table."""

    model_config = ConfigDict(extra="ignore")

    source: JobSource
    title: str
    company: str
    location: str
    city: str | None = None
    state: str | None = None
    country: str | None = None
    apply_url: str
    description_text: str
    posted_at: datetime | None = None
    job_category: str | None = None
    job_type: JobType | None = None
    work_mode: WorkMode | None = None
    description_embedding: list[float] | None = None

    @field_validator(
        "title", "company", "location", "city", "state", "country", "apply_url", "description_text", mode="before"
    )
    @classmethod
    def drop_lone_surrogates(cls, value: object) -> object:
        return strip_lone_surrogates(value) if isinstance(value, str) else value

    @field_validator("apply_url")
    @classmethod
    def require_apply_url(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("apply_url must not be empty")
        # The frontend renders this as a link: a javascript:, data: or file: URL
        # from a hostile or compromised board would run in a visitor's browser.
        parts = urlsplit(normalized)
        if parts.scheme.lower() not in _APPLY_URL_SCHEMES or not parts.netloc:
            raise ValueError("apply_url must be an http(s) URL")
        return normalized
