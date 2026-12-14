"""Send email through Microsoft 365 (Exchange Online) with Microsoft Graph.

Microsoft is turning off password-based SMTP for Microsoft 365, so this uses a
proper Microsoft sign-in (OAuth) instead:

  1. Once, an admin registers an app in the Microsoft Entra admin center and
     pastes its Application (client) ID into Settings → company → Email.
  2. Click "Connect Microsoft 365": the CRM shows a short code; sign in at
     microsoft.com/devicelogin with the company mailbox and enter the code.
  3. The CRM keeps a refresh token (in its own database) and sends mail as that
     mailbox. Sent emails land in that mailbox's Sent Items.
"""
import base64
import threading
import time

AUTHORITY = "https://login.microsoftonline.com/organizations"
SCOPES = ["Mail.Send"]
GRAPH_SEND = "https://graph.microsoft.com/v1.0/me/sendMail"

# company_id -> {"flow": dict, "result": dict|None, "app": msal app, "cache": cache, "started": ts}
_pending = {}
_lock = threading.Lock()


class M365Error(Exception):
    pass


def _msal():
    try:
        import msal
    except ImportError:  # pragma: no cover - installed via requirements.txt
        raise M365Error("The Microsoft sign-in component isn't installed. Close the CRM and start it again "
                        "so it can finish updating.")
    return msal


def _client(company, cache=None):
    msal = _msal()
    if not company.ms_client_id:
        raise M365Error("Add the Application (client) ID in Settings first.")
    if cache is None:
        cache = msal.SerializableTokenCache()
        if company.ms_token_cache:
            cache.deserialize(company.ms_token_cache)
    app = msal.PublicClientApplication(company.ms_client_id.strip(), authority=AUTHORITY, token_cache=cache)
    return app, cache


def is_connected(company):
    return bool(company.ms_client_id and company.ms_token_cache and company.ms_account)


# ---------------------------------------------------------------- connect (device code)
def start_connect(company):
    """Begin sign-in. Returns {"user_code", "verification_uri", "message"}."""
    app, cache = _client(company)
    flow = app.initiate_device_flow(scopes=SCOPES)
    if "user_code" not in flow:
        raise M365Error(_explain(flow))
    entry = {"flow": flow, "result": None, "app": app, "cache": cache, "started": time.time()}

    def wait():
        try:
            entry["result"] = app.acquire_token_by_device_flow(flow)
        except Exception as e:  # network errors etc.
            entry["result"] = {"error": "exception", "error_description": str(e)}

    with _lock:
        _pending[company.id] = entry
    threading.Thread(target=wait, daemon=True).start()
    return {"user_code": flow["user_code"], "verification_uri": flow.get("verification_uri"),
            "message": flow.get("message"), "expires_in": flow.get("expires_in", 900)}


def pending_code(company_id):
    entry = _pending.get(company_id)
    if not entry:
        return None
    f = entry["flow"]
    return {"user_code": f["user_code"], "verification_uri": f.get("verification_uri"),
            "expires_at": f.get("expires_at")}


def check_connect(company):
    """Returns "waiting", "connected", or raises M365Error. Saves the token on success."""
    entry = _pending.get(company.id)
    if not entry:
        return "connected" if is_connected(company) else "none"
    result = entry["result"]
    if result is None:
        return "waiting"
    with _lock:
        _pending.pop(company.id, None)
    if "access_token" not in result:
        raise M365Error(_explain(result))
    claims = result.get("id_token_claims") or {}
    company.ms_account = claims.get("preferred_username") or claims.get("email") or "Microsoft 365 account"
    company.ms_token_cache = entry["cache"].serialize()
    return "connected"


def cancel_connect(company_id):
    with _lock:
        _pending.pop(company_id, None)


def disconnect(company):
    company.ms_token_cache = None
    company.ms_account = None


# ---------------------------------------------------------------- send
def _access_token(company):
    app, cache = _client(company)
    accounts = app.get_accounts(username=company.ms_account) or app.get_accounts()
    result = app.acquire_token_silent(SCOPES, account=accounts[0]) if accounts else None
    if not result or "access_token" not in result:
        raise M365Error("The Microsoft 365 sign-in has expired. Go to Settings → "
                        f"{company.name} → Email and click Connect Microsoft 365 again.")
    if cache.has_state_changed:
        company.ms_token_cache = cache.serialize()  # caller commits
    return result["access_token"]


def _recips(addrs):
    return [{"emailAddress": {"address": a}} for a in addrs]


def send(company, to_list, cc_list, subject, body, attachments=()):
    import requests

    token = _access_token(company)
    message = {
        "subject": subject,
        "body": {"contentType": "Text", "content": body},
        "toRecipients": _recips(to_list),
        "attachments": [
            {"@odata.type": "#microsoft.graph.fileAttachment", "name": name, "contentType": mime,
             "contentBytes": base64.b64encode(data).decode()}
            for name, data, mime in attachments
        ],
    }
    if cc_list:
        message["ccRecipients"] = _recips(cc_list)
    try:
        r = requests.post(GRAPH_SEND, json={"message": message, "saveToSentItems": True},
                          headers={"Authorization": f"Bearer {token}"}, timeout=60)
    except requests.RequestException as e:
        raise M365Error(f"Couldn't reach Microsoft 365: {e}")
    if r.status_code == 202:
        return
    try:
        err = r.json().get("error", {})
        detail = err.get("message") or err.get("code") or r.text
    except ValueError:
        detail = r.text
    if r.status_code in (401, 403):
        raise M365Error("Microsoft 365 refused to send the email. Make sure the app has the Mail.Send "
                        f"permission, then reconnect in Settings. ({detail})")
    raise M365Error(f"Microsoft 365 couldn't send the email: {detail}")


def _explain(result):
    code = (result or {}).get("error", "")
    desc = (result or {}).get("error_description", "") or ""
    first = desc.splitlines()[0] if desc else code
    if code == "authorization_declined":
        return "Sign-in was cancelled."
    if code in ("expired_token", "code_expired") or "expired" in desc.lower():
        return "The sign-in code expired. Click Connect Microsoft 365 to get a new one."
    if "AADSTS7000218" in desc or "public client" in desc.lower():
        return ("In the app registration, turn on “Allow public client flows” (Authentication page), "
                "then try again.")
    if "AADSTS700016" in desc or "not found in the directory" in desc:
        return "Microsoft doesn't recognize that Application (client) ID. Check that it was copied correctly."
    if "AADSTS65001" in desc or "consent" in desc.lower():
        return ("The app needs permission to send mail. In the app registration, add the Microsoft Graph "
                "Mail.Send permission and click “Grant admin consent”, then try again.")
    return f"Microsoft sign-in failed: {first}"
