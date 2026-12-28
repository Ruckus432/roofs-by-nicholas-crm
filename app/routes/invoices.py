from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db
from ..models import PAYMENT_METHODS, Invoice, InvoiceItem, Job, Payment, default_due, next_number
from ..pdf import render_html
from . import cents_to_input, form_date, form_str, parse_float, parse_money
from .docs import email_view, pdf_response, read_pricing, replace_items

bp = Blueprint("invoices", __name__, url_prefix="/invoices")


def _get(iid):
    return db.session.get(Invoice, iid) or abort(404)


@bp.route("/")
@login_required
def index():
    status = request.args.get("status", "open")
    invoices = Invoice.query.order_by(Invoice.created_at.desc()).all()
    if status == "open":
        invoices = [i for i in invoices if i.status != "void" and i.balance_cents > 0]
    elif status == "overdue":
        invoices = [i for i in invoices if i.is_overdue and i.balance_cents > 0]
    elif status in ("paid", "draft", "void"):
        invoices = [i for i in invoices if i.display_status == status]
    total = sum(i.balance_cents for i in invoices if i.status != "void")
    return render_template("invoices/index.html", invoices=invoices, status=status, total=total)


@bp.route("/new", methods=["POST"])
@login_required
def new():
    job = db.session.get(Job, request.form.get("job_id", type=int) or 0) or abort(400)
    co = job.company
    inv = Invoice(job=job, number=next_number(Invoice, "INV"), title=job.title,
                  tax_rate=co.default_tax_rate or 0, due_date=default_due(co), pricing="lump", lump_sum_cents=0,
                  payment_instructions=co.payment_instructions)
    db.session.add(inv)
    job.log("invoice", f"Started {inv.label}", current_user)
    db.session.commit()
    return redirect(url_for("invoices.edit", iid=inv.id))


@bp.route("/<int:iid>")
@login_required
def show(iid):
    inv = _get(iid)
    from .payments import pay_url

    link = pay_url(inv)
    if link and db.session.dirty:
        db.session.commit()  # saves a new payment link
    return render_template("invoices/show.html", inv=inv, preview=render_html(inv, "invoice"),
                           methods=PAYMENT_METHODS, pay_link=link)


@bp.route("/<int:iid>/edit", methods=["GET", "POST"])
@login_required
def edit(iid):
    inv = _get(iid)
    if request.method == "POST":
        inv.title = form_str("title")
        inv.issue_date = form_date("issue_date") or inv.issue_date
        inv.due_date = form_date("due_date")
        inv.tax_rate = parse_float(request.form.get("tax_rate"), 0.0)
        inv.discount_cents = parse_money(request.form.get("discount")) or 0
        inv.notes = form_str("notes")
        inv.payment_instructions = form_str("payment_instructions")
        if "work_description" in request.form:
            inv.work_description = form_str("work_description")
        read_pricing(inv, InvoiceItem)
        db.session.commit()
        flash("Invoice saved.", "ok")
        if request.form.get("then") == "email":
            return redirect(url_for("invoices.email", iid=inv.id))
        if request.form.get("then") == "stay":
            return redirect(url_for("invoices.edit", iid=inv.id))
        return redirect(url_for("invoices.show", iid=inv.id))
    return render_template("invoices/edit.html", doc=inv, inv=inv, kind="invoice", cents_to_input=cents_to_input)


@bp.route("/<int:iid>/pdf")
@login_required
def pdf(iid):
    return pdf_response(_get(iid), "invoice", download=request.args.get("download") == "1")


@bp.route("/<int:iid>/email", methods=["GET", "POST"])
@login_required
def email(iid):
    inv = _get(iid)

    def on_sent(doc):
        doc.job.advance_to("invoiced", current_user)

    return email_view(inv, "invoice", url_for("invoices.show", iid=inv.id), on_sent)


@bp.route("/<int:iid>/mark-sent", methods=["POST"])
@login_required
def mark_sent(iid):
    inv = _get(iid)
    if inv.status == "draft":
        inv.status = "sent"
        inv.job.log("invoice", f"{inv.label} marked as sent (delivered outside the app)", current_user)
        inv.job.advance_to("invoiced", current_user)
        db.session.commit()
    return redirect(url_for("invoices.show", iid=inv.id))


@bp.route("/<int:iid>/void", methods=["POST"])
@login_required
def void(iid):
    inv = _get(iid)
    if inv.payments:
        flash("Remove the payments on this invoice before voiding it.", "error")
    else:
        inv.status = "void"
        inv.job.log("invoice", f"Voided {inv.label}", current_user)
        db.session.commit()
        flash("Invoice voided.", "ok")
    return redirect(url_for("invoices.show", iid=inv.id))


@bp.route("/<int:iid>/payments", methods=["POST"])
@login_required
def add_payment(iid):
    inv = _get(iid)
    if inv.status == "void":
        abort(400)
    amount = parse_money(request.form.get("amount"))
    if not amount or amount <= 0:
        flash("Enter the payment amount.", "error")
        return redirect(url_for("invoices.show", iid=inv.id) + "#payments")
    method = request.form.get("method") or "check"
    pay = Payment(amount_cents=amount, method=method, reference=form_str("reference"),
                  paid_on=form_date("paid_on") or date.today(), note=form_str("note"))
    inv.payments.append(pay)
    if inv.status == "draft":
        inv.status = "sent"
    label = dict(PAYMENT_METHODS).get(method, method)
    ref = f" #{pay.reference}" if pay.reference else ""
    inv.job.log("payment", f"Received ${amount / 100:,.2f} by {label}{ref} on {inv.label}", current_user)
    db.session.flush()
    if inv.balance_cents <= 0:
        # every open invoice on the job paid → move job to Paid
        if all(i.balance_cents <= 0 for i in inv.job.invoices if i.status != "void"):
            inv.job.advance_to("paid", current_user)
    db.session.commit()
    flash(f"Payment of ${amount / 100:,.2f} recorded.", "ok")
    return redirect(url_for("invoices.show", iid=inv.id) + "#payments")


@bp.route("/payments/<int:pid>/delete", methods=["POST"])
@login_required
def delete_payment(pid):
    pay = db.session.get(Payment, pid) or abort(404)
    inv = pay.invoice
    inv.job.log("payment", f"Removed payment of ${pay.amount_cents / 100:,.2f} from {inv.label}", current_user)
    db.session.delete(pay)
    db.session.commit()
    flash("Payment removed.", "ok")
    return redirect(url_for("invoices.show", iid=inv.id) + "#payments")


@bp.route("/<int:iid>/delete", methods=["POST"])
@login_required
def delete(iid):
    inv = _get(iid)
    job = inv.job
    if inv.payments:
        flash("This invoice has payments. Void it instead of deleting.", "error")
        return redirect(url_for("invoices.show", iid=inv.id))
    job.log("invoice", f"Deleted {inv.label}", current_user)
    db.session.delete(inv)
    db.session.commit()
    flash("Invoice deleted.", "ok")
    return redirect(url_for("jobs.show", jid=job.id))
