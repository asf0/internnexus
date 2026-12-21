"""Persistent ETag and raw-body hash cache for single-request ATS boards.

Single-request providers (Greenhouse, Lever, Ashby, Recruitee, Workable) serve
a board's full job list in one HTTP GET. Roughly 70% of boards are unchanged
between runs. Caching ``(etag, body_sha256, board_hash, job_count)`` for
DB-verified *settled* boards lets the fetcher:

1. Send ``If-None-Match`` and short-circuit on HTTP ``304 Not Modified``
   (zero body download, zero JSON decode, zero Pydantic/HTML/hash work).
2. Compare ``sha256(response.content)`` on HTTP ``200`` and short-circuit
   before JSON decoding when the bytes are identical.

Safety: before a run starts, every cached entry is filtered against the live
DB ``job_board_snapshots`` table (excluding any board with pending or carried
memberships), so stale cache files, DB restores, and two-strike boards always
fall back to full parsing.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pydantic_core

from pipeline.infra.paths import board_response_cache_path

logger = logging.getLogger(__name__)

#: On-disk layout of the cache file.
CACHE_VERSION = 1

#: Version of everything between a raw board response and its stored content hash
#: that a code change can alter: description cleaning (``clean_job_description``),
#: location normalization, field mapping in the source adapters, job identity.
#: A cache entry skips a board whose response bytes are unchanged, so without a
#: bump a normalization fix never reaches those boards (their stored hashes
#: still describe the old output). BUMP THIS whenever such code changes. A bump
#: discards the whole cache, so the next run downloads, parses and reconciles
#: every board in full once (the run takes as long as the first one after the
#: cache file was lost); unchanged boards then write nothing new beyond the
#: postings whose normalized text really differs. Do not bump it for changes
#: that leave stored job fields as they were.
#:
#: 2: intern titles set the job type; cities named after a state, region code
#: and invalid-city fixes.
NORMALIZATION_VERSION = 2

ResponseCache = dict[str, dict[str, dict[str, Any]]]


def load_response_cache(path: Path | None = None) -> ResponseCache:
    """Load the persisted board response cache, returning empty on missing/corrupt files."""
    cache_path = path or board_response_cache_path()
    if not cache_path.is_file():
        return {}
    try:
        raw = pydantic_core.from_json(cache_path.read_bytes())
    except Exception as exc:  # noqa: BLE001  # cache is an optimization; never fail ingest
        logger.warning("Ignoring unreadable board response cache at %s: %s", cache_path, exc)
        return {}
    if not isinstance(raw, dict) or raw.get("version") != CACHE_VERSION:
        return {}
    # Files written before this key existed describe NORMALIZATION_VERSION 1.
    if raw.get("normalization_version", 1) != NORMALIZATION_VERSION:
        logger.info("Board response cache was built by older normalization code; ignoring it")
        return {}
    sources = raw.get("sources")
    if not isinstance(sources, dict):
        return {}
    result: ResponseCache = {}
    for source, entries in sources.items():
        if not isinstance(source, str) or not isinstance(entries, dict):
            continue
        clean_entries: dict[str, dict[str, Any]] = {}
        for slug, entry in entries.items():
            if (
                isinstance(slug, str)
                and isinstance(entry, dict)
                and isinstance(entry.get("body_sha256"), str)
                and isinstance(entry.get("board_hash"), str)
                and isinstance(entry.get("job_count"), int)
            ):
                clean_entries[slug] = {
                    "etag": entry.get("etag") if isinstance(entry.get("etag"), str) else None,
                    "body_sha256": entry["body_sha256"],
                    "board_hash": entry["board_hash"],
                    "job_count": entry["job_count"],
                }
        if clean_entries:
            result[source] = clean_entries
    return result


def filter_verified_cache(
    cache: Mapping[str, Mapping[str, Mapping[str, Any]]],
    settled_board_hashes: Mapping[tuple[str, str], str],
) -> ResponseCache:
    """Keep only entries whose ``board_hash`` matches a settled DB board snapshot."""
    verified: ResponseCache = {}
    for source, entries in cache.items():
        source_verified: dict[str, dict[str, Any]] = {}
        for slug, entry in entries.items():
            db_hash = settled_board_hashes.get((source, slug))
            if db_hash is not None and entry.get("board_hash") == db_hash:
                source_verified[slug] = dict(entry)
        if source_verified:
            verified[source] = source_verified
    return verified


def save_response_cache(cache: Mapping[str, Mapping[str, Mapping[str, Any]]], path: Path | None = None) -> None:
    """Atomically persist the board response cache (best-effort)."""
    cache_path = path or board_response_cache_path()
    payload = {"version": CACHE_VERSION, "normalization_version": NORMALIZATION_VERSION, "sources": cache}
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = cache_path.with_suffix(".json.tmp")
        tmp_path.write_bytes(pydantic_core.to_json(payload))
        os.replace(tmp_path, cache_path)
    except OSError as exc:
        logger.warning("Failed to save board response cache to %s: %s", cache_path, exc)
