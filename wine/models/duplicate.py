"""Pairs of wines someone has looked at on the Duplicates page and said are
different wines, so they stop being suggested."""

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from wine.db import Base


class NotDuplicate(Base):
    __tablename__ = "not_duplicates"
    # One row per pair, smaller id first.
    __table_args__ = (CheckConstraint("wine_id < other_wine_id", name="ordered_pair"),)

    wine_id: Mapped[int] = mapped_column(
        ForeignKey("wines.id", ondelete="CASCADE"), primary_key=True
    )
    other_wine_id: Mapped[int] = mapped_column(
        ForeignKey("wines.id", ondelete="CASCADE"), primary_key=True, index=True
    )

    def __repr__(self) -> str:
        return f"<NotDuplicate {self.wine_id} {self.other_wine_id}>"
