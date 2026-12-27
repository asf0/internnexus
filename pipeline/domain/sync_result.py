"""Typed synchronization results shared by ingestion and runtime orchestration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from internnexus_core.jobs import JobSource


SYNC_SOURCES: tuple[str, ...] = tuple(s.value for s in JobSource if s is not JobSource.manual)


@dataclass
class SourceFetchStats:
    """Mutable counters populated while one ATS source is streamed."""

    source: str
    configured_slugs: int
    jobs_fetched: int = 0
    fetch_errors: int = 0
    fatal_errors: int = 0

    def record_error(self, error_type: str) -> None:
        self.fetch_errors += 1
        if error_type != "http_404_confirmed":
            self.fatal_errors += 1

    @property
    def complete(self) -> bool:
        return self.fatal_errors == 0


def _parse_change_reasons(value: Any) -> dict[str, int]:
    """Best-effort parse of the diagnostic ``change_reasons`` field.

    It must never invalidate the rest of a persisted ingest result (which a
    resume depends on), so bad shapes and entries are dropped.
    """
    if not isinstance(value, dict):
        return {}
    parsed: dict[str, int] = {}
    for reason, count in value.items():
        try:
            parsed[str(reason)] = int(count)
        except (TypeError, ValueError):
            continue
    return parsed


def _parse_source_timings(value: Any) -> dict[str, float]:
    """Best-effort parse of the diagnostic ``source_timings`` field."""
    if not isinstance(value, dict):
        return {}
    parsed: dict[str, float] = {}
    for source, seconds in value.items():
        try:
            parsed[str(source)] = round(float(seconds), 1)
        except (TypeError, ValueError):
            continue
    return parsed


@dataclass(frozen=True)
class IngestResult:
    """Persistable synchronization context produced by a complete ingest pass."""

    sync_id: UUID
    total_fetched: int
    source_counts: dict[str, int]
    fetch_error_counts: dict[str, int]
    source_complete: dict[str, bool]
    jobs_changed: int = 0
    jobs_deactivated: int = 0
    snapshot_mode: bool = False
    snapshot_bootstrap: bool = False
    boards_fetched: int = 0
    boards_changed: int = 0
    boards_unchanged: int = 0
    boards_incomplete: int = 0
    # Boards whose processing raised (counted in ``boards_incomplete`` too).
    boards_failed: int = 0
    # Of ``boards_fetched``, those for which no request was made: settled boards
    # not due for a refresh and slugs in their confirmed-404 cooldown.
    boards_not_requested: int = 0
    # Why rows were written this run (see repositories.job_upsert.CHANGE_REASONS).
    change_reasons: dict[str, int] = field(default_factory=dict)
    # Sources that had at least one slug configured this run. ``None`` (a
    # context persisted before this was recorded) means "assume all", which
    # keeps the bootstrap hand-over as strict as before.
    configured_sources: tuple[str, ...] | None = None
    # Wall-clock seconds from ingest start until each source finished streaming.
    source_timings: dict[str, float] = field(default_factory=dict)

    @property
    def boards_requested(self) -> int:
        return self.boards_fetched - self.boards_not_requested

    @property
    def incomplete_board_ratio(self) -> float:
        """Share of the requested boards that failed or came back incomplete (0.0 if none were requested)."""
        return self.boards_incomplete / self.boards_requested if self.boards_requested > 0 else 0.0

    @classmethod
    def empty(cls, sync_id: UUID) -> IngestResult:
        return cls(
            sync_id=sync_id,
            total_fetched=0,
            source_counts=dict.fromkeys(SYNC_SOURCES, 0),
            fetch_error_counts=dict.fromkeys(SYNC_SOURCES, 0),
            source_complete=dict.fromkeys(SYNC_SOURCES, True),
        )

    def to_metadata(self) -> dict[str, Any]:
        return {
            "sync_id": str(self.sync_id),
            "jobs_fetched": self.total_fetched,
            "source_counts": dict(self.source_counts),
            "fetch_error_counts": dict(self.fetch_error_counts),
            "source_complete": dict(self.source_complete),
            "jobs_changed": self.jobs_changed,
            "jobs_deactivated": self.jobs_deactivated,
            "snapshot_mode": self.snapshot_mode,
            "snapshot_bootstrap": self.snapshot_bootstrap,
            "boards_fetched": self.boards_fetched,
            "boards_changed": self.boards_changed,
            "boards_unchanged": self.boards_unchanged,
            "boards_incomplete": self.boards_incomplete,
            "boards_failed": self.boards_failed,
            "boards_not_requested": self.boards_not_requested,
            "change_reasons": dict(self.change_reasons),
            "configured_sources": list(self.configured_sources) if self.configured_sources is not None else None,
            "source_timings": dict(self.source_timings),
        }

    @classmethod
    def from_metadata(cls, value: dict[str, Any] | None) -> IngestResult | None:
        if not isinstance(value, dict) or not value.get("sync_id"):
            return None
        try:
            sync_id = UUID(str(value["sync_id"]))
            source_counts = {source: int((value.get("source_counts") or {}).get(source, 0)) for source in SYNC_SOURCES}
            return cls(
                sync_id=sync_id,
                total_fetched=int(value.get("jobs_fetched", sum(source_counts.values()))),
                source_counts=source_counts,
                fetch_error_counts={
                    source: int((value.get("fetch_error_counts") or {}).get(source, 0)) for source in SYNC_SOURCES
                },
                # Missing keys stay incomplete: resuming a context persisted by
                # older code must not deactivate jobs of sources it never fetched.
                source_complete={
                    source: bool((value.get("source_complete") or {}).get(source, False)) for source in SYNC_SOURCES
                },
                jobs_changed=int(value.get("jobs_changed", 0)),
                jobs_deactivated=int(value.get("jobs_deactivated", 0)),
                snapshot_mode=bool(value.get("snapshot_mode", False)),
                snapshot_bootstrap=bool(value.get("snapshot_bootstrap", False)),
                boards_fetched=int(value.get("boards_fetched", 0)),
                boards_changed=int(value.get("boards_changed", 0)),
                boards_unchanged=int(value.get("boards_unchanged", 0)),
                boards_incomplete=int(value.get("boards_incomplete", 0)),
                boards_failed=int(value.get("boards_failed", 0)),
                boards_not_requested=int(value.get("boards_not_requested", 0)),
                change_reasons=_parse_change_reasons(value.get("change_reasons")),
                configured_sources=_parse_configured_sources(value.get("configured_sources")),
                source_timings=_parse_source_timings(value.get("source_timings")),
            )
        except (TypeError, ValueError):
            return None


def _parse_configured_sources(raw: object) -> tuple[str, ...] | None:
    if not isinstance(raw, list):
        return None
    return tuple(source for source in SYNC_SOURCES if source in raw)
