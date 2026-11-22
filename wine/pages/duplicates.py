"""Possible duplicates (`/duplicates`, from Settings): wines entered twice under
different spellings, and producers typed more than one way
(wine/services/duplicates.py). Every action re-renders the page's
`#duplicates` block, its message out of band.
"""

from flask import current_app, flash, request

from wine.backup import run_backup
from wine.db import get_session
from wine.exceptions import ConflictError
from wine.pages import bp
from wine.pages.common import is_fragment_request, render
from wine.services import duplicates as svc
from wine.validation import ValidationError


def _page(status: int = 200):
    session = get_session()
    return render(
        "duplicates.html",
        "_duplicates.html",
        status,
        active="settings",
        title="Possible duplicates",
        groups=svc.find_duplicate_wines(session),
        spellings=svc.find_producer_spellings(session),
        oob_flash=is_fragment_request(),
    )


def _ids(name: str) -> list[int]:
    try:
        return [int(v) for v in request.form.getlist(name)]
    except ValueError:
        raise ValidationError(name, "must be wine ids") from None


@bp.get("/duplicates")
def duplicates():
    return _page()


@bp.post("/duplicates/merge")
def merge_duplicates():
    keep = request.form.get("keep", type=int)
    merge = [i for i in _ids("wine") if i != keep]
    if keep is None or not merge:
        flash("Tick at least two wines and choose the one to keep.", "error")
        return _page(422)
    # Merging can't be undone from the app, so a backup comes first.
    if run_backup(current_app.config["DATA_DIR"]).status == "failed":
        raise ConflictError("Couldn't make a backup first, so nothing was merged.")
    wine = svc.merge_wines(get_session(), keep, merge, current_app.config["DATA_DIR"])
    n = len(merge)
    flash(f"Merged {n} wine{'s' if n != 1 else ''} into {wine.producer}.")
    return _page()


@bp.post("/duplicates/different")
def not_duplicates():
    svc.mark_not_duplicates(get_session(), _ids("wine"))
    flash("Marked as different wines; they won't be suggested again.")
    return _page()


@bp.post("/duplicates/producer")
def fix_producer_spelling():
    producer = (request.form.get("producer") or "").strip()
    if not producer:
        flash("Choose the spelling to use.", "error")
        return _page(422)
    changed = svc.rename_producer(get_session(), request.form.getlist("spelling"), producer)
    flash(f"{changed} wine{'s' if changed != 1 else ''} now use “{producer}”.")
    return _page()
