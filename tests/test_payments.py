"""Online invoice payments through Stripe (Stripe faked)."""
import hashlib
import hmac
import json
import time

import pytest

from app import create_app, db
from app.models import Company, Invoice, Payment
from test_app import make_job, post


@pytest.fixture
def app(tmp_path):
    return create_app({"SQLALCHEMY_DATABASE_URI": "sqlite://", "TESTING": True,
                       "UPLOAD_FOLDER": str(tmp_path / "uploads")})


@pytest.fixture
def client(app):
    c = app.test_client()
    c.get("/setup")
    post(c, "/setup", dict(name="Greg Niehenke", email="greg@example.com", password="supersecret",
                           password2="supersecret"))
    return c


class Resp:
    def __init__(self, status, body):
        self.status_code, self._b, self.text = status, body, json.dumps(body)

    def json(self):
        return self._b


@pytest.fixture
def stripe(monkeypatch):
    """A tiny fake Stripe: account lookup, checkout sessions."""
    import requests

    state = {"sessions": {}, "calls": [], "n": 0}

    def fake(method, url, data=None, params=None, auth=None, timeout=None, headers=None):
        state["calls"].append((method, url, data))
        if auth[0] == "sk_test_bad":
            return Resp(401, {"error": {"message": "Invalid API Key"}})
        path = url.split("/v1", 1)[1]
        if path == "/account":
            return Resp(200, {"id": "acct_1", "business_profile": {"name": "Roofs by Nicholas"}})
        if path == "/checkout/sessions" and method == "POST":
            state["n"] += 1
            sid = f"cs_test_{state['n']}"
            kind = data["payment_method_types[0]"]
            state["sessions"][sid] = {"id": sid, "url": f"https://checkout.stripe.com/c/pay/{sid}",
                                      "amount_total": int(data["line_items[0][price_data][unit_amount]"]),
                                      "metadata": {"invoice_id": data["metadata[invoice_id]"]},
                                      "client_reference_id": data["client_reference_id"],
                                      "payment_method_types": [kind], "payment_status": "unpaid", "status": "open",
                                      "success_url": data["success_url"], "payment_intent": None, "_kind": kind}
            return Resp(200, state["sessions"][sid])
        if path.startswith("/checkout/sessions/") and method == "GET":
            s = state["sessions"][path.rsplit("/", 1)[1]]
            out = dict(s)
            if s["payment_intent"]:
                pm = ({"type": "card", "card": {"brand": "visa", "last4": "4242"}} if s["_kind"] == "card" else
                      {"type": "us_bank_account", "us_bank_account": {"bank_name": "First Capital", "last4": "6789"}})
                out["payment_intent"] = {"id": s["payment_intent"], "status": s["_pi_status"], "payment_method": pm}
            return Resp(200, out)
        raise AssertionError(url)

    monkeypatch.setattr(requests, "request", fake)

    def complete(sid, pi_status="succeeded"):
        s = state["sessions"][sid]
        s["status"] = "complete"
        s["payment_intent"] = "pi_" + sid
        s["_pi_status"] = pi_status
        s["payment_status"] = "paid" if pi_status == "succeeded" else "unpaid"
    state["complete"] = complete
    return state


def make_invoice(client, amount="2500"):
    make_job(client)
    post(client, "/invoices/new", dict(job_id=1))
    post(client, "/invoices/1/edit", dict(title="Roof", tax_rate="0", pricing="itemized", item_desc=["Roof replacement"],
                                          item_qty=["1"], item_price=[amount], item_unit=[""], item_section=[""]))
    with client.application.app_context():
        assert Invoice.query.one().total_cents == int(amount) * 100


def connect(client, key="sk_test_123"):
    return post(client, "/settings/payments", dict(company_id="1", secret_key=key, webhook_secret="whsec_abc",
                                                   pay_by_card="1", pay_by_bank="1"))


def test_settings_connect_and_bad_key(app, client, stripe):
    connect(client, "sk_test_bad")
    with app.app_context():
        assert db.session.get(Company, 1).stripe_account is None
    page = client.get("/settings/payments").get_data(as_text=True)
    assert "Key not working" in page and "sk_test_bad" not in page
    connect(client)
    with app.app_context():
        assert db.session.get(Company, 1).stripe_account == "Roofs by Nicholas (test mode)"
    assert "/hooks/stripe/1" in client.get("/settings/payments").get_data(as_text=True)
    r = post(client, "/settings/payments", dict(company_id="1", secret_key="pk_live_wrong"))
    assert "doesn" in client.get(r.headers["Location"]).get_data(as_text=True)


def test_no_link_until_connected(app, client, stripe):
    make_invoice(client)
    page = client.get("/invoices/1").get_data(as_text=True)
    assert "/pay/" not in page and "Connect Stripe" in page


def test_card_payment_end_to_end(app, client, stripe):
    connect(client)
    make_invoice(client)
    page = client.get("/invoices/1").get_data(as_text=True)
    with app.app_context():
        tok = Invoice.query.one().pay_token
    assert tok and f"/pay/{tok}" in page
    # the link is in the email and the PDF preview
    assert f"/pay/{tok}" in client.get("/invoices/1/email").get_data(as_text=True)
    # customer (not logged in) opens it
    cust = app.test_client()
    p = cust.get(f"/pay/{tok}").get_data(as_text=True)
    assert "$2,500.00" in p and "Pay by card" in p and "Pay from my bank account" in p and "Test mode" in p
    r = post(cust, f"/pay/{tok}/start", dict(kind="card"))
    assert r.status_code == 303 and r.headers["Location"].startswith("https://checkout.stripe.com/")
    sid = "cs_test_1"
    assert stripe["sessions"][sid]["amount_total"] == 250000
    assert stripe["sessions"][sid]["success_url"].endswith(f"/pay/{tok}/done?session_id={{CHECKOUT_SESSION_ID}}")
    stripe["complete"](sid)
    r = cust.get(f"/pay/{tok}/done?session_id={sid}")
    assert "state=paid" in r.headers["Location"]
    assert "paid in full" in cust.get(r.headers["Location"]).get_data(as_text=True)
    with app.app_context():
        inv = Invoice.query.one()
        assert inv.balance_cents == 0 and inv.display_status == "paid"
        p = Payment.query.one()
        assert p.method == "card" and p.reference == "pi_cs_test_1" and "Visa ····4242" in p.note
        assert inv.job.stage.auto_key == "paid"
    # coming back again (or the webhook) doesn't double it
    cust.get(f"/pay/{tok}/done?session_id={sid}")
    with app.app_context():
        assert Payment.query.count() == 1
    # staff view hides Stripe's id; PDF says online
    page = client.get("/invoices/1").get_data(as_text=True)
    assert "pi_cs_test_1" not in page and "Paid in full" in page


def sign(secret, body, ts=None):
    ts = ts or int(time.time())
    return f"t={ts},v1=" + hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


def test_bank_payment_via_webhook(app, client, stripe):
    connect(client)
    make_invoice(client, "1000")
    client.get("/invoices/1")
    with app.app_context():
        tok = Invoice.query.one().pay_token
    cust = app.test_client()
    cust.get(f"/pay/{tok}")
    post(cust, f"/pay/{tok}/start", dict(kind="bank"))
    stripe["complete"]("cs_test_1", pi_status="processing")
    r = cust.get("/pay/%s/done?session_id=cs_test_1" % tok)
    assert "state=processing" in r.headers["Location"]
    assert "Bank payment started" in cust.get(r.headers["Location"]).get_data(as_text=True)
    with app.app_context():
        assert Payment.query.count() == 0
    hook = app.test_client()
    body = json.dumps({"type": "checkout.session.async_payment_succeeded", "data": {"object": {"id": "cs_test_1"}}}).encode()
    # bad / old signatures rejected
    assert hook.post("/hooks/stripe/1", data=body, headers={"Stripe-Signature": "t=1,v1=00"}).status_code == 400
    assert hook.post("/hooks/stripe/1", data=body, content_type="application/json",
                     headers={"Stripe-Signature": sign("whsec_abc", body, ts=int(time.time()) - 3600)}).status_code == 400
    # days later, Stripe says it cleared
    stripe["sessions"]["cs_test_1"]["_pi_status"] = "succeeded"
    stripe["sessions"]["cs_test_1"]["payment_status"] = "paid"
    r = hook.post("/hooks/stripe/1", data=body, content_type="application/json",
                  headers={"Stripe-Signature": sign("whsec_abc", body)})
    assert r.status_code == 200
    with app.app_context():
        p = Payment.query.one()
        assert p.method == "bank" and p.amount_cents == 100000 and "First Capital ····6789" in p.note
        events = [e.text for e in Invoice.query.one().job.events]
        assert sum("Bank payment of $1,000.00 started" in t for t in events) == 1
    # Stripe retries the same event -> still one payment
    hook.post("/hooks/stripe/1", data=body, content_type="application/json", headers={"Stripe-Signature": sign("whsec_abc", body)})
    with app.app_context():
        assert Payment.query.count() == 1


def test_pay_page_edge_cases(app, client, stripe):
    connect(client)
    make_invoice(client)
    client.get("/invoices/1")
    with app.app_context():
        inv = Invoice.query.one()
        tok = inv.pay_token
        db.session.get(Company, 1).pay_by_bank = False
        db.session.commit()
    cust = app.test_client()
    page = cust.get(f"/pay/{tok}").get_data(as_text=True)
    assert "Pay from my bank account" not in page
    r = post(cust, f"/pay/{tok}/start", dict(kind="bank"))
    assert "error=" in r.headers["Location"]
    assert cust.get("/pay/not-a-real-token-at-all-xx").status_code == 404
    # partial payment recorded by hand -> link charges only the balance
    post(client, "/invoices/1/payments", dict(amount="1000", method="check", reference="1001"))
    post(cust, f"/pay/{tok}/start", dict(kind="card"))
    assert stripe["sessions"]["cs_test_1"]["amount_total"] == 150000
    # contract-style thank-you link helper offers the open invoice
    with app.test_request_context():
        from app.routes.payments import open_invoice_link
        inv2, link = open_invoice_link(db.session.get(Invoice, 1).job)
        assert inv2.id == 1 and link.endswith(f"/pay/{tok}")
