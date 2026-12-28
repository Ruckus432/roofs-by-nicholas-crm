"""Helpers shared by estimates and invoices."""
from datetime import datetime

from flask import url_for, Response, flash, redirect, render_template, request
from flask_login import current_user

from .. import db, mailer
from ..dates import long_date
from ..models import EmailLog
from ..pdf import PdfError, pdf_filename, render_pdf
from . import parse_float, parse_money


def read_items(item_cls):
    """Build line items from parallel form arrays; blank rows are skipped."""
    sections = request.form.getlist("item_section")
    descs = request.form.getlist("item_desc")
    qtys = request.form.getlist("item_qty")
    units = request.form.getlist("item_unit")
    prices = request.form.getlist("item_price")
    items = []
    for i, desc in enumerate(descs):
        desc = (desc or "").strip()
        if not desc:
            continue
        items.append(item_cls(
            section=(sections[i].strip() if i < len(sections) else "") or None,
            description=desc,
            quantity=parse_float(qtys[i] if i < len(qtys) else 1, 1.0),
            unit=(units[i].strip() if i < len(units) else "") or None,
            unit_price_cents=parse_money(prices[i] if i < len(prices) else 0) or 0,
            position=len(items),
        ))
    return items


def read_pricing(doc, item_cls):
    """Pricing from the edit form: lump sum (job total) or line items. Switching keeps the amount."""
    from . import parse_money

    mode = request.form.get("pricing")
    if mode not in ("lump", "itemized"):
        mode = doc.pricing or "lump"
    if mode == "lump":
        if doc.pricing == "itemized" and doc.items and "lump_sum" not in request.form:
            doc.lump_sum_cents = sum(i.total_cents for i in doc.items)  # switching over: carry the total
        elif "lump_sum" in request.form:
            doc.lump_sum_cents = max(0, parse_money(request.form.get("lump_sum")) or 0)
        doc.pricing = "lump"
        if "item_desc" in request.form:
            replace_items(doc, item_cls)  # kept on file only if posted; not used for the total
    else:
        doc.pricing = "itemized"
        replace_items(doc, item_cls)


SCOPE_EXT = (".pdf", ".doc", ".docx")


def save_scope_file(est):
    """Attach / replace / remove the estimate's scope document (stored with the job's Documents)."""
    from flask_login import current_user

    from ..files import UploadError, save_upload
    from ..models import JobFile

    if request.form.get("remove_scope_file"):
        est.scope_file_id = None
    pick = request.form.get("scope_file_pick", type=int)
    if pick:
        f = db.session.get(JobFile, pick)
        if f and f.job_id == est.job_id and (f.original_name or "").lower().endswith(SCOPE_EXT):
            est.scope_file_id = f.id
    storage = request.files.get("scope_file")
    if storage and storage.filename:
        if not storage.filename.lower().endswith(SCOPE_EXT):
            raise UploadError("The scope document has to be a PDF or Word file.")
        info = save_upload(storage, est.job_id, "doc")
        f = JobFile(kind="doc", category="Scope of work", uploaded_by_id=current_user.id, **info)
        est.job.files.append(f)
        db.session.flush()
        est.scope_file_id = f.id
        est.job.log("file", f"Attached scope document {f.original_name} to {est.label}", current_user)


def replace_items(doc, item_cls):
    doc.items.clear()
    db.session.flush()
    for it in read_items(item_cls):
        doc.items.append(it)


def pdf_response(doc, kind, download=False):
    try:
        data = render_pdf(doc, kind)
    except PdfError as e:
        flash(str(e), "error")
        return redirect(request.referrer or "/")
    disp = "attachment" if download else "inline"
    return Response(data, mimetype="application/pdf",
                    headers={"Content-Disposition": f'{disp}; filename="{pdf_filename(doc, kind)}"'})


def _sign_line(est):
    """Once the CRM is online (PUBLIC_URL set), estimate emails include a link to sign."""
    import os

    if not os.environ.get("PUBLIC_URL") or est.is_signed:
        return ""
    from .sign import ensure_token, signing_url
    ensure_token(est)
    return f"You can review and sign it online here:\n{signing_url(est)}\n\n"


def default_email(doc, kind):
    job, cust, co = doc.job, doc.job.customer, doc.job.company
    first = cust.first_name or cust.bill_to_name or "there"
    sig = "\n".join(p for p in [co.prepared_by, co.name, co.office_phone and f"Office {co.office_phone}",
                                co.cell_phone and f"Cell {co.cell_phone}", co.website] if p)
    if kind == "estimate":
        subject = f"Your estimate from {co.name} – {job.title}"
        body = (f"Hi {first},\n\nThank you for the opportunity to bid your {job.title.lower()}"
                f"{' at ' + job.street if job.street else ''}. Your estimate ({doc.number}) is attached, "
                f"for a total of ${doc.total_cents / 100:,.2f}.\n\n"
                + _sign_line(doc) +
                "Let me know if you have any questions or would like to move forward.\n\n" + sig)
    elif kind == "contract":
        subject = f"{doc.title} from {co.name}"
        link = ""
        import os
        if os.environ.get("PUBLIC_URL") and not doc.is_signed:
            from .contracts import ensure_contract_token, contract_signing_url
            ensure_contract_token(doc)
            link = f"You can review and sign it online here:\n{contract_signing_url(doc)}\n\n"
        body = (f"Hi {first},\n\nAttached is your {doc.title.lower()} for {job.street or job.title}.\n\n" + link
                + "Let me know if you have any questions.\n\n" + sig)
    elif kind == "order":
        v = doc.vendor
        hi = (v.contact_name.split()[0] if v and v.contact_name else None) or (v.name if v else "there")
        when = long_date(doc.needed_date) if doc.needed_date else None
        site = ", ".join(p for p in [job.street, job.city_line] if p)
        if doc.kind == "material":
            subject = f"Material order {doc.number} – {site or job.title}"
            body = (f"Hi {hi},\n\nPlease see the attached material order {doc.number} for delivery to {site}"
                    + (f" on {when}" if when else "") + ".\n\n"
                    "Please confirm the delivery date and let me know about any backorders or substitutions.\n\n"
                    + sig)
        else:
            subject = f"Work order {doc.number} – {site or job.title}"
            body = (f"Hi {hi},\n\nAttached is work order {doc.number} for {job.title.lower()} at {site}"
                    + (f", scheduled to start {when}" if when else "") + ".\n\n"
                    "Call me with any questions before you start.\n\n" + sig)
    else:
        due = f" and is due {long_date(doc.due_date)}" if doc.due_date else ""
        subject = f"Invoice {doc.number} from {co.name}"
        from .payments import pay_url

        link = pay_url(doc) if doc.balance_cents > 0 else None
        body = (f"Hi {first},\n\nThank you for choosing {co.name}. Invoice {doc.number} for "
                f"{job.title.lower()} is attached. The balance is ${doc.balance_cents / 100:,.2f}{due}.\n\n"
                + (f"Pay online by card or bank transfer:\n{link}\n\n" if link else "")
                + ((doc.payment_instructions or co.payment_instructions or "").strip() + "\n\n")
                + sig)
    return subject, body


def email_view(doc, kind, back_url, on_sent):
    """GET shows the compose form; POST sends. on_sent(doc) runs after a successful send."""
    co = doc.job.company
    cust = doc.job.customer
    subject, body = default_email(doc, kind)
    if kind == "order":
        default_to = doc.vendor.email if doc.vendor and doc.vendor.email else ""
    else:
        default_to = cust.email or ""
    form = {"to": default_to, "cc": "", "subject": subject, "body": body}
    error = None
    if request.method == "POST":
        form = {k: (request.form.get(k) or "").strip() for k in ("to", "cc", "subject", "body")}
        try:
            pdf = render_pdf(doc, kind)
            attachments = [(pdf_filename(doc, kind), pdf, "application/pdf")]
            extra = getattr(doc, "scope_file", None) if kind == "estimate" else None
            if extra and not (extra.original_name or "").lower().endswith(".pdf"):  # Word scope goes along as-is
                from ..files import read_bytes
                try:
                    attachments.append((extra.original_name, read_bytes(extra.stored_name),
                                        extra.mime or "application/octet-stream"))
                except OSError:
                    pass
            mailer.send(co, form["to"], form["subject"], form["body"], cc=form["cc"], attachments=attachments)
        except (mailer.MailError, PdfError) as e:
            error = str(e)
            db.session.add(EmailLog(job_id=doc.job_id, doc_type=kind, doc_id=doc.id, to=form["to"],
                                    subject=form["subject"], ok=False, error=error))
            db.session.commit()
        else:
            db.session.add(EmailLog(job_id=doc.job_id, doc_type=kind, doc_id=doc.id, to=form["to"],
                                    subject=form["subject"], ok=True))
            if doc.status == "draft":
                doc.status = "sent"
            doc.sent_at = datetime.utcnow()
            doc.job.log("email", f"Emailed {doc.label} to {form['to']}", current_user)
            on_sent(doc)
            db.session.commit()
            flash(f"{doc.label} emailed to {form['to']}.", "ok")
            return redirect(back_url)
    pdf_url = url_for({"estimate": "estimates.pdf", "invoice": "invoices.pdf", "order": "orders.pdf",
                       "contract": "contracts.pdf"}[kind],
                      **{{"estimate": "eid", "invoice": "iid", "order": "oid", "contract": "cid"}[kind]: doc.id},
                      download=1)
    return render_template("email.html", doc=doc, kind=kind, form=form, error=error, back_url=back_url,
                           configured=mailer.is_configured(co), pdf_url=pdf_url)
