"""Lead intake from Meta Lead Ads, Google Ads lead forms and the website (or Zapier), plus Settings › Lead sources."""
import hashlib
import hmac
import json
import os
import secrets

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import login_required

from .. import db
from ..leads import SOURCES, create_lead, setting
from ..models import AppSetting, Company, LeadIntake, User
from . import admin_required, form_str

bp = Blueprint("leads", __name__)
META_GRAPH = "https://graph.facebook.com/v21.0"


def _token():
    tok = setting("token")
    if not tok:
        tok = secrets.token_urlsafe(18)
        AppSetting.put("leads_token", tok)
        db.session.commit()
    return tok


def _check_token(token):
    tok = setting("token")
    if not tok or not hmac.compare_digest(token, tok):
        abort(404)


def _base():
    base = os.environ.get("PUBLIC_URL")
    return base.rstrip("/") if base else request.host_url.rstrip("/")


# ================================================================ public hooks (no login, no CSRF; secret in URL)
@bp.route("/hooks/google/<token>", methods=["POST"])
def hook_google(token):
    _check_token(token)
    body = request.get_json(silent=True) or {}
    key = setting("google_key")
    if not key or not hmac.compare_digest(str(body.get("google_key", "")), key):
        abort(403)
    fields = {}
    for col in body.get("user_column_data") or []:
        name = col.get("column_id") or col.get("column_name") or "field"
        if name.upper() == "QUESTION" or not col.get("column_id"):
            name = col.get("column_name") or name
        fields[name] = col.get("string_value", "")
    create_lead("google", fields, external_id=body.get("lead_id"), is_test=bool(body.get("is_test")), raw=body)
    return jsonify({})


@bp.route("/hooks/meta/<token>", methods=["GET", "POST"])
def hook_meta(token):
    _check_token(token)
    if request.method == "GET":  # Meta's one-time verification
        if request.args.get("hub.mode") == "subscribe" and setting("meta_verify") and \
                hmac.compare_digest(request.args.get("hub.verify_token", ""), setting("meta_verify")):
            return request.args.get("hub.challenge", ""), 200, {"Content-Type": "text/plain"}
        abort(403)
    secret = setting("meta_app_secret")
    if not secret:
        abort(403)
    sig = request.headers.get("X-Hub-Signature-256", "")
    expected = "sha256=" + hmac.new(secret.encode(), request.get_data(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        abort(403)
    body = request.get_json(silent=True) or {}
    for entry in body.get("entry") or []:
        for ch in entry.get("changes") or []:
            if ch.get("field") == "leadgen":
                v = ch.get("value") or {}
                if v.get("leadgen_id"):
                    fetch_meta_lead(str(v["leadgen_id"]), v)
    return "ok"


def fetch_meta_lead(leadgen_id, meta=None):
    """Pull the answers for one Meta lead and create the job. Records an error instead of raising."""
    import requests

    dup = LeadIntake.query.filter_by(source="meta", external_id=leadgen_id).first()
    if dup and dup.job_id:
        return dup
    page_token = setting("meta_page_token")
    err = None
    data = None
    if not page_token:
        err = "Add the Meta page access token in Settings › Lead sources, then click Retry."
    else:
        try:
            r = requests.get(f"{META_GRAPH}/{leadgen_id}", params={"access_token": page_token,
                             "fields": "field_data,created_time,ad_name,form_id,campaign_name"}, timeout=15)
            data = r.json()
            if r.status_code != 200:
                err = "Meta: " + (data.get("error", {}).get("message") or r.text)[:250]
        except Exception as e:  # noqa: BLE001
            err = f"Couldn't reach Meta: {e}"[:250]
    if err:
        row = dup or LeadIntake(source="meta", external_id=leadgen_id, payload=json.dumps(meta or {}))
        row.error = err
        db.session.add(row)
        db.session.commit()
        return row
    if dup:  # earlier failure; replace it
        db.session.delete(dup)
        db.session.flush()
    fields = {f.get("name"): f.get("values") or [] for f in data.get("field_data") or []}
    if data.get("ad_name") or data.get("campaign_name"):
        fields["ad"] = " / ".join(x for x in [data.get("campaign_name"), data.get("ad_name")] if x)
    return create_lead("meta", fields, external_id=leadgen_id, raw=data)


@bp.route("/hooks/web/<token>", methods=["POST"])
def hook_web(token):
    _check_token(token)
    fields = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    fields = fields or {}
    if fields.pop("website", None) or fields.pop("hp", None):  # honeypot for spam bots
        intake = None
    else:
        intake = create_lead("web", fields, external_id=fields.pop("lead_id", None), raw=fields)
    thanks = setting("web_thanks")
    if not request.is_json and thanks:
        return redirect(thanks)
    if not request.is_json:
        return "<p style='font-family:sans-serif'>Thanks! We'll be in touch shortly.</p>"
    return jsonify(ok=bool(intake and not intake.error), error=intake.error if intake else None)


# ================================================================ Settings › Lead sources
@bp.route("/settings/leads", methods=["GET", "POST"])
@login_required
@admin_required
def settings():
    if request.method == "POST":
        action = request.form.get("action", "save")
        if action == "test":
            src = request.form.get("source")
            if src in SOURCES:
                create_lead(src, {"full_name": "Test Lead", "phone": "432-555-0199", "email": "test.lead@example.com",
                                  "street": "100 Test St", "city": "Midland", "zip": "79701",
                                  "message": "This is a test lead. Delete the job when you're done."}, is_test=True)
                flash(f"Test {SOURCES[src]} lead added. Look for “Test Lead” on the board.", "ok")
        elif action == "retry":
            row = db.session.get(LeadIntake, request.form.get("id", type=int) or 0)
            if row and row.source == "meta" and row.external_id:
                row = fetch_meta_lead(row.external_id)
                flash(row.error or "Got it.", "error" if row.error else "ok")
        elif action == "new_token":
            AppSetting.put("leads_token", secrets.token_urlsafe(18))
            db.session.commit()
            flash("New links made. Update them in Meta, Google Ads and your website; the old links stop working.", "ok")
        else:
            for src in SOURCES:
                AppSetting.put(f"leads_{src}_company", request.form.get(f"{src}_company"))
                AppSetting.put(f"leads_{src}_board", request.form.get(f"{src}_board"))
                AppSetting.put(f"leads_{src}_rep", request.form.get(f"{src}_rep"))
            AppSetting.put("leads_google_key", form_str("google_key"))
            AppSetting.put("leads_meta_verify", form_str("meta_verify"))
            for k in ("meta_app_secret", "meta_page_token"):
                v = (request.form.get(k) or "").strip()
                if v and set(v) != {"•"}:
                    AppSetting.put(f"leads_{k}", v)
                if request.form.get(f"clear_{k}"):
                    AppSetting.put(f"leads_{k}", None)
            AppSetting.put("leads_web_thanks", form_str("web_thanks"))
            flash("Lead sources saved.", "ok")
        db.session.commit()
        return redirect(url_for("leads.settings"))
    tok = _token()
    if not setting("google_key"):
        AppSetting.put("leads_google_key", secrets.token_urlsafe(12))
    if not setting("meta_verify"):
        AppSetting.put("leads_meta_verify", secrets.token_urlsafe(12))
    db.session.commit()
    base = _base()
    urls = {"google": f"{base}{url_for('leads.hook_google', token=tok)}",
            "meta": f"{base}{url_for('leads.hook_meta', token=tok)}",
            "web": f"{base}{url_for('leads.hook_web', token=tok)}"}
    cfg = {src: {"company": setting(f"{src}_company", ""), "board": setting(f"{src}_board", "retail"),
                 "rep": setting(f"{src}_rep", "")} for src in SOURCES}
    return render_template("settings/leads.html", urls=urls, cfg=cfg, sources=SOURCES,
                           companies=Company.query.order_by(Company.id).all(),
                           users=User.query.filter_by(active=True).order_by(User.name).all(),
                           google_key=setting("google_key"), meta_verify=setting("meta_verify"),
                           has_meta_secret=bool(setting("meta_app_secret")), has_meta_token=bool(setting("meta_page_token")),
                           web_thanks=setting("web_thanks") or "", online=bool(os.environ.get("PUBLIC_URL")),
                           recent=LeadIntake.query.order_by(LeadIntake.created_at.desc()).limit(30).all())
