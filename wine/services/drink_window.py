"""Where a wine is in its drinking window. One pure function, used everywhere."""

import enum
from datetime import date

DEFAULT_SOON_YEARS = 1  # "drink soon" = window closes this year or within N years


class DrinkStatus(enum.StrEnum):
    UNKNOWN = "unknown"  # no window recorded
    NOT_READY = "not_ready"  # before drink_from_year
    READY = "ready"  # in the window, not closing soon
    DRINK_SOON = "drink_soon"  # in the window, closing within soon_years
    PAST = "past"  # after drink_to_year


def drink_status(
    drink_from_year: int | None,
    drink_to_year: int | None,
    today: date,
    soon_years: int = DEFAULT_SOON_YEARS,
) -> DrinkStatus:
    """Year-granular: a window "2025-2030" is open for all of 2025 through 2030.

    Either end may be missing: only `from` means ready from then on; only `to`
    means ready now until then. The vintage doesn't factor in — windows are
    entered explicitly (or prefilled by the UI later).
    """
    year = today.year
    if drink_from_year is None and drink_to_year is None:
        return DrinkStatus.UNKNOWN
    if drink_from_year is not None and year < drink_from_year:
        return DrinkStatus.NOT_READY
    if drink_to_year is not None:
        if year > drink_to_year:
            return DrinkStatus.PAST
        if drink_to_year - year <= soon_years:
            return DrinkStatus.DRINK_SOON
    return DrinkStatus.READY
