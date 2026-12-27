from __future__ import annotations

from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from internnexus_core.jobs import JobType, WorkMode
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.jobs import JobResponse


class AdminUserResponse(BaseModel):
    """Schema for admin user listing response."""

    id: UUID
    email: str
    name: str | None
    is_active: bool
    created_at: datetime
    admin_role: str | None = None
    provider: str | None = None
    notes: str | None = None

    model_config = ConfigDict(from_attributes=True)


class UserNotesUpdateRequest(BaseModel):
    """Schema for user notes update request."""

    notes: str | None = None


class GrantAdminRequest(BaseModel):
    """Schema for granting admin access request."""

    notes: str | None = None
    role: str = "admin"


class AdminJobResponse(JobResponse):
    """Schema for admin job listing response with click tracking."""

    admin_hidden_at: datetime | None = None
    click_count: int = 0
    created_at: datetime | None = None


class AdminJobUpdateRequest(BaseModel):
    """Schema for admin job update request.

    Omitted fields are left unchanged. ``job_category``, ``job_type`` and
    ``work_mode`` may be explicitly null to clear them; the other fields are
    non-nullable columns, so an explicit null is rejected.
    """

    # No max_length: the columns are unbounded and the admin form sends the
    # stored values back on every save, so a cap would block editing any row
    # with a longer title or company.
    title: str | None = Field(default=None, min_length=1)
    company: str | None = Field(default=None, min_length=1)
    # Unbounded, may be empty: pipeline jobs can have location "" or very long values,
    # and the admin edit form sends the stored value back on every save.
    location: str | None = None
    job_category: str | None = Field(default=None, max_length=100)
    job_type: JobType | None = None
    work_mode: WorkMode | None = None
    is_active: bool | None = None

    @field_validator("title", "company", "location", "is_active", mode="before")
    @classmethod
    def _not_null_when_provided(cls, value: object) -> object:
        if value is None:
            raise ValueError("must not be null")
        return value


class AdminListResponse[T](BaseModel):
    """Generic paginated list response for admin endpoints."""

    items: list[T]
    total: int
    page: int
    page_size: int
    total_pages: int


class MCPUsageStatsResponse(BaseModel):
    total_calls: int
    calls_today: int
    calls_this_week: int
    calls_this_month: int
    success_rate: float
    average_duration_ms: float
    unique_users: int
    unique_keys: int
    search_count: int
    average_search_result_count: float


class MCPToolUsageResponse(BaseModel):
    tool_name: str
    total_calls: int
    successful_calls: int
    failed_calls: int
    success_rate: float
    average_duration_ms: float
    average_result_count: float | None = None


class MCPDailyUsageResponse(BaseModel):
    date: str
    total_calls: int
    successful_calls: int
    failed_calls: int
    unique_users: int


class MCPInvocationResponse(BaseModel):
    id: UUID
    user_id: UUID | None
    mcp_key_id: UUID | None
    tool_name: str
    called_at: datetime
    success: bool
    duration_ms: int
    job_id: UUID | None
    result_count: int | None
    error_category: str | None
    metadata: dict
    user_email: str | None = None
    mcp_key_name: str | None = None
    mcp_key_prefix: str | None = None


class ClickDimensionCount(BaseModel):
    """Schema for a top UTM dimension value and its click count."""

    value: str
    click_count: int


class DailyClickBreakdown(BaseModel):
    """Schema for a single day's click and unique-user totals."""

    date: str
    clicks: int
    unique_users: int


class HourlyClicks(BaseModel):
    """Schema for hourly click counts."""

    hour: int
    clicks: int


class TopJobClickSummary(BaseModel):
    """Schema for top job by clicks without apply_url."""

    job_id: UUID
    title: str
    company: str
    click_count: int


class TopJobByClicks(TopJobClickSummary):
    """Schema for top job by clicks including apply_url."""

    apply_url: str | None = None


class ClickStatsResponse(BaseModel):
    """Schema for click statistics response."""

    total_clicks: int
    clicks_today: int
    clicks_this_week: int
    clicks_this_month: int
    authenticated_clicks_total: int
    anonymous_clicks_total: int
    unique_users_total: int
    unique_jobs_total: int
    clicks_last_24h: int
    avg_clicks_per_day_30d: float
    top_sources: list[ClickDimensionCount]
    top_mediums: list[ClickDimensionCount]
    top_campaigns: list[ClickDimensionCount]
    clicks_by_hour_today: list[HourlyClicks]
    daily_breakdown_14d: list[DailyClickBreakdown]
    top_jobs: list[TopJobClickSummary]


class DayClickStatsResponse(BaseModel):
    """Schema for detailed click statistics for a specific date."""

    date: str  # YYYY-MM-DD format
    total_clicks: int
    unique_jobs: int
    unique_users: int
    anonymous_clicks: int
    clicks_by_hour: list[HourlyClicks]
    top_jobs: list[TopJobByClicks]


class JobClickResponse(BaseModel):
    """Schema for individual job click response."""

    id: UUID
    job_id: UUID
    job_title: str
    company: str
    apply_url: str | None = None
    user_id: UUID | None = None
    user_email: str | None = None
    user_name: str | None = None
    clicked_at: datetime
    utm_source: str
    utm_medium: str | None = None
    utm_campaign: str | None = None

    model_config = ConfigDict(from_attributes=True)


class PipelineRunResponse(BaseModel):
    """Schema for pipeline run response."""

    id: UUID
    status: str
    step_completed: str | None = None
    error_message: str | None = None
    error_step: str | None = None
    started_at: datetime
    completed_at: datetime | None = None
    results: str | None = None

    model_config = ConfigDict(from_attributes=True)




class PipelineCommandTriggerRequest(BaseModel):
    """Request to enqueue a pipeline run command."""

    step: str | None = None
    dry_run: bool = False
    process_all: bool = False
    test_mode: bool = False
    limit: int | None = Field(None, ge=1)


class PipelineCommandResponse(BaseModel):
    """Schema for pipeline command response."""

    id: UUID
    status: str
    step: str | None = None
    dry_run: bool
    process_all: bool
    test_mode: bool
    limit: int | None = None
    requested_by: UUID | None = None
    run_id: UUID | None = None
    error_message: str | None = None
    result: dict | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    requested_by_email: str | None = None

    model_config = ConfigDict(from_attributes=True)


class ClicksByUserResponse(BaseModel):
    """Schema for clicks aggregated by user."""

    user_id: UUID | None
    email: str | None  # null for anonymous clicks
    name: str | None
    click_count: int


def _validate_http_url(value: str) -> str:
    """Reject apply URLs that are not http(s), e.g. javascript: or data: links."""
    stripped = value.strip()
    parts = urlsplit(stripped)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        raise ValueError("apply_url must be an http or https URL")
    return stripped


class AdminJobCreateRequest(BaseModel):
    """Schema for admin job creation request."""

    title: str = Field(..., min_length=1, max_length=500)
    company: str = Field(..., min_length=1, max_length=255)
    location: str = Field(..., min_length=1, max_length=500)
    apply_url: str = Field(..., min_length=1, max_length=2000)
    description_text: str = Field(..., min_length=1)
    job_category: str | None = Field(None, max_length=100)
    job_type: JobType | None = None
    work_mode: WorkMode | None = None
    posted_at: datetime | None = None

    @field_validator("apply_url")
    @classmethod
    def _apply_url_is_http(cls, value: str) -> str:
        return _validate_http_url(value)


class AdminJobBulkRequest(BaseModel):
    """Schema for bulk job actions request."""

    job_ids: list[UUID] = Field(..., min_length=1, max_length=500)
    action: Literal["activate", "deactivate", "delete"]


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------


class OverviewPipeline(BaseModel):
    latest_run: PipelineRunResponse | None = None
    last_success_at: datetime | None = None
    pending_commands: int = 0
    running_commands: int = 0


class OverviewJobs(BaseModel):
    total: int = 0
    active: int = 0
    companies: int = 0
    newest_seen_at: datetime | None = None
    newest_posted_at: datetime | None = None


class OverviewBoards(BaseModel):
    total: int = 0
    unverified_11d: int = 0
    unverified_14d: int = 0


class OverviewUsers(BaseModel):
    total: int = 0
    new_7d: int = 0
    new_prev_7d: int = 0


class OverviewClicks(BaseModel):
    last_7d: int = 0
    prev_7d: int = 0


class OverviewMCP(BaseModel):
    calls_7d: int = 0
    calls_prev_7d: int = 0
    success_rate_7d: float | None = None


class AdminOverviewResponse(BaseModel):
    generated_at: datetime
    maintenance_enabled: bool
    pipeline: OverviewPipeline
    jobs: OverviewJobs
    boards: OverviewBoards
    users: OverviewUsers
    clicks: OverviewClicks
    mcp: OverviewMCP


class OverviewDailyPoint(BaseModel):
    date: str
    clicks: int = 0
    signups: int = 0
    mcp_calls: int = 0


# ---------------------------------------------------------------------------
# Boards
# ---------------------------------------------------------------------------


class BoardSourceStats(BaseModel):
    source: str
    boards: int
    jobs_listed: int
    active_jobs: int
    unverified_11d: int
    unverified_14d: int
    last_verified_at: datetime | None = None


class BoardStatsResponse(BaseModel):
    total_boards: int
    sources: list[BoardSourceStats]


class BoardResponse(BaseModel):
    source: str
    company_slug: str
    job_count: int
    last_verified_at: datetime
    changed_at: datetime
    days_since_verified: float


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------


class AuditLogResponse(BaseModel):
    id: UUID
    actor_user_id: UUID | None = None
    actor_email: str | None = None
    action: str
    target_type: str
    target_id: UUID | None = None
    metadata: dict
    created_at: datetime


class AuditFacetsResponse(BaseModel):
    actions: list[str]
    target_types: list[str]


# ---------------------------------------------------------------------------
# MCP keys
# ---------------------------------------------------------------------------


class AdminMCPKeyResponse(BaseModel):
    id: UUID
    name: str
    key_prefix: str
    user_id: UUID
    user_email: str
    user_name: str | None = None
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    status: str
    calls_30d: int = 0
    failed_30d: int = 0
