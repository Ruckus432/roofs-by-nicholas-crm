"""Material orders, work orders, and the suppliers/crews they go to."""
from datetime import datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db
from ..models import (ORDER_STATUSES, VENDOR_KINDS, Appointment, Estimate, Job, JobCost, Order, OrderItem, Vendor,
                      next_number)
from ..pdf import render_html
from . import form_date, form_str, parse_float, parse_money
from .docs import email_view, pdf_response

bp = Blueprint("orders", __name__)

MATERIAL_WORDS = ("material", "shingle", "underlay", "flashing", "accessor", "vent", "drip", "starter", "ridge",
                  "valley", "nail", "ice", "fence", "post", "picket", "rail", "gate", "panel", "hardware", "concrete")


def _get(oid):
    return db.session.get(Order, oid) or abort(404)


def _looks_like_material(item):
    text = f"{item.section or ''} {item.description}".lower()
    if "labor" in text or "install" in (item.section or "").lower():
        return False
    return any(w in text for w in MATERIAL_WORDS)


# ================================================================ orders
@bp.route("/orders")
@login_required
def index():
    kind = request.args.get("kind")
    q = Order.query
    if kind in ("material", "work"):
        q = q.filter_by(kind=kind)
    orders = q.order_by(Order.created_at.desc()).limit(300).all()
    return render_template("orders/index.html", orders=orders, kind=kind)


@bp.route("/orders/new", methods=["POST"])
@login_required
def new():
    job = db.session.get(Job, request.form.get("job_id", type=int) or 0) or abort(400)
    kind = "work" if request.form.get("kind") == "work" else "material"
    est = db.session.get(Estimate, request.form.get("estimate_id", type=int) or 0)
    if not est:
        accepted = [e for e in job.estimates if e.status == "accepted"]
        est = (accepted or job.estimates or [None])[0]
    prefix = "MO" if kind == "material" else "WO"
    o = Order(job=job, kind=kind, number=next_number(Order, prefix), estimate=est,
              needed_date=job.scheduled_date)
    db.session.add(o)
    if kind == "work" and est:
        o.scope = est.scope_of_work
    if est:
        items = [i for i in est.items if _looks_like_material(i)] if kind == "material" else list(est.items)
        if kind == "material" and not items:
            items = list(est.items)
        for pos, it in enumerate(items):
            o.items.append(OrderItem(description=it.description, quantity=it.quantity, unit=it.unit, position=pos))
    last = (Order.query.filter(Order.kind == kind, Order.vendor_id.isnot(None))
            .order_by(Order.created_at.desc()).first())
    if last:
        o.vendor_id = last.vendor_id  # most people use the same supplier/crew most of the time
    job.log("order", f"Started {o.label}", current_user)
    db.session.commit()
    return redirect(url_for("orders.edit", oid=o.id))


def _read_items():
    descs = request.form.getlist("oi_desc")
    qtys = request.form.getlist("oi_qty")
    units = request.form.getlist("oi_unit")
    notes = request.form.getlist("oi_notes")
    out = []
    for i, d in enumerate(descs):
        d = (d or "").strip()
        if not d:
            continue
        out.append(OrderItem(description=d, quantity=parse_float(qtys[i] if i < len(qtys) else 1, 1.0),
                             unit=(units[i].strip() if i < len(units) else "") or None,
                             notes=(notes[i].strip() if i < len(notes) else "") or None, position=len(out)))
    return out


@bp.route("/orders/<int:oid>/edit", methods=["GET", "POST"])
@login_required
def edit(oid):
    o = _get(oid)
    if request.method == "POST":
        vid = request.form.get("vendor_id")
        if vid == "new" and form_str("new_vendor_name"):
            v = Vendor(name=form_str("new_vendor_name"), email=form_str("new_vendor_email"),
                       phone=form_str("new_vendor_phone"), kind="supplier" if o.kind == "material" else "crew")
            db.session.add(v)
            db.session.flush()
            o.vendor_id = v.id
        else:
            o.vendor_id = request.form.get("vendor_id", type=int) or None
        o.order_date = form_date("order_date") or o.order_date
        o.needed_date = form_date("needed_date")
        o.product_line = form_str("product_line")
        o.color = form_str("color")
        o.scope = form_str("scope")
        o.instructions = form_str("instructions")
        o.notes = form_str("notes")
        o.items.clear()
        db.session.flush()
        for it in _read_items():
            o.items.append(it)
        db.session.commit()
        flash("Saved.", "ok")
        if request.form.get("then") == "email":
            return redirect(url_for("orders.email", oid=o.id))
        return redirect(url_for("orders.show", oid=o.id))
    kinds = ["supplier"] if o.kind == "material" else ["crew", "sub"]
    vendors = Vendor.query.filter(Vendor.kind.in_(kinds), Vendor.active.is_(True)).order_by(Vendor.name).all()
    if o.vendor and o.vendor not in vendors:
        vendors.append(o.vendor)
    return render_template("orders/edit.html", o=o, vendors=vendors)


@bp.route("/orders/<int:oid>")
@login_required
def show(oid):
    o = _get(oid)
    return render_template("orders/show.html", o=o, preview=render_html(o, "order"),
                           statuses=ORDER_STATUSES[o.kind])


@bp.route("/orders/<int:oid>/pdf")
@login_required
def pdf(oid):
    return pdf_response(_get(oid), "order", download=request.args.get("download") == "1")


@bp.route("/orders/<int:oid>/email", methods=["GET", "POST"])
@login_required
def email(oid):
    o = _get(oid)
    return email_view(o, "order", url_for("orders.show", oid=o.id), lambda doc: None)


@bp.route("/orders/<int:oid>/status", methods=["POST"])
@login_required
def status(oid):
    o = _get(oid)
    new = request.form.get("status")
    if new not in ORDER_STATUSES[o.kind]:
        abort(400)
    o.status = new
    o.job.log("order", f"{o.label} marked {new}", current_user)
    if o.kind == "work" and new == "scheduled" and o.needed_date:
        exists = any(a.kind == "install" and a.start.date() == o.needed_date for a in o.job.appointments)
        if not exists:
            db.session.add(Appointment(job=o.job, kind="install", all_day=True, crew_id=o.vendor_id,
                                       start=datetime.combine(o.needed_date, datetime.min.time()),
                                       location=", ".join(p for p in [o.job.street, o.job.city_line] if p),
                                       notes=f"{o.label}"))
            flash("Added the install day to the calendar.", "ok")
    db.session.commit()
    return redirect(url_for("orders.show", oid=o.id))


@bp.route("/orders/<int:oid>/cost", methods=["POST"])
@login_required
def add_cost(oid):
    """Record the supplier's invoice / crew's bill for this order as a job cost."""
    o = _get(oid)
    amount = parse_money(request.form.get("amount"))
    if not amount:
        flash("Enter the amount.", "error")
        return redirect(url_for("orders.show", oid=o.id))
    o.job.costs.append(JobCost(order_id=o.id, vendor_id=o.vendor_id, amount_cents=amount,
                               category="Materials" if o.kind == "material" else "Labor",
                               description=f"{o.label}" + (f" – {o.vendor.name}" if o.vendor else ""),
                               reference=form_str("reference"), cost_date=form_date("cost_date") or o.order_date))
    o.job.log("cost", f"Recorded cost ${amount / 100:,.2f} for {o.label}", current_user)
    db.session.commit()
    flash("Cost recorded on the job.", "ok")
    return redirect(url_for("orders.show", oid=o.id))


@bp.route("/orders/<int:oid>/delete", methods=["POST"])
@login_required
def delete(oid):
    o = _get(oid)
    job = o.job
    for c in JobCost.query.filter_by(order_id=o.id):
        c.order_id = None
    job.log("order", f"Deleted {o.label}", current_user)
    db.session.delete(o)
    db.session.commit()
    flash("Order deleted.", "ok")
    return redirect(url_for("jobs.show", jid=job.id, tab="orders"))


# ================================================================ suppliers & crews
VENDOR_FIELDS = ["name", "contact_name", "email", "phone", "address", "account_number", "notes"]


@bp.route("/vendors")
@login_required
def vendors():
    vs = Vendor.query.order_by(Vendor.active.desc(), Vendor.kind, Vendor.name).all()
    return render_template("orders/vendors.html", vendors=vs, kinds=VENDOR_KINDS)


@bp.route("/vendors/new", methods=["GET", "POST"])
@bp.route("/vendors/<int:vid>", methods=["GET", "POST"])
@login_required
def vendor_edit(vid=None):
    v = db.session.get(Vendor, vid) if vid else Vendor(kind=request.args.get("kind", "supplier"))
    if vid and not v:
        abort(404)
    if request.method == "POST":
        for f in VENDOR_FIELDS:
            setattr(v, f, form_str(f))
        v.kind = request.form.get("kind") or "supplier"
        v.active = request.form.get("active", "1") == "1"
        if not v.name:
            flash("Name is required.", "error")
            return render_template("orders/vendor_form.html", v=v, kinds=VENDOR_KINDS)
        if not vid:
            db.session.add(v)
        db.session.commit()
        flash("Saved.", "ok")
        return redirect(url_for("orders.vendors"))
    return render_template("orders/vendor_form.html", v=v, kinds=VENDOR_KINDS)
