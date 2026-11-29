"""The Cellar table (`/`, `/wines`) and Drink soon (`/drink-soon`).

Everything on screen comes from the query string, so browser tabs, bookmarks
and Back all work (DESIGN.md "Navigation"):

    q=ridge 2019    type=red,white    window=drink_soon,past (or "any")    flagged=1
    unit=3   country=Spain   region=Rioja   grape=7   stock=any   sort=-vintage

Chips and sort headers are plain links to the next state; the search box and
the selects submit one GET form. Either way the server renders the results.
"""

from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Literal
from urllib.parse import urlencode

import pydantic
from flask import request

from wine.api.common import validation_failed
from wine.db import get_session
from wine.models import WineType
from wine.pages import bp
from wine.pages.common import render
from wine.pages.phone import is_phone, phone_home
from wine.schemas.queries import SORT_VALUES
from wine.services.captures import inbox_bottles
from wine.services.drink_window import DrinkStatus
from wine.services.inventory import WineFilters, facet_counts, search_wines, totals
from wine.services.settings import get_settings

# Chip order for the drink-window group.
WINDOW_ORDER = (
    DrinkStatus.DRINK_SOON,
    DrinkStatus.PAST,
    DrinkStatus.READY,
    DrinkStatus.NOT_READY,
    DrinkStatus.UNKNOWN,
)
DRINK_SOON_WINDOWS = (DrinkStatus.DRINK_SOON.value, DrinkStatus.PAST.value)
# Sorting by these starts with the biggest first.
DESCENDING_FIRST = ("vintage", "bottles", "value")


def _csv(value: Any) -> Any:
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return value


class CellarQuery(pydantic.BaseModel):
    """The page's query string. Unknown parameters are ignored, not errors."""

    q: str = ""
    type: list[WineType] = []
    window: list[DrinkStatus | Literal["any"]] | None = None  # None: the page's default
    unit: int | None = None
    country: str | None = None
    region: str | None = None
    grape: int | None = None
    stock: Literal["in", "any"] = "in"
    flagged: bool = False
    sort: Literal[SORT_VALUES] = "producer"  # type: ignore[valid-type]

    _split = pydantic.field_validator("type", "window", mode="before")(_csv)


@dataclass(frozen=True)
class CellarState:
    path: str
    default_windows: tuple[str, ...] = ()
    q: str = ""
    types: tuple[str, ...] = ()
    windows: tuple[str, ...] = ()
    unit: int | None = None
    country: str | None = None
    region: str | None = None
    grape: int | None = None
    stock: str = "in"
    flagged: bool = False
    sort: str = "producer"

    @classmethod
    def from_query(cls, path: str, default_windows: tuple[str, ...], query: CellarQuery):
        if query.window is None:
            windows = default_windows
        else:
            chosen = {str(w) for w in query.window}
            windows = tuple(w.value for w in WINDOW_ORDER if w.value in chosen)
        return cls(
            path=path,
            default_windows=default_windows,
            q=query.q.strip(),
            types=tuple(t.value for t in WineType if t in query.type),
            windows=windows,
            unit=query.unit,
            country=query.country,
            region=query.region if query.country else None,
            grape=query.grape,
            stock=query.stock,
            flagged=query.flagged,
            sort=query.sort,
        )

    # --- URLs ---------------------------------------------------------------------

    def args(self) -> dict[str, str]:
        """The shortest query string for this state."""
        args: dict[str, Any] = {
            "q": self.q,
            "type": ",".join(self.types),
            "unit": self.unit,
            "country": self.country,
            "region": self.region,
            "grape": self.grape,
            "stock": "any" if self.stock == "any" else None,
            "flagged": "1" if self.flagged else None,
            "sort": None if self.sort == "producer" else self.sort,
        }
        if self.windows != self.default_windows:
            args["window"] = ",".join(self.windows) or "any"
        return {k: str(v) for k, v in args.items() if v not in (None, "")}

    def url(self, **changes: Any) -> str:
        args = replace(self, **changes).args()
        return f"{self.path}?{urlencode(args, safe=',')}" if args else self.path

    def toggle_type(self, value: str) -> str:
        chosen = set(self.types) ^ {value}
        return self.url(types=tuple(t.value for t in WineType if t.value in chosen))

    def toggle_window(self, value: str) -> str:
        chosen = set(self.windows) ^ {value}
        return self.url(windows=tuple(w.value for w in WINDOW_ORDER if w.value in chosen))

    def toggle_flagged(self) -> str:
        return self.url(flagged=not self.flagged)

    def toggle_unit(self, unit_id: int) -> str:
        return self.url(unit=None if self.unit == unit_id else unit_id)

    def sort_url(self, key: str) -> str:
        if self.sort_key == key:
            return self.url(sort=key if self.sort_descending else f"-{key}")
        return self.url(sort=f"-{key}" if key in DESCENDING_FIRST else key)

    def cleared_url(self) -> str:
        """No search or filters (keeps the sort and the page's own window preset)."""
        return CellarState(self.path, self.default_windows, sort=self.sort).url(
            windows=self.default_windows
        )

    # --- for the template and the query ----------------------------------------------

    @property
    def sort_key(self) -> str:
        return self.sort.removeprefix("-")

    @property
    def sort_descending(self) -> bool:
        return self.sort.startswith("-")

    @property
    def filtered(self) -> bool:
        return self != CellarState(
            self.path, self.default_windows, windows=self.default_windows, sort=self.sort
        )

    def filters(self) -> WineFilters:
        return WineFilters(
            q=self.q or None,
            types=[WineType(t) for t in self.types],
            country=self.country,
            region=self.region,
            varietal_id=self.grape,
            storage_unit_id=self.unit,
            in_stock="any" if self.stock == "any" else "true",
            drink_statuses=[DrinkStatus(w) for w in self.windows],
            flagged=self.flagged,
        )


def _parse_query() -> CellarQuery:
    # Empty fields (an unset select, a cleared search box) mean "not given".
    args = {k: v for k, v in request.args.to_dict().items() if v.strip()}
    try:
        return CellarQuery.model_validate(args)
    except pydantic.ValidationError as exc:
        fields = {".".join(map(str, e["loc"])): e["msg"] for e in exc.errors(include_url=False)}
        raise validation_failed(fields) from None


def _cellar_page(*, path: str, title: str, active: str, default_windows: tuple[str, ...]):
    state = CellarState.from_query(path, default_windows, _parse_query())
    session = get_session()
    today = date.today()
    soon_years = get_settings(session).drink_soon_years
    filters = state.filters()
    wines, _ = search_wines(
        session, filters, sort=state.sort, limit=None, today=today, soon_years=soon_years
    )
    return render(
        "cellar.html",
        "_cellar_results.html",
        title=title,
        active=active,
        state=state,
        wines=wines,
        facets=facet_counts(session, filters, today=today, soon_years=soon_years),
        totals=totals(session, filters, today=today, soon_years=soon_years),
        inbox_bottles=inbox_bottles(session),
        window_order=[w.value for w in WINDOW_ORDER],
        wine_types=[t.value for t in WineType],
    )


@bp.get("/")
def home():
    """The Cellar; on a phone, Opened one's search (wine/pages/phone.py)."""
    if is_phone():
        return phone_home()
    return cellar()


@bp.get("/wines")
def cellar():
    return _cellar_page(path="/wines", title="Cellar", active="cellar", default_windows=())


@bp.get("/drink-soon")
def drink_soon():
    return _cellar_page(
        path="/drink-soon",
        title="Drink soon",
        active="drink-soon",
        default_windows=DRINK_SOON_WINDOWS,
    )
