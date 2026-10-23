"""User-managed reference lists: grape varietals and storage units (fridges/racks)."""

from sqlalchemy import CheckConstraint, String
from sqlalchemy.orm import Mapped, mapped_column, validates

from wine.db import Base
from wine.validation import clean_text

NAME_MAX_LEN = 100


def normalize_name(value: str) -> str:
    """Trim and collapse internal whitespace; reject empty or over-long names."""
    return clean_text(value, "name", max_len=NAME_MAX_LEN, required=True)


class _NamedEntity:
    """`name` is unique ignoring ASCII case (SQLite NOCASE), and never blank."""

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(
        String(NAME_MAX_LEN, collation="NOCASE"), unique=True, nullable=False
    )

    @validates("name")
    def _validate_name(self, _key: str, value: str) -> str:
        return normalize_name(value)

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.id} {self.name!r}>"


class Varietal(_NamedEntity, Base):
    __tablename__ = "varietals"
    __table_args__ = (CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),)


class StorageUnit(_NamedEntity, Base):
    __tablename__ = "storage_units"
    __table_args__ = (CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),)
