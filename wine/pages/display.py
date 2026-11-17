"""Template filters: how numbers, types and drink windows read on the page."""

from flask import Flask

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


def init_app(app: Flask) -> None:
    app.add_template_filter(money)
    app.add_template_filter(window_years)
    app.add_template_filter(vintage)
    app.add_template_filter(TYPE_LABELS.get, "type_label")
    app.add_template_filter(WINDOW_LABELS.get, "window_label")
