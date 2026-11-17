"""tasting date nullable

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-16 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # None = date unknown (a bottle a stock count found missing, marked as drunk).
    with op.batch_alter_table("tasting_events", schema=None) as batch_op:
        batch_op.alter_column("date", existing_type=sa.Date(), nullable=True)


def downgrade() -> None:
    # Undated tastings get today's date: the column can't hold NULL any more.
    op.execute("UPDATE tasting_events SET date = date('now') WHERE date IS NULL")
    with op.batch_alter_table("tasting_events", schema=None) as batch_op:
        batch_op.alter_column("date", existing_type=sa.Date(), nullable=False)
