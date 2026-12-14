"""Ad lead intake: Google Ads webhook, Meta Lead Ads webhook, website/Zapier form."""
import hashlib
import hmac
import json

import pytest

from app import create_app, db
from app.models import AppSetting, Customer, Job, LeadIntake, Task
from test_app import post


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
    assert c.get("/settings/leads").status_code == 200  # makes the secret link + keys
    return c


def cfg(app, key):
    with app.app_context():
        return AppSetting.get(f"leads_{key}")


def test_google_ads_webhook(app, client):
    tok, key = cfg(app, "token"), cfg(app, "google_key")
    anon = app.test_client()
    body = {"lead_id": "L-123", "api_version": "1.0", "form_id": 9, "google_key": key, "is_test": False,
            "user_column_data": [
                {"column_id": "FULL_NAME", "string_value": "Maria Lopez", "column_name": "Full Name"},
                {"column_id": "PHONE_NUMBER", "string_value": "+14325550111"},
                {"column_id": "EMAIL", "string_value": "Maria@Example.com"},
                {"column_id": "STREET_ADDRESS", "string_value": "2201 W Wall St"},
                {"column_id": "CITY", "string_value": "Midland"},
                {"column_id": "POSTAL_CODE", "string_value": "79701"},
                {"column_name": "Is this for an insurance claim?", "string_value": "Yes", "column_id": ""}]}
    assert anon.post(f"/hooks/google/{tok}", json=body).status_code == 200
    assert anon.post(f"/hooks/google/{tok}", json=body).status_code == 200  # Google retries: no duplicate
    with app.app_context():
        job = Job.query.one()
        assert job.customer.first_name == "Maria" and job.customer.last_name == "Lopez"
        assert job.customer.email == "maria@example.com" and job.job_street == "2201 W Wall St"
        assert job.lead_source == "Google ad" and job.board == "retail"
        assert "Is this for an insurance claim: Yes" in job.description
        assert Task.query.one().title.startswith("Call new google ad lead")
    assert anon.post(f"/hooks/google/{tok}", json={**body, "google_key": "wrong"}).status_code == 403
    assert anon.post("/hooks/google/not-the-token", json=body).status_code == 404


def test_meta_webhook(app, client, monkeypatch):
    import requests

    tok, verify = cfg(app, "token"), cfg(app, "meta_verify")
    anon = app.test_client()
    r = anon.get(f"/hooks/meta/{tok}?hub.mode=subscribe&hub.verify_token={verify}&hub.challenge=12345")
    assert r.get_data(as_text=True) == "12345"
    assert anon.get(f"/hooks/meta/{tok}?hub.mode=subscribe&hub.verify_token=nope&hub.challenge=1").status_code == 403
    # route the lead to insurance + Tall City... (company 1 is fine) assigned to Greg
    post(client, "/settings/leads", dict(meta_company="1", meta_board="insurance", meta_rep="1", google_company="1",
                                         google_board="retail", web_company="1", web_board="retail",
                                         google_key=cfg(app, "google_key"), meta_verify=verify,
                                         meta_app_secret="appsecret"))
    payload = json.dumps({"object": "page", "entry": [{"id": "1", "changes": [{"field": "leadgen",
                          "value": {"leadgen_id": "777", "page_id": "1", "form_id": "5"}}]}]}).encode()
    sig = "sha256=" + hmac.new(b"appsecret", payload, hashlib.sha256).hexdigest()
    # bad signature
    assert anon.post(f"/hooks/meta/{tok}", data=payload, content_type="application/json",
                     headers={"X-Hub-Signature-256": "sha256=00"}).status_code == 403
    # no page token yet -> recorded as an error to retry
    assert anon.post(f"/hooks/meta/{tok}", data=payload, content_type="application/json",
                     headers={"X-Hub-Signature-256": sig}).status_code == 200
    with app.app_context():
        assert "page access token" in LeadIntake.query.one().error

    class R:
        status_code = 200

        def json(self):
            return {"field_data": [{"name": "full_name", "values": ["Tom Baker"]}, {"name": "phone_number", "values": ["4325550122"]},
                                   {"name": "street_address", "values": ["3300 Neely Ave"]},
                                   {"name": "when_was_the_hail?", "values": ["Last week"]}],
                    "ad_name": "Hail Dec", "campaign_name": "Storm"}
    calls = []
    monkeypatch.setattr(requests, "get", lambda url, params, timeout: calls.append(params) or R())
    post(client, "/settings/leads", dict(meta_company="1", meta_board="insurance", meta_rep="1", google_key="k",
                                         meta_verify=verify, meta_page_token="PAGETOKEN"))
    with app.app_context():
        rid = LeadIntake.query.one().id
    post(client, "/settings/leads", dict(action="retry", id=str(rid)))
    assert calls[0]["access_token"] == "PAGETOKEN"
    with app.app_context():
        row = LeadIntake.query.one()
        assert row.job_id and not row.error
        job = row.job
        assert job.customer.display_name == "Tom Baker" and job.board == "insurance" and job.is_insurance
        assert job.salesperson_id == 1 and "Storm / Hail Dec" in job.description and "Last week" in job.description
    # same lead again from Meta -> ignored
    anon.post(f"/hooks/meta/{tok}", data=payload, content_type="application/json", headers={"X-Hub-Signature-256": sig})
    with app.app_context():
        assert Job.query.count() == 1


def test_website_form_and_existing_customer(app, client):
    tok = cfg(app, "token")
    anon = app.test_client()
    r = anon.post(f"/hooks/web/{tok}", data={"name": "Ann Ruiz", "phone": "(432) 555-0133", "message": "Fence is leaning",
                                              "service": "Fence repair"})
    assert r.status_code == 200 and "Thanks" in r.get_data(as_text=True)
    # spam bot fills the hidden field
    anon.post(f"/hooks/web/{tok}", data={"name": "Bot", "phone": "1", "website": "http://spam"})
    # same phone again -> same customer, new job; JSON/Zapier style
    r = anon.post(f"/hooks/web/{tok}", json={"first_name": "Ann", "last_name": "Ruiz", "phone": "432-555-0133"})
    assert r.json["ok"]
    with app.app_context():
        assert Customer.query.count() == 1 and Job.query.count() == 2
        assert Job.query.first().title == "Fence repair"
    # nothing usable
    r = anon.post(f"/hooks/web/{tok}", json={"message": "hi"})
    assert r.json["ok"] is False and "No name" in r.json["error"]
    # thank-you redirect
    post(client, "/settings/leads", dict(web_thanks="https://roofsbynicholas.com/thanks", google_key="k", meta_verify="v"))
    r = anon.post(f"/hooks/web/{tok}", data={"name": "Bo", "email": "bo@example.com"})
    assert r.status_code == 302 and r.headers["Location"] == "https://roofsbynicholas.com/thanks"


def test_settings_page_and_test_leads(app, client):
    page = client.get("/settings/leads").get_data(as_text=True)
    tok = cfg(app, "token")
    assert f"/hooks/meta/{tok}" in page and f"/hooks/google/{tok}" in page and f"/hooks/web/{tok}" in page
    post(client, "/settings/leads", dict(action="test", source="meta"))
    with app.app_context():
        assert LeadIntake.query.one().is_test and Job.query.one().customer.first_name == "Test"
    assert "test" in client.get("/settings/leads").get_data(as_text=True)
    post(client, "/settings/leads", dict(action="new_token"))
    assert cfg(app, "token") != tok
    assert app.test_client().post(f"/hooks/web/{tok}", data={"name": "x"}).status_code == 404
    # secrets aren't echoed back
    post(client, "/settings/leads", dict(meta_app_secret="shh-secret", google_key="k", meta_verify="v"))
    assert "shh-secret" not in client.get("/settings/leads").get_data(as_text=True)
