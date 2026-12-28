"""Starter contract templates and filling them in for a job.

Template text format (one paragraph per line):
    ## Heading
    **Bold notice paragraph**
    [INITIAL] Paragraph the customer must initial
    - Bullet
    Plain paragraph
Placeholders in {braces} are filled from the job; see FIELDS.

These are starting points written for a Texas roofing/fencing contractor. They are not legal advice:
have an attorney review them before use. Edit them under Settings → Contracts.
"""
from datetime import date

from . import db
from .models import Company, ContractTemplate

DEDUCTIBLE_NOTICE = (
    "**Texas law requires a person insured under a property insurance policy to pay any deductible applicable to a "
    "claim made under the policy. It is a violation of Texas law for a seller of goods or services who reasonably "
    "expects to be paid wholly or partly from the proceeds of a property insurance claim to knowingly allow the "
    "insured person to fail to pay, or assist the insured person's failure to pay, the applicable insurance "
    "deductible.**"
)
CANCEL_NOTICE = (
    "**You, the buyer, may cancel this transaction at any time prior to midnight of the third business day after the "
    "date of this transaction. See the attached notice of cancellation form for an explanation of this right.**"
)
CANCEL_FORM = """## Notice of Cancellation
Date of transaction: {date}
You may cancel this transaction, without any penalty or obligation, within three business days from the above date.
If you cancel, any property traded in, any payments made by you under the contract or sale, and any negotiable instrument executed by you will be returned within ten business days following receipt by the seller of your cancellation notice, and any security interest arising out of the transaction will be cancelled.
If you cancel, you must make available to the seller at your residence, in substantially as good condition as when received, any goods delivered to you under this contract or sale, or you may, if you wish, comply with the instructions of the seller regarding the return shipment of the goods at the seller's expense and risk.
If you do make the goods available to the seller and the seller does not pick them up within 20 days of the date of your notice of cancellation, you may retain or dispose of the goods without any further obligation. If you fail to make the goods available to the seller, or if you agree to return the goods to the seller and fail to do so, then you remain liable for performance of all obligations under the contract.
To cancel this transaction, mail or deliver a signed and dated copy of this cancellation notice, or any other written notice, or send a telegram, to {company}, at {company_address}, not later than midnight of the third business day after {date}.
I hereby cancel this transaction. Date: ____________  Buyer's signature: ______________________________"""

INSURANCE_AGREEMENT = """## Parties
This Insurance Restoration Agreement is between {company} ("Contractor") and {customer_name} ("Owner") for the property at {property_address}.
Insurance carrier: {carrier}. Claim number: {claim_number}.
## Agreement
[INITIAL] Owner authorizes Contractor to inspect the property, document storm damage, and meet with Owner's insurance adjuster. Contractor does not act as a public adjuster and will not negotiate the claim on Owner's behalf.
[INITIAL] If the insurance company approves the claim for replacement or repair, Owner agrees that Contractor will perform the approved work for the amount approved by the insurance company, including any approved supplements, plus any upgrades Owner requests in writing.
[INITIAL] If the claim is denied, this agreement ends at no cost to Owner.
[INITIAL] Owner is responsible for paying the insurance deductible of {deductible} and any work not covered by the insurance company. Owner agrees to pay Contractor the insurance proceeds as they are received, including recoverable depreciation, and to endorse insurance checks for this work.
Mortgage company checks: Owner will help obtain any mortgage company endorsements needed to release funds.
## Required Notice
""" + DEDUCTIBLE_NOTICE + """
## Right to Cancel
""" + CANCEL_NOTICE + """
""" + CANCEL_FORM

ROOFING_CONTRACT = """## Parties
This Roofing Contract is between {company} ("Contractor") and {customer_name} ("Owner") for work at {property_address}.
## Scope of Work
Contractor will perform the work described in Estimate {estimate_number}, which is part of this contract:
{scope}
## Price and Payment
Contract price: {price}.
[INITIAL] Payment is due upon completion unless a different schedule is agreed in writing. Insurance proceeds, when applicable, are payable to Contractor as received.
## Changes and Hidden Conditions
[INITIAL] Rotted decking or other conditions hidden at the time of inspection will be repaired at the unit prices in the estimate, only with Owner's approval. Changes to the scope must be agreed in writing.
## Warranty
Contractor warrants its workmanship for the period stated in the estimate. Manufacturer warranties apply to materials as provided by the manufacturer.
## Site
Contractor will protect landscaping where practical, remove job debris, and run a magnetic nail sweep at completion. Owner will provide access to the property and the driveway on work days.
## Required Notice
""" + DEDUCTIBLE_NOTICE + """
## Right to Cancel
""" + CANCEL_NOTICE + """
""" + CANCEL_FORM

INSPECTION_AGREEMENT = """## Parties
This Inspection Agreement is between {company} ("Inspector") and {customer_name} ("Client") for the property at {property_address}.
## Inspection
Inspector will perform a visual inspection of the roof and related components that are safely accessible, take photos, and deliver a written report.
[INITIAL] The inspection is visual only. It does not include destructive testing, interior attic areas not safely accessible, or a guarantee of future performance.
## Fee
Inspection fee: {price}, due when the report is delivered.
"""

FENCE_CONTRACT = """## Parties
This Fence Contract is between {company} ("Contractor") and {customer_name} ("Owner") for work at {property_address}.
## Scope of Work
Contractor will perform the work described in Estimate {estimate_number}, which is part of this contract:
{scope}
## Price and Payment
Contract price: {price}.
[INITIAL] Payment is due upon completion unless a different schedule is agreed in writing.
## Property Lines and Utilities
[INITIAL] Owner is responsible for property line locations and HOA approvals. Contractor will request utility locates before digging. Private lines (sprinklers, invisible fences, private gas or electric) are Owner's responsibility to mark.
## Warranty
Contractor warrants its workmanship for one year from completion.
## Right to Cancel
""" + CANCEL_NOTICE + """
""" + CANCEL_FORM

STARTERS = {
    "Roofing": [("Insurance Restoration Agreement", INSURANCE_AGREEMENT, "insurance", False),
                ("Roofing Contract", ROOFING_CONTRACT, "insurance,retail", True),
                ("Inspection Agreement", INSPECTION_AGREEMENT, "inspection", False)],
    "Fencing": [("Fence Contract", FENCE_CONTRACT, "insurance,retail", True),
                ("Insurance Restoration Agreement", INSURANCE_AGREEMENT, "insurance", False)],
}


def ensure_contract_templates():
    changed = False
    for co in Company.query.all():
        if ContractTemplate.query.filter_by(company_id=co.id).first():
            continue
        for pos, (name, body, boards, sold) in enumerate(STARTERS.get(co.trade or "Roofing", STARTERS["Roofing"])):
            db.session.add(ContractTemplate(company_id=co.id, name=name, body=body, boards=boards, marks_sold=sold,
                                            position=pos))
            changed = True
    if changed:
        db.session.commit()


def _money(cents):
    return f"${cents / 100:,.2f}" if cents is not None else "________"


def conditions_for(co):
    return (co.contract_conditions or "").replace("{company}", co.name).strip() or None


def fill(template_body, job, estimate=None, user=None, combined=False):
    co, c = job.company, job.customer
    scope_lines = []
    if estimate:
        from .scope import as_plain_lines

        scope_lines = as_plain_lines(estimate.scope_of_work)
        if not scope_lines and not estimate.is_lump:
            scope_lines = [f"- {s[0]}" for s in estimate.sections]
    if combined and estimate:
        scope_lines = ["- As described in the Scope of Work section of this document."]
    values = {
        "customer_name": c.bill_to_name or c.display_name,
        "property_address": ", ".join(p for p in [job.street, job.city_line] if p),
        "company": co.name,
        "company_address": co.address or "",
        "company_phone": co.office_phone or co.cell_phone or "",
        "price": _money(estimate.total_cents) if estimate else "________",
        "deductible": _money(job.deductible_cents) if job.deductible_cents is not None else "________",
        "carrier": job.insurance_carrier or "________",
        "claim_number": job.claim_number or "________",
        "date": f"{date.today().strftime('%B')} {date.today().day}, {date.today().year}",
        "scope": "\n".join(scope_lines) or "- As described in the attached estimate",
        "estimate_number": estimate.number if estimate else "________",
        "rep_name": user.name if user else (co.prepared_by or ""),
    }
    out = template_body
    for k, v in values.items():
        out = out.replace("{" + k + "}", v)
    return out
