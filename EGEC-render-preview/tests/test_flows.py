#!/usr/bin/env python3
"""End-to-end tests against a real server process (stdlib only).

Run:  python3 tests/test_flows.py
Starts its own server with a temporary database, demo data and a test admin.
"""
import base64, http.cookiejar, json, os, re, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="egec-test-"))
ADMIN_EMAIL, ADMIN_PW = "admin@test.local", "Admin-Pass-123"
OWN_PHOTO = {"licence_code": "own", "source_name": "Shop owner", "attest": True}
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
PASSED = []
LAST = (None, b"")

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

class Client:
    def __init__(self, base):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def req(self, method, path, body=None, ctype="application/json", raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        headers = {"Content-Type": ctype} if data is not None else {}
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(r, timeout=30) as resp:
                status, payload = resp.status, resp.read()
        except urllib.error.HTTPError as e:
            status, payload = e.code, e.read()
        global LAST
        LAST = (status, payload[:300])
        try: js = json.loads(payload or b"{}")
        except ValueError: js = {"_raw": payload[:120].decode("latin1")}  # binary or non-JSON body
        return status, js

def check(cond, label, detail=""):
    if not cond:
        raise AssertionError(f"FAILED: {label} {detail}")
    PASSED.append(label); print("  ✔", label)

def expect(status, want, label, js=None):
    check(status == want, f"{label} (HTTP {want})", "" if status == want else f"got {status}: {LAST[1]!r}")

def main():
    port = free_port()
    log_path = TMP / "server.log"
    env = dict(os.environ, EGEC_DB=str(TMP / "t.db"), EGEC_UPLOADS=str(TMP / "uploads"), ADMIN_EMAIL=ADMIN_EMAIL,
               ADMIN_PASSWORD=ADMIN_PW, EGEC_RATE_SCALE="50", PORT=str(port), HOST="127.0.0.1", EGEC_DEV="1", PAYMENT_MODE="mock")
    logf = open(log_path, "w")
    proc = subprocess.Popen([sys.executable, str(ROOT / "server.py"), "--demo"], env=env, stdout=logf, stderr=subprocess.STDOUT, cwd=ROOT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(base + "/api/health", timeout=1); break
            except Exception: time.sleep(0.1)
        else:
            raise SystemExit("server did not start:\n" + log_path.read_text())
        run(base, log_path)
        print(f"\nAll {len(PASSED)} checks passed.")
    finally:
        proc.terminate(); proc.wait(timeout=10); logf.close()

def run(base, log_path):
    anon = Client(base)
    print("Public catalogue & privacy")
    s, js = anon.req("GET", "/api/health"); expect(s, 200, "health endpoint")
    s, js = anon.req("GET", "/api/meta"); expect(s, 200, "meta endpoint")
    check(len(js["categories"]) >= 9 and js["demo_mode"] is True, "meta lists categories and flags demo mode")
    s, js = anon.req("GET", "/api/products?q=rice"); expect(s, 200, "search products")
    check(any("Rice" in p["name"] for p in js["products"]), "search finds rice")
    s, js = anon.req("GET", "/api/products?sort=price_asc&max_price=10"); expect(s, 200, "filter by max price")
    check(all(p["price"] <= 1000 for p in js["products"]), "price filter respected")
    s, js = anon.req("GET", "/api/products?source=affiliate"); expect(s, 200, "affiliate filter")
    check(js["total"] == 0, "affiliate products hidden until retailer approved")
    s, js = anon.req("GET", "/api/search/suggest?q=ri"); expect(s, 200, "autocomplete")
    s, js = anon.req("GET", "/api/orders"); expect(s, 401, "orders require sign in")
    s, js = anon.req("GET", "/api/admin/overview"); expect(s, 401, "admin area requires sign in")

    print("Registration, sign-in & roles")
    cust = Client(base)
    s, js = cust.req("POST", "/api/auth/register", {"name": "Ama Customer", "email": "ama@test.local", "phone": "0241112222", "password": "Test-Pass-1", "role": "customer", "terms": True})
    expect(s, 201, "customer registers", js)
    s, js = cust.req("POST", "/api/auth/register", {"name": "Dup", "email": "ama@test.local", "phone": "0241112222", "password": "Test-Pass-1", "terms": True, "role": "customer"})
    expect(s, 409, "duplicate email rejected")
    s, js = cust.req("POST", "/api/auth/register", {"name": "Weak", "email": "w@test.local", "phone": "0241112222", "password": "abcdefgh", "terms": True})
    check(s == 400 and "letter and one number" in js["error"], "weak password rejected (needs number)")
    s, js = cust.req("POST", "/api/auth/register", {"name": "No Terms", "email": "nt@test.local", "phone": "0241112222", "password": "Test-Pass-1"})
    check(s == 400 and "Terms" in js["error"], "terms acceptance required")
    s, js = cust.req("POST", "/api/auth/register", {"name": "Bad", "email": "bad@test.local", "phone": "12345", "password": "Test-Pass-1", "terms": True})
    check(s == 400, "invalid Ghana phone rejected")
    s, js = Client(base).req("PUT", "/api/cart/x", {"qty": 1}, ctype="text/plain", raw=b"qty=1"); expect(s, 415, "form-style cross-site write rejected (CSRF guard)")
    s, js = cust.req("GET", "/api/admin/overview"); expect(s, 403, "customer cannot open admin API")

    seller = Client(base)
    s, js = seller.req("POST", "/api/auth/register", {"name": "Kofi Seller", "email": "kofi@test.local", "phone": "0551112222", "password": "Test-Pass-1", "role": "seller", "terms": True})
    expect(s, 201, "seller registers")
    s, js = seller.req("PUT", "/api/seller/store", {"name": "Kofi Fresh Foods", "category": "Groceries", "phone": "0551112222", "area": "Prampram", "publish_location": True, "lat": 5.7, "lng": -0.08})
    expect(s, 200, "seller submits store")
    check(js["store"]["status"] == "pending", "new store starts pending")
    s, js = seller.req("POST", "/api/seller/products", {"name": "Sneaky product", "category": "Groceries", "price": 10, "stock": 5})
    expect(s, 403, "pending seller cannot publish products")
    s, js = anon.req("GET", "/api/products?q=Sneaky"); check(js["total"] == 0, "unapproved products never shown publicly")

    print("Admin approval & seller products")
    admin = Client(base)
    s, js = admin.req("POST", "/api/auth/login", {"email": ADMIN_EMAIL, "password": ADMIN_PW}); expect(s, 200, "admin signs in")
    s, js = admin.req("GET", "/api/admin/stores"); expect(s, 200, "admin lists stores")
    store_id = next(x["id"] for x in js["stores"] if x["name"] == "Kofi Fresh Foods")
    s, js = admin.req("POST", f"/api/admin/stores/{store_id}/status", {"status": "approved"}); expect(s, 200, "admin approves store")
    s, js = admin.req("PATCH", f"/api/admin/stores/{store_id}", {"commission_rate": 0.08}); expect(s, 200, "admin sets 8% commission")
    s, js = seller.req("POST", "/api/seller/products", {"name": "Premium Palm Oil 1L", "category": "Groceries", "subcategory": "Oils & Spices",
                                                       "price": 45, "old_price": 55, "stock": 10, "description": "Red palm oil."})
    expect(s, 201, "approved seller publishes product"); pid = js["id"]
    s, js = seller.req("POST", f"/api/seller/products/{pid}/images", {"data": "data:image/png;base64," + base64.b64encode(PNG).decode(), **OWN_PHOTO})
    expect(s, 403, "seller cannot add photos (EGEC team adds them with source and licence)")
    padmin = Client(base); padmin.req("POST", "/api/auth/login", {"email": ADMIN_EMAIL, "password": ADMIN_PW})
    s, js = padmin.req("POST", f"/api/seller/products/{pid}/images", {"data": "data:image/png;base64," + base64.b64encode(PNG).decode(), **OWN_PHOTO})
    expect(s, 201, "admin uploads a PNG photo with source and licence")
    img_url = js["url"]
    r = urllib.request.urlopen(base + img_url, timeout=10)
    check(r.status == 200 and r.headers.get("Content-Type") == "image/png" and r.read(8) == b"\x89PNG\r\n\x1a\n", "uploaded photo served as PNG")
    s, js = padmin.req("POST", f"/api/seller/products/{pid}/images", {"data": "data:image/png;base64," + base64.b64encode(b"<script>alert(1)</script>").decode(), **OWN_PHOTO})
    expect(s, 400, "fake PNG (wrong file signature) rejected")
    s, js = padmin.req("POST", f"/api/seller/products/{pid}/images", {"data": "data:image/svg+xml;base64," + base64.b64encode(b"<svg onload=x()/>").decode(), **OWN_PHOTO})
    expect(s, 400, "SVG upload rejected")
    s, js = seller.req("PATCH", f"/api/seller/products/{pid}", {"stock": 3}); expect(s, 200, "seller updates stock")
    s, js = seller.req("PATCH", f"/api/seller/products/{pid}", {"stock": 10}); expect(s, 200, "seller restores stock")
    s, js = anon.req("GET", f"/api/products/{pid}"); expect(s, 200, "public product page")
    check(len(js["product"]["images"]) == 1 and js["product"]["store_published_location"] is True, "store location shown only because seller published it")

    print("Photos: admin only, source and licence recorded")
    ph = lambda **kw: {"data": "data:image/png;base64," + base64.b64encode(PNG).decode(), **kw}
    s, js = padmin.req("POST", f"/api/seller/products/{pid}/images", ph(licence_code="own", source_name="x")); expect(s, 400, "photo without attestation refused")
    s, js = padmin.req("POST", f"/api/seller/products/{pid}/images", ph(source_name="x", attest=True)); expect(s, 400, "photo without a licence refused")
    s, js = padmin.req("POST", f"/api/seller/products/{pid}/images", ph(licence_code="stock", source_name="Stock site", attest=True)); expect(s, 400, "stock photo without a source link refused")
    s, js = padmin.req("POST", f"/api/seller/products/{pid}/images", ph(licence_code="cc_by", source_name="Author", source_url="https://example.org/p", attest=True)); expect(s, 400, "CC BY photo without credit refused")
    s, js = padmin.req("POST", f"/api/seller/products/{pid}/images", ph(licence_code="cc_by_sa", source_name="Author", source_url="https://commons.example/p", attest=True)); expect(s, 400, "CC BY-SA photo without credit refused")
    s, js = padmin.req("POST", f"/api/seller/products/{pid}/images", ph(licence_code="stock", source_name="Stock site", source_url="ftp://x", attest=True)); expect(s, 400, "non-web source link refused")
    s, js = padmin.req("POST", f"/api/seller/products/{pid}/images", ph(licence_code="stock", source_name="Stock site", source_url="https://stock.example/photo/1", attest=True)); expect(s, 201, "licensed stock photo with source link accepted")
    stock_photo = js["url"]
    s, js = padmin.req("GET", "/api/admin/products"); expect(s, 200, "admin product list")
    mine = next(p for p in js["products"] if p["id"] == pid)
    check(any(x.get("licence") == "Licensed stock photo (licence kept on file)" and x.get("source_name") == "Stock site" for x in mine["photos"]), "admin list shows source and licence for each photo")
    s, js = anon.req("GET", f"/api/products/{pid}")
    check(any(c.get("licence") and c.get("source_name") for c in js["product"]["image_credits"]), "product page carries photo credits")
    s, js = seller.req("DELETE", "/api/admin/product-images/1"); expect(s, 403, "seller cannot delete photos")
    s, js = padmin.req("GET", "/api/admin/products"); iid = next(x["id"] for p in js["products"] if p["id"] == pid for x in p["photos"] if x["url"] == stock_photo)
    s, js = padmin.req("DELETE", f"/api/admin/product-images/{iid}"); expect(s, 200, "admin removes a photo")
    s, js = padmin.req("DELETE", f"/api/admin/product-images/{iid}"); expect(s, 404, "removed photo is gone")
    s, js = Client(base).req("GET", "/api/seller/products"); expect(s, 401, "anonymous cannot read seller products")

    print("Affiliate products")
    s, js = admin.req("POST", "/api/admin/affiliate-products", {"retailer_id": "jumia", "name": "Test Phone", "category": "Electronics & TVs", "subcategory": "Phones",
                                                              "price": 500, "external_url": "https://evil.example.com/phone"})
    expect(s, 400, "affiliate link must be on the retailer's own domain")
    s, js = admin.req("POST", "/api/admin/affiliate-products", {"retailer_id": "jumia", "name": "Test Phone", "category": "Electronics & TVs", "subcategory": "Phones",
                                                              "price": 500, "external_url": "https://www.jumia.com.gh/test-phone-1"})
    expect(s, 201, "admin imports affiliate product (manual)")
    aff_id = js["id"]
    s, js = admin.req("POST", "/api/admin/affiliate-retailers/jumia/status", {"status": "approved"}); expect(s, 200, "admin approves Jumia")
    s, js = anon.req("GET", f"/api/products/{aff_id}"); expect(s, 200, "approved affiliate product visible")
    check(js["product"]["is_affiliate"] and "Jumia" in js["product"]["retailer_name"], "affiliate product labelled with retailer")
    s, js = cust.req("PUT", f"/api/cart/{aff_id}", {"qty": 1}); expect(s, 400, "affiliate product cannot be added to cart")
    admin.req("POST", "/api/admin/affiliate-retailers/jumia/status", {"status": "pending"})

    print("Cart, promo codes & checkout")
    customer = Client(base); customer.req("POST", "/api/auth/login", {"email": "customer@demo.egec.local", "password": "Demo-Pass-123"})
    s, js = customer.req("GET", "/api/products?q=Long%20Grain"); rice = js["products"][0]["id"]
    s, js = customer.req("PUT", f"/api/cart/{rice}", {"qty": 500}); expect(s, 400, "cart quantity capped at 99")
    s, js = customer.req("GET", "/api/products?sort=price_asc&limit=200")
    low = next((p for p in js["products"] if 0 < p["stock"] < 99 and not p.get("is_affiliate")), None)
    check(low is not None, "found a product with limited stock to test")
    s, js = customer.req("PUT", f"/api/cart/{low['id']}", {"qty": low["stock"] + 1}); expect(s, 409, "cannot exceed stock")
    s, js = customer.req("PUT", f"/api/cart/{rice}", {"qty": 2}); expect(s, 200, "add 2 bags of rice to cart")
    s, js = customer.req("PUT", f"/api/cart/{pid}", {"qty": 1}); expect(s, 200, "add palm oil from approved seller")
    s, js = customer.req("GET", "/api/cart"); check(js["count"] == 3, "cart count is 3")
    s, js = customer.req("POST", "/api/checkout/quote", {"delivery_method": "rider", "lat": 5.72, "lng": -0.08, "promo": "NOPE"})
    expect(s, 400, "invalid promo rejected")
    s, js = customer.req("POST", "/api/checkout/quote", {"delivery_method": "rider", "lat": 5.72, "lng": -0.08, "promo": "WELCOME10"})
    expect(s, 200, "quote with promo")
    check(js["discount"] > 0 and js["delivery_fee"] > 0, "promo discount and distance-based delivery fee applied", str(js))
    s, js = customer.req("POST", "/api/checkout/quote", {"delivery_method": "pickup"}); check(js["delivery_fee"] == 0, "pickup has no delivery fee")
    s, js = customer.req("POST", "/api/orders", {"customer_name": "Demo Customer", "phone": "0241234567", "area": "Prampram",
                                                 "address": "Blue gate", "lat": 5.72, "lng": -0.08, "delivery_method": "rider",
                                                 "payment_method": "momo", "promo": "WELCOME10"})
    expect(s, 201, "order created (awaiting payment)", js)
    order = js["order"]; ref_info = js["checkout"]; code = js["delivery_code"]
    check(order["status"] == "awaiting_payment" and ref_info["provider"] == "mock", "order waits for payment in test mode")
    s, js = customer.req("GET", "/api/products?q=Long%20Grain")
    check(js["products"][0]["stock"] == 118, "stock reserved on order (120 → 118)", str(js["products"][0]["stock"]))
    reference = None
    s, js = admin.req("GET", "/api/admin/payments"); reference = next(p["reference"] for p in js["payments"] if p["number"] == order["number"])
    s, js = customer.req("POST", f"/api/payments/mock/{reference}/confirm", {}); expect(s, 200, "test payment confirmed")
    s, js = customer.req("GET", f"/api/orders/{order['id']}")
    check(js["order"]["status"] == "confirmed" and js["order"]["payment_status"] == "paid", "payment moves order to confirmed")
    check(js["order"]["delivery_code"] == code, "customer sees their delivery code")
    s, js = Client(base).req("GET", f"/api/orders/{order['id']}"); expect(s, 401, "order hidden from anonymous visitors")
    other = Client(base)
    other.req("POST", "/api/auth/register", {"name": "Other Buyer", "email": "other@test.local", "phone": "0241119999", "password": "Test-Pass-1", "role": "customer", "terms": True})
    s, js = other.req("GET", f"/api/orders/{order['id']}"); expect(s, 404, "other customer cannot open this order")
    s, js = other.req("POST", f"/api/orders/{order['id']}/location-sharing", {"active": True, "lat": 5.7, "lng": -0.1}); expect(s, 404, "other customer cannot share location for this order")

    print("Seller fulfilment & earnings")
    s, js = seller.req("GET", "/api/seller/orders"); expect(s, 200, "seller sees their orders")
    seller_order = next(o for o in js["orders"] if o["id"] == order["id"])
    check("customer_phone" not in seller_order and "address" not in seller_order and "delivery_code" not in seller_order,
          "seller view hides customer contact, address and delivery code")
    s, js = seller.req("POST", f"/api/seller/orders/{order['id']}/prepare", {"step": "preparing"}); expect(s, 200, "seller starts preparing")
    s, js = seller.req("POST", f"/api/seller/orders/{order['id']}/prepare", {"step": "ready"})
    check(s == 200 and js["status"] == "preparing", "order waits while another store still preparing")
    s, js = admin.req("POST", f"/api/seller/orders/{order['id']}/prepare", {"step": "ready"})
    expect(s, 200, "platform's own store (admin-owned) marks its items ready")
    check(js["status"] == "ready", "order ready once every store has finished")
    s, js = seller.req("POST", f"/api/seller/orders/{order['id']}/prepare", {"step": "ready"})
    expect(s, 200, "seller re-marking ready is idempotent")
    s, js = seller.req("GET", "/api/seller/earnings")
    check(js["gross"] == 4500 and js["commission"] == 360, "seller earnings: 8% commission on GH₵45 item", str(js))

    print("Dispatch, rider GPS & permissions")
    s, js = admin.req("GET", "/api/admin/riders"); rider_id = js["riders"][0]["id"]
    s, js = admin.req("POST", f"/api/admin/orders/{order['id']}/assign", {"rider_id": rider_id}); expect(s, 200, "admin assigns rider")
    rider = Client(base); rider.req("POST", "/api/auth/login", {"email": "rider@demo.egec.local", "password": "Demo-Pass-123"})
    s, js = rider.req("GET", "/api/rider/jobs"); expect(s, 200, "rider sees assigned jobs")
    check(len(js["jobs"]) == 1 and js["jobs"][0]["customer_phone"] == "0241234567", "rider sees customer phone for their job")
    s, js = rider.req("POST", "/api/rider/location", {"order_id": order["id"], "lat": 5.715, "lng": -0.083, "accuracy": 12}); expect(s, 200, "rider shares GPS during active job")
    s, js = customer.req("POST", f"/api/orders/{order['id']}/location-sharing", {"active": True, "lat": 5.7205, "lng": -0.0805, "accuracy": 8}); expect(s, 200, "customer starts sharing their location")
    s, js = customer.req("GET", f"/api/orders/{order['id']}/tracking")
    check(js["tracking"]["rider"] is not None and js["tracking"]["customer_live"] is not None and js["tracking"]["eta_minutes"], "customer sees rider position, ETA and own live spot")
    s, js = rider.req("GET", f"/api/orders/{order['id']}/tracking")
    check(js["tracking"]["customer_live"] is not None, "assigned rider sees customer live spot while shared")
    s, js = seller.req("GET", f"/api/orders/{order['id']}/tracking"); expect(s, 404, "seller cannot track the delivery")
    s, js = other.req("GET", f"/api/orders/{order['id']}/tracking"); expect(s, 404, "other customer cannot track the delivery")
    s, js = seller.req("POST", "/api/rider/location", {"order_id": order["id"], "lat": 5.7, "lng": -0.08}); expect(s, 403, "non-rider cannot post GPS")
    s, js = customer.req("POST", f"/api/orders/{order['id']}/location-sharing", {"active": False}); expect(s, 200, "customer stops sharing")
    s, js = rider.req("GET", f"/api/orders/{order['id']}/tracking")
    check(js["tracking"]["customer_live"] is None, "customer spot disappears when sharing stops")
    s, js = rider.req("POST", f"/api/rider/orders/{order['id']}/status", {"status": "on_the_way"}); expect(s, 409, "cannot skip pickup step")
    s, js = rider.req("POST", f"/api/rider/orders/{order['id']}/status", {"status": "picked_up"}); expect(s, 200, "rider marks picked up")
    s, js = rider.req("POST", f"/api/rider/orders/{order['id']}/status", {"status": "on_the_way"}); expect(s, 200, "rider on the way")
    s, js = rider.req("POST", f"/api/rider/orders/{order['id']}/status", {"status": "delivered", "delivery_code": "0000" if code != "0000" else "1111"})
    expect(s, 400, "wrong delivery code rejected")
    s, js = rider.req("POST", f"/api/rider/orders/{order['id']}/status", {"status": "delivered", "delivery_code": code}); expect(s, 200, "delivery completed with code")
    s, js = customer.req("GET", f"/api/orders/{order['id']}")
    check(js["order"]["status"] == "delivered" and js["order"]["share_active"] is False, "delivered order stops sharing automatically")
    s, js = rider.req("POST", "/api/rider/location", {"order_id": order["id"], "lat": 5.7, "lng": -0.08}); expect(s, 409, "no GPS sharing after delivery")
    import sqlite3
    dbc = sqlite3.connect(TMP / "t.db")
    tables = {r[0] for r in dbc.execute("select name from sqlite_master where type='table'")}
    check("delivery_locations" not in tables, "no GPS history table is kept (only the latest position)")
    left = dbc.execute("select count(*) from rider_position where order_id=?", (order["id"],)).fetchone()[0]
    check(left == 0, "rider position unlinked from the delivered order")
    dbc.close()

    print("Reviews, cancellation, COD")
    s, js = customer.req("POST", f"/api/products/{rice}/reviews", {"rating": 5, "body": "Great rice"}); expect(s, 201, "verified buyer can review")
    s, js = customer.req("POST", f"/api/products/{rice}/reviews", {"rating": 4}); expect(s, 409, "one review per product")
    s, js = other.req("POST", f"/api/products/{rice}/reviews", {"rating": 1}); expect(s, 403, "non-buyer cannot review")
    s, js = customer.req("PUT", f"/api/cart/{rice}", {"qty": 1}); expect(s, 200, "add rice again for COD order")
    s, js = customer.req("POST", "/api/orders", {"customer_name": "Demo", "phone": "0241234567", "area": "Osu", "lat": 5.556, "lng": -0.183, "delivery_method": "rider", "payment_method": "cod"})
    expect(s, 201, "cash-on-delivery order placed")
    cod = js["order"]
    check(cod["status"] == "confirmed" and cod["payment_status"] == "cod_pending", "COD order confirmed without online payment")
    s, js = customer.req("POST", f"/api/orders/{cod['id']}/cancel", {}); expect(s, 200, "customer cancels confirmed order")
    s, js = customer.req("GET", "/api/products?q=Long%20Grain")
    check(js["products"][0]["stock"] == 118, "cancellation restores stock (117 → 118)", str(js["products"][0]["stock"]))

    print("Store pickup, notifications, settings")
    s, js = customer.req("PUT", f"/api/cart/{rice}", {"qty": 1}); expect(s, 200, "cart for pickup order")
    s, js = customer.req("POST", "/api/orders", {"customer_name": "Demo", "phone": "0241234567", "delivery_method": "pickup", "payment_method": "cod"})
    expect(s, 201, "pickup order placed without address")
    s, js = customer.req("GET", "/api/notifications"); check(len(js["notifications"]) > 0, "customer gets notifications")
    s, js = admin.req("PUT", "/api/admin/settings", {"hub_lat": 5.71, "hub_lng": -0.08, "platform_name": "Easy Go Easy Come", "support_phone": "0302000000"})
    expect(s, 200, "admin saves hub location and branding")
    s, js = admin.req("GET", "/api/admin/settings")
    check(js["settings"]["platform_name"] == "Easy Go Easy Come" and js["settings"]["hub_lat"] == "5.71", "hub + branding actually saved")
    s, js = admin.req("PUT", "/api/admin/settings", {"commission_pct": 999}); expect(s, 400, "commission above 50% refused")

    print("Password reset & account deletion")
    s, js = anon.req("POST", "/api/auth/forgot", {"email": "ama@test.local"}); expect(s, 200, "forgot password returns generic message")
    check("token" not in json.dumps(js), "reset token never returned in the API response")
    log = log_path.read_text()
    m = re.findall(r"DEV password reset for ama@test\.local: token=([A-Za-z0-9_\-]+)", log)
    check(bool(m), "dev reset token written to server log")
    s, js = anon.req("POST", "/api/auth/reset", {"token": m[-1], "password": "New-Pass-99"}); expect(s, 200, "password reset with token")
    s, js = anon.req("POST", "/api/auth/reset", {"token": m[-1], "password": "New-Pass-99"}); expect(s, 400, "reset token cannot be reused")
    s, js = Client(base).req("POST", "/api/auth/login", {"email": "ama@test.local", "password": "New-Pass-99"}); expect(s, 200, "signs in with new password")
    s, js = Client(base).req("POST", "/api/auth/login", {"email": "ama@test.local", "password": "Test-Pass-1"}); expect(s, 401, "old password no longer works")
    s, js = other.req("DELETE", "/api/me", {"password": "wrong"}); expect(s, 400, "account deletion requires password")
    s, js = other.req("DELETE", "/api/me", {"password": "Test-Pass-1"}); expect(s, 200, "account deleted")
    s, js = Client(base).req("POST", "/api/auth/login", {"email": "other@test.local", "password": "Test-Pass-1"}); expect(s, 401, "deleted account cannot sign in")

    print("Security headers & webhooks")
    r = urllib.request.urlopen(base + "/", timeout=10)
    check("default-src 'self'" in r.headers.get("Content-Security-Policy", "") and r.headers.get("X-Frame-Options") == "DENY", "CSP and frame protection set")
    s, js = anon.req("POST", "/api/webhooks/paystack", {"event": "charge.success"}); expect(s, 404, "webhook disabled in test-mode (no secret)")
    s, js = anon.req("GET", "/api/nope"); expect(s, 404, "unknown API route → 404")
    s, js = anon.req("GET", "/uploads/../server.py"); check(s == 404, "path traversal outside uploads blocked")

    v4_checks(base)

def v4_checks(base):
    anon = Client(base)
    print("Electronics range, store suggestions and requests")
    s, js = anon.req("GET", "/api/products?q=iphone"); expect(s, 200, "search iPhone")
    check(any("iPhone" in p["name"] for p in js["products"]), "electronics range includes iPhone")
    s, js = anon.req("GET", "/api/meta")
    elec = next(c for c in js["categories"] if c["name"] == "Electronics & TVs")
    check({"Tablets", "Gaming", "Cameras", "Smart Home", "Wearables", "Accessories"} <= set(elec["subcategories"]), "new electronics subcategories present")
    s, js = anon.req("GET", "/api/products?category=Gaming"); expect(s, 200, "gaming category lists")
    check(len(js["products"]) >= 3, "gaming category has products")
    s, js = anon.req("GET", "/api/stores/suggest?q=ps5"); expect(s, 200, "store suggestions for an item")
    check(js["exact"] is True and len(js["stores"]) >= 1 and any("Electronics" in x["name"] for x in js["stores"]), "PS5 search suggests an electronics store")
    s, js = anon.req("GET", "/api/stores/suggest?q=zzqxv"); expect(s, 200, "store suggestions when nothing matches")
    check(js["exact"] is False and len(js["stores"]) >= 1, "unmatched search still returns stores to try")
    s, js = anon.req("GET", "/api/stores/suggest?q=ps5")
    ps5 = [x for x in js["stores"] if any("PlayStation 5" in p for p in x.get("carries", []))]
    check(js["carriers"] is True and ps5, "PS5 search lists the store that has it in stock", str(js)[:200])
    s, js = anon.req("GET", "/api/stores/suggest?q=Galaxy%20S24%20Ultra"); expect(s, 200, "search for a phone the shop lacks")
    check(js["carriers"] is False and not any(x.get("carries") for x in js["stores"]), "a phone the shop lacks lists no store as carrying it")
    check(not any("S24" in p for x in js["stores"] for p in x.get("carries", [])), "no fake S24 stock is claimed")
    s, js = anon.req("GET", "/api/stores/suggest?q=nintendo%20switch%202"); expect(s, 200, "search for Switch 2 (shop has the OLED model)")
    check(js["carriers"] is False, "Nintendo Switch 2 is not claimed as the Switch OLED in stock")
    s, js = anon.req("GET", "/api/stores/suggest?q=galaxy%20a15"); expect(s, 200, "search for a product in the shop")
    check(js["carriers"] is True and any("Galaxy A15" in p for x in js["stores"] for p in x.get("carries", [])), "Galaxy A15 search finds the store with it")
    cust = Client(base)
    s, js = cust.req("POST", "/api/auth/login", {"email": "customer@demo.egec.local", "password": "Demo-Pass-123"}); expect(s, 200, "demo customer signs in")
    s, js = cust.req("POST", "/api/requests", {"query": "Nintendo Switch 2", "area": "Osu"}); expect(s, 201, "customer requests an item the shop lacks")
    s, js = cust.req("POST", "/api/requests", {"query": "  "}); expect(s, 400, "empty request refused")
    admin = Client(base)
    s, js = admin.req("POST", "/api/auth/login", {"email": ADMIN_EMAIL, "password": ADMIN_PW}); expect(s, 200, "admin signs in")
    s, js = admin.req("GET", "/api/admin/requests"); expect(s, 200, "admin sees product requests")
    check(any(r["query"] == "Nintendo Switch 2" for r in js["requests"]), "request is listed for admin")
    s, js = cust.req("GET", "/api/rides/mine"); expect(s, 200, "customer ride list")

    print("Rides: quote, booking, driver approval, PIN trip")
    pick = {"pickup_lat": 5.6037, "pickup_lng": -0.1870, "pickup_label": "Kwame Nkrumah Circle"}
    drop = {"dropoff_lat": 5.5560, "dropoff_lng": -0.1969, "dropoff_label": "Osu Oxford Street"}
    s, js = cust.req("POST", "/api/rides/quote", {**pick, **drop, "vehicle_type": "motorbike"}); expect(s, 200, "ride quote")
    check(js["fare"] >= 1000 and js["distance_km"] > 0.5, "quote has a fare and distance")
    qm = js["fare"]
    s, js = cust.req("POST", "/api/rides/quote", {**pick, "dropoff_lat": 40, "dropoff_lng": -0.1969}); expect(s, 400, "ride point outside Ghana refused")
    s, js = cust.req("POST", "/api/rides", {**pick, **drop, "vehicle_type": "scooter"}); expect(s, 400, "unknown vehicle refused")
    s, js = cust.req("POST", "/api/rides", {**pick, **drop, "vehicle_type": "motorbike"}); expect(s, 201, "ride requested")
    ride = js["ride"]; rid = ride["id"]
    check(ride["status"] == "requested" and ride["fare"] == qm, "ride created with the quoted fare")
    check("pin" in ride and ride["pin"].isdigit() and len(ride["pin"]) == 4, "passenger receives a 4-digit PIN")
    s, js = cust.req("POST", "/api/rides", {**pick, **drop, "vehicle_type": "car"}); expect(s, 409, "second active ride refused")

    rider = Client(base)
    s, js = rider.req("POST", "/api/auth/login", {"email": "rider@demo.egec.local", "password": "Demo-Pass-123"}); expect(s, 200, "rider signs in")
    s, js = rider.req("POST", "/api/driver/online", {"online": True}); expect(s, 403, "driver cannot go online before approval")
    s, js = rider.req("POST", "/api/driver/profile", {"vehicle_type": "motorbike", "plate": "GE 1234-22"}); expect(s, 200, "driver submits vehicle")
    s, js = rider.req("POST", "/api/driver/rides/" + rid + "/accept"); expect(s, 403, "unapproved driver cannot accept")
    s, js = admin.req("GET", "/api/admin/drivers"); expect(s, 200, "admin lists drivers")
    did = next(d["id"] for d in js["drivers"] if d["email"] == "rider@demo.egec.local")
    s, js = admin.req("POST", f"/api/admin/drivers/{did}/approve", {"approved": True}); expect(s, 200, "admin approves driver")
    s, js = rider.req("POST", "/api/driver/online", {"online": True}); expect(s, 200, "approved driver goes online")
    s, js = rider.req("GET", "/api/driver/rides"); expect(s, 200, "driver sees available rides")
    check(any(r["id"] == rid for r in js["available"]), "requested motorbike ride is offered")
    s, js = rider.req("POST", "/api/rides/" + rid + "/cancel"); expect(s, 403, "driver cannot cancel a passenger ride")
    s, js = rider.req("POST", "/api/driver/rides/" + rid + "/accept"); expect(s, 200, "driver accepts ride")
    s, js = rider.req("POST", "/api/driver/rides/" + rid + "/accept"); expect(s, 409, "accepted ride cannot be taken twice")
    s, js = cust.req("GET", "/api/rides/" + rid); expect(s, 200, "passenger tracks accepted ride")
    check(js["ride"].get("driver", {}).get("name") and "pin" in js["ride"], "passenger sees driver and PIN")
    s, js = rider.req("POST", "/api/driver/location", {"lat": 5.6030, "lng": -0.1880, "accuracy": 8}); expect(s, 200, "driver shares live location on ride")
    s, js = rider.req("POST", "/api/driver/rides/" + rid + "/status", {"status": "in_progress", "pin": "0000"}); expect(s, 409, "trip cannot start before arrival")
    s, js = rider.req("POST", "/api/driver/rides/" + rid + "/status", {"status": "arrived"}); expect(s, 200, "driver marks arrived")
    wrong = "0000" if ride["pin"] != "0000" else "1111"
    s, js = rider.req("POST", "/api/driver/rides/" + rid + "/status", {"status": "in_progress", "pin": wrong}); expect(s, 400, "wrong PIN does not start the trip")
    s, js = rider.req("POST", "/api/driver/rides/" + rid + "/status", {"status": "in_progress", "pin": ride["pin"]}); expect(s, 200, "correct PIN starts the trip")
    s, js = cust.req("GET", "/api/rides/" + rid)
    check(js["ride"]["status"] == "in_progress" and "driver_live" in js["ride"], "trip shows driver live location to passenger")
    s, js = cust.req("GET", "/api/rides/" + ride["number"]); expect(s, 200, "ride found by number")
    other = Client(base)
    s, js = other.req("POST", "/api/auth/register", {"name": "Efua Test", "email": "efua@test.local", "phone": "0244000111", "password": "Test-Pass-1", "role": "customer", "terms": True}); expect(s, 201, "second passenger registers")
    s, js = other.req("GET", "/api/rides/" + rid); expect(s, 404, "other passengers cannot see this ride")
    s, js = rider.req("POST", "/api/driver/rides/" + rid + "/status", {"status": "completed"}); expect(s, 200, "driver completes ride")
    s, js = cust.req("GET", "/api/rides/" + rid)
    check(js["ride"]["status"] == "completed" and js["ride"]["payment_status"] == "paid_cash" and "driver_live" not in js["ride"], "completed ride clears live location and records cash payment")
    s, js = rider.req("POST", "/api/driver/online", {"online": False}); expect(s, 200, "driver goes offline after the trip")
    s, js = rider.req("POST", "/api/driver/location", {"lat": 5.6, "lng": -0.18}); expect(s, 409, "location not shared while offline")
    s, js = cust.req("POST", "/api/rides", {**pick, **drop, "vehicle_type": "car"}); expect(s, 201, "passenger can book again after completion")
    s, js = cust.req("POST", "/api/rides/" + js["ride"]["id"] + "/cancel"); expect(s, 200, "passenger cancels a requested ride")
    s, js = admin.req("GET", "/api/admin/rides"); expect(s, 200, "admin sees rides")
    check(any(r["status"] == "completed" for r in js["rides"]), "admin ride list includes completed trip")
    s, js = rider.req("POST", "/api/driver/rides/" + rid + "/status", {"status": "arrived"}); expect(s, 409, "completed ride cannot be reopened")

    print("Rides: stale requests expire, driver cancellation, no cancel after trip start")
    s, js = rider.req("POST", "/api/driver/online", {"online": True}); expect(s, 200, "driver back online for matching checks")
    s, js = cust.req("POST", "/api/rides", {**pick, **drop, "vehicle_type": "motorbike"}); expect(s, 201, "passenger books a ride nobody takes")
    stale = js["ride"]["id"]
    import sqlite3 as _sq  # backdate the request instead of waiting 15 minutes
    _db = _sq.connect(TMP / "t.db"); _db.execute("update rides set created_at=? where id=?", ("2000-01-01T00:00:00+00:00", stale)); _db.commit(); _db.close()
    s, js = rider.req("GET", "/api/driver/rides"); expect(s, 200, "driver lists requests")
    check(all(r["id"] != stale for r in js["available"]), "expired request is not offered to drivers")
    s, js = cust.req("GET", "/api/rides/" + stale)
    check(js["ride"]["status"] == "cancelled" and js["ride"]["cancel_reason"] == "no_driver", "unmatched request is cancelled after 15 minutes")
    s, js = cust.req("GET", "/api/notifications")
    check(any(n["title"] == "No driver found" for n in js["notifications"]), "passenger is told the request expired")
    s, js = cust.req("POST", "/api/rides", {**pick, **drop, "vehicle_type": "motorbike"}); expect(s, 201, "passenger can book again after an expired request")
    live = js["ride"]["id"]
    s, js = rider.req("POST", "/api/driver/rides/" + live + "/accept"); expect(s, 200, "driver accepts the new ride")
    s, js = rider.req("POST", "/api/driver/rides/" + live + "/cancel"); expect(s, 200, "driver cancels an accepted ride")
    s, js = cust.req("GET", "/api/rides/" + live)
    check(js["ride"]["status"] == "cancelled" and js["ride"]["cancel_reason"] == "driver", "passenger sees the driver cancelled")
    s, js = rider.req("POST", "/api/driver/rides/" + live + "/cancel"); expect(s, 409, "a cancelled ride cannot be cancelled again")
    s, js = cust.req("POST", "/api/rides", {**pick, **drop, "vehicle_type": "motorbike"}); expect(s, 201, "passenger books again after driver cancellation")
    trip = js["ride"]["id"]
    s, js = rider.req("POST", "/api/driver/rides/" + trip + "/accept"); expect(s, 200, "driver accepts the trip")
    s, js = rider.req("POST", "/api/driver/rides/" + trip + "/status", {"status": "arrived"}); expect(s, 200, "driver arrives")
    pin = cust.req("GET", "/api/rides/" + trip)[1]["ride"]["pin"]
    s, js = rider.req("POST", "/api/driver/rides/" + trip + "/status", {"status": "in_progress", "pin": pin}); expect(s, 200, "trip starts")
    s, js = rider.req("POST", "/api/driver/rides/" + trip + "/cancel"); expect(s, 409, "driver cannot cancel once the trip has started")
    s, js = rider.req("POST", "/api/driver/rides/" + trip + "/status", {"status": "completed"}); expect(s, 200, "trip completes after the refused cancel")


if __name__ == "__main__":
    main()
