"""Door-to-door canvassing: a map of doors with knock outcomes, territories, rep locations, and turning a
door into a lead with an appointment."""
import json
import math
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db
from ..models import (DOOR_STATUSES, DOOR_STATUS_COLORS, DOOR_STATUS_LABELS, Appointment, Company, Customer, Door,
                      Job, Knock, RepPing, Stage, Territory, User, first_stage)
from . import admin_required

bp = Blueprint("canvass", __name__, url_prefix="/canvass")
SAME_DOOR_METERS = 12


def _meters(lat1, lng1, lat2, lng2):
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _float(name):
    try:
        v = float(request.values.get(name))
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _local_today_start_utc():
    start = datetime.combine(date.today(), datetime.min.time())
    return start + (datetime.utcnow() - datetime.now())


def _door_json(d):
    return {
        "id": d.id, "lat": d.lat, "lng": d.lng, "address": d.address, "street": d.street, "city": d.city,
        "status": d.status, "label": DOOR_STATUS_LABELS.get(d.status, d.status),
        "color": DOOR_STATUS_COLORS.get(d.status, "#888"), "owner": d.owner_name, "notes": d.notes,
        "knocks": d.knock_count or 0,
        "last": d.last_knocked_at.isoformat() + "Z" if d.last_knocked_at else None,
        "by": d.last_user.name if d.last_user else None,
        "come_back": d.come_back_at.isoformat() if d.come_back_at else None,
        "job_url": url_for("jobs.show", jid=d.job_id) if d.job_id and not current_user.is_canvasser else None,
        "has_job": bool(d.job_id),
    }


def _territory_json(t):
    return {"id": t.id, "name": t.name, "color": t.color, "points": t.points, "users": t.assigned_ids}


def _visible_territories():
    ts = Territory.query.filter_by(active=True).all()
    if current_user.is_canvasser:
        ts = [t for t in ts if current_user.id in t.assigned_ids]
    return ts


# ================================================================ rep map
@bp.route("/")
@login_required
def map_view():
    reps = User.query.filter_by(active=True).order_by(User.name).all()
    sales = [u for u in reps if not u.is_canvasser]
    companies = Company.query.order_by(Company.id).all()
    start = _local_today_start_utc()
    mine_today = Knock.query.filter(Knock.user_id == current_user.id, Knock.created_at >= start).count()
    leads_today = Job.query.filter(Job.canvasser_id == current_user.id, Job.created_at >= start).count()
    return render_template("canvass/map.html", statuses=DOOR_STATUSES, sales=sales, companies=companies,
                           mine_today=mine_today, leads_today=leads_today,
                           territories=[_territory_json(t) for t in _visible_territories()])


@bp.route("/data")
@login_required
def data():
    try:
        s, w, n, e = (float(x) for x in request.args.get("bounds", "").split(","))
    except ValueError:
        abort(400)
    q = Door.query.filter(Door.lat >= s, Door.lat <= n, Door.lng >= w, Door.lng <= e)
    doors = q.order_by(Door.last_knocked_at.desc()).limit(3000).all()
    out = {"doors": [_door_json(d) for d in doors], "territories": [_territory_json(t) for t in _visible_territories()]}
    if not current_user.is_canvasser:
        out["reps"] = _rep_positions()
    return jsonify(out)


def _rep_positions():
    since = datetime.utcnow() - timedelta(hours=12)
    latest = {}
    for p in RepPing.query.filter(RepPing.created_at >= since).order_by(RepPing.created_at).all():
        latest[p.user_id] = p
    return [{"user": p.user.name, "id": p.user_id, "lat": p.lat, "lng": p.lng, "color": p.user.color or "#174666",
             "minutes": int((datetime.utcnow() - p.created_at).total_seconds() // 60)} for p in latest.values()]


@bp.route("/ping", methods=["POST"])
@login_required
def ping():
    lat, lng = _float("lat"), _float("lng")
    if lat is None or lng is None:
        abort(400)
    last = RepPing.query.filter_by(user_id=current_user.id).order_by(RepPing.created_at.desc()).first()
    # skip if the phone hasn't moved and it's been under 2 minutes
    if last and _meters(last.lat, last.lng, lat, lng) < 15 and (datetime.utcnow() - last.created_at).seconds < 120:
        return jsonify(ok=True, skipped=True)
    db.session.add(RepPing(user_id=current_user.id, lat=lat, lng=lng, accuracy=_float("accuracy")))
    # keep a week of history
    RepPing.query.filter(RepPing.created_at < datetime.utcnow() - timedelta(days=7)).delete()
    db.session.commit()
    return jsonify(ok=True)


def _territory_for(lat, lng):
    for t in Territory.query.filter_by(active=True).all():
        if t.contains(lat, lng):
            return t.id
    return None


@bp.route("/knock", methods=["POST"])
@login_required
def knock():
    """Record a knock. Uses door_id, or lat/lng (+ address) to find or create the door."""
    status = request.form.get("status")
    if status not in DOOR_STATUS_LABELS:
        abort(400)
    door = db.session.get(Door, request.form.get("door_id", type=int) or 0)
    if not door:
        lat, lng = _float("lat"), _float("lng")
        if lat is None or lng is None:
            abort(400)
        near = Door.query.filter(Door.lat.between(lat - 0.0003, lat + 0.0003),
                                 Door.lng.between(lng - 0.0003, lng + 0.0003)).all()
        near = [d for d in near if _meters(d.lat, d.lng, lat, lng) <= SAME_DOOR_METERS]
        door = near[0] if near else None
        if not door:
            door = Door(lat=lat, lng=lng, territory_id=_territory_for(lat, lng))
            db.session.add(door)
    for f in ("street", "city", "state", "zip"):
        v = (request.form.get(f) or "").strip()
        if v and not getattr(door, f):
            setattr(door, f, v[:160])
    owner = (request.form.get("owner_name") or "").strip()
    if owner:
        door.owner_name = owner[:120]
    notes = (request.form.get("notes") or "").strip()
    if notes:
        door.notes = notes
    door.status = status
    door.knock_count = (door.knock_count or 0) + 1
    door.last_knocked_at = datetime.utcnow()
    door.last_user_id = current_user.id
    cb = request.form.get("come_back_at")
    if status == "come_back" and cb:
        try:
            door.come_back_at = datetime.strptime(cb, "%Y-%m-%dT%H:%M")
        except ValueError:
            pass
    db.session.flush()
    db.session.add(Knock(door_id=door.id, user_id=current_user.id, status=status, notes=notes or None,
                         rep_lat=_float("rep_lat"), rep_lng=_float("rep_lng")))
    db.session.commit()
    return jsonify(ok=True, door=_door_json(door))


@bp.route("/doors/<int:did>/lead", methods=["POST"])
@login_required
def make_lead(did):
    """Turn a door into a customer + job (+ inspection appointment)."""
    door = db.session.get(Door, did) or abort(404)
    f = lambda k: (request.form.get(k) or "").strip() or None  # noqa: E731
    first, last = f("first_name"), f("last_name")
    if not (first or last):
        return jsonify(ok=False, error="Enter the homeowner's name."), 400
    company = db.session.get(Company, request.form.get("company_id", type=int) or 0) or Company.query.first()
    board = request.form.get("board") if request.form.get("board") in ("insurance", "retail", "inspection") else "insurance"
    cust = Customer(first_name=first, last_name=last, phone=f("phone"), email=(f("email") or "").lower() or None,
                    street=door.street, city=door.city, state=door.state or "TX", zip=door.zip, source="Door knock",
                    notes=f("notes"))
    db.session.add(cust)
    db.session.flush()
    sales_id = request.form.get("salesperson_id", type=int) or None
    job = Job(customer_id=cust.id, company_id=company.id, title=f("title") or ("Storm damage inspection"
                                                                              if board == "insurance" else "Roof inspection"),
              job_street=door.street, job_city=door.city, job_state=door.state or "TX", job_zip=door.zip,
              lead_source="Door knock", canvasser_id=current_user.id, salesperson_id=sales_id,
              lat=door.lat, lng=door.lng, board=board, is_insurance=board == "insurance",
              description=f("notes"))
    job.stage_id = first_stage(board).id
    job.log("note", "Job created", current_user)
    job.log("note", f"Lead from door knocking by {current_user.name}", current_user)
    db.session.add(job)
    db.session.flush()
    when = f("appointment")
    appt = None
    if when:
        try:
            start = datetime.strptime(when, "%Y-%m-%dT%H:%M")
            appt = Appointment(job_id=job.id, kind="inspection", start=start, end=start + timedelta(hours=1),
                               assigned_to_id=sales_id or current_user.id,
                               location=", ".join(p for p in [door.street, door.city] if p),
                               notes=f"Set by {current_user.name} while canvassing")
            db.session.add(appt)
            job.log("appointment", f"Inspection set for {start.strftime('%a %b')} {start.day}", current_user)
        except ValueError:
            pass
    door.job_id = job.id
    door.owner_name = " ".join(p for p in [first, last] if p)
    door.status = "appointment" if appt else "lead"
    door.last_knocked_at = datetime.utcnow()
    door.last_user_id = current_user.id
    db.session.add(Knock(door_id=door.id, user_id=current_user.id, status=door.status, notes="Lead created"))
    db.session.commit()
    if appt:
        from .calendars import sync_appt
        sync_appt(appt)
    return jsonify(ok=True, door=_door_json(door),
                   job_url=None if current_user.is_canvasser else url_for("jobs.show", jid=job.id))


@bp.route("/doors/<int:did>")
@login_required
def door_history(did):
    door = db.session.get(Door, did) or abort(404)
    return jsonify(door=_door_json(door), knocks=[
        {"status": DOOR_STATUS_LABELS.get(k.status, k.status), "by": k.user.name if k.user else "",
         "when": k.created_at.isoformat() + "Z", "notes": k.notes} for k in door.knocks[:20]])


# ================================================================ canvasser's own list
@bp.route("/mine")
@login_required
def mine():
    start = _local_today_start_utc()
    jobs = Job.query.filter(Job.canvasser_id == current_user.id).order_by(Job.created_at.desc()).limit(100).all()
    knocks_today = Knock.query.filter(Knock.user_id == current_user.id, Knock.created_at >= start).all()
    week = Knock.query.filter(Knock.user_id == current_user.id,
                              Knock.created_at >= start - timedelta(days=6)).count()
    by_status = {}
    for k in knocks_today:
        by_status[k.status] = by_status.get(k.status, 0) + 1
    return render_template("canvass/mine.html", jobs=jobs, knocks_today=len(knocks_today), week=week,
                           by_status=by_status, labels=DOOR_STATUS_LABELS, colors=DOOR_STATUS_COLORS)


# ================================================================ manager: territories, live reps, leaderboard
@bp.route("/manage")
@login_required
@admin_required
def manage():
    period = request.args.get("period", "today")
    start = _local_today_start_utc()
    if period == "week":
        start -= timedelta(days=6)
    elif period == "month":
        start -= timedelta(days=29)
    users = User.query.filter_by(active=True).order_by(User.name).all()
    board = []
    for u in users:
        knocks = Knock.query.filter(Knock.user_id == u.id, Knock.created_at >= start).count()
        leads = Job.query.filter(Job.canvasser_id == u.id, Job.created_at >= start).all()
        appts = sum(1 for j in leads for a in j.appointments if a.kind == "inspection")
        sold = sum(1 for j in leads if j.contract_cents > 0)
        if knocks or leads or u.is_canvasser:
            board.append({"user": u, "knocks": knocks, "leads": len(leads), "appts": appts, "sold": sold,
                          "rate": (len(leads) / knocks * 100) if knocks else None})
    board.sort(key=lambda r: (-r["leads"], -r["knocks"]))
    return render_template("canvass/manage.html", board=board, period=period, users=users,
                           territories=Territory.query.order_by(Territory.name).all(), statuses=DOOR_STATUSES,
                           territories_json=[_territory_json(t) for t in Territory.query.filter_by(active=True)])


@bp.route("/territories", methods=["POST"])
@login_required
@admin_required
def territory_save():
    tid = request.form.get("id", type=int)
    t = db.session.get(Territory, tid) if tid else Territory()
    if tid and not t:
        abort(404)
    if request.form.get("action") == "delete" and tid:
        Door.query.filter_by(territory_id=t.id).update({"territory_id": None})
        db.session.delete(t)
        db.session.commit()
        return redirect(url_for("canvass.manage"))
    t.name = (request.form.get("name") or "").strip() or t.name or "Territory"
    t.color = request.form.get("color") or t.color or "#1CA3DE"
    pts = request.form.get("polygon")
    if pts:
        try:
            parsed = json.loads(pts)
            if isinstance(parsed, list) and len(parsed) >= 3:
                t.polygon = json.dumps([[float(a), float(b)] for a, b in parsed])
        except (ValueError, TypeError):
            pass
    if "users" in request.form or request.form.get("users_sent"):
        t.user_ids = ",".join(str(int(x)) for x in request.form.getlist("users") if x.isdigit())
    if not tid:
        db.session.add(t)
    db.session.flush()
    # tag doors inside the area
    if t.polygon:
        for d in Door.query.all():
            if t.contains(d.lat, d.lng):
                d.territory_id = t.id
    db.session.commit()
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, territory=_territory_json(t))
    return redirect(url_for("canvass.manage"))
