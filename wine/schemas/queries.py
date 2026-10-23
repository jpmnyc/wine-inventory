"""Query-string models. Lax (not strict): query values always arrive as strings."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

from wine.models import WineType
from wine.services.drink_window import DrinkStatus
from wine.services.inventory import SORT_KEYS

SORT_VALUES = tuple(SORT_KEYS) + tuple(f"-{k}" for k in SORT_KEYS)


def _split_csv(value):
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return value


class WineListQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: str | None = None
    type: list[WineType] = []  # comma-separated: type=red,white
    country: str | None = None
    region: str | None = None
    varietal_id: int | None = None
    storage_unit_id: int | None = None
    vintage_min: int | None = None
    vintage_max: int | None = None
    in_stock: Literal["true", "false", "any"] = "true"
    drink_status: list[DrinkStatus] = []  # comma-separated
    sort: Literal[SORT_VALUES] = "producer"  # type: ignore[valid-type]
    limit: int | None = None  # validated by page_args()
    offset: int | None = None

    _csv = field_validator("type", "drink_status", mode="before")(_split_csv)
