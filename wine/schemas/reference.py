from wine.schemas import RequestModel, ResponseModel


class NameIn(RequestModel):
    """Body for creating or renaming a varietal / storage unit.

    Trimming, blank and length checks happen in the model layer so the API and
    any other caller share one set of rules.
    """

    name: str


class VarietalOut(ResponseModel):
    id: int
    name: str
    wine_count: int  # wines whose blend includes this grape


class StorageUnitOut(ResponseModel):
    id: int
    name: str
    lot_count: int  # lots stored here (including empty ones)
    bottle_count: int  # bottles currently on hand here
    inbox_bottle_count: int  # captured for this unit, not yet processed (doesn't block delete)
