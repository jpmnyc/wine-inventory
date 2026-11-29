"""Catalog entries (a wine + vintage) and their grape composition."""

import enum
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from wine.db import Base
from wine.models.reference import Varietal
from wine.validation import (
    ValidationError,
    check_int_range,
    clean_notes,
    clean_text,
    next_year,
)

MIN_YEAR = 1800
MAX_DRINK_YEAR = 2200
TEXT_MAX_LEN = 200


class WineType(enum.StrEnum):
    RED = "red"
    WHITE = "white"
    ROSE = "rose"
    SPARKLING = "sparkling"
    DESSERT = "dessert"
    FORTIFIED = "fortified"


class Wine(Base):
    """A specific wine and vintage. Bottle counts live on BottleLot (task 1.3)."""

    __tablename__ = "wines"
    __table_args__ = (
        CheckConstraint("length(trim(producer)) > 0", name="producer_not_blank"),
        CheckConstraint(f"vintage IS NULL OR vintage >= {MIN_YEAR}", name="vintage_min"),
        CheckConstraint("abv IS NULL OR (abv >= 0 AND abv <= 100)", name="abv_range"),
        CheckConstraint("volume_ml > 0", name="volume_positive"),
        CheckConstraint(
            "drink_from_year IS NULL OR drink_to_year IS NULL OR drink_from_year <= drink_to_year",
            name="drink_window_order",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    producer: Mapped[str] = mapped_column(String(TEXT_MAX_LEN), nullable=False, index=True)
    wine_name: Mapped[str | None] = mapped_column(String(TEXT_MAX_LEN))
    vintage: Mapped[int | None] = mapped_column(Integer)  # NULL = non-vintage
    wine_type: Mapped[WineType] = mapped_column(
        Enum(
            WineType,
            name="wine_type",
            native_enum=False,
            create_constraint=True,
            length=20,
            values_callable=lambda e: [m.value for m in e],
            validate_strings=True,
        ),
        nullable=False,
    )
    region: Mapped[str | None] = mapped_column(String(TEXT_MAX_LEN))
    country: Mapped[str] = mapped_column(String(TEXT_MAX_LEN))  # required (0010)
    abv: Mapped[float | None] = mapped_column(Float)
    volume_ml: Mapped[int] = mapped_column(
        Integer, nullable=False, default=750, server_default=text("750")
    )
    drink_from_year: Mapped[int | None] = mapped_column(Integer)
    drink_to_year: Mapped[int | None] = mapped_column(Integer)
    barcode: Mapped[str | None] = mapped_column(
        String(32), index=True
    )  # not unique: reused across vintages
    label_photo_path: Mapped[str | None] = mapped_column(String(255))
    notes: Mapped[str | None] = mapped_column(Text)
    # Flagged to come back to (review its details); when it was flagged, UTC (0012).
    follow_up_at: Mapped[datetime | None] = mapped_column(DateTime)
    # UTC, naive ("YYYY-MM-DD HH:MM:SS") — SQLite has no timezone-aware type.
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )

    varietals: Mapped[list["WineVarietal"]] = relationship(
        back_populates="wine",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="WineVarietal.position",
    )
    # passive_deletes="all": deleting a wine that still has lots/tastings is
    # refused by the DB (RESTRICT) instead of the ORM nulling their wine_id.
    lots: Mapped[list["BottleLot"]] = relationship(  # noqa: F821
        back_populates="wine", passive_deletes="all", order_by="BottleLot.id"
    )
    tastings: Mapped[list["TastingEvent"]] = relationship(  # noqa: F821
        back_populates="wine",
        passive_deletes="all",
        order_by="(TastingEvent.date.desc().nulls_last(), TastingEvent.id.desc())",
        overlaps="bottle_lot,tastings",
    )

    @validates("producer", "country")
    def _v_required_text(self, key, value):
        return clean_text(value, key, max_len=TEXT_MAX_LEN, required=True)

    @validates("wine_name", "region")
    def _v_optional_text(self, key, value):
        return clean_text(value, key, max_len=TEXT_MAX_LEN)

    @validates("barcode")
    def _v_barcode(self, key, value):
        cleaned = clean_text(value, key, max_len=32)
        if cleaned is not None and not cleaned.isdigit():
            raise ValidationError(key, "must contain digits only")
        return cleaned

    @validates("notes")
    def _v_notes(self, key, value):
        return clean_notes(value, key)

    @validates("wine_type")
    def _v_wine_type(self, key, value):
        try:
            return WineType(value)
        except ValueError:
            allowed = ", ".join(t.value for t in WineType)
            raise ValidationError(key, f"must be one of: {allowed}") from None

    @validates("vintage")
    def _v_vintage(self, key, value):
        return check_int_range(value, key, MIN_YEAR, next_year())

    @validates("drink_from_year", "drink_to_year")
    def _v_drink_year(self, key, value):
        return check_int_range(value, key, MIN_YEAR, MAX_DRINK_YEAR)

    @validates("volume_ml")
    def _v_volume(self, key, value):
        return check_int_range(value, key, 1, 30_000)

    @validates("abv")
    def _v_abv(self, key, value):
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValidationError(key, "must be a number")
        if not 0 <= value <= 100:
            raise ValidationError(key, "must be between 0 and 100")
        return float(value)

    def validate(self) -> None:
        """Cross-field rules; run automatically before every flush."""
        if (
            self.drink_from_year is not None
            and self.drink_to_year is not None
            and self.drink_from_year > self.drink_to_year
        ):
            raise ValidationError("drink_from_year", "must not be after drink_to_year")

        seen: set[int] = set()
        total = 0.0
        for wv in self.varietals:
            key = wv.varietal_id if wv.varietal_id is not None else id(wv.varietal)
            if key in seen:
                raise ValidationError("varietals", "the same varietal is listed twice")
            seen.add(key)
            total += wv.percentage or 0
        if total > 100:
            raise ValidationError("varietals", "percentages must add up to 100 or less")

    def __repr__(self) -> str:
        vintage = self.vintage or "NV"
        return f"<Wine {self.id} {self.producer!r} {self.wine_name or ''!r} {vintage}>"


class WineVarietal(Base):
    """One grape in a wine's blend. Percentage is optional."""

    __tablename__ = "wine_varietals"
    __table_args__ = (
        CheckConstraint(
            "percentage IS NULL OR (percentage > 0 AND percentage <= 100)",
            name="percentage_range",
        ),
    )

    wine_id: Mapped[int] = mapped_column(
        ForeignKey("wines.id", ondelete="CASCADE"), primary_key=True
    )
    # RESTRICT: a varietal used by any wine can't be deleted (API returns 409).
    varietal_id: Mapped[int] = mapped_column(
        ForeignKey("varietals.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
    percentage: Mapped[float | None] = mapped_column(Float)
    # Display order within the blend (largest share first is the usual convention).
    position: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )

    wine: Mapped[Wine] = relationship(back_populates="varietals")
    varietal: Mapped[Varietal] = relationship(lazy="joined")

    @validates("percentage")
    def _v_percentage(self, key, value):
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValidationError(key, "must be a number")
        if not 0 < value <= 100:
            raise ValidationError(key, "must be greater than 0 and at most 100")
        return float(value)

    def validate(self) -> None:
        # Adding/changing one grape must re-check the whole blend.
        if self.wine is not None:
            self.wine.validate()

    def __repr__(self) -> str:
        return f"<WineVarietal wine={self.wine_id} varietal={self.varietal_id} {self.percentage}%>"
