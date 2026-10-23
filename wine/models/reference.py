"""User-managed reference lists: grape varietals and storage units (fridges/racks)."""

from sqlalchemy import CheckConstraint, String
from sqlalchemy.orm import Mapped, mapped_column, validates

from wine.db import Base

NAME_MAX_LEN = 100


def normalize_name(value: str) -> str:
    """Trim and collapse internal whitespace; reject empty or over-long names."""
    if not isinstance(value, str):
        raise ValueError("name must be a string")
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValueError("name must not be blank")
    if len(cleaned) > NAME_MAX_LEN:
        raise ValueError(f"name must be at most {NAME_MAX_LEN} characters")
    return cleaned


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
