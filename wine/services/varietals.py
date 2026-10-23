from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wine.models import Varietal

# Starter list; users add more through the API. Kept to widely planted grapes
# under their most common English-market names.
SEED_VARIETALS: tuple[str, ...] = (
    # Red
    "Barbera",
    "Cabernet Franc",
    "Cabernet Sauvignon",
    "Carignan",
    "Carménère",
    "Cinsault",
    "Corvina",
    "Dolcetto",
    "Gamay",
    "Grenache",
    "Malbec",
    "Merlot",
    "Montepulciano",
    "Mourvèdre",
    "Nebbiolo",
    "Nero d'Avola",
    "Petit Verdot",
    "Petite Sirah",
    "Pinot Meunier",
    "Pinot Noir",
    "Pinotage",
    "Sangiovese",
    "Syrah",
    "Tempranillo",
    "Touriga Nacional",
    "Zinfandel",
    # White
    "Albariño",
    "Chardonnay",
    "Chenin Blanc",
    "Gewürztraminer",
    "Grüner Veltliner",
    "Marsanne",
    "Moscato",
    "Pinot Blanc",
    "Pinot Grigio",
    "Riesling",
    "Roussanne",
    "Sauvignon Blanc",
    "Sémillon",
    "Torrontés",
    "Verdejo",
    "Vermentino",
    "Viognier",
)


def seed_varietals(session: Session) -> list[str]:
    """Add any seed varietals not already present (case-insensitive). Returns names added."""
    existing = {name.casefold() for name in session.scalars(select(Varietal.name))}
    added = [name for name in SEED_VARIETALS if name.casefold() not in existing]
    session.add_all(Varietal(name=name) for name in added)
    session.commit()
    return added


def count_varietals(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(Varietal)) or 0
