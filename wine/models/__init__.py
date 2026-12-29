"""ORM models. Import every model module here so Base.metadata is complete for Alembic."""

from wine.db import Base
from wine.models.barcode import BarcodeCache
from wine.models.capture import Capture
from wine.models.count import CountChange, CountRack, StockCount
from wine.models.duplicate import NotDuplicate
from wine.models.inventory import BottleLot, TastingEvent
from wine.models.reference import Country, StorageUnit, Varietal
from wine.models.settings import Setting
from wine.models.wine import Wine, WineType, WineVarietal

__all__ = [
    "BarcodeCache",
    "Base",
    "BottleLot",
    "Capture",
    "CountChange",
    "Country",
    "CountRack",
    "NotDuplicate",
    "Setting",
    "StockCount",
    "StorageUnit",
    "TastingEvent",
    "Varietal",
    "Wine",
    "WineType",
    "WineVarietal",
]
