from flask import Blueprint, abort, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from datetime import date, datetime, timedelta

from . import current_board
from ..models import PIPELINE_GROUPS, Appointment, Customer, Invoice, Job, JobEvent, Stage, Task, User, stats

bp = Blueprint("dashboard", __name__)


@bp.route("/")
def index():
    if User.query.count() == 0:
        return redirect(url_for("auth.setup"))
    if not current_user.is_authenticated:
        return redirect(url_for("auth.login"))
    return redirect(url_for("dashboard.home"))


@bp.route("/home")
@login_required
def home():
    from .. import actions

    board = current_board()

    # ---- current pipeline, grouped AccuLynx-style
    jobs = Job.query.join(Stage, Job.stage_id == Stage.id).filter(Stage.is_closed.is_(False)).all()
    if board:
        jobs = [j for j in jobs if (j.board or "retail") == board]
    board_st = [st for st in Stage.query.all() if st.in_board(board)]
    pipeline = []
    for key, letter, label, color in PIPELINE_GROUPS:
        js = [j for j in jobs if j.stage.group == key]
        in_group = [st for st in board_st if st.group == key]
        if board and len(in_group) == 1:
            label = in_group[0].name  # e.g. "Inspection Scheduled" on the inspection board
        pipeline.append({"key": key, "letter": letter, "label": label, "color": color, "count": len(js),
                         "value": sum(j.value_cents for j in js), "stages": ", ".join(st.name for st in in_group)})

    # ---- today (appointments + tasks due), in local time
    start = datetime.combine(date.today(), datetime.min.time())
    today_appts = (Appointment.query.filter(Appointment.start >= start, Appointment.start < start + timedelta(days=1))
                   .order_by(Appointment.all_day.desc(), Appointment.start).all())
    upcoming = (Appointment.query.filter(Appointment.start >= start + timedelta(days=1),
                                         Appointment.start < start + timedelta(days=7))
                .order_by(Appointment.start).all())
    if board:
        today_appts = [a for a in today_appts if a.job and (a.job.board or "retail") == board]
        upcoming = [a for a in upcoming if a.job and (a.job.board or "retail") == board]
    upcoming = upcoming[:6]
    my_tasks = (Task.query.filter(Task.done.is_(False), Task.due_date <= date.today(),
                                  or_(Task.assigned_to_id == current_user.id, Task.assigned_to_id.is_(None)))
                .order_by(Task.due_date).limit(8).all())

    # ---- activity feed with photo thumbnails for upload events
    feed = JobEvent.query.order_by(JobEvent.created_at.desc()).limit(150 if board else 30).all()
    if board:
        feed = [e for e in feed if (e.job.board or "retail") == board][:30]
    thumbs = {}
    for e in feed:
        if e.kind == "file" and "photo" in (e.text or ""):
            near = [f for f in e.job.photos if abs((f.created_at - e.created_at).total_seconds()) < 120]
            thumbs[e.id] = near[:3]

    items = actions.summary(current_user.is_admin, board)
    from ..models import BOARD_LABELS
    return render_template("dashboard.html", pipeline=pipeline, active_count=len(jobs), items=items,
                           board=board, board_label=BOARD_LABELS.get(board),
                           items_total=sum(i["count"] for i in items), today_appts=today_appts, upcoming=upcoming,
                           my_tasks=my_tasks, feed=feed, thumbs=thumbs, stats=stats())


@bp.route("/actions/<key>")
@login_required
def action_list(key):
    from .. import actions

    item = actions.BY_KEY.get(key)
    if not item or (item[5] and not current_user.is_admin):
        abort(404)
    label, icon, color = item[1], item[2], item[3]
    board = current_board()
    from ..models import BOARD_LABELS
    return render_template("action_list.html", label=label, color=color, icon_name=icon,
                           rows=actions.rows_for(key, board), board_label=BOARD_LABELS.get(board))


@bp.route("/healthz")
def healthz():
    """For the hosting service's uptime check."""
    from .. import db
    from sqlalchemy import text

    db.session.execute(text("SELECT 1"))
    return "ok"


@bp.route("/more")
@login_required
def more():
    return render_template("more.html")


@bp.route("/search")
@login_required
def search():
    q = (request.args.get("q") or "").strip()
    customers, jobs = [], []
    if q:
        like = f"%{q}%"
        customers = Customer.query.filter(or_(
            Customer.first_name.ilike(like), Customer.last_name.ilike(like),
            Customer.business_name.ilike(like), Customer.email.ilike(like),
            Customer.phone.ilike(like), Customer.street.ilike(like))).limit(30).all()
        jobs = Job.query.filter(or_(
            Job.title.ilike(like), Job.job_street.ilike(like), Job.claim_number.ilike(like))).limit(30).all()
    return render_template("search.html", q=q, customers=customers, jobs=jobs)
