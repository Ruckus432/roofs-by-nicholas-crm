"""Turn incoming ad leads (Meta Lead Ads, Google Ads lead forms, website/Zapier) into customers + jobs."""
import json
import re
from datetime import date

from . import db
from .models import AppSetting, Company, Customer, Job, LeadIntake, Task, User, first_stage

SOURCES = {"meta": "Facebook/Instagram ad", "google": "Google ad", "web": "Website"}

# field names people use on forms -> our field
ALIASES = {
    "first_name": ["first_name", "firstname", "first", "given_name", "fname"],
    "last_name": ["last_name", "lastname", "last", "family_name", "surname", "lname"],
    "full_name": ["full_name", "fullname", "name", "your_name", "contact_name"],
    "email": ["email", "email_address", "e-mail", "work_email"],
    "phone": ["phone", "phone_number", "phonenumber", "mobile", "cell", "telephone", "work_phone"],
    "street": ["street", "street_address", "address", "address1", "street_address_1", "property_address"],
    "city": ["city", "town"],
    "state": ["state", "region", "province"],
    "zip": ["zip", "zip_code", "postal_code", "zipcode", "postcode"],
    "notes": ["notes", "message", "comments", "details", "description", "how_can_we_help"],
    "service": ["service", "service_type", "project_type", "what_do_you_need", "interest"],
}


def _key(k):
    return re.sub(r"[^a-z0-9]+", "_", str(k).lower()).strip("_")


def normalize(fields):
    """fields: dict of name -> value (strings). Returns our dict + the leftovers as extra Q&A."""
    clean = {_key(k): (v if isinstance(v, str) else ", ".join(v) if isinstance(v, list) else str(v)).strip()
             for k, v in fields.items() if v not in (None, "")}
    out, used = {}, set()
    for ours, names in ALIASES.items():
        for n in names:
            if clean.get(n):
                out[ours] = clean[n]
                used.add(n)
                break
    if not (out.get("first_name") or out.get("last_name")) and out.get("full_name"):
        parts = out["full_name"].split()
        out["first_name"], out["last_name"] = parts[0], " ".join(parts[1:])
    extra = {k: v for k, v in clean.items() if k not in used}
    return out, extra


def setting(key, default=None):
    return AppSetting.get(f"leads_{key}", default)


def create_lead(source, fields, external_id=None, is_test=False, raw=None):
    """Returns the LeadIntake row. Duplicate external ids are ignored."""
    if external_id:
        dup = LeadIntake.query.filter_by(source=source, external_id=str(external_id)).first()
        if dup:
            return dup
    intake = LeadIntake(source=source, external_id=str(external_id) if external_id else None, is_test=is_test,
                        payload=json.dumps(raw if raw is not None else fields, default=str)[:20000])
    db.session.add(intake)
    data, extra = normalize(fields)
    if not (data.get("first_name") or data.get("last_name") or data.get("phone") or data.get("email")):
        intake.error = "No name, phone or email in the lead."
        db.session.commit()
        return intake

    company = db.session.get(Company, int(setting(f"{source}_company", 0) or 0)) or Company.query.order_by(Company.id).first()
    board = setting(f"{source}_board", "retail")
    board = board if board in ("insurance", "retail", "inspection") else "retail"
    rep = db.session.get(User, int(setting(f"{source}_rep", 0) or 0))
    rep = rep if rep and rep.active else None

    email = (data.get("email") or "").lower() or None
    phone_digits = re.sub(r"\D", "", data.get("phone") or "")[-10:]
    cust = None
    if email:
        cust = Customer.query.filter(db.func.lower(Customer.email) == email).first()
    if not cust and len(phone_digits) == 10:
        for c in Customer.query.filter(Customer.phone.isnot(None)).all():
            if re.sub(r"\D", "", c.phone)[-10:] == phone_digits:
                cust = c
                break
    if not cust:
        cust = Customer(first_name=data.get("first_name") or None, last_name=data.get("last_name") or None,
                        email=email, phone=data.get("phone"), street=data.get("street"), city=data.get("city"),
                        state=data.get("state") or "TX", zip=data.get("zip"), source=SOURCES[source])
        db.session.add(cust)
        db.session.flush()

    notes = []
    if data.get("service"):
        notes.append(f"Interested in: {data['service']}")
    if data.get("notes"):
        notes.append(data["notes"])
    for k, v in extra.items():
        if k not in ("created_time", "id", "form_id", "ad_id", "adgroup_id", "campaign_id", "gcl_id", "lead_id",
                     "api_version", "google_key", "is_test", "token", "_csrf"):
            notes.append(f"{k.replace('_', ' ').capitalize()}: {v}")
    title = (data.get("service") or ("Roof inspection" if company.trade != "Fencing" else "Fence estimate"))[:160]
    job = Job(customer_id=cust.id, company_id=company.id, title=title, board=board, is_insurance=board == "insurance",
              job_street=data.get("street") or cust.street, job_city=data.get("city") or cust.city,
              job_state=data.get("state") or cust.state or "TX", job_zip=data.get("zip") or cust.zip,
              lead_source=SOURCES[source], salesperson_id=rep.id if rep else None,
              description="\n".join(notes) or None)
    job.stage_id = first_stage(board).id
    job.log("note", f"New lead from {SOURCES[source]}" + (" (test)" if is_test else ""))
    db.session.add(job)
    db.session.flush()
    db.session.add(Task(job_id=job.id, title=f"Call new {SOURCES[source].lower()} lead: {cust.display_name}",
                        due_date=date.today(), assigned_to_id=rep.id if rep else None))
    intake.job_id = job.id
    db.session.commit()
    return intake
