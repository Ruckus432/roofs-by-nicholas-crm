from flask import Blueprint, Response, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db, m365, mailer
from ..models import BOARD_KEYS, Company, Job, Stage, User
from . import admin_required, form_bool, form_str, parse_float

bp = Blueprint("settings", __name__, url_prefix="/settings")

COMPANY_FIELDS = ["name", "short_name", "trade", "tagline", "address", "office_phone", "cell_phone", "email",
                  "website", "prepared_by", "mascot_caption", "payment_instructions", "default_included",
                  "default_clarifications", "default_exclusions", "default_terms", "invoice_footer", "text_templates", "contract_conditions",
                  "email_from_name", "smtp_host", "smtp_user"]
COLOR_FIELDS = ["color_primary", "color_accent", "color_light", "color_gray"]
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml"}


@bp.route("/")
@login_required
@admin_required
def index():
    return render_template("settings/index.html", companies=Company.query.order_by(Company.id).all(),
                           stages=Stage.query.order_by(Stage.position).all(),
                           users=User.query.order_by(User.name).all(), mailer=mailer)


# ---------------------------------------------------------------- companies
@bp.route("/company/new", methods=["POST"])
@login_required
@admin_required
def company_new():
    co = Company(name="New company", short_name="New", prepared_by=current_user.name)
    co.users.append(current_user._get_current_object())
    db.session.add(co)
    db.session.commit()
    return redirect(url_for("settings.company", cid=co.id))


@bp.route("/company/<int:cid>", methods=["GET", "POST"])
@login_required
@admin_required
def company(cid):
    co = db.session.get(Company, cid) or abort(404)
    if request.method == "POST":
        for f in COMPANY_FIELDS:
            setattr(co, f, form_str(f))
        co.name = co.name or "Untitled company"
        for f in COLOR_FIELDS:
            val = (request.form.get(f) or "").strip()
            if len(val) in (4, 7) and val.startswith("#"):
                setattr(co, f, val)
        co.invoice_due_days = request.form.get("invoice_due_days", type=int) or 0
        co.default_tax_rate = parse_float(request.form.get("default_tax_rate"), 0.0)
        co.smtp_port = request.form.get("smtp_port", type=int)
        co.smtp_use_ssl = form_bool("smtp_use_ssl")
        co.email_bcc_self = form_bool("email_bcc_self")
        provider = request.form.get("email_provider")
        if provider in ("smtp", "m365"):
            co.email_provider = provider
        new_client = form_str("ms_client_id")
        if new_client != co.ms_client_id:
            co.ms_client_id = new_client
            m365.disconnect(co)  # a different app registration needs a fresh sign-in
        pw = request.form.get("smtp_password") or ""
        if pw.strip():
            co.smtp_password = pw.strip()
        if form_bool("clear_smtp_password"):
            co.smtp_password = None
        for which in ("wordmark", "mascot"):
            f = request.files.get(which)
            if f and f.filename:
                if f.mimetype not in IMAGE_TYPES:
                    flash(f"{which.title()} must be a PNG, JPG, GIF, WEBP or SVG image.", "error")
                    continue
                setattr(co, which, f.read())
                setattr(co, f"{which}_mime", f.mimetype)
            if form_bool(f"remove_{which}"):
                setattr(co, which, None)
        db.session.commit()
        flash("Company saved.", "ok")
        return redirect(url_for("settings.company", cid=co.id))
    return render_template("settings/company.html", co=co, configured=mailer.is_configured(co))


@bp.route("/company/<int:cid>/test-email", methods=["POST"])
@login_required
@admin_required
def test_email(cid):
    co = db.session.get(Company, cid) or abort(404)
    to = form_str("to") or current_user.email
    try:
        mailer.send(co, to, f"Test email from your CRM ({co.name})",
                    "If you can read this, email is working. Estimates and invoices will go out from this address.")
        flash(f"Test email sent to {to}.", "ok")
    except mailer.MailError as e:
        flash(str(e), "error")
    db.session.commit()  # keep a refreshed Microsoft token
    return redirect(url_for("settings.company", cid=co.id) + "#email")


# ---------------------------------------------------------------- Microsoft 365
@bp.route("/company/<int:cid>/m365/connect", methods=["POST"])
@login_required
@admin_required
def m365_connect(cid):
    co = db.session.get(Company, cid) or abort(404)
    try:
        m365.start_connect(co)
    except m365.M365Error as e:
        flash(str(e), "error")
        return redirect(url_for("settings.company", cid=co.id) + "#email")
    return redirect(url_for("settings.m365_page", cid=co.id))


@bp.route("/company/<int:cid>/m365")
@login_required
@admin_required
def m365_page(cid):
    co = db.session.get(Company, cid) or abort(404)
    code = m365.pending_code(co.id)
    if not code:
        return redirect(url_for("settings.company", cid=co.id) + "#email")
    return render_template("settings/m365_connect.html", co=co, code=code)


@bp.route("/company/<int:cid>/m365/status")
@login_required
@admin_required
def m365_status(cid):
    co = db.session.get(Company, cid) or abort(404)
    try:
        state = m365.check_connect(co)
    except m365.M365Error as e:
        return jsonify(state="error", message=str(e))
    if state == "connected":
        db.session.commit()
        flash(f"Microsoft 365 connected as {co.ms_account}. Send yourself a test email below.", "ok")
    return jsonify(state=state)


@bp.route("/company/<int:cid>/m365/disconnect", methods=["POST"])
@login_required
@admin_required
def m365_disconnect(cid):
    co = db.session.get(Company, cid) or abort(404)
    m365.cancel_connect(co.id)
    m365.disconnect(co)
    db.session.commit()
    flash("Microsoft 365 disconnected.", "ok")
    return redirect(url_for("settings.company", cid=co.id) + "#email")


@bp.route("/company/<int:cid>/image/<which>")
@login_required
def company_image(cid, which):
    co = db.session.get(Company, cid) or abort(404)
    if which not in ("wordmark", "mascot") or not getattr(co, which):
        abort(404)
    return Response(getattr(co, which), mimetype=getattr(co, f"{which}_mime") or "image/png",
                    headers={"Cache-Control": "private, max-age=300"})


@bp.route("/company/<int:cid>/delete", methods=["POST"])
@login_required
@admin_required
def company_delete(cid):
    co = db.session.get(Company, cid) or abort(404)
    if co.jobs:
        flash("This company has jobs, so it can't be deleted.", "error")
        return redirect(url_for("settings.company", cid=co.id))
    db.session.delete(co)
    db.session.commit()
    flash("Company deleted.", "ok")
    return redirect(url_for("settings.index"))


# ---------------------------------------------------------------- stages
@bp.route("/stages", methods=["POST"])
@login_required
@admin_required
def stages():
    ids = request.form.getlist("stage_id", type=int)
    for pos, sid in enumerate(ids):
        s = db.session.get(Stage, sid)
        if not s:
            continue
        s.name = (request.form.get(f"name_{sid}") or s.name).strip() or s.name
        s.color = request.form.get(f"color_{sid}") or s.color
        chosen = [b for b in request.form.getlist(f"board_{sid}") if b in BOARD_KEYS]
        if chosen:  # a stage has to be on at least one board
            s.boards = ",".join(chosen)
            s.insurance_only = chosen == ["insurance"]
        grp = request.form.get(f"group_{sid}")
        if grp in ("lead", "prospect", "approved", "completed", "invoiced", "closed"):
            s.group = grp
        s.is_closed = form_bool(f"closed_{sid}")
        s.position = pos
    new_name = form_str("new_name")
    if new_name:
        grp = request.form.get("new_group")
        db.session.add(Stage(name=new_name, color=request.form.get("new_color") or "#174666",
                             group=grp if grp in ("lead", "prospect", "approved", "completed", "invoiced") else None,
                             boards=",".join(b for b in request.form.getlist("new_board") if b in BOARD_KEYS)
                             or "insurance,retail",
                             position=len(ids)))
    db.session.commit()
    flash("Stages saved.", "ok")
    return redirect(url_for("settings.index") + "#stages")


@bp.route("/stages/<int:sid>/delete", methods=["POST"])
@login_required
@admin_required
def stage_delete(sid):
    s = db.session.get(Stage, sid) or abort(404)
    if s.auto_key:
        flash(f"“{s.name}” is used by the app automatically, so it can be renamed but not deleted.", "error")
    elif Job.query.filter_by(stage_id=s.id).count():
        flash(f"Move the jobs out of “{s.name}” before deleting it.", "error")
    else:
        db.session.delete(s)
        db.session.commit()
        flash("Stage deleted.", "ok")
    return redirect(url_for("settings.index") + "#stages")


# ---------------------------------------------------------------- users
@bp.route("/users", methods=["POST"])
@login_required
@admin_required
def user_new():
    name, email, pw = form_str("name"), (form_str("email") or "").lower(), request.form.get("password") or ""
    if not name or not email or len(pw) < 8:
        flash("Name, email and a password of 8+ characters are required.", "error")
    elif User.query.filter_by(email=email).first():
        flash("Someone already uses that email.", "error")
    else:
        role = request.form.get("role") if request.form.get("role") in ("admin", "staff", "canvasser") else (
            "admin" if form_bool("admin") else "staff")
        u = User(name=name, email=email, role=role)
        u.set_password(pw)
        u.companies = Company.query.order_by(Company.id).all()
        db.session.add(u)
        db.session.commit()
        flash(f"Added {name}. Give them the password you set; they can change it under Account.", "ok")
    return redirect(url_for("companies.users"))


@bp.route("/users/<int:uid>", methods=["POST"])
@login_required
@admin_required
def user_update(uid):
    u = db.session.get(User, uid) or abort(404)
    action = request.form.get("action")
    if u.id == current_user.id and action in ("deactivate", "staff", "canvasser"):
        flash("You can't remove your own admin access.", "error")
    elif action == "deactivate":
        u.active = False
    elif action == "activate":
        u.active = True
    elif action == "admin":
        u.role = "admin"
    elif action == "staff":
        u.role = "staff"
    elif action == "canvasser":
        u.role = "canvasser"
    elif action == "sales":
        u.is_sales = form_bool("is_sales")
        u.commission_rate = parse_float(request.form.get("commission_rate"), 0.0)
        u.commission_basis = "profit" if request.form.get("commission_basis") == "profit" else "contract"
        u.phone = form_str("phone")
    elif action == "password":
        pw = request.form.get("password") or ""
        if len(pw) < 8:
            flash("Password must be at least 8 characters.", "error")
            return redirect(url_for("companies.users"))
        u.set_password(pw)
    db.session.commit()
    flash("User updated.", "ok")
    return redirect(url_for("companies.users"))


# ---------------------------------------------------------------- backup
@bp.route("/backup.zip")
@login_required
@admin_required
def backup_zip():
    from datetime import datetime

    from ..backup import export_zip
    from ..files import upload_root

    data = export_zip(upload_root())
    name = f"Roofs-by-Nicholas-CRM-backup-{datetime.now():%Y-%m-%d}.zip"
    return Response(data, mimetype="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
