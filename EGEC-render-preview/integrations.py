"""Third-party integrations for Easy Go Easy Come (standard library only).

  * Hubtel SMS          - order, vendor and rider messages, and one-time codes
  * WhatsApp Cloud API  - the same events as approved template messages (optional)
  * Google Maps Web API - server-side geocoding and address suggestions

Rules this module follows:
  * Secrets are read from environment variables only. They are never returned to the browser,
    never written to logs, and never placed in a URL (Hubtel uses Basic auth in a header).
  * EGEC_NOTIFY_MODE=log (the default) is TEST MODE: nothing is sent. Each message is written to the
    server log instead, including its text, so test codes can be read there. Never use test mode
    with real customers, and set EGEC_NOTIFY_MODE=live only after the credentials are tested.
  * Messages are queued during a request and sent only after the database commit succeeds, so a
    failed order never sends a text. Sending runs in a background thread and never fails a request.
  * Every outbound call has a timeout and returns a clear error instead of raising into the app.
"""
import base64, hashlib, hmac, json, logging, os, re, secrets, threading, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

log = logging.getLogger("egec.integrations")
HTTP_TIMEOUT = 8  # seconds per outbound call


class IntegrationError(Exception):
    """A user-safe error message. Never includes credentials."""


# ----------------------------------------------------------------- configuration
def env(name, default=""):
    return (os.environ.get(name) or default).strip()


def notify_mode():
    return env("EGEC_NOTIFY_MODE", "log").lower()  # "log" = test mode, "live" = really send


def channels():
    raw = env("EGEC_NOTIFY_CHANNELS", "sms").lower()
    return {c.strip() for c in raw.split(",") if c.strip() in ("sms", "whatsapp")}


def hubtel_configured():
    return all(env(k) for k in ("HUBTEL_CLIENT_ID", "HUBTEL_CLIENT_SECRET", "HUBTEL_SENDER_ID"))


def whatsapp_configured():
    return all(env(k) for k in ("WHATSAPP_ACCESS_TOKEN", "WHATSAPP_PHONE_NUMBER_ID"))


def maps_configured():
    return bool(env("GOOGLE_MAPS_API_KEY"))


def load_dotenv(path=None):
    """Read KEY=VALUE lines from .env. Variables already set in the environment win. Trailing ' # comments' are removed."""
    p = Path(path) if path else Path(__file__).resolve().parent / ".env"
    if not p.is_file():
        return 0
    loaded = 0
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value[:1] in ("'", '"') and value[-1:] == value[:1]:
            value = value[1:-1]
        else:
            # drop '# comment' whether it follows a value or stands alone (a blank value with a comment is blank)
            value = re.sub(r"(^|\s+)#.*$", "", value).strip()
        if key and key not in os.environ:
            os.environ[key] = value
            loaded += 1
    return loaded


# ----------------------------------------------------------------- phone numbers
def gh_msisdn(raw):
    """Ghana mobile number in international form without '+', e.g. 0244123456 -> 233244123456. None if invalid."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("233") and len(digits) == 12:
        return digits
    if digits.startswith("0") and len(digits) == 10:
        return "233" + digits[1:]
    if len(digits) == 9:
        return "233" + digits
    return None


def mask(msisdn):
    return f"{msisdn[:5]}***{msisdn[-3:]}" if msisdn and len(msisdn) > 8 else "***"


# ----------------------------------------------------------------- HTTP
def _http(method, url, headers=None, body=None):
    """Returns (status, parsed_json_or_dict). Raises IntegrationError on network failure. Never logs the URL."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
            raw = r.read()
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read()
        status = e.code
    except (urllib.error.URLError, TimeoutError, OSError):
        raise IntegrationError("The service could not be reached. Please try again.")
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else {}
    except (ValueError, UnicodeDecodeError):
        payload = {"raw": raw[:200].decode("utf-8", "replace")}
    return status, payload


# ----------------------------------------------------------------- Hubtel SMS
HUBTEL_URL = "https://sms.hubtel.com/v1/messages/send"


def send_sms(to_raw, text):
    """Returns (ok, detail). Never raises. Test mode logs the message and sends nothing."""
    msisdn = gh_msisdn(to_raw)
    if not msisdn:
        return False, "invalid phone number"
    if notify_mode() != "live":
        log.info("[TEST MODE] SMS to %s: %s", mask(msisdn), text)
        return True, "test mode"
    if not hubtel_configured():
        return False, "Hubtel is not configured"
    basic = base64.b64encode(f"{env('HUBTEL_CLIENT_ID')}:{env('HUBTEL_CLIENT_SECRET')}".encode("utf-8")).decode("ascii")
    try:
        status, body = _http("POST", HUBTEL_URL, headers={"Authorization": "Basic " + basic},
                             body={"From": env("HUBTEL_SENDER_ID")[:11], "To": msisdn, "Content": text[:480]})
    except IntegrationError as e:
        return False, str(e)
    if 200 <= status < 300 and body.get("status") == 0:
        return True, body.get("messageId") or "sent"
    return False, str(body.get("statusDescription") or body.get("error") or f"HTTP {status}")[:200]


# ----------------------------------------------------------------- WhatsApp Cloud API
def send_whatsapp_template(to_raw, template_name, params):
    """Sends an approved template. Business-initiated WhatsApp messages must use a template. Never raises."""
    msisdn = gh_msisdn(to_raw)
    if not msisdn:
        return False, "invalid phone number"
    if not template_name:
        return False, "no approved template configured"
    if notify_mode() != "live":
        log.info("[TEST MODE] WhatsApp template %s to %s: %s", template_name, mask(msisdn), list(params))
        return True, "test mode"
    if not whatsapp_configured():
        return False, "WhatsApp is not configured"
    version = env("WHATSAPP_API_VERSION", "v21.0")
    url = f"https://graph.facebook.com/{version}/{env('WHATSAPP_PHONE_NUMBER_ID')}/messages"
    body = {"messaging_product": "whatsapp", "to": msisdn, "type": "template",
            "template": {"name": template_name, "language": {"code": env("WHATSAPP_TEMPLATE_LANGUAGE", "en")},
                         "components": [{"type": "body", "parameters": [{"type": "text", "text": str(p)[:200]} for p in params]}]}}
    try:
        status, resp = _http("POST", url, headers={"Authorization": "Bearer " + env("WHATSAPP_ACCESS_TOKEN")}, body=body)
    except IntegrationError as e:
        return False, str(e)
    if 200 <= status < 300 and resp.get("messages"):
        return True, "sent"
    return False, str((resp.get("error") or {}).get("message") or f"HTTP {status}")[:200]


# ----------------------------------------------------------------- queued delivery
_pending = threading.local()


def queue(phone, text, wa_key=None, wa_params=()):
    """Queue a message for a phone number. Sent by flush() after a successful commit."""
    if not phone:
        return
    items = getattr(_pending, "items", None)
    if items is None:
        items = _pending.items = []
    items.append((phone, text, wa_key, tuple(wa_params)))


def discard():
    """Drop queued messages (the request failed)."""
    _pending.items = []


def flush():
    """Send queued messages after a successful commit. Each send runs in its own daemon thread."""
    items = getattr(_pending, "items", None) or []
    _pending.items = []
    for phone, text, wa_key, params in items:
        threading.Thread(target=_deliver, args=(phone, text, wa_key, params), daemon=True).start()


def _deliver(phone, text, wa_key, params):
    chans = channels()
    if "sms" in chans:
        ok, detail = send_sms(phone, text)
        _report("SMS", phone, ok, detail)
    if "whatsapp" in chans and wa_key:
        name = env(f"WHATSAPP_TEMPLATE_{wa_key.upper()}")
        if name:
            ok, detail = send_whatsapp_template(phone, name, params)
            _report("WhatsApp", phone, ok, detail)


def _report(channel, phone, ok, detail):
    msisdn = gh_msisdn(phone) or "?"
    if ok:
        log.info("%s delivered to %s (%s)", channel, mask(msisdn), detail)
    else:
        log.warning("%s NOT sent to %s: %s", channel, mask(msisdn), detail)


# ----------------------------------------------------------------- one-time codes (customer phone check)
OTP_TTL = 300             # seconds a code stays valid
OTP_RESEND_WAIT = 60      # seconds before a new code may be requested for the same number
OTP_MAX_TRIES = 5         # wrong attempts before the code is discarded
_otp_lock = threading.Lock()
_otp = {}                 # msisdn -> {"hash", "salt", "expires", "tries", "sent"}; in memory, single server process


def _otp_hash(code, salt):
    return hmac.new(salt, code.encode("utf-8"), hashlib.sha256).hexdigest()


def otp_request(phone_raw):
    """Create a 6-digit code and send it by SMS. The code is never returned to the caller."""
    msisdn = gh_msisdn(phone_raw)
    if not msisdn:
        raise IntegrationError("Enter a valid Ghana mobile number, for example 0244123456.")
    now = time.time()
    with _otp_lock:
        prev = _otp.get(msisdn)
        if prev and now - prev["sent"] < OTP_RESEND_WAIT:
            raise IntegrationError("Please wait a minute before requesting another code.")
        code = f"{secrets.randbelow(1000000):06d}"
        salt = secrets.token_bytes(16)
        _otp[msisdn] = {"hash": _otp_hash(code, salt), "salt": salt, "expires": now + OTP_TTL, "tries": 0, "sent": now}
    ok, detail = send_sms(msisdn, f"Easy Go Easy Come code: {code}. It expires in 5 minutes. Do not share it with anyone.")
    if not ok:
        with _otp_lock:
            _otp.pop(msisdn, None)
        log.warning("OTP not sent to %s: %s", mask(msisdn), detail)
        raise IntegrationError("We could not send the code. Please try again shortly.")
    return {"sent": True, "expires_in": OTP_TTL}


def otp_verify(phone_raw, code):
    """Check a code. Returns the verified number on success. Wrong or expired codes raise IntegrationError."""
    msisdn = gh_msisdn(phone_raw)
    if not msisdn:
        raise IntegrationError("Enter a valid Ghana mobile number.")
    now = time.time()
    with _otp_lock:
        entry = _otp.get(msisdn)
        if not entry or now > entry["expires"]:
            _otp.pop(msisdn, None)
            raise IntegrationError("That code has expired. Request a new one.")
        if entry["tries"] >= OTP_MAX_TRIES:
            _otp.pop(msisdn, None)
            raise IntegrationError("Too many wrong attempts. Request a new code.")
        entry["tries"] += 1
        if not hmac.compare_digest(entry["hash"], _otp_hash(str(code or "").strip(), entry["salt"])):
            raise IntegrationError("That code is not right. Check the SMS and try again.")
        _otp.pop(msisdn, None)
    return {"verified": True, "phone_last3": msisdn[-3:]}


# ----------------------------------------------------------------- Google Maps Web Services (server side only)
def _maps_get(path, params):
    if not maps_configured():
        raise IntegrationError("Maps is not configured yet. Ask the site administrator to add the Google Maps key.")
    query = urllib.parse.urlencode({**params, "key": env("GOOGLE_MAPS_API_KEY")})
    try:
        status, body = _http("GET", f"https://maps.googleapis.com/maps/api/{path}?{query}")
    except IntegrationError as e:
        raise IntegrationError(str(e))
    state = body.get("status")
    if state == "ZERO_RESULTS":
        return []
    if status != 200 or state != "OK":
        log.warning("Google Maps %s returned status %s", path.split("/")[0], state or status)
        raise IntegrationError("Maps could not find that place right now. Try again or use the map.")
    return body


def geocode(query):
    """Address text -> up to 5 places in Ghana."""
    body = _maps_get("geocode/json", {"address": query[:200], "components": "country:GH"})
    if not body:
        return []
    return [{"address": r.get("formatted_address", ""), "lat": r["geometry"]["location"]["lat"],
             "lng": r["geometry"]["location"]["lng"]} for r in body.get("results", [])[:5]]


def place_suggestions(query):
    """Partial text -> up to 5 address suggestions in Ghana (Places Autocomplete)."""
    body = _maps_get("place/autocomplete/json", {"input": query[:120], "components": "country:gh"})
    if not body:
        return []
    return [{"description": p.get("description", ""), "place_id": p.get("place_id", "")} for p in body.get("predictions", [])[:5]]
