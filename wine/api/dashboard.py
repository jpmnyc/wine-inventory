from datetime import date

from flask import Blueprint

from wine.db import get_session
from wine.schemas.dashboard import DashboardOut
from wine.services.dashboard import dashboard

bp = Blueprint("dashboard", __name__)


@bp.get("/dashboard")
def get_dashboard():
    return DashboardOut.dump(dashboard(get_session(), date.today()))
