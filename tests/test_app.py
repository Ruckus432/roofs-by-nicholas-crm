import io
import re
from unittest import mock

import pytest

from app import create_app, db
from app.models import Company, Customer, Estimate, Invoice, Job, Stage, User


@pytest.fixture
def app():
    app = create_app({"SQLALCHEMY_DATABASE_URI": "sqlite://", "TESTING": True})
    yield app


@pytest.fixture
def client(app):
    return app.test_client()


def csrf(client, url="/login"):
    html = client.get(url).get_data(as_text=True)
    m = re.search(r'name="_csrf" value="([^"]+)"', html)
    return m.group(1) if m else None


def post(client, url, data=None, **kw):
    data = dict(data or {})
    with client.session_transaction() as s:
        data["_csrf"] = s.get("_csrf")
    return client.post(url, data=data, **kw)


@pytest.fixture
def logged_in(client):
    client.get("/setup")  # creates the csrf token
    r = post(client, "/setup", dict(name="Greg Niehenke", email="greg@example.com",
                                    password="supersecret", password2="supersecret"))
    assert r.status_code == 302
    return client


def make_job(client, insurance=False):
    post(client, "/customers/new", dict(first_name="Jane", last_name="Doe", email="jane@example.com",
                                        phone="(432) 555-1212", street="12 Elm St", city="Midland",
                                        state="TX", zip="79705"))
    data = dict(title="Roof replacement", company_id=1, job_street="12 Elm St", job_city="Midland",
                job_state="TX", job_zip="79705")
    if insurance:
        data.update(is_insurance="1", insurance_carrier="State Farm", claim_number="CL-9", deductible="1,000")
    r = post(client, "/jobs/new?customer_id=1", data)
    assert r.status_code == 302, r.get_data(as_text=True)


ITEMS = dict(pricing="itemized", item_section=["Tear-off", "Materials", "Materials"],
             item_desc=["Tear off", "Shingles", ""],
             item_qty=["30", "32", ""], item_unit=["SQ", "SQ", ""], item_price=["50", "100.50", ""])


def make_estimate(client):
    r = post(client, "/estimates/new", dict(job_id=1))
    assert r.status_code == 302
    r = post(client, "/estimates/1/edit", dict(title="Roof", issue_date="2026-11-24", tax_rate="0",
                                              scope_of_work="Tear off\nInstall", show_acceptance="1", **ITEMS))
    assert r.status_code == 302


def test_csrf_blocks_posts_without_token(client):
    client.get("/setup")
    r = client.post("/setup", data=dict(name="x", email="x@x.com", password="12345678", password2="12345678"))
    assert r.status_code == 400


def test_setup_seeds_companies_and_stages(app, logged_in):
    with app.app_context():
        assert Company.query.count() == 2
        assert Stage.query.filter_by(insurance_only=True).count() == 3
        assert User.query.one().is_admin
    # setup can't be run twice
    assert logged_in.get("/setup").status_code == 302


def test_login_required(client, logged_in):
    post(logged_in, "/logout")
    assert client.get("/jobs/").status_code == 302


def test_pages_render(app, logged_in):
    make_job(logged_in, insurance=True)
    make_estimate(logged_in)
    for url in ["/home", "/jobs/", "/jobs/?view=list", "/jobs/?closed=1", "/jobs/1", "/jobs/1/edit", "/customers/",
                "/customers/1", "/customers/1/edit", "/search?q=jane", "/estimates/", "/estimates/1",
                "/estimates/1/edit", "/estimates/1/email", "/invoices/", "/settings/", "/settings/company/1",
                "/settings/company/2", "/account", "/jobs/new"]:
        r = logged_in.get(url)
        assert r.status_code == 200, url


def test_estimate_totals_and_pdf(app, logged_in):
    make_job(logged_in)
    make_estimate(logged_in)
    with app.app_context():
        est = db.session.get(Estimate, 1)
        assert len(est.items) == 2  # blank row skipped
        assert est.total_cents == 30 * 5000 + 32 * 10050
        assert [s[0] for s in est.sections] == ["Tear-off", "Materials"]
        assert est.number == "E-1001"
    r = logged_in.get("/estimates/1/pdf")
    assert r.mimetype == "application/pdf" and r.data[:4] == b"%PDF"


def test_accepting_estimate_moves_job_and_converts_to_invoice(app, logged_in):
    make_job(logged_in)
    make_estimate(logged_in)
    post(logged_in, "/estimates/1/status", dict(status="accepted"))
    with app.app_context():
        assert db.session.get(Job, 1).stage.name == "Approved"
    r = post(logged_in, "/estimates/1/invoice")
    assert r.status_code == 302
    with app.app_context():
        inv = db.session.get(Invoice, 1)
        assert inv.number == "INV-1001"
        assert inv.total_cents == db.session.get(Estimate, 1).total_cents
        assert inv.due_date is not None


def test_payments_partial_then_paid(app, logged_in):
    make_job(logged_in)
    make_estimate(logged_in)
    post(logged_in, "/estimates/1/invoice")
    post(logged_in, "/invoices/1/payments", dict(amount="1,000.00", method="check", reference="101"))
    with app.app_context():
        inv = db.session.get(Invoice, 1)
        assert inv.display_status == "partial"
        bal = inv.balance_cents
    post(logged_in, "/invoices/1/payments", dict(amount=f"{bal / 100:.2f}", method="zelle"))
    with app.app_context():
        inv = db.session.get(Invoice, 1)
        assert inv.balance_cents == 0 and inv.display_status == "paid"
        assert inv.job.stage.name == "Paid"
    assert logged_in.get("/invoices/1/pdf").data[:4] == b"%PDF"
    # can't delete or void an invoice with payments
    post(logged_in, "/invoices/1/delete")
    with app.app_context():
        assert db.session.get(Invoice, 1) is not None


def test_email_sends_pdf_and_advances_stage(app, logged_in):
    make_job(logged_in)
    make_estimate(logged_in)
    with app.app_context():
        co = db.session.get(Company, 1)
        co.smtp_host, co.smtp_user, co.smtp_password = "smtp.example.com", "greg@roofsbynicholas.com", "pw"
        db.session.commit()
    with mock.patch("app.mailer.smtplib.SMTP") as smtp:
        server = smtp.return_value.__enter__.return_value = smtp.return_value
        r = post(logged_in, "/estimates/1/email", dict(to="jane@example.com", cc="", subject="Your estimate",
                                                      body="Hi Jane"))
        assert r.status_code == 302
        msg = server.send_message.call_args[0][0]
        assert msg["To"] == "jane@example.com"
        atts = list(msg.iter_attachments())
        assert atts and atts[0].get_filename().endswith(".pdf")
        assert "greg@roofsbynicholas.com" in server.send_message.call_args[1]["to_addrs"]  # bcc self
    with app.app_context():
        est = db.session.get(Estimate, 1)
        assert est.status == "sent"
        assert est.job.stage.name == "Estimate Sent"


def test_email_without_settings_shows_error(app, logged_in, monkeypatch):
    for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    make_job(logged_in)
    make_estimate(logged_in)
    r = post(logged_in, "/estimates/1/email", dict(to="jane@example.com", subject="s", body="b"))
    assert r.status_code == 200 and "isn't set up" in r.get_data(as_text=True)


def test_board_drag_move(app, logged_in):
    make_job(logged_in)
    with app.app_context():
        sid = Stage.query.filter_by(name="Scheduled").one().id
    r = post(logged_in, "/jobs/1/stage", dict(stage_id=sid), headers={"X-Requested-With": "fetch"})
    assert r.json["ok"]
    with app.app_context():
        job = db.session.get(Job, 1)
        assert job.stage.name == "Scheduled"
        assert any("Scheduled" in e.text for e in job.events)


def test_logo_upload_and_stage_edit(app, logged_in):
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
           b"\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82")
    with logged_in.session_transaction() as s:
        token = s["_csrf"]
    r = logged_in.post("/settings/company/1", data={"_csrf": token, "name": "Roofs by Nicholas",
                                                    "wordmark": (io.BytesIO(png), "logo.png", "image/png")},
                       content_type="multipart/form-data")
    assert r.status_code == 302
    assert logged_in.get("/settings/company/1/image/wordmark").data == png
    with app.app_context():
        ids = [s.id for s in Stage.query.order_by(Stage.position)]
    data = {"stage_id": ids, "new_name": "Supplement", "new_board": ["insurance"]}
    data.update({f"name_{i}": f"S{i}" for i in ids})
    post(logged_in, "/settings/stages", data)
    with app.app_context():
        assert Stage.query.filter_by(name="Supplement", boards="insurance").count() == 1


def test_staff_cannot_open_settings(app, logged_in):
    post(logged_in, "/settings/users", dict(name="Crew", email="crew@example.com", password="crewpass1"))
    post(logged_in, "/logout")
    post(logged_in, "/login", dict(email="crew@example.com", password="crewpass1"))
    assert logged_in.get("/jobs/").status_code == 200
    assert logged_in.get("/settings/").status_code == 403


def test_no_platform_specific_date_codes():
    """'%-d' style codes crash on Windows."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent / "app"
    import re
    code = re.compile(r"(?<!\{)%-[a-zA-Z]")  # '%-d' etc., but not Jinja's '{%-' whitespace control
    offenders = [str(p) for p in root.rglob("*") if p.suffix in (".py", ".html") and p.name != "dates.py"
                 and code.search(p.read_text(encoding="utf-8"))]
    assert not offenders, offenders


def test_dates_format_without_padding():
    from datetime import date
    from app.dates import long_date, numeric_date, short_date
    d = date(2026, 11, 5)
    assert long_date(d) == "November 5, 2026"
    assert short_date(d) == "Nov 5, 2026"
    assert numeric_date(d) == "11/5/2026"


# ---------------------------------------------------------------- Microsoft 365
class FakeCache:
    has_state_changed = False

    def __init__(self):
        self.data = None

    def deserialize(self, s):
        self.data = s

    def serialize(self):
        return "CACHE"


class FakeApp:
    def __init__(self, client_id, authority=None, token_cache=None):
        self.client_id = client_id

    def initiate_device_flow(self, scopes):
        return {"user_code": "ABCD-1234", "verification_uri": "https://microsoft.com/devicelogin",
                "message": "go", "expires_in": 900}

    def acquire_token_by_device_flow(self, flow):
        return {"access_token": "tok", "id_token_claims": {"preferred_username": "greg@roofsbynicholas.com"}}

    def get_accounts(self, username=None):
        return [{"username": "greg@roofsbynicholas.com"}]

    def acquire_token_silent(self, scopes, account):
        return {"access_token": "tok"}


class FakeMsal:
    PublicClientApplication = FakeApp
    SerializableTokenCache = FakeCache


def test_m365_connect_and_send(app, logged_in, monkeypatch):
    import time
    from app import m365
    monkeypatch.setattr(m365, "_msal", lambda: FakeMsal)
    make_job(logged_in)
    make_estimate(logged_in)
    r = post(logged_in, "/settings/company/1", {"name": "Roofs by Nicholas", "email": "greg@roofsbynicholas.com",
                                                "email_provider": "m365", "ms_client_id": "abc-123"})
    assert r.status_code == 302
    r = post(logged_in, "/settings/company/1/m365/connect")
    assert r.status_code == 302 and r.location.endswith("/m365")
    assert "ABCD-1234" in logged_in.get("/settings/company/1/m365").get_data(as_text=True)
    for _ in range(50):
        state = logged_in.get("/settings/company/1/m365/status").json["state"]
        if state != "waiting":
            break
        time.sleep(0.05)
    assert state == "connected"
    with app.app_context():
        co = db.session.get(Company, 1)
        assert co.ms_account == "greg@roofsbynicholas.com" and co.ms_token_cache == "CACHE"

    sent = {}

    class Resp:
        status_code = 202

    def fake_post(url, json=None, headers=None, timeout=None):
        sent.update(url=url, json=json, headers=headers)
        return Resp()

    import requests
    monkeypatch.setattr(requests, "post", fake_post)
    r = post(logged_in, "/estimates/1/email", dict(to="jane@example.com", cc="adj@ins.com",
                                                  subject="Your estimate", body="Hi"))
    assert r.status_code == 302
    msg = sent["json"]["message"]
    assert sent["url"].endswith("/me/sendMail") and sent["headers"]["Authorization"] == "Bearer tok"
    assert msg["toRecipients"][0]["emailAddress"]["address"] == "jane@example.com"
    assert msg["ccRecipients"][0]["emailAddress"]["address"] == "adj@ins.com"
    assert msg["attachments"][0]["name"].endswith(".pdf") and sent["json"]["saveToSentItems"] is True
    with app.app_context():
        assert db.session.get(Estimate, 1).status == "sent"


def test_m365_not_connected_message(app, logged_in):
    make_job(logged_in)
    make_estimate(logged_in)
    with app.app_context():
        co = db.session.get(Company, 1)
        co.email_provider = "m365"
        db.session.commit()
    r = post(logged_in, "/estimates/1/email", dict(to="jane@example.com", subject="s", body="b"))
    assert "Microsoft 365" in r.get_data(as_text=True)


def test_existing_database_gets_new_columns(tmp_path):
    """Simulate a crm.db made by an older version: missing columns are added on start."""
    import sqlite3
    dbfile = tmp_path / "old.db"
    url = f"sqlite:///{dbfile}"
    create_app({"SQLALCHEMY_DATABASE_URI": url, "TESTING": True})
    con = sqlite3.connect(dbfile)
    con.execute("ALTER TABLE company DROP COLUMN email_provider")
    con.execute("ALTER TABLE company DROP COLUMN ms_token_cache")
    con.commit()
    con.close()
    create_app({"SQLALCHEMY_DATABASE_URI": url, "TESTING": True})
    cols = {r[1] for r in sqlite3.connect(dbfile).execute("PRAGMA table_info(company)")}
    assert {"email_provider", "ms_token_cache"} <= cols
