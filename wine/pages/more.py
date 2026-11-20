"""The phone's More tab: the links that don't fit in the bottom bar."""

from wine.pages import bp
from wine.pages.common import render


@bp.get("/more")
def more():
    return render("more.html", active="more", title="More")
