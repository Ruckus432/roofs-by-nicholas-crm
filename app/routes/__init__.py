from functools import wraps
from datetime import datetime

from flask import abort, request
from flask_login import current_user


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def form_str(name, default=None):
    val = request.form.get(name)
    if val is None:
        return default
    val = val.strip()
    return val or None


def form_bool(name):
    return request.form.get(name) in ("1", "on", "true", "yes")


def form_date(name):
    val = (request.form.get(name) or "").strip()
    if not val:
        return None
    try:
        return datetime.strptime(val, "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_money(val):
    """'1,234.56' / '$99' -> cents (int). Blank -> None."""
    if val is None:
        return None
    s = str(val).replace("$", "").replace(",", "").strip()
    if not s:
        return None
    try:
        return int(round(float(s) * 100))
    except ValueError:
        return None


def parse_float(val, default=0.0):
    try:
        s = str(val).replace(",", "").replace("%", "").strip()
        return float(s) if s else default
    except (TypeError, ValueError):
        return default


def cents_to_input(cents):
    if cents is None:
        return ""
    return f"{cents / 100:.2f}"


def current_board():
    """?board= on the URL, remembered in the session. ?board=all clears it."""
    from flask import session

    from ..models import BOARD_KEYS

    b = request.args.get("board")
    if b == "all":
        session.pop("board", None)
        return None
    if b in BOARD_KEYS:
        session["board"] = b
        return b
    return session.get("board") if session.get("board") in BOARD_KEYS else None
