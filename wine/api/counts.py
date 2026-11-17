from flask import Blueprint

from wine.api.common import parse_body, validation_failed
from wine.db import get_session
from wine.schemas.counts import (
    CountChangeIn,
    CountFinishedOut,
    CountFinishIn,
    CountOut,
    CountRackIn,
    CurrentCountOut,
)
from wine.services import counts as svc

bp = Blueprint("counts", __name__, url_prefix="/counts")


def _out(count) -> dict:
    return CountOut.dump(svc.count_state(get_session(), count))


@bp.get("/current")
def current_count():
    count = svc.current_count(get_session())
    return CurrentCountOut.dump({"count": None if count is None else _out(count)})


@bp.post("")
def start_count():
    return _out(svc.start_count(get_session())), 201


@bp.delete("/current")
def cancel_count():
    svc.cancel_count(get_session())
    return "", 204


@bp.post("/current/changes")
def add_change():
    body = parse_body(CountChangeIn)
    return _out(svc.add_change(get_session(), **body.model_dump())), 201


@bp.delete("/current/changes/<int:change_id>")
def remove_change(change_id: int):
    return _out(svc.remove_change(get_session(), change_id))


@bp.put("/current/racks")
def set_rack():
    body = parse_body(CountRackIn)
    count = svc.set_rack_counted(
        get_session(), body.storage_unit_id, body.rack_number, body.counted
    )
    return _out(count)


@bp.post("/current/finish")
def finish_count():
    body = parse_body(CountFinishIn)
    resolutions = {r.lot_id: r.resolution for r in body.resolutions}
    if len(resolutions) != len(body.resolutions):
        raise validation_failed({"resolutions": "each lot may appear only once"})
    return CountFinishedOut.dump(svc.finish_count(get_session(), resolutions))
