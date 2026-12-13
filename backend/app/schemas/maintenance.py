"""Maintenance-mode response and request contracts."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

MAX_MAINTENANCE_MESSAGE_LENGTH = 500


class MaintenanceStatus(BaseModel):
    """Public maintenance state."""

    enabled: bool
    message: str | None = None
    updated_at: datetime | None = None


class MaintenanceUpdateRequest(BaseModel):
    """Admin request to turn maintenance mode on or off."""

    enabled: bool
    message: str | None = Field(default=None, max_length=MAX_MAINTENANCE_MESSAGE_LENGTH)

    # "before" so the length limit applies to the trimmed text.
    @field_validator("message", mode="before")
    @classmethod
    def _blank_message_is_none(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        stripped = value.strip()
        return stripped or None
