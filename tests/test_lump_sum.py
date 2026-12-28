"""Lump-sum bidding: a written scope of work + one job total."""
import io

import pytest

from app import create_app, db
from app.models import Estimate, Invoice, JobFile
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
    make_job(c)
    return c


SCOPE = """## Tear-off
Remove all existing roofing down to the deck.
Haul away all debris.

## Installation
- Synthetic underlayment over the entire roof
- **Owens Corning Duration** shingles, color: Driftwood
1. Day one: tear-off and dry-in

Magnetic sweep of the yard and driveway."""


def make_estimate(client, **extra):
    post(client, "/estimates/new", dict(job_id=1))
    data = dict(title="Roof replacement", issue_date="2026-12-28", scope_of_work=SCOPE, lump_sum="18,450.00",
                pricing="lump", show_acceptance="1")
    data.update(extra)
    return post(client, "/estimates/1/edit", data)


def test_new_estimate_is_lump_sum_and_totals(app, client):
    page = client.get("/estimates/1/edit") if False else None
    post(client, "/estimates/new", dict(job_id=1))
    form = client.get("/estimates/1/edit").get_data(as_text=True)
    assert 'name="lump_sum"' in form and 'value="lump" checked' in form and "Scope of work" in form
    post(client, "/estimates/1/edit", dict(title="Roof", scope_of_work=SCOPE, pricing="lump", lump_sum="$18,450",
                                           tax_rate="0"))
    with app.app_context():
        est = db.session.get(Estimate, 1)
        assert est.is_lump and est.total_cents == 1845000 and est.items == []
    # tax and discount still work on a lump sum
    post(client, "/estimates/1/edit", dict(title="Roof", scope_of_work=SCOPE, pricing="lump", lump_sum="1000",
                                           tax_rate="8.25", discount="50"))
    with app.app_context():
        assert db.session.get(Estimate, 1).total_cents == 100000 + 8250 - 5000


def test_pdf_shows_scope_document_and_one_total(app, client):
    make_estimate(client)
    with app.test_request_context():
        from app.pdf import render_html
        html = render_html(db.session.get(Estimate, 1), "estimate")
    assert '<h3 class="scopeh">Tear-off</h3>' in html and '<h3 class="scopeh">Installation</h3>' in html
    assert "Remove all existing roofing down to the deck.<br>Haul away all debris." in html
    assert "<li><b>Owens Corning Duration</b> shingles, color: Driftwood</li>" in html
    assert "1. Day one: tear-off and dry-in" in html
    assert "complete scope of work as described above" in html and "$18,450.00" in html
    assert "Itemized Estimate" not in html
    # the estimate page shows it too
    assert "$18,450.00" in client.get("/estimates/1").get_data(as_text=True)


def test_old_one_line_per_item_scopes_still_bullets(app):
    from app.scope import blocks, grouped
    assert blocks("Tear off\nInstall shingles") == [("li", "Tear off"), ("li", "Install shingles")]
    assert grouped("## A\n- x\n- y\ntext") == [("h", "A"), ("ul", ["x", "y"]), ("p", "text")]
    from app.scope import inline
    assert str(inline("<b>x</b> **y**")) == "&lt;b&gt;x&lt;/b&gt; <b>y</b>"


def test_switching_between_lump_and_line_items(app, client):
    post(client, "/estimates/new", dict(job_id=1))
    post(client, "/estimates/1/edit", dict(title="Roof", pricing="itemized", item_section=["", ""],
                                           item_desc=["Tear off", "Shingles"], item_qty=["30", "32"],
                                           item_unit=["SQ", "SQ"], item_price=["50", "100"]))
    with app.app_context():
        assert db.session.get(Estimate, 1).total_cents == 30 * 5000 + 32 * 10000
    # switch to lump without typing a total: carries the line-item total over
    post(client, "/estimates/1/edit", dict(title="Roof", pricing="lump"))
    with app.app_context():
        est = db.session.get(Estimate, 1)
        assert est.is_lump and est.lump_sum_cents == 470000 and est.total_cents == 470000
    post(client, "/estimates/1/edit", dict(title="Roof", pricing="lump", lump_sum="5000"))
    with app.app_context():
        assert db.session.get(Estimate, 1).total_cents == 500000


def test_invoice_from_lump_estimate_and_lump_invoice(app, client):
    make_estimate(client)
    post(client, "/estimates/1/invoice", {})
    with app.app_context():
        inv = Invoice.query.one()
        assert inv.is_lump and inv.total_cents == 1845000 and "estimate E-" in inv.work_description
    # bill a 50% deposit instead
    post(client, "/invoices/1/edit", dict(title="Deposit", pricing="lump", lump_sum="9225",
                                          work_description="50% deposit due at signing for the roof replacement."))
    with app.app_context():
        inv = db.session.get(Invoice, 1)
        assert inv.total_cents == 922500 and inv.balance_cents == 922500
    with app.test_request_context():
        from app.pdf import render_html
        html = render_html(db.session.get(Invoice, 1), "invoice")
    assert "50% deposit due at signing" in html and "$9,225.00" in html
    form = client.get("/invoices/1/edit").get_data(as_text=True)
    assert "What this invoice is for" in form and 'name="lump_sum"' in form


def tiny_pdf(text="Scope page"):
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(612, 792)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def test_attached_scope_pdf_is_added_and_word_is_emailed(app, client, monkeypatch):
    make_estimate(client)
    r = post(client, "/estimates/1/edit", dict(title="Roof", pricing="lump", lump_sum="18450", scope_of_work=SCOPE,
                                               scope_file=(io.BytesIO(tiny_pdf()), "Scope - Smith roof.pdf")))
    assert r.status_code == 302
    with app.app_context():
        est = db.session.get(Estimate, 1)
        assert est.scope_file.original_name == "Scope - Smith roof.pdf" and est.scope_file.category == "Scope of work"
    # rendered estimate + 1 attached page
    from pypdf import PdfReader
    import app.pdf as pdfmod
    monkeypatch.setattr(pdfmod, "html_to_pdf", lambda html: tiny_pdf())
    with app.test_request_context():
        out = pdfmod.render_pdf(db.session.get(Estimate, 1), "estimate")
    assert len(PdfReader(io.BytesIO(out)).pages) == 2
    page = client.get("/estimates/1/edit").get_data(as_text=True)
    assert "Scope - Smith roof.pdf" in page and "added to the end" in page
    # wrong type refused
    r = post(client, "/estimates/1/edit", dict(title="Roof", pricing="lump", lump_sum="18450",
                                               scope_file=(io.BytesIO(b"x"), "notes.txt")))
    assert "PDF or Word" in client.get(r.headers["Location"]).get_data(as_text=True)
    # Word scope: emailed alongside the estimate PDF
    post(client, "/estimates/1/edit", dict(title="Roof", pricing="lump", lump_sum="18450",
                                           scope_file=(io.BytesIO(b"PK\x03\x04 word"), "Scope.docx")))
    sent = {}
    from app import mailer
    monkeypatch.setattr(mailer, "is_configured", lambda co: True)
    monkeypatch.setattr(mailer, "send", lambda co, to, subj, body, cc=None, attachments=(): sent.update(att=attachments))
    assert "plus Scope.docx" in client.get("/estimates/1/email").get_data(as_text=True)
    post(client, "/estimates/1/email", dict(to="jane@example.com", subject="Estimate", body="Hi"))
    names = [a[0] for a in sent["att"]]
    assert len(names) == 2 and names[1] == "Scope.docx" and names[0].endswith(".pdf")
    # pick an existing job document instead; remove
    with app.app_context():
        pdf_id = JobFile.query.filter(JobFile.original_name.like("%.pdf")).first().id
    post(client, "/estimates/1/edit", dict(title="Roof", pricing="lump", lump_sum="1", scope_file_pick=str(pdf_id)))
    with app.app_context():
        assert db.session.get(Estimate, 1).scope_file_id == pdf_id
    post(client, "/estimates/1/edit", dict(title="Roof", pricing="lump", lump_sum="1", remove_scope_file="1"))
    with app.app_context():
        assert db.session.get(Estimate, 1).scope_file_id is None
    # deleting the job document unlinks it
    post(client, "/estimates/1/edit", dict(title="Roof", pricing="lump", lump_sum="1", scope_file_pick=str(pdf_id)))
    post(client, f"/files/{pdf_id}/delete", {})
    with app.app_context():
        assert db.session.get(Estimate, 1).scope_file_id is None


def test_contract_uses_written_scope(app, client):
    make_estimate(client)
    with app.app_context():
        from app.contracts import fill
        est = db.session.get(Estimate, 1)
        body = fill("Scope:\n{scope}\nPrice: {price}", est.job, est)
    assert "Tear-off:" in body and "- Synthetic underlayment over the entire roof" in body
    assert "Owens Corning Duration shingles" in body and "**" not in body and "$18,450.00" in body


def test_existing_estimates_upgrade_as_itemized(tmp_path):
    """A crm.db from before lump-sum pricing keeps its line-item totals."""
    import sqlite3
    dbfile = tmp_path / "old.db"
    a = create_app({"SQLALCHEMY_DATABASE_URI": f"sqlite:///{dbfile}", "TESTING": True})
    c = a.test_client()
    c.get("/setup")
    post(c, "/setup", dict(name="G", email="g@example.com", password="supersecret", password2="supersecret"))
    make_job(c)
    post(c, "/estimates/new", dict(job_id=1))
    post(c, "/estimates/1/edit", dict(title="R", pricing="itemized", item_desc=["Tear off"], item_qty=["10"],
                                      item_price=["100"], item_unit=[""], item_section=[""]))
    # simulate the old database: drop the new columns
    con = sqlite3.connect(dbfile)
    for t in ("estimate", "invoice"):
        con.execute(f'ALTER TABLE "{t}" DROP COLUMN pricing')
        con.execute(f'ALTER TABLE "{t}" DROP COLUMN lump_sum_cents')
    con.commit()
    con.close()
    b = create_app({"SQLALCHEMY_DATABASE_URI": f"sqlite:///{dbfile}", "TESTING": True})
    with b.app_context():
        est = db.session.get(Estimate, 1)
        assert est.pricing == "itemized" and est.total_cents == 100000


def test_roof_measurements_in_included(app, client):
    make_estimate(client, m_squares="32", m_ridge_lf="48", m_valley_lf="", m_pipe_jacks="3", m_vents="4",
                  m_vent_type="", included="Permit")
    with app.test_request_context():
        from app.pdf import render_html
        html = render_html(db.session.get(Estimate, 1), "estimate")
    inc = html[html.index("Included</h2>"):]
    assert "<b>32</b> squares of roofing" in inc and "<b>48</b> linear feet of ridge" in inc
    assert '<span class="blank"></span> linear feet of drip edge' in inc
    assert '<span class="blank"></span> linear feet of valley' in inc
    assert "<b>3</b> pipe jacks" in inc and '<b>4</b> vents, type: <span class="blank wide"></span>' in inc
    assert "<li>Permit</li>" in inc
    assert 'name="m_squares" value="32"' in client.get("/estimates/1/edit").get_data(as_text=True)
    post(client, "/estimates/1/duplicate", {})
    with app.app_context():
        assert db.session.get(Estimate, 2).m_ridge_lf == "48"
