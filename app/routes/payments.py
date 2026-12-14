"""Customer-facing invoice payment page, Stripe webhook, and Settings › Online payments."""
import os

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import login_required

from .. import db, stripe_pay
from ..models import Company, Invoice
from . import admin_required

bp = Blueprint("payments", __name__)


def base_url():
    base = os.environ.get("PUBLIC_URL")
    return base.rstrip("/") if base else request.host_url.rstrip("/")


def pay_url(inv):
    """The customer's payment link for an invoice, or None if online payment isn't set up."""
    if not inv or inv.status == "void" or not stripe_pay.is_ready(inv.job.company):
        return None
    stripe_pay.ensure_token(inv)
    return f"{base_url()}{url_for('payments.pay_page', token=inv.pay_token)}"


def open_invoice_link(job):
    """Pay link for the job's oldest unpaid invoice (used on the contract thank-you page)."""
    for inv in sorted(job.invoices, key=lambda i: i.id):
        if inv.status != "void" and inv.balance_cents > 0:
            link = pay_url(inv)
            if link:
                if db.session.dirty:
                    db.session.commit()
                return inv, link
    return None, None


@bp.app_context_processor
def _helpers():
    return {"open_invoice_link": open_invoice_link}


def _inv(token):
    if not token or len(token) < 20:
        abort(404)
    return Invoice.query.filter_by(pay_token=token).first() or abort(404)


# ================================================================ public (customer) pages
@bp.route("/pay/<token>")
def pay_page(token):
    inv = _inv(token)
    co = inv.job.company
    return render_template("pay/page.html", inv=inv, co=co, ready=stripe_pay.is_ready(co), test=stripe_pay.is_test(co),
                           error=request.args.get("error"), state=request.args.get("state"))


@bp.route("/pay/<token>/start", methods=["POST"])
def pay_start(token):
    inv = _inv(token)
    if inv.status == "void":
        abort(404)
    try:
        url = stripe_pay.start_checkout(inv, request.form.get("kind", "card"), base_url())
        db.session.commit()  # keeps the token
    except stripe_pay.StripeError as e:
        return redirect(url_for("payments.pay_page", token=token, error=str(e)))
    return redirect(url, code=303)


@bp.route("/pay/<token>/done")
def pay_done(token):
    inv = _inv(token)
    sid = request.args.get("session_id", "")
    state = "open"
    if sid.startswith("cs_"):
        try:
            state, _ = stripe_pay.sync_session(inv.job.company, sid)
        except stripe_pay.StripeError:
            state = "check"  # the webhook will record it
    return redirect(url_for("payments.pay_page", token=token, state=state))


@bp.route("/pay/<token>/logo")
def logo(token):
    co = _inv(token).job.company
    if not co.wordmark:
        abort(404)
    return Response(co.wordmark, mimetype=co.wordmark_mime or "image/png",
                    headers={"Cache-Control": "public, max-age=3600"})


@bp.route("/hooks/stripe/<int:cid>", methods=["POST"])
def stripe_hook(cid):
    co = db.session.get(Company, cid) or abort(404)
    payload = request.get_data()
    if not stripe_pay.verify_webhook(co.stripe_webhook_secret, payload, request.headers.get("Stripe-Signature", "")):
        abort(400)
    event = request.get_json(silent=True) or {}
    obj = (event.get("data") or {}).get("object") or {}
    if event.get("type", "").startswith("checkout.session.") and obj.get("id", "").startswith("cs_"):
        try:
            stripe_pay.sync_session(co, obj["id"])
        except stripe_pay.StripeError as e:
            if "isn't for an invoice" in str(e):
                return "ignored"
            return str(e), 500  # Stripe retries later
    return "ok"


# ================================================================ Settings › Online payments
@bp.route("/settings/payments", methods=["GET", "POST"])
@login_required
@admin_required
def settings():
    companies = Company.query.order_by(Company.id).all()
    if request.method == "POST":
        co = db.session.get(Company, request.form.get("company_id", type=int) or 0) or abort(404)
        if request.form.get("action") == "disconnect":
            co.stripe_secret_key = co.stripe_webhook_secret = co.stripe_account = None
            db.session.commit()
            flash(f"Online payments turned off for {co.name}.", "ok")
            return redirect(url_for("payments.settings"))
        key = (request.form.get("secret_key") or "").strip()
        if key and set(key) != {"•"}:
            if not key.startswith(("sk_live_", "sk_test_", "rk_live_", "rk_test_")):
                flash("That doesn't look like a Stripe secret key. It starts with sk_live_ (or rk_live_).", "error")
                return redirect(url_for("payments.settings"))
            co.stripe_secret_key = key
        hook = (request.form.get("webhook_secret") or "").strip()
        if hook and set(hook) != {"•"}:
            co.stripe_webhook_secret = hook
        co.pay_by_card = bool(request.form.get("pay_by_card"))
        co.pay_by_bank = bool(request.form.get("pay_by_bank"))
        if co.stripe_secret_key:
            try:
                co.stripe_account = stripe_pay.check_key(co)
                flash(f"Connected to Stripe: {co.stripe_account}.", "ok")
            except stripe_pay.StripeError as e:
                co.stripe_account = None
                flash(f"Saved, but Stripe said: {e}", "error")
        db.session.commit()
        return redirect(url_for("payments.settings"))
    hooks = {co.id: f"{base_url()}{url_for('payments.stripe_hook', cid=co.id)}" for co in companies}
    return render_template("settings/payments.html", companies=companies, hooks=hooks, online=bool(os.environ.get("PUBLIC_URL")),
                           is_test=stripe_pay.is_test)
