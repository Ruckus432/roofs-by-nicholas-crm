"""Copy CRM appointments onto each person's own calendar: Outlook (Microsoft 365) and/or Google Calendar.

One-way: the CRM is the source. When an appointment is added, changed, reassigned or deleted in the CRM,
the copy on the assigned person's calendar follows. Edits made in Outlook/Google don't come back.

Each person connects their own calendar on their Account page:
  * Outlook: Microsoft "device code" sign-in, using the same Microsoft app the company email uses
    (it needs the Calendars.ReadWrite permission added).
  * Google: a normal Google sign-in. Needs a Google Cloud OAuth client (ID + secret) entered once in
    Settings › Calendar, with this CRM's callback address listed as an authorized redirect URI.
There's also a read-only calendar feed link (works with any calendar app once the CRM is online).
"""
import json
import os
import threading
import time
from datetime import datetime, timedelta

from . import db
from .models import AppSetting, Company

MS_AUTHORITY = "https://login.microsoftonline.com/organizations"
MS_SCOPES = ["Calendars.ReadWrite"]
GRAPH = "https://graph.microsoft.com/v1.0"
G_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
G_TOKEN = "https://oauth2.googleapis.com/token"
G_SCOPES = "openid email https://www.googleapis.com/auth/calendar.events"
G_EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
TIMEOUT = 10


class CalError(Exception):
    pass


def tz_name():
    return os.environ.get("TZ") or AppSetting.get("timezone") or "America/Chicago"


# ================================================================ Microsoft (Outlook)
_pending = {}
_lock = threading.Lock()


def ms_client_id():
    cid = AppSetting.get("ms_client_id")
    if cid:
        return cid.strip()
    co = Company.query.filter(Company.ms_client_id.isnot(None), Company.ms_client_id != "").first()
    return co.ms_client_id.strip() if co else None


def _ms_app(user, cache=None):
    import msal

    cid = ms_client_id()
    if not cid:
        raise CalError("Outlook isn't set up yet. An admin adds the Microsoft app's client ID in Settings › Email "
                       "(the same one used for sending email).")
    if cache is None:
        cache = msal.SerializableTokenCache()
        if user.cal_ms_cache:
            cache.deserialize(user.cal_ms_cache)
    return msal.PublicClientApplication(cid, authority=MS_AUTHORITY, token_cache=cache), cache


def ms_start(user):
    app, cache = _ms_app(user)
    flow = app.initiate_device_flow(scopes=MS_SCOPES)
    if "user_code" not in flow:
        raise CalError(_ms_explain(flow))
    entry = {"flow": flow, "result": None, "cache": cache}

    def wait():
        try:
            entry["result"] = app.acquire_token_by_device_flow(flow)
        except Exception as e:  # noqa: BLE001
            entry["result"] = {"error": "exception", "error_description": str(e)}

    with _lock:
        _pending[user.id] = entry
    threading.Thread(target=wait, daemon=True).start()
    return {"user_code": flow["user_code"], "verification_uri": flow.get("verification_uri")}


def ms_pending(user_id):
    e = _pending.get(user_id)
    return {"user_code": e["flow"]["user_code"], "verification_uri": e["flow"].get("verification_uri")} if e else None


def ms_check(user):
    e = _pending.get(user.id)
    if not e:
        return "connected" if user.cal_ms_account else "none"
    if e["result"] is None:
        return "waiting"
    with _lock:
        _pending.pop(user.id, None)
    if "access_token" not in e["result"]:
        raise CalError(_ms_explain(e["result"]))
    claims = e["result"].get("id_token_claims") or {}
    user.cal_ms_account = claims.get("preferred_username") or "Outlook calendar"
    user.cal_ms_cache = e["cache"].serialize()
    return "just_connected"


def ms_cancel(user_id):
    with _lock:
        _pending.pop(user_id, None)


def _ms_token(user):
    app, cache = _ms_app(user)
    accts = app.get_accounts(username=user.cal_ms_account) or app.get_accounts()
    res = app.acquire_token_silent(MS_SCOPES, account=accts[0]) if accts else None
    if not res or "access_token" not in res:
        raise CalError("Outlook sign-in expired. Reconnect it on your Account page.")
    if cache.has_state_changed:
        user.cal_ms_cache = cache.serialize()
    return res["access_token"]


def _ms_explain(r):
    desc = (r or {}).get("error_description", "") or (r or {}).get("error", "")
    if "AADSTS65001" in desc or "consent" in desc.lower():
        return ("The Microsoft app needs the Calendars.ReadWrite permission. In the app registration add it under "
                "API permissions (Microsoft Graph, delegated), grant consent, then try again.")
    if "AADSTS7000218" in desc:
        return "In the app registration, turn on “Allow public client flows”, then try again."
    if "expired" in desc.lower():
        return "The sign-in code expired. Click Connect Outlook again."
    return "Microsoft sign-in failed: " + (desc.splitlines()[0] if desc else "unknown error")


def _ms_event(a, job_url):
    tz = tz_name()
    if a.all_day:
        start = a.start.replace(hour=0, minute=0)
        end = (a.end or a.start).replace(hour=0, minute=0)
        end = end if end > start else start + timedelta(days=1)
        body = {"isAllDay": True, "start": {"dateTime": start.isoformat(), "timeZone": tz},
                "end": {"dateTime": end.isoformat(), "timeZone": tz}}
    else:
        body = {"isAllDay": False, "start": {"dateTime": a.start.isoformat(), "timeZone": tz},
                "end": {"dateTime": (a.end or a.start + timedelta(hours=1)).isoformat(), "timeZone": tz}}
    body.update({"subject": event_title(a), "location": {"displayName": a.location or ""},
                 "body": {"contentType": "Text", "content": event_notes(a, job_url)}})
    return body


def _ms_push(user, a, job_url):
    import requests

    h = {"Authorization": f"Bearer {_ms_token(user)}"}
    body = _ms_event(a, job_url)
    if a.ms_event_id:
        r = requests.patch(f"{GRAPH}/me/events/{a.ms_event_id}", json=body, headers=h, timeout=TIMEOUT)
        if r.status_code == 404:
            a.ms_event_id = None
        else:
            _ok(r, "Outlook")
            return
    r = requests.post(f"{GRAPH}/me/events", json=body, headers=h, timeout=TIMEOUT)
    _ok(r, "Outlook")
    a.ms_event_id = r.json()["id"]


def _ms_delete(user, event_id):
    import requests

    r = requests.delete(f"{GRAPH}/me/events/{event_id}", headers={"Authorization": f"Bearer {_ms_token(user)}"},
                        timeout=TIMEOUT)
    if r.status_code not in (204, 404, 410):
        _ok(r, "Outlook")


# ================================================================ Google
def google_creds():
    cid = os.environ.get("GOOGLE_CLIENT_ID") or AppSetting.get("google_client_id")
    secret = os.environ.get("GOOGLE_CLIENT_SECRET") or AppSetting.get("google_client_secret")
    return (cid.strip(), secret.strip()) if cid and secret else (None, None)


def google_auth_url(redirect_uri, state):
    from urllib.parse import urlencode

    cid, _ = google_creds()
    if not cid:
        raise CalError("Google Calendar isn't set up yet. An admin adds the Google client ID and secret in "
                       "Settings › Calendar.")
    return G_AUTH + "?" + urlencode({"client_id": cid, "redirect_uri": redirect_uri, "response_type": "code",
                                      "scope": G_SCOPES, "access_type": "offline", "prompt": "consent",
                                      "include_granted_scopes": "true", "state": state})


def google_finish(user, code, redirect_uri):
    import base64

    import requests

    cid, secret = google_creds()
    r = requests.post(G_TOKEN, data={"code": code, "client_id": cid, "client_secret": secret,
                                     "redirect_uri": redirect_uri, "grant_type": "authorization_code"}, timeout=TIMEOUT)
    if r.status_code != 200:
        raise CalError(f"Google sign-in failed: {_g_err(r)}")
    tok = r.json()
    if "refresh_token" not in tok:
        raise CalError("Google didn't give the CRM ongoing access. Try connecting again.")
    email = "Google Calendar"
    try:
        payload = tok["id_token"].split(".")[1]
        email = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("email") or email
    except (KeyError, IndexError, ValueError):
        pass
    user.cal_google_account = email
    user.cal_google_token = json.dumps({"refresh_token": tok["refresh_token"], "access_token": tok.get("access_token"),
                                        "expires_at": time.time() + int(tok.get("expires_in", 3000)) - 60})


def _g_token(user):
    import requests

    t = json.loads(user.cal_google_token or "{}")
    if t.get("access_token") and t.get("expires_at", 0) > time.time():
        return t["access_token"]
    cid, secret = google_creds()
    if not (cid and t.get("refresh_token")):
        raise CalError("Google Calendar isn't connected.")
    r = requests.post(G_TOKEN, data={"client_id": cid, "client_secret": secret, "refresh_token": t["refresh_token"],
                                     "grant_type": "refresh_token"}, timeout=TIMEOUT)
    if r.status_code != 200:
        raise CalError("Google sign-in expired. Reconnect it on your Account page.")
    j = r.json()
    t.update(access_token=j["access_token"], expires_at=time.time() + int(j.get("expires_in", 3000)) - 60)
    user.cal_google_token = json.dumps(t)
    return t["access_token"]


def _g_event(a, job_url):
    tz = tz_name()
    if a.all_day:
        end = (a.end or a.start).date()
        end = end if end > a.start.date() else a.start.date() + timedelta(days=1)
        when = {"start": {"date": a.start.date().isoformat()}, "end": {"date": end.isoformat()}}
    else:
        when = {"start": {"dateTime": a.start.isoformat(timespec="seconds"), "timeZone": tz},
                "end": {"dateTime": (a.end or a.start + timedelta(hours=1)).isoformat(timespec="seconds"), "timeZone": tz}}
    return {**when, "summary": event_title(a), "location": a.location or "", "description": event_notes(a, job_url)}


def _g_push(user, a, job_url):
    import requests

    h = {"Authorization": f"Bearer {_g_token(user)}"}
    body = _g_event(a, job_url)
    if a.g_event_id:
        r = requests.put(f"{G_EVENTS}/{a.g_event_id}", json=body, headers=h, timeout=TIMEOUT)
        if r.status_code in (404, 410):
            a.g_event_id = None
        else:
            _ok(r, "Google")
            return
    r = requests.post(G_EVENTS, json=body, headers=h, timeout=TIMEOUT)
    _ok(r, "Google")
    a.g_event_id = r.json()["id"]


def _g_delete(user, event_id):
    import requests

    r = requests.delete(f"{G_EVENTS}/{event_id}", headers={"Authorization": f"Bearer {_g_token(user)}"},
                        timeout=TIMEOUT)
    if r.status_code not in (200, 204, 404, 410):
        _ok(r, "Google")


def _g_err(r):
    try:
        j = r.json()
        e = j.get("error")
        return j.get("error_description") or (e.get("message") if isinstance(e, dict) else e) or r.text[:200]
    except ValueError:
        return r.text[:200]


# ================================================================ shared
def _ok(r, who):
    if r.status_code >= 300:
        detail = _g_err(r)
        raise CalError(f"{who} said no ({r.status_code}): {detail}"[:290])


def event_title(a):
    who = a.job.customer.display_name if a.job and a.job.customer else ""
    base = a.title or a.kind_label
    return f"{base} – {who}" if who and who not in base else base


def event_notes(a, job_url):
    lines = []
    if a.job:
        c = a.job.customer
        if c and c.phone:
            lines.append(f"Phone: {c.phone}")
        lines.append(f"Job: {a.job.number} · {a.job.title}")
        if job_url:
            lines.append(job_url)
    if a.crew:
        lines.append(f"Crew: {a.crew.name}")
    if a.notes:
        lines += ["", a.notes]
    lines += ["", "Added by Roofs by Nicholas CRM. Changes made here aren't copied back to the CRM."]
    return "\n".join(lines)


def is_connected(user):
    return bool(user and (user.cal_ms_account or user.cal_google_account))


def sync(a, job_url=None):
    """Bring the outside copies in line with appointment `a`. Never raises; problems go in a.cal_error.
    Caller commits."""
    from .models import User

    errors = []
    target = a.assigned_to if a.assigned_to and a.assigned_to.active else None
    old = db.session.get(User, a.cal_user_id) if a.cal_user_id else None
    if old and (not target or old.id != target.id):
        _remove(old, a, errors)
    if target and is_connected(target):
        a.cal_user_id = target.id
        if target.cal_ms_account:
            _try(errors, lambda: _ms_push(target, a, job_url))
        elif a.ms_event_id:
            a.ms_event_id = None
        if target.cal_google_account:
            _try(errors, lambda: _g_push(target, a, job_url))
        elif a.g_event_id:
            a.g_event_id = None
    a.cal_error = "; ".join(errors)[:300] or None
    return not errors


def remove(a):
    """Delete the outside copies (call before deleting the appointment). Never raises."""
    from .models import User

    old = db.session.get(User, a.cal_user_id) if a.cal_user_id else None
    if old:
        _remove(old, a, [])


def _remove(user, a, errors):
    if a.ms_event_id and user.cal_ms_account:
        _try(errors, lambda: _ms_delete(user, a.ms_event_id))
    if a.g_event_id and user.cal_google_account:
        _try(errors, lambda: _g_delete(user, a.g_event_id))
    a.ms_event_id = a.g_event_id = None
    a.cal_user_id = None


def _try(errors, fn):
    import requests

    try:
        fn()
    except CalError as e:
        errors.append(str(e))
    except requests.RequestException:
        errors.append("Couldn't reach the calendar service (no internet?). It will try again next time you save.")
    except Exception as e:  # noqa: BLE001 - never break saving an appointment over a calendar hiccup
        errors.append(f"Calendar copy failed: {e}"[:200])


def push_all_for(user, job_url_for=None):
    """After connecting: copy this person's upcoming appointments over."""
    from .models import Appointment

    since = datetime.now() - timedelta(days=1)
    n = 0
    for a in Appointment.query.filter(Appointment.assigned_to_id == user.id, Appointment.start >= since).all():
        if sync(a, job_url_for(a) if job_url_for else None):
            n += 1
    return n


# ================================================================ read-only feed (.ics)
def _ics_escape(s):
    return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def ics_feed(appts, name, job_url_for=None):
    from datetime import timezone

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    tz = tz_name()
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Roofs by Nicholas//CRM//EN", "CALSCALE:GREGORIAN",
           f"X-WR-CALNAME:{_ics_escape(name)}", f"X-WR-TIMEZONE:{tz}", "REFRESH-INTERVAL;VALUE=DURATION:PT1H"]
    for a in appts:
        out += ["BEGIN:VEVENT", f"UID:appt-{a.id}@roofsbynicholas-crm", f"DTSTAMP:{stamp}"]
        if a.all_day:
            end = (a.end or a.start).date()
            end = end if end > a.start.date() else a.start.date() + timedelta(days=1)
            out += [f"DTSTART;VALUE=DATE:{a.start:%Y%m%d}", f"DTEND;VALUE=DATE:{end:%Y%m%d}"]
        else:
            end = a.end or a.start + timedelta(hours=1)
            out += [f"DTSTART;TZID={tz}:{a.start:%Y%m%dT%H%M%S}", f"DTEND;TZID={tz}:{end:%Y%m%dT%H%M%S}"]
        out += [f"SUMMARY:{_ics_escape(event_title(a))}", f"LOCATION:{_ics_escape(a.location)}",
                f"DESCRIPTION:{_ics_escape(event_notes(a, job_url_for(a) if job_url_for else None))}", "END:VEVENT"]
    out.append("END:VCALENDAR")
    # fold long lines (RFC 5545: 75 octets)
    folded = []
    for line in out:
        while len(line.encode()) > 74:
            cut = 74
            while len(line[:cut].encode()) > 74:
                cut -= 1
            folded.append(line[:cut])
            line = " " + line[cut:]
        folded.append(line)
    return "\r\n".join(folded) + "\r\n"
