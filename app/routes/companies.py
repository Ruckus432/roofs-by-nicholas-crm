"""A page for each company (Roofs by Nicholas, Tall City Exteriors) and the team list."""
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db
from ..models import PIPELINE_GROUPS, Company, Estimate, Invoice, Job, Payment, User
from . import admin_required, form_bool, form_str, parse_float

bp = Blueprint("companies", __name__)


def _company_or_404(cid):
    return db.session.get(Company, cid) or abort(404)


# ---------------------------------------------------------------- company pages
@bp.route("/companies")
@login_required
def index():
    companies = Company.query.order_by(Company.id).all()
    if len(companies) == 1:
        return redirect(url_for("companies.show", cid=companies[0].id))
    cards = [(co, _numbers(co)) for co in companies]
    return render_template("companies/index.html", cards=cards)


@bp.route("/companies/<int:cid>")
@login_required
def show(cid):
    co = _company_or_404(cid)
    n = _numbers(co)
    open_jobs = n.pop("_open_jobs")
    pipeline = []
    for key, letter, label, color in PIPELINE_GROUPS:
        js = [j for j in open_jobs if j.stage.group == key]
        pipeline.append({"key": key, "letter": letter, "label": label, "color": color, "count": len(js),
                         "value": sum(j.value_cents for j in js)})
    recent = sorted(open_jobs, key=lambda j: j.created_at or j.stage_changed_at, reverse=True)[:10]
    open_estimates = (Estimate.query.join(Job).filter(Job.company_id == co.id, Estimate.status == "sent")
                      .order_by(Estimate.issue_date.desc()).limit(8).all())
    unpaid = [i for i in Invoice.query.join(Job).filter(Job.company_id == co.id, Invoice.status != "void")
              .order_by(Invoice.due_date).all() if i.balance_cents > 0][:8]
    team = [u for u in co.users if u.active]
    return render_template("companies/show.html", co=co, n=n, pipeline=pipeline, recent=recent,
                           open_estimates=open_estimates, unpaid=unpaid, team=team,
                           companies=Company.query.order_by(Company.id).all())


def _numbers(co):
    jobs = Job.query.filter_by(company_id=co.id).all()
    open_jobs = [j for j in jobs if j.stage and not j.stage.is_closed]
    invoices = Invoice.query.join(Job).filter(Job.company_id == co.id, Invoice.status != "void").all()
    owed = [i for i in invoices if i.balance_cents > 0]
    overdue = [i for i in owed if i.is_overdue]
    sent = Estimate.query.join(Job).filter(Job.company_id == co.id, Estimate.status == "sent").all()
    year_start = date.today().replace(month=1, day=1)
    sold = Estimate.query.join(Job).filter(Job.company_id == co.id, Estimate.status == "accepted").all()
    sold_ytd = [e for e in sold if (e.accepted_at.date() if e.accepted_at else e.issue_date or date.min) >= year_start]
    month_start = date.today().replace(day=1)
    collected = (db.session.query(db.func.coalesce(db.func.sum(Payment.amount_cents), 0))
                 .select_from(Payment).join(Invoice).join(Job).filter(Job.company_id == co.id, Payment.paid_on >= month_start).scalar())
    return {
        "_open_jobs": open_jobs,
        "active_jobs": len(open_jobs),
        "pipeline_value": sum(j.value_cents for j in open_jobs),
        "estimates_out": len(sent),
        "estimates_out_value": sum(e.total_cents for e in sent),
        "sold_ytd": sum(e.total_cents for e in sold_ytd),
        "sold_ytd_count": len(sold_ytd),
        "outstanding": sum(i.balance_cents for i in owed),
        "overdue_count": len(overdue),
        "overdue_total": sum(i.balance_cents for i in overdue),
        "collected_month": collected or 0,
        "team_count": sum(1 for u in co.users if u.active),
    }


# ---------------------------------------------------------------- users
@bp.route("/users")
@login_required
def users():
    companies = Company.query.order_by(Company.id).all()
    company_id = request.args.get("company", type=int)
    show_inactive = request.args.get("show") == "all"
    q = (request.args.get("q") or "").strip().lower()
    rows = User.query.order_by(User.name).all()
    if company_id:
        rows = [u for u in rows if any(c.id == company_id for c in u.companies)]
    if not show_inactive:
        rows = [u for u in rows if u.active]
    if q:
        rows = [u for u in rows if q in (u.name or "").lower() or q in (u.email or "").lower()
                or q in (u.phone or "")]
    counts = {co.id: sum(1 for u in co.users if u.active) for co in companies}
    return render_template("users/index.html", rows=rows, companies=companies, company_id=company_id,
                           show_inactive=show_inactive, q=q, counts=counts,
                           total=User.query.filter_by(active=True).count())


@bp.route("/users/new", methods=["GET", "POST"])
@login_required
@admin_required
def user_new():
    u = User(role="staff", active=True, color="#174666")
    companies = Company.query.order_by(Company.id).all()
    preset = request.args.get("company", type=int)
    checked = {preset} if preset else {c.id for c in companies}
    if request.method == "POST":
        error = _apply_user_form(u, new=True)
        if not error:
            db.session.add(u)
            db.session.commit()
            flash(f"Added {u.name}. Give them the password you set; they can change it under My account.", "ok")
            return redirect(url_for("companies.users"))
        db.session.rollback()
        flash(error, "error")
        checked = set(request.form.getlist("company_id", type=int))
        u = _form_echo()
    return render_template("users/form.html", u=u, new=True, companies=companies, checked=checked)


@bp.route("/users/<int:uid>", methods=["GET", "POST"])
@login_required
@admin_required
def user_edit(uid):
    u = db.session.get(User, uid) or abort(404)
    if request.method == "POST":
        error = _apply_user_form(u, new=False)
        if not error:
            db.session.commit()
            flash(f"Saved {u.name}.", "ok")
            return redirect(url_for("companies.users"))
        db.session.rollback()
        flash(error, "error")
        return redirect(url_for("companies.user_edit", uid=u.id))
    return render_template("users/form.html", u=u, new=False, companies=Company.query.order_by(Company.id).all(),
                           checked={c.id for c in u.companies})


def _form_echo():
    """What was typed, so a rejected Add-user form comes back filled in (password excepted)."""
    from types import SimpleNamespace

    return SimpleNamespace(id=None, name=form_str("name"), email=form_str("email"), phone=form_str("phone"),
                           role=request.form.get("role") if request.form.get("role") in ("admin", "canvasser") else "staff", active=True,
                           color=request.form.get("color") or "#174666", is_sales=form_bool("is_sales"),
                           commission_rate=parse_float(request.form.get("commission_rate"), 0.0),
                           commission_basis=request.form.get("commission_basis") or "contract", is_admin=False)


def _apply_user_form(u, new):
    """Copy the form onto the user. Returns an error message, or None."""
    name = form_str("name")
    email = (form_str("email") or "").lower()
    pw = request.form.get("password") or ""
    if not name or not email:
        return "Name and email are required."
    other = User.query.filter_by(email=email).first()
    if other and other.id != u.id:
        return "Someone already uses that email."
    if new and len(pw) < 8:
        return "Set a temporary password of at least 8 characters."
    if pw and len(pw) < 8:
        return "Password must be at least 8 characters."
    role = request.form.get("role") if request.form.get("role") in ("admin", "canvasser") else "staff"
    active = new or form_bool("active")
    if u.id == current_user.id and (role != "admin" or not active):
        return "You can't remove your own admin access or deactivate yourself."
    ids = set(request.form.getlist("company_id", type=int))
    companies = [c for c in Company.query.order_by(Company.id).all() if c.id in ids]
    if not companies:
        return "Pick at least one company this person works for."

    u.name, u.email, u.role, u.active = name, email, role, active
    u.phone = form_str("phone")
    color = (request.form.get("color") or "").strip()
    if len(color) == 7 and color.startswith("#"):
        u.color = color
    u.is_sales = form_bool("is_sales")
    u.commission_rate = parse_float(request.form.get("commission_rate"), 0.0)
    u.commission_basis = "profit" if request.form.get("commission_basis") == "profit" else "contract"
    u.companies = companies
    if pw:
        u.set_password(pw)
    return None
