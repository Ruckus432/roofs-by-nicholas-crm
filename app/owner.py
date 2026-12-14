"""Owner dashboard numbers for a week, month or year, compared with the period before."""
from calendar import monthrange
from collections import OrderedDict
from datetime import date, datetime, timedelta

from .models import Appointment, Estimate, Invoice, Job, Payment


def _local(dt):
    """created_at / sent_at etc. are stored in UTC; turn them into local dates for grouping."""
    if dt is None:
        return None
    return (dt + (datetime.now() - datetime.utcnow())).date()


def period_bounds(kind, anchor):
    """(start, end_exclusive, label, buckets) for the period containing `anchor`."""
    if kind == "week":
        start = anchor - timedelta(days=(anchor.weekday() + 1) % 7)  # weeks start Sunday
        end = start + timedelta(days=7)
        label = f"Week of {start.strftime('%b')} {start.day}, {start.year}"
        buckets = [(start + timedelta(days=i), start + timedelta(days=i + 1),
                    (start + timedelta(days=i)).strftime("%a")) for i in range(7)]
    elif kind == "year":
        start = date(anchor.year, 1, 1)
        end = date(anchor.year + 1, 1, 1)
        label = str(anchor.year)
        buckets = [(date(anchor.year, m, 1), date(anchor.year + (m == 12), m % 12 + 1, 1),
                    date(anchor.year, m, 1).strftime("%b")) for m in range(1, 13)]
    else:
        start = anchor.replace(day=1)
        days = monthrange(start.year, start.month)[1]
        end = start + timedelta(days=days)
        label = f"{start.strftime('%B')} {start.year}"
        buckets = []
        d = start
        while d < end:  # week-sized slices of the month
            e = min(d + timedelta(days=7), end)
            buckets.append((d, e, f"{d.month}/{d.day}"))
            d = e
    return start, end, label, buckets


def shift(kind, anchor, n):
    if kind == "week":
        return anchor + timedelta(days=7 * n)
    if kind == "year":
        return date(anchor.year + n, 1, 1)
    m = anchor.month - 1 + n
    return date(anchor.year + m // 12, m % 12 + 1, 1)


def _in(d, start, end):
    return d is not None and start <= d < end


def compute(start, end, board=None, company_id=None, buckets=None):
    def ok(job):
        if job is None:
            return False
        if board and (job.board or "retail") != board:
            return False
        if company_id and job.company_id != company_id:
            return False
        return True

    jobs = [j for j in Job.query.all() if ok(j)]
    leads = [j for j in jobs if _in(_local(j.created_at), start, end)]
    appts = [a for a in Appointment.query.filter(Appointment.start >= datetime.combine(start, datetime.min.time()),
                                                 Appointment.start < datetime.combine(end, datetime.min.time())).all()
             if a.kind in ("inspection", "adjuster", "estimate") and ok(a.job)]
    ests = [e for e in Estimate.query.all() if ok(e.job)]
    sent = [e for e in ests if _in(_local(e.sent_at), start, end)]
    sold = [e for e in ests if e.status == "accepted" and _in(_local(e.accepted_at) or e.issue_date, start, end)]
    invoices = [i for i in Invoice.query.filter(Invoice.status != "void").all()
                if i.status != "draft" and ok(i.job) and _in(i.issue_date, start, end)]
    pays = [p for p in Payment.query.filter(Payment.paid_on >= start, Payment.paid_on < end).all() if ok(p.invoice.job)]
    finished = [j for j in jobs if _in(j.completed_date, start, end)]

    sold_amt = sum(e.total_cents for e in sold)
    out = {
        "leads": len(leads),
        "appointments": len(appts),
        "estimates_sent": len(sent),
        "estimates_sent_amt": sum(e.total_cents for e in sent),
        "sold": len(sold),
        "sold_amt": sold_amt,
        "close_rate": (len(sold) / len(sent) * 100) if sent else None,
        "avg_job": (sold_amt // len(sold)) if sold else None,
        "invoiced_amt": sum(i.total_cents for i in invoices),
        "collected_amt": sum(p.amount_cents for p in pays),
        "completed": len(finished),
        "profit_amt": sum(j.profit_cents for j in finished),
        "margin": (sum(j.profit_cents for j in finished) / sum(j.revenue_cents for j in finished) * 100)
        if finished and sum(j.revenue_cents for j in finished) else None,
    }

    # trend by bucket
    if buckets:
        trend = []
        for b_start, b_end, name in buckets:
            trend.append({
                "label": name,
                "leads": sum(1 for j in leads if _in(_local(j.created_at), b_start, b_end)),
                "sold": sum(e.total_cents for e in sold if _in(_local(e.accepted_at) or e.issue_date, b_start, b_end)),
                "collected": sum(p.amount_cents for p in pays if _in(p.paid_on, b_start, b_end)),
            })
        out["trend"] = trend

    # breakdowns
    def breakdown(keyfn):
        rows = OrderedDict()
        for j in leads:
            rows.setdefault(keyfn(j), {"leads": 0, "sold": 0, "sold_amt": 0, "collected": 0})["leads"] += 1
        for e in sold:
            r = rows.setdefault(keyfn(e.job), {"leads": 0, "sold": 0, "sold_amt": 0, "collected": 0})
            r["sold"] += 1
            r["sold_amt"] += e.total_cents
        for p in pays:
            rows.setdefault(keyfn(p.invoice.job), {"leads": 0, "sold": 0, "sold_amt": 0, "collected": 0})[
                "collected"] += p.amount_cents
        return sorted(rows.items(), key=lambda kv: (-kv[1]["sold_amt"], -kv[1]["leads"]))

    out["by_rep"] = breakdown(lambda j: j.salesperson.name if j.salesperson else "Unassigned")
    out["by_source"] = breakdown(lambda j: j.lead_source or (j.customer.source if j.customer else None) or "Not set")
    out["by_board"] = breakdown(lambda j: j.board_label or "—")
    return out


def change(cur, prev):
    """Percent change, or None when it can't be computed."""
    if cur is None or prev is None:
        return None
    if prev == 0:
        return None if cur == 0 else 100.0
    return (cur - prev) / abs(prev) * 100
