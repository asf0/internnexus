"""Single-row maintenance-mode flag.

Backs the admin "maintenance mode" switch. The row is seeded disabled; the
``id = 1`` check keeps the table to one row so readers can ``get(…, 1)``.

Revision ID: 0019_maintenance_state
Revises: 0018_embedding_halfvec_1024
Create Date: 2026-12-13 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019_maintenance_state"
down_revision: str | None = "0018_embedding_halfvec_1024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "maintenance_state",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.CheckConstraint("id = 1", name="ck_maintenance_state_singleton"),
    )
    op.execute("INSERT INTO maintenance_state (id, enabled) VALUES (1, false)")


def downgrade() -> None:
    op.drop_table("maintenance_state")
