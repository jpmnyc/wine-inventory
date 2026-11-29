from datetime import date

from wine.schemas import RequestModel, ResponseModel, UTCDateTime

# Field-level rules (ranges, enum values, blank text) live on the ORM models so
# every caller shares them; these schemas only fix the JSON shape and types.


class BlendItemIn(RequestModel):
    varietal_id: int
    percentage: float | None = None


class WineFieldsIn(RequestModel):
    producer: str | None = None
    wine_name: str | None = None
    vintage: int | None = None
    wine_type: str | None = None
    region: str | None = None
    country: str | None = None
    abv: float | None = None
    volume_ml: int | None = None
    drink_from_year: int | None = None
    drink_to_year: int | None = None
    barcode: str | None = None
    notes: str | None = None
    # Whole blend, in display order. On PATCH, sending it replaces the blend;
    # omitting it leaves the blend unchanged; [] clears it.
    varietals: list[BlendItemIn] | None = None


class WineCreateIn(WineFieldsIn):
    producer: str
    wine_type: str
    country: str


class WineUpdateIn(WineFieldsIn):
    """Partial update: only fields present in the body change; null clears."""


class BlendItemOut(ResponseModel):
    varietal_id: int
    name: str
    percentage: float | None


class StorageUnitRef(ResponseModel):
    id: int
    name: str


class LotOut(ResponseModel):
    id: int
    quantity: int
    purchase_date: date | None
    purchase_price_cents: int | None
    purchase_source: str | None
    storage_unit: StorageUnitRef | None
    rack_number: str | None
    added_at: UTCDateTime
    unaccounted_qty: int  # not found in a stock count, still looked for (not in quantity)
    unaccounted_since: date | None


class TastingOut(ResponseModel):
    id: int
    date: date | None  # None: date unknown; sorted after dated tastings
    rating: float | None
    notes: str | None
    bottle_lot_id: int | None
    photo_url: str | None = None


class WineOut(ResponseModel):
    id: int
    producer: str
    wine_name: str | None
    vintage: int | None
    wine_type: str
    region: str | None
    country: str
    abv: float | None
    volume_ml: int
    drink_from_year: int | None
    drink_to_year: int | None
    drink_status: str
    barcode: str | None
    notes: str | None
    label_photo_url: str | None
    bottles_on_hand: int
    bottles_not_found: int  # Σ lots' unaccounted_qty
    varietals: list[BlendItemOut]
    lots: list[LotOut]
    tastings: list[TastingOut]  # newest first
    follow_up_at: UTCDateTime | None  # flagged to come back to
    created_at: UTCDateTime
    updated_at: UTCDateTime


class LocationOut(ResponseModel):
    storage_unit: StorageUnitRef | None
    rack_number: str | None
    quantity: int


class WineListItemOut(ResponseModel):
    id: int
    producer: str
    wine_name: str | None
    vintage: int | None
    wine_type: str
    region: str | None
    country: str
    volume_ml: int
    drink_from_year: int | None
    drink_to_year: int | None
    drink_status: str
    bottles_on_hand: int
    bottles_not_found: int  # not found in a stock count, still looked for
    value_cents: int  # Σ quantity × purchase price; lots without a price count as 0
    varietals: list[str]
    locations: list[LocationOut]  # stocked lots grouped by storage unit + rack
    follow_up_at: UTCDateTime | None
    created_at: UTCDateTime
