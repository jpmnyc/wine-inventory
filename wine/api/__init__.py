from flask import Blueprint

from wine.api.auth import bp as auth_bp
from wine.api.backup import bp as backup_bp
from wine.api.barcode import bp as barcode_bp
from wine.api.captures import bp as captures_bp
from wine.api.counts import bp as counts_bp
from wine.api.dashboard import bp as dashboard_bp
from wine.api.health import bp as health_bp
from wine.api.lots import bp as lots_bp
from wine.api.ocr import bp as ocr_bp
from wine.api.photos import bp as photos_bp
from wine.api.reference import storage_units_bp, varietals_bp
from wine.api.settings import bp as settings_bp
from wine.api.tastings import bp as tastings_bp
from wine.api.wines import bp as wines_bp

# Every route under /api/v1 requires login unless its view is marked @public
# (see wine/auth.py).
api_v1 = Blueprint("api_v1", __name__, url_prefix="/api/v1")
api_v1.register_blueprint(health_bp)
api_v1.register_blueprint(auth_bp)
api_v1.register_blueprint(varietals_bp)
api_v1.register_blueprint(storage_units_bp)
api_v1.register_blueprint(wines_bp)
api_v1.register_blueprint(lots_bp)
api_v1.register_blueprint(tastings_bp)
api_v1.register_blueprint(dashboard_bp)
api_v1.register_blueprint(photos_bp)
api_v1.register_blueprint(ocr_bp)
api_v1.register_blueprint(barcode_bp)
api_v1.register_blueprint(backup_bp)
api_v1.register_blueprint(settings_bp)
api_v1.register_blueprint(captures_bp)
api_v1.register_blueprint(counts_bp)
