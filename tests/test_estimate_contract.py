"""Estimate and contract as one document, with the company's terms and conditions."""
import base64
import re

import pytest

from app import create_app, db
from app.models import Company, Contract, ContractTemplate, Estimate
from test_app import make_job, post

PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 400).decode()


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
    post(c, "/estimates/new", dict(job_id=1))
    post(c, "/estimates/1/edit", dict(title="Roof replacement", pricing="lump", lump_sum="18450", m_squares="32",
                                      scope_of_work="## Tear-off\nRemove all roofing to the deck.\n\n- New drip edge"))
    return c


def roofing_tpl(app):
    with app.app_context():
        return ContractTemplate.query.filter_by(company_id=1, name="Roofing Contract").one().id


def test_terms_loaded_for_roofs_by_nicholas_only(app, client):
    with app.app_context():
        rbn = Company.query.filter_by(name="Roofs by Nicholas").one()
        tce = Company.query.filter_by(name="Tall City Exteriors").one()
        assert rbn.contract_conditions.startswith("## THIS IS A LEGALLY BINDING CONTRACT -- READ CAREFULLY")
        assert "1 ½%" in rbn.contract_conditions and "\n20. If any provision" in rbn.contract_conditions
        assert not tce.contract_conditions


def test_combined_document(app, client):
    page = client.get("/estimates/1").get_data(as_text=True)
    assert "Make estimate &amp; contract" in page
    post(client, "/contracts/new", dict(estimate_id=1, template_id=roofing_tpl(app), combined="1"))
    with app.app_context():
        c = Contract.query.one()
        assert c.combined and c.title == "Estimate & Roofing Contract" and c.marks_sold
        assert "As described in the Scope of Work section of this document." in c.body
        assert "This contract is between Roofs by Nicholas (“Company”)" in c.conditions
        from app.pdf import pdf_filename
        assert pdf_filename(c, "contract").startswith("Estimate-Contract-C-")
    with app.test_request_context():
        from app.pdf import render_html
        html = render_html(db.session.get(Contract, 1), "contract")
    # estimate first, then the contract terms, then the terms & conditions, then signatures
    i_est = html.index("Estimate Summary")
    i_terms = html.index("Contract price")
    i_conds = html.index("THIS IS A LEGALLY BINDING CONTRACT")
    i_sig = html.index("Signatures")
    assert i_est < i_terms < i_conds < i_sig
    assert "<b>32</b> squares of roofing" in html and "$18,450.00" in html
    assert "20. If any provision of this contract" in html
    assert "/contracts/1" in client.get("/estimates/1").get_data(as_text=True)


def test_follows_estimate_until_signed_then_frozen(app, client):
    post(client, "/contracts/new", dict(estimate_id=1, template_id=roofing_tpl(app), combined="1"))
    # estimate price changes before signing -> the contract follows
    post(client, "/estimates/1/edit", dict(title="Roof replacement", pricing="lump", lump_sum="19000",
                                           scope_of_work="## Tear-off\nRemove all roofing to the deck."))
    client.get("/contracts/1")
    with app.app_context():
        c = db.session.get(Contract, 1)
        assert "$19,000.00" in c.body and c.price_cents == 1900000
    # customer signs (in person): estimate part shown, terms shown, initials required
    tok = re.search(r"/c/([^?]+)", client.get("/contracts/1/sign").location).group(1)
    page = client.get(f"/c/{tok}?in_person=1").get_data(as_text=True)
    assert "Remove all roofing to the deck." in page and "Terms and conditions" in page
    assert "including the terms and conditions" in page and "$19,000.00" in page
    n = page.count('name="init_')
    data = dict(name="Jane Doe", initials="JD", agree="1", signature=PNG, in_person="1",
                **{f"init_{i}": "JD" for i in range(1, n + 1)})
    r = post(client, f"/c/{tok}", data)
    assert r.status_code == 302
    with app.app_context():
        c = db.session.get(Contract, 1)
        assert c.is_signed and c.estimate_snapshot and "$19,000.00" in c.estimate_snapshot
        assert c.estimate.status == "accepted"
    # estimate edited after signing: the signed document doesn't change
    post(client, "/estimates/1/edit", dict(title="Roof replacement", pricing="lump", lump_sum="25000"))
    assert "won&#39;t change the signed document" in client.get("/estimates/1/edit").get_data(as_text=True) or \
        "change the signed document" in client.get("/estimates/1/edit").get_data(as_text=True)
    client.get("/contracts/1")
    with app.test_request_context():
        from app.pdf import render_html
        html = render_html(db.session.get(Contract, 1), "contract")
    assert "$19,000.00" in html and "$25,000.00" not in html


def test_hand_edited_terms_stay_and_separate_contracts_still_work(app, client):
    post(client, "/contracts/new", dict(estimate_id=1, template_id=roofing_tpl(app), combined="1"))
    post(client, "/contracts/1/edit", dict(title="Estimate & Roofing Contract", body="## Parties\nCustom wording."))
    post(client, "/estimates/1/edit", dict(title="Roof replacement", pricing="lump", lump_sum="20000"))
    client.get("/contracts/1")
    with app.app_context():
        assert db.session.get(Contract, 1).body == "## Parties\nCustom wording."
    # job tab: unchecked box -> a contract on its own
    post(client, "/contracts/new", dict(job_id=1, template_id=roofing_tpl(app), combined=["0"]))
    with app.app_context():
        c = db.session.get(Contract, 2)
        assert not c.combined and c.title == "Roofing Contract" and c.conditions is None
    # company terms are editable in Settings
    with app.app_context():
        cid = Company.query.filter_by(name="Roofs by Nicholas").one().id
    assert "THIS IS A LEGALLY BINDING CONTRACT" in client.get(f"/settings/company/{cid}").get_data(as_text=True)
