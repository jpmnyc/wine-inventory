"""A wine's country is picked from the country list, never made up on the fly.

What's typed resolves to a list entry ignoring case, accents and dots, and a
few common other names lead to theirs ("USA" → United States). Anything else
is refused, so a slip like "un" can't become a new country: new ones are added
on purpose, under Settings → Countries (wine/pages/reference.py).
"""

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wine.db import fold
from wine.models import Country, Wine
from wine.validation import ValidationError

# Other name → the list's name. Keys are written as `country_key` gives them.
# England, Scotland and Wales stay out: some people keep them as countries.
ALIASES = {
    "usa": "United States",
    "us": "United States",
    "united states of america": "United States",
    "america": "United States",
    "uk": "United Kingdom",
    "gb": "United Kingdom",
    "great britain": "United Kingdom",
    "britain": "United Kingdom",
    "czechia": "Czech Republic",
    "turkiye": "Turkey",
    "holland": "Netherlands",
    "the netherlands": "Netherlands",
    "korea": "South Korea",
    "republic of korea": "South Korea",
    "russian federation": "Russia",
    "macedonia": "North Macedonia",
    "swaziland": "Eswatini",
    "burma": "Myanmar",
    "ivory coast": "Côte d'Ivoire",
    "uae": "United Arab Emirates",
    "rsa": "South Africa",
    "nz": "New Zealand",
}

NOT_LISTED = "pick one from the list, or add it under Settings → Countries"


def country_key(name: str) -> str:
    """ "U.S.A." → "usa", "Côte d'Ivoire" → "cote d'ivoire"."""
    return re.sub(r"\s+", " ", fold(name).replace(".", "")).strip()


def aliases_by_country() -> dict[str, list[str]]:
    """List name → its other names, for the form's drop-down to match on."""
    found: dict[str, list[str]] = {}
    for alias, name in ALIASES.items():
        found.setdefault(name, []).append(alias)
    return found


def resolve_country(session: Session, typed: str) -> str:
    """The list's spelling of the country `typed` means; ValidationError if none."""
    names = {country_key(n): n for n in session.scalars(select(Country.name))}
    key = country_key(typed)
    name = names.get(key) or names.get(country_key(ALIASES.get(key, "")))
    if not key or name is None:
        raise ValidationError("country", NOT_LISTED)
    return name


def countries_for_picking(session: Session) -> list[str]:
    """Every country, those the cellar's wines come from first (most wines
    first), so typing "un" offers United States before United Arab Emirates."""
    used = session.execute(
        select(Wine.country, func.count()).group_by(Wine.country).order_by(func.count().desc())
    )
    first = [name for name, _ in used]
    rest = session.scalars(select(Country.name).order_by(Country.name))
    seen = {country_key(n) for n in first}
    return first + [n for n in rest if country_key(n) not in seen]
