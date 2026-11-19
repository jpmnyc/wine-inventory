"""Template filters: how numbers, types and drink windows read on the page."""

import datetime as dt

from flask import Flask

from wine.db import fold
from wine.services.photos import photo_url

TYPE_LABELS = {
    "red": "Red",
    "white": "White",
    "rose": "Rosé",
    "sparkling": "Sparkling",
    "dessert": "Dessert",
    "fortified": "Fortified",
}
WINDOW_LABELS = {
    "drink_soon": "Drink soon",
    "past": "Past window",
    "ready": "Ready",
    "not_ready": "Not yet",
    "unknown": "No window",
}


def money(cents: int | None, blank_zero: bool = False) -> str:
    """Whole dollars: 123456 → "$1,235". Purchase prices, so no currency setting."""
    if not cents:
        return "—" if blank_zero else "$0"
    return f"${cents / 100:,.0f}"


def window_years(drink_from: int | None, drink_to: int | None) -> str:
    if drink_from and drink_to:
        return f"{drink_from}–{drink_to}"
    if drink_from:
        return f"from {drink_from}"
    if drink_to:
        return f"until {drink_to}"
    return ""


def vintage(year: int | None) -> str:
    return str(year) if year else "NV"


def nice_date(value: dt.date | None, unknown: str = "") -> str:
    """16 Nov 2026."""
    return f"{value.day} {value:%b %Y}" if value else unknown


def local(value: dt.datetime | None) -> dt.datetime | None:
    """A stored timestamp (naive UTC) in the server's time zone (TZ)."""
    return value.replace(tzinfo=dt.UTC).astimezone() if value else None


def stars(rating: float | None) -> str:
    """3.5 → "★★★½". Empty when not rated."""
    if rating is None:
        return ""
    whole = int(rating)
    return "★" * whole + ("½" if rating - whole else "") or "0★"


def printed_barcode(gtin: str | None) -> str | None:
    """A stored 14-digit GTIN as it's printed: UPC-A (12 digits) or EAN-13."""
    if not gtin:
        return None
    core = gtin.lstrip("0")
    return core.zfill(12) if len(core) <= 12 else core


def init_app(app: Flask) -> None:
    app.add_template_filter(money)
    app.add_template_filter(window_years)
    app.add_template_filter(vintage)
    app.add_template_filter(printed_barcode)
    app.add_template_filter(local)
    app.add_template_global(photo_url)
    app.add_template_global(fold)
    app.add_template_filter(nice_date)
    app.add_template_filter(stars)
    app.add_template_filter(TYPE_LABELS.get, "type_label")
    app.add_template_filter(WINDOW_LABELS.get, "window_label")
