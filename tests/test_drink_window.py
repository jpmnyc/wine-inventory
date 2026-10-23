from datetime import date

import pytest

from wine.services.drink_window import DrinkStatus, drink_status

TODAY = date(2026, 10, 22)
S = DrinkStatus


@pytest.mark.parametrize(
    ("frm", "to", "expected"),
    [
        # no window
        (None, None, S.UNKNOWN),
        # both ends
        (2028, 2035, S.NOT_READY),
        (2027, 2035, S.NOT_READY),  # opens next year
        (2026, 2035, S.READY),  # opens this year
        (2020, 2035, S.READY),
        (2020, 2028, S.READY),  # closes in 2 years: not yet "soon"
        (2020, 2027, S.DRINK_SOON),  # closes next year
        (2020, 2026, S.DRINK_SOON),  # closes this year
        (2020, 2025, S.PAST),
        (2026, 2026, S.DRINK_SOON),  # one-year window, this year
        (2027, 2027, S.NOT_READY),
        # only "from"
        (2030, None, S.NOT_READY),
        (2026, None, S.READY),
        (2000, None, S.READY),
        # only "to"
        (None, 2040, S.READY),
        (None, 2027, S.DRINK_SOON),
        (None, 2025, S.PAST),
    ],
)
def test_drink_status(frm, to, expected):
    assert drink_status(frm, to, TODAY) is expected


@pytest.mark.parametrize(
    ("soon_years", "expected"),
    [(0, S.READY), (1, S.READY), (2, S.DRINK_SOON), (3, S.DRINK_SOON)],
)
def test_soon_horizon_is_configurable(soon_years, expected):
    assert drink_status(2020, 2028, TODAY, soon_years=soon_years) is expected


def test_soon_horizon_zero_means_only_final_year():
    assert drink_status(2020, 2026, TODAY, soon_years=0) is S.DRINK_SOON
    assert drink_status(2020, 2027, TODAY, soon_years=0) is S.READY


def test_status_values_are_api_strings():
    assert [s.value for s in S] == ["unknown", "not_ready", "ready", "drink_soon", "past"]
