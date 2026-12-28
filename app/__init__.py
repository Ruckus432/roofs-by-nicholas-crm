import os
import secrets
from datetime import date, datetime

from flask import Flask, abort, request, session
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from markupsafe import Markup
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


db = SQLAlchemy(model_class=Base)
login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = None


def _database_url():
    url = os.environ.get("DATABASE_URL", "sqlite:///crm.db")
    # Render/Heroku style URLs use postgres://, SQLAlchemy wants postgresql://
    # and we use the psycopg (v3) driver.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
    return url


def _add_missing_columns():
    """create_all() makes new tables but not new columns. Add any columns an update introduced,
    so an existing crm.db keeps working after new files are copied in."""
    from sqlalchemy import inspect, text

    insp = inspect(db.engine)
    with db.engine.begin() as conn:
        for table in db.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                coltype = col.type.compile(dialect=db.engine.dialect)
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {coltype}'))
                default = col.info.get("upgrade_value", getattr(col.default, "arg", None))
                if default is not None and not callable(default):
                    conn.execute(text(f'UPDATE "{table.name}" SET "{col.name}" = :v'), {"v": default})


def _assign_everyone_to_all_companies():
    """The first time an existing CRM gets user-per-company lists, put everyone on every company
    so nobody disappears from a company page. Admins can narrow it down under Users."""
    from .models import Company, User

    companies = Company.query.all()
    for u in User.query.all():
        u.companies = list(companies)
    db.session.commit()


def _local_secret(folder):
    """On a personal computer there's no env var, so keep a random key in the instance folder."""
    path = os.path.join(folder, "secret_key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


def create_app(config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
        SQLALCHEMY_DATABASE_URI=_database_url(),
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
        MAX_CONTENT_LENGTH=1024 * 1024 * 1024,  # phone photos, and full backups with photos when restoring
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0") == "1",
        WTF_CSRF_ENABLED=True,
        UPLOAD_FOLDER=os.environ.get("UPLOAD_FOLDER"),  # defaults to instance/uploads
    )
    if config:
        app.config.update(config)
    os.makedirs(app.instance_path, exist_ok=True)
    if not os.environ.get("SECRET_KEY") and not (config or {}).get("SECRET_KEY"):
        app.config["SECRET_KEY"] = _local_secret(app.instance_path)

    if os.environ.get("BEHIND_PROXY") == "1":
        # Online hosts (Render) sit in front of the app; trust their https / client-address headers
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    login_manager.init_app(app)

    from . import models  # noqa: F401
    from .routes import (auth, calendars, canvass, companies, contact, contracts, customers, dashboard, estimates, files,
                         invoices, jobs, leads, money, orders, payments, schedule, settings, sign)

    for bp in (auth.bp, dashboard.bp, customers.bp, jobs.bp, estimates.bp, invoices.bp, settings.bp, files.bp,
               schedule.bp, orders.bp, money.bp, sign.bp, contact.bp, contracts.bp, canvass.bp, calendars.bp, leads.bp,
               companies.bp, payments.bp):
        app.register_blueprint(bp)

    @app.before_request
    def canvasser_gate():
        """Canvassers (hired door knockers) only get the canvassing pages and their own account."""
        from flask import redirect, url_for
        from flask_login import current_user

        ep = request.endpoint or ""
        if not current_user.is_authenticated or not getattr(current_user, "is_canvasser", False):
            return None
        if ep.startswith(("canvass.", "auth.", "sign.")) or ep in ("static", "dashboard.healthz", "contracts.sign_page", "contracts.logo", "calendars.feed",
                                                                 "payments.pay_page", "payments.pay_start",
                                                                 "payments.pay_done", "payments.logo"):
            return None
        if request.method == "GET":
            return redirect(url_for("canvass.map_view"))
        abort(403)

    _register_csrf(app)
    _register_filters(app)

    with app.app_context():
        from sqlalchemy import inspect

        had_user_company = inspect(db.engine).has_table("user_company")
        db.create_all()
        _add_missing_columns()
        if not had_user_company:
            _assign_everyone_to_all_companies()
        from .seed import ensure_brand_assets, ensure_company_contacts, ensure_contract_conditions
        ensure_brand_assets()  # existing installs pick up the built-in logos
        ensure_company_contacts()
        ensure_contract_conditions()
        from .models import ensure_boards, ensure_stage_groups
        ensure_boards()
        ensure_stage_groups()
        from .contracts import ensure_contract_templates
        ensure_contract_templates()

    return app


def _register_csrf(app):
    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_urlsafe(32)
        return session["_csrf"]

    @app.before_request
    def check_csrf():
        if not app.config.get("WTF_CSRF_ENABLED"):
            return
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if (request.endpoint or "").startswith("leads.hook_") or request.endpoint == "payments.stripe_hook":
                return  # outside services; protected by the secret link (and signatures/keys)
            sent = request.form.get("_csrf") or request.headers.get("X-CSRF-Token")
            if not sent or sent != session.get("_csrf"):
                abort(400, "Your session expired. Go back, refresh the page and try again.")

    @app.context_processor
    def inject():
        from .models import BOARDS, Company

        def my_task_count():
            from flask_login import current_user
            from sqlalchemy import or_

            from .models import Task

            if not current_user.is_authenticated:
                return 0
            if not hasattr(request, "_my_tasks"):
                request._my_tasks = Task.query.filter(
                    Task.done.is_(False), Task.due_date <= date.today(),
                    or_(Task.assigned_to_id == current_user.id, Task.assigned_to_id.is_(None))).count()
            return request._my_tasks

        return {
            "my_task_count": my_task_count,
            "csrf_token": csrf_token,
            "csrf_field": lambda: Markup(f'<input type="hidden" name="_csrf" value="{csrf_token()}">'),
            "all_companies": Company.query.order_by(Company.id).all,
            "boards": BOARDS,
            "today": date.today(),
        }


def _register_filters(app):
    from .dates import day_label, long_date, numeric_date, short_date, time12

    app.add_template_filter(numeric_date, "numdate")
    app.add_template_filter(time12, "time12")
    app.add_template_filter(day_label, "daylabel")

    @app.template_filter("money")
    def money(cents):
        cents = int(cents or 0)
        sign = "-" if cents < 0 else ""
        cents = abs(cents)
        return f"{sign}${cents // 100:,}.{cents % 100:02d}"

    @app.template_filter("qty")
    def qty(value):
        if value is None:
            return ""
        value = float(value)
        return f"{value:,.0f}" if value == int(value) else f"{value:,.2f}".rstrip("0").rstrip(".")

    @app.template_filter("d")
    def fmt_date(value):
        if not value:
            return ""
        if isinstance(value, str):
            return value
        return short_date(value)

    @app.template_filter("long_date")
    def long_date_filter(value):
        if not value:
            return ""
        return long_date(value)

    @app.template_filter("ago")
    def ago(value):
        if not value:
            return ""
        delta = datetime.utcnow() - value
        days = delta.days
        if days <= 0:
            hours = delta.seconds // 3600
            return "just now" if hours == 0 else f"{hours}h ago"
        if days == 1:
            return "yesterday"
        if days < 30:
            return f"{days} days ago"
        return short_date(value)

    from . import scope as _scope

    app.add_template_filter(_scope.blocks, "scope_blocks")
    app.add_template_filter(_scope.grouped, "scope_grouped")
    app.add_template_filter(_scope.inline, "inline_bold")

    @app.template_filter("lines")
    def lines(text):
        return [ln.strip().lstrip("-•*").strip() for ln in (text or "").splitlines() if ln.strip()]

    @app.template_filter("css_str")
    def css_str(text):
        """Escape text for use inside a double-quoted CSS string."""
        return Markup((text or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
                      .replace("<", "\\3c ").replace(">", "\\3e "))

    @app.template_filter("phone_link")
    def phone_link(phone):
        return "".join(ch for ch in (phone or "") if ch.isdigit() or ch == "+")
