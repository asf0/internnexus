"""Track when each ATS board snapshot was last verified.

Lets the pipeline retire boards that stopped fetching (dead, persistently
failing, or removed from the roster) instead of keeping their jobs active
forever. ``now()`` is stable, so PostgreSQL stores it as the fast default:
the ADD COLUMN is metadata-only, and every existing board starts with a full
grace period measured from the deploy.

Revision ID: 0020_board_last_verified_at
Revises: 0019_maintenance_state
Create Date: 2026-12-13 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020_board_last_verified_at"
down_revision: str | None = "0019_maintenance_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Metadata-only, but ADD COLUMN still needs ACCESS EXCLUSIVE: fail fast
    # (and let the deploy roll back) rather than queue behind a running
    # pipeline's open transaction and block every reader of the table.
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.add_column(
        "job_board_snapshots",
        sa.Column(
            "last_verified_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.drop_column("job_board_snapshots", "last_verified_at")
