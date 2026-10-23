"""Cache of external barcode lookups (saves the provider's free daily quota)."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from wine.db import Base


class BarcodeCache(Base):
    __tablename__ = "barcode_cache"

    gtin: Mapped[str] = mapped_column(String(14), primary_key=True)  # 14-digit, zero-padded
    found: Mapped[bool] = mapped_column(Boolean, nullable=False)  # misses are cached too
    producer: Mapped[str | None] = mapped_column(String(200))
    name: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)  # naive UTC
