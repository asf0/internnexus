"""Compatibility wrapper — embedding service now lives in internnexus-core.

The core service accepts explicit config parameters.  This wrapper resolves
service-local settings and delegates to the shared implementation.
"""

from __future__ import annotations

import hashlib

from internnexus_core.embedding import (
    OPENAI_COMPATIBLE_PROVIDER,
    EmbeddingConfig,
    EmbeddingError,
    RateLimitError,
    SettingsBoundQueryEmbeddingService,
    _is_retryable_exception,
)

from app.infra.config import get_settings

__all__ = [
    "EmbeddingConfig",
    "EmbeddingError",
    "OPENAI_COMPATIBLE_PROVIDER",
    "QueryEmbeddingService",
    "RateLimitError",
    "_is_retryable_exception",
    "resume_embedding_signature",
]


class QueryEmbeddingService(SettingsBoundQueryEmbeddingService):
    """Backend-compatible wrapper resolving settings from the backend config."""

    def __init__(self, model: str | None = None) -> None:
        super().__init__(get_settings, model=model, query_prefix=get_settings().embedding_query_prefix)


def resume_embedding_signature() -> str:
    """Identify how resume embeddings are produced: the model plus its query prefix.

    Stored in ``user_resumes.embedding_model``. A stored resume whose signature
    differs is re-embedded on its next match, so changing the model or the
    prefix refreshes old resume vectors without a migration.
    """
    settings = get_settings()
    prefix = settings.embedding_query_prefix
    if not prefix:
        return settings.embedding_model
    digest = hashlib.sha256(prefix.encode("utf-8")).hexdigest()[:8]
    return f"{settings.embedding_model}+q{digest}"
