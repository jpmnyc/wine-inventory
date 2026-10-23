from datetime import date

from flask import Blueprint

from wine.db import get_session
from wine.schemas.dashboard import DashboardOut
from wine.services.dashboard import dashboard
from wine.services.settings import get_settings

bp = Blueprint("dashboard", __name__)


@bp.get("/dashboard")
def get_dashboard():
    session = get_session()
    soon_years = get_settings(session).drink_soon_years
    return DashboardOut.dump(dashboard(session, date.today(), soon_years))
