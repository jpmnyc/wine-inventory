"""Stats (`/stats`): the bottles in stock as two pies, by country and by type.

The pies are drawn on the server as SVG paths, so there is no chart library.
Each slice and legend row links to the Cellar filtered to that slice.
"""

import math
from dataclasses import dataclass
from urllib.parse import urlencode

from flask import url_for

from wine.db import get_session
from wine.pages import bp
from wine.pages.common import render
from wine.pages.display import TYPE_LABELS
from wine.services.dashboard import by_country, by_type

# Countries past this many fold into one "Other" slice: more slices than this
# stop reading as a pie (and run out of distinguishable colours).
MAX_COUNTRY_SLICES = 6
RADIUS = 100


@dataclass
class Slice:
    label: str
    bottles: int
    color: str  # a CSS colour, usually var(--...)
    href: str | None = None
    note: str = ""  # e.g. the countries folded into "Other"
    percent: str = ""
    path: str = ""  # SVG path; "" with `full` set for a single slice
    full: bool = False


def _point(angle: float) -> str:
    return f"{RADIUS * math.cos(angle):.2f} {RADIUS * math.sin(angle):.2f}"


def _percent(part: int, total: int) -> str:
    share = 100 * part / total
    return "<1%" if share < 1 else f"{round(share)}%"


def lay_out(slices: list[Slice]) -> list[Slice]:
    """Fill in each slice's share and SVG path, clockwise from 12 o'clock."""
    total = sum(s.bottles for s in slices)
    angle = -math.pi / 2
    for s in slices:
        s.percent = _percent(s.bottles, total)
        if s.bottles == total:
            s.full = True
            continue
        sweep = 2 * math.pi * s.bottles / total
        large = 1 if sweep > math.pi else 0
        end = angle + sweep
        s.path = f"M0 0L{_point(angle)}A{RADIUS} {RADIUS} 0 {large} 1 {_point(end)}Z"
        angle = end
    return slices


def _cellar(**query: str) -> str:
    return f"{url_for('pages.home')}?{urlencode(query)}"


def country_slices(rows: list[dict]) -> list[Slice]:
    shown, rest = rows[:MAX_COUNTRY_SLICES], rows[MAX_COUNTRY_SLICES:]
    if len(rest) == 1:  # an "Other" of one country is just that country
        shown, rest = rows, []
    slices = [
        Slice(r["country"], r["bottles"], f"var(--series-{i})", _cellar(country=r["country"]))
        for i, r in enumerate(shown, start=1)
    ]
    if rest:
        slices.append(
            Slice(
                f"Other ({len(rest)} countries)",
                sum(r["bottles"] for r in rest),
                "var(--series-other)",
                note=", ".join(r["country"] for r in rest),
            )
        )
    return lay_out(slices)


def type_slices(rows: list[dict]) -> list[Slice]:
    return lay_out(
        [
            Slice(
                TYPE_LABELS[r["wine_type"]],
                r["bottles"],
                f"var(--type-{r['wine_type']})",
                _cellar(type=r["wine_type"]),
            )
            for r in rows
        ]
    )


@bp.get("/stats")
def stats():
    session = get_session()
    countries = country_slices(by_country(session))
    types = type_slices(by_type(session))
    return render(
        "stats.html",
        active="stats",
        title="Stats",
        bottles=sum(s.bottles for s in types),
        pies=[("By country", countries), ("By type", types)],
        radius=RADIUS,
    )
