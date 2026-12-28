"""HTML → PDF.

Two engines:
  * WeasyPrint, used on the server (installed in the Docker image).
  * Microsoft Edge or Google Chrome in headless mode, used on a Windows/Mac PC
    where WeasyPrint's system libraries aren't installed. Edge ships with
    Windows, so nothing extra is needed there.
Set PDF_ENGINE=browser or PDF_ENGINE=weasyprint to force one, and
PDF_BROWSER=<path to msedge.exe/chrome.exe> to point at a specific browser.
"""
import base64
import os
import pathlib
import shutil
import subprocess
import tempfile

from flask import render_template


class PdfError(Exception):
    pass


def data_uri(blob, mime):
    if not blob:
        return None
    return f"data:{mime or 'image/png'};base64,{base64.b64encode(blob).decode()}"


def doc_context(doc, kind):
    co = doc.job.company
    footer = " · ".join(p for p in [co.name, co.address, co.office_phone and f"Office {co.office_phone}",
                                    co.cell_phone and f"Cell {co.cell_phone}", co.email, co.website] if p)
    return {
        "doc": doc,
        "kind": kind,
        "job": doc.job,
        "customer": doc.job.customer,
        "co": co,
        "footer_line": footer,
        "wordmark": data_uri(co.wordmark, co.wordmark_mime),
        "mascot": data_uri(co.mascot, co.mascot_mime),
    }


TEMPLATES = {"estimate": "pdf/estimate.html", "invoice": "pdf/invoice.html", "order": "pdf/order.html",
             "contract": "pdf/contract.html"}


def render_html(doc, kind):
    ctx = doc_context(doc, kind)
    if kind in ("estimate", "contract") and getattr(doc, "signature_png", None):
        ctx["signature"] = data_uri(doc.signature_png, "image/png")
    if kind == "invoice" and doc.balance_cents > 0:
        from .routes.payments import pay_url
        ctx["pay_url"] = pay_url(doc)
    return render_template(TEMPLATES[kind], **ctx)


class _Sheet:
    """Stand-in 'document' for PDFs that aren't estimates/invoices (photo reports)."""

    def __init__(self, job, label):
        from datetime import date

        self.job = job
        self.label = label
        self.issue_date = date.today()


def render_photo_report(job, items, album=None):
    sheet = _Sheet(job, f"Photo report{' – ' + album if album else ''}")
    return render_template("pdf/photos.html", items=items, album=album, **doc_context(sheet, "photos"))


# ---------------------------------------------------------------- engines
def _weasyprint_available():
    try:
        import weasyprint  # noqa: F401
        return True
    except Exception:  # ImportError, or OSError when Pango is missing (Windows)
        return False


BROWSER_CANDIDATES = [
    os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
    os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
    os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
    os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
    os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]


def find_browser():
    override = os.environ.get("PDF_BROWSER")
    if override and os.path.exists(override):
        return override
    for path in BROWSER_CANDIDATES:
        if path and "%" not in path and os.path.exists(path):
            return path
    for name in ("msedge", "microsoft-edge", "google-chrome", "chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _pdf_with_browser(html):
    browser = find_browser()
    if not browser:
        raise PdfError("Couldn't find Microsoft Edge or Google Chrome to make the PDF.")
    # Edge can hold its profile files open for a moment after exiting; don't fail on cleanup.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        src = os.path.join(tmp, "doc.html")
        out = os.path.join(tmp, "doc.pdf")
        with open(src, "w", encoding="utf-8") as f:
            f.write(html)
        cmd = [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               "--no-pdf-header-footer", "--print-to-pdf-no-header", f"--user-data-dir={os.path.join(tmp, 'profile')}",
               f"--print-to-pdf={out}", pathlib.Path(src).as_uri()]
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
            cmd.insert(1, "--no-sandbox")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.run(cmd, capture_output=True, timeout=60, creationflags=flags)
        except subprocess.TimeoutExpired:
            raise PdfError("The browser took too long to make the PDF.")
        if not os.path.exists(out) or os.path.getsize(out) == 0:
            raise PdfError("The browser couldn't make the PDF.")
        with open(out, "rb") as f:
            return f.read()


def _pdf_with_weasyprint(html):
    from weasyprint import HTML

    return HTML(string=html).write_pdf()


def html_to_pdf(html):
    engine = os.environ.get("PDF_ENGINE", "auto")
    if engine == "weasyprint" or (engine == "auto" and _weasyprint_available()):
        return _pdf_with_weasyprint(html)
    return _pdf_with_browser(html)


def render_pdf(doc, kind):
    pdf = html_to_pdf(render_html(doc, kind))
    if kind == "estimate":
        pdf = _append_scope_pdf(doc, pdf)
    elif kind == "contract" and getattr(doc, "combined", False) and doc.estimate:
        pdf = _append_scope_pdf(doc.estimate, pdf)
    return pdf


def _append_scope_pdf(est, pdf):
    """Add the pages of an attached scope PDF to the end of the estimate."""
    f = getattr(est, "scope_file", None)
    if not f or not (f.original_name or "").lower().endswith(".pdf"):
        return pdf
    try:
        import io

        from pypdf import PdfReader, PdfWriter

        from .files import read_bytes

        out = PdfWriter()
        out.append(PdfReader(io.BytesIO(pdf)))
        out.append(PdfReader(io.BytesIO(read_bytes(f.stored_name))))
        buf = io.BytesIO()
        out.write(buf)
        return buf.getvalue()
    except Exception:  # noqa: BLE001 - a bad or missing attachment shouldn't stop the estimate
        return pdf


def pdf_filename(doc, kind):
    cust = (doc.job.customer.last_name or doc.job.customer.bill_to_name or "customer").replace(" ", "-")
    label = {"estimate": "Estimate", "invoice": "Invoice", "contract": "Contract"}.get(kind) or doc.kind_label.replace(" ", "-")
    if kind == "contract" and getattr(doc, "combined", False):
        label = "Estimate-Contract"
    safe = "".join(ch for ch in f"{label}-{doc.number}-{cust}" if ch.isalnum() or ch in "-_")
    return f"{safe}.pdf"
