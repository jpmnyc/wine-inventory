"""Stock counts: a saved draft of what was (and wasn't) found on the racks.

Changes are recorded as differences against the lots, never as absolute
counts, and only applied when the count is finished — so a bottle opened on
the phone mid-count still adds up (DESIGN.md "Stock counts").
"""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from wine.db import Base
from wine.models.inventory import MAX_QUANTITY, BottleLot
from wine.models.reference import StorageUnit
from wine.validation import ValidationError, check_int_range, clean_text

CHANGE_KINDS = ("missing", "extra", "placed")


class StockCount(Base):
    __tablename__ = "counts"
    __table_args__ = (
        # is_open is TRUE while open and NULL once finished: with a UNIQUE
        # constraint (NULLs never clash) that allows at most one open count.
        CheckConstraint(
            "(is_open = 1 AND finished_at IS NULL) "
            "OR (is_open IS NULL AND finished_at IS NOT NULL)",
            name="open_or_finished",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # UTC, naive — see Wine.created_at.
    started_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    is_open: Mapped[bool | None] = mapped_column(Boolean, unique=True, default=True)

    changes: Mapped[list["CountChange"]] = relationship(
        back_populates="count",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CountChange.id",
    )
    racks: Mapped[list["CountRack"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="CountRack.id"
    )

    def __repr__(self) -> str:
        return f"<StockCount {self.id} {'open' if self.is_open else 'finished'}>"


class CountChange(Base):
    """One difference found while counting. See CHANGE_KINDS:

    - missing: bottles of `lot` not on its rack → "not found yet"
    - extra:   more bottles of `lot` on its rack than recorded
    - placed:  bottles of `lot`'s wine found on another rack (storage unit +
               rack); taken from the lot's not-found bottles, or new bottles
               nobody recorded if is_new_bottle
    """

    __tablename__ = "count_changes"
    __table_args__ = (
        CheckConstraint("kind IN ('missing', 'extra', 'placed')", name="kind_valid"),
        CheckConstraint("quantity >= 1", name="quantity_positive"),
        CheckConstraint(
            "(kind = 'placed') = (storage_unit_id IS NOT NULL)", name="placed_has_location"
        ),
        CheckConstraint("is_new_bottle = 0 OR kind = 'placed'", name="new_bottle_is_placed"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    count_id: Mapped[int] = mapped_column(
        ForeignKey("counts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    # RESTRICT: a lot with pending count changes can't be deleted mid-count.
    lot_id: Mapped[int] = mapped_column(
        ForeignKey("bottle_lots.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    storage_unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("storage_units.id", ondelete="RESTRICT"), index=True
    )
    rack_number: Mapped[str | None] = mapped_column(String(50))
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_new_bottle: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    count: Mapped[StockCount] = relationship(back_populates="changes")
    lot: Mapped[BottleLot] = relationship(lazy="joined")
    storage_unit: Mapped[StorageUnit | None] = relationship(lazy="joined")

    @validates("kind")
    def _v_kind(self, key, value):
        if value not in CHANGE_KINDS:
            raise ValidationError(key, f"must be one of: {', '.join(CHANGE_KINDS)}")
        return value

    @validates("quantity")
    def _v_quantity(self, key, value):
        if value is None:
            raise ValidationError(key, "is required")
        return check_int_range(value, key, 1, MAX_QUANTITY)

    @validates("rack_number")
    def _v_rack(self, key, value):
        return clean_text(value, key, max_len=50)

    def validate(self) -> None:
        if self.kind == "placed":
            if self.storage_unit_id is None and self.storage_unit is None:
                raise ValidationError("storage_unit_id", "is required for a placed bottle")
        else:
            if self.storage_unit_id is not None or self.storage_unit is not None:
                raise ValidationError("storage_unit_id", f"must be omitted for {self.kind}")
            if self.rack_number is not None:
                raise ValidationError("rack_number", f"must be omitted for {self.kind}")
            if self.is_new_bottle:
                raise ValidationError("is_new_bottle", "only applies to placed bottles")

    def __repr__(self) -> str:
        return f"<CountChange {self.id} {self.kind} lot={self.lot_id} x{self.quantity}>"


class CountRack(Base):
    """A rack ticked "Counted". rack_number None = lots with no rack set."""

    __tablename__ = "count_racks"
    __table_args__ = (UniqueConstraint("count_id", "storage_unit_id", "rack_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    count_id: Mapped[int] = mapped_column(
        ForeignKey("counts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    storage_unit_id: Mapped[int] = mapped_column(
        ForeignKey("storage_units.id", ondelete="CASCADE"), nullable=False
    )
    rack_number: Mapped[str | None] = mapped_column(String(50))

    @validates("rack_number")
    def _v_rack(self, key, value):
        return clean_text(value, key, max_len=50)
