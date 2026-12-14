"""Company pages (one per company) and the user list with company assignments."""
import pytest

from app import create_app
from app.models import Company, User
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


def test_admin_is_on_both_companies_after_setup(app, client):
    with app.app_context():
        u = User.query.one()
        assert [c.id for c in u.companies] == [1, 2]


def test_company_pages_render_with_their_own_jobs(app, client):
    make_job(client)  # job for company 1
    make_estimate(client)
    post(client, "/estimates/1/status", dict(status="sent"))
    with app.app_context():
        names = [c.name for c in Company.query.order_by(Company.id)]
    r1 = client.get("/companies/1").get_data(as_text=True)
    r2 = client.get("/companies/2").get_data(as_text=True)
    assert names[0] in r1 and names[1] in r2
    assert "Jane Doe" in r1 and "Jane Doe" not in r2
    assert "Greg Niehenke" in r1 and "Greg Niehenke" in r2  # team list
    idx = client.get("/companies").get_data(as_text=True)
    assert all(n in idx for n in names)
    assert client.get("/companies/99").status_code == 404


def test_user_list_add_edit_and_filter_by_company(app, client):
    r = post(client, "/users/new", dict(name="Crew Lead", email="crew@example.com", password="crewpass1",
                                        role="staff", company_id=["2"], phone="432-555-0000"))
    assert r.status_code == 302
    with app.app_context():
        crew = User.query.filter_by(email="crew@example.com").one()
        assert [c.id for c in crew.companies] == [2]
        crew_id = crew.id
    assert "Crew Lead" in client.get("/users?company=2").get_data(as_text=True)
    assert "Crew Lead" not in client.get("/users?company=1").get_data(as_text=True)
    assert "Crew Lead" in client.get("/companies/2").get_data(as_text=True)
    assert "Crew Lead" not in client.get("/companies/1").get_data(as_text=True)

    # needs at least one company
    post(client, f"/users/{crew_id}", dict(name="Crew Lead", email="crew@example.com", role="staff", active="1"))
    with app.app_context():
        assert len(db_user(crew_id).companies) == 1

    # move to both companies, then deactivate
    post(client, f"/users/{crew_id}", dict(name="Crew Lead", email="crew@example.com", role="staff", active="1",
                                           company_id=["1", "2"], is_sales="1", commission_rate="5"))
    with app.app_context():
        u = db_user(crew_id)
        assert len(u.companies) == 2 and u.is_sales and u.commission_rate == 5
    post(client, f"/users/{crew_id}", dict(name="Crew Lead", email="crew@example.com", role="staff",
                                           company_id=["1", "2"]))
    assert "<b>Crew Lead</b>" not in client.get("/users").get_data(as_text=True)
    assert "<b>Crew Lead</b>" in client.get("/users?show=all").get_data(as_text=True)

    # an admin can't lock themselves out
    post(client, "/users/1", dict(name="Greg Niehenke", email="greg@example.com", role="staff", active="1",
                                  company_id=["1"]))
    with app.app_context():
        assert db_user(1).is_admin and len(db_user(1).companies) == 2


def test_staff_can_view_users_but_not_edit(app, client):
    post(client, "/users/new", dict(name="Office", email="office@example.com", password="officepw1", role="staff",
                                    company_id=["1"]))
    client.post("/logout", data={"_csrf": client_csrf(client)})
    client.get("/login")
    post(client, "/login", dict(email="office@example.com", password="officepw1"))
    assert client.get("/users").status_code == 200
    assert client.get("/companies/1").status_code == 200
    assert client.get("/users/new").status_code == 403
    assert client.get("/users/1").status_code == 403


def db_user(uid):
    from app import db
    return db.session.get(User, uid)


def client_csrf(client):
    with client.session_transaction() as s:
        return s["_csrf"]


def test_tall_city_contact_details(tmp_path):
    from app import create_app, db
    from app.models import Company

    app = create_app({"SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path}/c.db", "TESTING": True})
    with app.app_context():
        from app.seed import seed_defaults
        seed_defaults()
        tce = Company.query.filter_by(name="Tall City Exteriors").one()
        rbn = Company.query.filter_by(name="Roofs by Nicholas").one()
        assert tce.address == rbn.address == "10204 FM 307, Midland, TX"
        assert tce.office_phone == "(432) 279-1900"
        assert tce.website == "tallcityexteriors.com" and tce.email == "greg@tallcityexteriors.com"
        tce.website = None
        # an older install with the placeholder gets fixed on startup; typed-in values are left alone
        tce.address, tce.office_phone = "Midland, TX", None
        rbn.office_phone = "(432) 520-7348"
        db.session.commit()
    app2 = create_app({"SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path}/c.db", "TESTING": True})
    with app2.app_context():
        tce = Company.query.filter_by(name="Tall City Exteriors").one()
        assert tce.address == "10204 FM 307, Midland, TX" and tce.office_phone == "(432) 279-1900"
        assert tce.website == "tallcityexteriors.com"
        tce.office_phone = "(432) 555-0000"
        db.session.commit()
    app3 = create_app({"SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path}/c.db", "TESTING": True})
    with app3.app_context():
        assert Company.query.filter_by(name="Tall City Exteriors").one().office_phone == "(432) 555-0000"
