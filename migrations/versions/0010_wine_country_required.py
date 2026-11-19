"""wine country required

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-18 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _rebuild_wines(nullable: bool) -> None:
    """Change wines.country's NULL rule. SQLite needs a table rebuild for that,
    and wines is a parent table (lots, tastings and blends point at it), so the
    rebuild runs with foreign keys off, as SQLite's own ALTER TABLE procedure
    says, and every reference is checked afterwards. They go back on in
    env.py, after the commit (the pragma is ignored inside a transaction)."""
    conn = op.get_bind()
    conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
    if conn.exec_driver_sql("PRAGMA foreign_keys").scalar() != 0:
        raise RuntimeError("couldn't turn foreign keys off (a transaction is open)")
    with op.batch_alter_table("wines", schema=None) as batch_op:
        batch_op.alter_column("country", existing_type=sa.String(200), nullable=nullable)
    broken = conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if broken:
        raise RuntimeError(f"foreign keys broken by the wines rebuild: {broken}")


def upgrade() -> None:
    missing = op.get_bind().exec_driver_sql(
        "SELECT id, producer FROM wines WHERE country IS NULL OR trim(country) = ''"
    )
    missing = missing.fetchall()
    if missing:
        listed = ", ".join(f"#{id_} {producer}" for id_, producer in missing[:10])
        raise RuntimeError(
            f"{len(missing)} wine(s) have no country ({listed}). Every wine needs one now: "
            "set it on each (Edit wine, or PATCH /api/v1/wines/<id>), then upgrade again."
        )
    _rebuild_wines(nullable=False)


def downgrade() -> None:
    _rebuild_wines(nullable=True)
