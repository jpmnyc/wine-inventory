"""Inbox captures: bottles snapped on the phone, waiting to become a wine + lot.

Kept apart from `wines` so half-entered rows never need relaxed validation, and
never have to be filtered out of searches, the dashboard or the alert digest.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from wine.db import Base
from wine.models.inventory import MAX_QUANTITY
from wine.models.reference import StorageUnit
from wine.models.wine import MIN_YEAR, TEXT_MAX_LEN
from wine.validation import ValidationError, check_int_range, clean_notes, clean_text, next_year


class Capture(Base):
    __tablename__ = "captures"
    __table_args__ = (
        CheckConstraint("quantity >= 1", name="quantity_positive"),
        CheckConstraint(f"vintage IS NULL OR vintage >= {MIN_YEAR}", name="vintage_min"),
        # A capture must be identifiable: a label photo, or a typed producer.
        CheckConstraint("photo_path IS NOT NULL OR producer IS NOT NULL", name="photo_or_producer"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    photo_path: Mapped[str | None] = mapped_column(String(255))
    barcode: Mapped[str | None] = mapped_column(String(32))  # 14-digit GTIN
    # Filled in the first time the capture is opened (OCR is slow on the NAS);
    # None = not read yet, "" = read, no text found.
    ocr_text: Mapped[str | None] = mapped_column(Text)
    vintage_guess: Mapped[int | None] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    # SET NULL: the location is only a hint, so deleting a unit just clears it.
    storage_unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("storage_units.id", ondelete="SET NULL"), index=True
    )
    rack_number: Mapped[str | None] = mapped_column(String(50))
    # Typed when there's no photo (a new wine found during a stock count).
    producer: Mapped[str | None] = mapped_column(String(TEXT_MAX_LEN))
    wine_name: Mapped[str | None] = mapped_column(String(TEXT_MAX_LEN))
    vintage: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(Text)  # e.g. "Chambers St, $29"
    # UTC, naive — see Wine.created_at.
    captured_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp()
    )

    storage_unit: Mapped[StorageUnit | None] = relationship(lazy="joined")

    @validates("quantity")
    def _v_quantity(self, key, value):
        if value is None:
            raise ValidationError(key, "is required")
        return check_int_range(value, key, 1, MAX_QUANTITY)

    @validates("producer", "wine_name")
    def _v_text(self, key, value):
        return clean_text(value, key, max_len=TEXT_MAX_LEN)

    @validates("rack_number")
    def _v_rack(self, key, value):
        return clean_text(value, key, max_len=50)

    @validates("vintage")
    def _v_vintage(self, key, value):
        return check_int_range(value, key, MIN_YEAR, next_year())

    @validates("note")
    def _v_note(self, key, value):
        return clean_notes(value, key)

    def validate(self) -> None:
        if self.photo_path is None and self.producer is None:
            raise ValidationError("producer", "is required when there's no photo")

    def __repr__(self) -> str:
        return f"<Capture {self.id} qty={self.quantity}>"
