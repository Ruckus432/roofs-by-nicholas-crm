"""Calls, texts and emails with customers. Calls and texts use your own phone; each one is logged on the job."""
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db, mailer
from ..models import EmailLog, Job, text_templates_for
from . import form_str

bp = Blueprint("contact", __name__)

KINDS = {"call": "Call", "text": "Text", "email": "Email", "visit": "Visit"}
OUTCOMES = {
    "connected": "talked", "voicemail": "left voicemail", "no_answer": "no answer", "wrong_number": "wrong number",
    "sent": "sent", "received": "received", "busy": "busy",
}


@bp.route("/jobs/<int:jid>/contact", methods=["POST"])
@login_required
def log(jid):
    job = db.session.get(Job, jid) or abort(404)
    kind = request.form.get("kind")
    if kind not in KINDS:
        abort(400)
    outcome = OUTCOMES.get(request.form.get("outcome") or "", "")
    notes = form_str("notes")
    body = form_str("body")
    who = job.customer.first_name or job.customer.display_name
    if kind == "call":
        text = f"Called {who}" + (f" – {outcome}" if outcome else "")
    elif kind == "text":
        text = f"Texted {who}" + (f": “{body}”" if body else "")
    elif kind == "email":
        text = f"Emailed {who}" + (f" – {outcome}" if outcome else "")
    else:
        text = f"Visited {who}" + (f" – {outcome}" if outcome else "")
    if notes:
        text += f". {notes}"
    job.log(kind, text, current_user)
    db.session.commit()
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True)
    flash("Logged.", "ok")
    return redirect(request.form.get("back") or url_for("jobs.show", jid=job.id, tab="activity"))


@bp.route("/jobs/<int:jid>/texts")
@login_required
def templates(jid):
    job = db.session.get(Job, jid) or abort(404)
    return jsonify(templates=text_templates_for(job, current_user))


@bp.route("/jobs/<int:jid>/message", methods=["GET", "POST"])
@login_required
def email(jid):
    """Email the customer from the company mailbox (Microsoft 365 or SMTP), logged on the job."""
    job = db.session.get(Job, jid) or abort(404)
    co, cust = job.company, job.customer
    first = cust.first_name or cust.bill_to_name or "there"
    sig = "\n".join(p for p in [current_user.name, co.name, current_user.phone or co.cell_phone, co.website] if p)
    form = {"to": cust.email or "", "cc": "", "subject": f"{job.title} – {co.name}", "body": f"Hi {first},\n\n\n\n{sig}"}
    error = None
    if request.method == "POST":
        form = {k: (request.form.get(k) or "").strip() for k in ("to", "cc", "subject", "body")}
        try:
            mailer.send(co, form["to"], form["subject"], form["body"], cc=form["cc"])
        except mailer.MailError as e:
            error = str(e)
        else:
            db.session.add(EmailLog(job_id=job.id, doc_type="message", to=form["to"], subject=form["subject"]))
            job.log("email", f"Emailed {first}: “{form['subject']}”", current_user)
            db.session.commit()
            flash(f"Email sent to {form['to']}.", "ok")
            return redirect(url_for("jobs.show", jid=job.id, tab="activity"))
    return render_template("contact/email.html", job=job, form=form, error=error,
                           configured=mailer.is_configured(co))
