"""AccuLynx-style features: job file tabs, photos/docs, tasks, calendar, orders, costing, insurance,
commissions, reports and e-signature."""
import base64
import io
import re
from datetime import date, timedelta

import pytest
from PIL import Image

from app import create_app, db
from app.models import (Appointment, Company, Estimate, Job, JobCost, JobFile, Order, Supplement, Task, User,
                        Vendor)
from test_app import make_estimate, make_job, post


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


def jpeg_bytes(w=3000, h=2000):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 30)).save(buf, "JPEG")
    return buf.getvalue()


def upload(client, url, data, files):
    with client.session_transaction() as s:
        data["_csrf"] = s["_csrf"]
    data["files"] = files
    return client.post(url, data=data, content_type="multipart/form-data")


def test_all_job_tabs_render(app, client):
    make_job(client, insurance=True)
    make_estimate(client)
    for tab in ["overview", "photos", "documents", "estimates", "orders", "money", "insurance", "tasks", "activity"]:
        r = client.get(f"/jobs/1?tab={tab}")
        assert r.status_code == 200, tab
        assert 'class="milestones"' in r.get_data(as_text=True)
    for url in ["/calendar", "/calendar?view=list", "/calendar?month=2026-02", "/tasks", "/tasks?show=done",
                "/tasks?show=open", "/orders", "/vendors", "/vendors/new", "/reports", "/reports?company=1",
                "/commissions", "/more", "/home", "/calendar/new?job_id=1"]:
        assert client.get(url).status_code == 200, url


def test_photo_upload_resizes_and_makes_thumbnail(app, client):
    make_job(client)
    r = upload(client, "/jobs/1/files", {"kind": "photo", "category": "Damage", "caption": "Hail hits"},
               [(io.BytesIO(jpeg_bytes()), "IMG_1.jpg", "image/jpeg"), (io.BytesIO(jpeg_bytes(800, 600)), "IMG_2.jpg", "image/jpeg")])
    assert r.status_code == 302
    with app.app_context():
        photos = JobFile.query.filter_by(kind="photo").all()
        assert len(photos) == 2 and all(p.category == "Damage" and p.thumb_name for p in photos)
    big = client.get(f"/files/{photos[0].id}")
    im = Image.open(io.BytesIO(big.data))
    assert max(im.size) <= 2000
    assert Image.open(io.BytesIO(client.get(f"/files/{photos[0].id}/thumb").data)).size[0] <= 480
    assert "Hail hits" in client.get("/jobs/1?tab=photos&album=Damage").get_data(as_text=True)
    # photo report + zip
    r = client.get("/jobs/1/photo-report")
    assert r.data[:4] == b"%PDF"
    assert client.get("/jobs/1/photos.zip").data[:2] == b"PK"
    # caption edit, then delete removes the file
    post(client, f"/files/{photos[0].id}/edit", {"caption": "Ridge", "category": "Before"},
         headers={"X-Requested-With": "fetch"})
    with app.app_context():
        assert db.session.get(JobFile, photos[0].id).caption == "Ridge"
    post(client, f"/files/{photos[0].id}/delete")
    assert client.get(f"/files/{photos[0].id}").status_code == 404


def test_documents_and_blocked_types(app, client):
    make_job(client)
    r = upload(client, "/jobs/1/files", {"kind": "doc", "category": "Permit"},
               [(io.BytesIO(b"%PDF-1.4 test"), "permit.pdf", "application/pdf"),
                (io.BytesIO(b"MZ"), "virus.exe", "application/octet-stream")])
    assert r.status_code == 302
    with app.app_context():
        docs = JobFile.query.filter_by(kind="doc").all()
        assert [d.original_name for d in docs] == ["permit.pdf"]
    assert client.get(f"/files/{docs[0].id}?download=1").headers["Content-Disposition"].startswith("attachment")


def test_files_need_login(app, client):
    make_job(client)
    upload(client, "/jobs/1/files", {"kind": "photo"}, [(io.BytesIO(jpeg_bytes(400, 300)), "a.jpg", "image/jpeg")])
    post(client, "/logout")
    assert client.get("/files/1").status_code == 302


def test_tasks_flow(app, client):
    make_job(client)
    post(client, "/tasks/new", dict(job_id=1, title="Order materials", due_date=(date.today() - timedelta(days=1)).isoformat(),
                                    assigned_to_id=1))
    post(client, "/tasks/new", dict(title="Renew license"))
    with app.app_context():
        t = Task.query.filter_by(title="Order materials").one()
        assert t.is_overdue and t.job_id == 1
    page = client.get("/tasks").get_data(as_text=True)
    assert "Overdue" in page and "Renew license" in page
    assert 'class="navn">1<' in client.get("/home").get_data(as_text=True)  # overdue badge
    post(client, f"/tasks/{t.id}/toggle")
    with app.app_context():
        assert db.session.get(Task, t.id).done
    post(client, f"/tasks/{t.id}/edit", dict(action="delete"))
    with app.app_context():
        assert db.session.get(Task, t.id) is None


def test_calendar_flow(app, client):
    make_job(client)
    d = date.today() + timedelta(days=1)
    r = post(client, "/calendar/new", dict(job_id=1, kind="inspection", date=d.isoformat(), start_time="14:30",
                                         duration="90", assigned_to_id=1))
    assert r.status_code == 302
    with app.app_context():
        a = Appointment.query.one()
        assert a.start.hour == 14 and a.start.minute == 30 and (a.end - a.start).seconds == 5400
    month = client.get(f"/calendar?month={d.strftime('%Y-%m')}").get_data(as_text=True)
    assert "2:30 PM" in month
    assert "Inspection" in client.get("/calendar?view=list").get_data(as_text=True)
    assert "Inspection" in client.get("/home").get_data(as_text=True)
    post(client, f"/calendar/{a.id}", dict(kind="install", date=d.isoformat(), all_day="1",
                                          end_date=(d + timedelta(days=1)).isoformat()))
    with app.app_context():
        a = db.session.get(Appointment, a.id)
        assert a.all_day and a.kind == "install"
    post(client, f"/calendar/{a.id}", dict(action="delete"))
    with app.app_context():
        assert Appointment.query.count() == 0


def test_material_and_work_orders(app, client):
    make_job(client)
    make_estimate(client)
    r = post(client, "/orders/new", dict(job_id=1, kind="material"))
    assert r.status_code == 302
    with app.app_context():
        o = Order.query.one()
        assert o.number == "MO-1001" and o.items  # copied from the estimate
        assert [i.description for i in o.items] == ["Shingles"]  # labor/tear-off left off
    r = post(client, f"/orders/{o.id}/edit", dict(vendor_id="new", new_vendor_name="ABC Supply", new_vendor_email="abc@example.com",
                                                needed_date=date.today().isoformat(), color="Weathered Wood",
                                                oi_desc=["Shingles", "Starter strip"], oi_qty=["32", "4"],
                                                oi_unit=["SQ", "BDL"], oi_notes=["", "rakes & eaves"]))
    assert r.status_code == 302
    with app.app_context():
        o = db.session.get(Order, o.id)
        assert o.vendor.name == "ABC Supply" and len(o.items) == 2
    assert client.get(f"/orders/{o.id}").status_code == 200
    assert client.get(f"/orders/{o.id}/pdf").data[:4] == b"%PDF"
    email_page = client.get(f"/orders/{o.id}/email").get_data(as_text=True)
    assert "abc@example.com" in email_page and "Material order MO-1001" in email_page
    post(client, f"/orders/{o.id}/cost", dict(amount="4,210.55", reference="INV-88"))
    with app.app_context():
        assert JobCost.query.one().amount_cents == 421055
    # work order → scheduled adds the install day
    post(client, "/orders/new", dict(job_id=1, kind="work"))
    with app.app_context():
        w = Order.query.filter_by(kind="work").one()
        assert w.number == "WO-1001" and w.scope
    post(client, f"/orders/{w.id}/edit", dict(needed_date=date.today().isoformat(), scope="Tear off\nInstall",
                                            oi_desc=["Install shingles"], oi_qty=["32"], oi_unit=["SQ"], oi_notes=[""]))
    post(client, f"/orders/{w.id}/status", dict(status="scheduled"))
    with app.app_context():
        assert Appointment.query.filter_by(kind="install").count() == 1
    assert client.get(f"/orders/{w.id}/pdf").data[:4] == b"%PDF"


def test_costing_profit_and_commission(app, client):
    make_job(client)
    make_estimate(client)
    post(client, "/estimates/1/status", dict(status="accepted"))
    post(client, "/jobs/1/costs", dict(category="Materials", amount="2000"))
    post(client, "/jobs/1/costs", dict(category="Labor", amount="1500"))
    post(client, "/settings/users/1", dict(action="sales", is_sales="1", commission_rate="10", commission_basis="profit"))
    post(client, "/jobs/1/commission", dict(salesperson_id="1"))
    with app.app_context():
        job = db.session.get(Job, 1)
        contract = job.estimates[0].total_cents
        assert job.contract_cents == contract and job.cost_cents == 350000
        assert job.profit_cents == contract - 350000
        assert job.commission_cents == round((contract - 350000) * 0.10)
    page = client.get("/commissions").get_data(as_text=True)
    assert "Jane Doe" in page
    post(client, "/jobs/1/commission", dict(status="paid"))
    with app.app_context():
        assert db.session.get(Job, 1).commission_paid_on == date.today()
    assert "Job profitability" in client.get("/reports").get_data(as_text=True)


def test_insurance_claim_math(app, client):
    make_job(client, insurance=True)
    make_estimate(client)
    post(client, "/jobs/1/claim", dict(rcv="18,000", acv="12,500", deductible="1,000", mortgage_company="Wells"))
    post(client, "/jobs/1/supplements", dict(description="Drip edge", requested="650"))
    post(client, "/jobs/1/supplements", dict(description="O&P", requested="3,000"))
    with app.app_context():
        s1, s2 = Supplement.query.order_by(Supplement.id).all()
    post(client, f"/supplements/{s1.id}", dict(action="approved", approved="600"))
    post(client, f"/supplements/{s2.id}", dict(action="denied"))
    post(client, "/estimates/1/invoice")
    post(client, "/invoices/1/payments", dict(amount="12,500", method="insurance"))
    with app.app_context():
        job = db.session.get(Job, 1)
        assert job.claim_total_cents == 1_860_000
        assert job.depreciation_cents == 550_000
        assert job.insurance_received_cents == 1_250_000
        assert job.carrier_owes_cents == 1_860_000 - 100_000 - 1_250_000
    assert "Carrier still owes" in client.get("/jobs/1?tab=insurance").get_data(as_text=True)


def _sig_png():
    buf = io.BytesIO()
    im = Image.new("RGBA", (400, 120), (0, 0, 0, 0))
    for x in range(20, 380):
        im.putpixel((x, 60 + (x % 20)), (16, 36, 58, 255))
    im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def test_esign_in_person_and_link(app, client):
    make_job(client)
    make_estimate(client)
    r = client.get("/estimates/1/sign")
    assert r.status_code == 302 and "/sign/" in r.location
    token = re.search(r"/sign/([^?]+)", r.location).group(1)
    page = client.get(f"/sign/{token}?in_person=1").get_data(as_text=True)
    assert "Sign &amp; accept" in page
    # missing signature is rejected
    r = post(client, f"/sign/{token}", dict(name="Jane Doe", agree="1", signature="", in_person="1"))
    assert "Please sign" in r.get_data(as_text=True)
    r = post(client, f"/sign/{token}", dict(name="Jane Doe", agree="1", signature=_sig_png(), in_person="1"))
    assert r.status_code == 302
    with app.app_context():
        est = db.session.get(Estimate, 1)
        assert est.is_signed and est.status == "accepted" and est.signed_in_person
        assert est.job.stage.name == "Approved"
    assert "Thank you" in client.get(f"/sign/{token}").get_data(as_text=True)
    assert client.get("/estimates/1/pdf").data[:4] == b"%PDF"
    assert "Signed by Jane Doe" in client.get("/estimates/1").get_data(as_text=True)
    # editing a signed estimate voids the signature
    post(client, "/estimates/1/edit", dict(title="Roof v2", tax_rate="0", pricing="itemized", item_desc=["Tear off"], item_qty=["1"],
                                           item_price=["100"], item_section=[""], item_unit=[""]))
    with app.app_context():
        assert not db.session.get(Estimate, 1).is_signed


def test_public_signing_link_works_without_login(app, client):
    make_job(client)
    make_estimate(client)
    post(client, "/estimates/1/sign-link")
    assert "/sign/" in client.get("/estimates/1?link=1").get_data(as_text=True)
    with app.app_context():
        token = db.session.get(Estimate, 1).sign_token
    post(client, "/logout")
    other = app.test_client()
    page = other.get(f"/sign/{token}")
    assert page.status_code == 200
    with other.session_transaction() as s:
        csrf = s["_csrf"]
    r = other.post(f"/sign/{token}", data=dict(_csrf=csrf, name="Jane Doe", agree="1", signature=_sig_png()))
    assert r.status_code == 302
    with app.app_context():
        est = db.session.get(Estimate, 1)
        assert est.is_signed and not est.signed_in_person
    assert other.get("/sign/not-a-real-token").status_code == 404
    assert other.get("/estimates/1").status_code == 302  # the rest of the CRM still needs a login


def test_delete_job_removes_files(app, client):
    make_job(client)
    upload(client, "/jobs/1/files", {"kind": "photo"}, [(io.BytesIO(jpeg_bytes(400, 300)), "a.jpg", "image/jpeg")])
    import os
    with app.app_context():
        from app.files import abs_path
        path = abs_path(JobFile.query.one().stored_name)
    assert os.path.exists(path)
    post(client, "/jobs/1/delete")
    assert not os.path.exists(path)


def test_dashboard_pipeline_actions_and_feed(app, client):
    make_job(client, insurance=True)
    make_estimate(client)
    with app.app_context():
        from app.models import Stage
        groups = {s.name: s.group for s in Stage.query.all()}
    assert groups["Lead"] == "lead" and groups["Inspection"] == "lead"
    assert groups["Insurance Approved"] == "prospect" and groups["Estimate Sent"] == "prospect"
    assert groups["Scheduled"] == "approved" and groups["Completed"] == "completed"
    assert groups["Invoiced"] == "invoiced" and groups["Paid"] == "closed"
    page = client.get("/home").get_data(as_text=True)
    assert "Current Pipeline" in page and "Action Items" in page and "Activity Feed" in page
    assert "New lead:" in page  # job created shows as a new lead
    # unassigned lead shows as an action item and in its list
    from app import actions
    with app.test_request_context():
        from flask_login import login_user
        with app.app_context():
            login_user(db.session.get(User, 1))
            counts = {i["key"]: i["count"] for i in actions.summary(True)}
    assert counts["unassigned"] == 1
    for key in actions.BY_KEY:
        assert client.get(f"/actions/{key}").status_code == 200, key
    assert "Jane Doe" in client.get("/actions/unassigned").get_data(as_text=True)
    assert client.get("/actions/nope").status_code == 404
    # pipeline circles filter the jobs list
    r = client.get("/jobs/?group=lead&view=list").get_data(as_text=True)
    assert "Jobs · Lead" in r and "Jane Doe" in r
    assert "Jane Doe" not in client.get("/jobs/?group=approved&view=list").get_data(as_text=True)


def test_boards_stages_and_dashboards(app, client):
    from app.models import Stage, board_stages
    with app.app_context():
        ins = [s.name for s in board_stages("insurance")]
        ret = [s.name for s in board_stages("retail")]
        insp = [s.name for s in board_stages("inspection")]
    assert "Claim Filed" in ins and "Claim Filed" not in ret and "Estimate Sent" in ret
    assert insp == ["Inspection Requested", "Inspection Scheduled", "Inspected", "Report Sent", "Invoiced", "Paid", "Lost"]

    # one job on each board
    post(client, "/customers/new", dict(first_name="Ann", last_name="Insp", street="1 A St"))
    post(client, "/customers/new", dict(first_name="Rob", last_name="Retail", street="2 B St"))
    post(client, "/customers/new", dict(first_name="Ivy", last_name="Claim", street="3 C St"))
    post(client, "/jobs/new?customer_id=1", dict(title="Home-sale inspection", company_id=1, board="inspection"))
    post(client, "/jobs/new?customer_id=2", dict(title="Re-roof", company_id=1, board="retail"))
    post(client, "/jobs/new?customer_id=3", dict(title="Hail claim", company_id=1, board="insurance"))
    with app.app_context():
        j1, j2, j3 = (db.session.get(Job, i) for i in (1, 2, 3))
        assert (j1.board, j1.stage.name) == ("inspection", "Inspection Requested")
        assert (j2.board, j2.stage.name, j2.is_insurance) == ("retail", "Lead", False)
        assert (j3.board, j3.is_insurance) == ("insurance", True)

    insp_dash = client.get("/home?board=inspection").get_data(as_text=True)
    assert "Inspection Dashboard" in insp_dash and "Inspection Requested" in insp_dash  # circle labels use stage names
    assert "Inspections not scheduled" in insp_dash and "Supplements pending" not in insp_dash
    assert "Ann Insp" in insp_dash and "Rob Retail" not in insp_dash  # feed filtered
    # the board choice is remembered
    assert "Inspection Dashboard" in client.get("/home").get_data(as_text=True)
    assert "Ann Insp" in client.get("/actions/inspect").get_data(as_text=True)
    ins_dash = client.get("/home?board=insurance").get_data(as_text=True)
    assert "Supplements pending" in ins_dash and "Inspections not scheduled" not in ins_dash
    assert "Unassigned leads" in client.get("/home?board=all").get_data(as_text=True)

    # jobs board shows only that board's stages and jobs
    r = client.get("/jobs/?board=retail").get_data(as_text=True)
    assert "Retail jobs" in r and "Rob Retail" in r and "Ivy Claim" not in r and "Claim Filed" not in r
    r = client.get("/jobs/?board=inspection").get_data(as_text=True)
    assert "Inspection Scheduled" in r and "Estimate Sent" not in r
    client.get("/jobs/?board=all")

    # job page milestones follow the board
    page = client.get("/jobs/1").get_data(as_text=True)
    assert "Report Sent" in page and "Estimate Sent" not in page and "Claim Filed" not in page
    assert "?tab=insurance" not in client.get("/jobs/2").get_data(as_text=True)

    # switching boards moves the job to a matching stage
    post(client, "/jobs/2/edit", dict(title="Re-roof", company_id=1, board="inspection"))
    with app.app_context():
        j2 = db.session.get(Job, 2)
        assert j2.board == "inspection" and j2.stage.name == "Inspection Requested"

    # auto-advance never jumps onto another board's stage
    with app.app_context():
        j1 = db.session.get(Job, 1)
        assert j1.advance_to("estimate_sent") is False
        assert j1.advance_to("invoiced") is True


def test_old_database_gets_boards(tmp_path):
    """A crm.db from before boards existed: stages get boards, inspection stages are added, jobs get a board."""
    import sqlite3
    dbfile = tmp_path / "old.db"
    url = f"sqlite:///{dbfile}"
    a = create_app({"SQLALCHEMY_DATABASE_URI": url, "TESTING": True})
    c = a.test_client()
    c.get("/setup")
    post(c, "/setup", dict(name="G", email="g@example.com", password="supersecret", password2="supersecret"))
    post(c, "/customers/new", dict(first_name="Old", last_name="Job"))
    post(c, "/jobs/new?customer_id=1", dict(title="Claim", company_id=1, is_insurance="1"))
    con = sqlite3.connect(dbfile)
    con.execute("DELETE FROM stage WHERE boards = 'inspection'")
    con.execute("UPDATE stage SET boards = NULL")
    con.execute("UPDATE job SET board = NULL")
    con.commit()
    con.close()
    a2 = create_app({"SQLALCHEMY_DATABASE_URI": url, "TESTING": True})
    with a2.app_context():
        from app.models import Stage, board_stages
        assert db.session.get(Job, 1).board == "insurance"
        assert [s.name for s in board_stages("inspection")][:4] == ["Inspection Requested", "Inspection Scheduled",
                                                                   "Inspected", "Report Sent"]
        positions = [s.position for s in Stage.query.order_by(Stage.position)]
        assert len(positions) == len(set(positions))
        assert Stage.query.filter_by(name="Claim Filed").one().boards == "insurance"


def test_full_backup_and_restore_into_new_crm(app, client, tmp_path):
    make_job(client, insurance=True)
    make_estimate(client)
    upload(client, "/jobs/1/files", {"kind": "photo", "category": "Damage"},
           [(io.BytesIO(jpeg_bytes(800, 600)), "a.jpg", "image/jpeg")])
    post(client, "/estimates/1/invoice")
    post(client, "/invoices/1/payments", dict(amount="100", method="check"))
    r = client.get("/settings/backup.zip")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    backup = r.data

    new = create_app({"SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'new.db'}", "TESTING": True,
                      "UPLOAD_FOLDER": str(tmp_path / "new_uploads")})
    c2 = new.test_client()
    c2.get("/setup")
    with c2.session_transaction() as s:
        tok = s["_csrf"]
    r = c2.post("/setup", data={"_csrf": tok, "action": "restore", "backup": (io.BytesIO(backup), "b.zip")},
                content_type="multipart/form-data")
    assert r.status_code == 302 and r.location.endswith("/login")
    with new.app_context():
        from app.models import Company, Invoice, Stage
        assert db.session.get(Job, 1).customer.display_name == "Jane Doe"
        assert db.session.get(Invoice, 1).paid_cents == 10000
        assert db.session.get(Company, 1).wordmark  # logos came over
        assert Stage.query.filter_by(boards="inspection").count() == 4
        photo = JobFile.query.one()
    # same login works, photo opens, new records get fresh ids
    post(c2, "/login", dict(email="greg@example.com", password="supersecret"))
    assert c2.get(f"/files/{photo.id}").status_code == 200
    post(c2, "/customers/new", dict(first_name="New", last_name="Person"))
    with new.app_context():
        from app.models import Customer
        assert Customer.query.count() == 2
    # restoring again is refused now that it has data
    assert c2.get("/setup").status_code == 302


def test_setup_code_and_login_lockout(tmp_path, monkeypatch):
    monkeypatch.setenv("SETUP_CODE", "abc123")
    a = create_app({"SQLALCHEMY_DATABASE_URI": "sqlite://", "TESTING": True})
    c = a.test_client()
    assert "Setup code" in c.get("/setup").get_data(as_text=True)
    r = post(c, "/setup", dict(name="X", email="x@example.com", password="longpassword1", password2="longpassword1",
                               setup_code="wrong"))
    assert "setup code isn" in r.get_data(as_text=True) and "Create account" in r.get_data(as_text=True)
    r = post(c, "/setup", dict(name="G", email="g@example.com", password="longpassword1", password2="longpassword1",
                               setup_code="abc123"))
    assert r.status_code == 302
    post(c, "/logout")
    from app.routes import auth
    auth._fails.clear()
    for _ in range(auth.MAX_FAILS):
        post(c, "/login", dict(email="g@example.com", password="nope"))
    r = post(c, "/login", dict(email="g@example.com", password="longpassword1"))
    assert "Too many wrong passwords" in r.get_data(as_text=True)
    auth._fails.clear()


def test_owner_dashboard_periods(app, client):
    make_job(client)
    make_estimate(client)
    post(client, "/estimates/1/status", dict(status="accepted"))
    post(client, "/estimates/1/invoice")
    post(client, "/invoices/1/mark-sent")
    post(client, "/invoices/1/payments", dict(amount="500", method="check"))
    from app import owner
    with app.app_context():
        total = db.session.get(Estimate, 1).total_cents
        for kind in ("week", "month", "year"):
            s, e, label, buckets = owner.period_bounds(kind, date.today())
            r = owner.compute(s, e, buckets=buckets)
            assert r["leads"] == 1 and r["sold"] == 1 and r["sold_amt"] == total, kind
            assert r["collected_amt"] == 50000 and r["invoiced_amt"] == total
            assert sum(t["sold"] for t in r["trend"]) == total
            assert len(r["trend"]) == {"week": 7, "year": 12}.get(kind, len(r["trend"]))
        # nothing in the previous year
        s, e, _, _ = owner.period_bounds("year", date(date.today().year - 1, 6, 1))
        assert owner.compute(s, e)["leads"] == 0
        # board filter
        s, e, _, _ = owner.period_bounds("month", date.today())
        assert owner.compute(s, e, board="inspection")["leads"] == 0
    for q in ["", "?period=week", "?period=year", "?period=month&d=2025-02-10", "?board=insurance", "?company=1"]:
        r = client.get("/owner" + q)
        assert r.status_code == 200, q
    page = client.get("/owner?period=year").get_data(as_text=True)
    assert "Owner Dashboard" in page and "Close rate" in page and "Jan" in page
    assert owner.change(150, 100) == 50.0 and owner.change(0, 0) is None


def test_call_text_email_logging(app, client, monkeypatch):
    make_job(client)
    page = client.get("/jobs/1").get_data(as_text=True)
    assert 'data-contact="call"' in page and 'data-contact="text"' in page and "/jobs/1/message" in page
    r = post(client, "/jobs/1/contact", dict(kind="call", outcome="voicemail", notes="call back after 5"),
             headers={"X-Requested-With": "fetch"})
    assert r.json["ok"]
    tpls = client.get("/jobs/1/texts").json["templates"]
    assert any("Jane" in t for t in tpls) and all("{" not in t for t in tpls)
    post(client, "/jobs/1/contact", dict(kind="text", outcome="sent", body=tpls[0]), headers={"X-Requested-With": "fetch"})
    with app.app_context():
        kinds = [e.kind for e in db.session.get(Job, 1).events]
        texts = [e.text for e in db.session.get(Job, 1).events]
    assert "call" in kinds and "text" in kinds
    assert any("left voicemail. call back after 5" in t for t in texts)
    act = client.get("/jobs/1?tab=activity&f=calls").get_data(as_text=True)
    assert "left voicemail" in act and "Texted" not in act
    # in-app email goes through the company mailbox and is logged
    sent = {}
    from app import mailer
    monkeypatch.setattr(mailer, "send", lambda co, to, subject, body, cc=None, attachments=(): sent.update(to=to, subject=subject))
    monkeypatch.setattr(mailer, "is_configured", lambda co: True)
    assert client.get("/jobs/1/message").status_code == 200
    r = post(client, "/jobs/1/message", dict(to="jane@example.com", subject="Your roof", body="Hi"))
    assert r.status_code == 302 and sent["to"] == "jane@example.com"
    assert "Emailed Jane" in client.get("/jobs/1?tab=activity&f=emails").get_data(as_text=True)
    # custom templates per company
    post(client, "/settings/company/1", dict(name="Roofs by Nicholas", text_templates="Hey {first_name}, it's {my_name}"))
    assert client.get("/jobs/1/texts").json["templates"] == ["Hey Jane, it's Greg"]


def test_contracts_fill_sign_initials_and_pdf(app, client):
    make_job(client, insurance=True)
    make_estimate(client)
    from app.models import Contract, ContractTemplate
    with app.app_context():
        names = [t.name for t in ContractTemplate.query.filter_by(company_id=1).all()]
        tpl = ContractTemplate.query.filter_by(company_id=1, name="Roofing Contract").one()
        ins_tpl = ContractTemplate.query.filter_by(company_id=1, name="Insurance Restoration Agreement").one()
        job = db.session.get(Job, 1)
        offered = [t.name for t in job.company_contract_templates]
    assert names == ["Insurance Restoration Agreement", "Roofing Contract", "Inspection Agreement"]
    assert "Inspection Agreement" not in offered and "Roofing Contract" in offered  # insurance job
    assert "Edit contract templates" in client.get("/jobs/1?tab=estimates").get_data(as_text=True)

    r = post(client, "/contracts/new", dict(job_id=1, template_id=tpl.id))
    assert r.status_code == 302
    with app.app_context():
        c = Contract.query.one()
        assert "Jane Doe" in c.body and "12 Elm St" in c.body and "{" not in c.body
        assert "Texas law requires a person insured" in c.body and "third business day" in c.body
        assert c.initial_count == 2 and c.number == "C-1001"
        total = db.session.get(Estimate, 1).total_cents
        assert f"${total / 100:,.2f}" in c.body
    assert client.get(f"/contracts/{c.id}").status_code == 200
    assert client.get(f"/contracts/{c.id}/pdf").data[:4] == b"%PDF"
    assert client.get(f"/contracts/{c.id}/email").status_code == 200

    r = client.get(f"/contracts/{c.id}/sign")
    token = re.search(r"/c/([^?]+)", r.location).group(1)
    page = client.get(f"/c/{token}?in_person=1").get_data(as_text=True)
    assert page.count('name="init_') == 2
    from test_features import _sig_png
    r = post(client, f"/c/{token}", dict(name="Jane Doe", initials="JD", init_1="JD", agree="1",
                                       signature=_sig_png(), in_person="1"))
    assert "Initial each paragraph" in r.get_data(as_text=True)
    r = post(client, f"/c/{token}", dict(name="Jane Doe", initials="jd", init_1="JD", init_2="JD", agree="1",
                                       signature=_sig_png(), in_person="1"))
    assert r.status_code == 302
    with app.app_context():
        c = Contract.query.one()
        assert c.is_signed and c.initials == "JD" and c.status == "signed"
        assert c.job.stage.name == "Approved"  # roofing contract marks the job sold
        assert db.session.get(Estimate, 1).status == "accepted"
    assert client.get(f"/contracts/{c.id}/pdf").data[:4] == b"%PDF"
    assert "Signed by Jane Doe" in client.get(f"/contracts/{c.id}").get_data(as_text=True)
    # signed contracts can't be edited or deleted
    assert client.get(f"/contracts/{c.id}/edit").status_code == 302
    post(client, f"/contracts/{c.id}/delete")
    with app.app_context():
        assert Contract.query.count() == 1
    # contingency agreement doesn't mark sold; void hides the link
    post(client, "/contracts/new", dict(job_id=1, template_id=ins_tpl.id))
    with app.app_context():
        c2 = Contract.query.filter_by(title="Insurance Restoration Agreement").one()
        assert c2.marks_sold is False and c2.initial_count == 4
    client.get(f"/contracts/{c2.id}/sign")
    with app.app_context():
        tok2 = db.session.get(Contract, c2.id).sign_token
    post(client, f"/contracts/{c2.id}/void")
    assert client.get(f"/c/{tok2}").status_code == 404
    # template editor
    assert client.get("/settings/contracts").status_code == 200
    r = post(client, f"/settings/contracts/{tpl.id}", dict(name="Roofing Contract", body="## Test\n[INITIAL] Hello {customer_name}",
                                                          boards=["retail"], active="1"))
    with app.app_context():
        t = db.session.get(ContractTemplate, tpl.id)
        assert t.boards == "retail" and not t.marks_sold


def test_camera_page_and_rapid_uploads(app, client):
    make_job(client)
    page = client.get("/jobs/1/camera?album=Damage").get_data(as_text=True)
    assert "getUserMedia" in page and 'data-album="Damage" class="on"' in page
    assert "/jobs/1/camera" in client.get("/jobs/1").get_data(as_text=True)
    for i in range(3):
        with client.session_transaction() as s:
            tok = s["_csrf"]
        r = client.post("/jobs/1/files", data={"_csrf": tok, "kind": "photo", "category": "Damage",
                                               "files": [(io.BytesIO(jpeg_bytes(640, 480)), f"p{i}.jpg", "image/jpeg")]},
                        content_type="multipart/form-data", headers={"X-Requested-With": "fetch"})
        assert r.json["saved"] == 1
    with app.app_context():
        assert JobFile.query.filter_by(category="Damage").count() == 3
        logs = [e.text for e in db.session.get(Job, 1).events if e.kind == "file"]
    assert logs == ["Added 3 photos to Damage"]  # one feed entry, not three
