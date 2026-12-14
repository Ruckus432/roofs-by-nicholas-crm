from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db
from ..files import delete_stored
from ..models import (BOARD_KEYS, BOARDS, first_stage, APPOINTMENT_KINDS, COST_CATEGORIES, DOC_CATEGORIES, PHOTO_ALBUMS, Company, Customer, Job,
                      Stage, User, Vendor, stage_by_key)
from . import current_board, admin_required, cents_to_input, form_bool, form_date, form_str, parse_money

bp = Blueprint("jobs", __name__, url_prefix="/jobs")


def _current_board():
    return current_board()


def _filters():
    company_id = request.args.get("company", type=int)
    show_closed = request.args.get("closed") == "1"
    return company_id, show_closed


@bp.route("/")
@login_required
def board():
    company_id, show_closed = _filters()
    stages = Stage.query.order_by(Stage.position).all()
    if not show_closed:
        stages = [s for s in stages if not s.is_closed]
    group = request.args.get("group")
    if group:
        stages = [s for s in stages if s.group == group]
    board = _current_board()
    if board:
        stages = [s for s in stages if s.in_board(board)]
    q = Job.query
    if company_id:
        q = q.filter_by(company_id=company_id)
    if board:
        q = q.filter_by(board=board)
    jobs = q.order_by(Job.stage_changed_at.desc()).all()
    by_stage = {s.id: [] for s in stages}
    for j in jobs:
        if j.stage_id in by_stage:
            by_stage[j.stage_id].append(j)
    view = request.args.get("view", "board")
    from ..models import GROUP_LABELS
    return render_template("jobs/board.html", stages=stages, by_stage=by_stage, company_id=company_id,
                           show_closed=show_closed, view=view, group=group, group_label=GROUP_LABELS.get(group),
                           board=board, board_label=dict((k, l) for k, l, _ in BOARDS).get(board),
                           all_jobs=[j for j in jobs if j.stage_id in by_stage])


def _fill(job):
    job.title = form_str("title")
    job.company_id = request.form.get("company_id", type=int)
    job.job_street = form_str("job_street")
    job.job_city = form_str("job_city")
    job.job_state = form_str("job_state") or "TX"
    job.job_zip = form_str("job_zip")
    job.description = form_str("description")
    board = request.form.get("board")
    if board not in BOARD_KEYS:
        board = "insurance" if form_bool("is_insurance") else "retail"
    job.set_board(board, current_user)
    for f in ("insurance_carrier", "claim_number", "policy_number", "adjuster_name",
              "adjuster_phone", "adjuster_email"):
        setattr(job, f, form_str(f))
    job.date_of_loss = form_date("date_of_loss")
    job.deductible_cents = parse_money(request.form.get("deductible"))
    job.scheduled_date = form_date("scheduled_date")
    job.completed_date = form_date("completed_date")
    job.lead_source = form_str("lead_source")
    if "salesperson_id" in request.form:
        job.salesperson_id = request.form.get("salesperson_id", type=int) or None


def _valid(job):
    if not job.title:
        return "Give the job a name, like “Roof replacement” or “Backyard cedar fence”."
    if not job.company_id or not db.session.get(Company, job.company_id):
        return "Pick which company this job is for."
    return None


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    customer = db.session.get(Customer, request.args.get("customer_id", type=int) or 0)
    if not customer and request.method == "GET":
        customers = Customer.query.order_by(Customer.last_name, Customer.first_name).all()
        return render_template("jobs/pick_customer.html", customers=customers)
    if not customer:
        abort(400)
    # Not attached to the session until it's valid, so nothing half-filled gets saved.
    job = Job(customer_id=customer.id, company_id=request.args.get("company", type=int),
              job_street=customer.street, job_city=customer.city, job_state=customer.state or "TX",
              job_zip=customer.zip, lead_source=customer.source,
              salesperson_id=current_user.id if current_user.is_sales else None)
    job.board = _current_board() or "insurance"
    job.is_insurance = job.board == "insurance"
    error = None
    if request.method == "POST":
        _fill(job)
        error = _valid(job)
        if not error:
            job.stage_id = first_stage(job.board).id
            job.log("note", "Job created", current_user)
            db.session.add(job)
            db.session.commit()
            flash("Job created.", "ok")
            return redirect(url_for("jobs.show", jid=job.id))
    return render_template("jobs/form.html", job=job, customer=customer, error=error, cents_to_input=cents_to_input,
                           users=_active_users())


def _active_users():
    return User.query.filter_by(active=True).order_by(User.name).all()


TABS = [("overview", "Overview"), ("photos", "Photos"), ("documents", "Documents"), ("estimates", "Estimates & contracts"),
        ("orders", "Orders"), ("money", "Invoices & costs"), ("insurance", "Insurance"), ("tasks", "Tasks"),
        ("activity", "Activity")]


@bp.route("/<int:jid>")
@login_required
def show(jid):
    job = db.session.get(Job, jid) or abort(404)
    stages = [s for s in Stage.query.order_by(Stage.position).all()
              if s.in_board(job.board) or s.id == job.stage_id]
    tabs = [t for t in TABS if t[0] != "insurance" or job.board == "insurance"]
    tab = request.args.get("tab", "overview")
    if tab not in dict(tabs):
        tab = "overview"
    album = request.args.get("album")
    vendors = Vendor.query.filter(Vendor.active.is_(True)).order_by(Vendor.name).all()
    return render_template("jobs/show.html", job=job, stages=stages, tabs=tabs, tab=tab, users=_active_users(),
                           vendors=vendors, albums=PHOTO_ALBUMS, doc_categories=DOC_CATEGORIES, album=album,
                           cost_categories=COST_CATEGORIES, appt_kinds=APPOINTMENT_KINDS,
                           cents_to_input=cents_to_input)


@bp.route("/<int:jid>/edit", methods=["GET", "POST"])
@login_required
def edit(jid):
    job = db.session.get(Job, jid) or abort(404)
    error = None
    if request.method == "POST":
        _fill(job)
        error = _valid(job)
        if not error:
            db.session.commit()
            flash("Saved.", "ok")
            return redirect(url_for("jobs.show", jid=job.id))
        db.session.rollback()
        job = db.session.get(Job, jid)
    return render_template("jobs/form.html", job=job, customer=job.customer, error=error,
                           cents_to_input=cents_to_input, users=_active_users())


@bp.route("/<int:jid>/stage", methods=["POST"])
@login_required
def move(jid):
    job = db.session.get(Job, jid) or abort(404)
    stage = db.session.get(Stage, request.form.get("stage_id", type=int) or 0) or abort(400)
    job.set_stage(stage, current_user, form_str("note"))
    db.session.commit()
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, stage=stage.name)
    flash(f"Moved to {stage.name}.", "ok")
    return redirect(request.form.get("back") or url_for("jobs.show", jid=job.id))


@bp.route("/<int:jid>/note", methods=["POST"])
@login_required
def note(jid):
    job = db.session.get(Job, jid) or abort(404)
    text = form_str("text")
    if text:
        job.log("note", text, current_user)
        db.session.commit()
    return redirect(url_for("jobs.show", jid=job.id) + "#activity")


@bp.route("/<int:jid>/delete", methods=["POST"])
@login_required
@admin_required
def delete(jid):
    job = db.session.get(Job, jid) or abort(404)
    cid = job.customer_id
    if any(inv.payments for inv in job.invoices):
        flash("This job has payments recorded, so it can't be deleted. Move it to Lost or Paid instead.", "error")
        return redirect(url_for("jobs.show", jid=jid))
    for f in job.files:
        delete_stored(f)
    from .. import calsync
    for a in job.appointments:
        calsync.remove(a)
    db.session.delete(job)
    db.session.commit()
    flash("Job deleted.", "ok")
    return redirect(url_for("customers.show", cid=cid))
