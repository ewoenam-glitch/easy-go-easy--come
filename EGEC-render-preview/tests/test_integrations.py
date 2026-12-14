#!/usr/bin/env python3
"""Checks for the Hubtel SMS, WhatsApp, Google Maps and one-time-code integrations.

Run:  python3 tests/test_integrations.py
Uses its own server process, temp database and FAKE credentials. Nothing is sent to a real phone or API:
the server runs in test mode (EGEC_NOTIFY_MODE=log), which only writes messages to its log.
"""
import http.cookiejar, json, os, re, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import integrations  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="egec-int-"))
FAKE_SECRET = "FAKE-HUBTEL-SECRET-DO-NOT-LEAK-1234"
FAKE_MAPS_KEY = "FAKE-MAPS-KEY-DO-NOT-LEAK-5678"
FAKE_WA_TOKEN = "FAKE-WA-TOKEN-DO-NOT-LEAK-9012"
PASSED = []


def check(cond, label, detail=""):
    if not cond:
        raise AssertionError(f"FAILED: {label} {detail}")
    PASSED.append(label)
    print("  ✔", label)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def unit_checks():
    print("Unit checks (no server)")
    check(integrations.gh_msisdn("0244123456") == "233244123456", "0244… becomes 233244…")
    check(integrations.gh_msisdn("+233 24 412 3456") == "233244123456", "+233 with spaces is normalised")
    check(integrations.gh_msisdn("00233244123456") == "233244123456", "00233… is normalised")
    check(integrations.gh_msisdn("244123456") == "233244123456", "9 digits without a leading 0 are accepted")
    check(integrations.gh_msisdn("12345") is None, "short numbers are rejected")
    check(integrations.gh_msisdn("") is None, "empty number is rejected")
    check(integrations.mask("233244123456") == "23324***456", "phone numbers are masked in logs")

    # .env loader: blank values followed by a comment must stay blank (regression: the comment used to become the value)
    import tempfile as _tf
    envf = Path(_tf.mkdtemp()) / ".env"
    envf.write_text('HUBTEL_SENDER_ID=      # approved sender name\nPASS=abc#notcomment\nQUOTED="a # b"\nPORT=8000  # port\n', encoding="utf-8")
    for k in ("HUBTEL_SENDER_ID", "PASS", "QUOTED", "PORT"):
        os.environ.pop(k, None)
    integrations.load_dotenv(envf)
    check(os.environ.get("HUBTEL_SENDER_ID") == "", "blank value followed by a comment stays blank")
    check(os.environ.get("PASS") == "abc#notcomment", "# inside a value is kept")
    check(os.environ.get("QUOTED") == "a # b", "quoted value keeps its #")
    check(os.environ.get("PORT") == "8000", "trailing comment after a value is removed")

    # live mode with no credentials must fail cleanly, without network access
    os.environ["EGEC_NOTIFY_MODE"] = "live"
    for k in ("HUBTEL_CLIENT_ID", "HUBTEL_CLIENT_SECRET", "HUBTEL_SENDER_ID"):
        os.environ.pop(k, None)
    ok, detail = integrations.send_sms("0244123456", "test")
    check(ok is False and "not configured" in detail, "live SMS without credentials fails cleanly", detail)
    os.environ["EGEC_NOTIFY_MODE"] = "log"
    ok, detail = integrations.send_sms("0244123456", "test")
    check(ok is True and detail == "test mode", "test mode sends nothing and reports success")

    # queue / discard / flush
    sent = []
    integrations._deliver = lambda *a: sent.append(a)
    integrations.queue("0244123456", "one")
    integrations.discard()
    integrations.flush()
    time.sleep(0.2)
    check(sent == [], "discarded messages are never sent")
    integrations.queue("0244123456", "two", "new_order", ("EGEC-1",))
    integrations.flush()
    time.sleep(0.3)
    check(len(sent) == 1 and sent[0][1] == "two", "flush() sends queued messages after commit")

    # OTP: format, expiry, wrong code, single use
    calls = []
    real = integrations.send_sms
    integrations.send_sms = lambda to, text: (calls.append(text), (True, "test"))[1]
    try:
        integrations._otp.clear()
        integrations.otp_request("0244777888")
        code = re.search(r"code: (\d{6})", calls[-1]).group(1)
        try:
            integrations.otp_request("0244777888"); check(False, "second request within a minute is refused")
        except integrations.IntegrationError:
            check(True, "a new code cannot be requested within a minute")
        try:
            integrations.otp_verify("0244777888", "000000" if code != "000000" else "111111")
            check(False, "wrong code is refused")
        except integrations.IntegrationError:
            check(True, "wrong code is refused")
        check(integrations.otp_verify("0244777888", code)["verified"] is True, "right code is accepted")
        try:
            integrations.otp_verify("0244777888", code); check(False, "code cannot be reused")
        except integrations.IntegrationError:
            check(True, "a used code cannot be reused")
    finally:
        integrations.send_sms = real


def server_checks():
    print("Server checks (own process, test mode, fake credentials)")
    port = free_port()
    log_path = TMP / "server.log"
    env = dict(os.environ, EGEC_DB=str(TMP / "t.db"), EGEC_UPLOADS=str(TMP / "uploads"), ADMIN_EMAIL="admin@test.local",
               ADMIN_PASSWORD="Admin-Pass-123", EGEC_RATE_SCALE="50", PORT=str(port), HOST="127.0.0.1", EGEC_DEV="1",
               PAYMENT_MODE="mock", EGEC_NOTIFY_MODE="log", EGEC_NOTIFY_CHANNELS="sms,whatsapp",
               HUBTEL_CLIENT_ID="fake-id", HUBTEL_CLIENT_SECRET=FAKE_SECRET, HUBTEL_SENDER_ID="EGEC",
               GOOGLE_MAPS_API_KEY=FAKE_MAPS_KEY, WHATSAPP_ACCESS_TOKEN=FAKE_WA_TOKEN, WHATSAPP_PHONE_NUMBER_ID="1234")
    env.pop("EGEC_FRAME_ANCESTORS", None)
    logf = open(log_path, "w")
    proc = subprocess.Popen([sys.executable, str(ROOT / "server.py"), "--demo"], env=env, stdout=logf, stderr=subprocess.STDOUT, cwd=ROOT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(base + "/api/health", timeout=1); break
            except Exception:
                time.sleep(0.1)

        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

        def call(method, path, body=None, token=None, anon=False):
            # session cookies are set by /api/auth/register and sent back automatically; anon=True sends none
            data = json.dumps(body).encode() if body is not None else None
            headers = {"Content-Type": "application/json"}
            r = urllib.request.Request(base + path, data=data, method=method, headers=headers)
            op = urllib.request.build_opener() if anon else opener
            try:
                with op.open(r, timeout=30) as resp:
                    return resp.status, resp.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode()

        s, raw = call("GET", "/api/health")
        h = json.loads(raw)
        check(s == 200 and h["notify_mode"] == "log" and h["sms_configured"] is True and h["whatsapp_configured"] is True
              and h["maps_configured"] is True, "health reports configuration as booleans")
        check(FAKE_SECRET not in raw and FAKE_MAPS_KEY not in raw and FAKE_WA_TOKEN not in raw, "health does not leak any secret")

        s, raw = call("GET", "/api/meta")
        check(FAKE_SECRET not in raw and FAKE_WA_TOKEN not in raw, "public /api/meta does not leak HUBTEL or WhatsApp secrets")

        s, raw = call("POST", "/api/auth/register", {"name": "Ama Test", "email": "ama@int.local", "phone": "0241112222",
                                                      "password": "Test-Pass-1", "role": "customer", "terms": True})
        check(s == 201, "customer registered for the OTP check", raw[:120])
        token = None

        s, raw = call("POST", "/api/otp/request", {"phone": "0241112222"}, token)
        check(s == 200 and json.loads(raw).get("sent") is True, "OTP request returns sent=true", raw[:120])
        check("code:" not in raw, "OTP response never contains the code")
        time.sleep(0.5)
        logtxt = log_path.read_text()
        m = re.findall(r"Easy Go Easy Come code: (\d{6})", logtxt)
        check(bool(m), "test mode logs the code for testers")
        s, raw = call("POST", "/api/otp/verify", {"phone": "0241112222", "code": "000001" if m[-1] != "000001" else "000002"}, token)
        check(s == 400, "wrong OTP is refused on the server")
        s, raw = call("POST", "/api/otp/verify", {"phone": "0241112222", "code": m[-1]}, token)
        check(s == 200 and json.loads(raw).get("verified") is True, "right OTP is accepted on the server", raw[:120])

        s, raw = call("POST", "/api/otp/request", {"phone": "12"}, token)
        check(s == 400, "invalid phone number is rejected for OTP")
        s, raw = call("POST", "/api/otp/request", {"phone": "0241112222"}, anon=True)
        check(s == 401, "OTP request needs a signed-in user")

        s, raw = call("GET", "/api/maps/geocode?q=Osu", None, token)
        # the sandbox cannot reach Google, so 503 with a friendly message is the correct result here
        check(s in (200, 503) and FAKE_MAPS_KEY not in raw and "not configured" not in raw,
              "geocode is reachable with the key set; failures are friendly and leak no key", f"HTTP {s}")

        # test mode: a COD order queues a customer SMS, sent after commit
        before = logtxt.count("[TEST MODE] SMS")
        s, raw = call("GET", "/api/products?per_page=2", None, token)
        prods = json.loads(raw).get("products") or json.loads(raw).get("items") or []
        if prods:
            pid = prods[0]["id"]
            call("PUT", f"/api/cart/{pid}", {"qty": 1}, token)
            s, raw = call("POST", "/api/orders", {"customer_name": "Ama Test", "phone": "0241112222", "area": "Osu",
                                                 "lat": 5.556, "lng": -0.183, "delivery_method": "rider",
                                                 "payment_method": "cod"}, token)
            check(s == 201, "COD order placed", raw[:160])
            time.sleep(0.8)
            logtxt = log_path.read_text()
            check(logtxt.count("[TEST MODE] SMS") > before and "is confirmed. Pay GHS" in logtxt,
                  "order confirmation SMS is sent (test mode) after commit")
        before = log_path.read_text().count("[TEST MODE] SMS")
        s, raw = call("POST", "/api/orders", {"customer_name": "Ama Test", "phone": "0241112222", "area": "Osu",
                                             "lat": 5.556, "lng": -0.183, "delivery_method": "rider",
                                             "payment_method": "cod"}, token)
        time.sleep(0.5)
        check(s == 400 and log_path.read_text().count("[TEST MODE] SMS") == before,
              "a rejected order sends no message", f"HTTP {s}")
    finally:
        proc.terminate()
        try: proc.wait(timeout=5)
        except subprocess.TimeoutExpired: proc.kill()
        logf.close()
    leaked = [v for v in (FAKE_SECRET, FAKE_MAPS_KEY, FAKE_WA_TOKEN) if v in log_path.read_text()]
    check(not leaked, "server logs contain no secret values")


def main():
    unit_checks()
    server_checks()
    print(f"\nAll {len(PASSED)} integration checks passed.")


if __name__ == "__main__":
    main()
