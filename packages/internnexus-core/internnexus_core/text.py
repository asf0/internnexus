"""Text processing utilities."""

from __future__ import annotations

import hashlib
import html
import re
from urllib.parse import urlsplit

_CONTROL_CHARS = re.compile(r"[\x00\x01-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INLINE_STYLE = re.compile(r' style="[^"]*"')
_HTTP_URL_SCHEMES = frozenset({"http", "https"})


def validate_http_url(value: str, *, field_name: str = "URL") -> str:
    """Strip and validate that ``value`` is a non-empty http(s) URL with a host.

    Rejects non-web schemes such as ``javascript:``, ``data:``, or ``file:``
    as well as scheme-relative or hostless URLs.
    """
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} must not be empty")
    parts = urlsplit(normalized)
    if parts.scheme.lower() not in _HTTP_URL_SCHEMES or not parts.netloc:
        raise ValueError(f"{field_name} must be an http or https URL")
    return normalized


def clean_job_description(text: str) -> str:
    """Decode entities, drop inline styles, and strip control chars.

    Shared by persistence and snapshot hashing so the two never drift.
    """
    if not text:
        return text
    return strip_control_chars(_INLINE_STYLE.sub("", html.unescape(text))) or ""


def strip_control_chars(text: str | None) -> str | None:
    """Remove NUL and other non-printable C0 control chars (keeps \\n, \\r, \\t).

    PostgreSQL text columns reject 0x00 outright; the remaining C0 controls
    are junk in job text.
    """
    if text is None:
        return None
    return _CONTROL_CHARS.sub("", text)


def _strip_tags(text: str) -> str:
    """Replace each ``<...>`` tag with a space, in linear time.

    Equivalent to ``re.sub(r"<[^>]+>", " ", text)``, which is quadratic on
    text holding many ``<`` and no ``>`` (every ``<`` rescans to the end):
    a 1 MB resume of ``<`` characters blocked the event loop for minutes.
    Output must stay byte-identical to that regex, because job embedding
    hashes are computed from the cleaned text.
    """
    if "<" not in text:
        return text
    parts: list[str] = []
    pos = 0
    while True:
        start = text.find("<", pos)
        if start == -1:
            break
        end = text.find(">", start + 1)
        if end == -1:
            # No closing bracket anywhere ahead: nothing later can match either.
            break
        if end == start + 1:
            # "<>" is not a tag (the regex needs at least one character inside).
            parts.append(text[pos : start + 1])
            pos = start + 1
            continue
        parts.append(text[pos:start])
        parts.append(" ")
        pos = end + 1
    parts.append(text[pos:])
    return "".join(parts)


def clean_text_for_embedding(
    text: str,
    max_chars_ascii: int = 6000,
    max_chars_unicode: int = 2000,
) -> str:
    """Clean and truncate text for embedding.

    Removes HTML tags, HTML entities, and normalizes whitespace.
    Uses higher limit for ASCII text (English) and lower limit for
    non-ASCII text (Japanese, Chinese, etc.) which uses more tokens per char.

    Args:
        text: Raw text to clean
        max_chars_ascii: Maximum characters for mostly-ASCII text
        max_chars_unicode: Maximum characters for mostly-Unicode text

    Returns:
        Cleaned and truncated text
    """
    if not text:
        return ""

    # Remove HTML tags
    text = _strip_tags(text)
    # Remove HTML entities
    text = re.sub(r"&[a-zA-Z]+;", " ", text)
    # Remove markdown code fence markers while keeping code content
    text = re.sub(r"```[a-zA-Z0-9_+-]*", " ", text)
    # Normalize whitespace
    text = re.sub(r"\s+", " ", text).strip()

    # Determine text type and apply appropriate limit
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    is_mostly_ascii = len(text) == 0 or (ascii_chars / len(text)) > 0.8

    max_chars = max_chars_ascii if is_mostly_ascii else max_chars_unicode

    return text[:max_chars]


def job_embedding_text(title: str | None, description: str | None) -> str:
    """Return the raw text a job is embedded from: its title, then its description.

    The title is the strongest signal of what a job is; embedding the
    description alone ranked same-function jobs measurably worse. The
    pipeline's embed step and its upsert change detection both call this, so
    the stored embedding_input_hash always describes the text actually sent.
    """
    title = (title or "").strip()
    description = description or ""
    return f"{title}\n\n{description}" if title else description


def embedding_input_hash(text: str) -> str:
    """Return a stable digest of the exact text sent to the embedding provider."""
    cleaned = clean_text_for_embedding(text)
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
