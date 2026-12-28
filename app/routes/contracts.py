"""Contracts: filled in from a template, signed in person or from a link, with initials and a signature."""
import base64
import binascii
import os
import secrets
from datetime import datetime

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db
from ..contracts import conditions_for, fill
from ..models import Contract, ContractTemplate, Job, next_number
from ..pdf import render_html
from . import admin_required, form_bool, form_str
from .docs import email_view, pdf_response

bp = Blueprint("contracts", __name__)
MAX_SIG_BYTES = 400_000


def ensure_contract_token(c):
    if not c.sign_token:
        c.sign_token = secrets.token_urlsafe(24)
    return c.sign_token


def contract_signing_url(c):
    base = os.environ.get("PUBLIC_URL")
    path = url_for("contracts.sign_page", token=c.sign_token)
    return (base.rstrip("/") if base else request.host_url.rstrip("/")) + path


def _get(cid):
    return db.session.get(Contract, cid) or abort(404)


@bp.route("/contracts/new", methods=["POST"])
@login_required
def new():
    from ..models import Estimate

    est = db.session.get(Estimate, request.form.get("estimate_id", type=int) or 0)
    job = est.job if est else (db.session.get(Job, request.form.get("job_id", type=int) or 0) or abort(400))
    tpl = db.session.get(ContractTemplate, request.form.get("template_id", type=int) or 0) or abort(400)
    if not est:
        accepted = [e for e in job.estimates if e.status == "accepted"]
        est = (accepted or job.estimates or [None])[0]
    # with the estimate (one document) unless told otherwise; a pre-adjuster agreement stays on its own by default
    wanted = request.form.getlist("combined")
    combined = bool(est) and ("1" in wanted if wanted else tpl.marks_sold)
    title = f"Estimate & {tpl.name}" if combined else tpl.name
    c = Contract(job=job, template=tpl, estimate=est, number=next_number(Contract, "C"), title=title,
                 body=fill(tpl.body, job, est, current_user, combined=combined),
                 price_cents=est.total_cents if est else None, marks_sold=tpl.marks_sold or combined,
                 combined=combined, conditions=conditions_for(job.company) if combined else None)
    db.session.add(c)
    job.log("contract", f"Started {c.title} {c.number}", current_user)
    db.session.commit()
    return redirect(url_for("contracts.show", cid=c.id))


def refresh(c):
    """Until it's signed, a combined estimate & contract follows the estimate (price, scope, dates):
    its terms are refilled from the template unless someone edited them by hand."""
    if c.is_signed or c.status == "void" or not c.combined or not c.estimate:
        return
    c.price_cents = c.estimate.total_cents
    conds = conditions_for(c.job.company)
    if conds != c.conditions:
        c.conditions = conds
    if c.template and not c.body_edited:
        body = fill(c.template.body, c.job, c.estimate, None, combined=True)
        if body != c.body:
            c.body = body
    if db.session.dirty:
        db.session.commit()


@bp.route("/contracts/<int:cid>")
@login_required
def show(cid):
    c = _get(cid)
    refresh(c)
    sig_b64 = base64.b64encode(c.signature_png).decode() if c.is_signed else None
    sign_url = contract_signing_url(c) if c.sign_token and request.args.get("link") else None
    return render_template("contracts/show.html", c=c, preview=render_html(c, "contract"), sig_b64=sig_b64,
                           sign_url=sign_url, public_url=bool(os.environ.get("PUBLIC_URL")))


@bp.route("/contracts/<int:cid>/edit", methods=["GET", "POST"])
@login_required
def edit(cid):
    c = _get(cid)
    if c.is_signed:
        flash("This contract is signed, so it can't be changed. Void it and start a new one instead.", "error")
        return redirect(url_for("contracts.show", cid=c.id))
    if request.method == "POST":
        c.title = form_str("title") or c.title
        new_body = (request.form.get("body") or "").replace("\r\n", "\n").strip() or c.body
        if new_body != c.body:
            c.body_edited = True
        c.body = new_body
        db.session.commit()
        flash("Saved.", "ok")
        return redirect(url_for("contracts.show", cid=c.id))
    return render_template("contracts/edit.html", c=c)


@bp.route("/contracts/<int:cid>/pdf")
@login_required
def pdf(cid):
    c = _get(cid)
    refresh(c)
    return pdf_response(c, "contract", download=request.args.get("download") == "1")


@bp.route("/contracts/<int:cid>/email", methods=["GET", "POST"])
@login_required
def email(cid):
    c = _get(cid)
    refresh(c)

    def on_sent(doc):
        if doc.combined and doc.estimate and doc.estimate.status == "draft":
            doc.estimate.status = "sent"
            doc.estimate.sent_at = datetime.utcnow()

    return email_view(c, "contract", url_for("contracts.show", cid=c.id), on_sent)


@bp.route("/contracts/<int:cid>/sign")
@login_required
def start_sign(cid):
    c = _get(cid)
    if c.status == "void":
        abort(400)
    ensure_contract_token(c)
    db.session.commit()
    return redirect(url_for("contracts.sign_page", token=c.sign_token, in_person=1))


@bp.route("/contracts/<int:cid>/link", methods=["POST"])
@login_required
def make_link(cid):
    c = _get(cid)
    ensure_contract_token(c)
    db.session.commit()
    return redirect(url_for("contracts.show", cid=c.id, link=1) + "#sign")


@bp.route("/contracts/<int:cid>/void", methods=["POST"])
@login_required
def void(cid):
    c = _get(cid)
    c.status = "void"
    c.sign_token = None
    c.job.log("contract", f"Voided {c.title} {c.number}", current_user)
    db.session.commit()
    flash("Contract voided.", "ok")
    return redirect(url_for("contracts.show", cid=c.id))


@bp.route("/contracts/<int:cid>/delete", methods=["POST"])
@login_required
def delete(cid):
    c = _get(cid)
    if c.is_signed:
        flash("Signed contracts can't be deleted. Void it instead.", "error")
        return redirect(url_for("contracts.show", cid=c.id))
    job = c.job
    db.session.delete(c)
    db.session.commit()
    flash("Contract deleted.", "ok")
    return redirect(url_for("jobs.show", jid=job.id, tab="estimates"))


# ---------------------------------------------------------------- signing (public link or in person)
@bp.route("/c/<token>", methods=["GET", "POST"])
def sign_page(token):
    c = Contract.query.filter_by(sign_token=token).first()
    if not c or not token or c.status == "void":
        abort(404)
    in_person = request.values.get("in_person") == "1" and current_user.is_authenticated
    refresh(c)
    error = None
    if request.method == "POST" and not c.is_signed:
        name = (request.form.get("name") or "").strip()
        initials = (request.form.get("initials") or "").strip().upper()[:12]
        boxes = [(request.form.get(f"init_{i}") or "").strip() for i in range(1, c.initial_count + 1)]
        data = request.form.get("signature") or ""
        png = None
        if data.startswith("data:image/png;base64,"):
            try:
                png = base64.b64decode(data.split(",", 1)[1], validate=True)
            except (binascii.Error, ValueError):
                png = None
        if not name:
            error = "Type your full name."
        elif c.initial_count and (not initials or any(not b for b in boxes)):
            error = "Initial each paragraph marked “Initials”."
        elif request.form.get("agree") != "1":
            error = "Check the box to accept the contract."
        elif not png or len(png) < 200 or len(png) > MAX_SIG_BYTES or not png.startswith(b"\x89PNG"):
            error = "Please sign in the box."
        else:
            c.signature_png = png
            c.signed_name = name[:120]
            c.initials = initials or None
            c.signed_at = datetime.utcnow()
            c.signed_ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "")[:64]
            c.signed_in_person = in_person
            c.status = "signed"
            if c.combined and c.estimate:  # freeze the estimate part exactly as it was signed
                est = c.estimate
                c.estimate_snapshot = render_template("pdf/_estimate_body.html", doc=est, job=c.job,
                                                      customer=c.job.customer, co=c.job.company)
                c.price_cents = est.total_cents
            user = current_user if current_user.is_authenticated else None
            c.job.log("contract", f"{c.title} {c.number} signed {'in person' if in_person else 'online'} by {name}", user)
            if c.marks_sold or c.combined:
                c.job.advance_to("approved", user, f"{c.title} signed")
                if c.estimate and c.estimate.status != "accepted":
                    c.estimate.status = "accepted"
                    c.estimate.accepted_at = c.signed_at
            db.session.commit()
            return redirect(url_for("contracts.sign_page", token=token, in_person=1 if in_person else None, done=1))
    return render_template("contracts/sign.html", c=c, co=c.job.company, in_person=in_person, error=error,
                           done=request.args.get("done") == "1" or c.is_signed)


@bp.route("/c/<token>/logo")
def logo(token):
    c = Contract.query.filter_by(sign_token=token).first() or abort(404)
    co = c.job.company
    if not co.wordmark:
        abort(404)
    return Response(co.wordmark, mimetype=co.wordmark_mime or "image/png",
                    headers={"Cache-Control": "public, max-age=3600"})


# ---------------------------------------------------------------- templates (Settings → Contracts)
@bp.route("/settings/contracts")
@login_required
@admin_required
def templates():
    from ..models import Company
    tpls = ContractTemplate.query.order_by(ContractTemplate.company_id, ContractTemplate.position).all()
    return render_template("contracts/templates.html", tpls=tpls, companies=Company.query.order_by(Company.id).all())


@bp.route("/settings/contracts/new", methods=["POST"])
@login_required
@admin_required
def template_new():
    t = ContractTemplate(company_id=request.form.get("company_id", type=int), name="New contract",
                         body="## Parties\nThis agreement is between {company} and {customer_name} for {property_address}.\n")
    db.session.add(t)
    db.session.commit()
    return redirect(url_for("contracts.template_edit", tid=t.id))


@bp.route("/settings/contracts/<int:tid>", methods=["GET", "POST"])
@login_required
@admin_required
def template_edit(tid):
    from ..models import BOARD_KEYS
    t = db.session.get(ContractTemplate, tid) or abort(404)
    if request.method == "POST":
        if request.form.get("action") == "delete":
            if Contract.query.filter_by(template_id=t.id).count():
                t.active = False
                flash("Contracts were made from this template, so it was hidden instead of deleted.", "ok")
            else:
                db.session.delete(t)
                flash("Template deleted.", "ok")
            db.session.commit()
            return redirect(url_for("contracts.templates"))
        t.name = form_str("name") or t.name
        t.body = (request.form.get("body") or "").replace("\r\n", "\n").strip() or t.body
        t.boards = ",".join(b for b in request.form.getlist("boards") if b in BOARD_KEYS) or t.boards
        t.marks_sold = form_bool("marks_sold")
        t.active = form_bool("active")
        db.session.commit()
        flash("Template saved.", "ok")
        return redirect(url_for("contracts.templates"))
    return render_template("contracts/template_edit.html", t=t)
