"""Stand-ins until each page's task is done, plus the phone's More tab."""

from wine.pages import bp
from wine.pages.common import render

# --- placeholders until each page's task (10.3 – 10.9) ---------------------------------


def _placeholder(active: str, title: str, task: str):
    return render("placeholder.html", active=active, title=title, task=task)


@bp.get("/inbox")
def inbox():
    return _placeholder("inbox", "Inbox", "10.5")


@bp.get("/locations")
def locations():
    return _placeholder("locations", "Locations", "10.6")


@bp.get("/wines/new")
def add_wine():
    return _placeholder("add", "Add wine", "10.4")


@bp.get("/wines/<int:wine_id>/edit")
def edit_wine(wine_id: int):
    return _placeholder("cellar", "Edit wine", "10.4")


@bp.get("/capture")
def capture():
    return _placeholder("capture", "Capture", "10.8")


@bp.get("/settings")
def settings():
    return _placeholder("settings", "Settings", "10.9")


@bp.get("/more")
def more():
    """The phone's "More" tab: the links that don't fit in the bottom bar."""
    return render("more.html", active="more", title="More")
