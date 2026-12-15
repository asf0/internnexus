"""Persistent slug-404 cooldown cache and partitioning.

A first 404 puts a slug into a transient cooldown (positive expiry) so a
temporary board outage cannot immediately retire it; a confirmed second 404
uses a negative marker that keeps it retired. Expired entries are pruned and
capped per source before the cache is written back atomically.
"""

from __future__ import annotations

import json
import logging
import os
import time

from pathlib import Path

from pipeline.infra.paths import runtime_data_dir

logger = logging.getLogger(__name__)

# Above the largest roster's count of dead slugs (~690 Greenhouse, Dec 2026):
# entries dropped by the cap are forgotten, so their next 404 is "first" again
# and keeps the source incomplete. The file stays small (~50 bytes per entry).
SLUG_404_MAX_ENTRIES_PER_SOURCE = 5000
# How long an entry outlives its cooldown. A 404 is confirmed only if the
# slug's entry from an earlier run is still in the cache, and runs are manual
# and often more than a cooldown apart, so entries must survive their expiry.
SLUG_404_RETENTION_SECONDS = 30 * 24 * 3600
SLUG_404_CACHE_FILENAME = "slug_404_cache.json"


def slug_404_cache_path() -> Path:
    """Where the cooldown cache lives: the writable runtime data directory.

    Resolved per call so ``$DATA_DIR`` (a persistent volume in deployments)
    is honoured. The cache must survive between runs: a 404 is only
    *confirmed* when the previous run's cooldown entry is still on disk.
    """
    return runtime_data_dir() / SLUG_404_CACHE_FILENAME


def load_slug_404_cache() -> dict[str, dict[str, float]]:
    """Load slug -> expiry timestamp cache for 404 cooldown suppression."""
    cache_path = slug_404_cache_path()
    if not cache_path.exists():
        return {}
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {}
        normalized: dict[str, dict[str, float]] = {}
        for source, source_map in data.items():
            if not isinstance(source_map, dict):
                continue
            normalized[source] = {}
            for slug, expires_at in source_map.items():
                try:
                    normalized[source][slug] = float(expires_at)
                except (TypeError, ValueError):
                    continue
        return normalized
    except (OSError, json.JSONDecodeError, TypeError) as exc:
        # Same consequence as a failed save: 404s can never be confirmed.
        logger.warning("Failed to load slug 404 cache: %s", exc)
        return {}


def prune_slug_404_cache(
    cache: dict[str, dict[str, float]],
    max_entries: int = SLUG_404_MAX_ENTRIES_PER_SOURCE,
    retention_seconds: float = SLUG_404_RETENTION_SECONDS,
) -> dict[str, dict[str, float]]:
    """Remove entries past their retention and cap per-source entry count.

    An entry is kept for ``retention_seconds`` after its cooldown expires, so
    the next run can still see it and confirm a repeated 404. Keeps the
    most-recently expiring entries when a source exceeds the cap.
    """
    now_ts = time.time()
    pruned: dict[str, dict[str, float]] = {}
    for source, entries in cache.items():
        active = {
            slug: expires_at for slug, expires_at in entries.items() if abs(expires_at) + retention_seconds > now_ts
        }
        if not active:
            continue
        if len(active) > max_entries:
            sorted_active = sorted(active.items(), key=lambda item: abs(item[1]), reverse=True)
            active = dict(sorted_active[:max_entries])
        pruned[source] = active
    return pruned


def save_source_404_cache(source: str, entries: dict[str, float]) -> None:
    """Prune and persist one source's entries, leaving other sources' entries as stored.

    Re-reads the file so saving one source never rewrites (or prunes) another
    source's entries from a stale copy.
    """
    cache = load_slug_404_cache()
    pruned = prune_slug_404_cache({source: entries})
    if pruned.get(source):
        cache[source] = pruned[source]
    else:
        cache.pop(source, None)
    save_slug_404_cache(cache)


def save_slug_404_cache(cache: dict[str, dict[str, float]]) -> None:
    """Persist 404 cooldown cache to disk atomically."""
    try:
        cache_path = slug_404_cache_path()
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = cache_path.parent / f"{cache_path.name}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(cache, f)
        os.replace(tmp_path, cache_path)
    except (OSError, TypeError) as exc:
        # Warn rather than debug: a cache that never persists means a dead
        # board can never be confirmed retired, which silently blocks job
        # deactivation.
        logger.warning("Failed to save slug 404 cache: %s", exc)


def partition_cooldown_slugs(
    slugs: list[str], source_cache: dict[str, float], now_ts: float
) -> tuple[list[str], list[str], int]:
    """Split slugs into fetchable and retired, counting transient 404 cooldowns."""
    active_slugs: list[str] = []
    retired_slugs: list[str] = []
    transient_suppressed_count = 0

    for slug in slugs:
        marker = source_cache.get(slug)
        if marker and abs(marker) > now_ts:
            if marker > 0:
                transient_suppressed_count += 1
            else:
                retired_slugs.append(slug)
            continue
        active_slugs.append(slug)
    return active_slugs, retired_slugs, transient_suppressed_count
