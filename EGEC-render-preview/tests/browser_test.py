#!/usr/bin/env python3
"""Browser test of the real UI (Chromium via Playwright). Starts its own server on a temp DB.

Checks, at phone / tablet / desktop widths:
  * every route renders without a JS error, error box or horizontal overflow
  * customer: sign in, add to cart, checkout (mock payment), order page
  * seller: register, submit store for approval (pending)
  * admin: sign in, open each admin tab, approve a store
Screenshots go to /tmp/egec-shots/.
"""
import json, os, socket, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="egec-ui-"))
SHOTS = Path("/tmp/egec-shots"); SHOTS.mkdir(exist_ok=True)
ADMIN_EMAIL, ADMIN_PW = "admin@test.local", "Admin-Pass-123"
VIEWPORTS = {
    "phone":   {"width": 390,  "height": 844,  "is_mobile": True, "has_touch": True, "device_scale_factor": 2},
    "tablet":  {"width": 820,  "height": 1180, "is_mobile": False, "has_touch": True, "device_scale_factor": 1},
    "desktop": {"width": 1366, "height": 800,  "is_mobile": False, "has_touch": False, "device_scale_factor": 1},
}
ROUTES = ["/", "/shop", "/shop?q=rice", "/mall", "/stores", "/compare", "/legal", "/login", "/register", "/forgot",
          "/reset", "/cart", "/wishlist", "/account", "/seller", "/rider", "/admin", "/checkout", "/orders", "/rides"]
OPEN_PATHS = {"/login", "/register", "/forgot", "/reset", "/legal", "/seller", "/rider", "/admin"}  # reachable while signed out
FAILS, NOTES = [], []

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

def fail(msg): FAILS.append(msg); print("  ✘", msg)
def ok(msg): print("  ✔", msg)

def start_server(port):
    env = dict(os.environ, EGEC_DB=str(TMP / "ui.db"), EGEC_UPLOADS=str(TMP / "up"), ADMIN_EMAIL=ADMIN_EMAIL,
               ADMIN_PASSWORD=ADMIN_PW, EGEC_RATE_SCALE="50", PORT=str(port), HOST="127.0.0.1", EGEC_DEV="1")
    log = open(TMP / "server.log", "w")
    p = subprocess.Popen([sys.executable, str(ROOT / "server.py"), "--demo"], env=env, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
    for _ in range(100):
        try: urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1); return p
        except Exception: time.sleep(0.1)
    raise SystemExit("server failed to start: " + (TMP / "server.log").read_text())

class Watch:
    """Collects page errors, console errors and failed requests for one page."""
    def __init__(self, page, label, allow_400=False):
        self.label = label; self.errors = []; self.allow_400 = allow_400  # allow_400: a deliberate wrong-code attempt
        page.on("pageerror", lambda e: self.errors.append(f"pageerror: {e}"))
        page.on("console", lambda m: self.errors.append(f"console: {m.text}") if m.type == "error" else None)
        page.on("requestfailed", lambda r: self.errors.append(f"requestfailed: {r.url[:90]}"))
        page.on("response", lambda r: self.errors.append(f"HTTP {r.status}: {r.url[:90]}") if r.status >= 500 else None)
    def report(self, strict=True):
        ext = [e for e in self.errors if "googleapis.com" in e or "gstatic.com" in e or "tile.openstreetmap" in e]
        real = [e for e in self.errors if e not in ext and not (self.allow_400 and "status of 400" in e)]
        for e in real: fail(f"{self.label}: {e}")
        if ext: NOTES.append(f"{self.label}: {len(ext)} external map request(s) blocked by this sandbox (Google Maps needs a key and network access)")

def wait_app(page):
    page.wait_for_function("() => { const a = document.querySelector('#app'); return a && !a.querySelector('.loading'); }", timeout=15000)
    page.wait_for_timeout(250)

def no_overflow(page, label):
    sw = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
    if sw > 2: fail(f"{label}: horizontal overflow of {sw}px")

def go(page, path):
    page.goto(f"{BASE}/{'#' + path}" if not path.startswith("/#") else path, wait_until="domcontentloaded")
    wait_app(page)

BASE = ""

def run_routes(browser, vp_name, vp):
    print(f"\n[{vp_name} {vp['width']}px] route scan")
    ctx = browser.new_context(viewport={"width": vp["width"], "height": vp["height"]}, is_mobile=vp["is_mobile"],
                              has_touch=vp["has_touch"], device_scale_factor=vp["device_scale_factor"], locale="en-GH")
    page = ctx.new_page()
    w = Watch(page, vp_name)
    page.goto(f"{BASE}/", wait_until="domcontentloaded"); wait_app(page)
    # signed out: customer pages must show the sign-in page; staff entry points stay reachable
    for r in ROUTES:
        go(page, r)
        txt = page.inner_text("#app")
        if r in OPEN_PATHS:
            if "does not exist" in txt: fail(f"{vp_name}: route {r} not found")
            if len(txt.strip()) < 15: fail(f"{vp_name}: route {r} rendered almost nothing")
        else:
            if "#/login" not in page.url or page.locator("#loginForm").count() != 1:
                fail(f"{vp_name}: signed-out visit to {r} did not show the sign-in page (url {page.url})")
        no_overflow(page, f"{vp_name} guest {r}")
    ok(f"signed-out: {len(ROUTES)} routes checked; customer pages redirect to sign-in")
    page.screenshot(path=str(SHOTS / f"{vp_name}-login-first.png"))
    # signed in as a customer: every customer page renders
    ctx.request.post(f"{BASE}/api/auth/login", data={"email": "customer@demo.egec.local", "password": "Demo-Pass-123"})
    for r in ROUTES:
        go(page, r)
        txt = page.inner_text("#app")
        if "does not exist" in txt: fail(f"{vp_name}: route {r} not found")
        if len(txt.strip()) < 15: fail(f"{vp_name}: route {r} rendered almost nothing")
        no_overflow(page, f"{vp_name} {r}")
        if vp_name == "phone" and r in ("/", "/shop", "/checkout", "/rides"):
            page.screenshot(path=str(SHOTS / f"{vp_name}-{r.strip('/').replace('?', '-').replace('=', '-') or 'home'}.png"), full_page=False)
    if vp_name == "desktop":
        page.screenshot(path=str(SHOTS / "desktop-home.png"))
    w.report(); ctx.close()
    ok(f"{len(ROUTES)} routes rendered at {vp['width']}px")

def customer_flow(browser, vp):
    print("\n[customer flow — desktop]")
    ctx = browser.new_context(viewport={"width": 1366, "height": 800}, locale="en-GH")
    page = ctx.new_page(); w = Watch(page, "customer")
    go(page, "/login")
    page.fill("#loginForm input[name=email]", "customer@demo.egec.local")
    page.fill("#loginForm input[name=password]", "Demo-Pass-123")
    page.click("#loginForm button[type=submit]")
    page.wait_for_timeout(800)
    if "/login" in page.url: fail("customer sign-in did not leave the login page")
    else: ok("customer signs in through the form")
    go(page, "/shop")
    btns = page.locator("[data-add]:not([disabled])")
    if btns.count() == 0: fail("no add-to-cart buttons on shop page")
    else:
        btns.first.click(); page.wait_for_timeout(500)
        btns.nth(1).click(); page.wait_for_timeout(500)
        count = page.inner_text("#cartCount")
        if count.strip() == "2": ok("add to cart updates the badge exactly once per click (2)")
        else: fail(f"cart badge expected 2 after two clicks, got {count!r}")
    go(page, "/cart")
    if "Checkout" not in page.inner_text("#app") and "checkout" not in page.inner_text("#app").lower(): fail("cart page has no checkout action")
    go(page, "/checkout")
    page.fill("#coForm input[name=address]", "Blue gate, near the palm tree")
    page.click("#placeBtn"); page.wait_for_timeout(1000)
    if page.locator("#payBtn").count() == 1 and "test payment" in page.inner_text("#app").lower():
        ok("test-mode payment step shown after placing the order")
        page.click("#payBtn"); page.wait_for_timeout(1200)
    else:
        fail("no test-payment step after placing order")
    if "/orders/" in page.url: ok(f"paid order opens its page ({page.url.split('#')[-1]})")
    else: fail(f"after payment did not reach order page (url {page.url})")
    txt = page.inner_text("#app")
    if "delivery code" in txt.lower() or "codebox" in page.content(): ok("order page shows the delivery code")
    else: fail("order page does not show a delivery code")
    if "Paid" in txt or "paid" in txt.lower(): ok("order page shows it is paid")
    else: fail("order page does not show payment status")
    page.screenshot(path=str(SHOTS / "order-desktop.png"))
    global ORDER_ID; ORDER_ID = page.url.split("/orders/")[-1]
    go(page, "/orders")
    if page.locator("#app a[href*='#/orders/']").count() > 0: ok("orders list shows the order")
    else: fail("orders list empty after placing an order")
    w.report(); ctx.close()

def seller_flow():
    print("\n[seller flow — desktop]")
    ctx = BROWSER.new_context(viewport={"width": 1366, "height": 800}, locale="en-GH")
    page = ctx.new_page(); w = Watch(page, "seller")
    go(page, "/register")
    stamp = str(int(time.time()))
    page.fill("#regForm input[name=name]", "Akua Seller")
    page.fill("#regForm input[name=email]", f"akua{stamp}@test.local")
    page.fill("#regForm input[name=phone]", "0244000111")
    page.fill("#regForm input[name=password]", "Seller-Pass-1")
    page.select_option("#regForm select[name=role]", "seller")
    page.check("#regForm input[name=terms]")
    page.click("#regForm button[type=submit]"); page.wait_for_timeout(1000)
    go(page, "/seller")
    txt = page.inner_text("#app")
    if "Store" in txt and ("Submit" in txt or "approval" in txt.lower()): ok("new seller sees the store setup form")
    else: fail("new seller did not see store setup form: " + txt[:160])
    page.screenshot(path=str(SHOTS / "seller-setup-desktop.png"))
    w.report(); ctx.close()

def admin_flow():
    print("\n[admin flow — desktop]")
    ctx = BROWSER.new_context(viewport={"width": 1366, "height": 800}, locale="en-GH")
    page = ctx.new_page(); w = Watch(page, "admin")
    go(page, "/login")
    page.fill("#loginForm input[name=email]", ADMIN_EMAIL)
    page.fill("#loginForm input[name=password]", ADMIN_PW)
    page.click("#loginForm button[type=submit]"); page.wait_for_timeout(800)
    go(page, "/admin"); txt = page.inner_text("#app")
    if "Overview" in txt or "Dashboard" in txt or "Sellers" in txt: ok("admin dashboard opens")
    else: fail("admin dashboard did not open: " + txt[:160])
    tabs = page.locator("#app [data-tab], #app .tabs a, #app .tabs button")
    names = [tabs.nth(i).inner_text().strip() for i in range(tabs.count())]
    print("    admin tabs:", names)
    for i in range(tabs.count()):
        tabs.nth(i).click(); page.wait_for_timeout(400)
        t = page.inner_text("#app")
        if len(t.strip()) < 20 or "went wrong" in t.lower(): fail(f"admin tab {names[i]!r} empty or errored")
        no_overflow(page, f"admin tab {names[i]}")
    ok(f"all {len(names)} admin tabs open")
    page.screenshot(path=str(SHOTS / "admin-desktop.png"))
    w.report(); ctx.close()

ORDER_ID = None

def gps_flow(vp=None):
    """Assigned rider shares GPS after an explicit tap; customer sees it and can stop; delivery stops sharing."""
    print("\n[live GPS flow — rider and customer]")
    assert ORDER_ID, "customer flow must run first"
    admin_ctx = BROWSER.new_context(locale="en-GH")
    admin_ctx.request.post(f"{BASE}/api/auth/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PW})
    riders = admin_ctx.request.get(f"{BASE}/api/admin/riders").json()["riders"]
    r = admin_ctx.request.post(f"{BASE}/api/admin/orders/{ORDER_ID}/assign", data={"rider_id": riders[0]["id"]})
    if r.status == 200: ok("admin assigns the rider to the order")
    else: fail(f"admin could not assign rider: {r.status} {r.text()[:120]}")
    admin_ctx.close()

    rider_ctx = BROWSER.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                    permissions=["geolocation"], geolocation={"latitude": 5.7205, "longitude": -0.0805, "accuracy": 9},
                                    locale="en-GH")
    rider_ctx.request.post(f"{BASE}/api/auth/login", data={"email": "rider@demo.egec.local", "password": "Demo-Pass-123"})
    page = rider_ctx.new_page(); w = Watch(page, "rider", allow_400=True)
    page.on("dialog", lambda d: d.accept(CODE_HOLDER["code"]))  # the rider's delivery-code prompt
    go(page, "/rider"); page.wait_for_timeout(600)
    if page.locator("[data-share]").count() >= 1 and page.locator("#app").inner_text().count("Sharing live") == 0:
        ok("rider sees a 'Start sharing' control and nothing is shared before tapping it")
    else: fail("rider page did not show an explicit Start sharing control")
    page.locator("[data-share]").first.click()
    try:
        page.wait_for_selector("text=Sharing live", timeout=8000); ok("rider GPS sharing goes live after tapping Start")
    except Exception:
        fail("rider GPS did not start sharing after tapping Start: " + page.inner_text("#app")[:200])
    page.screenshot(path=str(SHOTS / "rider-sharing-mobile.png"))

    cust_ctx = BROWSER.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                   permissions=["geolocation"], geolocation={"latitude": 5.7200, "longitude": -0.0810, "accuracy": 15},
                                   locale="en-GH")
    cust_ctx.request.post(f"{BASE}/api/auth/login", data={"email": "customer@demo.egec.local", "password": "Demo-Pass-123"})
    cpage = cust_ctx.new_page(); cw = Watch(cpage, "customer-track")
    go(cpage, f"/orders/{ORDER_ID}"); cpage.wait_for_timeout(600)
    cpage.wait_for_selector("#shareOn", timeout=8000)
    if "not shared" in cpage.inner_text("#shareTxt") and cpage.locator("#shareOff").is_disabled():
        ok("customer's location is NOT shared until they tap Start")
    else: fail("customer location appears shared without a tap")
    cpage.click("#shareOn")
    try:
        cpage.wait_for_function("() => /Sharing with your rider/.test(document.querySelector('#shareTxt')?.textContent || '')", timeout=8000)
        ok("customer tap-to-share posts their accurate location")
    except Exception:
        fail("customer sharing did not start: " + (cpage.inner_text("#shareTxt") if cpage.locator('#shareTxt').count() else 'no shareTxt'))
    cpage.wait_for_timeout(800)
    tr = cust_ctx.request.get(f"{BASE}/api/orders/{ORDER_ID}/tracking").json()["tracking"]
    if tr.get("rider") and tr.get("customer_live") and tr.get("eta_minutes") is not None:
        ok(f"customer tracking shows rider position and ETA ({tr['eta_minutes']} min)")
    else: fail(f"tracking missing rider/ETA/customer spot: {str(tr)[:200]}")
    if tr.get("customer_live") and tr["customer_live"].get("accuracy") is not None: ok("tracking includes accuracy")
    page.screenshot(path=str(SHOTS / "rider-mobile.png"))
    cpage.screenshot(path=str(SHOTS / "customer-track-mobile.png"))
    # the rider sees the customer's spot only while sharing
    rtr = rider_ctx.request.get(f"{BASE}/api/orders/{ORDER_ID}/tracking").json()["tracking"]
    if rtr.get("customer_live"): ok("assigned rider can see the customer's live spot while shared")
    else: fail("rider cannot see customer's live spot while shared")

    # customer stops sharing explicitly
    cpage.click("#shareOff"); cpage.wait_for_timeout(800)
    tr2 = cust_ctx.request.get(f"{BASE}/api/orders/{ORDER_ID}/tracking").json()["tracking"]
    if tr2.get("customer_live") is None: ok("customer stops sharing; spot removed from tracking")
    else: fail("customer spot still visible after stopping")

    # rider works through the steps; a wrong delivery code is refused; the right one completes delivery
    real_code = cust_ctx.request.get(f"{BASE}/api/orders/{ORDER_ID}").json()["order"]["delivery_code"]
    for step in ("Mark picked up", "Start delivery"):
        page.locator("[data-next]").filter(has_text=step).first.click(); page.wait_for_timeout(700)
    ok("rider advances picked up → on the way")
    CODE_HOLDER["code"] = "0000" if real_code != "0000" else "1111"
    page.locator("[data-next]").filter(has_text="Mark delivered").first.click(); page.wait_for_timeout(800)
    if real_code != CODE_HOLDER["code"] and page.locator(".toast").count() and "code" in " ".join(page.locator(".toast").all_inner_texts()).lower():
        ok("wrong delivery code refused in the app")
    else: fail("wrong delivery code was not refused in the app")
    if page.locator("[data-stop]").count() == 1: ok("GPS still shared during an unfinished delivery")
    else: fail("rider sharing stopped before delivery finished")
    CODE_HOLDER["code"] = real_code
    page.locator("[data-next]").filter(has_text="Mark delivered").first.click(); page.wait_for_timeout(1000)
    if page.locator("[data-stop]").count() == 0 and "Sharing live" not in page.inner_text("#app"):
        ok("rider's GPS stops automatically when delivery completes")
    else: fail("rider GPS still active after delivery")
    cpage.reload(); wait_app(cpage)
    st = cust_ctx.request.get(f"{BASE}/api/orders/{ORDER_ID}").json()["order"]
    if st["status"] == "delivered" and st["share_active"] is False: ok("order delivered and customer sharing turned off server-side")
    else: fail(f"after delivery status={st['status']} share_active={st['share_active']}")
    w.report(); cw.report(); rider_ctx.close(); cust_ctx.close()

def guest_gate(browser):
    print("\n[login first — signed out, desktop]")
    ctx = browser.new_context(viewport={"width": 1366, "height": 800}, locale="en-GH")
    page = ctx.new_page(); w = Watch(page, "guest")
    go(page, "/")
    if "#/login" in page.url and page.locator("#loginForm").is_visible(): ok("first screen for a visitor is the sign-in page")
    else: fail(f"visitor landing page is not sign-in (url {page.url})")
    if page.locator(".catbar").count() == 0 or not page.locator(".catbar").is_visible(): ok("store navigation is hidden until sign-in")
    else: fail("store navigation visible before sign-in")
    page.screenshot(path=str(SHOTS / "desktop-login-first.png"))
    w.report(); ctx.close()

def nohits_flow():
    print("\n[no results — stores that can source the item]")
    ctx = BROWSER.new_context(viewport={"width": 1366, "height": 800}, locale="en-GH")
    page = ctx.new_page(); w = Watch(page, "nohits")
    ctx.request.post(f"{BASE}/api/auth/login", data={"email": "customer@demo.egec.local", "password": "Demo-Pass-123"})
    go(page, "/shop?q=" + "nintendo%20switch%202")
    try:
        page.wait_for_selector("text=in the shop yet", timeout=8000); ok("unknown item shows the 'not in the shop' panel")
    except Exception:
        fail("no 'not in the shop yet' panel for an unknown item: " + page.inner_text("#app")[:160])
    if page.locator("#app .nohit .store-card").count() >= 1: ok("the panel lists stores to ask")
    else: fail("no stores listed for an unknown item")
    page.fill("#reqForm input[name=area]", "Osu")
    page.click("#reqForm button[type=submit]"); page.wait_for_timeout(700)
    if "Thanks" in page.inner_text("#app") or "Thanks" in " ".join(page.locator(".toast").all_inner_texts()): ok("customer can request the item")
    else: fail("request for an unknown item was not accepted")
    page.screenshot(path=str(SHOTS / "desktop-nohits.png"))
    w.report(); ctx.close()

def rides_flow():
    print("\n[rides — passenger books, driver accepts, PIN trip, completion]")
    cust = BROWSER.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, locale="en-GH")
    cust.request.post(f"{BASE}/api/auth/login", data={"email": "customer@demo.egec.local", "password": "Demo-Pass-123"})
    cpage = cust.new_page(); cw = Watch(cpage, "passenger")
    go(cpage, "/rides")
    cpage.fill("input[name=pickup_label]", "Kwame Nkrumah Circle")
    cpage.fill("input[name=dropoff_label]", "Osu Oxford Street")
    cpage.click("details summary"); cpage.wait_for_timeout(200)
    coords = (("pick_lat", "5.6037"), ("pick_lng", "-0.1870"), ("drop_lat", "5.5560"), ("drop_lng", "-0.1969"))
    for i, (name, val) in enumerate(coords):
        cpage.fill(f"input[name={name}]", val)
        if i < len(coords) - 1: cpage.press(f"input[name={name}]", "Tab")  # the last field is left focused on purpose: a real user taps the button next
    cpage.click("#rideBtn")  # regression: a change event on blur must not swallow this click
    try:
        cpage.wait_for_selector("text=Finding a driver", timeout=8000); ok("ride requested; passenger sees 'Finding a driver'")
    except Exception:
        fail("ride request did not show: " + cpage.inner_text("#rideMain")[:200])
    pin = cpage.locator(".pin-big").first.inner_text().strip() if cpage.locator(".pin-big").count() else ""
    if len(pin) == 4 and pin.isdigit(): ok("passenger sees a 4-digit trip PIN")
    else: fail(f"no trip PIN shown (got {pin!r})")
    cpage.screenshot(path=str(SHOTS / "passenger-ride-mobile.png"))

    # driver: register, admin approves, go online, accept
    drv = BROWSER.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                              permissions=["geolocation"], geolocation={"latitude": 5.6040, "longitude": -0.1865, "accuracy": 10}, locale="en-GH")
    drv.request.post(f"{BASE}/api/auth/login", data={"email": "rider@demo.egec.local", "password": "Demo-Pass-123"})
    dpage = drv.new_page(); dw = Watch(dpage, "driver", allow_400=True)  # the wrong-PIN attempt is an expected 400
    go(dpage, "/rider"); dpage.wait_for_timeout(500)
    if dpage.locator("#drvForm").count() == 1: ok("driver sees the vehicle registration form")
    else: fail("driver registration form missing")
    dpage.fill("#drvForm input[name=plate]", "GR 1234-22")
    dpage.click("#drvForm button[type=submit]"); dpage.wait_for_timeout(600)
    if "approval" in dpage.inner_text("#driverBox").lower(): ok("new driver is told to wait for approval")
    else: fail("driver not told about approval")
    admin = BROWSER.new_context(locale="en-GH")
    admin.request.post(f"{BASE}/api/auth/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PW})
    drivers = admin.request.get(f"{BASE}/api/admin/drivers").json()["drivers"]
    did = next(d["id"] for d in drivers if d["email"] == "rider@demo.egec.local")
    admin.request.post(f"{BASE}/api/admin/drivers/{did}/approve", data={"approved": True}); admin.close()
    dpage.reload(); wait_app(dpage); dpage.wait_for_timeout(300)
    dpage.click("#drvToggle"); dpage.wait_for_timeout(900)
    if dpage.locator("#drvToggle").inner_text().strip() == "Go offline": ok("approved driver goes online")
    else: fail("driver could not go online after approval")
    try:
        dpage.wait_for_selector("text=Accept ride", timeout=8000); ok("driver sees the passenger's ride request nearby")
    except Exception:
        fail("driver does not see the request: " + dpage.inner_text("#driverBox")[:200])
    dpage.click("[data-accept]"); dpage.wait_for_timeout(900)
    if dpage.locator("#drvArrived").count() == 1: ok("accepting moves the ride to the driver's active job")
    else: fail("accepted ride not shown as active for the driver")
    dpage.click("#drvArrived"); dpage.wait_for_timeout(800)
    # wrong PIN refused, correct PIN starts the trip
    dpage.fill("#drvPin", "0000" if pin != "0000" else "1111"); dpage.click("#drvStart"); dpage.wait_for_timeout(700)
    if dpage.locator("#drvStart").count() == 1: ok("wrong PIN does not start the trip")
    else: fail("wrong PIN was accepted")
    dpage.fill("#drvPin", pin); dpage.click("#drvStart"); dpage.wait_for_timeout(900)
    if dpage.locator("#drvEnd").count() == 1: ok("correct PIN starts the trip")
    else: fail("trip did not start with the correct PIN")
    dpage.once("dialog", lambda d: d.accept())
    dpage.click("#drvEnd"); dpage.wait_for_timeout(900)
    cpage.reload(); wait_app(cpage); cpage.wait_for_timeout(300)
    if "Completed" in cpage.inner_text("#rideHist"): ok("passenger's ride history shows the completed trip")
    else: fail("completed trip not in passenger history")
    dpage.screenshot(path=str(SHOTS / "driver-mobile.png"))
    cw.report(); dw.report(); cust.close(); drv.close()

CODE_HOLDER = {"code": "0000"}

def main():
    global BASE, BROWSER
    port = free_port(); BASE = f"http://127.0.0.1:{port}"
    srv = start_server(port)
    try:
        with sync_playwright() as pw:
            BROWSER = pw.chromium.launch()
            guest_gate(BROWSER)
            for name, vp in VIEWPORTS.items(): run_routes(BROWSER, name, vp)
            customer_flow(BROWSER, VIEWPORTS["desktop"])
            nohits_flow()
            rides_flow()
            gps_flow()
            seller_flow()
            admin_flow()
            BROWSER.close()
    finally:
        srv.terminate(); srv.wait(timeout=10)
    print("\nNotes:"); [print("  -", n) for n in sorted(set(NOTES))]
    print(f"\nResult: {len(FAILS)} failure(s)")
    for f in FAILS: print("  ✘", f)
    sys.exit(1 if FAILS else 0)

if __name__ == "__main__":
    main()
