"""Customer e-signature on estimates.

In person: open "Sign now" on a phone/tablet and hand it to the customer.
Remote: copy the signing link and text/email it. The link only reaches the
customer once the CRM is online (deployed); on a home PC it works on your Wi-Fi.
"""
import base64
import binascii
import secrets
from datetime import datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db
from ..models import Estimate
from ..pdf import render_html

bp = Blueprint("sign", __name__)
MAX_SIG_BYTES = 400_000


def signing_url(est):
    """Full link to the signing page. PUBLIC_URL (e.g. https://crm.roofsbynicholas.com) is used once deployed."""
    import os

    base = os.environ.get("PUBLIC_URL")
    path = url_for("sign.page", token=est.sign_token)
    if base:
        return base.rstrip("/") + path
    return request.host_url.rstrip("/") + path


def ensure_token(est):
    if not est.sign_token:
        est.sign_token = secrets.token_urlsafe(24)
    return est.sign_token


@bp.route("/estimates/<int:eid>/sign")
@login_required
def start(eid):
    """Logged-in shortcut: open the signing page for in-person signing."""
    est = db.session.get(Estimate, eid) or abort(404)
    ensure_token(est)
    db.session.commit()
    return redirect(url_for("sign.page", token=est.sign_token, in_person=1))


@bp.route("/estimates/<int:eid>/sign-link", methods=["POST"])
@login_required
def make_link(eid):
    est = db.session.get(Estimate, eid) or abort(404)
    ensure_token(est)
    db.session.commit()
    return redirect(url_for("estimates.show", eid=est.id, link=1) + "#sign")


def _by_token(token):
    est = Estimate.query.filter_by(sign_token=token).first()
    if not est or not token:
        abort(404)
    return est


@bp.route("/sign/<token>", methods=["GET", "POST"])
def page(token):
    est = _by_token(token)
    in_person = request.values.get("in_person") == "1" and current_user.is_authenticated
    error = None
    if request.method == "POST" and not est.is_signed:
        name = (request.form.get("name") or "").strip()
        data = request.form.get("signature") or ""
        png = None
        if data.startswith("data:image/png;base64,"):
            try:
                png = base64.b64decode(data.split(",", 1)[1], validate=True)
            except (binascii.Error, ValueError):
                png = None
        if not name:
            error = "Type your full name."
        elif request.form.get("agree") != "1":
            error = "Check the box to accept the estimate."
        elif not png or len(png) < 200 or len(png) > MAX_SIG_BYTES or not png.startswith(b"\x89PNG"):
            error = "Please sign in the box."
        else:
            est.signature_png = png
            est.signed_name = name[:120]
            est.signed_at = datetime.utcnow()
            est.signed_ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "")[:64]
            est.signed_in_person = in_person
            est.status = "accepted"
            est.accepted_at = est.signed_at
            how = "in person" if in_person else "online"
            est.job.log("estimate", f"{est.label} signed {how} by {name}",
                        current_user if current_user.is_authenticated else None)
            est.job.advance_to("approved", current_user if current_user.is_authenticated else None,
                               f"{est.label} signed")
            db.session.commit()
            return redirect(url_for("sign.page", token=token, in_person=1 if in_person else None, done=1))
    return render_template("sign/page.html", est=est, co=est.job.company, preview=render_html(est, "estimate"),
                           in_person=in_person, error=error, done=request.args.get("done") == "1")


@bp.route("/sign/<token>/logo")
def logo(token):
    """Company wordmark for the public signing page (the settings image route needs a login)."""
    from flask import Response

    est = _by_token(token)
    co = est.job.company
    if not co.wordmark:
        abort(404)
    return Response(co.wordmark, mimetype=co.wordmark_mime or "image/png",
                    headers={"Cache-Control": "public, max-age=3600"})
