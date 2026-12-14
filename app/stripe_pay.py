"""Online invoice payments through Stripe Checkout (card and US bank / ACH).

Flow: the customer opens the invoice's pay link → picks card or bank → Stripe's secure checkout page →
back to the CRM. The payment is recorded on the invoice when the customer comes back AND when Stripe's
webhook arrives (whichever is first; never twice). Bank payments take a few business days to clear, so
they're recorded when Stripe says they succeeded.

Talks to Stripe's REST API with `requests`; no Stripe library needed.
"""
import hashlib
import hmac
import secrets
import time
from datetime import date

from . import db
from .models import Payment

API = "https://api.stripe.com/v1"
TIMEOUT = 20


class StripeError(Exception):
    pass


def is_ready(co):
    return bool(co and (co.stripe_secret_key or "").strip() and (co.pay_by_card or co.pay_by_bank))


def is_test(co):
    return (co.stripe_secret_key or "").startswith(("sk_test_", "rk_test_"))


def _req(co, method, path, data=None, params=None):
    import requests

    key = (co.stripe_secret_key or "").strip()
    if not key:
        raise StripeError("Stripe isn't connected for this company.")
    try:
        r = requests.request(method, f"{API}{path}", data=data, params=params, auth=(key, ""), timeout=TIMEOUT,
                             headers={"Stripe-Version": "2024-06-20"})
    except requests.RequestException as e:
        raise StripeError(f"Couldn't reach Stripe: {e}") from e
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 300:
        msg = (body.get("error") or {}).get("message") or r.text[:200]
        if r.status_code == 401:
            msg = "Stripe didn't accept the secret key. Copy it again from the Stripe dashboard."
        raise StripeError(msg)
    return body


def check_key(co):
    """Returns a display name for the Stripe account, or raises StripeError."""
    acct = _req(co, "GET", "/account")
    name = ((acct.get("business_profile") or {}).get("name") or (acct.get("settings") or {}).get(
        "dashboard", {}).get("display_name") or acct.get("email") or acct.get("id") or "Stripe")
    return name + (" (test mode)" if is_test(co) else "")


def ensure_token(inv):
    if not inv.pay_token:
        inv.pay_token = secrets.token_urlsafe(24)
    return inv.pay_token


def start_checkout(inv, kind, base_url):
    """Create a Stripe Checkout session for the invoice's balance. kind: card / bank. Returns the URL."""
    co = inv.job.company
    if kind == "card" and not co.pay_by_card or kind == "bank" and not co.pay_by_bank:
        raise StripeError("That payment method isn't turned on.")
    amount = inv.balance_cents
    if amount < 50:
        raise StripeError("There's nothing left to pay on this invoice.")
    tok = ensure_token(inv)
    cust = inv.job.customer
    data = {
        "mode": "payment",
        "line_items[0][price_data][currency]": "usd",
        "line_items[0][price_data][unit_amount]": str(amount),
        "line_items[0][price_data][product_data][name]": f"Invoice {inv.number} – {co.name}",
        "line_items[0][price_data][product_data][description]": (inv.job.title or "")[:200] or "Invoice",
        "line_items[0][quantity]": "1",
        "payment_method_types[0]": "card" if kind == "card" else "us_bank_account",
        "success_url": f"{base_url}/pay/{tok}/done?session_id={{CHECKOUT_SESSION_ID}}",
        "cancel_url": f"{base_url}/pay/{tok}",
        "client_reference_id": str(inv.id),
        "metadata[invoice_id]": str(inv.id),
        "metadata[invoice_number]": inv.number or "",
        "payment_intent_data[description]": f"Invoice {inv.number} – {cust.display_name}"[:300],
        "payment_intent_data[metadata][invoice_id]": str(inv.id),
    }
    if cust.email:
        data["customer_email"] = cust.email
    sess = _req(co, "POST", "/checkout/sessions", data=data)
    return sess["url"]


def sync_session(co, session_id, user=None):
    """Look the session up at Stripe and record what happened. Safe to call any number of times.
    Returns (state, invoice): state is paid / processing / failed / open."""
    from .models import Invoice

    sess = _req(co, "GET", f"/checkout/sessions/{session_id}",
                params={"expand[]": ["payment_intent.payment_method"]})
    inv_id = (sess.get("metadata") or {}).get("invoice_id") or sess.get("client_reference_id")
    inv = db.session.get(Invoice, int(inv_id)) if inv_id and str(inv_id).isdigit() else None
    if not inv or inv.job.company_id != co.id:
        raise StripeError("That payment isn't for an invoice in this CRM.")
    pi = sess.get("payment_intent") or {}
    pi_id = pi.get("id") if isinstance(pi, dict) else pi
    pm = (pi.get("payment_method") or {}) if isinstance(pi, dict) else {}
    method = "bank" if (pm.get("type") == "us_bank_account" or
                        sess.get("payment_method_types") == ["us_bank_account"]) else "card"
    status = sess.get("payment_status")
    pi_status = pi.get("status") if isinstance(pi, dict) else None
    if status == "paid" or pi_status == "succeeded":
        record(inv, sess.get("amount_total") or 0, method, pi_id or session_id, pm, user)
        return "paid", inv
    if pi_status in ("processing",) or (method == "bank" and sess.get("status") == "complete"):
        _note_once(inv, f"bank-started:{pi_id}", f"Bank payment of ${(sess.get('amount_total') or 0) / 100:,.2f} "
                   f"started online for {inv.label}. It clears in about 4 business days.", user)
        return "processing", inv
    if pi_status in ("requires_payment_method", "canceled") and sess.get("status") == "complete":
        _note_once(inv, f"failed:{pi_id}", f"Online payment for {inv.label} failed.", user)
        return "failed", inv
    return "open", inv


def record(inv, amount_cents, method, reference, pm=None, user=None):
    """Add the payment once (keyed on Stripe's payment id). Moves the job to Paid when everything's paid."""
    if not amount_cents or Payment.query.filter_by(invoice_id=inv.id, reference=reference).first():
        return None
    detail = ""
    if pm:
        if pm.get("card"):
            detail = f"{(pm['card'].get('brand') or 'card').title()} ····{pm['card'].get('last4', '')}"
        elif pm.get("us_bank_account"):
            b = pm["us_bank_account"]
            detail = f"{b.get('bank_name') or 'Bank'} ····{b.get('last4', '')}"
    pay = Payment(amount_cents=int(amount_cents), method=method, reference=reference, paid_on=date.today(),
                  note=("Paid online" + (f" · {detail}" if detail else ""))[:200])
    inv.payments.append(pay)
    if inv.status == "draft":
        inv.status = "sent"
    inv.job.log("payment", f"Received ${amount_cents / 100:,.2f} online by "
                f"{'bank transfer' if method == 'bank' else 'card'} on {inv.label}", user)
    db.session.flush()
    if inv.balance_cents <= 0 and all(i.balance_cents <= 0 for i in inv.job.invoices if i.status != "void"):
        inv.job.advance_to("paid", user)
    db.session.commit()
    return pay


def _note_once(inv, key, text, user):
    from .models import JobEvent

    # same message for the same invoice in the last 2 days = already noted (Stripe and the customer's
    # browser both report the same payment)
    from datetime import datetime, timedelta

    if JobEvent.query.filter(JobEvent.job_id == inv.job_id, JobEvent.text == text,
                             JobEvent.created_at >= datetime.utcnow() - timedelta(days=2)).first():
        return
    inv.job.log("payment", text, user)
    db.session.commit()


def verify_webhook(secret, payload, header, tolerance=300):
    """Check Stripe's signature header (t=…,v1=…)."""
    if not secret or not header:
        return False
    parts = {}
    for item in header.split(","):
        k, _, v = item.partition("=")
        parts.setdefault(k.strip(), []).append(v.strip())
    try:
        ts = int(parts.get("t", ["0"])[0])
    except ValueError:
        return False
    if abs(time.time() - ts) > tolerance:
        return False
    signed = f"{ts}.".encode() + payload
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in parts.get("v1", []))
