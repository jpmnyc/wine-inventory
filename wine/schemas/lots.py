from datetime import date

from wine.schemas import RequestModel
from wine.schemas.wines import LotOut

# Ranges and text cleanup are enforced by the BottleLot model.


class LotFieldsIn(RequestModel):
    quantity: int | None = None
    purchase_date: date | None = None
    purchase_price_cents: int | None = None  # per bottle, integer cents
    purchase_source: str | None = None
    storage_unit_id: int | None = None
    rack_number: str | None = None


class LotCreateIn(LotFieldsIn):
    quantity: int


class LotUpdateIn(LotFieldsIn):
    """Partial update: only fields present change; null clears (quantity can't be null)."""


class LotDetailOut(LotOut):
    wine_id: int
