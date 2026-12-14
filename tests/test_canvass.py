"""Canvassing: doors, knocks, leads from the door, territories, rep locations and canvasser logins."""
import json

import pytest

from app import create_app, db
from app.models import Appointment, Customer, Door, Job, Knock, RepPing, Territory, User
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
    return c


def add_canvasser(app, client):
    post(client, "/settings/users", dict(name="Rico Door", email="rico@example.com", password="knockknock", role="canvasser"))
    with app.app_context():
        u = User.query.filter_by(email="rico@example.com").one()
        assert u.is_canvasser
        return u.id


def login_as(app, email, pw):
    c = app.test_client()
    c.get("/login")
    post(c, "/login", dict(email=email, password=pw))
    return c


def test_knock_creates_door_and_reuses_it_nearby(app, client):
    r = post(client, "/canvass/knock", dict(status="not_home", lat="31.99731", lng="-102.07792", street="4410 Neely Ave",
                                             city="Midland"))
    assert r.status_code == 200 and r.json["door"]["status"] == "not_home"
    # a few meters away = the same house
    r = post(client, "/canvass/knock", dict(status="come_back", lat="31.99733", lng="-102.07790",
                                             come_back_at="2026-12-20T17:30", notes="Husband home after 5"))
    assert r.json["door"]["knocks"] == 2
    # across the street = a new door
    post(client, "/canvass/knock", dict(status="not_interested", lat="31.99780", lng="-102.07792"))
    with app.app_context():
        assert Door.query.count() == 2 and Knock.query.count() == 3
        d = Door.query.filter_by(street="4410 Neely Ave").one()
        assert d.status == "come_back" and d.come_back_at.hour == 17 and d.notes == "Husband home after 5"
    data = client.get("/canvass/data?bounds=31.99,-102.08,32.0,-102.07").json
    assert len(data["doors"]) == 2 and "reps" in data
    assert client.get("/canvass/data?bounds=40,-90,41,-89").json["doors"] == []
    assert client.get("/canvass/").status_code == 200


def test_bad_knocks_rejected(app, client):
    assert post(client, "/canvass/knock", dict(status="bogus", lat="31.9", lng="-102")).status_code == 400
    assert post(client, "/canvass/knock", dict(status="not_home")).status_code == 400
    assert post(client, "/canvass/knock", dict(status="not_home", lat="nan", lng="-102")).status_code == 400


def test_door_becomes_lead_with_inspection(app, client):
    did = post(client, "/canvass/knock", dict(status="lead", lat="31.9973", lng="-102.0779", street="4410 Neely Ave",
                                               city="Midland", zip="79707")).json["door"]["id"]
    r = post(client, f"/canvass/doors/{did}/lead", dict(first_name="Mike", last_name="Alvarez", phone="432-555-0100",
                                                       board="insurance", appointment="2026-12-16T10:00",
                                                       salesperson_id="1", notes="Hail on back slope"))
    assert r.json["ok"] and r.json["door"]["status"] == "appointment" and r.json["job_url"]
    with app.app_context():
        job = Job.query.one()
        assert job.customer.source == "Door knock" and job.lead_source == "Door knock"
        assert job.canvasser.name == "Greg Niehenke" and job.board == "insurance" and job.is_insurance
        assert job.job_street == "4410 Neely Ave" and job.lat == pytest.approx(31.9973)
        appt = Appointment.query.one()
        assert appt.kind == "inspection" and appt.start.hour == 10 and appt.assigned_to_id == 1
        assert db.session.get(Door, did).job_id == job.id
    # name required
    r = post(client, f"/canvass/doors/{did}/lead", dict(first_name="", last_name=""))
    assert r.status_code == 400
    assert "Door knock" in client.get("/jobs/1").get_data(as_text=True) or client.get("/jobs/1").status_code == 200


def test_canvasser_only_sees_canvassing(app, client):
    add_canvasser(app, client)
    rico = login_as(app, "rico@example.com", "knockknock")
    for url in ["/home", "/jobs", "/customers", "/estimates", "/settings/", "/owner", "/reports"]:
        r = rico.get(url)
        assert r.status_code == 302 and "/canvass" in r.headers["Location"], url
    assert rico.get("/canvass/").status_code == 200
    assert rico.get("/canvass/mine").status_code == 200
    assert rico.get("/account").status_code == 200
    assert rico.get("/canvass/manage").status_code == 403
    # can't post to other parts of the CRM
    assert post(rico, "/customers/new", dict(first_name="X")).status_code == 403
    # knocks + leads work and are credited to them; no job link, no rep locations
    did = post(rico, "/canvass/knock", dict(status="lead", lat="31.9973", lng="-102.0779", street="1 Elm")).json["door"]["id"]
    r = post(rico, f"/canvass/doors/{did}/lead", dict(first_name="Ana", board="retail"))
    assert r.json["ok"] and r.json["job_url"] is None
    assert "reps" not in rico.get("/canvass/data?bounds=31.9,-102.1,32.1,-102").json
    assert "Ana" in rico.get("/canvass/mine").get_data(as_text=True)
    page = rico.get("/canvass/").get_data(as_text=True)
    assert "Manage" not in page and "‹ CRM" not in page
    # the owner sees them on the leaderboard
    board = client.get("/canvass/manage").get_data(as_text=True)
    assert "Rico Door" in board and "Canvasser" in board


def test_territories_and_visibility(app, client):
    rico_id = add_canvasser(app, client)
    poly = [[31.99, -102.09], [31.99, -102.07], [32.00, -102.07], [32.00, -102.09]]
    post(client, "/canvass/knock", dict(status="not_home", lat="31.995", lng="-102.08"))  # inside, knocked before
    post(client, "/canvass/territories", dict(name="Grassland", color="#ff0000", polygon=json.dumps(poly),
                                              users=str(rico_id), users_sent="1"))
    post(client, "/canvass/territories", dict(name="Other side", polygon=json.dumps([[30, -101], [30, -100], [31, -100]]),
                                              users_sent="1"))
    with app.app_context():
        t = Territory.query.filter_by(name="Grassland").one()
        assert t.contains(31.995, -102.08) and not t.contains(31.98, -102.08)
        assert t.assigned_ids == [rico_id]
        assert Door.query.one().territory_id == t.id
    rico = login_as(app, "rico@example.com", "knockknock")
    names = [t["name"] for t in rico.get("/canvass/data?bounds=31,-103,33,-101").json["territories"]]
    assert names == ["Grassland"]
    assert len(client.get("/canvass/data?bounds=31,-103,33,-101").json["territories"]) == 2
    # new door inside gets tagged
    post(rico, "/canvass/knock", dict(status="renter", lat="31.996", lng="-102.075"))
    with app.app_context():
        assert all(d.territory_id for d in Door.query.all())
    # delete
    with app.app_context():
        tid = Territory.query.filter_by(name="Grassland").one().id
    post(client, "/canvass/territories", dict(id=str(tid), action="delete"))
    with app.app_context():
        assert Territory.query.count() == 1 and Door.query.filter(Door.territory_id.isnot(None)).count() == 0


def test_rep_locations(app, client):
    add_canvasser(app, client)
    rico = login_as(app, "rico@example.com", "knockknock")
    assert post(rico, "/canvass/ping", dict(lat="31.9973", lng="-102.0779", accuracy="8")).json["ok"]
    assert post(rico, "/canvass/ping", dict(lat="31.99731", lng="-102.0779")).json.get("skipped")  # hasn't moved
    post(rico, "/canvass/ping", dict(lat="31.9990", lng="-102.0779"))
    with app.app_context():
        assert RepPing.query.count() == 2
    reps = client.get("/canvass/data?bounds=31.9,-102.1,32.1,-102").json["reps"]
    assert [r["user"] for r in reps] == ["Rico Door"] and reps[0]["lat"] == pytest.approx(31.999)
    assert post(rico, "/canvass/ping", dict(lat="x")).status_code == 400


def test_user_role_changes(app, client):
    uid = add_canvasser(app, client)
    post(client, f"/settings/users/{uid}", dict(action="staff"))
    with app.app_context():
        assert db.session.get(User, uid).role == "staff"
    post(client, f"/settings/users/{uid}", dict(action="canvasser"))
    post(client, "/settings/users/1", dict(action="canvasser"))  # can't demote yourself
    with app.app_context():
        assert db.session.get(User, uid).role == "canvasser" and db.session.get(User, 1).role == "admin"
    assert "Canvasser" in client.get("/users").get_data(as_text=True)
    assert 'value="canvasser"' in client.get("/users/new").get_data(as_text=True)
    # the Users page form can make a canvasser too
    r = post(client, "/users/new", dict(name="Door Two", email="two@example.com", password="knockknock", role="canvasser",
                                        company_id="1"))
    with app.app_context():
        assert User.query.filter_by(email="two@example.com").one().is_canvasser
