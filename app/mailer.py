"""Outgoing email over SMTP.

Settings come from the company (Settings → Company → Email) and fall back to
SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_PASSWORD / SMTP_USE_SSL env vars.
For Gmail or Google Workspace: host smtp.gmail.com, port 587, your address as
the user and a Google "app password" as the password.
"""
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid


class MailError(Exception):
    pass


def smtp_settings(company):
    host = company.smtp_host or os.environ.get("SMTP_HOST")
    port = company.smtp_port or int(os.environ.get("SMTP_PORT") or 0) or None
    user = company.smtp_user or os.environ.get("SMTP_USER")
    password = company.smtp_password or os.environ.get("SMTP_PASSWORD")
    use_ssl = company.smtp_use_ssl if company.smtp_host else os.environ.get("SMTP_USE_SSL", "0") == "1"
    if port is None:
        port = 465 if use_ssl else 587
    return {"host": host, "port": port, "user": user, "password": password, "use_ssl": use_ssl}


def is_configured(company):
    if (company.email_provider or "smtp") == "m365":
        from . import m365
        return m365.is_connected(company)
    s = smtp_settings(company)
    return bool(s["host"] and s["user"] and s["password"])


def _split(addrs):
    return [a.strip() for a in (addrs or "").replace(";", ",").split(",") if a.strip()]


def send(company, to, subject, body, cc=None, attachments=()):
    """attachments: iterable of (filename, bytes, mimetype)."""
    if (company.email_provider or "smtp") == "m365":
        return _send_m365(company, to, subject, body, cc, attachments)
    s = smtp_settings(company)
    if not (s["host"] and s["user"] and s["password"]):
        raise MailError("Email isn't set up yet. Add your email settings in Settings → "
                        f"{company.name} → Email.")
    to_list, cc_list = _split(to), _split(cc)
    if not to_list:
        raise MailError("Add at least one recipient.")

    from_addr = company.email or s["user"]
    msg = EmailMessage()
    msg["From"] = formataddr((company.email_from_name or company.name, from_addr))
    msg["To"] = ", ".join(to_list)
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    msg["Reply-To"] = from_addr
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=from_addr.split("@")[-1])
    msg.set_content(body)
    for filename, data, mime in attachments:
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)

    rcpts = to_list + cc_list
    if company.email_bcc_self and from_addr not in rcpts:
        rcpts.append(from_addr)

    try:
        ctx = ssl.create_default_context()
        if s["use_ssl"]:
            server = smtplib.SMTP_SSL(s["host"], s["port"], context=ctx, timeout=30)
        else:
            server = smtplib.SMTP(s["host"], s["port"], timeout=30)
            server.starttls(context=ctx)
        with server:
            server.login(s["user"], s["password"])
            server.send_message(msg, from_addr=from_addr, to_addrs=rcpts)
    except smtplib.SMTPAuthenticationError:
        raise MailError("The email server rejected the username or password. For Gmail, use an app password.")
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(f"Couldn't send the email: {e}")


def _send_m365(company, to, subject, body, cc, attachments):
    from . import m365

    if not m365.is_connected(company):
        raise MailError(f"Microsoft 365 isn't connected yet. Go to Settings → {company.name} → Email "
                        "and click Connect Microsoft 365.")
    to_list, cc_list = _split(to), _split(cc)
    if not to_list:
        raise MailError("Add at least one recipient.")
    try:
        m365.send(company, to_list, cc_list, subject, body, attachments)
    except m365.M365Error as e:
        raise MailError(str(e))
