"""Match cache service for storing and retrieving job match results."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any
from uuid import UUID

from app.schemas.matching import MatchResult
from app.infra.cache.cache_service import CacheService, get_match_cache_store
from app.infra.config import get_settings

logger = logging.getLogger(__name__)

# A user pages through one result set at a time; a few are kept so switching
# the score threshold back and forth stays served from cache.
MAX_SESSIONS_PER_USER = 3


def _scoring_fingerprint() -> str:
    """Deterministic hash of the scoring settings that shape match results.

    Bumped into the resume→session key so a settings change cannot reuse
    results computed under different weights, pool, or fallback count.
    """
    settings = get_settings()
    payload = "|".join(
        [
            f"{settings.match_weight_semantic}",
            f"{settings.match_weight_skill_title}",
            f"{settings.match_weight_work_mode}",
            f"{settings.match_weight_recency}",
            f"{settings.match_rerank_pool}",
            f"{settings.match_fallback_count}",
        ]
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


_index_locks: dict[asyncio.AbstractEventLoop, asyncio.Lock] = {}


def _index_lock() -> asyncio.Lock:
    """The session-index lock for the running event loop (a lock belongs to one loop)."""
    loop = asyncio.get_running_loop()
    lock = _index_locks.get(loop)
    if lock is None:
        for stale in [known for known in _index_locks if known.is_closed()]:
            del _index_locks[stale]
        lock = _index_locks[loop] = asyncio.Lock()
    return lock


class MatchCacheService:
    """Service for caching job match results.

    Provides methods to store, retrieve, and manage paginated match results
    with configurable TTL. Handles serialization of Pydantic models and
    graceful error handling for cache operations.
    """

    def __init__(self, cache_service: CacheService | None = None):
        """Initialize the match cache service.

        Args:
            cache_service: Optional cache service instance. If not provided,
                a new instance will be created on first use.
        """
        self._redis = cache_service

    def _get_cache(self) -> CacheService:
        """Get or create the cache service instance."""
        if self._redis is None:
            self._redis = get_match_cache_store()
        return self._redis

    def _make_key(self, user_id: UUID, session_id: str) -> str:
        """Generate the Redis key for a user's match session."""
        return f"match:{user_id}:{session_id}"

    def _make_index_key(self, user_id: UUID) -> str:
        """Key of the per-user list of live session ids (newest last)."""
        return f"match:index:{user_id}"

    async def _register_session(self, user_id: UUID, session_id: str, ttl: int) -> None:
        """Record a new session and drop the user's oldest ones beyond the cap.

        One session is several MB. Without a cap a single account could store
        one per distinct ``min_score`` and exhaust the process memory.
        """
        redis = self._get_cache()
        index_key = self._make_index_key(user_id)
        # Read-modify-write: two matches for one user finishing together would
        # otherwise both start from the same list and one session would drop
        # out of the index, escaping the cap. (One process serves the API; with
        # several, a lost update is still bounded by the session TTL.)
        async with _index_lock():
            existing = await redis.get(index_key)
            session_ids = [sid for sid in existing if isinstance(sid, str)] if isinstance(existing, list) else []
            session_ids = [sid for sid in session_ids if sid != session_id] + [session_id]
            for stale_id in session_ids[:-MAX_SESSIONS_PER_USER]:
                await redis.delete(self._make_key(user_id, stale_id))
            await redis.set(index_key, session_ids[-MAX_SESSIONS_PER_USER:], ttl=ttl)

    def _make_resume_hash_key(self, user_id: UUID, resume_hash: str, min_score: float) -> str:
        """Generate key mapping a resume hash to the latest match session."""
        score_bucket = f"{min_score:.2f}"
        return f"match:resume:{user_id}:{score_bucket}:{_scoring_fingerprint()}:{resume_hash}"

    async def cache_matches(
        self,
        user_id: UUID,
        session_id: str,
        matches: list[MatchResult],
        ttl: int = 1800,
    ) -> bool:
        """Store match results in Redis as a JSON list.

        Args:
            user_id: Owner of the match session.
            session_id: Unique identifier for the matching session.
            matches: List of MatchResult objects to cache.
            ttl: Time-to-live in seconds (default: 1800 = 30 minutes).

        Returns:
            True if caching succeeded, False otherwise.
        """
        redis = self._get_cache()
        key = self._make_key(user_id, session_id)

        try:
            # Convert Pydantic models to dicts for serialization
            matches_data = [match.model_dump(mode="json") for match in matches]

            # Store in Redis with TTL using the public API
            result = await redis.set(key, matches_data, ttl=ttl)
            if result:
                await self._register_session(user_id, session_id, ttl)
                logger.debug(f"Cached {len(matches)} matches for user {user_id} session {session_id} (TTL: {ttl}s)")
            return result
        except (RuntimeError, TypeError, ValueError) as e:
            logger.warning(f"Failed to cache matches for user {user_id} session {session_id}: {e}")
            return False

    async def get_paginated_matches(
        self,
        user_id: UUID,
        session_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int] | None:
        """Retrieve paginated matches from Redis.

        Args:
            user_id: Owner of the match session.
            session_id: Unique identifier for the matching session.
            page: Page number (1-indexed).
            page_size: Number of items per page.

        Returns:
            A tuple of (paginated_items, total_count) if found, None otherwise.
            Returns empty list if page is beyond available data.
        """
        redis = self._get_cache()
        key = self._make_key(user_id, session_id)

        try:
            data = await redis.get(key)
            if data is None:
                logger.debug(f"No cached matches found for user {user_id} session {session_id}")
                return None

            # Data should be a list of dicts
            if not isinstance(data, list):
                logger.warning(f"Invalid cache data format for user {user_id} session {session_id}")
                return None

            matches: list[dict[str, Any]] = data
            total_count = len(matches)

            # Handle pagination
            if page < 1:
                page = 1
            if page_size < 1:
                page_size = 20

            start_idx = (page - 1) * page_size
            end_idx = start_idx + page_size

            # Return empty list if page is beyond data
            if start_idx >= total_count:
                return ([], total_count)

            paginated = matches[start_idx:end_idx]
            logger.debug(
                f"Retrieved page {page} ({len(paginated)} items) "
                f"from {total_count} total matches for user {user_id} session {session_id}"
            )
            return (paginated, total_count)

        except (RuntimeError, TypeError, ValueError) as e:
            logger.warning(f"Failed to retrieve matches for user {user_id} session {session_id}: {e}")
            return None

    async def get_all_matches(
        self,
        user_id: UUID,
        session_id: str,
    ) -> list[dict[str, Any]] | None:
        """Retrieve all matches from cache without pagination.

        Args:
            user_id: Owner of the match session.
            session_id: Unique identifier for the matching session.

        Returns:
            List of match data dictionaries if found, None otherwise.
        """
        redis = self._get_cache()
        key = self._make_key(user_id, session_id)

        try:
            data = await redis.get(key)
            if data is None:
                logger.debug(f"No cached matches found for user {user_id} session {session_id}")
                return None

            # Data should be a list of dicts
            if not isinstance(data, list):
                logger.warning(f"Invalid cache data format for user {user_id} session {session_id}")
                return None

            return data

        except (RuntimeError, TypeError, ValueError) as e:
            logger.warning(f"Failed to retrieve matches for user {user_id} session {session_id}: {e}")
            return None

    async def get_total_count(self, user_id: UUID, session_id: str) -> int | None:
        """Get the total number of cached matches for a session.

        Args:
            user_id: Owner of the match session.
            session_id: Unique identifier for the matching session.

        Returns:
            Total count of matches if found, None otherwise.
        """
        redis = self._get_cache()
        key = self._make_key(user_id, session_id)

        try:
            data = await redis.get(key)
            if data is None:
                return None

            if not isinstance(data, list):
                logger.warning(f"Invalid cache data format for user {user_id} session {session_id}")
                return None

            return len(data)

        except (RuntimeError, TypeError, ValueError) as e:
            logger.warning(f"Failed to get match count for user {user_id} session {session_id}: {e}")
            return None

    async def validate_match_session(self, user_id: UUID, session_id: str) -> bool:
        """Validate that a session exists for the given user."""
        return (await self.get_total_count(user_id, session_id)) is not None

    async def invalidate_user_sessions(self, user_id: UUID) -> int:
        """Delete all cached match sessions for a user.

        Called when a resume is deleted or replaced so stale match data
        is not served during the remaining TTL window.

        Args:
            user_id: Owner of the match sessions.

        Returns:
            Number of keys deleted.
        """
        redis = self._get_cache()
        user_key = str(user_id)
        count = 0
        try:
            count += await redis.delete_pattern(f"match:{user_key}:*")
            count += await redis.delete_pattern(f"match:resume:{user_key}:*")
            await redis.delete(self._make_index_key(user_id))
        except (RuntimeError, TypeError, ValueError) as e:
            logger.warning(f"Failed to invalidate sessions for user {user_id}: {e}")
        if count:
            logger.debug(f"Invalidated {count} cached keys for user {user_id}")
        return count

    async def cache_resume_session(
        self,
        user_id: UUID,
        resume_hash: str,
        min_score: float,
        session_id: str,
        ttl: int = 1800,
        *,
        fallback: bool = False,
    ) -> bool:
        """Store mapping from resume hash to a match session ID and fallback flag."""
        redis = self._get_cache()
        key = self._make_resume_hash_key(user_id, resume_hash, min_score)
        try:
            return await redis.set(key, {"session_id": session_id, "fallback": fallback}, ttl=ttl)
        except (RuntimeError, TypeError, ValueError) as e:
            logger.warning(f"Failed to cache resume hash mapping for user {user_id} session {session_id}: {e}")
            return False

    async def get_cached_session_info_for_resume(
        self,
        user_id: UUID,
        resume_hash: str,
        min_score: float,
    ) -> tuple[str, bool] | None:
        """Resolve a previous (session_id, used_fallback) pair for the same user+resume hash."""
        redis = self._get_cache()
        key = self._make_resume_hash_key(user_id, resume_hash, min_score)
        try:
            cached = await redis.get(key)
            if isinstance(cached, str) and cached.strip():
                return (cached, False)
            if isinstance(cached, dict):
                session_id = cached.get("session_id")
                if isinstance(session_id, str) and session_id.strip():
                    return (session_id, bool(cached.get("fallback", False)))
            return None
        except (RuntimeError, TypeError, ValueError) as e:
            logger.warning(f"Failed to read resume hash mapping for user {user_id}, hash {resume_hash[:12]}: {e}")
            return None

    async def get_cached_session_for_resume(
        self,
        user_id: UUID,
        resume_hash: str,
        min_score: float,
    ) -> str | None:
        """Resolve a previous match session ID for the same user+resume hash."""
        info = await self.get_cached_session_info_for_resume(user_id, resume_hash, min_score)
        return info[0] if info is not None else None


def get_match_cache_service() -> MatchCacheService:
    """Dependency function to get MatchCacheService instance for FastAPI."""
    return MatchCacheService()
