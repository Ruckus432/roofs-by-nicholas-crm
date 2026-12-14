"""Tasks and calendar."""
import calendar as pycal
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from .. import calsync, db
from ..models import APPOINTMENT_KINDS, Appointment, Job, Task, User, Vendor
from . import form_bool, form_date, form_str
from .calendars import sync_appt

bp = Blueprint("schedule", __name__)


def _back(default):
    nxt = request.form.get("back") or request.args.get("back")
    if nxt and nxt.startswith("/") and not nxt.startswith("//"):
        return nxt
    return default


def _users():
    return User.query.filter_by(active=True).order_by(User.name).all()


# ================================================================ tasks
@bp.route("/tasks")
@login_required
def tasks():
    show = request.args.get("show", "mine")
    q = Task.query
    if show == "mine":
        q = q.filter(Task.done.is_(False),
                     or_(Task.assigned_to_id == current_user.id, Task.assigned_to_id.is_(None)))
    elif show == "open":
        q = q.filter(Task.done.is_(False))
    elif show == "done":
        q = q.filter(Task.done.is_(True))
    items = q.all()
    if show == "done":
        items.sort(key=lambda t: t.done_at or datetime.min, reverse=True)
        items = items[:100]
    else:
        items.sort(key=lambda t: (t.due_date is None, t.due_date or date.max, t.id))
    groups = []
    if show != "done":
        today = date.today()
        buckets = [("Overdue", lambda t: t.due_date and t.due_date < today),
                   ("Today", lambda t: t.due_date == today),
                   ("This week", lambda t: t.due_date and today < t.due_date <= today + timedelta(days=7)),
                   ("Later", lambda t: t.due_date and t.due_date > today + timedelta(days=7)),
                   ("No due date", lambda t: t.due_date is None)]
        for name, test in buckets:
            g = [t for t in items if test(t)]
            if g:
                groups.append((name, g))
    else:
        groups = [("Completed", items)]
    return render_template("schedule/tasks.html", groups=groups, show=show, users=_users())


@bp.route("/tasks/new", methods=["POST"])
@login_required
def task_new():
    title = form_str("title")
    job = db.session.get(Job, request.form.get("job_id", type=int) or 0)
    if not title:
        flash("Type what needs to be done.", "error")
        return redirect(_back(url_for("schedule.tasks")))
    t = Task(title=title, notes=form_str("notes"), due_date=form_date("due_date"),
             assigned_to_id=request.form.get("assigned_to_id", type=int) or None,
             created_by_id=current_user.id, job=job)
    db.session.add(t)
    if job:
        who = db.session.get(User, t.assigned_to_id) if t.assigned_to_id else None
        job.log("task", f"Task added: {title}" + (f" (for {who.name})" if who else ""), current_user)
    db.session.commit()
    flash("Task added.", "ok")
    return redirect(_back(url_for("schedule.tasks")))


@bp.route("/tasks/<int:tid>/toggle", methods=["POST"])
@login_required
def task_toggle(tid):
    t = db.session.get(Task, tid) or abort(404)
    t.done = not t.done
    t.done_at = datetime.utcnow() if t.done else None
    if t.job and t.done:
        t.job.log("task", f"Task done: {t.title}", current_user)
    db.session.commit()
    if request.headers.get("X-Requested-With") == "fetch":
        return {"ok": True, "done": t.done}
    return redirect(_back(url_for("schedule.tasks")))


@bp.route("/tasks/<int:tid>/edit", methods=["GET", "POST"])
@login_required
def task_edit(tid):
    t = db.session.get(Task, tid) or abort(404)
    if request.method == "POST":
        if request.form.get("action") == "delete":
            db.session.delete(t)
            db.session.commit()
            flash("Task deleted.", "ok")
            return redirect(_back(url_for("schedule.tasks")))
        t.title = form_str("title") or t.title
        t.notes = form_str("notes")
        t.due_date = form_date("due_date")
        t.assigned_to_id = request.form.get("assigned_to_id", type=int) or None
        db.session.commit()
        flash("Task saved.", "ok")
        return redirect(_back(url_for("schedule.tasks")))
    return render_template("schedule/task_form.html", t=t, users=_users(), back=_back(""))


# ================================================================ calendar
def _month_arg():
    raw = request.args.get("month")
    try:
        y, m = (int(x) for x in raw.split("-"))
        return date(y, m, 1)
    except (AttributeError, ValueError):
        return date.today().replace(day=1)


@bp.route("/calendar")
@login_required
def calendar():
    view = request.args.get("view", "month")
    who = request.args.get("user", type=int)
    first = _month_arg()
    q = Appointment.query
    if who:
        q = q.filter(Appointment.assigned_to_id == who)
    if view == "list":
        start = datetime.combine(date.today(), datetime.min.time())
        appts = q.filter(Appointment.start >= start).order_by(Appointment.start).limit(200).all()
        days = {}
        for a in appts:
            days.setdefault(a.start.date(), []).append(a)
        return render_template("schedule/calendar_list.html", days=sorted(days.items()), view=view, who=who,
                               users=_users())
    cal = pycal.Calendar(firstweekday=6)  # weeks start on Sunday
    weeks = cal.monthdatescalendar(first.year, first.month)
    grid_start = datetime.combine(weeks[0][0], datetime.min.time())
    grid_end = datetime.combine(weeks[-1][-1] + timedelta(days=1), datetime.min.time())
    appts = q.filter(Appointment.start >= grid_start, Appointment.start < grid_end).order_by(Appointment.start).all()
    by_day = {}
    for a in appts:
        by_day.setdefault(a.start.date(), []).append(a)
    # tasks with due dates show on the calendar too
    tasks = Task.query.filter(Task.done.is_(False), Task.due_date >= weeks[0][0], Task.due_date <= weeks[-1][-1])
    if who:
        tasks = tasks.filter(Task.assigned_to_id == who)
    tasks_by_day = {}
    for t in tasks:
        tasks_by_day.setdefault(t.due_date, []).append(t)
    prev_m = (first - timedelta(days=1)).replace(day=1)
    next_m = (first + timedelta(days=32)).replace(day=1)
    return render_template("schedule/calendar.html", weeks=weeks, first=first, by_day=by_day,
                           tasks_by_day=tasks_by_day, prev_m=prev_m, next_m=next_m, view=view, who=who,
                           users=_users())


def _parse_dt(d, t):
    if not d:
        return None
    try:
        day = datetime.strptime(d, "%Y-%m-%d").date()
    except ValueError:
        return None
    if not t:
        return datetime.combine(day, datetime.min.time())
    try:
        tm = datetime.strptime(t, "%H:%M").time()
    except ValueError:
        tm = datetime.min.time()
    return datetime.combine(day, tm)


def _fill_appt(a):
    a.kind = request.form.get("kind") or "other"
    a.title = form_str("title")
    a.all_day = form_bool("all_day")
    day = request.form.get("date")
    a.start = _parse_dt(day, None if a.all_day else request.form.get("start_time"))
    minutes = request.form.get("duration", type=int) or 60
    a.end = None if a.all_day or not a.start else a.start + timedelta(minutes=minutes)
    end_day = request.form.get("end_date")
    if a.all_day and end_day and end_day > (day or ""):
        a.end = _parse_dt(end_day, None)
    a.assigned_to_id = request.form.get("assigned_to_id", type=int) or None
    a.crew_id = request.form.get("crew_id", type=int) or None
    a.location = form_str("location")
    a.notes = form_str("notes")


def _appt_form(a, job, error=None):
    crews = Vendor.query.filter(Vendor.kind.in_(["crew", "sub"]), Vendor.active.is_(True)).order_by(Vendor.name).all()
    return render_template("schedule/appt_form.html", a=a, job=job, kinds=APPOINTMENT_KINDS, users=_users(),
                           crews=crews, error=error, back=_back(""))


@bp.route("/calendar/new", methods=["GET", "POST"])
@login_required
def appt_new():
    job = db.session.get(Job, request.values.get("job_id", type=int) or 0)
    a = Appointment(kind=request.args.get("kind", "inspection"), assigned_to_id=current_user.id)
    if request.args.get("date"):
        a.start = _parse_dt(request.args["date"], "09:00")
    if job:
        a.location = ", ".join(p for p in [job.street, job.city_line] if p)
    if request.method == "POST":
        _fill_appt(a)
        if not a.start:
            return _appt_form(a, job, "Pick a date.")
        a.job = job
        db.session.add(a)
        if job:
            job.log("appointment", f"Scheduled {a.kind_label} for {a.start.strftime('%a %b')} {a.start.day}"
                    + ("" if a.all_day else f" at {_time(a.start)}"), current_user)
            if a.kind == "install" and not job.scheduled_date:
                job.scheduled_date = a.start.date()
        db.session.commit()
        sync_appt(a)
        flash("Added to the calendar.", "ok")
        return redirect(_back(url_for("schedule.calendar", month=a.start.strftime("%Y-%m"))))
    return _appt_form(a, job)


@bp.route("/calendar/<int:aid>", methods=["GET", "POST"])
@login_required
def appt_edit(aid):
    a = db.session.get(Appointment, aid) or abort(404)
    if request.method == "POST":
        if request.form.get("action") == "delete":
            if a.job:
                a.job.log("appointment", f"Removed {a.kind_label} on {a.start.strftime('%b')} {a.start.day}",
                          current_user)
            calsync.remove(a)
            db.session.delete(a)
            db.session.commit()
            flash("Removed from the calendar.", "ok")
            return redirect(_back(url_for("schedule.calendar")))
        _fill_appt(a)
        if not a.start:
            return _appt_form(a, a.job, "Pick a date.")
        db.session.commit()
        sync_appt(a)
        flash("Saved.", "ok")
        return redirect(_back(url_for("schedule.calendar", month=a.start.strftime("%Y-%m"))))
    return _appt_form(a, a.job)


def _time(dt):
    h = dt.hour % 12 or 12
    return f"{h}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"
