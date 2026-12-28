import os
from datetime import datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db
from ..models import Estimate, EstimateItem, Invoice, InvoiceItem, Job, default_due, next_number
from ..files import UploadError
from ..pdf import render_html
from . import cents_to_input, form_bool, form_date, form_str, parse_float, parse_money
from .docs import email_view, pdf_response, read_pricing, replace_items, save_scope_file

bp = Blueprint("estimates", __name__, url_prefix="/estimates")

TEXT_FIELDS = ["title", "project_summary", "scope_of_work", "roof_areas", "unit_prices",
               "included", "clarifications", "exclusions", "terms",
               "m_squares", "m_ridge_lf", "m_drip_lf", "m_valley_lf", "m_pipe_jacks", "m_vents", "m_vent_type"]


def _get(eid):
    return db.session.get(Estimate, eid) or abort(404)


@bp.route("/")
@login_required
def index():
    status = request.args.get("status")
    q = Estimate.query
    if status:
        q = q.filter_by(status=status)
    return render_template("estimates/index.html", estimates=q.order_by(Estimate.created_at.desc()).all(),
                           status=status)


@bp.route("/new", methods=["POST"])
@login_required
def new():
    job = db.session.get(Job, request.form.get("job_id", type=int) or 0) or abort(400)
    co = job.company
    est = Estimate(
        job=job, number=next_number(Estimate, "E"), title=job.title,
        tax_rate=co.default_tax_rate or 0, pricing="lump", lump_sum_cents=0,
        project_summary=job.description,
        included=co.default_included, clarifications=co.default_clarifications,
        exclusions=co.default_exclusions, terms=co.default_terms,
    )
    db.session.add(est)
    job.log("estimate", f"Started {est.label}", current_user)
    db.session.commit()
    return redirect(url_for("estimates.edit", eid=est.id))


@bp.route("/<int:eid>")
@login_required
def show(eid):
    est = _get(eid)
    import base64

    from .sign import signing_url
    sig_b64 = base64.b64encode(est.signature_png).decode() if est.is_signed else None
    sign_url = signing_url(est) if est.sign_token and request.args.get("link") else None
    return render_template("estimates/show.html", est=est, preview=render_html(est, "estimate"), sig_b64=sig_b64,
                           sign_url=sign_url, public_url=bool(os.environ.get("PUBLIC_URL")))


@bp.route("/<int:eid>/edit", methods=["GET", "POST"])
@login_required
def edit(eid):
    est = _get(eid)
    if request.method == "POST":
        if est.is_signed:
            # the customer signed a different version; changing it voids that signature
            est.clear_signature()
            est.status = "sent"
            est.job.log("estimate", f"{est.label} changed after signing; signature removed", current_user)
        for f in TEXT_FIELDS:
            setattr(est, f, form_str(f))
        est.issue_date = form_date("issue_date") or est.issue_date
        est.tax_rate = parse_float(request.form.get("tax_rate"), 0.0)
        est.discount_cents = parse_money(request.form.get("discount")) or 0
        est.show_acceptance = form_bool("show_acceptance")
        read_pricing(est, EstimateItem)
        try:
            save_scope_file(est)
        except UploadError as e:
            db.session.commit()
            flash(f"Estimate saved, but the document wasn't attached: {e}", "error")
            return redirect(url_for("estimates.edit", eid=est.id))
        db.session.commit()
        flash("Estimate saved.", "ok")
        if request.form.get("then") == "email":
            return redirect(url_for("estimates.email", eid=est.id))
        if request.form.get("then") == "stay":
            return redirect(url_for("estimates.edit", eid=est.id))
        return redirect(url_for("estimates.show", eid=est.id))
    return render_template("estimates/edit.html", doc=est, est=est, kind="estimate", cents_to_input=cents_to_input)


@bp.route("/<int:eid>/pdf")
@login_required
def pdf(eid):
    return pdf_response(_get(eid), "estimate", download=request.args.get("download") == "1")


@bp.route("/<int:eid>/email", methods=["GET", "POST"])
@login_required
def email(eid):
    est = _get(eid)

    def on_sent(doc):
        doc.job.advance_to("estimate_sent", current_user)

    return email_view(est, "estimate", url_for("estimates.show", eid=est.id), on_sent)


@bp.route("/<int:eid>/status", methods=["POST"])
@login_required
def status(eid):
    est = _get(eid)
    new = request.form.get("status")
    if new not in ("draft", "sent", "accepted", "declined"):
        abort(400)
    est.status = new
    if new == "accepted":
        est.accepted_at = datetime.utcnow()
        est.job.advance_to("approved", current_user, f"{est.label} accepted")
    est.job.log("estimate", f"{est.label} marked {new}", current_user)
    db.session.commit()
    flash(f"Marked {new}.", "ok")
    return redirect(url_for("estimates.show", eid=est.id))


@bp.route("/<int:eid>/duplicate", methods=["POST"])
@login_required
def duplicate(eid):
    src = _get(eid)
    est = Estimate(job=src.job, number=next_number(Estimate, "E"), title=src.title, tax_rate=src.tax_rate,
                   discount_cents=src.discount_cents, show_acceptance=src.show_acceptance,
                   pricing=src.pricing, lump_sum_cents=src.lump_sum_cents, scope_file_id=src.scope_file_id,
                   **{f: getattr(src, f) for f in TEXT_FIELDS if f != "title"})
    db.session.add(est)
    for it in src.items:
        est.items.append(EstimateItem(section=it.section, description=it.description, quantity=it.quantity,
                                      unit=it.unit, unit_price_cents=it.unit_price_cents, position=it.position))
    db.session.add(est)
    src.job.log("estimate", f"Copied {src.label} to {est.label}", current_user)
    db.session.commit()
    flash(f"Copied to {est.label}.", "ok")
    return redirect(url_for("estimates.edit", eid=est.id))


@bp.route("/<int:eid>/invoice", methods=["POST"])
@login_required
def to_invoice(eid):
    est = _get(eid)
    co = est.job.company
    inv = Invoice(job=est.job, estimate=est, number=next_number(Invoice, "INV"), title=est.title,
                  tax_rate=est.tax_rate, discount_cents=est.discount_cents, due_date=default_due(co),
                  payment_instructions=co.payment_instructions, pricing=est.pricing,
                  lump_sum_cents=est.lump_sum_cents,
                  work_description=(f"Work as described in estimate {est.number}" if est.is_lump else None))
    db.session.add(inv)
    for it in est.items:
        inv.items.append(InvoiceItem(section=it.section, description=it.description, quantity=it.quantity,
                                     unit=it.unit, unit_price_cents=it.unit_price_cents, position=it.position))
    db.session.add(inv)
    est.job.log("invoice", f"Created {inv.label} from {est.label}", current_user)
    db.session.commit()
    flash(f"{inv.label} created from {est.label}. Review it, then send.", "ok")
    return redirect(url_for("invoices.edit", iid=inv.id))


@bp.route("/<int:eid>/delete", methods=["POST"])
@login_required
def delete(eid):
    est = _get(eid)
    job = est.job
    for inv in Invoice.query.filter_by(estimate_id=est.id):
        inv.estimate_id = None
    job.log("estimate", f"Deleted {est.label}", current_user)
    db.session.delete(est)
    db.session.commit()
    flash("Estimate deleted.", "ok")
    return redirect(url_for("jobs.show", jid=job.id))
