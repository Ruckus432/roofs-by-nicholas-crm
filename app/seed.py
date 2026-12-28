"""Starting data created on first-run setup. Everything here is editable in Settings."""
import os

from . import db
from .models import DEFAULT_STAGES, Company, Stage

ROOFING_INCLUDED = """Remove existing roofing down to the deck and haul off all debris
Install synthetic underlayment over the entire roof
Ice & water shield in valleys and at penetrations
New drip edge, pipe jacks and flashings as needed
Install new shingles per manufacturer specifications
Magnetic nail sweep of yard, driveway and beds at completion
Manufacturer warranty registration"""

ROOFING_CLARIFICATIONS = """Rotted or damaged decking will be replaced at the unit price listed above, only with homeowner approval
Quantities are based on field measurements; final invoice reflects actual quantities installed
Pricing is based on normal working hours and clear access to the work area"""

ROOFING_EXCLUSIONS = """Interior repairs of any kind
Gutters, unless listed above
Repairs to items hidden from view at the time of inspection
Permits and engineering, unless listed above"""

ROOFING_TERMS = """Payment is due upon completion unless otherwise agreed in writing.
For insurance work, the homeowner is responsible for the deductible and for any work not covered by the carrier.
Pricing in this estimate is good for 30 days."""

FENCE_INCLUDED = """Remove and haul off existing fence (if listed above)
Locate utilities before digging
Set posts in concrete
Install fence, gates and hardware as specified
Clean up of work area at completion"""

FENCE_CLARIFICATIONS = """Final post locations may shift slightly for utilities, roots or rock
Property lines are the homeowner's responsibility; we install where the homeowner directs
Rock or concrete encountered while digging may be billed at the unit price listed above"""

FENCE_EXCLUSIONS = """Survey or property line staking
HOA or city permit fees, unless listed above
Staining or sealing, unless listed above"""

FENCE_TERMS = """Payment is due upon completion unless otherwise agreed in writing.
Pricing in this estimate is good for 30 days."""

PAYMENT_INSTRUCTIONS = """We accept check, cash or Zelle.
Checks payable to: {name}
Zelle: {email}
Please include the invoice number with your payment."""


def seed_defaults():
    if not Stage.query.first():
        for pos, (name, color, ins, closed, key) in enumerate(DEFAULT_STAGES):
            db.session.add(Stage(name=name, color=color, insurance_only=ins, is_closed=closed,
                                 auto_key=key, position=pos))
    if not Company.query.first():
        db.session.add(Company(
            name="Roofs by Nicholas", short_name="Roofing", trade="Roofing",
            tagline="The Roofing Company You Rely On",
            address=SHARED_ADDRESS,
            office_phone="(432) 520-7348", cell_phone="(432) 634-7216",
            email="greg@roofsbynicholas.com", website="roofsbynicholas.com",
            prepared_by="Gregory Niehenke", mascot_caption="We top 'em all",
            default_included=ROOFING_INCLUDED, default_clarifications=ROOFING_CLARIFICATIONS,
            default_exclusions=ROOFING_EXCLUSIONS, default_terms=ROOFING_TERMS,
            payment_instructions=PAYMENT_INSTRUCTIONS.format(name="Roofs by Nicholas",
                                                             email="greg@roofsbynicholas.com"),
            invoice_footer="Thank you for your business!",
            email_from_name="Roofs by Nicholas",
        ))
        db.session.add(Company(
            name="Tall City Exteriors", short_name="Fencing", trade="Fencing",
            tagline="", address=SHARED_ADDRESS, office_phone=TCE_PHONE,
            email="greg@tallcityexteriors.com", website=TCE_WEBSITE, prepared_by="Gregory Niehenke",
            default_included=FENCE_INCLUDED, default_clarifications=FENCE_CLARIFICATIONS,
            default_exclusions=FENCE_EXCLUSIONS, default_terms=FENCE_TERMS,
            payment_instructions=PAYMENT_INSTRUCTIONS.format(name="Tall City Exteriors",
                                                             email="greg@tallcityexteriors.com"),
            invoice_footer="Thank you for your business!",
            email_from_name="Tall City Exteriors",
        ))
    db.session.commit()
    ensure_brand_assets()
    ensure_company_contacts()
    ensure_contract_conditions()
    from .models import ensure_boards, ensure_stage_groups
    ensure_boards()
    ensure_stage_groups()
    from .contracts import ensure_contract_templates
    ensure_contract_templates()


SHARED_ADDRESS = "10204 FM 307, Midland, TX"  # both companies work out of the same office
TCE_PHONE = "(432) 279-1900"
TCE_WEBSITE = "tallcityexteriors.com"


def ensure_contract_conditions():
    """Roofs by Nicholas' terms & conditions (from its printed contract), filled in once if empty."""
    co = Company.query.filter_by(name="Roofs by Nicholas").first()
    if co and not (co.contract_conditions or "").strip():
        path = os.path.join(os.path.dirname(__file__), "terms_roofs_by_nicholas.txt")
        with open(path, encoding="utf-8") as f:
            co.contract_conditions = f.read().strip()
        db.session.commit()


def ensure_company_contacts():
    """Fill in Tall City Exteriors' office address and phone if they're still the original placeholders.
    Never overwrites something typed in Settings."""
    co = Company.query.filter_by(name="Tall City Exteriors").first()
    if not co:
        return
    changed = False
    if (co.address or "").strip() in ("", "Midland, TX"):
        co.address = SHARED_ADDRESS
        changed = True
    if not (co.office_phone or "").strip():
        co.office_phone = TCE_PHONE
        changed = True
    if not (co.website or "").strip():
        co.website = TCE_WEBSITE
        changed = True
    if not (co.email or "").strip():
        co.email = "greg@tallcityexteriors.com"
        changed = True
    if changed:
        db.session.commit()


BRAND_DIR = os.path.join(os.path.dirname(__file__), "brand")
# company name -> {field: (filename, mimetype)}
BRAND_ASSETS = {
    "Roofs by Nicholas": {
        "wordmark": ("rbn-wordmark.png", "image/png"),
        "mascot": ("rbn-mascot.jpg", "image/jpeg"),
    },
}


def ensure_brand_assets():
    """Give a company its built-in logos if it doesn't have any yet. Never overwrites an uploaded logo."""
    changed = False
    for name, assets in BRAND_ASSETS.items():
        co = Company.query.filter_by(name=name).first()
        if not co:
            continue
        for field, (filename, mime) in assets.items():
            path = os.path.join(BRAND_DIR, filename)
            if getattr(co, field) or not os.path.exists(path):
                continue
            with open(path, "rb") as f:
                setattr(co, field, f.read())
            setattr(co, f"{field}_mime", mime)
            changed = True
    if changed:
        db.session.commit()
