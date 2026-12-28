"""Calendar sync to Outlook / Google (with the outside services faked) and the .ics feed."""
import json
import re
import time
from datetime import date, timedelta

import pytest

from app import calsync, create_app, db
from app.models import AppSetting, Appointment, User
from test_app import make_job, post

# appointment dates a little in the future, so "upcoming" always includes them
D0 = date.today() + timedelta(days=30)
D = {n: (D0 + timedelta(days=n)).isoformat() for n in range(5)}
C = {n: (D0 + timedelta(days=n)).strftime("%Y%m%d") for n in range(5)}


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


class FakeResp:
    def __init__(self, status, body=None):
        self.status_code, self._body, self.text = status, body or {}, json.dumps(body or {})

    def json(self):
        return self._body


@pytest.fixture
def fake_google(monkeypatch):
    """Pretend to be Google: token endpoint + a calendar that stores events in a dict."""
    import requests

    events, calls, counter = {}, [], [0]

    def handler(method, url, **kw):
        calls.append((method, url))
        if url == calsync.G_TOKEN:
            return FakeResp(200, {"access_token": "AT", "expires_in": 3600, "refresh_token": "RT",
                                  "id_token": "x." + __import__("base64").urlsafe_b64encode(b'{"email":"greg@gmail.com"}').decode().rstrip("=") + ".y"})
        assert kw["headers"]["Authorization"] == "Bearer AT"
        if method == "POST":
            counter[0] += 1
            eid = f"ev{counter[0]}"
            events[eid] = kw["json"]
            return FakeResp(200, {"id": eid})
        eid = url.rsplit("/", 1)[1]
        if method == "PUT":
            if eid not in events:
                return FakeResp(404)
            events[eid] = kw["json"]
            return FakeResp(200, {"id": eid})
        if method == "DELETE":
            events.pop(eid, None)
            return FakeResp(204)
        raise AssertionError(url)

    for m in ("post", "put", "delete", "patch"):
        monkeypatch.setattr(requests, m, lambda url, _m=m.upper(), **kw: handler(_m, url, **kw))
    return events, calls


def setup_google(app, client):
    post(client, "/settings/calendar", dict(google_client_id="cid.apps.googleusercontent.com",
                                            google_client_secret="sek", timezone="America/Chicago"))
    r = client.get("/account/calendar/google")
    assert r.status_code == 302 and "accounts.google.com" in r.headers["Location"]
    state = re.search(r"state=([^&]+)", r.headers["Location"]).group(1)
    assert "calendar.events" in r.headers["Location"].replace("%2F", "/")
    return state


def new_appt(client, **kw):
    data = dict(kind="inspection", date=D[0], start_time="10:00", duration="90", assigned_to_id="1",
                location="4410 Neely Ave", job_id="1")
    data.update(kw)
    return post(client, "/calendar/new", data)


def test_google_connect_and_follow_changes(app, client, fake_google):
    events, calls = fake_google
    make_job(client)
    new_appt(client)  # made before connecting; copied over on connect
    state = setup_google(app, client)
    r = client.get(f"/account/calendar/google/callback?code=abc&state={state}")
    assert r.status_code == 302
    with app.app_context():
        u = db.session.get(User, 1)
        assert u.cal_google_account == "greg@gmail.com"
        a = Appointment.query.one()
        assert a.g_event_id == "ev1" and a.cal_user_id == 1 and not a.cal_error
    ev = events["ev1"]
    assert ev["start"] == {"dateTime": D[0] + "T10:00:00", "timeZone": "America/Chicago"}
    assert ev["end"]["dateTime"] == D[0] + "T11:30:00" and "Inspection" in ev["summary"] and ev["location"] == "4410 Neely Ave"
    assert "/jobs/1" in ev["description"]
    # edit -> same event updated
    post(client, "/calendar/1", dict(kind="inspection", date=D[1], start_time="14:00", duration="60",
                                     assigned_to_id="1", location="4410 Neely Ave"))
    assert list(events) == ["ev1"] and events["ev1"]["start"]["dateTime"] == D[1] + "T14:00:00"
    # deleted on Google's side -> recreated
    events.clear()
    post(client, "/calendar/1", dict(kind="inspection", date=D[1], start_time="15:00", duration="60",
                                     assigned_to_id="1"))
    assert list(events) == ["ev2"]
    # unassign -> removed from Greg's calendar
    post(client, "/calendar/1", dict(kind="inspection", date=D[1], start_time="15:00", duration="60",
                                     assigned_to_id=""))
    assert events == {}
    with app.app_context():
        a = db.session.get(Appointment, 1)
        assert a.g_event_id is None and a.cal_user_id is None
    # reassign, then delete in CRM -> removed
    post(client, "/calendar/1", dict(kind="inspection", date=D[1], start_time="15:00", duration="60", assigned_to_id="1"))
    assert len(events) == 1
    post(client, "/calendar/1", dict(action="delete"))
    assert events == {}
    # all-day
    new_appt(client, all_day="1", kind="install", end_date=D[3])
    ev = list(events.values())[0]
    assert ev["start"] == {"date": D[0]} and ev["end"] == {"date": D[3]}


def test_google_bad_state_and_errors_dont_block_saving(app, client, fake_google, monkeypatch):
    make_job(client)
    setup_google(app, client)
    r = client.get("/account/calendar/google/callback?code=abc&state=wrong", follow_redirects=True)
    assert "stale" in r.get_data(as_text=True)
    state = setup_google(app, client)
    client.get(f"/account/calendar/google/callback?code=abc&state={state}")
    import requests

    def down(url, **kw):
        raise requests.ConnectionError("offline")
    monkeypatch.setattr(requests, "post", down)
    monkeypatch.setattr(requests, "put", down)
    with app.app_context():  # force a token refresh to hit the network
        u = db.session.get(User, 1)
        t = json.loads(u.cal_google_token)
        t["expires_at"] = time.time() - 5
        u.cal_google_token = json.dumps(t)
        db.session.commit()
    r = new_appt(client)
    assert r.status_code == 302
    with app.app_context():
        a = Appointment.query.one()
        assert a.start.hour == 10 and "internet" in a.cal_error
    page = client.get("/account/calendar").get_data(as_text=True)
    assert "couldn't be copied" in page


def test_not_set_up_messages(app, client):
    r = client.get("/account/calendar/google", follow_redirects=True)
    assert "set up yet" in r.get_data(as_text=True)
    page = client.get("/account/calendar").get_data(as_text=True)
    assert "Calendar feed link" in page and "Not set up yet" in page
    assert client.get("/settings/calendar").status_code == 200
    # secret isn't shown back
    post(client, "/settings/calendar", dict(google_client_id="cid", google_client_secret="topsecret"))
    assert "topsecret" not in client.get("/settings/calendar").get_data(as_text=True)
    post(client, "/settings/calendar", dict(google_client_id="cid", google_client_secret="••••••••"))
    with app.app_context():
        assert AppSetting.get("google_client_secret") == "topsecret"


def test_outlook_device_flow(app, client, monkeypatch):
    """Fake MSAL + Graph."""
    import requests

    created = {}

    class FakeCache:
        has_state_changed = False

        def serialize(self):
            return "{}"

        def deserialize(self, s):
            pass

    class FakeApp:
        def __init__(self, *a, **kw):
            pass

        def initiate_device_flow(self, scopes):
            assert scopes == ["Calendars.ReadWrite"]
            return {"user_code": "ABCD1234", "verification_uri": "https://microsoft.com/devicelogin"}

        def acquire_token_by_device_flow(self, flow):
            return {"access_token": "MT", "id_token_claims": {"preferred_username": "greg@roofsbynicholas.com"}}

        def get_accounts(self, username=None):
            return [{"username": "greg@roofsbynicholas.com"}]

        def acquire_token_silent(self, scopes, account):
            return {"access_token": "MT"}

    import msal
    monkeypatch.setattr(msal, "PublicClientApplication", FakeApp)
    monkeypatch.setattr(msal, "SerializableTokenCache", FakeCache)

    def gpost(url, **kw):
        assert url.endswith("/me/events") and kw["headers"]["Authorization"] == "Bearer MT"
        created["e1"] = kw["json"]
        return FakeResp(201, {"id": "e1"})

    def gpatch(url, **kw):
        created[url.rsplit("/", 1)[1]] = kw["json"]
        return FakeResp(200, {})

    monkeypatch.setattr(requests, "post", gpost)
    monkeypatch.setattr(requests, "patch", gpatch)
    make_job(client)
    with app.app_context():
        from app.models import Company
        Company.query.first().ms_client_id = "11111111-2222-3333-4444-555555555555"
        db.session.commit()
    post(client, "/account/calendar/outlook")
    assert "ABCD1234" in client.get("/account/calendar").get_data(as_text=True)
    for _ in range(50):
        j = client.get("/account/calendar/outlook/status").json
        if j["state"] != "waiting":
            break
        time.sleep(0.05)
    assert j["state"] == "connected"
    new_appt(client)
    assert created["e1"]["subject"].startswith("Inspection") and created["e1"]["start"]["timeZone"] == "America/Chicago"
    post(client, "/calendar/1", dict(kind="adjuster", date=D[2], start_time="09:00", duration="60", assigned_to_id="1"))
    assert created["e1"]["start"]["dateTime"].startswith(D[2] + "T09:00")
    with app.app_context():
        assert Appointment.query.one().ms_event_id == "e1"
    assert "Outlook" in client.get("/account").get_data(as_text=True)


def test_ics_feed(app, client):
    make_job(client)
    new_appt(client)
    new_appt(client, assigned_to_id="", date=D[2])
    post(client, "/account/calendar/feed")
    with app.app_context():
        tok = db.session.get(User, 1).cal_feed_token
    r = client.get(f"/cal/{tok}.ics")
    body = r.get_data(as_text=True)
    assert r.mimetype == "text/calendar" and body.count("BEGIN:VEVENT") == 1
    assert f"DTSTART;TZID=America/Chicago:{C[0]}T100000" in body and "\r\n" in body
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    assert client.get(f"/cal/{tok}.ics?all=1").get_data(as_text=True).count("BEGIN:VEVENT") == 2
    assert client.get("/cal/nope-nope-nope-nope-nope.ics").status_code == 404
    # works without logging in
    anon = app.test_client()
    assert anon.get(f"/cal/{tok}.ics").status_code == 200
    post(client, "/account/calendar/feed", dict(off="1"))
    assert anon.get(f"/cal/{tok}.ics").status_code == 404
