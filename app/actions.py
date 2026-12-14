"""Dashboard "Action items": things that need someone to do something.

Each item has a key, a label, an icon and a function returning rows
(job_or_None, title, subtitle, url, right_text). Rows are filtered by board.
"""
from datetime import date, datetime, timedelta

from flask import url_for
from flask_login import current_user

from .models import Appointment, Estimate, Invoice, Job, JobFile, Order, Stage, Supplement, Task


def _job_row(j, sub=None, right=None, tab=None):
    return (j, j.customer.display_name, sub or f"{j.number} · {j.title} · {j.stage.name if j.stage else ''}",
            url_for("jobs.show", jid=j.id, tab=tab) if tab else url_for("jobs.show", jid=j.id), right)


def _active_jobs():
    return Job.query.join(Stage, Job.stage_id == Stage.id).filter(Stage.is_closed.is_(False)).all()


def _in_groups(groups):
    return [j for j in _active_jobs() if j.stage and j.stage.group in groups]


def unassigned():
    return [_job_row(j) for j in _in_groups({"lead", "prospect"}) if not j.salesperson_id]


def awaiting_signature():
    rows = []
    for e in Estimate.query.filter(Estimate.status == "sent").order_by(Estimate.sent_at).all():
        days = (datetime.utcnow() - e.sent_at).days if e.sent_at else 0
        rows.append((e.job, e.job.customer.display_name,
                     f"Estimate {e.number} · sent {days} day{'s' if days != 1 else ''} ago",
                     url_for("estimates.show", eid=e.id), None))
    return rows


def approved_unscheduled():
    rows = []
    now = datetime.utcnow() - timedelta(days=1)
    for j in _in_groups({"approved"}):
        if j.board == "inspection":
            continue  # "Inspected" means done, not waiting on a crew
        has_install = any(a.kind == "install" and a.start >= now for a in j.appointments)
        if not j.scheduled_date and not has_install:
            rows.append(_job_row(j, right=f"{j.days_in_stage}d"))
    return rows


def inspections_unscheduled():
    rows = []
    now = datetime.utcnow() - timedelta(days=1)
    for j in _active_jobs():
        if j.board == "inspection" and j.stage.group == "lead":
            if not any(a.kind == "inspection" and a.start >= now for a in j.appointments):
                rows.append(_job_row(j, right=f"{j.days_in_stage}d"))
    return rows


def orders_not_sent():
    return [(o.job, o.job.customer.display_name, f"{o.label}" + (f" · {o.vendor.name}" if o.vendor else ""),
             url_for("orders.show", oid=o.id), None)
            for o in Order.query.filter(Order.status == "draft").order_by(Order.created_at).all()]


def completed_uninvoiced():
    rows = []
    for j in _active_jobs():
        done = (j.stage and j.stage.group == "completed") or j.completed_date
        if done and not any(i.status != "void" for i in j.invoices):
            rows.append(_job_row(j, tab="money"))
    return rows


def invoices_not_sent():
    return [(i.job, i.job.customer.display_name, f"Invoice {i.number} · ${i.total_cents / 100:,.2f}",
             url_for("invoices.show", iid=i.id), None)
            for i in Invoice.query.filter(Invoice.status == "draft").all() if i.total_cents > 0]


def overdue_invoices():
    rows = []
    for i in Invoice.query.filter(Invoice.status != "void").all():
        if i.balance_cents > 0 and i.is_overdue:
            late = (date.today() - i.due_date).days if i.due_date else 0
            rows.append((i.job, i.job.customer.display_name, f"Invoice {i.number} · {late} days late",
                         url_for("invoices.show", iid=i.id), f"${i.balance_cents / 100:,.2f}"))
    return rows


def supplements_pending():
    return [(s.job, s.job.customer.display_name, f"{s.description} · sent {s.submitted_on.month}/{s.submitted_on.day}",
             url_for("jobs.show", jid=s.job_id, tab="insurance"),
             f"${(s.requested_cents or 0) / 100:,.2f}" if s.requested_cents else None)
            for s in Supplement.query.filter(Supplement.status == "pending").order_by(Supplement.submitted_on).all()]


def tasks_overdue():
    return [(t.job, t.title,
             (t.job.customer.display_name + " · " if t.job else "") + f"due {t.due_date.month}/{t.due_date.day}"
             + (f" · {t.assigned_to.name}" if t.assigned_to else ""),
             url_for("schedule.task_edit", tid=t.id), None)
            for t in Task.query.filter(Task.done.is_(False), Task.due_date < date.today()).order_by(Task.due_date).all()]


def watch_list():
    jobs = [j for j in _active_jobs() if j.days_in_stage >= 14]
    jobs.sort(key=lambda j: -j.days_in_stage)
    return [_job_row(j, right=f"{j.days_in_stage}d") for j in jobs]


def no_costs():
    return [_job_row(j, sub=f"{j.number} · {j.title} · invoiced ${j.invoiced_cents / 100:,.2f}", tab="money")
            for j in Job.query.all() if j.invoiced_cents > 0 and not j.costs]


def commissions_due():
    if not current_user.is_authenticated or not current_user.is_admin:
        return []
    return [_job_row(j, sub=f"{j.salesperson.name} · {j.title}", right=f"${j.commission_cents / 100:,.2f}", tab="money")
            for j in Job.query.filter(Job.commission_status == "approved", Job.salesperson_id.isnot(None)).all()]


def photos_today():
    start = datetime.combine(date.today(), datetime.min.time())
    start_utc = start + (datetime.utcnow() - datetime.now())  # created_at is stored in UTC
    by_job = {}
    for f in JobFile.query.filter(JobFile.kind == "photo", JobFile.created_at >= start_utc).all():
        by_job.setdefault(f.job, []).append(f)
    return [_job_row(j, sub=f"{len(fs)} photo{'s' if len(fs) != 1 else ''}", tab="photos") for j, fs in by_job.items()]


def deliveries_installs():
    start = datetime.combine(date.today(), datetime.min.time())
    appts = (Appointment.query.filter(Appointment.kind.in_(["delivery", "install"]), Appointment.start >= start,
                                      Appointment.start < start + timedelta(days=7)).order_by(Appointment.start).all())
    return [(a.job, (a.job.customer.display_name if a.job else a.display_title),
             f"{a.kind_label} · {a.start.strftime('%a')} {a.start.month}/{a.start.day}" + (f" · {a.crew.name}" if a.crew else ""),
             url_for("schedule.appt_edit", aid=a.id), None) for a in appts]


# key, label, icon, color, function, admin_only, boards it applies to (None = all)
ITEMS = [
    ("unassigned", "Unassigned leads", "U", "#8E5BB5", unassigned, False, None),
    ("inspect", "Inspections not scheduled", "clipboard", "#3A7CA5", inspections_unscheduled, False, {"inspection"}),
    ("signature", "Estimates waiting on customer", "pen", "#F07D1A", awaiting_signature, False, {"insurance", "retail"}),
    ("unscheduled", "Approved, not scheduled", "A", "#3BAA35", approved_unscheduled, False, {"insurance", "retail"}),
    ("orders", "Material orders not sent", "cart", "#F07D1A", orders_not_sent, False, {"insurance", "retail"}),
    ("uninvoiced", "Completed, not invoiced", "C", "#1CA3DE", completed_uninvoiced, False, None),
    ("drafts", "Invoices not sent", "I", "#E03A3A", invoices_not_sent, False, None),
    ("overdue", "Overdue invoices", "dollar", "#E03A3A", overdue_invoices, False, None),
    ("supplements", "Supplements pending", "doc", "#8E5BB5", supplements_pending, False, {"insurance"}),
    ("deliveries", "Deliveries & installs this week", "truck", "#1CA3DE", deliveries_installs, False, {"insurance", "retail"}),
    ("tasks", "Overdue tasks", "check", "#E03A3A", tasks_overdue, False, None),
    ("watch", "Watch list (stuck 14+ days)", "eye", "#8E5BB5", watch_list, False, None),
    ("nocosts", "Invoiced jobs with no costs", "calc", "#6B7C93", no_costs, False, {"insurance", "retail"}),
    ("commissions", "Commissions approved to pay", "dollar", "#3BAA35", commissions_due, True, None),
    ("photos", "Photos uploaded today", "camera", "#F07D1A", photos_today, False, None),
]
BY_KEY = {i[0]: i for i in ITEMS}


def rows_for(key, board=None):
    item = BY_KEY[key]
    rows = item[4]()
    if board:
        rows = [r for r in rows if r[0] is not None and (r[0].board or "retail") == board]
    return [r[1:] for r in rows]


def applies(item, board):
    return board is None or item[6] is None or board in item[6]


def summary(is_admin, board=None):
    out = []
    for item in ITEMS:
        key, label, icon, color, fn, admin_only, _ = item
        if (admin_only and not is_admin) or not applies(item, board):
            continue
        out.append({"key": key, "label": label, "icon": icon, "color": color, "count": len(rows_for(key, board))})
    return out
