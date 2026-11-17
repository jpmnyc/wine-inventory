from typing import Literal

from wine.schemas import RequestModel, ResponseModel, UTCDateTime
from wine.schemas.dashboard import WineRef
from wine.schemas.wines import StorageUnitRef

# Field rules (kinds, quantities, which fields go with which kind) live on the
# CountChange model and in wine/services/counts.py.


class CountChangeIn(RequestModel):
    kind: str  # missing | extra | placed
    lot_id: int
    quantity: int = 1
    # placed only: where the bottle was found
    storage_unit_id: int | None = None
    rack_number: str | None = None
    is_new_bottle: bool = False  # placed only: not on record anywhere


class CountRackIn(RequestModel):
    storage_unit_id: int
    rack_number: str | None = None  # null = lots with no rack set
    counted: bool


class ResolutionIn(RequestModel):
    lot_id: int
    resolution: Literal["keep", "drunk", "gone"]


class CountFinishIn(RequestModel):
    # Lots left out keep looking ("keep").
    resolutions: list[ResolutionIn] = []


class CountLotRef(ResponseModel):
    id: int
    wine: WineRef
    storage_unit: StorageUnitRef | None
    rack_number: str | None


class CountChangeOut(ResponseModel):
    id: int
    kind: str
    lot: CountLotRef
    quantity: int
    storage_unit: StorageUnitRef | None  # placed: where it was found
    rack_number: str | None
    is_new_bottle: bool


class CountRackOut(ResponseModel):
    storage_unit_id: int
    rack_number: str | None


class CountLotOut(ResponseModel):
    lot: CountLotRef
    recorded_quantity: int  # the lot's quantity now (count not applied yet)
    on_shelf: int  # what the count says is on its rack
    not_found: int  # missing and not placed elsewhere, incl. earlier counts


class CountOut(ResponseModel):
    id: int
    started_at: UTCDateTime
    changes: list[CountChangeOut]
    racks: list[CountRackOut]  # ticked "Counted"
    lots: list[CountLotOut]  # lots with changes or with bottles not found


class CurrentCountOut(ResponseModel):
    count: CountOut | None


class CountFinishedOut(ResponseModel):
    id: int
    finished_at: UTCDateTime
    bottles_drunk: int
    bottles_gone: int
    bottles_not_found: int  # still being looked for
