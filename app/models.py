from datetime import date, datetime, timedelta

from flask_login import UserMixin
from sqlalchemy import func
from werkzeug.security import check_password_hash, generate_password_hash

from . import db, login_manager


def utcnow():
    return datetime.utcnow()


# ---------------------------------------------------------------- companies
class Company(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    short_name = db.Column(db.String(40))
    trade = db.Column(db.String(40), default="Roofing")  # Roofing / Fencing / etc.
    tagline = db.Column(db.String(200))
    address = db.Column(db.String(200))
    office_phone = db.Column(db.String(40))
    cell_phone = db.Column(db.String(40))
    email = db.Column(db.String(120))
    website = db.Column(db.String(120))
    prepared_by = db.Column(db.String(120))
    mascot_caption = db.Column(db.String(120))

    color_primary = db.Column(db.String(9), default="#174666")
    color_accent = db.Column(db.String(9), default="#D41A0A")
    color_light = db.Column(db.String(9), default="#EAF0F5")
    color_gray = db.Column(db.String(9), default="#666666")

    wordmark = db.Column(db.LargeBinary)
    wordmark_mime = db.Column(db.String(40))
    mascot = db.Column(db.LargeBinary)
    mascot_mime = db.Column(db.String(40))

    payment_instructions = db.Column(db.Text)
    invoice_due_days = db.Column(db.Integer, default=15)
    default_tax_rate = db.Column(db.Float, default=0.0)

    default_included = db.Column(db.Text)
    default_clarifications = db.Column(db.Text)
    default_exclusions = db.Column(db.Text)
    default_terms = db.Column(db.Text)
    invoice_footer = db.Column(db.Text)
    text_templates = db.Column(db.Text)  # one per line; {first_name} {my_name} {company} {address} {my_phone}

    # Outgoing email (optional per company; falls back to SMTP_* env vars)
    smtp_host = db.Column(db.String(120))
    smtp_port = db.Column(db.Integer)
    smtp_user = db.Column(db.String(120))
    smtp_password = db.Column(db.String(200))
    smtp_use_ssl = db.Column(db.Boolean, default=False)
    email_from_name = db.Column(db.String(120))
    email_bcc_self = db.Column(db.Boolean, default=True)

    # "smtp" (Gmail etc.) or "m365" (Microsoft 365 via Microsoft Graph)
    email_provider = db.Column(db.String(10), default="smtp")
    ms_client_id = db.Column(db.String(64))
    ms_account = db.Column(db.String(200))
    ms_token_cache = db.Column(db.Text)
    # online payments (Stripe)
    # terms & conditions printed in every estimate & contract document ({company} = company name)
    contract_conditions = db.Column(db.Text)
    stripe_secret_key = db.Column(db.Text)
    stripe_webhook_secret = db.Column(db.Text)
    stripe_account = db.Column(db.String(160))  # display name of the connected Stripe account
    pay_by_card = db.Column(db.Boolean, default=True)
    pay_by_bank = db.Column(db.Boolean, default=True)

    jobs = db.relationship("Job", back_populates="company")
    users = db.relationship("User", secondary="user_company", back_populates="companies", order_by="User.name")

    @property
    def label(self):
        return self.short_name or self.name


DEFAULT_TEXT_TEMPLATES = """Hi {first_name}, this is {my_name} with {company}. I'm on my way to {address} now.
Hi {first_name}, this is {my_name} with {company}. Just a reminder about your roof inspection tomorrow. Reply YES to confirm.
Hi {first_name}, I just emailed your estimate from {company}. Let me know if you have any questions!
Hi {first_name}, this is {my_name} with {company}. Following up on your estimate. Any questions I can answer?
Hi {first_name}, your crew is scheduled to start soon. We'll text you the morning of. Thank you for choosing {company}!
Hi {first_name}, thank you for choosing {company}! If you were happy with your new roof, a quick Google review would mean a lot to us."""


def text_templates_for(job, user):
    co = job.company
    c = job.customer
    raw = (co.text_templates or DEFAULT_TEXT_TEMPLATES).splitlines()
    values = {"first_name": c.first_name or c.bill_to_name or "there", "my_name": (user.name.split()[0] if user else ""),
              "company": co.name, "address": job.street or "your home",
              "my_phone": (user.phone if user and user.phone else co.cell_phone or co.office_phone or "")}
    out = []
    for line in raw:
        line = line.strip()
        if not line:
            continue
        for k, v in values.items():
            line = line.replace("{" + k + "}", v)
        out.append(line)
    return out


# ---------------------------------------------------------------- users
# Which companies each person works for (Roofs by Nicholas, Tall City Exteriors or both)
user_company = db.Table(
    "user_company",
    db.Column("user_id", db.Integer, db.ForeignKey("user.id"), primary_key=True),
    db.Column("company_id", db.Integer, db.ForeignKey("company.id"), primary_key=True),
)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), default="staff")  # admin / staff
    phone = db.Column(db.String(40))
    color = db.Column(db.String(9), default="#174666")  # calendar color
    is_sales = db.Column(db.Boolean, default=False)
    commission_rate = db.Column(db.Float, default=0.0)  # percent
    commission_basis = db.Column(db.String(10), default="contract")  # contract / profit
    # calendar sync: appointments assigned to this user are copied to their Outlook / Google calendar
    cal_ms_account = db.Column(db.String(160))
    cal_ms_cache = db.Column(db.Text)
    cal_google_account = db.Column(db.String(160))
    cal_google_token = db.Column(db.Text)  # JSON: refresh_token, access_token, expires_at
    cal_feed_token = db.Column(db.String(64))
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    companies = db.relationship("Company", secondary=user_company, back_populates="users", order_by="Company.id")

    @property
    def initials(self):
        parts = (self.name or "?").split()
        return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return check_password_hash(self.password_hash, pw)

    @property
    def is_admin(self):
        return self.role == "admin"

    @property
    def is_canvasser(self):
        return self.role == "canvasser"

    @property
    def is_active(self):
        return bool(self.active)


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


# ---------------------------------------------------------------- stages
class Stage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), nullable=False)
    position = db.Column(db.Integer, default=0)
    color = db.Column(db.String(9), default="#174666")
    insurance_only = db.Column(db.Boolean, default=False)
    is_closed = db.Column(db.Boolean, default=False)  # Paid / Lost: hidden from active board by default
    # system hooks: lead, estimate_sent, approved, invoiced, paid, lost
    auto_key = db.Column(db.String(30), unique=True)
    # dashboard pipeline bucket: lead / prospect / approved / completed / invoiced / closed
    group = db.Column(db.String(12))
    # which boards use this stage, comma separated: insurance,retail,inspection
    boards = db.Column(db.String(60))

    @property
    def board_list(self):
        return [b for b in (self.boards or "").split(",") if b]

    def in_board(self, board):
        return not board or board in self.board_list


BOARDS = [
    ("insurance", "Insurance", "#8E5BB5"),
    ("retail", "Retail", "#174666"),
    ("inspection", "Inspection", "#3A7CA5"),
]
BOARD_LABELS = {k: l for k, l, _ in BOARDS}
BOARD_KEYS = [k for k, _, _ in BOARDS]

# Inspection-only jobs (home-sale / annual / storm checkups) have their own steps.
INSPECTION_STAGES = [
    ("Inspection Requested", "#6B7C93", "lead"),
    ("Inspection Scheduled", "#3A7CA5", "prospect"),
    ("Inspected", "#2E8B57", "approved"),
    ("Report Sent", "#1CA3DE", "completed"),
]


def board_stages(board, include_closed=True):
    stages = Stage.query.order_by(Stage.position).all()
    return [s for s in stages if s.in_board(board) and (include_closed or not s.is_closed)]


def first_stage(board):
    stages = board_stages(board, include_closed=False)
    lead = stage_by_key("lead")
    if lead and lead.in_board(board):
        return lead
    return stages[0] if stages else Stage.query.order_by(Stage.position).first()


def ensure_boards():
    """Upgrade older databases: give stages their boards, add the inspection stages, give jobs a board."""
    changed = False
    stages = Stage.query.order_by(Stage.position).all()
    for st in stages:
        if not st.boards:
            if st.auto_key in ("invoiced", "paid", "lost"):
                st.boards = "insurance,retail,inspection"
            elif st.insurance_only:
                st.boards = "insurance"
            else:
                st.boards = "insurance,retail"
            changed = True
    if stages and not any(st.board_list == ["inspection"] for st in stages):
        invoiced = next((st for st in stages if st.auto_key == "invoiced"), None)
        at = invoiced.position if invoiced else len(stages)
        for st in stages:
            if st.position >= at:
                st.position += len(INSPECTION_STAGES)
        for i, (name, color, grp) in enumerate(INSPECTION_STAGES):
            db.session.add(Stage(name=name, color=color, group=grp, boards="inspection", position=at + i))
        changed = True
    for job in Job.query.filter(Job.board.is_(None)).all():
        job.board = "insurance" if job.is_insurance else "retail"
        changed = True
    if changed:
        db.session.commit()


PIPELINE_GROUPS = [
    ("lead", "L", "Lead", "#F2B705"),
    ("prospect", "P", "Prospect", "#F07D1A"),
    ("approved", "A", "Approved", "#3BAA35"),
    ("completed", "C", "Completed", "#1CA3DE"),
    ("invoiced", "I", "Invoiced", "#E03A3A"),
]
GROUP_LABELS = {k: l for k, _, l, _ in PIPELINE_GROUPS} | {"closed": "Closed"}


def default_group(stage):
    """Best guess for stages created before groups existed (or added later without one)."""
    if stage.is_closed:
        return "closed"
    key = stage.auto_key or ""
    name = (stage.name or "").lower()
    if key == "lead" or name in ("lead", "inspection", "new lead"):
        return "lead"
    if key == "invoiced" or "invoice" in name:
        return "invoiced"
    if "complete" in name or "final" in name:
        return "completed"
    if key == "approved" or any(w in name for w in ("approved", "scheduled", "progress", "production", "sold",
                                                     "install")) and "insurance" not in name:
        return "approved"
    return "prospect"


def ensure_stage_groups():
    changed = False
    for s in Stage.query.all():
        if not s.group:
            s.group = default_group(s)
            changed = True
    if changed:
        db.session.commit()


DEFAULT_STAGES = [
    ("Lead", "#6B7C93", False, False, "lead"),
    ("Inspection", "#3A7CA5", False, False, None),
    ("Claim Filed", "#8E5BB5", True, False, None),
    ("Adjuster Meeting", "#8E5BB5", True, False, None),
    ("Insurance Approved", "#8E5BB5", True, False, None),
    ("Estimate Sent", "#D98E04", False, False, "estimate_sent"),
    ("Approved", "#2E8B57", False, False, "approved"),
    ("Scheduled", "#174666", False, False, None),
    ("In Progress", "#174666", False, False, None),
    ("Completed", "#2E8B57", False, False, None),
    ("Invoiced", "#D41A0A", False, False, "invoiced"),
    ("Paid", "#1F7A3A", False, True, "paid"),
    ("Lost", "#999999", False, True, "lost"),
]


def stage_by_key(key):
    return Stage.query.filter_by(auto_key=key).first()


# ---------------------------------------------------------------- customers
class Customer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    first_name = db.Column(db.String(80))
    last_name = db.Column(db.String(80))
    business_name = db.Column(db.String(120))
    email = db.Column(db.String(120))
    phone = db.Column(db.String(40))
    alt_phone = db.Column(db.String(40))
    street = db.Column(db.String(160))
    city = db.Column(db.String(80))
    state = db.Column(db.String(20), default="TX")
    zip = db.Column(db.String(12))
    source = db.Column(db.String(80))
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)

    jobs = db.relationship("Job", back_populates="customer", order_by="Job.created_at.desc()")

    @property
    def display_name(self):
        person = " ".join(p for p in [self.first_name, self.last_name] if p)
        if self.business_name and person:
            return f"{self.business_name} ({person})"
        return self.business_name or person or f"Customer #{self.id}"

    @property
    def bill_to_name(self):
        return self.business_name or " ".join(p for p in [self.first_name, self.last_name] if p)

    @property
    def address_line(self):
        city = ", ".join(p for p in [self.city, " ".join(p for p in [self.state, self.zip] if p)] if p)
        return " · ".join(p for p in [self.street, city] if p)

    @property
    def city_line(self):
        return ", ".join(p for p in [self.city, " ".join(p for p in [self.state, self.zip] if p)] if p)


# ---------------------------------------------------------------- jobs
class Job(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customer.id"), nullable=False)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    stage_id = db.Column(db.Integer, db.ForeignKey("stage.id"))
    title = db.Column(db.String(160), nullable=False)
    job_street = db.Column(db.String(160))
    job_city = db.Column(db.String(80))
    job_state = db.Column(db.String(20), default="TX")
    job_zip = db.Column(db.String(12))
    description = db.Column(db.Text)

    is_insurance = db.Column(db.Boolean, default=False)
    board = db.Column(db.String(12))  # insurance / retail / inspection
    insurance_carrier = db.Column(db.String(120))
    claim_number = db.Column(db.String(80))
    policy_number = db.Column(db.String(80))
    date_of_loss = db.Column(db.Date)
    adjuster_name = db.Column(db.String(120))
    adjuster_phone = db.Column(db.String(40))
    adjuster_email = db.Column(db.String(120))
    deductible_cents = db.Column(db.Integer)
    rcv_cents = db.Column(db.Integer)  # replacement cost value on the carrier's estimate
    acv_cents = db.Column(db.Integer)  # actual cash value (first check)
    mortgage_company = db.Column(db.String(120))

    salesperson_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    canvasser_id = db.Column(db.Integer, db.ForeignKey("user.id"))  # who knocked the door
    lead_source = db.Column(db.String(80))
    lat = db.Column(db.Float)
    lng = db.Column(db.Float)
    commission_status = db.Column(db.String(12), default="pending")  # pending / approved / paid
    commission_override_cents = db.Column(db.Integer)
    commission_paid_on = db.Column(db.Date)

    scheduled_date = db.Column(db.Date)
    completed_date = db.Column(db.Date)
    stage_changed_at = db.Column(db.DateTime, default=utcnow)
    created_at = db.Column(db.DateTime, default=utcnow)

    customer = db.relationship("Customer", back_populates="jobs")
    company = db.relationship("Company", back_populates="jobs")
    stage = db.relationship("Stage")
    events = db.relationship("JobEvent", back_populates="job", order_by="JobEvent.created_at.desc()",
                             cascade="all, delete-orphan")
    estimates = db.relationship("Estimate", back_populates="job", order_by="Estimate.created_at.desc()",
                                cascade="all, delete-orphan")
    invoices = db.relationship("Invoice", back_populates="job", order_by="Invoice.created_at.desc()",
                               cascade="all, delete-orphan")
    salesperson = db.relationship("User", foreign_keys=[salesperson_id])
    canvasser = db.relationship("User", foreign_keys=[canvasser_id])
    files = db.relationship("JobFile", back_populates="job", order_by="JobFile.created_at.desc()",
                            cascade="all, delete-orphan")
    tasks = db.relationship("Task", back_populates="job", order_by="Task.due_date",
                            cascade="all, delete-orphan")
    appointments = db.relationship("Appointment", back_populates="job", order_by="Appointment.start",
                                   cascade="all, delete-orphan")
    orders = db.relationship("Order", back_populates="job", order_by="Order.created_at.desc()",
                             cascade="all, delete-orphan")
    costs = db.relationship("JobCost", back_populates="job", order_by="JobCost.cost_date",
                            cascade="all, delete-orphan")
    supplements = db.relationship("Supplement", back_populates="job", order_by="Supplement.submitted_on",
                                  cascade="all, delete-orphan")

    @property
    def number(self):
        """Job number like 2026-0042 (year created + id)."""
        return f"{(self.created_at or utcnow()).year}-{self.id or 0:04d}"

    @property
    def address_line(self):
        if not self.job_street:
            return self.customer.address_line if self.customer else ""
        city = ", ".join(p for p in [self.job_city, " ".join(p for p in [self.job_state, self.job_zip] if p)] if p)
        return " · ".join(p for p in [self.job_street, city] if p)

    @property
    def street(self):
        return self.job_street or (self.customer.street if self.customer else "")

    @property
    def city_line(self):
        if self.job_street:
            return ", ".join(p for p in [self.job_city, " ".join(p for p in [self.job_state, self.job_zip] if p)] if p)
        return self.customer.city_line if self.customer else ""

    @property
    def value_cents(self):
        accepted = [e for e in self.estimates if e.status == "accepted"]
        pool = accepted or self.estimates
        return pool[0].total_cents if pool else 0

    @property
    def balance_cents(self):
        return sum(i.balance_cents for i in self.invoices if i.status != "void")

    # ---- money: what the job is worth, what it cost, what it made
    @property
    def invoiced_cents(self):
        return sum(i.total_cents for i in self.invoices if i.status != "void")

    @property
    def collected_cents(self):
        return sum(i.paid_cents for i in self.invoices if i.status != "void")

    @property
    def contract_cents(self):
        """Signed/accepted estimate, or the invoiced amount if that's larger (supplements, change orders)."""
        accepted = sum(e.total_cents for e in self.estimates if e.status == "accepted")
        return max(accepted, self.invoiced_cents)

    @property
    def revenue_cents(self):
        return self.contract_cents or self.value_cents

    @property
    def cost_cents(self):
        return sum(c.amount_cents for c in self.costs)

    @property
    def profit_cents(self):
        return self.revenue_cents - self.cost_cents

    @property
    def margin_pct(self):
        return (self.profit_cents / self.revenue_cents * 100) if self.revenue_cents else None

    @property
    def commission_cents(self):
        if self.commission_override_cents is not None:
            return self.commission_override_cents
        sp = self.salesperson
        if not sp or not sp.commission_rate:
            return 0
        base = self.profit_cents if sp.commission_basis == "profit" else self.revenue_cents
        return max(0, int(round(base * sp.commission_rate / 100)))

    # ---- insurance
    @property
    def supplements_approved_cents(self):
        return sum(s.approved_cents or 0 for s in self.supplements if s.status == "approved")

    @property
    def supplements_pending_cents(self):
        return sum(s.requested_cents or 0 for s in self.supplements if s.status == "pending")

    @property
    def claim_total_cents(self):
        return (self.rcv_cents or 0) + self.supplements_approved_cents

    @property
    def depreciation_cents(self):
        if self.rcv_cents is None or self.acv_cents is None:
            return None
        return max(0, self.rcv_cents - self.acv_cents)

    @property
    def insurance_received_cents(self):
        return sum(p.amount_cents for i in self.invoices if i.status != "void"
                   for p in i.payments if p.method == "insurance")

    @property
    def carrier_owes_cents(self):
        """Claim total less deductible, less what the carrier has paid so far."""
        if not self.rcv_cents:
            return None
        return self.claim_total_cents - (self.deductible_cents or 0) - self.insurance_received_cents

    # ---- photos / docs / tasks
    @property
    def photos(self):
        return [f for f in self.files if f.kind == "photo"]

    @property
    def documents(self):
        return [f for f in self.files if f.kind == "doc"]

    @property
    def open_tasks(self):
        return [t for t in self.tasks if not t.done]

    @property
    def upcoming_appointments(self):
        now = utcnow() - timedelta(hours=12)
        return [a for a in self.appointments if a.start and a.start >= now]

    @property
    def days_in_stage(self):
        if not self.stage_changed_at:
            return 0
        return (utcnow() - self.stage_changed_at).days

    def set_stage(self, stage, user=None, note=None):
        if stage is None or stage.id == self.stage_id:
            return False
        old = self.stage.name if self.stage else "—"
        self.stage = stage
        self.stage_changed_at = utcnow()
        if stage.auto_key == "paid" and not self.completed_date:
            self.completed_date = date.today()
        self.log("stage", f"Moved from {old} to {stage.name}" + (f" — {note}" if note else ""), user)
        return True

    @property
    def company_contract_templates(self):
        return [t for t in ContractTemplate.query.filter_by(company_id=self.company_id, active=True)
                .order_by(ContractTemplate.position).all() if t.in_board(self.board)]

    @property
    def board_label(self):
        return BOARD_LABELS.get(self.board or ("insurance" if self.is_insurance else "retail"), "")

    def set_board(self, board, user=None):
        """Switch boards; if the current stage isn't on the new board, use that board's stage in the same group."""
        if board not in BOARD_KEYS or board == self.board:
            self.is_insurance = board == "insurance" if board in BOARD_KEYS else self.is_insurance
            return
        old = self.board
        self.board = board
        self.is_insurance = board == "insurance"
        if self.stage and not self.stage.in_board(board):
            options = board_stages(board)
            same = [st for st in options if st.group == self.stage.group]
            target = same[0] if same else first_stage(board)
            if self.id:
                self.set_stage(target, user, "board changed")
            else:
                self.stage = target
        if old and self.id:
            self.log("stage", f"Moved from the {BOARD_LABELS.get(old, old)} board to {BOARD_LABELS[board]}", user)

    def advance_to(self, key, user=None, note=None):
        """Move forward to an auto stage, never backwards, and only if that stage is on this job's board."""
        target = stage_by_key(key)
        if not target or not target.in_board(self.board):
            return False
        if self.stage and self.stage.position >= target.position and not self.stage.auto_key == "lost":
            return False
        return self.set_stage(target, user, note)

    def log(self, kind, text, user=None):
        ev = JobEvent(kind=kind, text=text, user_id=user.id if user else None)
        self.events.append(ev)
        return ev


class JobEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    kind = db.Column(db.String(20), default="note")  # note / stage / email / estimate / invoice / payment
    text = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("Job", back_populates="events")
    user = db.relationship("User")


# ---------------------------------------------------------------- line-item documents
class LineItemMixin:
    section = db.Column(db.String(80))
    description = db.Column(db.Text, nullable=False)
    quantity = db.Column(db.Float, default=1)
    unit = db.Column(db.String(20))
    unit_price_cents = db.Column(db.Integer, default=0)
    position = db.Column(db.Integer, default=0)

    @property
    def total_cents(self):
        return int(round((self.quantity or 0) * (self.unit_price_cents or 0)))


def group_sections(items):
    """[(section_name, [items], subtotal_cents)] preserving first-appearance order."""
    groups = {}
    order = []
    for it in sorted(items, key=lambda i: i.position):
        key = (it.section or "").strip() or "General"
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(it)
    return [(k, groups[k], sum(i.total_cents for i in groups[k])) for k in order]


class DocMixin:
    # "lump": one job total for the work described (the normal way); "itemized": priced line by line.
    # Estimates/invoices made before lump-sum pricing existed are upgraded as "itemized" so nothing changes.
    pricing = db.Column(db.String(10), default="lump", info={"upgrade_value": "itemized"})
    lump_sum_cents = db.Column(db.Integer, default=0)

    @property
    def is_lump(self):
        return (self.pricing or "lump") == "lump"

    @property
    def subtotal_cents(self):
        if self.is_lump:
            return self.lump_sum_cents or 0
        return sum(i.total_cents for i in self.items)

    @property
    def tax_cents(self):
        return int(round(self.subtotal_cents * (self.tax_rate or 0) / 100))

    @property
    def total_cents(self):
        return self.subtotal_cents + self.tax_cents - (self.discount_cents or 0)

    @property
    def sections(self):
        return group_sections(self.items)


MEASUREMENT_FIELDS = ["m_squares", "m_ridge_lf", "m_drip_lf", "m_valley_lf", "m_pipe_jacks", "m_vents", "m_vent_type"]


class Estimate(DocMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=False)
    number = db.Column(db.String(30))
    title = db.Column(db.String(160))
    issue_date = db.Column(db.Date, default=date.today)
    status = db.Column(db.String(20), default="draft")  # draft / sent / accepted / declined
    tax_rate = db.Column(db.Float, default=0.0)
    discount_cents = db.Column(db.Integer, default=0)

    project_summary = db.Column(db.Text)
    scope_of_work = db.Column(db.Text)
    roof_areas = db.Column(db.Text)  # one per line, columns split with |
    unit_prices = db.Column(db.Text)  # alternates, one per line, "Description | price"
    included = db.Column(db.Text)
    clarifications = db.Column(db.Text)
    exclusions = db.Column(db.Text)
    terms = db.Column(db.Text)
    show_acceptance = db.Column(db.Boolean, default=True)
    scope_file_id = db.Column(db.Integer, db.ForeignKey("job_file.id"))  # optional scope document (PDF/Word)
    # roof measurements listed under Included (blank = a line left to fill in)
    m_squares = db.Column(db.String(20))
    m_ridge_lf = db.Column(db.String(20))
    m_drip_lf = db.Column(db.String(20))
    m_valley_lf = db.Column(db.String(20))
    m_pipe_jacks = db.Column(db.String(20))
    m_vents = db.Column(db.String(20))
    m_vent_type = db.Column(db.String(80))
    scope_file = db.relationship("JobFile")

    sign_token = db.Column(db.String(64), unique=True)
    signature_png = db.Column(db.LargeBinary)
    signed_name = db.Column(db.String(120))
    signed_at = db.Column(db.DateTime)
    signed_ip = db.Column(db.String(64))
    signed_in_person = db.Column(db.Boolean, default=False)

    sent_at = db.Column(db.DateTime)
    accepted_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("Job", back_populates="estimates")
    items = db.relationship("EstimateItem", back_populates="estimate", order_by="EstimateItem.position",
                            cascade="all, delete-orphan")

    @property
    def label(self):
        return f"Estimate {self.number}"

    @property
    def is_signed(self):
        return bool(self.signature_png and self.signed_at)

    def clear_signature(self):
        self.signature_png = None
        self.signed_name = None
        self.signed_at = None
        self.signed_ip = None
        self.signed_in_person = False

    @property
    def show_measurements(self):
        return self.job.company.trade == "Roofing" or any(getattr(self, f) for f in MEASUREMENT_FIELDS)

    @property
    def measurement_lines(self):
        """(value or None, words) for the Included list; None shows as a blank to fill in."""
        v = lambda f: (getattr(self, f) or "").strip() or None  # noqa: E731
        return [(v("m_squares"), "squares of roofing"), (v("m_ridge_lf"), "linear feet of ridge"),
                (v("m_drip_lf"), "linear feet of drip edge"), (v("m_valley_lf"), "linear feet of valley"),
                (v("m_pipe_jacks"), "pipe jacks"), (v("m_vents"), "vents, type:")]

    @property
    def roof_area_rows(self):
        rows = []
        for ln in (self.roof_areas or "").splitlines():
            if ln.strip():
                rows.append([c.strip() for c in ln.split("|")])
        return rows

    @property
    def alternate_rows(self):
        rows = []
        for ln in (self.unit_prices or "").splitlines():
            if ln.strip():
                parts = [c.strip() for c in ln.split("|")]
                rows.append((parts[0], parts[1] if len(parts) > 1 else ""))
        return rows


class EstimateItem(LineItemMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    estimate_id = db.Column(db.Integer, db.ForeignKey("estimate.id"), nullable=False)
    estimate = db.relationship("Estimate", back_populates="items")


class Invoice(DocMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=False)
    estimate_id = db.Column(db.Integer, db.ForeignKey("estimate.id"))
    number = db.Column(db.String(30))
    title = db.Column(db.String(160))
    issue_date = db.Column(db.Date, default=date.today)
    due_date = db.Column(db.Date)
    status = db.Column(db.String(20), default="draft")  # draft / sent / void  (paid/partial are computed)
    tax_rate = db.Column(db.Float, default=0.0)
    discount_cents = db.Column(db.Integer, default=0)
    notes = db.Column(db.Text)
    work_description = db.Column(db.Text)  # lump-sum invoices: what the amount is for
    payment_instructions = db.Column(db.Text)
    sent_at = db.Column(db.DateTime)
    pay_token = db.Column(db.String(64), index=True)  # customer's online payment link
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("Job", back_populates="invoices")
    estimate = db.relationship("Estimate")
    items = db.relationship("InvoiceItem", back_populates="invoice", order_by="InvoiceItem.position",
                            cascade="all, delete-orphan")
    payments = db.relationship("Payment", back_populates="invoice", order_by="Payment.paid_on",
                               cascade="all, delete-orphan")

    @property
    def label(self):
        return f"Invoice {self.number}"

    @property
    def paid_cents(self):
        return sum(p.amount_cents for p in self.payments)

    @property
    def balance_cents(self):
        if self.status == "void":
            return 0
        return self.total_cents - self.paid_cents

    @property
    def display_status(self):
        if self.status == "void":
            return "void"
        if self.total_cents > 0 and self.balance_cents <= 0:
            return "paid"
        if self.paid_cents > 0:
            return "partial"
        if self.status == "sent" and self.due_date and self.due_date < date.today():
            return "overdue"
        return self.status

    @property
    def is_overdue(self):
        return self.display_status == "overdue" or (
            self.display_status == "partial" and self.due_date and self.due_date < date.today())


class InvoiceItem(LineItemMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoice.id"), nullable=False)
    invoice = db.relationship("Invoice", back_populates="items")


class Payment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoice.id"), nullable=False)
    amount_cents = db.Column(db.Integer, nullable=False)
    method = db.Column(db.String(20), default="check")  # check / cash / zelle / card / insurance / other
    reference = db.Column(db.String(120))  # check #, Zelle confirmation, etc.
    paid_on = db.Column(db.Date, default=date.today)
    note = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=utcnow)

    invoice = db.relationship("Invoice", back_populates="payments")


PAYMENT_METHODS = [("check", "Check"), ("cash", "Cash"), ("zelle", "Zelle"),
                   ("insurance", "Insurance check"), ("card", "Card"), ("bank", "Bank transfer (ACH)"),
                   ("other", "Other")]


class EmailLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"))
    doc_type = db.Column(db.String(20))
    doc_id = db.Column(db.Integer)
    to = db.Column(db.String(300))
    subject = db.Column(db.String(300))
    ok = db.Column(db.Boolean, default=True)
    error = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)


# ---------------------------------------------------------------- photos & documents
PHOTO_ALBUMS = ["Before", "Damage", "In progress", "After", "Other"]
DOC_CATEGORIES = ["Contract", "Insurance", "Measurement report", "Permit", "Warranty", "Receipt", "Other"]


class JobFile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=False)
    kind = db.Column(db.String(10), default="photo")  # photo / doc
    category = db.Column(db.String(40))
    original_name = db.Column(db.String(255))
    stored_name = db.Column(db.String(255), nullable=False)  # relative to the uploads folder
    thumb_name = db.Column(db.String(255))
    mime = db.Column(db.String(100))
    size = db.Column(db.Integer)
    caption = db.Column(db.String(300))
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("Job", back_populates="files")
    uploaded_by = db.relationship("User")

    @property
    def is_image(self):
        return (self.mime or "").startswith("image/")

    @property
    def is_pdf(self):
        return self.mime == "application/pdf"


# ---------------------------------------------------------------- tasks & calendar
class Task(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"))
    title = db.Column(db.String(200), nullable=False)
    notes = db.Column(db.Text)
    due_date = db.Column(db.Date)
    assigned_to_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    done = db.Column(db.Boolean, default=False)
    done_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("Job", back_populates="tasks")
    assigned_to = db.relationship("User", foreign_keys=[assigned_to_id])
    created_by = db.relationship("User", foreign_keys=[created_by_id])

    @property
    def is_overdue(self):
        return not self.done and self.due_date is not None and self.due_date < date.today()

    @property
    def is_today(self):
        return not self.done and self.due_date == date.today()


APPOINTMENT_KINDS = [
    ("inspection", "Inspection", "#3A7CA5"),
    ("adjuster", "Adjuster meeting", "#8E5BB5"),
    ("estimate", "Estimate review", "#D98E04"),
    ("delivery", "Material delivery", "#6B7C93"),
    ("install", "Install / production", "#174666"),
    ("final", "Final walkthrough", "#2E8B57"),
    ("other", "Other", "#999999"),
]
APPOINTMENT_KIND_LABELS = {k: l for k, l, _ in APPOINTMENT_KINDS}
APPOINTMENT_KIND_COLORS = {k: c for k, _, c in APPOINTMENT_KINDS}


class Appointment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"))
    kind = db.Column(db.String(20), default="inspection")
    title = db.Column(db.String(200))
    start = db.Column(db.DateTime, nullable=False)
    end = db.Column(db.DateTime)
    all_day = db.Column(db.Boolean, default=False)
    assigned_to_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    crew_id = db.Column(db.Integer, db.ForeignKey("vendor.id"))
    location = db.Column(db.String(200))
    notes = db.Column(db.Text)
    # copies on outside calendars (see calsync.py)
    cal_user_id = db.Column(db.Integer)  # whose calendar the copies are on
    ms_event_id = db.Column(db.String(300))
    g_event_id = db.Column(db.String(300))
    cal_error = db.Column(db.String(300))
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("Job", back_populates="appointments")
    assigned_to = db.relationship("User")
    crew = db.relationship("Vendor")

    @property
    def kind_label(self):
        return APPOINTMENT_KIND_LABELS.get(self.kind, "Appointment")

    @property
    def color(self):
        return APPOINTMENT_KIND_COLORS.get(self.kind, "#174666")

    @property
    def display_title(self):
        if self.title:
            return self.title
        if self.job:
            return f"{self.kind_label} – {self.job.customer.display_name}"
        return self.kind_label


# ---------------------------------------------------------------- suppliers, crews, orders
VENDOR_KINDS = [("supplier", "Supplier"), ("crew", "Crew"), ("sub", "Subcontractor"), ("other", "Other")]


class Vendor(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    kind = db.Column(db.String(12), default="supplier")
    contact_name = db.Column(db.String(120))
    email = db.Column(db.String(200))
    phone = db.Column(db.String(40))
    address = db.Column(db.String(200))
    account_number = db.Column(db.String(80))
    notes = db.Column(db.Text)
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)


ORDER_STATUSES = {
    "material": ["draft", "sent", "confirmed", "delivered", "cancelled"],
    "work": ["draft", "sent", "scheduled", "completed", "cancelled"],
}


class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=False)
    estimate_id = db.Column(db.Integer, db.ForeignKey("estimate.id"))
    vendor_id = db.Column(db.Integer, db.ForeignKey("vendor.id"))
    kind = db.Column(db.String(10), default="material")  # material / work
    number = db.Column(db.String(30))
    status = db.Column(db.String(12), default="draft")
    order_date = db.Column(db.Date, default=date.today)
    needed_date = db.Column(db.Date)  # delivery date / start date
    product_line = db.Column(db.String(120))  # e.g. GAF Timberline HDZ
    color = db.Column(db.String(80))
    scope = db.Column(db.Text)  # work orders
    instructions = db.Column(db.Text)  # delivery / site instructions
    notes = db.Column(db.Text)
    sent_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("Job", back_populates="orders")
    vendor = db.relationship("Vendor")
    estimate = db.relationship("Estimate")
    items = db.relationship("OrderItem", back_populates="order", order_by="OrderItem.position",
                            cascade="all, delete-orphan")

    @property
    def kind_label(self):
        return "Material order" if self.kind == "material" else "Work order"

    @property
    def label(self):
        return f"{self.kind_label} {self.number}"

    @property
    def issue_date(self):  # used by the PDF header
        return self.order_date

    @property
    def statuses(self):
        return ORDER_STATUSES.get(self.kind, ORDER_STATUSES["material"])


class OrderItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False)
    description = db.Column(db.Text, nullable=False)
    quantity = db.Column(db.Float, default=1)
    unit = db.Column(db.String(20))
    notes = db.Column(db.String(200))
    position = db.Column(db.Integer, default=0)

    order = db.relationship("Order", back_populates="items")


# ---------------------------------------------------------------- job costing
COST_CATEGORIES = ["Materials", "Labor", "Subcontractor", "Dumpster", "Permit", "Equipment", "Other"]


class JobCost(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=False)
    vendor_id = db.Column(db.Integer, db.ForeignKey("vendor.id"))
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"))
    category = db.Column(db.String(30), default="Materials")
    description = db.Column(db.String(200))
    amount_cents = db.Column(db.Integer, nullable=False)
    cost_date = db.Column(db.Date, default=date.today)
    reference = db.Column(db.String(80))  # supplier invoice #
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("Job", back_populates="costs")
    vendor = db.relationship("Vendor")
    order = db.relationship("Order")


# ---------------------------------------------------------------- insurance supplements
class Supplement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=False)
    description = db.Column(db.String(300), nullable=False)
    requested_cents = db.Column(db.Integer)
    approved_cents = db.Column(db.Integer)
    status = db.Column(db.String(12), default="pending")  # pending / approved / denied
    submitted_on = db.Column(db.Date, default=date.today)
    decided_on = db.Column(db.Date)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("Job", back_populates="supplements")


# ---------------------------------------------------------------- contracts
class ContractTemplate(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    body = db.Column(db.Text, nullable=False)
    boards = db.Column(db.String(60), default="insurance,retail")  # which boards offer it
    marks_sold = db.Column(db.Boolean, default=False)  # signing moves the job to Approved
    active = db.Column(db.Boolean, default=True)
    position = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=utcnow)

    company = db.relationship("Company")

    def in_board(self, board):
        return not board or board in (self.boards or "").split(",")


class Contract(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"), nullable=False)
    template_id = db.Column(db.Integer, db.ForeignKey("contract_template.id"))
    estimate_id = db.Column(db.Integer, db.ForeignKey("estimate.id"))
    number = db.Column(db.String(30))
    title = db.Column(db.String(160), nullable=False)
    body = db.Column(db.Text, nullable=False)  # filled-in text, frozen once sent
    price_cents = db.Column(db.Integer)
    marks_sold = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(12), default="draft")  # draft / sent / signed / void
    issue_date = db.Column(db.Date, default=date.today)
    sign_token = db.Column(db.String(64), unique=True)
    signature_png = db.Column(db.LargeBinary)
    signed_name = db.Column(db.String(120))
    initials = db.Column(db.String(12))
    signed_at = db.Column(db.DateTime)
    signed_ip = db.Column(db.String(64))
    signed_in_person = db.Column(db.Boolean, default=False)
    sent_at = db.Column(db.DateTime)
    # estimate + contract in one document: the estimate's pages come first, then the contract terms
    combined = db.Column(db.Boolean, default=False)
    body_edited = db.Column(db.Boolean, default=False)  # hand-edited: stop refilling it from the template
    estimate_snapshot = db.Column(db.Text)  # the estimate part as signed, frozen at signing
    conditions = db.Column(db.Text)  # the company's terms & conditions as they read in this contract
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("Job", backref=db.backref("contracts", order_by="Contract.created_at.desc()",
                                                    cascade="all, delete-orphan"))
    template = db.relationship("ContractTemplate")
    estimate = db.relationship("Estimate")

    @property
    def label(self):
        return f"{self.title} {self.number}"

    @property
    def is_signed(self):
        return bool(self.signature_png and self.signed_at)

    @property
    def blocks(self):
        """Parse the body into blocks: ("h", text) heading, ("b", text) bold notice,
        ("i", text, n) paragraph needing initials (n = 1, 2, ...), ("p", text) paragraph, ("li", text) bullet."""
        out, n = [], 0
        for raw in (self.body or "").split("\n"):
            line = raw.rstrip()
            if not line.strip():
                continue
            if line.startswith("## "):
                out.append(("h", line[3:].strip()))
            elif line.startswith("[INITIAL]"):
                n += 1
                out.append(("i", line[len("[INITIAL]"):].strip(), n))
            elif line.startswith("**") and line.endswith("**") and len(line) > 4:
                out.append(("b", line[2:-2].strip()))
            elif line.lstrip().startswith(("- ", "• ")):
                out.append(("li", line.lstrip()[2:].strip()))
            else:
                out.append(("p", line.strip()))
        return out

    @property
    def initial_count(self):
        return sum(1 for b in self.blocks if b[0] == "i")


# ---------------------------------------------------------------- app-wide settings
class AppSetting(db.Model):
    key = db.Column(db.String(60), primary_key=True)
    value = db.Column(db.Text)

    @staticmethod
    def get(key, default=None):
        row = db.session.get(AppSetting, key)
        return row.value if row and row.value else default

    @staticmethod
    def put(key, value):
        row = db.session.get(AppSetting, key) or AppSetting(key=key)
        row.value = value
        db.session.add(row)


class LeadIntake(db.Model):
    """A lead that arrived from Meta (Facebook/Instagram), Google Ads, or the website/Zapier hook."""
    id = db.Column(db.Integer, primary_key=True)
    source = db.Column(db.String(20), nullable=False)  # meta / google / web
    external_id = db.Column(db.String(120), index=True)
    payload = db.Column(db.Text)
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"))
    error = db.Column(db.String(300))
    is_test = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("Job")


# ---------------------------------------------------------------- canvassing
DOOR_STATUSES = [
    # key, label, color, short
    ("not_home", "Not home", "#F2B705", "NH"),
    ("come_back", "Come back", "#F07D1A", "CB"),
    ("not_interested", "Not interested", "#8a97a2", "NI"),
    ("appointment", "Appointment set", "#3BAA35", "AP"),
    ("lead", "Lead (no appt yet)", "#1CA3DE", "LD"),
    ("customer", "Customer", "#174666", "CU"),
    ("renter", "Renter", "#b5c0c9", "RN"),
    ("do_not_knock", "Do not knock", "#D41A0A", "DK"),
]
DOOR_STATUS_LABELS = {k: l for k, l, _, _ in DOOR_STATUSES}
DOOR_STATUS_COLORS = {k: c for k, _, c, _ in DOOR_STATUSES}


class Territory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    color = db.Column(db.String(9), default="#1CA3DE")
    polygon = db.Column(db.Text)  # JSON list of [lat, lng]
    user_ids = db.Column(db.String(200))  # comma-separated reps assigned
    notes = db.Column(db.Text)
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    @property
    def points(self):
        import json
        try:
            return json.loads(self.polygon or "[]")
        except ValueError:
            return []

    @property
    def assigned_ids(self):
        return [int(x) for x in (self.user_ids or "").split(",") if x.strip().isdigit()]

    def contains(self, lat, lng):
        """Point-in-polygon (ray casting)."""
        pts = self.points
        inside = False
        j = len(pts) - 1
        for i in range(len(pts)):
            yi, xi = pts[i]
            yj, xj = pts[j]
            if ((yi > lat) != (yj > lat)) and (lng < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi):
                inside = not inside
            j = i
        return inside


class Door(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    lat = db.Column(db.Float, nullable=False)
    lng = db.Column(db.Float, nullable=False)
    street = db.Column(db.String(160))
    city = db.Column(db.String(80))
    state = db.Column(db.String(20))
    zip = db.Column(db.String(12))
    owner_name = db.Column(db.String(120))
    status = db.Column(db.String(20), default="not_home")
    notes = db.Column(db.Text)
    come_back_at = db.Column(db.DateTime)
    knock_count = db.Column(db.Integer, default=0)
    last_knocked_at = db.Column(db.DateTime)
    last_user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    territory_id = db.Column(db.Integer, db.ForeignKey("territory.id"))
    job_id = db.Column(db.Integer, db.ForeignKey("job.id"))
    created_at = db.Column(db.DateTime, default=utcnow)

    last_user = db.relationship("User")
    territory = db.relationship("Territory")
    job = db.relationship("Job")
    knocks = db.relationship("Knock", back_populates="door", order_by="Knock.created_at.desc()",
                             cascade="all, delete-orphan")

    @property
    def address(self):
        return ", ".join(p for p in [self.street, self.city] if p) or f"{self.lat:.5f}, {self.lng:.5f}"


class Knock(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    door_id = db.Column(db.Integer, db.ForeignKey("door.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    status = db.Column(db.String(20))
    notes = db.Column(db.Text)
    rep_lat = db.Column(db.Float)
    rep_lng = db.Column(db.Float)
    created_at = db.Column(db.DateTime, default=utcnow)

    door = db.relationship("Door", back_populates="knocks")
    user = db.relationship("User")


class RepPing(db.Model):
    """Where a rep's phone was, while the canvassing screen is open. Kept for 7 days."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    lat = db.Column(db.Float, nullable=False)
    lng = db.Column(db.Float, nullable=False)
    accuracy = db.Column(db.Float)
    created_at = db.Column(db.DateTime, default=utcnow, index=True)

    user = db.relationship("User")


# ---------------------------------------------------------------- numbering
def next_number(model, prefix, start=1001):
    """Next sequential number like E-1001 / INV-1001."""
    rows = db.session.query(model.number).filter(model.number.like(f"{prefix}-%")).all()
    best = start - 1
    for (num,) in rows:
        try:
            best = max(best, int(num.split("-", 1)[1]))
        except (ValueError, IndexError, AttributeError):
            continue
    return f"{prefix}-{best + 1}"


def default_due(company):
    return date.today() + timedelta(days=company.invoice_due_days or 15)


def stats():
    """Numbers for the dashboard."""
    open_invoices = Invoice.query.filter(Invoice.status != "void").all()
    outstanding = sum(i.balance_cents for i in open_invoices if i.balance_cents > 0)
    overdue = [i for i in open_invoices if i.is_overdue and i.balance_cents > 0]
    month_start = date.today().replace(day=1)
    collected = db.session.query(func.coalesce(func.sum(Payment.amount_cents), 0)).filter(
        Payment.paid_on >= month_start).scalar()
    return {
        "outstanding": outstanding,
        "overdue_count": len(overdue),
        "overdue_total": sum(i.balance_cents for i in overdue),
        "collected_month": collected or 0,
    }
