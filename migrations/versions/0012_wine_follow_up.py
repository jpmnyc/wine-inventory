"""wine follow up

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-29 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Plain ALTERs, never a batch rebuild: lots, tastings and others point at
    # wines, so rebuilding it would trip their foreign keys. Nullable, so
    # existing wines are simply not flagged.
    op.add_column("wines", sa.Column("follow_up_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.execute("ALTER TABLE wines DROP COLUMN follow_up_at")  # SQLite 3.35+
