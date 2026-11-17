import datetime as dt

from wine.schemas import ResponseModel, UTCDateTime
from wine.schemas.wines import StorageUnitRef, WineListItemOut


class TotalsOut(ResponseModel):
    bottles: int
    value_cents: int  # Σ quantity × purchase price
    unpriced_bottles: int  # bottles left out of value_cents (no price recorded)
    wines_in_stock: int
    inbox_bottles: int  # captured on the phone, not yet processed (not in bottles)
    not_found_bottles: int  # missing in a stock count, still looked for (not in bottles)


class TypeCountOut(ResponseModel):
    wine_type: str
    bottles: int
    wines: int


class StorageCountOut(ResponseModel):
    storage_unit: StorageUnitRef | None  # None = bottles not assigned to a unit
    bottles: int
    lots: int  # lots holding bottles


class AlertListOut(ResponseModel):
    items: list[WineListItemOut]  # first 10, soonest-closing window first
    total: int


class WineRef(ResponseModel):
    id: int
    producer: str
    wine_name: str | None
    vintage: int | None


class RecentLotOut(ResponseModel):
    id: int
    wine: WineRef
    quantity: int
    purchase_date: dt.date | None
    added_at: UTCDateTime


class RecentTastingOut(ResponseModel):
    id: int
    wine: WineRef
    date: dt.date | None  # None: date unknown
    rating: float | None


class DashboardOut(ResponseModel):
    totals: TotalsOut
    by_type: list[TypeCountOut]
    by_storage_unit: list[StorageCountOut]
    drink_soon: AlertListOut
    past_window: AlertListOut
    recent_lots: list[RecentLotOut]  # newest first
    recent_tastings: list[RecentTastingOut]  # newest first
