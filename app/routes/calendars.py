"""Connecting people's Outlook / Google calendars, the read-only calendar feed, and Settings › Calendar."""
import os
import secrets

from flask import Blueprint, Response, abort, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required

from .. import calsync, db
from ..models import AppSetting, Appointment, User
from . import admin_required, form_str

bp = Blueprint("calendars", __name__)


def public_base():
    base = os.environ.get("PUBLIC_URL")
    return base.rstrip("/") if base else request.host_url.rstrip("/")


def job_url_for(a):
    return f"{public_base()}{url_for('jobs.show', jid=a.job_id)}" if a.job_id else None


def sync_appt(a):
    """Called by the calendar/canvass routes after saving an appointment."""
    calsync.sync(a, job_url_for(a))
    db.session.commit()
    if a.cal_error and a.assigned_to_id == current_user.id:
        flash(f"Saved in the CRM, but your outside calendar wasn't updated: {a.cal_error}", "error")


def google_redirect_uri():
    return f"{public_base()}{url_for('calendars.google_callback')}"


# ---------------------------------------------------------------- my calendar connections
@bp.route("/account/calendar")
@login_required
def mine():
    feed = None
    if current_user.cal_feed_token:
        feed = f"{public_base()}{url_for('calendars.feed', token=current_user.cal_feed_token)}"
    gid, _ = calsync.google_creds()
    return render_template("auth/calendar.html", feed=feed, ms_ready=bool(calsync.ms_client_id()), google_ready=bool(gid),
                           pending=calsync.ms_pending(current_user.id), online=bool(os.environ.get("PUBLIC_URL")),
                           problems=Appointment.query.filter(Appointment.assigned_to_id == current_user.id,
                                                             Appointment.cal_error.isnot(None)).count())


@bp.route("/account/calendar/outlook", methods=["POST"])
@login_required
def outlook_start():
    try:
        calsync.ms_start(current_user)
    except calsync.CalError as e:
        flash(str(e), "error")
    except ImportError:
        flash("The Microsoft sign-in component isn't installed. Restart the CRM so it can update.", "error")
    return redirect(url_for("calendars.mine"))


@bp.route("/account/calendar/outlook/status")
@login_required
def outlook_status():
    try:
        state = calsync.ms_check(current_user)
    except calsync.CalError as e:
        return jsonify(state="error", error=str(e))
    if state == "just_connected":
        state = "connected"
        db.session.commit()
        n = calsync.push_all_for(current_user, job_url_for)
        db.session.commit()
        flash(f"Outlook connected. {n} upcoming appointment{'s' if n != 1 else ''} copied over.", "ok")
    return jsonify(state=state)


@bp.route("/account/calendar/outlook/cancel", methods=["POST"])
@login_required
def outlook_cancel():
    calsync.ms_cancel(current_user.id)
    return redirect(url_for("calendars.mine"))


@bp.route("/account/calendar/google")
@login_required
def google_start():
    state = secrets.token_urlsafe(24)
    session["g_state"] = state
    try:
        return redirect(calsync.google_auth_url(google_redirect_uri(), state))
    except calsync.CalError as e:
        flash(str(e), "error")
        return redirect(url_for("calendars.mine"))


@bp.route("/account/calendar/google/callback")
@login_required
def google_callback():
    if request.args.get("error"):
        flash("Google sign-in was cancelled." if request.args["error"] == "access_denied"
              else f"Google sign-in failed: {request.args['error']}", "error")
        return redirect(url_for("calendars.mine"))
    if not request.args.get("state") or request.args.get("state") != session.pop("g_state", None):
        flash("That Google sign-in link was stale. Try connecting again.", "error")
        return redirect(url_for("calendars.mine"))
    try:
        calsync.google_finish(current_user, request.args.get("code", ""), google_redirect_uri())
        db.session.commit()
        n = calsync.push_all_for(current_user, job_url_for)
        db.session.commit()
        flash(f"Google Calendar connected. {n} upcoming appointment{'s' if n != 1 else ''} copied over.", "ok")
    except calsync.CalError as e:
        flash(str(e), "error")
    except Exception as e:  # noqa: BLE001 - network problems
        flash(f"Couldn't finish connecting Google: {e}", "error")
    return redirect(url_for("calendars.mine"))


@bp.route("/account/calendar/disconnect", methods=["POST"])
@login_required
def disconnect():
    which = request.form.get("which")
    appts = Appointment.query.filter(Appointment.cal_user_id == current_user.id).all()
    if which == "outlook":
        for a in appts:
            if a.ms_event_id and request.form.get("remove_events"):
                calsync._try([], lambda a=a: calsync._ms_delete(current_user, a.ms_event_id))
            a.ms_event_id = None
        current_user.cal_ms_account = current_user.cal_ms_cache = None
    elif which == "google":
        for a in appts:
            if a.g_event_id and request.form.get("remove_events"):
                calsync._try([], lambda a=a: calsync._g_delete(current_user, a.g_event_id))
            a.g_event_id = None
        current_user.cal_google_account = current_user.cal_google_token = None
    for a in appts:
        if not (a.ms_event_id or a.g_event_id):
            a.cal_user_id = None
            a.cal_error = None
    db.session.commit()
    flash("Disconnected.", "ok")
    return redirect(url_for("calendars.mine"))


@bp.route("/account/calendar/resync", methods=["POST"])
@login_required
def resync():
    n = calsync.push_all_for(current_user, job_url_for)
    db.session.commit()
    bad = Appointment.query.filter(Appointment.assigned_to_id == current_user.id, Appointment.cal_error.isnot(None)).first()
    flash(f"Copied {n} upcoming appointment{'s' if n != 1 else ''}." + (f" Problem: {bad.cal_error}" if bad else ""),
          "error" if bad else "ok")
    return redirect(url_for("calendars.mine"))


@bp.route("/account/calendar/feed", methods=["POST"])
@login_required
def feed_new():
    current_user.cal_feed_token = None if request.form.get("off") else secrets.token_urlsafe(24)
    db.session.commit()
    return redirect(url_for("calendars.mine"))


@bp.route("/cal/<token>.ics")
def feed(token):
    """Read-only calendar feed (public link, secret token)."""
    if not token or len(token) < 20:
        abort(404)
    user = User.query.filter_by(cal_feed_token=token, active=True).first() or abort(404)
    from datetime import datetime, timedelta

    q = Appointment.query.filter(Appointment.start >= datetime.now() - timedelta(days=60))
    if not (user.is_admin and request.args.get("all")):
        q = q.filter(Appointment.assigned_to_id == user.id)
    body = calsync.ics_feed(q.order_by(Appointment.start).all(),
                            "Roofs by Nicholas CRM" + ("" if request.args.get("all") else f" – {user.name}"), job_url_for)
    return Response(body, mimetype="text/calendar", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- Settings › Calendar (admin)
@bp.route("/settings/calendar", methods=["GET", "POST"])
@login_required
@admin_required
def settings():
    if request.method == "POST":
        AppSetting.put("google_client_id", form_str("google_client_id"))
        secret = request.form.get("google_client_secret") or ""
        if secret.strip() and set(secret.strip()) != {"•"}:
            AppSetting.put("google_client_secret", secret.strip())
        if request.form.get("clear_google"):
            AppSetting.put("google_client_secret", None)
            AppSetting.put("google_client_id", None)
        AppSetting.put("timezone", form_str("timezone"))
        db.session.commit()
        flash("Calendar settings saved.", "ok")
        return redirect(url_for("calendars.settings"))
    users = User.query.filter_by(active=True).order_by(User.name).all()
    return render_template("settings/calendar.html", redirect_uri=google_redirect_uri(),
                           google_id=AppSetting.get("google_client_id") or "",
                           has_secret=bool(AppSetting.get("google_client_secret")),
                           env_google=bool(os.environ.get("GOOGLE_CLIENT_ID")), ms_ready=bool(calsync.ms_client_id()),
                           tz=AppSetting.get("timezone") or "", tz_now=calsync.tz_name(), users=users,
                           online=bool(os.environ.get("PUBLIC_URL")))
