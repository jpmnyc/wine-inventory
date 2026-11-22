"""not duplicates

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-22 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "not_duplicates",
        sa.Column("wine_id", sa.Integer(), nullable=False),
        sa.Column("other_wine_id", sa.Integer(), nullable=False),
        sa.CheckConstraint("wine_id < other_wine_id", name=op.f("ck_not_duplicates_ordered_pair")),
        sa.ForeignKeyConstraint(
            ["other_wine_id"],
            ["wines.id"],
            name=op.f("fk_not_duplicates_other_wine_id_wines"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["wine_id"],
            ["wines.id"],
            name=op.f("fk_not_duplicates_wine_id_wines"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("wine_id", "other_wine_id", name=op.f("pk_not_duplicates")),
    )
    with op.batch_alter_table("not_duplicates", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_not_duplicates_other_wine_id"), ["other_wine_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("not_duplicates", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_not_duplicates_other_wine_id"))
    op.drop_table("not_duplicates")
