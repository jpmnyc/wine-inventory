"""fewer countries

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-29 18:00:00.000000

The country list keeps the twelve biggest wine producers (by volume, OIV) and
every country a wine already uses; the rest, loaded by 0013, go. Others are
added under Settings → Countries when a wine needs them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TOP_PRODUCERS = (
    "Italy",
    "France",
    "Spain",
    "United States",
    "Australia",
    "Argentina",
    "Chile",
    "South Africa",
    "Germany",
    "Portugal",
    "Russia",
    "Romania",
)


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "DELETE FROM countries WHERE name NOT IN :keep "
            "AND name NOT IN (SELECT country FROM wines)"
        ).bindparams(sa.bindparam("keep", expanding=True)),
        {"keep": list(TOP_PRODUCERS)},
    )


def downgrade() -> None:
    pass  # the countries removed aren't put back: add any needed under Settings → Countries
