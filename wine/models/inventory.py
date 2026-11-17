"""Physical bottles (purchase lots) and the tastings that consume them."""

import datetime as dt
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.sql.elements import ClauseElement

from wine.db import Base
from wine.models.reference import StorageUnit
from wine.validation import ValidationError, check_int_range, clean_notes, clean_text

MAX_QUANTITY = 10_000
MAX_PRICE_CENTS = 100_000_000  # $1,000,000 per bottle
TEXT_MAX_LEN = 200


class BottleLot(Base):
    """One purchase of a wine: how many are left, what they cost, where they are."""

    __tablename__ = "bottle_lots"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="quantity_non_negative"),
        CheckConstraint(
            "purchase_price_cents IS NULL OR purchase_price_cents >= 0",
            name="price_non_negative",
        ),
        # Target of tasting_events' composite FK, which guarantees a tasting's
        # lot belongs to the same wine.
        UniqueConstraint("id", "wine_id", name="uq_bottle_lots_id_wine_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # RESTRICT: a wine with lots can't be deleted (API returns 409).
    wine_id: Mapped[int] = mapped_column(
        ForeignKey("wines.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)  # bottles on hand
    purchase_date: Mapped[date | None] = mapped_column(Date)
    # Per bottle, in cents, to avoid floating-point money.
    purchase_price_cents: Mapped[int | None] = mapped_column(Integer)
    purchase_source: Mapped[str | None] = mapped_column(String(TEXT_MAX_LEN))
    # RESTRICT: a storage unit holding lots can't be deleted (API returns 409).
    storage_unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("storage_units.id", ondelete="RESTRICT"), index=True
    )
    rack_number: Mapped[str | None] = mapped_column(String(50))  # free text, e.g. "3" or "B2"
    # UTC, naive — see Wine.created_at.
    added_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    # Bottles a stock count couldn't find and that are still being looked for
    # ("keep looking"). Not part of `quantity`, which is what's on the shelf.
    # No DB CHECK (>= 0): see migration 0009; the validator below enforces it.
    unaccounted_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    unaccounted_since: Mapped[dt.date | None] = mapped_column(Date)

    wine: Mapped["Wine"] = relationship(back_populates="lots")  # noqa: F821
    storage_unit: Mapped[StorageUnit | None] = relationship(lazy="joined")
    tastings: Mapped[list["TastingEvent"]] = relationship(
        back_populates="bottle_lot",
        passive_deletes="all",  # let the DB's RESTRICT refuse; don't null out tastings
        overlaps="tastings,wine",
    )

    @validates("quantity")
    def _v_quantity(self, key, value):
        if value is None:
            raise ValidationError(key, "is required")
        if isinstance(value, ClauseElement):
            # In-SQL arithmetic (quantity = quantity - 1) used for race-free
            # tastings; the quantity >= 0 CHECK constraint guards the result.
            return value
        return check_int_range(value, key, 0, MAX_QUANTITY)

    @validates("unaccounted_qty")
    def _v_unaccounted(self, key, value):
        if value is None:
            raise ValidationError(key, "is required")
        return check_int_range(value, key, 0, MAX_QUANTITY)

    @validates("purchase_price_cents")
    def _v_price(self, key, value):
        return check_int_range(value, key, 0, MAX_PRICE_CENTS)

    @validates("purchase_source")
    def _v_source(self, key, value):
        return clean_text(value, key, max_len=TEXT_MAX_LEN)

    @validates("rack_number")
    def _v_rack(self, key, value):
        return clean_text(value, key, max_len=50)

    @validates("purchase_date")
    def _v_purchase_date(self, key, value):
        if value is not None and (not isinstance(value, date) or isinstance(value, datetime)):
            raise ValidationError(key, "must be a date")
        return value

    def __repr__(self) -> str:
        return f"<BottleLot {self.id} wine={self.wine_id} qty={self.quantity}>"


class TastingEvent(Base):
    """A bottle being drunk. Rating is stored as half-stars (0-10) for exact 0.5 steps."""

    __tablename__ = "tasting_events"
    __table_args__ = (
        CheckConstraint(
            "rating_half_stars IS NULL OR (rating_half_stars >= 0 AND rating_half_stars <= 10)",
            name="rating_range",
        ),
        # The lot (if any) must belong to this tasting's wine. SQLite skips the
        # check when bottle_lot_id is NULL, so lot-less tastings are allowed.
        ForeignKeyConstraint(
            ["bottle_lot_id", "wine_id"],
            ["bottle_lots.id", "bottle_lots.wine_id"],
            name="fk_tasting_events_bottle_lot_same_wine",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    wine_id: Mapped[int] = mapped_column(
        ForeignKey("wines.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    bottle_lot_id: Mapped[int | None] = mapped_column(Integer, index=True)
    # None = date unknown (e.g. a bottle a stock count found missing, marked as drunk).
    # `dt.date`: in a class body the annotation is evaluated after the assignment,
    # so a bare `date` here would be this column, not the type. Defaults to today
    # in __init__, not as a column default: SQLAlchemy would apply a column
    # default to an explicit None too, and None must stay None (date unknown).
    date: Mapped[dt.date | None] = mapped_column(Date)
    rating_half_stars: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text)
    photo_path: Mapped[str | None] = mapped_column(String(255))

    wine: Mapped["Wine"] = relationship(back_populates="tastings")  # noqa: F821
    bottle_lot: Mapped[BottleLot | None] = relationship(
        back_populates="tastings", overlaps="tastings,wine"
    )

    def __init__(self, **kwargs) -> None:
        kwargs.setdefault("date", date.today())
        super().__init__(**kwargs)

    @hybrid_property
    def rating(self) -> float | None:
        """0.0-5.0 stars in 0.5 steps; None = not rated."""
        if self.rating_half_stars is None:
            return None
        return self.rating_half_stars / 2

    @rating.inplace.setter
    def _rating_setter(self, value: float | None) -> None:
        if value is None:
            self.rating_half_stars = None
            return
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValidationError("rating", "must be a number")
        half_stars = value * 2
        if half_stars != int(half_stars) or not 0 <= half_stars <= 10:
            raise ValidationError("rating", "must be 0 to 5 in steps of 0.5")
        self.rating_half_stars = int(half_stars)

    @rating.inplace.expression
    @classmethod
    def _rating_expression(cls):
        return cls.rating_half_stars / 2.0

    @validates("rating_half_stars")
    def _v_half_stars(self, key, value):
        return check_int_range(value, key, 0, 10)

    @validates("notes")
    def _v_notes(self, key, value):
        return clean_notes(value, key)

    @validates("date")
    def _v_date(self, key, value):
        if value is None:
            return None
        if not isinstance(value, date) or isinstance(value, datetime):
            raise ValidationError(key, "must be a date")
        return value

    def validate(self) -> None:
        lot = self.bottle_lot
        if lot is None:
            return
        # Compare objects when both are loaded (ids may not exist yet before flush).
        if self.wine is not None and lot.wine is not None:
            same_wine = lot.wine is self.wine
        else:
            same_wine = lot.wine_id == self.wine_id
        if not same_wine:
            raise ValidationError("bottle_lot_id", "lot belongs to a different wine")

    def __repr__(self) -> str:
        return f"<TastingEvent {self.id} wine={self.wine_id} lot={self.bottle_lot_id} {self.date}>"
