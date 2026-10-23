"""/varietals and /storage-units: identical CRUD over two name lists."""

from flask import Blueprint, request

from wine.api.common import list_response, page_args, parse_body
from wine.db import get_session
from wine.schemas.reference import NameIn, StorageUnitOut, VarietalOut
from wine.services import reference as svc


def _make_blueprint(name: str, url_prefix: str, kind: svc.NamedKind, out) -> Blueprint:
    bp = Blueprint(name, __name__, url_prefix=url_prefix)

    def dump(row: dict) -> dict:
        return out.model_validate(row).model_dump()

    @bp.get("")
    def list_items():
        page = page_args()
        rows, total = svc.list_named(
            get_session(), kind, q=request.args.get("q"), limit=page.limit, offset=page.offset
        )
        return list_response([dump(r) for r in rows], total, page)

    @bp.post("")
    def create_item():
        body = parse_body(NameIn)
        return dump(svc.create_named(get_session(), kind, body.name)), 201

    @bp.get("/<int:item_id>")
    def get_item(item_id: int):
        return dump(svc.get_named(get_session(), kind, item_id))

    @bp.patch("/<int:item_id>")
    def rename_item(item_id: int):
        body = parse_body(NameIn)
        return dump(svc.rename_named(get_session(), kind, item_id, body.name))

    @bp.delete("/<int:item_id>")
    def delete_item(item_id: int):
        svc.delete_named(get_session(), kind, item_id)
        return "", 204

    return bp


varietals_bp = _make_blueprint("varietals", "/varietals", svc.VARIETALS, VarietalOut)
storage_units_bp = _make_blueprint(
    "storage_units", "/storage-units", svc.STORAGE_UNITS, StorageUnitOut
)
