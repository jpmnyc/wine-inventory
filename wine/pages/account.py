"""Logging in and out."""

from flask import redirect, request, url_for

from wine.auth import is_authenticated, log_in, log_out, public, safe_next
from wine.errors import APIError
from wine.pages import bp
from wine.pages.common import render
from wine.security import login_rate_limit

# --- signing in -------------------------------------------------------------------


@bp.get("/login")
@public
def login():
    next_path = safe_next(request.args.get("next"))
    if is_authenticated():
        return redirect(next_path)
    return render("login.html", "_login_form.html", next=next_path, errors={})


@bp.post("/login")
@public
@login_rate_limit
def login_submit():
    next_path = safe_next(request.form.get("next"))
    password = request.form.get("password", "")
    if not password:
        return render(
            "login.html",
            "_login_form.html",
            422,
            next=next_path,
            errors={"password": "Enter the password."},
        )
    try:
        log_in(password)
    except APIError as exc:
        # 401 counts toward the login rate limit; 503 = no password configured.
        return render(
            "login.html",
            "_login_form.html",
            exc.status,
            next=next_path,
            errors={"password": exc.message},
        )
    if request.headers.get("HX-Request"):
        return "", 204, {"HX-Redirect": next_path}
    return redirect(next_path)


@bp.post("/logout")
@public
def logout():
    log_out()
    if request.headers.get("HX-Request"):
        return "", 204, {"HX-Redirect": url_for("pages.login")}
    return redirect(url_for("pages.login"))
