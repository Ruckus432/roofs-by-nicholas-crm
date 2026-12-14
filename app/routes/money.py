"""Job costing, insurance claim tracking, commissions and reports."""
from collections import OrderedDict
from datetime import date, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db
from ..models import (COST_CATEGORIES, Estimate, Invoice, Job, JobCost, Payment, Stage, Supplement, User,
                      Vendor)
from . import admin_required, form_date, form_str, parse_money

bp = Blueprint("money", __name__)


def _job(jid):
    return db.session.get(Job, jid) or abort(404)


# ================================================================ costs
@bp.route("/jobs/<int:jid>/costs", methods=["POST"])
@login_required
def cost_add(jid):
    job = _job(jid)
    amount = parse_money(request.form.get("amount"))
    if not amount:
        flash("Enter the cost amount.", "error")
    else:
        cat = request.form.get("category")
        job.costs.append(JobCost(category=cat if cat in COST_CATEGORIES else "Other", amount_cents=amount,
                                 description=form_str("description"), reference=form_str("reference"),
                                 vendor_id=request.form.get("vendor_id", type=int) or None,
                                 cost_date=form_date("cost_date") or date.today()))
        job.log("cost", f"Recorded {cat or 'cost'} ${amount / 100:,.2f}" +
                (f" – {form_str('description')}" if form_str("description") else ""), current_user)
        db.session.commit()
        flash("Cost added.", "ok")
    return redirect(url_for("jobs.show", jid=job.id, tab="money"))


@bp.route("/costs/<int:cid>/delete", methods=["POST"])
@login_required
def cost_delete(cid):
    c = db.session.get(JobCost, cid) or abort(404)
    job = c.job
    job.log("cost", f"Removed cost ${c.amount_cents / 100:,.2f} ({c.category})", current_user)
    db.session.delete(c)
    db.session.commit()
    return redirect(url_for("jobs.show", jid=job.id, tab="money"))


# ================================================================ insurance
@bp.route("/jobs/<int:jid>/claim", methods=["POST"])
@login_required
def claim_save(jid):
    job = _job(jid)
    job.rcv_cents = parse_money(request.form.get("rcv"))
    job.acv_cents = parse_money(request.form.get("acv"))
    job.deductible_cents = parse_money(request.form.get("deductible"))
    job.mortgage_company = form_str("mortgage_company")
    db.session.commit()
    flash("Claim numbers saved.", "ok")
    return redirect(url_for("jobs.show", jid=job.id, tab="insurance"))


@bp.route("/jobs/<int:jid>/supplements", methods=["POST"])
@login_required
def supplement_add(jid):
    job = _job(jid)
    desc = form_str("description")
    if not desc:
        flash("Describe what the supplement is for.", "error")
    else:
        s = Supplement(description=desc, requested_cents=parse_money(request.form.get("requested")),
                       submitted_on=form_date("submitted_on") or date.today(), notes=form_str("notes"))
        job.supplements.append(s)
        job.log("insurance", f"Supplement submitted: {desc}" +
                (f" (${s.requested_cents / 100:,.2f})" if s.requested_cents else ""), current_user)
        db.session.commit()
        flash("Supplement added.", "ok")
    return redirect(url_for("jobs.show", jid=job.id, tab="insurance"))


@bp.route("/supplements/<int:sid>", methods=["POST"])
@login_required
def supplement_update(sid):
    s = db.session.get(Supplement, sid) or abort(404)
    job = s.job
    action = request.form.get("action")
    if action == "delete":
        db.session.delete(s)
        job.log("insurance", f"Removed supplement: {s.description}", current_user)
    elif action in ("approved", "denied", "pending"):
        s.status = action
        s.decided_on = None if action == "pending" else (form_date("decided_on") or date.today())
        if action == "approved":
            s.approved_cents = parse_money(request.form.get("approved")) or s.requested_cents or 0
        job.log("insurance", f"Supplement {action}: {s.description}" +
                (f" (${s.approved_cents / 100:,.2f})" if action == "approved" and s.approved_cents else ""),
                current_user)
    db.session.commit()
    return redirect(url_for("jobs.show", jid=job.id, tab="insurance"))


# ================================================================ commissions
@bp.route("/jobs/<int:jid>/commission", methods=["POST"])
@login_required
@admin_required
def commission_save(jid):
    job = _job(jid)
    if "salesperson_id" in request.form:
        job.salesperson_id = request.form.get("salesperson_id", type=int) or None
    override = request.form.get("override")
    if override is not None:
        job.commission_override_cents = parse_money(override)
    st = request.form.get("status")
    if st in ("pending", "approved", "paid"):
        if st != job.commission_status:
            job.log("commission", f"Commission marked {st}", current_user)
        job.commission_status = st
        job.commission_paid_on = (form_date("paid_on") or date.today()) if st == "paid" else None
    db.session.commit()
    flash("Commission updated.", "ok")
    return redirect(request.form.get("back") or url_for("jobs.show", jid=job.id, tab="money"))


@bp.route("/commissions")
@login_required
@admin_required
def commissions():
    status = request.args.get("status", "open")
    who = request.args.get("user", type=int)
    q = Job.query.filter(Job.salesperson_id.isnot(None))
    if who:
        q = q.filter(Job.salesperson_id == who)
    jobs = q.all()
    # only jobs that have actually sold
    jobs = [j for j in jobs if j.contract_cents > 0]
    if status == "open":
        jobs = [j for j in jobs if j.commission_status != "paid"]
    elif status in ("pending", "approved", "paid"):
        jobs = [j for j in jobs if j.commission_status == status]
    jobs.sort(key=lambda j: (j.salesperson.name if j.salesperson else "", j.created_at))
    totals = OrderedDict()
    for j in jobs:
        t = totals.setdefault(j.salesperson, {"count": 0, "sold": 0, "commission": 0})
        t["count"] += 1
        t["sold"] += j.revenue_cents
        t["commission"] += j.commission_cents
    reps = User.query.filter((User.is_sales.is_(True)) | (User.commission_rate > 0)).order_by(User.name).all()
    return render_template("money/commissions.html", jobs=jobs, totals=totals, status=status, who=who, reps=reps)


# ================================================================ reports
def _month_key(d):
    return f"{d.year}-{d.month:02d}"


@bp.route("/reports")
@login_required
def reports():
    today = date.today()
    company_id = request.args.get("company", type=int)
    jobs = Job.query.all()
    if company_id:
        jobs = [j for j in jobs if j.company_id == company_id]
    job_ids = {j.id for j in jobs}

    # --- sales by month (accepted estimates, by accepted date), last 12 months
    months = []
    d = today.replace(day=1)
    for _ in range(12):
        months.append(d)
        d = (d - timedelta(days=1)).replace(day=1)
    months.reverse()
    sales = OrderedDict((_month_key(m), {"month": m, "count": 0, "amount": 0, "collected": 0}) for m in months)
    for e in Estimate.query.filter(Estimate.status == "accepted").all():
        if e.job_id not in job_ids:
            continue
        when = (e.accepted_at.date() if e.accepted_at else e.issue_date)
        k = _month_key(when) if when else None
        if k in sales:
            sales[k]["count"] += 1
            sales[k]["amount"] += e.total_cents
    for p in Payment.query.filter(Payment.paid_on >= months[0]).all():
        if p.invoice.job_id in job_ids:
            k = _month_key(p.paid_on)
            if k in sales:
                sales[k]["collected"] += p.amount_cents
    sales_max = max([v["amount"] for v in sales.values()] + [v["collected"] for v in sales.values()] + [1])

    # --- by lead source and by salesperson (sold jobs)
    sold = [j for j in jobs if j.contract_cents > 0]
    def group(keyfn):
        out = {}
        for j in jobs:
            k = keyfn(j) or "Not set"
            g = out.setdefault(k, {"leads": 0, "sold": 0, "amount": 0, "profit": 0})
            g["leads"] += 1
            if j.contract_cents > 0:
                g["sold"] += 1
                g["amount"] += j.revenue_cents
                g["profit"] += j.profit_cents
        return sorted(out.items(), key=lambda kv: -kv[1]["amount"])
    by_source = group(lambda j: j.lead_source or (j.customer.source if j.customer else None))
    by_rep = group(lambda j: j.salesperson.name if j.salesperson else None)

    # --- profitability of finished jobs
    done_stage_ids = {s.id for s in Stage.query.filter(Stage.auto_key.in_(["paid", "invoiced"])).all()}
    finished = [j for j in sold if j.stage_id in done_stage_ids or j.completed_date]
    finished.sort(key=lambda j: j.completed_date or today, reverse=True)
    fin_rev = sum(j.revenue_cents for j in finished)
    fin_cost = sum(j.cost_cents for j in finished)

    # --- receivables aging
    aging = OrderedDict((k, {"count": 0, "amount": 0}) for k in ["Current", "1–30 days", "31–60 days",
                                                                 "61–90 days", "90+ days"])
    for inv in Invoice.query.filter(Invoice.status != "void").all():
        if inv.job_id not in job_ids or inv.balance_cents <= 0:
            continue
        due = inv.due_date or inv.issue_date
        late = (today - due).days if due else 0
        k = ("Current" if late <= 0 else "1–30 days" if late <= 30 else "31–60 days" if late <= 60
             else "61–90 days" if late <= 90 else "90+ days")
        aging[k]["count"] += 1
        aging[k]["amount"] += inv.balance_cents

    # --- pipeline
    pipeline = []
    for s in Stage.query.filter_by(is_closed=False).order_by(Stage.position).all():
        js = [j for j in jobs if j.stage_id == s.id]
        pipeline.append((s, len(js), sum(j.value_cents for j in js)))
    pipe_max = max([v for _, _, v in pipeline] + [1])

    return render_template("money/reports.html", sales=list(sales.values()), sales_max=sales_max,
                           by_source=by_source, by_rep=by_rep, finished=finished[:40], fin_rev=fin_rev,
                           fin_cost=fin_cost, aging=aging, pipeline=pipeline, pipe_max=pipe_max,
                           company_id=company_id)


# ================================================================ owner dashboard
@bp.route("/owner")
@login_required
@admin_required
def owner():
    from datetime import datetime as _dt

    from .. import owner as o
    from ..models import BOARDS

    kind = request.args.get("period", "month")
    if kind not in ("week", "month", "year"):
        kind = "month"
    try:
        anchor = _dt.strptime(request.args.get("d", ""), "%Y-%m-%d").date()
    except ValueError:
        anchor = date.today()
    board = request.args.get("board") if request.args.get("board") in [b[0] for b in BOARDS] else None
    company_id = request.args.get("company", type=int)

    start, end, label, buckets = o.period_bounds(kind, anchor)
    p_start, p_end, p_label, _ = o.period_bounds(kind, o.shift(kind, anchor, -1))
    cur = o.compute(start, end, board, company_id, buckets)
    prev = o.compute(p_start, p_end, board, company_id)
    tiles = [
        ("New leads", "leads", "n"), ("Appointments", "appointments", "n"),
        ("Estimates sent", "estimates_sent_amt", "$"), ("Sold", "sold_amt", "$"),
        ("Jobs sold", "sold", "n"), ("Close rate", "close_rate", "%"),
        ("Average job", "avg_job", "$"), ("Invoiced", "invoiced_amt", "$"),
        ("Collected", "collected_amt", "$"), ("Gross profit", "profit_amt", "$"),
    ]
    tiles = [{"label": l, "value": cur[k], "prev": prev[k], "fmt": f, "change": o.change(cur[k], prev[k])}
             for l, k, f in tiles]
    trend_max = max([t["sold"] for t in cur["trend"]] + [t["collected"] for t in cur["trend"]] + [1])
    return render_template("money/owner.html", kind=kind, label=label, p_label=p_label, cur=cur, tiles=tiles,
                           trend_max=trend_max, start=start, end=end - timedelta(days=1),
                           prev_d=o.shift(kind, anchor, -1).isoformat(), next_d=o.shift(kind, anchor, 1).isoformat(),
                           is_current=start <= date.today() < end, board=board, company_id=company_id)
