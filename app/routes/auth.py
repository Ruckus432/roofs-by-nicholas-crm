import hmac
import os
import threading
import time

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from .. import db
from ..models import User
from ..seed import seed_defaults

bp = Blueprint("auth", __name__)

# ---- simple brute-force protection: too many wrong passwords from one address → wait
MAX_FAILS = 8
WINDOW = 15 * 60
_fails = {}
_fails_lock = threading.Lock()


def _client_ip():
    return request.remote_addr or "?"


def _locked_out():
    now = time.time()
    with _fails_lock:
        recent = [t for t in _fails.get(_client_ip(), []) if now - t < WINDOW]
        _fails[_client_ip()] = recent
        return len(recent) >= MAX_FAILS


def _record_fail():
    with _fails_lock:
        _fails.setdefault(_client_ip(), []).append(time.time())


def _clear_fails():
    with _fails_lock:
        _fails.pop(_client_ip(), None)


def _needs_setup():
    return User.query.count() == 0


def _setup_code_ok():
    """Online, the first-run page needs the SETUP_CODE from the host's settings, so a stranger who
    finds the site before you can't create the admin account. On a PC there's no code."""
    code = os.environ.get("SETUP_CODE")
    if not code:
        return True
    return hmac.compare_digest((request.form.get("setup_code") or "").strip(), code)


@bp.route("/setup", methods=["GET", "POST"])
def setup():
    if not _needs_setup():
        return redirect(url_for("auth.login"))
    error = None
    needs_code = bool(os.environ.get("SETUP_CODE"))
    if request.method == "POST":
        if _locked_out():
            error = "Too many attempts. Wait 15 minutes and try again."
        elif not _setup_code_ok():
            _record_fail()
            error = "That setup code isn't right. It's in your hosting settings (SETUP_CODE)."
        elif request.form.get("action") == "restore":
            return _restore()
        else:
            name = (request.form.get("name") or "").strip()
            email = (request.form.get("email") or "").strip().lower()
            pw = request.form.get("password") or ""
            if not name or not email:
                error = "Name and email are required."
            elif len(pw) < (10 if needs_code else 8):
                error = f"Use a password of at least {10 if needs_code else 8} characters."
            elif pw != request.form.get("password2"):
                error = "Passwords don't match."
            else:
                user = User(name=name, email=email, role="admin")
                user.set_password(pw)
                db.session.add(user)
                db.session.commit()
                seed_defaults()
                from ..models import Company
                user.companies = Company.query.order_by(Company.id).all()
                db.session.commit()
                login_user(user, remember=True)
                flash("You're all set. Next, check your company info in Settings.", "ok")
                return redirect(url_for("dashboard.home"))
    return render_template("auth/setup.html", error=error, needs_code=needs_code)


def _restore():
    from ..backup import BackupError, import_zip
    from ..files import upload_root
    from ..models import ensure_boards, ensure_stage_groups

    f = request.files.get("backup")
    if not f or not f.filename:
        return render_template("auth/setup.html", error="Choose your backup .zip file.",
                               needs_code=bool(os.environ.get("SETUP_CODE")))
    try:
        result = import_zip(f.stream, upload_root())
    except BackupError as e:
        db.session.rollback()
        return render_template("auth/setup.html", error=str(e), needs_code=bool(os.environ.get("SETUP_CODE")))
    except Exception as e:  # pragma: no cover - unexpected data problems
        db.session.rollback()
        current_app.logger.exception("restore failed")
        return render_template("auth/setup.html", error=f"The backup couldn't be restored: {e}",
                               needs_code=bool(os.environ.get("SETUP_CODE")))
    ensure_boards()
    ensure_stage_groups()
    from ..contracts import ensure_contract_templates
    ensure_contract_templates()
    t = result["tables"]
    if not t.get("user_company"):  # a backup from before users were assigned to companies
        from .. import _assign_everyone_to_all_companies
        _assign_everyone_to_all_companies()
    flash(f"Restored {t.get('customer', 0)} customers, {t.get('job', 0)} jobs and {result['files']} photos/documents. "
          "Log in with your usual email and password.", "ok")
    return redirect(url_for("auth.login"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if _needs_setup():
        return redirect(url_for("auth.setup"))
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.home"))
    error = None
    if request.method == "POST":
        if _locked_out():
            error = "Too many wrong passwords. Wait 15 minutes and try again."
        else:
            email = (request.form.get("email") or "").strip().lower()
            user = User.query.filter_by(email=email).first()
            if user and user.active and user.check_password(request.form.get("password") or ""):
                _clear_fails()
                login_user(user, remember=True)
                nxt = request.args.get("next")
                if nxt and nxt.startswith("/") and not nxt.startswith("//"):
                    return redirect(nxt)
                return redirect(url_for("dashboard.home"))
            _record_fail()
            error = "Wrong email or password."
    return render_template("auth/login.html", error=error)


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    if request.method == "POST":
        if not current_user.check_password(request.form.get("current") or ""):
            flash("Current password is wrong.", "error")
        elif len(request.form.get("new") or "") < 8:
            flash("New password must be at least 8 characters.", "error")
        elif request.form.get("new") != request.form.get("new2"):
            flash("New passwords don't match.", "error")
        else:
            current_user.set_password(request.form["new"])
            db.session.commit()
            flash("Password updated.", "ok")
            return redirect(url_for("auth.account"))
    return render_template("auth/account.html")
