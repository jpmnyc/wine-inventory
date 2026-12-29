"""Storage units (`/storage`), grapes (`/varietals`) and countries (`/countries`):
add, rename, delete.

The same page for both, like the API (wine/api/reference.py). Each shows what
uses an entry; delete is disabled while anything does. Every action
re-renders the page's `#reference` list; `?edit=<id>` shows one row as a
rename form.
"""

from dataclasses import dataclass

from flask import flash, request

from wine.db import get_session
from wine.exceptions import ConflictError
from wine.pages import bp
from wine.pages.common import is_fragment_request, render
from wine.services import reference as svc
from wine.validation import ValidationError

LIST_LIMIT = 1000  # every entry on one page: these lists are tens to hundreds long


@dataclass(frozen=True)
class RefPage:
    kind: svc.NamedKind
    endpoint: str  # "storage" → pages.storage, pages.storage_add, …
    title: str
    noun: str  # "storage unit", "grape"
    hint: str


PAGES = {
    "storage": RefPage(
        svc.STORAGE_UNITS, "storage", "Storage units", "storage unit",
        "Fridges, racks and rooms where bottles live. Racks within a unit are typed per bottle.",
    ),
    "varietals": RefPage(
        svc.VARIETALS, "varietals", "Grapes", "grape",
        "Offered when you type a wine's grapes; new ones are added from the wine form too.",
    ),
    "countries": RefPage(
        svc.COUNTRIES, "countries", "Countries", "country",
        "A wine's country is picked from this list. Add one here if it's missing; "
        "renaming one renames it on its wines.",
    ),
}  # fmt: skip


def _error_message(page: RefPage, exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        blank = exc.message in ("is required", "must not be blank")
        return "Enter a name." if blank else f"The name {exc.message}."
    # ConflictError: "A varietal named 'Syrah' …" in the page's words, "A grape named …".
    return exc.message.replace(page.kind.label, page.noun, 1)


def _page(page: RefPage, status: int = 200, **extra):
    items, _ = svc.list_named(get_session(), page.kind, q=None, limit=LIST_LIMIT, offset=0)
    edit = request.args.get("edit", type=int)
    return render(
        "reference.html",
        "_reference.html",
        status,
        active="settings",
        title=page.title,
        ref=page,
        items=items,
        edit=extra.pop("edit", edit),
        oob_flash=is_fragment_request(),
        errors=extra.pop("errors", {}),
        **extra,
    )


def _register(page: RefPage) -> None:
    base = f"/{page.endpoint}"

    def show():
        return _page(page)

    def add():
        name = request.form.get("name", "")
        try:
            item = svc.create_named(get_session(), page.kind, name)
        except (ValidationError, ConflictError) as exc:
            get_session().rollback()
            return _page(page, 422, errors={"new": _error_message(page, exc)}, new_name=name)
        flash(f"Added {item['name']}.")
        return _page(page)

    def rename(item_id: int):
        name = request.form.get("name", "")
        try:
            item = svc.rename_named(get_session(), page.kind, item_id, name)
        except (ValidationError, ConflictError) as exc:
            get_session().rollback()
            return _page(
                page, 422, edit=item_id, errors={item_id: _error_message(page, exc)}, edit_name=name
            )
        flash(f"Renamed to {item['name']}.")
        return _page(page, edit=None)

    def delete(item_id: int):
        name = svc.get_named(get_session(), page.kind, item_id)["name"]
        svc.delete_named(get_session(), page.kind, item_id)  # in use: 409 to #flash
        flash(f"Deleted {name}.")
        return _page(page)

    bp.add_url_rule(base, page.endpoint, show)
    bp.add_url_rule(base, f"{page.endpoint}_add", add, methods=["POST"])
    bp.add_url_rule(f"{base}/<int:item_id>", f"{page.endpoint}_rename", rename, methods=["PATCH"])
    bp.add_url_rule(f"{base}/<int:item_id>", f"{page.endpoint}_delete", delete, methods=["DELETE"])


for _page_def in PAGES.values():
    _register(_page_def)
