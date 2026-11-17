import datetime as dt

from wine.schemas import RequestModel, ResponseModel
from wine.schemas.wines import TastingOut


class TastingCreateIn(RequestModel):
    date: dt.date | None = None  # omitted: today; null: date unknown
    rating: float | None = None  # 0-5 in 0.5 steps
    notes: str | None = None
    bottle_lot_id: int | None = None
    # False = tasted without using up one of our bottles (e.g. at a restaurant).
    consume: bool = True


class TastingUpdateIn(RequestModel):
    """Only rating, notes and date can change; the lot link is fixed once logged."""

    date: dt.date | None = None  # null: date unknown
    rating: float | None = None
    notes: str | None = None


class LotQuantityOut(ResponseModel):
    id: int
    quantity: int


class TastingDetailOut(TastingOut):
    wine_id: int
    bottle_lot: LotQuantityOut | None  # the lot's quantity after this change
