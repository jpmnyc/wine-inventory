from pydantic import ConfigDict, Field

from wine.schemas import RequestModel, ResponseModel, UTCDateTime
from wine.schemas.lots import LotDetailOut, LotFieldsIn
from wine.schemas.wines import StorageUnitRef, WineCreateIn, WineOut

# Field rules (ranges, blank text, photo-or-producer) live on the Capture model.


class CaptureFieldsIn(RequestModel):
    quantity: int | None = None
    storage_unit_id: int | None = None
    rack_number: str | None = None
    # Typed when there's no photo (a new wine found during a stock count).
    producer: str | None = None
    wine_name: str | None = None
    vintage: int | None = None
    note: str | None = None
    barcode: str | None = None  # EAN/UPC as scanned; stored as a 14-digit GTIN


class CaptureCreateIn(CaptureFieldsIn):
    quantity: int = 1


class CaptureFormIn(CaptureCreateIn):
    """The same fields sent as multipart form data next to the photo (all strings)."""

    model_config = ConfigDict(extra="forbid", strict=False)


class CaptureUpdateIn(CaptureFieldsIn):
    """Partial update: only fields present change; null clears (quantity can't be null)."""


class CaptureProcessIn(RequestModel):
    """Exactly one of wine_id (add a lot to that wine) or wine (create it)."""

    wine_id: int | None = None
    wine: WineCreateIn | None = None
    # Overrides; quantity, storage unit and rack default to the capture's.
    lot: LotFieldsIn = Field(default_factory=LotFieldsIn)


class CaptureOut(ResponseModel):
    id: int
    photo_url: str | None
    barcode: str | None
    quantity: int
    storage_unit: StorageUnitRef | None
    rack_number: str | None
    producer: str | None
    wine_name: str | None
    vintage: int | None
    note: str | None
    captured_at: UTCDateTime


class OcrOut(ResponseModel):
    status: str  # done | no_photo | unavailable (not cached; tried again next time)
    text: str | None
    vintage_guess: int | None


class MatchWineOut(ResponseModel):
    id: int
    producer: str
    wine_name: str | None
    vintage: int | None
    wine_type: str
    bottles_on_hand: int


class CaptureMatchOut(ResponseModel):
    kind: str  # same_wine (vintage agrees: add a lot) | other_vintage
    matched_on: str  # barcode | name
    wine: MatchWineOut


class CaptureDetailOut(CaptureOut):
    ocr: OcrOut
    matches: list[CaptureMatchOut]  # best first, at most 5


class CaptureProcessedOut(ResponseModel):
    wine: WineOut
    lot: LotDetailOut
