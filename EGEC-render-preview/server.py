#!/usr/bin/env python3
"""Easy Go Easy Come — marketplace backend.

Python standard library + SQLite only, so it runs anywhere without paid accounts.
The production schema for Supabase Postgres (with Row Level Security) is in supabase/schema.sql.

  python3 server.py              create/upgrade the database and start on PORT (default 8000)
  python3 server.py --demo       also load demo stores, products and accounts (test data only)

Environment: see .env.example.
"""
import base64, hashlib, hmac, json, logging, math, mimetypes, os, re, secrets, sqlite3, sys, threading, time, traceback, urllib.error, urllib.parse, urllib.request, uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import integrations  # SMS (Hubtel), WhatsApp, Google Maps server calls, one-time codes
integrations.load_dotenv()  # reads .env if present; variables already set in the environment win

BASE = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("EGEC_DB", BASE / "data" / "egec.db"))
UPLOAD_DIR = Path(os.environ.get("EGEC_UPLOADS", BASE / "uploads"))
PUBLIC_DIR = BASE / "public"
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8000"))
PAYMENT_MODE = os.environ.get("PAYMENT_MODE", "mock")          # "mock" = test-only, "paystack" = live/test keys
PAYSTACK_SECRET = os.environ.get("PAYSTACK_SECRET_KEY", "")   # server-side only, never sent to the browser
PUBLIC_URL = os.environ.get("PUBLIC_URL", "")
DEV_MODE = os.environ.get("EGEC_DEV", "1") == "1"             # in dev, password-reset tokens are written to the log
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"
FRAME_ANCESTORS = os.environ.get("EGEC_FRAME_ANCESTORS", "").strip()   # e.g. "https: http://localhost:8010" for the preview
FRAME_ANCESTORS_CSP = FRAME_ANCESTORS or "'none'"
# Framed preview needs a cross-site cookie: SameSite=None must be paired with Secure. Production keeps Lax.
SESSION_SAMESITE = "None; Secure" if FRAME_ANCESTORS else ("Lax; Secure" if COOKIE_SECURE else "Lax")
MAX_BODY = 8 * 1024 * 1024
MAX_IMAGE = 3 * 1024 * 1024
SESSION_DAYS = 14
ORDER_HOLD_MINUTES = 30
PBKDF2_ITERS = 200_000
DEFAULT_HUB = (5.7167, -0.0833)  # approximate Prampram town centre; change in Admin → Settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("egec")

AREAS = ["Prampram", "Central University area (Miotso)", "Coconut Pointe", "Osu", "East Legon",
         "Accra Central", "Tema", "Airport / Teshie", "Kasoa", "Other (write in address)"]

CATEGORY_TREE = {
    "Groceries": ["Rice & Grains", "Oils & Spices", "Fresh Produce", "Drinks"],
    "Ghana Food": ["Local Dishes", "Snacks", "Fish & Seafood"],
    "Hotels & Restaurants": ["Hotel Dining", "Restaurants", "Bakery"],
    "Electronics & TVs": ["Televisions", "Phones", "Laptops", "Audio", "Tablets", "Gaming", "Cameras", "Smart Home", "Wearables", "Accessories"],
    "Home & Kitchen": ["Cookware", "Appliances", "Bedding", "Storage"],
    "Fashion": ["Men", "Women", "Shoes", "Accessories"],
    "Beauty & Health": ["Skincare", "Haircare", "Vitamins", "Fragrance"],
    "Baby & Kids": ["Baby Care", "Toys", "Kids Clothing"],
    "Sports & Fitness": ["Fitness Equipment", "Sportswear"],
}

DEFAULT_SETTINGS = {
    "commission_pct": "10",          # platform commission on seller sales (%)
    "delivery_base": "1500",         # GH₵15.00 base fee, in pesewas
    "delivery_per_km": "300",        # GH₵3.00 per km, in pesewas
    "free_delivery_over": "50000",   # GH₵500.00 basket for free delivery, in pesewas
    "rider_speed_kmh": "25",
    "hub_lat": str(DEFAULT_HUB[0]),
    "hub_lng": str(DEFAULT_HUB[1]),
    "fee_fallback_km": "5",
    "official_store_id": "",
    "ride_base_motorbike": "500",       # GH₵5.00 flag-fall (pesewas)
    "ride_per_km_motorbike": "200",     # GH₵2.00 per km
    "ride_min_fare_motorbike": "1000",  # GH₵10.00 minimum
    "ride_base_car": "1500",
    "ride_per_km_car": "400",
    "ride_min_fare_car": "2500",
    "ride_road_factor": "1.3",          # straight-line km -> estimated road km
    "ride_speed_kmh": "22",
    "platform_name": "Easy Go Easy Come",
    "support_phone": "233572354554",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL, phone TEXT,
  password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('customer','seller','admin','rider')),
  created_at TEXT NOT NULL, deleted_at TEXT);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS password_resets(token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires_at TEXT NOT NULL, used INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS stores(id TEXT PRIMARY KEY, owner_id TEXT UNIQUE NOT NULL REFERENCES users(id), name TEXT NOT NULL,
  description TEXT, category TEXT, phone TEXT, area TEXT, address TEXT, lat REAL, lng REAL, publish_location INTEGER DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','suspended')), commission_rate REAL,
  logo_url TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, parent_id INTEGER REFERENCES categories(id), UNIQUE(name, parent_id));
CREATE TABLE IF NOT EXISTS affiliate_retailers(id TEXT PRIMARY KEY, name TEXT NOT NULL, website TEXT NOT NULL,
  integration TEXT NOT NULL, notes TEXT, status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','paused')));
CREATE TABLE IF NOT EXISTS products(id TEXT PRIMARY KEY, store_id TEXT REFERENCES stores(id),
  source TEXT NOT NULL CHECK(source IN ('own','seller','affiliate')), affiliate_retailer_id TEXT REFERENCES affiliate_retailers(id),
  external_url TEXT, name TEXT NOT NULL, description TEXT, category TEXT NOT NULL, subcategory TEXT, brand TEXT,
  price INTEGER NOT NULL CHECK(price>=0), old_price INTEGER, stock INTEGER NOT NULL DEFAULT 0 CHECK(stock>=0),
  unit TEXT DEFAULT 'each', status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','hidden')),
  is_demo INTEGER DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS product_images(id INTEGER PRIMARY KEY AUTOINCREMENT, product_id TEXT NOT NULL REFERENCES products(id) ON DELETE CASCADE, url TEXT NOT NULL, position INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS reviews(id INTEGER PRIMARY KEY AUTOINCREMENT, product_id TEXT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id), rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5), body TEXT, created_at TEXT NOT NULL, UNIQUE(product_id,user_id));
CREATE TABLE IF NOT EXISTS enquiries(id INTEGER PRIMARY KEY AUTOINCREMENT, product_id TEXT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  store_id TEXT, user_id TEXT NOT NULL REFERENCES users(id), message TEXT NOT NULL, reply TEXT, created_at TEXT NOT NULL, replied_at TEXT);
CREATE TABLE IF NOT EXISTS wishlist(user_id TEXT REFERENCES users(id) ON DELETE CASCADE, product_id TEXT REFERENCES products(id) ON DELETE CASCADE, PRIMARY KEY(user_id,product_id));
CREATE TABLE IF NOT EXISTS cart_items(user_id TEXT REFERENCES users(id) ON DELETE CASCADE, product_id TEXT REFERENCES products(id) ON DELETE CASCADE, qty INTEGER NOT NULL CHECK(qty>0), PRIMARY KEY(user_id,product_id));
CREATE TABLE IF NOT EXISTS promo_codes(code TEXT PRIMARY KEY, percent INTEGER NOT NULL CHECK(percent BETWEEN 1 AND 100), min_subtotal INTEGER DEFAULT 0, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS banners(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, subtitle TEXT, link TEXT, active INTEGER DEFAULT 1, position INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS riders(id TEXT PRIMARY KEY, user_id TEXT UNIQUE NOT NULL REFERENCES users(id), vehicle TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, number TEXT UNIQUE NOT NULL, customer_id TEXT NOT NULL REFERENCES users(id),
  status TEXT NOT NULL, payment_method TEXT, payment_status TEXT NOT NULL DEFAULT 'unpaid', delivery_method TEXT NOT NULL,
  subtotal INTEGER NOT NULL, discount INTEGER DEFAULT 0, delivery_fee INTEGER DEFAULT 0, total INTEGER NOT NULL, promo TEXT,
  customer_name TEXT, customer_phone TEXT, area TEXT, address TEXT, lat REAL, lng REAL, distance_km REAL,
  delivery_code TEXT, rider_id TEXT REFERENCES riders(id), share_active INTEGER DEFAULT 0,
  live_lat REAL, live_lng REAL, live_accuracy REAL, live_updated_at TEXT,
  cancel_reason TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, delivered_at TEXT);
CREATE TABLE IF NOT EXISTS order_items(id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  product_id TEXT NOT NULL, store_id TEXT, name TEXT, qty INTEGER, unit_price INTEGER, line_total INTEGER,
  commission INTEGER DEFAULT 0, seller_payout INTEGER DEFAULT 0, prep_status TEXT DEFAULT 'new');
CREATE TABLE IF NOT EXISTS payments(id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id), provider TEXT NOT NULL,
  reference TEXT UNIQUE NOT NULL, amount INTEGER NOT NULL, status TEXT NOT NULL, channel TEXT, created_at TEXT NOT NULL, verified_at TEXT);
CREATE TABLE IF NOT EXISTS commissions(id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT, store_id TEXT, product_id TEXT, kind TEXT NOT NULL, rate REAL, amount INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rider_position(rider_id TEXT PRIMARY KEY REFERENCES riders(id), order_id TEXT, lat REAL, lng REAL, accuracy REAL, updated_at TEXT);
CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, title TEXT, body TEXT, read INTEGER DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS product_requests(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT REFERENCES users(id) ON DELETE SET NULL, query TEXT NOT NULL, message TEXT, area TEXT, status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','sourced','closed')), created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drivers(id TEXT PRIMARY KEY, user_id TEXT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE, vehicle_type TEXT NOT NULL CHECK(vehicle_type IN ('motorbike','car')), plate TEXT, approved INTEGER NOT NULL DEFAULT 0, online INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS driver_positions(driver_id TEXT PRIMARY KEY REFERENCES drivers(id) ON DELETE CASCADE, lat REAL, lng REAL, accuracy REAL, updated_at TEXT);
CREATE TABLE IF NOT EXISTS rides(id TEXT PRIMARY KEY, number TEXT UNIQUE NOT NULL, passenger_id TEXT NOT NULL REFERENCES users(id), driver_id TEXT REFERENCES drivers(id),
  vehicle_type TEXT NOT NULL CHECK(vehicle_type IN ('motorbike','car')),
  status TEXT NOT NULL CHECK(status IN ('requested','accepted','arrived','in_progress','completed','cancelled')),
  pickup_label TEXT, pickup_lat REAL, pickup_lng REAL, dropoff_label TEXT, dropoff_lat REAL, dropoff_lng REAL,
  distance_km REAL, fare INTEGER NOT NULL, pin TEXT NOT NULL, payment_method TEXT NOT NULL DEFAULT 'cash', payment_status TEXT NOT NULL DEFAULT 'pay_on_arrival',
  live_lat REAL, live_lng REAL, live_accuracy REAL, live_updated_at TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT, cancel_reason TEXT);
CREATE INDEX IF NOT EXISTS idx_products_cat ON products(category, subcategory);
CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_items_store ON order_items(store_id);
"""

# ----------------------------------------------------------------- helpers
def now_iso(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def new_id(): return uuid.uuid4().hex
def sha(s): return hashlib.sha256(s.encode()).hexdigest()

class ApiError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg); self.status = status; self.msg = msg

def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    return c

def init_db(c, admin_email=None, admin_password=None):
    c.executescript(SCHEMA)
    # photo provenance: every photo records where it came from and the licence that allows its use (idempotent)
    have = {r[1] for r in c.execute("pragma table_info(product_images)")}
    for col, typ in (("source_name", "TEXT"), ("source_url", "TEXT"), ("licence_code", "TEXT"), ("licence", "TEXT"),
                     ("credit", "TEXT"), ("uploaded_by", "TEXT"), ("uploaded_at", "TEXT")):
        if col not in have: c.execute(f"alter table product_images add column {col} {typ}")
    # add any new categories to existing databases (idempotent)
    for parent, subs in CATEGORY_TREE.items():
        row = c.execute("select id from categories where name=? and parent_id is null", (parent,)).fetchone()
        if row is None:
            c.execute("insert into categories(name,parent_id) values(?,NULL)", (parent,))
            row = c.execute("select id from categories where name=? and parent_id is null", (parent,)).fetchone()
        for s in subs:
            c.execute("insert or ignore into categories(name,parent_id) values(?,?)", (s, row["id"]))
    for k, v in DEFAULT_SETTINGS.items():
        c.execute("insert or ignore into settings(key,value) values(?,?)", (k, v))
    if not c.execute("select 1 from categories").fetchone():
        for parent, subs in CATEGORY_TREE.items():
            c.execute("insert into categories(name,parent_id) values(?,NULL)", (parent,))
            pid = c.execute("select id from categories where name=? and parent_id is null", (parent,)).fetchone()["id"]
            for s in subs:
                c.execute("insert into categories(name,parent_id) values(?,?)", (s, pid))
    if not c.execute("select 1 from affiliate_retailers").fetchone():
        c.executemany("insert into affiliate_retailers(id,name,website,integration,notes,status) values(?,?,?,?,?,?)", [
            ("jumia", "Jumia Ghana", "https://www.jumia.com.gh", "manual_import",
             "Join affiliates.jumia.com, then import approved products here. Feed access is granted by Jumia after approval.", "pending"),
            ("amazon", "Amazon", "https://www.amazon.com", "creators_api_pending",
             "Needs an approved Associates account and 10 qualifying sales in 30 days before Creators API credentials are issued.", "pending"),
            ("kikuu", "Kikuu", "https://www.kikuu.com", "to_verify",
             "No public partner API confirmed. Apply for any partner/affiliate access, then import manually.", "pending"),
        ])
    if not c.execute("select 1 from promo_codes").fetchone():
        c.executemany("insert into promo_codes(code,percent,min_subtotal,active) values(?,?,?,1)",
                      [("WELCOME10", 10, 0), ("EGEC20", 20, 30000)])
    if not c.execute("select 1 from banners").fetchone():
        c.executemany("insert into banners(title,subtitle,link,position) values(?,?,?,?)", [
            ("Free delivery over GH₵500", "Groceries, electronics and more across Prampram, Accra & Tema", "#/shop", 1),
            ("Shop by floor", "Walk through the mall — food, TVs, fashion and home", "#/mall", 2),
        ])
    if admin_email and admin_password and not c.execute("select 1 from users where role='admin'").fetchone():
        uid = new_id()
        c.execute("insert into users(id,name,email,password_hash,role,created_at) values(?,?,?,?,'admin',?)",
                  (uid, "Platform Admin", admin_email.lower(), hash_pw(admin_password), now_iso()))
        log.info("Created admin account %s from environment", admin_email)
    c.commit()

# ----------------------------------------------------------------- security
def hash_pw(pw):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, PBKDF2_ITERS)
    return f"pbkdf2_sha256${salt.hex()}${dk.hex()}"

def check_pw(pw, stored):
    try:
        _, salt, hx = stored.split("$")
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), PBKDF2_ITERS)
    return hmac.compare_digest(dk.hex(), hx)

_hits, _hits_lock = {}, threading.Lock()
RATE_SCALE = float(os.environ.get("EGEC_RATE_SCALE", "1"))  # test-only knob; keep 1 in production

def rate_limit(key, limit, window=60):
    t = time.time()
    with _hits_lock:
        q = [x for x in _hits.get(key, []) if t - x < window]
        if len(q) >= limit * RATE_SCALE:
            _hits[key] = q
            raise ApiError(429, "Too many requests. Please wait a minute and try again.")
        q.append(t); _hits[key] = q

def sniff_image(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"): return "png"
    if data.startswith(b"\xff\xd8\xff"): return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP": return "webp"
    return None

# ----------------------------------------------------------------- validation
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
def clean_str(v, field, maxlen=200, required=True):
    if v is None or (isinstance(v, str) and not v.strip()):
        if required: raise ApiError(400, f"{field} is required")
        return None
    if not isinstance(v, str): raise ApiError(400, f"{field} must be text")
    v = v.strip()
    if len(v) > maxlen: raise ApiError(400, f"{field} is too long (max {maxlen} characters)")
    return v

def clean_email(v):
    e = clean_str(v, "Email", 120).lower()
    if not EMAIL_RE.match(e): raise ApiError(400, "Enter a valid email address")
    return e

def clean_phone(v, required=True):
    if v is None or str(v).strip() == "":
        if required: raise ApiError(400, "Phone number is required")
        return None
    p = re.sub(r"[\s\-()]", "", str(v))
    if p.startswith("+233"): p = "0" + p[4:]
    if not re.match(r"^0\d{9}$", p): raise ApiError(400, "Enter a Ghana phone number, e.g. 024 123 4567")
    return p

def clean_password(v):
    if not isinstance(v, str) or len(v) < 8 or len(v) > 128:
        raise ApiError(400, "Password must be 8–128 characters")
    if not re.search(r"[A-Za-z]", v) or not re.search(r"\d", v):
        raise ApiError(400, "Password must include at least one letter and one number")
    return v

def to_int(v, field, lo=0, hi=10**9):
    try: n = int(v)
    except (TypeError, ValueError): raise ApiError(400, f"{field} must be a whole number")
    if n < lo or n > hi: raise ApiError(400, f"{field} must be between {lo} and {hi}")
    return n

def ghs_to_pesewas(v, field, required=True):
    if v is None or v == "":
        if required: raise ApiError(400, f"{field} is required")
        return None
    try: f = float(v)
    except (TypeError, ValueError): raise ApiError(400, f"{field} must be a number")
    if f < 0 or f > 1_000_000: raise ApiError(400, f"{field} is out of range")
    return int(round(f * 100))

def clean_coords(lat, lng):
    if lat is None or lng is None or lat == "" or lng == "": return None, None
    try: la, lo = float(lat), float(lng)
    except (TypeError, ValueError): raise ApiError(400, "Invalid location")
    if not (-90 <= la <= 90 and -180 <= lo <= 180): raise ApiError(400, "Invalid location")
    return la, lo

def haversine_km(a_lat, a_lng, b_lat, b_lng):
    R = 6371.0
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lng - a_lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))

# ----------------------------------------------------------------- request context
ROUTES = []
def route(method, pattern):
    rx = re.compile("^" + pattern + "$")
    def deco(fn):
        ROUTES.append((method, rx, fn)); return fn
    return deco

class Raw:
    def __init__(self, data, ctype): self.data, self.ctype = data, ctype

class Ctx:
    def __init__(self, handler, method, path, query, raw, params):
        self.handler, self.method, self.path, self.query, self.raw, self.params = handler, method, path, query, raw, params
        self.ip = handler.client_address[0]
        self.conn = connect()
        self.user = None
        self.headers_out = []

    def json(self):
        if not self.raw: return {}
        try: d = json.loads(self.raw)
        except json.JSONDecodeError: raise ApiError(400, "Invalid JSON")
        if not isinstance(d, dict): raise ApiError(400, "Expected a JSON object")
        return d

    def arg(self, name, default=""):
        return (self.query.get(name) or [default])[0]

def public_user(u):
    return {"id": u["id"], "name": u["name"], "email": u["email"], "phone": u["phone"], "role": u["role"], "created_at": u["created_at"]}

def current_user(ctx):
    ck = ctx.handler.headers.get("Cookie", "")
    m = re.search(r"(?:^|;\s*)egec_session=([A-Za-z0-9_\-]+)", ck)
    if not m: return None
    row = ctx.conn.execute(
        "select u.* from sessions s join users u on u.id=s.user_id where s.token_hash=? and s.expires_at>? and u.deleted_at is null",
        (sha(m.group(1)), now_iso())).fetchone()
    return dict(row) if row else None

def need_user(ctx, roles=None):
    if not ctx.user: raise ApiError(401, "Please sign in to continue")
    if roles and ctx.user["role"] not in roles: raise ApiError(403, "You don't have permission to do that")
    return ctx.user

def start_session(ctx, uid):
    token = secrets.token_urlsafe(32)
    exp = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")
    ctx.conn.execute("insert into sessions(token_hash,user_id,expires_at) values(?,?,?)", (sha(token), uid, exp))
    cookie = f"egec_session={token}; Path=/; HttpOnly; SameSite={SESSION_SAMESITE}; Max-Age={SESSION_DAYS * 86400}"
    ctx.headers_out.append(("Set-Cookie", cookie))

def notify(c, user_id, title, body):
    c.execute("insert into notifications(user_id,title,body,created_at) values(?,?,?,?)", (user_id, title, body, now_iso()))

def sms_user(c, user_id, text, wa_key=None, wa_params=()):
    """Queue an SMS (and WhatsApp template, if enabled) to a user's account phone. Sent only after the commit."""
    row = c.execute("select phone from users where id=?", (user_id,)).fetchone()
    if row: integrations.queue(row["phone"], text, wa_key, wa_params)

# ----------------------------------------------------------------- auth
@route("POST", r"/api/auth/register")
def register(ctx):
    rate_limit(f"auth:{ctx.ip}", 30)
    b = ctx.json(); c = ctx.conn
    name = clean_str(b.get("name"), "Full name", 100)
    email = clean_email(b.get("email"))
    phone = clean_phone(b.get("phone"), required=True)
    pw = clean_password(b.get("password"))
    role = b.get("role", "customer")
    if role not in ("customer", "seller"): raise ApiError(400, "Choose customer or seller")
    if b.get("terms") is not True: raise ApiError(400, "Please accept the Terms of Service and Privacy Policy")
    if c.execute("select 1 from users where email=?", (email,)).fetchone():
        raise ApiError(409, "An account with this email already exists")
    uid = new_id()
    c.execute("insert into users(id,name,email,phone,password_hash,role,created_at) values(?,?,?,?,?,?,?)",
              (uid, name, email, phone, hash_pw(pw), role, now_iso()))
    start_session(ctx, uid)
    return 201, {"user": public_user(c.execute("select * from users where id=?", (uid,)).fetchone())}

@route("POST", r"/api/auth/login")
def login(ctx):
    rate_limit(f"auth:{ctx.ip}", 30)
    b = ctx.json(); c = ctx.conn
    email = clean_str(b.get("email"), "Email", 120).lower()
    pw = clean_str(b.get("password"), "Password", 128)
    u = c.execute("select * from users where email=? and deleted_at is null", (email,)).fetchone()
    if not u or not check_pw(pw, u["password_hash"]):
        raise ApiError(401, "Email or password is incorrect")
    start_session(ctx, u["id"])
    return {"user": public_user(u)}

@route("POST", r"/api/auth/logout")
def logout(ctx):
    m = re.search(r"egec_session=([A-Za-z0-9_\-]+)", ctx.handler.headers.get("Cookie", ""))
    if m: ctx.conn.execute("delete from sessions where token_hash=?", (sha(m.group(1)),))
    ctx.headers_out.append(("Set-Cookie", "egec_session=; Path=/; Max-Age=0; HttpOnly; SameSite=" + SESSION_SAMESITE))
    return {"ok": True}

@route("POST", r"/api/auth/forgot")
def forgot(ctx):
    rate_limit(f"auth:{ctx.ip}", 10)
    b = ctx.json(); c = ctx.conn
    email = clean_email(b.get("email"))
    u = c.execute("select * from users where email=? and deleted_at is null", (email,)).fetchone()
    if u:
        token = secrets.token_urlsafe(24)
        exp = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(timespec="seconds")
        c.execute("insert into password_resets(token_hash,user_id,expires_at) values(?,?,?)", (sha(token), u["id"], exp))
        if DEV_MODE:
            log.warning("DEV password reset for %s: token=%s (disable with EGEC_DEV=0 and wire an email provider)", email, token)
        # TODO production: send `token` via your email provider. Never return it in the API response.
    return {"ok": True, "message": "If that email is registered, a reset link has been sent. It expires in 30 minutes."}

@route("POST", r"/api/auth/reset")
def reset(ctx):
    rate_limit(f"auth:{ctx.ip}", 10)
    b = ctx.json(); c = ctx.conn
    token = clean_str(b.get("token"), "Reset token", 100)
    pw = clean_password(b.get("password"))
    r = c.execute("select * from password_resets where token_hash=? and used=0 and expires_at>?", (sha(token), now_iso())).fetchone()
    if not r: raise ApiError(400, "This reset link is invalid or has expired")
    c.execute("update users set password_hash=? where id=?", (hash_pw(pw), r["user_id"]))
    c.execute("update password_resets set used=1 where token_hash=?", (sha(token),))
    c.execute("delete from sessions where user_id=?", (r["user_id"],))
    return {"ok": True, "message": "Password updated. Please sign in with your new password."}

@route("GET", r"/api/me")
def me(ctx):
    if not ctx.user: return {"user": None}
    return {"user": public_user(ctx.user)}

@route("PATCH", r"/api/me")
def update_me(ctx):
    u = need_user(ctx); b = ctx.json()
    name = clean_str(b.get("name", u["name"]), "Full name", 100)
    phone = clean_phone(b.get("phone", u["phone"]), required=False)
    ctx.conn.execute("update users set name=?, phone=? where id=?", (name, phone, u["id"]))
    return {"user": public_user(ctx.conn.execute("select * from users where id=?", (u["id"],)).fetchone())}

@route("POST", r"/api/me/password")
def change_password(ctx):
    u = need_user(ctx); b = ctx.json()
    if not check_pw(clean_str(b.get("current"), "Current password", 128), u["password_hash"]):
        raise ApiError(400, "Current password is incorrect")
    ctx.conn.execute("update users set password_hash=? where id=?", (hash_pw(clean_password(b.get("new"))), u["id"]))
    return {"ok": True}

@route("DELETE", r"/api/me")
def delete_me(ctx):
    """Account deletion: personal data is removed or anonymised. Order records are kept for tax/legal retention."""
    u = need_user(ctx); b = ctx.json(); c = ctx.conn
    if not check_pw(clean_str(b.get("password"), "Password", 128), u["password_hash"]):
        raise ApiError(400, "Password is incorrect")
    if u["role"] == "seller" and c.execute("select 1 from orders o join order_items oi on oi.order_id=o.id join stores s on s.id=oi.store_id where s.owner_id=? and o.status not in ('delivered','cancelled')", (u["id"],)).fetchone():
        raise ApiError(409, "Finish or cancel your open orders before deleting your seller account")
    c.execute("delete from sessions where user_id=?", (u["id"],))
    c.execute("delete from wishlist where user_id=?", (u["id"],))
    c.execute("delete from cart_items where user_id=?", (u["id"],))
    c.execute("delete from notifications where user_id=?", (u["id"],))
    c.execute("update orders set customer_name='Deleted customer', customer_phone=NULL, address=NULL, lat=NULL, lng=NULL, live_lat=NULL, live_lng=NULL where customer_id=?", (u["id"],))
    c.execute("update stores set status='suspended', name='Deleted store' where owner_id=?", (u["id"],))
    c.execute("update users set name='Deleted user', email=?, phone=NULL, password_hash='-', deleted_at=? where id=?",
              (f"deleted+{u['id']}@invalid.local", now_iso(), u["id"]))
    ctx.headers_out.append(("Set-Cookie", "egec_session=; Path=/; Max-Age=0; HttpOnly; SameSite=" + SESSION_SAMESITE))
    return {"ok": True}

# ----------------------------------------------------------------- catalogue
SELECT_PRODUCT = """select p.*, s.name as store_name, s.area as store_area, s.status as store_status,
  s.publish_location as store_publish, s.lat as store_lat, s.lng as store_lng, s.id as store_key,
  r.name as retailer_name, r.website as retailer_website, r.status as retailer_status,
  (select avg(rating) from reviews v where v.product_id=p.id) as rating,
  (select count(*) from reviews v where v.product_id=p.id) as review_count,
  (select coalesce(sum(qty),0) from order_items oi where oi.product_id=p.id) as sold,
  (select url from product_images i where i.product_id=p.id order by position, id limit 1) as image
  from products p left join stores s on s.id=p.store_id left join affiliate_retailers r on r.id=p.affiliate_retailer_id"""
VISIBLE = "p.status='active' and (p.source!='seller' or s.status='approved') and (p.source!='affiliate' or r.status='approved')"

def product_out(r):
    d = dict(r)
    publish = bool(d.pop("store_publish", 0)) and d.get("store_status") == "approved"
    if not publish:
        d.pop("store_lat", None); d.pop("store_lng", None)
    d["store_published_location"] = publish
    d.pop("store_status", None); d.pop("retailer_status", None); d.pop("store_key", None)
    d["rating"] = round(d.get("rating") or 0, 1)
    d["review_count"] = d.get("review_count") or 0
    d["is_affiliate"] = d["source"] == "affiliate"
    d["in_stock"] = d["stock"] > 0
    return d

@route("GET", r"/api/meta")
def meta(ctx):
    c = ctx.conn
    cats = []
    for p in c.execute("select * from categories where parent_id is null order by id"):
        subs = [s["name"] for s in c.execute("select name from categories where parent_id=? order by id", (p["id"],))]
        cats.append({"name": p["name"], "subcategories": subs})
    retailers = [dict(r) for r in c.execute("select id,name,website,integration,notes from affiliate_retailers where status='approved'")]
    banners = [dict(r) for r in c.execute("select * from banners where active=1 order by position")]
    s = {r["key"]: r["value"] for r in c.execute("select key,value from settings")}
    return {"maps_key": os.environ.get("GOOGLE_MAPS_API_KEY") or None, "categories": cats, "areas": AREAS, "retailers": retailers, "banners": banners,
            "platform_name": s.get("platform_name"), "support_phone": s.get("support_phone") or "233572354554",
            "delivery": {"base": int(s["delivery_base"]), "per_km": int(s["delivery_per_km"]),
                         "free_over": int(s["free_delivery_over"])},
            "payment_mode": PAYMENT_MODE, "demo_mode": c.execute("select 1 from products where is_demo=1 limit 1").fetchone() is not None}

@route("GET", r"/api/products")
def list_products(ctx):
    c = ctx.conn; a = ctx.query
    where, params = [VISIBLE], []
    q = ctx.arg("q").strip()
    if q:
        where.append("(p.name like ? or p.description like ? or p.brand like ? or p.category like ? or p.subcategory like ?)")
        params += [f"%{q}%"] * 5
    if ctx.arg("category"):
        where.append("(p.category=? or p.subcategory=?)"); params += [ctx.arg("category")] * 2
    if ctx.arg("source") in ("own", "seller", "affiliate"):
        where.append("p.source=?"); params.append(ctx.arg("source"))
    if ctx.arg("min_price"): where.append("p.price>=?"); params.append(ghs_to_pesewas(ctx.arg("min_price"), "Min price"))
    if ctx.arg("max_price"): where.append("p.price<=?"); params.append(ghs_to_pesewas(ctx.arg("max_price"), "Max price"))
    if ctx.arg("min_rating"): where.append("coalesce((select avg(rating) from reviews v where v.product_id=p.id),0)>=?"); params.append(float(ctx.arg("min_rating")))
    if ctx.arg("store"): where.append("p.store_id=?"); params.append(ctx.arg("store"))
    if ctx.arg("in_stock") == "1": where.append("p.stock>0")
    if ctx.arg("on_sale") == "1": where.append("p.old_price > p.price")
    sort = {"price_asc": "p.price asc", "price_desc": "p.price desc", "rating": "rating desc, review_count desc",
            "newest": "p.created_at desc", "discount": "(1.0 - p.price*1.0/nullif(p.old_price,0)) desc"}.get(ctx.arg("sort"), "sold desc, p.created_at desc")
    page = max(1, to_int(ctx.arg("page", "1") or 1, "Page", 1, 10000))
    limit = 24
    sql = SELECT_PRODUCT + " where " + " and ".join(where)
    total = c.execute("select count(*) from (" + sql + ")", params).fetchone()[0]
    rows = c.execute(sql + f" order by {sort} limit ? offset ?", params + [limit, (page - 1) * limit]).fetchall()
    return {"products": [product_out(r) for r in rows], "total": total, "page": page, "pages": max(1, math.ceil(total / limit))}

@route("GET", r"/api/stores")
def public_stores(ctx):
    rows = ctx.conn.execute("""select s.id, s.name, s.description, s.category, s.area, s.publish_location, s.lat, s.lng,
        (select count(*) from products p where p.store_id=s.id and p.status='active') as products
        from stores s where s.status='approved' order by s.name""").fetchall()
    out = []
    for r in rows:
        d = dict(r); pub = bool(d.pop("publish_location"))
        if not pub: d.pop("lat"); d.pop("lng")
        out.append(d)
    return {"stores": out}

@route("GET", r"/api/products/(?P<pid>[^/]+)")
def get_product(ctx):
    c = ctx.conn; pid = ctx.params["pid"]
    r = c.execute(SELECT_PRODUCT + f" where p.id=? and {VISIBLE}", (pid,)).fetchone()
    if not r: raise ApiError(404, "This product is not available")
    images = [x["url"] for x in c.execute("select url from product_images where product_id=? order by position,id", (pid,))]
    credits = [dict(x) for x in c.execute("select url, source_name, source_url, licence, credit from product_images where product_id=? order by position,id", (pid,))]
    reviews = [dict(x) for x in c.execute("""select v.rating, v.body, v.created_at, substr(u.name,1,1)||'***' as reviewer
        from reviews v join users u on u.id=v.user_id where v.product_id=? order by v.id desc limit 20""", (pid,))]
    related = [product_out(x) for x in c.execute(SELECT_PRODUCT + f" where p.category=? and p.id!=? and {VISIBLE} order by sold desc limit 8", (r["category"], pid))]
    out = product_out(r); out["images"] = images or ([r["image"]] if r["image"] else []); out["image_credits"] = credits; out["reviews"] = reviews; out["related"] = related
    return {"product": out}

@route("GET", r"/api/search/suggest")
def suggest(ctx):
    q = ctx.arg("q").strip()
    if len(q) < 2: return {"suggestions": []}
    names = [r["name"] for r in ctx.conn.execute(SELECT_PRODUCT + f" where {VISIBLE} and p.name like ? order by sold desc limit 8", (f"%{q}%",))]
    cats = [r["name"] for r in ctx.conn.execute("select name from categories where name like ? limit 3", (f"%{q}%",))]
    return {"suggestions": names + cats}

@route("POST", r"/api/products/(?P<pid>[^/]+)/reviews")
def add_review(ctx):
    u = need_user(ctx, ("customer",)); b = ctx.json(); c = ctx.conn; pid = ctx.params["pid"]
    rating = to_int(b.get("rating"), "Rating", 1, 5)
    body = clean_str(b.get("body"), "Review", 1000, required=False)
    bought = c.execute("""select 1 from orders o join order_items oi on oi.order_id=o.id
        where o.customer_id=? and oi.product_id=? and o.status='delivered'""", (u["id"], pid)).fetchone()
    if not bought: raise ApiError(403, "Only customers who received this product can review it")
    try:
        c.execute("insert into reviews(product_id,user_id,rating,body,created_at) values(?,?,?,?,?)", (pid, u["id"], rating, body, now_iso()))
    except sqlite3.IntegrityError:
        raise ApiError(409, "You have already reviewed this product")
    return 201, {"ok": True}

@route("POST", r"/api/products/(?P<pid>[^/]+)/enquiries")
def product_enquiry(ctx):
    u = need_user(ctx, ("customer",)); b = ctx.json(); c = ctx.conn; pid = ctx.params["pid"]
    p = c.execute("select store_id from products p left join stores s on s.id=p.store_id left join affiliate_retailers r on r.id=p.affiliate_retailer_id where p.id=? and " + VISIBLE, (pid,)).fetchone()
    if not p: raise ApiError(404, "Product not found")
    msg = clean_str(b.get("message"), "Message", 800)
    c.execute("insert into enquiries(product_id,store_id,user_id,message,created_at) values(?,?,?,?,?)", (pid, p["store_id"], u["id"], msg, now_iso()))
    return 201, {"ok": True, "message": "Message sent to the seller. They usually reply within 24 hours."}

# ----------------------------------------------------------------- wishlist & cart
@route("GET", r"/api/wishlist")
def get_wishlist(ctx):
    u = need_user(ctx, ("customer", "seller", "admin", "rider"))
    rows = ctx.conn.execute(SELECT_PRODUCT + f" join wishlist w on w.product_id=p.id where w.user_id=? and {VISIBLE}", (u["id"],)).fetchall()
    return {"products": [product_out(r) for r in rows]}

@route("PUT", r"/api/wishlist/(?P<pid>[^/]+)")
def set_wishlist(ctx):
    u = need_user(ctx); on = bool(ctx.json().get("on", True))
    if on: ctx.conn.execute("insert or ignore into wishlist(user_id,product_id) values(?,?)", (u["id"], ctx.params["pid"]))
    else: ctx.conn.execute("delete from wishlist where user_id=? and product_id=?", (u["id"], ctx.params["pid"]))
    return {"ok": True}

def cart_lines(c, uid):
    rows = c.execute(SELECT_PRODUCT.replace("select p.*,", "select p.*, ci.qty as qty,", 1) +
                     " join cart_items ci on ci.product_id=p.id where ci.user_id=? order by ci.rowid", (uid,)).fetchall()
    out = []
    for r in rows:
        d = product_out(r)
        d["available"] = (r["status"] == "active" and (r["source"] != "seller" or r["store_status"] == "approved")
                          and (r["source"] != "affiliate" or r["retailer_status"] == "approved"))
        d["line_total"] = d["price"] * d["qty"]
        out.append(d)
    return out

@route("GET", r"/api/cart")
def get_cart(ctx):
    u = need_user(ctx, ("customer",))
    lines = cart_lines(ctx.conn, u["id"])
    return {"items": lines, "count": sum(l["qty"] for l in lines), "subtotal": sum(l["line_total"] for l in lines)}

@route("PUT", r"/api/cart/(?P<pid>[^/]+)")
def set_cart(ctx):
    u = need_user(ctx, ("customer",)); c = ctx.conn; pid = ctx.params["pid"]
    qty = to_int(ctx.json().get("qty"), "Quantity", 0, 99)
    p = c.execute(SELECT_PRODUCT + f" where p.id=? and {VISIBLE}", (pid,)).fetchone()
    if not p: raise ApiError(404, "This product is not available")
    if p["source"] == "affiliate":
        raise ApiError(400, f"This item is sold by {p['retailer_name']}. Open the product page to buy it on their site.")
    if qty > p["stock"]: raise ApiError(409, f"Only {p['stock']} left in stock")
    if qty == 0: c.execute("delete from cart_items where user_id=? and product_id=?", (u["id"], pid))
    else: c.execute("insert into cart_items(user_id,product_id,qty) values(?,?,?) on conflict(user_id,product_id) do update set qty=excluded.qty", (u["id"], pid, qty))
    return get_cart(ctx)

def build_quote(c, uid, promo, method, lat, lng):
    lines = cart_lines(c, uid)
    if not lines: raise ApiError(400, "Your cart is empty")
    subtotal = 0; qlines = []
    for l in lines:
        if l["source"] == "affiliate": raise ApiError(400, f"“{l['name']}” is sold by {l['retailer_name']}. Remove it and buy on their site.")
        if not l["available"]: raise ApiError(409, f"“{l['name']}” is no longer available. Remove it to continue.")
        if l["stock"] < l["qty"]: raise ApiError(409, f"Only {l['stock']} of “{l['name']}” left in stock")
        subtotal += l["line_total"]; qlines.append(l)
    discount, promo_code = 0, None
    if promo and str(promo).strip():
        code = str(promo).strip().upper()
        p = c.execute("select * from promo_codes where code=? and active=1", (code,)).fetchone()
        if not p: raise ApiError(400, "That promo code is not valid")
        if subtotal < p["min_subtotal"]: raise ApiError(400, f"This code needs a basket of at least GH₵{p['min_subtotal'] / 100:,.0f}")
        discount = subtotal * p["percent"] // 100; promo_code = code
    s = {r["key"]: r["value"] for r in c.execute("select key,value from settings")}
    fee, distance = 0, None
    if method == "rider":
        if subtotal - discount < int(s["free_delivery_over"]):
            if lat is not None:
                distance = haversine_km(float(s["hub_lat"]), float(s["hub_lng"]), lat, lng)
            else:
                distance = float(s["fee_fallback_km"])
            if distance > 40: raise ApiError(400, "This address is outside our delivery range. Choose store pickup or another address.")
            fee = int(s["delivery_base"]) + int(round(distance * int(s["delivery_per_km"])))
    total = subtotal - discount + fee
    return {"lines": qlines, "subtotal": subtotal, "discount": discount, "promo": promo_code, "delivery_fee": fee,
            "distance_km": round(distance, 2) if distance is not None else None, "total": total, "settings": s}

@route("POST", r"/api/checkout/quote")
def quote(ctx):
    u = need_user(ctx, ("customer",)); b = ctx.json()
    method = b.get("delivery_method", "rider")
    if method not in ("rider", "pickup"): raise ApiError(400, "Invalid delivery method")
    lat, lng = clean_coords(b.get("lat"), b.get("lng"))
    q = build_quote(ctx.conn, u["id"], b.get("promo"), method, lat, lng)
    return {k: q[k] for k in ("subtotal", "discount", "promo", "delivery_fee", "distance_km", "total")}

# ----------------------------------------------------------------- payments
def paystack_call(method, path, payload=None):
    if not PAYSTACK_SECRET: raise ApiError(503, "Live payments are not configured yet")
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request("https://api.paystack.co" + path, method=method, data=data,
                                 headers={"Authorization": f"Bearer {PAYSTACK_SECRET}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        log.error("Paystack %s %s failed: %s", method, path, e)
        raise ApiError(502, "The payment provider is unavailable right now. Please try again.")

def start_payment(c, user, ref, amount, pay):
    if PAYMENT_MODE == "paystack":
        channels = ["mobile_money"] if pay == "momo" else ["card"]
        payload = {"email": user["email"], "amount": amount, "currency": "GHS", "reference": ref, "channels": channels}
        if PUBLIC_URL: payload["callback_url"] = PUBLIC_URL.rstrip("/") + "/#/orders"
        res = paystack_call("POST", "/transaction/initialize", payload)
        if not res.get("status"): raise ApiError(502, "Could not start payment. Please try again.")
        return {"provider": "paystack", "authorization_url": res["data"]["authorization_url"]}
    return {"provider": "mock", "reference": ref, "note": "TEST MODE — no money moves. Confirm the test payment to continue."}

def mark_paid(c, ref, channel=None):
    p = c.execute("select * from payments where reference=?", (ref,)).fetchone()
    if not p: return None
    if p["status"] == "success": return p
    c.execute("update payments set status='success', verified_at=?, channel=? where id=?", (now_iso(), channel, p["id"]))
    ts = now_iso()
    c.execute("update orders set payment_status='paid', status=case when status='awaiting_payment' then 'confirmed' else status end, updated_at=? where id=?", (ts, p["order_id"]))
    o = c.execute("select * from orders where id=?", (p["order_id"],)).fetchone()
    notify(c, o["customer_id"], "Payment received", f"We have received your payment for order {o['number']}.")
    integrations.queue(o["customer_phone"], f"Easy Go Easy Come: we received your payment for order {o['number']}. We are on it.", "payment_received", (o["number"],))
    notify_sellers(c, o["id"], o["number"])
    return p

def notify_sellers(c, order_id, number):
    rows = c.execute("""select distinct s.owner_id, s.phone as store_phone, u.phone as owner_phone from order_items oi
                        join stores s on s.id=oi.store_id join users u on u.id=s.owner_id where oi.order_id=?""", (order_id,)).fetchall()
    for s in rows:
        notify(c, s["owner_id"], "New order", f"Order {number} includes your products. Start preparing it.")
        integrations.queue(s["store_phone"] or s["owner_phone"], f"Easy Go Easy Come: new order {number} includes your products. Please start preparing it.", "new_order", (number,))

def expire_unpaid(c):
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=ORDER_HOLD_MINUTES)).isoformat(timespec="seconds")
    stale = c.execute("select id from orders where status='awaiting_payment' and created_at<?", (cutoff,)).fetchall()
    for o in stale:
        restock(c, o["id"])
        c.execute("update orders set status='cancelled', cancel_reason='Payment not completed in time', updated_at=? where id=?", (now_iso(), o["id"]))
        c.execute("update payments set status='expired' where order_id=? and status='pending'", (o["id"],))

def restock(c, order_id):
    for it in c.execute("select product_id, qty from order_items where order_id=?", (order_id,)).fetchall():
        c.execute("update products set stock=stock+? where id=?", (it["qty"], it["product_id"]))

@route("POST", r"/api/webhooks/paystack")
def paystack_webhook(ctx):
    if PAYMENT_MODE != "paystack" or not PAYSTACK_SECRET: raise ApiError(404, "Not found")
    sig = ctx.handler.headers.get("x-paystack-signature", "")
    expected = hmac.new(PAYSTACK_SECRET.encode(), ctx.raw, hashlib.sha512).hexdigest()
    if not hmac.compare_digest(sig, expected): raise ApiError(401, "Invalid signature")
    ev = json.loads(ctx.raw or b"{}")
    if ev.get("event") == "charge.success":
        ref = ev.get("data", {}).get("reference", "")
        # Never trust the webhook body alone: verify the transaction with Paystack.
        v = paystack_call("GET", "/transaction/verify/" + urllib.parse.quote(ref, safe=""))
        data = v.get("data") or {}
        p = ctx.conn.execute("select * from payments where reference=?", (ref,)).fetchone()
        if p and data.get("status") == "success" and int(data.get("amount", -1)) == int(p["amount"]):
            mark_paid(ctx.conn, ref, data.get("channel"))
    return {"received": True}

@route("POST", r"/api/payments/mock/(?P<ref>[^/]+)/confirm")
def mock_confirm(ctx):
    """TEST MODE ONLY: simulates a successful payment so the full flow can be tested without money."""
    if PAYMENT_MODE != "mock": raise ApiError(404, "Not found")
    u = need_user(ctx, ("customer",))
    p = ctx.conn.execute("select p.* from payments p join orders o on o.id=p.order_id where p.reference=? and o.customer_id=?", (ctx.params["ref"], u["id"])).fetchone()
    if not p: raise ApiError(404, "Payment not found")
    mark_paid(ctx.conn, p["reference"], "mock")
    return {"ok": True, "message": "Test payment confirmed."}

# ----------------------------------------------------------------- orders
@route("POST", r"/api/orders")
def create_order(ctx):
    u = need_user(ctx, ("customer",)); b = ctx.json(); c = ctx.conn
    method = b.get("delivery_method", "rider")
    if method not in ("rider", "pickup"): raise ApiError(400, "Invalid delivery method")
    pay = b.get("payment_method", "momo")
    if pay not in ("momo", "card", "cod"): raise ApiError(400, "Invalid payment method")
    name = clean_str(b.get("customer_name") or u["name"], "Name", 100)
    phone = clean_phone(b.get("phone") or u["phone"], required=True)
    area = clean_str(b.get("area"), "Delivery area", 80, required=(method == "rider"))
    address = clean_str(b.get("address"), "Address", 200, required=False) or ""
    lat, lng = clean_coords(b.get("lat"), b.get("lng"))
    if method == "rider" and lat is None and not address:
        raise ApiError(400, "Pick your delivery spot on the map, use GPS, or type an address")
    expire_unpaid(c)
    q = build_quote(c, u["id"], b.get("promo"), method, lat, lng)
    order_id = new_id(); ts = now_iso()
    number = "EGEC-" + datetime.now().strftime("%y%m%d") + "-" + secrets.token_hex(3).upper()
    code = f"{secrets.randbelow(10000):04d}"
    for l in q["lines"]:
        cur = c.execute("update products set stock=stock-? where id=? and stock>=?", (l["qty"], l["id"], l["qty"]))
        if cur.rowcount != 1: raise ApiError(409, f"“{l['name']}” just sold out. Please review your cart.")
    status = "awaiting_payment" if pay != "cod" else "confirmed"
    payment_status = "unpaid" if pay != "cod" else "cod_pending"
    ref = None; checkout = None
    if pay != "cod":
        ref = f"egec_{order_id[:16]}_{secrets.token_hex(4)}"
        checkout = start_payment(c, u, ref, q["total"], pay)
    c.execute("""insert into orders(id,number,customer_id,status,payment_method,payment_status,delivery_method,subtotal,discount,
        delivery_fee,total,promo,customer_name,customer_phone,area,address,lat,lng,distance_km,delivery_code,created_at,updated_at)
        values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (order_id, number, u["id"], status, pay, payment_status, method, q["subtotal"], q["discount"], q["delivery_fee"], q["total"],
         q["promo"], name, phone, area, address, lat, lng, q["distance_km"], code, ts, ts))
    for l in q["lines"]:
        store = c.execute("select * from stores where id=?", (l["store_id"],)).fetchone() if l["store_id"] else None
        if l["source"] == "own" or not store:
            rate = 1.0
            kind = "own"
        else:
            rate = store["commission_rate"] if store["commission_rate"] is not None else float(q["settings"]["commission_pct"]) / 100
            kind = "marketplace"
        comm = int(round(l["line_total"] * rate))
        c.execute("insert into order_items(order_id,product_id,store_id,name,qty,unit_price,line_total,commission,seller_payout) values(?,?,?,?,?,?,?,?,?)",
                  (order_id, l["id"], l["store_id"], l["name"], l["qty"], l["price"], l["line_total"], comm, l["line_total"] - comm))
        c.execute("insert into commissions(order_id,store_id,product_id,kind,rate,amount,created_at) values(?,?,?,?,?,?,?)",
                  (order_id, l["store_id"], l["id"], kind, rate, comm, ts))
    if ref:
        c.execute("insert into payments(id,order_id,provider,reference,amount,status,created_at) values(?,?,?,?,?,?,?)",
                  (new_id(), order_id, PAYMENT_MODE, ref, q["total"], "pending", ts))
    c.execute("delete from cart_items where user_id=?", (u["id"],))
    notify(c, u["id"], "Order placed", f"Order {number} is waiting for payment." if ref else f"Order {number} confirmed. Pay on delivery.")
    if not ref:
        notify_sellers(c, order_id, number)
        integrations.queue(phone, f"Easy Go Easy Come: order {number} is confirmed. Pay GHS {q['total'] / 100:.2f} on delivery.", "order_confirmed", (number, f"{q['total'] / 100:.2f}"))
    o = c.execute("select * from orders where id=?", (order_id,)).fetchone()
    return 201, {"order": order_view(c, o, u), "checkout": checkout, "delivery_code": code}

def order_items_for(c, order_id, store_id=None):
    sql = """select oi.*, s.name as store_name, p.image as image from order_items oi left join stores s on s.id=oi.store_id
             left join (select product_id, url as image from product_images group by product_id) p on p.product_id=oi.product_id where oi.order_id=?"""
    args = [order_id]
    if store_id: sql += " and oi.store_id=?"; args.append(store_id)
    return [dict(r) for r in c.execute(sql, args)]

ORDER_PUBLIC = ("id", "number", "status", "payment_method", "payment_status", "delivery_method", "subtotal", "discount",
                "delivery_fee", "total", "promo", "area", "distance_km", "created_at", "updated_at", "delivered_at", "share_active", "cancel_reason")

def rider_for(c, user):
    return c.execute("select * from riders where user_id=?", (user["id"],)).fetchone() if user and user["role"] == "rider" else None

def order_view(c, o, viewer):
    out = {k: o[k] for k in ORDER_PUBLIC}
    out["share_active"] = bool(o["share_active"])
    role, uid = viewer["role"], viewer["id"]
    is_owner = o["customer_id"] == uid
    rider = rider_for(c, viewer)
    is_assigned = bool(rider and o["rider_id"] == rider["id"])
    if role == "seller":
        store = c.execute("select id from stores where owner_id=?", (uid,)).fetchone()
        out["items"] = order_items_for(c, o["id"], store["id"] if store else "__none__")
        out["fulfilment_status"] = "ready" if out["items"] and all(i["prep_status"] == "ready" for i in out["items"]) else "open"
        return out
    out["items"] = order_items_for(c, o["id"])
    out["rider_id"] = o["rider_id"]
    if is_owner or role == "admin" or is_assigned:
        out.update(customer_name=o["customer_name"], customer_phone=o["customer_phone"], address=o["address"], lat=o["lat"], lng=o["lng"])
    if is_owner or role == "admin":
        out["delivery_code"] = o["delivery_code"] if is_owner else None
    if o["rider_id"]:
        r = c.execute("select r.id, u.name, r.vehicle from riders r join users u on u.id=r.user_id where r.id=?", (o["rider_id"],)).fetchone()
        out["rider"] = {"name": r["name"], "vehicle": r["vehicle"]} if r else None
    return out

@route("GET", r"/api/orders")
def my_orders(ctx):
    u = need_user(ctx, ("customer",))
    rows = ctx.conn.execute("select * from orders where customer_id=? order by created_at desc limit 100", (u["id"],)).fetchall()
    return {"orders": [order_view(ctx.conn, r, u) for r in rows]}

@route("GET", r"/api/orders/(?P<oid>[^/]+)")
def get_order(ctx):
    u = need_user(ctx); c = ctx.conn; oid = ctx.params["oid"]
    o = c.execute("select * from orders where id=? or number=?", (oid, oid)).fetchone()
    if not o: raise ApiError(404, "Order not found")
    allowed = o["customer_id"] == u["id"] or u["role"] == "admin"
    if u["role"] == "seller": allowed = c.execute("select 1 from order_items oi join stores s on s.id=oi.store_id where oi.order_id=? and s.owner_id=?", (o["id"], u["id"])).fetchone() is not None
    if u["role"] == "rider": allowed = (rider_for(c, u) is not None and o["rider_id"] == rider_for(c, u)["id"])
    if not allowed: raise ApiError(404, "Order not found")
    return {"order": order_view(c, o, u)}

@route("POST", r"/api/orders/(?P<oid>[^/]+)/cancel")
def cancel_order(ctx):
    u = need_user(ctx, ("customer",)); c = ctx.conn
    o = c.execute("select * from orders where id=? and customer_id=?", (ctx.params["oid"], u["id"])).fetchone()
    if not o: raise ApiError(404, "Order not found")
    if o["status"] not in ("awaiting_payment", "confirmed", "preparing"):
        raise ApiError(409, "This order can no longer be cancelled. Contact support.")
    restock(c, o["id"])
    refund = "refund_required" if o["payment_status"] == "paid" else o["payment_status"]
    c.execute("update orders set status='cancelled', payment_status=?, cancel_reason='Cancelled by customer', share_active=0, live_lat=NULL, live_lng=NULL, updated_at=? where id=?", (refund, now_iso(), o["id"]))
    notify(c, u["id"], "Order cancelled", f"Order {o['number']} was cancelled." + (" A refund will be processed." if refund == "refund_required" else ""))
    return {"ok": True}

@route("POST", r"/api/orders/(?P<oid>[^/]+)/location-sharing")
def location_sharing(ctx):
    """Customer-controlled live location. Starts/stops only on the customer's explicit action. Stops automatically when delivered."""
    u = need_user(ctx, ("customer",)); c = ctx.conn; b = ctx.json()
    o = c.execute("select * from orders where id=? and customer_id=?", (ctx.params["oid"], u["id"])).fetchone()
    if not o: raise ApiError(404, "Order not found")
    active = bool(b.get("active"))
    if not active or o["status"] in ("delivered", "cancelled"):
        c.execute("update orders set share_active=0, live_lat=NULL, live_lng=NULL, live_accuracy=NULL, live_updated_at=NULL where id=?", (o["id"],))
        return {"ok": True, "share_active": False}
    if o["delivery_method"] != "rider": raise ApiError(400, "Live location is only used for rider deliveries")
    lat, lng = clean_coords(b.get("lat"), b.get("lng"))
    if lat is None: raise ApiError(400, "Location is required to share")
    acc = float(b.get("accuracy") or 0)
    c.execute("update orders set share_active=1, live_lat=?, live_lng=?, live_accuracy=?, live_updated_at=? where id=?", (lat, lng, acc, now_iso(), o["id"]))
    return {"ok": True, "share_active": True}

@route("GET", r"/api/orders/(?P<oid>[^/]+)/tracking")
def tracking(ctx):
    u = need_user(ctx); c = ctx.conn
    o = c.execute("select * from orders where id=? or number=?", (ctx.params["oid"], ctx.params["oid"])).fetchone()
    if not o: raise ApiError(404, "Order not found")
    rider = rider_for(c, u)
    if not (o["customer_id"] == u["id"] or u["role"] == "admin" or (rider and o["rider_id"] == rider["id"])):
        raise ApiError(404, "Order not found")
    s = {r["key"]: r["value"] for r in c.execute("select key,value from settings")}
    out = {"number": o["number"], "status": o["status"], "delivery_method": o["delivery_method"],
           "updated_at": o["updated_at"], "destination": None, "pickup": None, "rider": None,
           "customer_live": None, "eta_minutes": None, "distance_km": None}
    if o["status"] == "delivered" or o["status"] == "cancelled":
        return {"tracking": out}
    if o["lat"] is not None and o["lng"] is not None:
        out["destination"] = {"lat": o["lat"], "lng": o["lng"], "label": o["area"]}
    if o["rider_id"]:
        out["rider"] = None
        r = c.execute("select rp.*, u.name, rd.vehicle from rider_position rp join riders rd on rd.id=rp.rider_id join users u on u.id=rd.user_id where rp.rider_id=?", (o["rider_id"],)).fetchone()
        if r and r["order_id"] == o["id"]:
            stale = (datetime.now(timezone.utc) - datetime.fromisoformat(r["updated_at"])).total_seconds() > 120
            out["rider"] = {"name": r["name"], "vehicle": r["vehicle"], "lat": r["lat"], "lng": r["lng"],
                            "accuracy": r["accuracy"], "updated_at": r["updated_at"], "stale": stale}
            # destination: the customer's live spot while they are sharing (more precise), else the saved drop-off pin
            dest = None
            if o["share_active"] and o["live_lat"] is not None and o["live_updated_at"] and \
                    (datetime.now(timezone.utc) - datetime.fromisoformat(o["live_updated_at"])).total_seconds() < 120:
                dest = (o["live_lat"], o["live_lng"])
            elif o["lat"] is not None and o["lng"] is not None:
                dest = (o["lat"], o["lng"])
            if dest and not stale:
                d = haversine_km(r["lat"], r["lng"], dest[0], dest[1])
                out["distance_km"] = round(d, 2)
                out["eta_minutes"] = max(1, round(d / float(s["rider_speed_kmh"]) * 60))
    # pickup: store location only if the seller has chosen to publish it
    first = c.execute("select s.* from order_items oi join stores s on s.id=oi.store_id where oi.order_id=? limit 1", (o["id"],)).fetchone()
    if first:
        out["pickup"] = {"label": first["name"], "area": first["area"], "address": first["address"],
                         "lat": first["lat"] if first["publish_location"] else None, "lng": first["lng"] if first["publish_location"] else None}
    live_fresh = bool(o["live_updated_at"]) and (datetime.now(timezone.utc) - datetime.fromisoformat(o["live_updated_at"])).total_seconds() < 120
    if o["share_active"] and live_fresh and o["live_lat"] is not None and (o["customer_id"] == u["id"] or (rider and o["rider_id"] == rider["id"]) or u["role"] == "admin"):
        out["customer_live"] = {"lat": o["live_lat"], "lng": o["live_lng"], "accuracy": o["live_accuracy"], "updated_at": o["live_updated_at"]}
    return {"tracking": out}

# ----------------------------------------------------------------- notifications & enquiries

# ----------------------------------------------------------------- v4: electronics range (demo placeholders)
# (subcategory, name, brand, price GH₵, old price GH₵, stock, description). Prices are placeholders.
CATALOG_V2 = [
    ("Phones", "Samsung Galaxy A15 (128GB)", "Samsung", 1790, 2100, 18, "6.5-inch display, 50MP triple camera, 5000mAh battery."),
    ("Phones", "Apple iPhone 15 (128GB)", "Apple", 7990, 8999, 6, "6.1-inch Super Retina XDR display, A16 chip, USB-C."),
    ("Phones", "Tecno Spark 20 (128GB)", "Tecno", 799, 999, 35, "6.6-inch FHD+ display, 5000mAh battery, 50MP camera."),
    ("Phones", "Infinix Hot 40i (128GB)", "Infinix", 749, 899, 30, "6.56-inch HD+ display, 5000mAh battery, 50MP AI camera."),
    ("Phones", "itel A70 (128GB)", "itel", 499, 599, 40, "6.6-inch display, long-lasting battery, budget smartphone."),
    ("Phones", "Google Pixel 8a (128GB)", "Google", 4390, 4990, 5, "6.1-inch OLED display, Tensor G3, Pixel camera features."),
    ("Phones", "Xiaomi Redmi 13 (128GB)", "Xiaomi", 1290, 1490, 22, "6.79-inch display, 108MP camera, 5030mAh battery."),
    ("Laptops", "HP 15 Laptop (Intel i5, 8GB, 512GB SSD)", "HP", 4590, 5290, 7, "15.6-inch display, Windows 11, for work and study."),
    ("Laptops", "Lenovo IdeaPad Slim 3 (Ryzen 5, 8GB, 512GB)", "Lenovo", 4290, 4850, 6, "14-inch display, lightweight, good battery life."),
    ("Laptops", "Dell Inspiron 15 (Intel i7, 16GB, 512GB)", "Dell", 6890, 7590, 4, "15.6-inch FHD display, 16GB RAM for multitasking."),
    ("Laptops", "Acer Aspire 5 (Intel i5, 8GB, 512GB)", "Acer", 4190, 4700, 8, "15.6-inch display, backlit keyboard, Windows 11."),
    ("Laptops", "Apple MacBook Air 13 (M2, 8GB, 256GB)", "Apple", 8990, 9990, 3, "13.6-inch Liquid Retina display, M2 chip."),
    ("Televisions", "Samsung 43-inch Crystal UHD 4K Smart TV", "Samsung", 3290, 3990, 10, "4K UHD, smart apps, HDR."),
    ("Televisions", "LG 55-inch 4K UHD Smart TV", "LG", 4590, 5290, 8, "4K UHD with webOS smart platform."),
    ("Televisions", "Hisense 32-inch HD Smart TV", "Hisense", 1390, 1690, 15, "HD display with smart apps and built-in Wi-Fi."),
    ("Televisions", "TCL 65-inch QLED 4K Google TV", "TCL", 6490, 7490, 4, "QLED panel, Google TV, Dolby Audio."),
    ("Televisions", "Sony Bravia 50-inch 4K LED TV", "Sony", 5390, 6190, 5, "4K processing, Google TV."),
    ("Audio", "JBL Tune 510BT Wireless Headphones", "JBL", 349, 429, 30, "On-ear Bluetooth headphones, long battery life."),
    ("Audio", "Sony WH-1000XM5 Noise-Cancelling Headphones", "Sony", 3290, 3790, 6, "Noise cancelling, long battery life."),
    ("Audio", "Apple AirPods (4th generation)", "Apple", 1490, 1690, 12, "Wireless earbuds with active noise cancellation."),
    ("Audio", "JBL Flip 6 Portable Bluetooth Speaker", "JBL", 1190, 1390, 14, "Waterproof portable speaker with strong bass."),
    ("Audio", "Anker Soundcore Motion 300 Speaker", "Anker", 890, 1050, 10, "Hi-Res audio speaker with app equaliser."),
    ("Tablets", "Samsung Galaxy Tab A9 (64GB)", "Samsung", 1390, 1590, 12, "8.7-inch display, long battery, study mode."),
    ("Tablets", "Apple iPad 10th generation (64GB)", "Apple", 4390, 4890, 5, "10.9-inch Liquid Retina display, A14 Bionic."),
    ("Tablets", "Lenovo Tab M10 (4GB, 64GB)", "Lenovo", 990, 1190, 9, "10.1-inch display, Dolby Atmos speakers."),
    ("Gaming", "Sony PlayStation 5 Slim Console", "Sony", 5990, 6590, 4, "Fast SSD, 4K gaming, disc drive model."),
    ("Gaming", "Microsoft Xbox Series S (512GB)", "Microsoft", 3290, 3690, 5, "Compact console for 1440p gaming."),
    ("Gaming", "Nintendo Switch OLED Model", "Nintendo", 3990, 4390, 6, "7-inch OLED screen, handheld and TV modes."),
    ("Gaming", "Logitech G502 HERO Gaming Mouse", "Logitech", 390, 490, 25, "High-precision sensor, adjustable weights."),
    ("Gaming", "Razer Kraken Wired Gaming Headset", "Razer", 590, 690, 12, "Surround sound, comfortable ear cushions."),
    ("Cameras", "Canon EOS 2000D DSLR with 18-55mm lens", "Canon", 3290, 3690, 4, "24.1MP sensor, Full HD video, beginner friendly."),
    ("Cameras", "GoPro HERO12 Black", "GoPro", 2990, 3390, 6, "5.3K video, stabilisation, waterproof."),
    ("Cameras", "Instax Mini 12 Instant Camera", "Fujifilm", 890, 1000, 8, "Instant prints, selfie mirror, auto exposure."),
    ("Smart Home", "TP-Link Tapo Smart Wi-Fi Plug", "TP-Link", 140, 180, 50, "Control appliances from your phone, set schedules."),
    ("Smart Home", "Google Nest Mini Smart Speaker", "Google", 390, 490, 15, "Voice assistant with smart home control."),
    ("Smart Home", "Wi-Fi Security Camera 1080p (indoor)", "Generic", 299, 399, 20, "Motion alerts, night vision, two-way audio."),
    ("Wearables", "Apple Watch SE (2nd gen, 40mm)", "Apple", 2690, 2990, 7, "Fitness tracking, heart-rate sensor, crash detection."),
    ("Wearables", "Samsung Galaxy Watch6 (44mm)", "Samsung", 2290, 2690, 6, "Health tracking, sleep coaching, AMOLED display."),
    ("Wearables", "Xiaomi Smart Band 8", "Xiaomi", 199, 249, 40, "AMOLED fitness band, long battery."),
    ("Accessories", "Anker 20W USB-C Fast Charger", "Anker", 149, 189, 60, "Fast charging for phones and tablets."),
    ("Accessories", "Anker PowerCore 10000mAh Power Bank", "Anker", 259, 320, 35, "Compact power bank, dual output."),
    ("Accessories", "Samsung 25W USB-C Cable (1m)", "Samsung", 59, 79, 80, "Fast-charging USB-C to USB-C cable."),
    ("Accessories", "SanDisk 128GB microSDXC Card", "SanDisk", 119, 149, 45, "Extra storage for phones and cameras."),
    ("Accessories", "Universal Laptop Bag 15.6-inch", "Generic", 189, 249, 20, "Padded sleeve with a side pocket."),
]

def load_catalog_v2(c):
    """Demo electronics range and a demo electronics store. Runs once per database (flag in settings)."""
    if c.execute("select 1 from settings where key='catalog_v2'").fetchone():
        return {"note": "catalog v2 already loaded"}
    ts = now_iso()
    u = c.execute("select id from users where email='electronics@demo.egec.local'").fetchone()
    if u is None:
        uid = new_id()
        c.execute("insert into users(id,name,email,phone,password_hash,role,created_at) values(?,?,?,?,?,'seller',?)",
                  (uid, "Demo Electronics Seller", "electronics@demo.egec.local", "0555000222", hash_pw("Demo-Pass-123"), ts))
    else:
        uid = u["id"]
    st = c.execute("select id from stores where owner_id=?", (uid,)).fetchone()
    if st is None:
        sid = new_id()
        c.execute("insert into stores(id,owner_id,name,description,category,phone,area,address,lat,lng,publish_location,status,commission_rate,created_at) values(?,?,?,?,?,?,?,?,?,?,1,'approved',0.08,?)",
                  (sid, uid, "Accra Electronics Hub (demo)", "Demo electronics store: phones, laptops, TVs, audio, gaming and accessories. Placeholder listings.",
                   "Electronics & TVs", "0555000222", "Accra Central", "Accra Central (demo location)", 5.5502, -0.2174, ts))
    else:
        sid = st["id"]
    for sub, name, brand, price, old, stock, desc in CATALOG_V2:
        c.execute("insert into products(id,store_id,source,name,description,category,subcategory,brand,price,old_price,stock,unit,status,is_demo,created_at) values(?,?,'seller',?,?,?,?,?,?,?,?,'each','active',1,?)",
                  (new_id(), sid, name, desc + " Demo listing: the price is a placeholder.", "Electronics & TVs", sub, brand, price * 100, old * 100, stock, ts))
    c.execute("insert into settings(key,value) values('catalog_v2','1')")
    return {"added": len(CATALOG_V2)}

# ----------------------------------------------------------------- v4: store suggestions and product requests
SEARCH_CATEGORY_HINTS = {
    "Electronics & TVs": ["tv", "television", "phone", "iphone", "samsung", "laptop", "computer", "tablet", "ipad", "headphone", "earbud",
                          "speaker", "camera", "drone", "projector", "playstation", "ps5", "xbox", "console", "watch", "charger", "power bank",
                          "router", "electronic", "gadget", "tecno", "infinix", "hp", "dell", "lenovo", "macbook", "gaming", "electronics"],
    "Groceries": ["rice", "oil", "tilapia", "fish", "flour", "sugar", "milk", "bread", "tomato", "fruit", "vegetable", "grocer"],
    "Ghana Food": ["jollof", "waakye", "banku", "fufu", "kenkey", "kelewele", "shito"],
    "Hotels & Restaurants": ["restaurant", "hotel", "dining", "meal", "pizza", "burger", "chicken"],
    "Home & Kitchen": ["blender", "pan", "pot", "kettle", "fridge", "cooker", "bedsheet", "pillow", "mattress", "kitchen"],
    "Fashion": ["shirt", "dress", "shoe", "sneaker", "jeans", "bag", "fashion"],
    "Beauty & Health": ["cream", "lotion", "soap", "perfume", "vitamin", "sunscreen", "makeup"],
    "Baby & Kids": ["baby", "kids", "toy", "diaper"],
    "Sports & Fitness": ["gym", "yoga", "sport", "football", "bicycle"],
}

# words people type -> words used in product names
SEARCH_ALIASES = {"ps5": "playstation 5", "ps4": "playstation 4", "iphone": "iphone", "airpod": "airpods", "airpods": "airpods",
                  "macbook": "macbook", "switch": "nintendo switch", "tab": "tab", "galaxy": "galaxy", "usb": "usb"}
SEARCH_STOP = {"the", "for", "and", "with", "a", "an", "of", "in", "to", "my", "new", "best", "price", "cheap"}

def search_terms(ql):
    """Words of a search, with aliases applied (every word counts, including numbers such as '2').
    A product matches when every word of every term appears as a whole word in its name, brand or subcategory."""
    terms = []
    for w in re.findall(r"[a-z0-9]+", ql.lower()):
        if w in SEARCH_STOP: continue
        terms.append(SEARCH_ALIASES.get(w, w))
    return terms

def whole_words(*fields):
    return set(re.findall(r"[a-z0-9]+", " ".join(str(x or "") for x in fields).lower()))

@route("GET", r"/api/stores/suggest")
def stores_suggest(ctx):
    """Stores that carry the item (an in-stock product matches every search term), then similar stores as a clearly
    labelled fallback. Only approved stores are shown."""
    c = ctx.conn
    ql = ctx.arg("q").strip()[:120]
    terms = search_terms(ql)
    official = my_setting(c, "official_store_id")
    carriers = {}
    if terms:
        for r in c.execute("""select p.name, p.brand, p.subcategory, s.id as sid, s.name as sname, s.category, s.area, s.description,
                                     s.lat, s.lng, s.publish_location
                              from products p join stores s on s.id=p.store_id
                              where s.status='approved' and p.status='active' and p.stock>0"""):
            toks = whole_words(r["name"], r["brand"], r["subcategory"])
            if all(w in toks for t in terms for w in t.split()):
                entry = carriers.setdefault(r["sid"], {"row": r, "products": []})
                if len(entry["products"]) < 3: entry["products"].append(r["name"])
    # category fallback (only used when no store carries the item)
    ql_low = ql.lower()
    cats = {cat for cat, hints in SEARCH_CATEGORY_HINTS.items() if any(h in ql_low for h in hints)} if ql_low else set()
    words = [w for w in re.findall(r"[a-z0-9]+", ql_low) if len(w) >= 3]
    def view(r):
        return {"id": r["id"], "name": r["name"], "category": r["category"], "area": r["area"], "description": r["description"],
                "lat": r["lat"] if r["publish_location"] else None, "lng": r["lng"] if r["publish_location"] else None}
    if carriers:
        def carrier_view(e):
            r = e["row"]
            return {"id": r["sid"], "name": r["sname"], "category": r["category"], "area": r["area"], "description": r["description"],
                    "lat": r["lat"] if r["publish_location"] else None, "lng": r["lng"] if r["publish_location"] else None,
                    "carries": e["products"]}
        ordered = sorted(carriers.values(), key=lambda e: (0 if e["row"]["sid"] == official else 1, e["row"]["sname"]))
        stores = [carrier_view(e) for e in ordered[:6]]
        return {"stores": stores, "carriers": True, "exact": True, "matched_categories": sorted(cats)}
    scored = []
    for r in c.execute("select id,name,category,area,description,lat,lng,publish_location from stores where status='approved'"):
        score = 0
        if r["category"] in cats: score += 3
        text = ((r["name"] or "") + " " + (r["description"] or "")).lower()
        if any(w in text for w in words): score += 2
        scored.append((score, r))
    scored.sort(key=lambda x: (-x[0], 0 if x[1]["id"] == official else 1))
    chosen = [r for sc, r in scored if sc > 0][:6]
    exact = bool(chosen)
    if not chosen:
        chosen = [r for _, r in scored][:4]
    return {"stores": [view(r) for r in chosen], "carriers": False, "exact": exact, "matched_categories": sorted(cats)}

@route("POST", r"/api/requests")
def product_request(ctx):
    u = need_user(ctx); c = ctx.conn; b = ctx.json()
    rate_limit(f"req:{u['id']}", 10)
    q = clean_str(b.get("query"), "What are you looking for", 120)
    msg = clean_str(b.get("message"), "Details", 500, required=False) or ""
    area = clean_str(b.get("area"), "Area", 80, required=False) or ""
    c.execute("insert into product_requests(user_id,query,message,area,status,created_at) values(?,?,?,?,'open',?)",
              (u["id"], q, msg, area, now_iso()))
    for a in c.execute("select id from users where role='admin' and deleted_at is null").fetchall():
        notify(c, a["id"], "Product request", f"A customer is looking for “{q}”.")
    return 201, {"ok": True, "message": "Thanks! We'll ask our stores and let you know when it is available."}

@route("GET", r"/api/admin/requests")
def admin_requests(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn
    rows = c.execute("select r.id, r.query, r.message, r.area, r.status, r.created_at, u.name as customer from product_requests r left join users u on u.id=r.user_id order by r.created_at desc limit 100").fetchall()
    return {"requests": [dict(r) for r in rows]}

# ----------------------------------------------------------------- v4: rides (motorbike and car passengers)
RIDE_VEHICLES = ("motorbike", "car")
RIDE_OPEN = ("requested", "accepted", "arrived", "in_progress")
RIDE_ON_TRIP = ("accepted", "arrived", "in_progress")
GHANA_BOUNDS = (4.5, 11.5, -3.3, 1.3)  # rough latitude and longitude bounds used to reject points outside Ghana
RIDE_STEPS = {"arrived": ("accepted",), "in_progress": ("arrived",), "completed": ("in_progress",)}

def ride_fare(c, vehicle, km):
    base = int(my_setting(c, f"ride_base_{vehicle}"))
    per_km = int(my_setting(c, f"ride_per_km_{vehicle}"))
    minimum = int(my_setting(c, f"ride_min_fare_{vehicle}"))
    factor = float(my_setting(c, "ride_road_factor"))
    return max(minimum, base + round(per_km * km * factor))

def clean_point(lat, lng, label):
    la, lo = clean_coords(lat, lng)
    if la is None: raise ApiError(400, f"Set the {label} on the map or use GPS")
    if not (GHANA_BOUNDS[0] <= la <= GHANA_BOUNDS[1] and GHANA_BOUNDS[2] <= lo <= GHANA_BOUNDS[3]):
        raise ApiError(400, f"The {label} must be inside Ghana")
    return la, lo

def clean_vehicle(v):
    if v not in RIDE_VEHICLES: raise ApiError(400, "Choose motorbike or car")
    return v

def first_name(name): return ((name or "Customer").split(" ") or ["Customer"])[0]

def driver_for(c, user):
    return c.execute("select * from drivers where user_id=?", (user["id"],)).fetchone() if user and user["role"] == "rider" else None

RIDE_REQUEST_TTL_MIN = 15  # a ride request that no driver accepts within this many minutes is cancelled

def expire_stale_rides(c):
    """Cancel unmatched ride requests so a passenger is never stuck on 'Finding a driver' forever."""
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=RIDE_REQUEST_TTL_MIN)).isoformat(timespec="seconds")
    for r in c.execute("select id, passenger_id, number from rides where status='requested' and driver_id is null and created_at < ?", (cutoff,)).fetchall():
        c.execute("update rides set status='cancelled', cancel_reason='no_driver', updated_at=? where id=? and status='requested'", (now_iso(), r["id"]))
        notify(c, r["passenger_id"], "No driver found", f"No driver accepted ride {r['number']} in time, so it was cancelled. You can book again.")

def ride_view(c, r, viewer):
    """What each party may see. Passengers see the driver's details and their PIN. The assigned driver sees the
    passenger's first name and phone. Live driver location appears only during a trip."""
    keys = ("id", "number", "status", "vehicle_type", "pickup_label", "pickup_lat", "pickup_lng", "dropoff_label", "dropoff_lat",
            "dropoff_lng", "distance_km", "fare", "payment_method", "payment_status", "created_at", "updated_at", "completed_at", "cancel_reason")
    out = {k: r[k] for k in keys}
    is_passenger = viewer["id"] == r["passenger_id"]
    drv_me = driver_for(c, viewer)
    is_driver = bool(drv_me) and r["driver_id"] == drv_me["id"]
    is_admin = viewer["role"] == "admin"
    if not (is_passenger or is_driver or is_admin): return None
    out["mine"] = is_passenger
    if r["driver_id"]:
        d = c.execute("select d.vehicle_type, d.plate, u.name, u.phone from drivers d join users u on u.id=d.user_id where d.id=?", (r["driver_id"],)).fetchone()
        out["driver"] = {"name": d["name"], "vehicle_type": d["vehicle_type"], "plate": d["plate"]}
        if is_passenger or is_admin: out["driver"]["phone"] = d["phone"]
    if is_driver or is_admin:
        p = c.execute("select name, phone from users where id=?", (r["passenger_id"],)).fetchone()
        out["passenger"] = {"name": p["name"] if is_admin else first_name(p["name"]), "phone": p["phone"]}
    if is_passenger and r["status"] in ("requested", "accepted", "arrived"): out["pin"] = r["pin"]
    if r["driver_id"] and r["status"] in RIDE_ON_TRIP and (is_passenger or is_driver or is_admin):
        dp = c.execute("select lat, lng, accuracy, updated_at from driver_positions where driver_id=?", (r["driver_id"],)).fetchone()
        out["driver_live"] = dict(dp) if dp else None
    return out

@route("POST", r"/api/rides/quote")
def ride_quote(ctx):
    c = ctx.conn; b = ctx.json()
    need_user(ctx)
    vehicle = clean_vehicle(b.get("vehicle_type", "motorbike"))
    pl, pn = clean_point(b.get("pickup_lat"), b.get("pickup_lng"), "pickup point")
    dl, dn = clean_point(b.get("dropoff_lat"), b.get("dropoff_lng"), "drop-off point")
    km = round(haversine_km(pl, pn, dl, dn), 2)
    if km < 0.2: raise ApiError(400, "Pickup and drop-off are in the same place")
    speed = float(my_setting(c, "ride_speed_kmh"))
    return {"vehicle_type": vehicle, "distance_km": km, "fare": ride_fare(c, vehicle, km),
            "minutes": max(2, round(km / speed * 60)), "payment": "cash", "estimate": True}

@route("POST", r"/api/rides")
def ride_create(ctx):
    u = need_user(ctx, ("customer",)); c = ctx.conn; b = ctx.json()
    rate_limit(f"ride:{u['id']}", 20)
    expire_stale_rides(c)
    if c.execute(f"select 1 from rides where passenger_id=? and status in ({','.join('?' * len(RIDE_OPEN))})", (u["id"], *RIDE_OPEN)).fetchone():
        raise ApiError(409, "You already have an active ride")
    vehicle = clean_vehicle(b.get("vehicle_type", "motorbike"))
    pl_label = clean_str(b.get("pickup_label"), "Pickup place", 120)
    dr_label = clean_str(b.get("dropoff_label"), "Drop-off place", 120)
    pl, pn = clean_point(b.get("pickup_lat"), b.get("pickup_lng"), "pickup point")
    dl, dn = clean_point(b.get("dropoff_lat"), b.get("dropoff_lng"), "drop-off point")
    km = round(haversine_km(pl, pn, dl, dn), 2)
    if km < 0.2: raise ApiError(400, "Pickup and drop-off are in the same place")
    fare = ride_fare(c, vehicle, km)
    rid = new_id(); ts = now_iso()
    number = "RIDE-" + datetime.now().strftime("%y%m%d") + "-" + secrets.token_hex(3).upper()
    pin = f"{secrets.randbelow(10000):04d}"
    c.execute("""insert into rides(id,number,passenger_id,vehicle_type,status,pickup_label,pickup_lat,pickup_lng,dropoff_label,dropoff_lat,dropoff_lng,
                 distance_km,fare,pin,payment_method,payment_status,created_at,updated_at)
                 values(?,?,?,?,'requested',?,?,?,?,?,?,?,?,?,'cash','pay_on_arrival',?,?)""",
              (rid, number, u["id"], vehicle, pl_label, pl, pn, dr_label, dl, dn, km, fare, pin, ts, ts))
    return 201, {"ride": ride_view(c, c.execute("select * from rides where id=?", (rid,)).fetchone(), u)}

@route("GET", r"/api/rides/mine")
def rides_mine(ctx):
    u = need_user(ctx, ("customer",)); c = ctx.conn
    expire_stale_rides(c)
    rows = c.execute("select * from rides where passenger_id=? order by created_at desc limit 30", (u["id"],)).fetchall()
    return {"rides": [v for v in (ride_view(c, r, u) for r in rows) if v]}

@route("GET", r"/api/rides/(?P<rid>[^/]+)")
def ride_get(ctx):
    u = need_user(ctx); c = ctx.conn
    expire_stale_rides(c)
    r = c.execute("select * from rides where id=? or number=?", (ctx.params["rid"], ctx.params["rid"])).fetchone()
    v = ride_view(c, r, u) if r else None
    if not v: raise ApiError(404, "Ride not found")
    return {"ride": v}

@route("POST", r"/api/rides/(?P<rid>[^/]+)/cancel")
def ride_cancel(ctx):
    u = need_user(ctx, ("customer",)); c = ctx.conn
    r = c.execute("select * from rides where id=? and passenger_id=?", (ctx.params["rid"], u["id"])).fetchone()
    if not r: raise ApiError(404, "Ride not found")
    if r["status"] not in ("requested", "accepted", "arrived"):
        raise ApiError(409, "This ride can no longer be cancelled from the app. Speak to your driver.")
    c.execute("update rides set status='cancelled', cancel_reason='passenger', updated_at=?, live_lat=NULL, live_lng=NULL where id=?", (now_iso(), r["id"]))
    if r["driver_id"]:
        d = c.execute("select user_id from drivers where id=?", (r["driver_id"],)).fetchone()
        notify(c, d["user_id"], "Ride cancelled", f"The passenger cancelled ride {r['number']}.")
    return {"ok": True}

@route("GET", r"/api/driver/profile")
def driver_profile(ctx):
    u = need_user(ctx, ("rider",)); c = ctx.conn
    d = driver_for(c, u)
    return {"driver": dict(d) if d else None}

@route("POST", r"/api/driver/profile")
def driver_save_profile(ctx):
    u = need_user(ctx, ("rider",)); c = ctx.conn; b = ctx.json()
    vehicle = clean_vehicle(b.get("vehicle_type", "motorbike"))
    plate = clean_str(b.get("plate"), "Plate or registration number", 15).upper()
    d = driver_for(c, u)
    if d is None:
        c.execute("insert into drivers(id,user_id,vehicle_type,plate,approved,online,created_at) values(?,?,?,?,0,0,?)",
                  (new_id(), u["id"], vehicle, plate, now_iso()))
        msg = "Submitted. An administrator must approve your vehicle before you can take rides."
    else:
        if c.execute("select 1 from rides where driver_id=? and status in ('accepted','arrived','in_progress')", (d["id"],)).fetchone():
            raise ApiError(409, "Finish your current ride before changing your vehicle")
        c.execute("update drivers set vehicle_type=?, plate=?, approved=0, online=0 where id=?", (vehicle, plate, d["id"]))
        msg = "Vehicle updated. It needs approval again before you can take rides."
    return {"ok": True, "message": msg}

@route("POST", r"/api/driver/online")
def driver_online(ctx):
    u = need_user(ctx, ("rider",)); c = ctx.conn; b = ctx.json()
    d = driver_for(c, u)
    if not d or not d["approved"]: raise ApiError(403, "Your driver profile is waiting for approval")
    want = b.get("online") is True
    if not want:
        if c.execute("select 1 from rides where driver_id=? and status in ('accepted','arrived','in_progress')", (d["id"],)).fetchone():
            raise ApiError(409, "Finish your current ride before going offline")
        c.execute("delete from driver_positions where driver_id=?", (d["id"],))  # stop keeping a last position once offline
    c.execute("update drivers set online=? where id=?", (1 if want else 0, d["id"]))
    return {"ok": True, "online": want}

@route("GET", r"/api/driver/rides")
def driver_rides(ctx):
    u = need_user(ctx, ("rider",)); c = ctx.conn
    expire_stale_rides(c)
    d = driver_for(c, u)
    if not d: return {"driver": None, "available": [], "active": None}
    active = c.execute("select * from rides where driver_id=? and status in ('accepted','arrived','in_progress') order by created_at desc limit 1", (d["id"],)).fetchone()
    pos = c.execute("select lat, lng from driver_positions where driver_id=?", (d["id"],)).fetchone()
    available = []
    if d["approved"] and d["online"] and not active:
        for r in c.execute("select * from rides where status='requested' and driver_id is null and vehicle_type=? order by created_at limit 20", (d["vehicle_type"],)):
            away = round(haversine_km(pos["lat"], pos["lng"], r["pickup_lat"], r["pickup_lng"]), 2) if pos and pos["lat"] is not None else None
            available.append({"id": r["id"], "number": r["number"], "pickup_label": r["pickup_label"], "pickup_lat": r["pickup_lat"],
                              "pickup_lng": r["pickup_lng"], "dropoff_label": r["dropoff_label"], "dropoff_lat": r["dropoff_lat"],
                              "dropoff_lng": r["dropoff_lng"], "distance_km": r["distance_km"], "fare": r["fare"],
                              "vehicle_type": r["vehicle_type"], "away_km": away, "created_at": r["created_at"]})
        available.sort(key=lambda x: (x["away_km"] is None, x["away_km"] or 0))
    return {"driver": {"approved": bool(d["approved"]), "online": bool(d["online"]), "vehicle_type": d["vehicle_type"], "plate": d["plate"]},
            "available": available, "active": ride_view(c, active, u) if active else None}

@route("POST", r"/api/driver/rides/(?P<rid>[^/]+)/accept")
def driver_accept(ctx):
    u = need_user(ctx, ("rider",)); c = ctx.conn
    expire_stale_rides(c)
    d = driver_for(c, u)
    if not d or not d["approved"] or not d["online"]: raise ApiError(403, "Go online (and be approved) before accepting rides")
    if c.execute("select 1 from rides where driver_id=? and status in ('accepted','arrived','in_progress')", (d["id"],)).fetchone():
        raise ApiError(409, "Finish your current ride first")
    cur = c.execute("update rides set driver_id=?, status='accepted', updated_at=? where id=? and status='requested' and driver_id is null and vehicle_type=?",
                    (d["id"], now_iso(), ctx.params["rid"], d["vehicle_type"]))
    if cur.rowcount != 1: raise ApiError(409, "This ride was just taken or cancelled")
    r = c.execute("select * from rides where id=?", (ctx.params["rid"],)).fetchone()
    notify(c, r["passenger_id"], "Driver on the way", f"{first_name(u['name'])} accepted ride {r['number']}. Share your PIN when the driver arrives.")
    return {"ride": ride_view(c, r, u)}

@route("POST", r"/api/driver/rides/(?P<rid>[^/]+)/status")
def driver_ride_status(ctx):
    u = need_user(ctx, ("rider",)); c = ctx.conn; b = ctx.json()
    d = driver_for(c, u)
    r = c.execute("select * from rides where id=? and driver_id=?", (ctx.params["rid"], d["id"] if d else "")).fetchone()
    if not r: raise ApiError(404, "Ride not found")
    step = b.get("status")
    if step not in RIDE_STEPS: raise ApiError(400, "Unknown step")
    if r["status"] not in RIDE_STEPS[step]: raise ApiError(409, f"You cannot mark this ride '{step}' right now")
    ts = now_iso()
    if step == "in_progress" and str(b.get("pin", "")).strip() != r["pin"]:
        raise ApiError(400, "PIN is incorrect. Ask the passenger for the 4-digit PIN.")
    if step == "completed":
        c.execute("update rides set status='completed', payment_status='paid_cash', completed_at=?, updated_at=?, live_lat=NULL, live_lng=NULL, live_accuracy=NULL, live_updated_at=NULL where id=?",
                  (ts, ts, r["id"]))
        notify(c, r["passenger_id"], "Ride completed", f"Ride {r['number']} is complete. Fare GH₵{r['fare'] / 100:.2f}, paid in cash to the driver.")
    else:
        c.execute("update rides set status=?, updated_at=? where id=?", (step, ts, r["id"]))
        if step == "arrived": notify(c, r["passenger_id"], "Driver arrived", "Your driver has arrived. Give them your 4-digit PIN to start the trip.")
    return {"ride": ride_view(c, c.execute("select * from rides where id=?", (r["id"],)).fetchone(), u)}

@route("POST", r"/api/driver/rides/(?P<rid>[^/]+)/cancel")
def driver_ride_cancel(ctx):
    u = need_user(ctx, ("rider",)); c = ctx.conn
    d = driver_for(c, u)
    r = c.execute("select * from rides where id=? and driver_id=?", (ctx.params["rid"], d["id"] if d else "")).fetchone()
    if not r: raise ApiError(404, "Ride not found")
    if r["status"] not in ("accepted", "arrived"): raise ApiError(409, "You can only cancel before the trip starts")
    ts = now_iso()
    c.execute("update rides set status='cancelled', cancel_reason='driver', updated_at=?, live_lat=NULL, live_lng=NULL, live_accuracy=NULL, live_updated_at=NULL where id=?", (ts, r["id"]))
    notify(c, r["passenger_id"], "Driver cancelled", f"Your driver cancelled ride {r['number']}. Please book again.")
    return {"ok": True}

@route("POST", r"/api/driver/location")
def driver_location(ctx):
    u = need_user(ctx, ("rider",)); c = ctx.conn; b = ctx.json()
    rate_limit(f"dloc:{u['id']}", 120)
    d = driver_for(c, u)
    if not d or not d["approved"]: raise ApiError(403, "Driver profile not approved")
    ride = c.execute("select id from rides where driver_id=? and status in ('accepted','arrived','in_progress')", (d["id"],)).fetchone()
    if not d["online"] and not ride: raise ApiError(409, "Location is only shared while you are online or on a ride")
    lat, lng = clean_coords(b.get("lat"), b.get("lng"))
    if lat is None: raise ApiError(400, "Location is required")
    acc = float(b.get("accuracy") or 0); ts = now_iso()
    c.execute("insert into driver_positions(driver_id,lat,lng,accuracy,updated_at) values(?,?,?,?,?) on conflict(driver_id) do update set lat=excluded.lat, lng=excluded.lng, accuracy=excluded.accuracy, updated_at=excluded.updated_at",
              (d["id"], lat, lng, acc, ts))
    if ride:
        c.execute("update rides set live_lat=?, live_lng=?, live_accuracy=?, live_updated_at=? where id=?", (lat, lng, acc, ts, ride["id"]))
    return {"ok": True, "on_ride": bool(ride), "updated_at": ts}

@route("GET", r"/api/admin/drivers")
def admin_drivers(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn
    rows = c.execute("select d.id, d.vehicle_type, d.plate, d.approved, d.online, u.name, u.email, u.phone from drivers d join users u on u.id=d.user_id order by d.approved, u.name").fetchall()
    return {"drivers": [dict(r) for r in rows]}

@route("POST", r"/api/admin/drivers/(?P<did>[^/]+)/approve")
def admin_driver_approve(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn; b = ctx.json()
    d = c.execute("select * from drivers where id=?", (ctx.params["did"],)).fetchone()
    if not d: raise ApiError(404, "Driver not found")
    ok = b.get("approved") is True
    if ok:
        c.execute("update drivers set approved=1 where id=?", (d["id"],))
    else:
        c.execute("update drivers set approved=0, online=0 where id=?", (d["id"],))
    notify(c, d["user_id"], "Driver approval", "You are approved to take rides." if ok else "Your driver profile was not approved. Contact support.")
    return {"ok": True, "approved": ok}

@route("GET", r"/api/admin/rides")
def admin_rides(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn
    rows = c.execute("""select r.number, r.status, r.vehicle_type, r.pickup_label, r.dropoff_label, r.distance_km, r.fare, r.payment_status, r.created_at,
                        p.name as passenger, du.name as driver
                        from rides r join users p on p.id=r.passenger_id left join drivers d on d.id=r.driver_id left join users du on du.id=d.user_id
                        order by r.created_at desc limit 100""").fetchall()
    return {"rides": [dict(r) for r in rows]}

@route("GET", r"/api/notifications")
def notifications(ctx):
    u = need_user(ctx)
    rows = ctx.conn.execute("select * from notifications where user_id=? order by id desc limit 50", (u["id"],)).fetchall()
    return {"notifications": [dict(r) for r in rows], "unread": sum(1 for r in rows if not r["read"])}

@route("POST", r"/api/notifications/read-all")
def read_all(ctx):
    u = need_user(ctx); ctx.conn.execute("update notifications set read=1 where user_id=?", (u["id"],))
    return {"ok": True}

# ----------------------------------------------------------------- seller
def my_store(c, uid):
    return c.execute("select * from stores where owner_id=?", (uid,)).fetchone()

@route("GET", r"/api/seller/store")
def seller_store(ctx):
    u = need_user(ctx, ("seller",))
    s = my_store(ctx.conn, u["id"])
    return {"store": dict(s) if s else None}

@route("PUT", r"/api/seller/store")
def seller_save_store(ctx):
    u = need_user(ctx, ("seller",)); b = ctx.json(); c = ctx.conn
    name = clean_str(b.get("name"), "Store name", 80)
    desc = clean_str(b.get("description"), "Description", 1000, required=False)
    category = clean_str(b.get("category"), "Category", 60)
    phone = clean_phone(b.get("phone"), required=True)
    area = clean_str(b.get("area"), "Area", 80)
    address = clean_str(b.get("address"), "Business address", 200, required=False)
    lat, lng = clean_coords(b.get("lat"), b.get("lng"))
    publish = 1 if b.get("publish_location") else 0
    s = my_store(c, u["id"])
    if s:
        c.execute("update stores set name=?,description=?,category=?,phone=?,area=?,address=?,lat=?,lng=?,publish_location=? where id=?",
                  (name, desc, category, phone, area, address, lat, lng, publish, s["id"]))
    else:
        c.execute("insert into stores(id,owner_id,name,description,category,phone,area,address,lat,lng,publish_location,status,created_at) values(?,?,?,?,?,?,?,?,?,?,?,'pending',?)",
                  (new_id(), u["id"], name, desc, category, phone, area, address, lat, lng, publish, now_iso()))
        notify(c, u["id"], "Store submitted", "Thanks! An admin will review your store before you can sell.")
    return {"store": dict(my_store(c, u["id"]))}

@route("GET", r"/api/seller/products")
def seller_products(ctx):
    u = need_user(ctx, ("seller",)); s = my_store(ctx.conn, u["id"])
    if not s: return {"products": []}
    rows = ctx.conn.execute(SELECT_PRODUCT + " where p.store_id=? order by p.created_at desc", (s["id"],)).fetchall()
    return {"products": [product_out(r) for r in rows]}

def validate_product(c, b, partial=False):
    out = {}
    if "name" in b or not partial: out["name"] = clean_str(b.get("name"), "Product name", 120)
    if "description" in b or not partial: out["description"] = clean_str(b.get("description"), "Description", 2000, required=False)
    if "category" in b or not partial:
        cat = clean_str(b.get("category"), "Category", 60)
        if not c.execute("select 1 from categories where name=? and parent_id is null", (cat,)).fetchone(): raise ApiError(400, "Choose a valid category")
        out["category"] = cat
    if "subcategory" in b: out["subcategory"] = clean_str(b.get("subcategory"), "Subcategory", 60, required=False)
    if "brand" in b: out["brand"] = clean_str(b.get("brand"), "Brand", 60, required=False)
    if "price" in b or not partial: out["price"] = ghs_to_pesewas(b.get("price"), "Price")
    if "old_price" in b: out["old_price"] = ghs_to_pesewas(b.get("old_price"), "Old price", required=False)
    if "stock" in b or not partial: out["stock"] = to_int(b.get("stock", 0), "Stock", 0, 100000)
    if "status" in b:
        if b["status"] not in ("active", "hidden"): raise ApiError(400, "Invalid status")
        out["status"] = b["status"]
    return out

@route("POST", r"/api/seller/products")
def seller_add_product(ctx):
    u = need_user(ctx, ("seller",)); c = ctx.conn; b = ctx.json()
    s = my_store(c, u["id"])
    if not s: raise ApiError(400, "Create your store first")
    if s["status"] != "approved": raise ApiError(403, "Your store is awaiting admin approval. You can add products once it is approved.")
    v = validate_product(c, b)
    pid = new_id()
    sub = clean_str(b.get("subcategory"), "Subcategory", 60, required=False)
    c.execute("insert into products(id,store_id,source,name,description,category,subcategory,brand,price,old_price,stock,unit,status,created_at) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (pid, s["id"], "seller", v["name"], v.get("description"), v["category"], sub, clean_str(b.get("brand"), "Brand", 60, required=False),
               v["price"], v.get("old_price"), v["stock"], clean_str(b.get("unit") or "each", "Unit", 20), "active", now_iso()))
    return 201, {"id": pid}

@route("PATCH", r"/api/seller/products/(?P<pid>[^/]+)")
def seller_edit_product(ctx):
    u = need_user(ctx, ("seller",)); c = ctx.conn; b = ctx.json()
    s = my_store(c, u["id"])
    p = c.execute("select * from products where id=? and store_id=?", (ctx.params["pid"], s["id"] if s else "")).fetchone()
    if not p: raise ApiError(404, "Product not found")
    v = validate_product(c, b, partial=True)
    if v:
        sets = ", ".join(f"{k}=?" for k in v); c.execute(f"update products set {sets} where id=?", list(v.values()) + [p["id"]])
    return {"ok": True}

IMAGE_LICENCES = {
    "own": "Own photo (the shop owns the rights)",
    "stock": "Licensed stock photo (licence kept on file)",
    "press": "Manufacturer or distributor press image (permission on file)",
    "cc0": "CC0 public domain",
    "cc_by": "CC BY 4.0 (credit the author)",
    "cc_by_sa": "CC BY-SA 4.0 (credit the author; share alike)",
}

@route("POST", r"/api/seller/products/(?P<pid>[^/]+)/images")
def upload_image(ctx):
    """Admin only. Accepts a base64 data URL (PNG/JPEG/WEBP, checked by file signature, max 3 MB, SVG refused) and
    records where the photo came from and the licence that allows the shop to use it."""
    u = need_user(ctx, ("admin",)); c = ctx.conn
    p = c.execute("select id from products where id=?", (ctx.params["pid"],)).fetchone()
    if not p: raise ApiError(404, "Product not found")
    b = ctx.json()
    code = b.get("licence_code")
    if code not in IMAGE_LICENCES: raise ApiError(400, "Choose the licence that covers this photo")
    if b.get("attest") is not True: raise ApiError(400, "Confirm that you own this photo or hold the licence")
    source_name = clean_str(b.get("source_name"), "Photo source", 120)
    source_url = (b.get("source_url") or "").strip() or None
    if source_url and not re.match(r"^https?://\S{4,400}$", source_url): raise ApiError(400, "The source link must start with http:// or https://")
    if code != "own" and not source_url: raise ApiError(400, "Give the link where the photo was licensed or published")
    credit = clean_str(b.get("credit"), "Credit line", 160, required=False)
    if code in ("cc_by", "cc_by_sa") and not credit: raise ApiError(400, "CC BY and CC BY-SA photos need a credit line")
    data_url = b.get("data", "")
    m = re.match(r"^data:image/(png|jpeg|jpg|webp);base64,(.+)$", data_url or "", re.S)
    if not m: raise ApiError(400, "Upload a PNG, JPEG or WEBP photo")
    raw = base64.b64decode(m.group(2), validate=True)
    if len(raw) > MAX_IMAGE: raise ApiError(400, "Photo is too large (max 3 MB)")
    kind = sniff_image(raw)
    if not kind: raise ApiError(400, "That file is not a valid image")
    count = c.execute("select count(*) from product_images where product_id=?", (p["id"],)).fetchone()[0]
    if count >= 8: raise ApiError(400, "Maximum 8 photos per product")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    fname = f"{new_id()}.{kind}"
    (UPLOAD_DIR / fname).write_bytes(raw)
    c.execute("""insert into product_images(product_id,url,position,source_name,source_url,licence_code,licence,credit,uploaded_by,uploaded_at)
                 values(?,?,?,?,?,?,?,?,?,?)""",
              (p["id"], f"/uploads/{fname}", count, source_name, source_url, code, IMAGE_LICENCES[code], credit, u["id"], now_iso()))
    return 201, {"url": f"/uploads/{fname}"}

@route("DELETE", r"/api/admin/product-images/(?P<iid>\d+)")
def admin_delete_image(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn
    row = c.execute("select url from product_images where id=?", (ctx.params["iid"],)).fetchone()
    if not row: raise ApiError(404, "Photo not found")
    c.execute("delete from product_images where id=?", (ctx.params["iid"],))
    f = UPLOAD_DIR / Path(row["url"]).name
    if f.is_file(): f.unlink()
    return {"ok": True}

@route("GET", r"/api/seller/orders")
def seller_orders(ctx):
    u = need_user(ctx, ("seller", "admin")); c = ctx.conn  # admin may fulfil the platform's own store (owner-scoped)
    s = my_store(c, u["id"])
    if not s: return {"orders": []}
    ids = [r["order_id"] for r in c.execute("select distinct oi.order_id from order_items oi join orders o on o.id=oi.order_id where oi.store_id=? and o.status not in ('awaiting_payment') order by oi.order_id desc limit 100", (s["id"],))]
    rows = [c.execute("select * from orders where id=?", (i,)).fetchone() for i in ids]
    return {"orders": [order_view(c, r, u) for r in rows if r]}

@route("POST", r"/api/seller/orders/(?P<oid>[^/]+)/prepare")
def seller_prepare(ctx):
    u = need_user(ctx, ("seller", "admin")); c = ctx.conn; b = ctx.json()  # store ownership is still checked below
    s = my_store(c, u["id"])
    step = b.get("step")
    if step not in ("preparing", "ready"): raise ApiError(400, "Step must be preparing or ready")
    o = c.execute("select * from orders where id=?", (ctx.params["oid"],)).fetchone()
    if not s or not o or not c.execute("select 1 from order_items where order_id=? and store_id=?", (o["id"], s["id"])).fetchone():
        raise ApiError(404, "Order not found")
    if o["status"] not in ("confirmed", "preparing", "ready"):
        raise ApiError(409, "This order is not ready for preparation yet (payment pending or already out for delivery)")
    c.execute("update order_items set prep_status=? where order_id=? and store_id=?", (step, o["id"], s["id"]))
    pending = c.execute("select count(*) from order_items where order_id=? and prep_status!='ready'", (o["id"],)).fetchone()[0]
    new_status = "ready" if pending == 0 else "preparing"
    if o["rider_id"] is None or o["status"] in ("confirmed", "preparing", "ready"):
        c.execute("update orders set status=?, updated_at=? where id=?", (new_status, now_iso(), o["id"]))
    if new_status == "ready":
        notify(c, o["customer_id"], "Order ready", f"Order {o['number']} is ready. We'll dispatch it shortly.")
    return {"ok": True, "status": new_status}

@route("GET", r"/api/seller/earnings")
def seller_earnings(ctx):
    u = need_user(ctx, ("seller", "admin")); c = ctx.conn
    s = my_store(c, u["id"])
    if not s: return {"gross": 0, "commission": 0, "net": 0, "orders": 0, "by_day": []}
    row = c.execute("""select coalesce(sum(oi.line_total),0) g, coalesce(sum(oi.commission),0) cm, coalesce(sum(oi.seller_payout),0) n, count(distinct oi.order_id) k
        from order_items oi join orders o on o.id=oi.order_id where oi.store_id=? and (o.payment_status in ('paid','cod_collected') or o.status='delivered') and o.status!='cancelled'""", (s["id"],)).fetchone()
    days = [dict(r) for r in c.execute("""select substr(o.created_at,1,10) as day, sum(oi.line_total) gross, sum(oi.seller_payout) net
        from order_items oi join orders o on o.id=oi.order_id where oi.store_id=? and o.status!='cancelled' group by day order by day desc limit 30""", (s["id"],))]
    return {"gross": row["g"], "commission": row["cm"], "net": row["n"], "orders": row["k"], "by_day": days,
            "commission_rate": s["commission_rate"] if s["commission_rate"] is not None else float(my_setting(c, "commission_pct")) / 100}

def my_setting(c, key):
    r = c.execute("select value from settings where key=?", (key,)).fetchone()
    return r["value"] if r else DEFAULT_SETTINGS.get(key)

@route("GET", r"/api/seller/enquiries")
def seller_enquiries(ctx):
    u = need_user(ctx, ("seller",)); s = my_store(ctx.conn, u["id"])
    if not s: return {"enquiries": []}
    rows = ctx.conn.execute("""select e.id, e.message, e.reply, e.created_at, p.name as product, substr(u.name,1,1)||'***' as customer
        from enquiries e join products p on p.id=e.product_id join users u on u.id=e.user_id where e.store_id=? order by e.id desc limit 100""", (s["id"],)).fetchall()
    return {"enquiries": [dict(r) for r in rows]}

@route("POST", r"/api/seller/enquiries/(?P<eid>\d+)/reply")
def seller_reply(ctx):
    u = need_user(ctx, ("seller",)); s = my_store(ctx.conn, u["id"])
    reply = clean_str(ctx.json().get("reply"), "Reply", 800)
    cur = ctx.conn.execute("update enquiries set reply=?, replied_at=? where id=? and store_id=?", (reply, now_iso(), int(ctx.params["eid"]), s["id"] if s else ""))
    if cur.rowcount != 1: raise ApiError(404, "Enquiry not found")
    return {"ok": True}

# ----------------------------------------------------------------- rider & live location
def rider_jobs_sql():
    return """select o.* from orders o where o.rider_id=? and o.status in ('assigned','picked_up','on_the_way') order by o.created_at"""

@route("GET", r"/api/rider/jobs")
def rider_jobs(ctx):
    u = need_user(ctx, ("rider",)); c = ctx.conn
    r = rider_for(c, u)
    if not r: raise ApiError(404, "Rider profile not found")
    rows = c.execute(rider_jobs_sql(), (r["id"],)).fetchall()
    return {"jobs": [order_view(c, o, u) for o in rows], "active": bool(r["active"])}

@route("POST", r"/api/rider/orders/(?P<oid>[^/]+)/status")
def rider_status(ctx):
    u = need_user(ctx, ("rider",)); c = ctx.conn; b = ctx.json()
    r = rider_for(c, u)
    o = c.execute("select * from orders where id=? and rider_id=?", (ctx.params["oid"], r["id"] if r else "")).fetchone()
    if not o: raise ApiError(404, "Job not found")
    step = b.get("status"); ts = now_iso()
    allowed = {"assigned": "picked_up", "picked_up": "on_the_way", "on_the_way": "delivered"}
    if allowed.get(o["status"]) != step: raise ApiError(409, f"Next step from '{o['status']}' is '{allowed.get(o['status'], 'none')}'")
    if step == "delivered":
        if str(b.get("delivery_code", "")).strip() != o["delivery_code"]:
            raise ApiError(400, "Delivery code is incorrect. Ask the customer for the 4-digit code.")
        c.execute("update orders set status='delivered', payment_status=case when payment_method='cod' then 'cod_collected' else payment_status end, delivered_at=?, updated_at=?, share_active=0, live_lat=NULL, live_lng=NULL where id=?", (ts, ts, o["id"]))
        c.execute("update rider_position set order_id=NULL where rider_id=?", (r["id"],))
        notify(c, o["customer_id"], "Delivered", f"Order {o['number']} has been delivered. Enjoy! Rate your items in your account.")
        integrations.queue(o["customer_phone"], f"Easy Go Easy Come: order {o['number']} has been delivered. Thank you for shopping with us.", "delivered", (o["number"],))
    else:
        c.execute("update orders set status=?, updated_at=? where id=?", (step, ts, o["id"]))
        label = {"picked_up": "picked up from the store", "on_the_way": "on the way to you"}[step]
        notify(c, o["customer_id"], "Delivery update", f"Your order {o['number']} is {label}.")
    return {"ok": True}

@route("POST", r"/api/rider/location")
def rider_location(ctx):
    """Riders share GPS only while on an active assigned delivery. The client uses watchPosition after explicit Start Sharing."""
    u = need_user(ctx, ("rider",)); c = ctx.conn; b = ctx.json()
    rate_limit(f"loc:{u['id']}", 120)
    r = rider_for(c, u)
    if not r or not r["active"]: raise ApiError(403, "Rider account is not active")
    lat, lng = clean_coords(b.get("lat"), b.get("lng"))
    if lat is None: raise ApiError(400, "Location is required")
    acc = float(b.get("accuracy") or 0)
    if b.get("stop"):
        c.execute("update rider_position set order_id=NULL, updated_at=? where rider_id=?", (now_iso(), r["id"]))
        return {"ok": True, "sharing": False}
    o = c.execute("select * from orders where id=? and rider_id=? and status in ('assigned','picked_up','on_the_way')", (b.get("order_id", ""), r["id"])).fetchone()
    if not o: raise ApiError(409, "Start a delivery first. Location is only shared during an active delivery.")
    ts = now_iso()
    c.execute("insert into rider_position(rider_id,order_id,lat,lng,accuracy,updated_at) values(?,?,?,?,?,?) on conflict(rider_id) do update set order_id=excluded.order_id, lat=excluded.lat, lng=excluded.lng, accuracy=excluded.accuracy, updated_at=excluded.updated_at",
              (r["id"], o["id"], lat, lng, acc, ts))
    # Privacy: only the latest position is kept (rider_position). No location history is written.
    return {"ok": True, "sharing": True, "updated_at": ts}

# ----------------------------------------------------------------- admin
@route("GET", r"/api/admin/overview")
def admin_overview(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn
    one = lambda sql, *a: c.execute(sql, a).fetchone()[0]
    return {
        "customers": one("select count(*) from users where role='customer' and deleted_at is null"),
        "sellers": one("select count(*) from users where role='seller' and deleted_at is null"),
        "pending_stores": one("select count(*) from stores where status='pending'"),
        "products": one("select count(*) from products"),
        "orders": one("select count(*) from orders"),
        "open_orders": one("select count(*) from orders where status in ('confirmed','preparing','ready','assigned','picked_up','on_the_way')"),
        "gmv": one("select coalesce(sum(total),0) from orders where payment_status in ('paid','cod_collected') or status='delivered'"),
        "commission": one("select coalesce(sum(amount),0) from commissions c join orders o on o.id=c.order_id where o.status!='cancelled' and (o.payment_status in ('paid','cod_collected') or o.status='delivered')"),
        "refunds_due": one("select count(*) from orders where payment_status='refund_required'"),
        "riders_online": one("select count(*) from rider_position where order_id is not null"),
    }

@route("GET", r"/api/admin/users")
def admin_users(ctx):
    need_user(ctx, ("admin",))
    rows = ctx.conn.execute("select id,name,email,phone,role,created_at,deleted_at from users order by created_at desc limit 300").fetchall()
    return {"users": [dict(r) for r in rows]}

@route("GET", r"/api/admin/stores")
def admin_stores(ctx):
    need_user(ctx, ("admin",))
    rows = ctx.conn.execute("""select s.*, u.email as owner_email, (select count(*) from products p where p.store_id=s.id) as products
        from stores s join users u on u.id=s.owner_id order by s.created_at desc""").fetchall()
    return {"stores": [dict(r) for r in rows]}

@route("POST", r"/api/admin/stores/(?P<sid>[^/]+)/status")
def admin_store_status(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn; st = ctx.json().get("status")
    if st not in ("approved", "suspended", "pending"): raise ApiError(400, "Invalid status")
    s = c.execute("select * from stores where id=?", (ctx.params["sid"],)).fetchone()
    if not s: raise ApiError(404, "Store not found")
    c.execute("update stores set status=? where id=?", (st, s["id"]))
    notify(c, s["owner_id"], "Store " + st, {"approved": "Your store is approved. You can now add products and sell!",
                                             "suspended": "Your store has been suspended. Contact support.",
                                             "pending": "Your store is back under review."}[st])
    return {"ok": True}

@route("PATCH", r"/api/admin/stores/(?P<sid>[^/]+)")
def admin_store_edit(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn; b = ctx.json()
    s = c.execute("select * from stores where id=?", (ctx.params["sid"],)).fetchone()
    if not s: raise ApiError(404, "Store not found")
    rate = b.get("commission_rate", s["commission_rate"])
    if rate not in (None, ""):
        rate = float(rate)
        if not 0 <= rate <= 0.5: raise ApiError(400, "Commission must be between 0% and 50%")
    else: rate = None
    c.execute("update stores set commission_rate=? where id=?", (rate, s["id"]))
    return {"ok": True}

@route("GET", r"/api/admin/products")
def admin_products(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn
    rows = c.execute(SELECT_PRODUCT + " order by p.created_at desc limit 300").fetchall()
    photos = {}
    for x in c.execute("select id, product_id, url, source_name, source_url, licence, credit from product_images order by position, id"):
        photos.setdefault(x["product_id"], []).append(dict(x))
    out = []
    for r in rows:
        d = product_out(r); d["photos"] = photos.get(r["id"], []); out.append(d)
    return {"products": out}

@route("POST", r"/api/admin/products")
def admin_add_product(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn; b = ctx.json()
    store_id = my_setting(c, "official_store_id")
    if not store_id:
        s = c.execute("select id from stores where owner_id=(select id from users where role='admin' limit 1)").fetchone()
        if not s:
            raise ApiError(400, "Create the official store first (Admin → Settings)")
        store_id = s["id"]; c.execute("update settings set value=? where key='official_store_id'", (store_id,))
    v = validate_product(c, b)
    pid = new_id()
    c.execute("insert into products(id,store_id,source,name,description,category,subcategory,brand,price,old_price,stock,unit,status,created_at) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (pid, store_id, "own", v["name"], v.get("description"), v["category"], clean_str(b.get("subcategory"), "Subcategory", 60, required=False),
               clean_str(b.get("brand"), "Brand", 60, required=False), v["price"], v.get("old_price"), v["stock"], "each", "active", now_iso()))
    return 201, {"id": pid}

@route("PATCH", r"/api/admin/products/(?P<pid>[^/]+)")
def admin_edit_product(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn; b = ctx.json()
    if not c.execute("select 1 from products where id=?", (ctx.params["pid"],)).fetchone(): raise ApiError(404, "Product not found")
    v = validate_product(c, b, partial=True)
    if v:
        sets = ", ".join(f"{k}=?" for k in v); c.execute(f"update products set {sets} where id=?", list(v.values()) + [ctx.params["pid"]])
    return {"ok": True}

@route("POST", r"/api/admin/categories")
def admin_category(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn; b = ctx.json()
    name = clean_str(b.get("name"), "Category name", 60)
    parent = b.get("parent")
    if parent:
        p = c.execute("select id from categories where name=? and parent_id is null", (parent,)).fetchone()
        if not p: raise ApiError(400, "Parent category not found")
        c.execute("insert or ignore into categories(name,parent_id) values(?,?)", (name, p["id"]))
    else:
        c.execute("insert or ignore into categories(name,parent_id) values(?,NULL)", (name,))
    return 201, {"ok": True}

@route("GET", r"/api/admin/affiliate-retailers")
def admin_retailers(ctx):
    need_user(ctx, ("admin",))
    return {"retailers": [dict(r) for r in ctx.conn.execute("select * from affiliate_retailers")]}

@route("POST", r"/api/admin/affiliate-retailers/(?P<rid>[^/]+)/status")
def admin_retailer_status(ctx):
    need_user(ctx, ("admin",)); st = ctx.json().get("status")
    if st not in ("pending", "approved", "paused"): raise ApiError(400, "Invalid status")
    cur = ctx.conn.execute("update affiliate_retailers set status=? where id=?", (st, ctx.params["rid"]))
    if cur.rowcount != 1: raise ApiError(404, "Retailer not found")
    return {"ok": True}

@route("POST", r"/api/admin/affiliate-products")
def admin_import_affiliate(ctx):
    """Manual import of products from an approved affiliate feed/listing. Only the retailer's own website URLs are accepted."""
    need_user(ctx, ("admin",)); c = ctx.conn; b = ctx.json()
    r = c.execute("select * from affiliate_retailers where id=?", (b.get("retailer_id", ""),)).fetchone()
    if not r: raise ApiError(400, "Choose a retailer")
    url = clean_str(b.get("external_url"), "Product link", 500)
    host = urllib.parse.urlsplit(url).hostname or ""
    rhost = urllib.parse.urlsplit(r["website"]).hostname or ""
    if urllib.parse.urlsplit(url).scheme != "https" or not (host == rhost or host.endswith("." + rhost)):
        raise ApiError(400, f"Product link must be an https link on {rhost}")
    v = validate_product(c, b)
    img = clean_str(b.get("image_url"), "Image URL", 500, required=False)
    if img and not img.startswith("https://"):
        raise ApiError(400, "Image link must be https and you must be authorised to use it")
    pid = new_id()
    c.execute("insert into products(id,store_id,source,affiliate_retailer_id,external_url,name,description,category,subcategory,brand,price,old_price,stock,unit,status,created_at) values(?,NULL,'affiliate',?,?,?,?,?,?,?,?,?,0,'each','active',?)",
              (pid, r["id"], url, v["name"], v.get("description"), v["category"], clean_str(b.get("subcategory"), "Subcategory", 60, required=False),
               clean_str(b.get("brand"), "Brand", 60, required=False), v["price"], v.get("old_price"), now_iso()))
    if img: c.execute("insert into product_images(product_id,url,position) values(?,?,0)", (pid, img))
    return 201, {"id": pid}

@route("GET", r"/api/admin/orders")
def admin_orders(ctx):
    need_user(ctx, ("admin",))
    rows = ctx.conn.execute("select * from orders order by created_at desc limit 200").fetchall()
    return {"orders": [order_view(ctx.conn, r, ctx.user) for r in rows]}

@route("POST", r"/api/admin/orders/(?P<oid>[^/]+)/assign")
def admin_assign(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn; b = ctx.json()
    o = c.execute("select * from orders where id=?", (ctx.params["oid"],)).fetchone()
    if not o or o["delivery_method"] != "rider": raise ApiError(404, "Delivery order not found")
    if o["status"] not in ("confirmed", "preparing", "ready", "assigned"): raise ApiError(409, "Order must be paid and confirmed before assigning a rider")
    r = c.execute("select * from riders where id=? and active=1", (b.get("rider_id", ""),)).fetchone()
    if not r: raise ApiError(400, "Choose an active rider")
    c.execute("update orders set rider_id=?, status='assigned', updated_at=? where id=?", (r["id"], now_iso(), o["id"]))
    notify(c, r["user_id"], "New delivery", f"You have been assigned order {o['number']}. Open Rider to start.")
    notify(c, o["customer_id"], "Rider assigned", f"A rider has been assigned to order {o['number']}.")
    sms_user(c, r["user_id"], f"Easy Go Easy Come: new delivery, order {o['number']}. Open Rider in the app to start.", "rider_job", (o["number"],))
    integrations.queue(o["customer_phone"], f"Easy Go Easy Come: a rider has been assigned to order {o['number']}.", "rider_assigned", (o["number"],))
    return {"ok": True}

@route("POST", r"/api/admin/orders/(?P<oid>[^/]+)/status")
def admin_order_status(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn; st = ctx.json().get("status")
    o = c.execute("select * from orders where id=?", (ctx.params["oid"],)).fetchone()
    if not o: raise ApiError(404, "Order not found")
    if st == "cancelled":
        if o["status"] in ("delivered", "cancelled"): raise ApiError(409, "Order cannot be cancelled")
        restock(c, o["id"])
        refund = "refund_required" if o["payment_status"] == "paid" else o["payment_status"]
        c.execute("update orders set status='cancelled', payment_status=?, cancel_reason='Cancelled by platform', share_active=0, live_lat=NULL, live_lng=NULL, updated_at=? where id=?", (refund, now_iso(), o["id"]))
        notify(c, o["customer_id"], "Order cancelled", f"Order {o['number']} was cancelled by our team.")
    elif st == "delivered" and o["delivery_method"] == "pickup" and o["status"] == "ready":
        c.execute("update orders set status='delivered', delivered_at=?, updated_at=?, payment_status=case when payment_method='cod' then 'cod_collected' else payment_status end where id=?", (now_iso(), now_iso(), o["id"]))
    else:
        raise ApiError(400, "Unsupported status change")
    return {"ok": True}

@route("GET", r"/api/admin/riders")
def admin_riders(ctx):
    need_user(ctx, ("admin",))
    rows = ctx.conn.execute("select r.id, r.vehicle, r.active, u.name, u.email, u.phone, rp.lat, rp.lng, rp.accuracy, rp.updated_at, rp.order_id as live_order from riders r join users u on u.id=r.user_id left join rider_position rp on rp.rider_id=r.id").fetchall()
    return {"riders": [dict(r) for r in rows]}

@route("POST", r"/api/admin/riders")
def admin_create_rider(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn; b = ctx.json()
    name = clean_str(b.get("name"), "Rider name", 100); email = clean_email(b.get("email"))
    phone = clean_phone(b.get("phone"), required=True); pw = clean_password(b.get("password"))
    vehicle = clean_str(b.get("vehicle") or "Motorbike", "Vehicle", 40)
    if c.execute("select 1 from users where email=?", (email,)).fetchone(): raise ApiError(409, "Email already in use")
    uid, rid = new_id(), new_id()
    c.execute("insert into users(id,name,email,phone,password_hash,role,created_at) values(?,?,?,?,?,'rider',?)", (uid, name, email, phone, hash_pw(pw), now_iso()))
    c.execute("insert into riders(id,user_id,vehicle,active) values(?,?,?,1)", (rid, uid, vehicle))
    return 201, {"id": rid}

@route("GET", r"/api/admin/payments")
def admin_payments(ctx):
    need_user(ctx, ("admin",))
    rows = ctx.conn.execute("select p.*, o.number from payments p join orders o on o.id=p.order_id order by p.created_at desc limit 200").fetchall()
    return {"payments": [dict(r) for r in rows]}

@route("GET", r"/api/admin/settings")
def admin_settings(ctx):
    need_user(ctx, ("admin",))
    return {"settings": {r["key"]: r["value"] for r in ctx.conn.execute("select key,value from settings")}, "payment_mode": PAYMENT_MODE}

@route("PUT", r"/api/admin/settings")
def admin_save_settings(ctx):
    need_user(ctx, ("admin",)); c = ctx.conn; b = ctx.json()
    allowed = {"commission_pct": (0, 50, "Commission"), "delivery_base": (0, 100000, "Base fee"), "delivery_per_km": (0, 100000, "Per-km fee"),
               "free_delivery_over": (0, 10**8, "Free-delivery threshold"), "rider_speed_kmh": (5, 80, "Rider speed"),
               "fee_fallback_km": (0, 40, "Fallback distance"),
               "ride_base_motorbike": (0, 100000, "Motorbike flag-fall"), "ride_per_km_motorbike": (0, 100000, "Motorbike per-km"),
               "ride_min_fare_motorbike": (0, 1000000, "Motorbike minimum fare"), "ride_base_car": (0, 100000, "Car flag-fall"),
               "ride_per_km_car": (0, 100000, "Car per-km"), "ride_min_fare_car": (0, 1000000, "Car minimum fare"),
               "ride_speed_kmh": (5, 80, "Average ride speed")}
    if "hub_lat" in b or "hub_lng" in b:
        lat, lng = clean_coords(b.get("hub_lat"), b.get("hub_lng"))
        if lat is None: raise ApiError(400, "Hub location is required")
        c.execute("insert or replace into settings(key,value) values('hub_lat',?)", (str(lat),))
        c.execute("insert or replace into settings(key,value) values('hub_lng',?)", (str(lng),))
    for k, v in b.items():
        if k in allowed:
            lo, hi, label = allowed[k]
            try: num = float(v)
            except (TypeError, ValueError): raise ApiError(400, f"{label} must be a number")
            if not lo <= num <= hi: raise ApiError(400, f"{label} must be between {lo} and {hi}")
            c.execute("insert or replace into settings(key,value) values(?,?)", (k, "%g" % num))
        elif k in ("hub_lat", "hub_lng"):
            continue  # saved together below
        elif k in ("platform_name", "support_phone"):
            c.execute("insert or replace into settings(key,value) values(?,?)", (k, clean_str(v, k, 60, required=False) or ""))
    return {"ok": True}

@route("GET", r"/api/admin/promos")
def admin_promos(ctx):
    need_user(ctx, ("admin",))
    return {"promos": [dict(r) for r in ctx.conn.execute("select * from promo_codes order by code")]}

@route("POST", r"/api/admin/promos")
def admin_save_promo(ctx):
    need_user(ctx, ("admin",)); b = ctx.json()
    code = clean_str(b.get("code"), "Code", 20).upper()
    pct = to_int(b.get("percent"), "Percent", 1, 100)
    minsub = ghs_to_pesewas(b.get("min_subtotal", 0), "Minimum basket", required=False) or 0
    ctx.conn.execute("insert or replace into promo_codes(code,percent,min_subtotal,active) values(?,?,?,?)", (code, pct, minsub, 1 if b.get("active", True) else 0))
    return {"ok": True}

@route("GET", r"/api/admin/banners")
def admin_banners(ctx):
    need_user(ctx, ("admin",))
    return {"banners": [dict(r) for r in ctx.conn.execute("select * from banners order by position")]}

@route("POST", r"/api/admin/banners")
def admin_save_banner(ctx):
    need_user(ctx, ("admin",)); b = ctx.json()
    title = clean_str(b.get("title"), "Title", 100); sub = clean_str(b.get("subtitle"), "Subtitle", 200, required=False)
    link = clean_str(b.get("link"), "Link", 200, required=False) or "#/shop"
    if not (link.startswith("#/") or link.startswith("https://")): raise ApiError(400, "Link must start with #/ or https://")
    ctx.conn.execute("insert into banners(title,subtitle,link,active,position) values(?,?,?,?,?)", (title, sub, link, 1 if b.get("active", True) else 0, to_int(b.get("position", 9), "Position", 0, 99)))
    return 201, {"ok": True}

@route("GET", r"/api/health")
def health(ctx):
    # booleans only: no keys or secrets are shown here
    return {"ok": True, "payment_mode": PAYMENT_MODE, "time": now_iso(), "notify_mode": integrations.notify_mode(),
            "sms_configured": integrations.hubtel_configured(), "whatsapp_configured": integrations.whatsapp_configured(),
            "maps_configured": integrations.maps_configured()}

@route("POST", r"/api/otp/request")
def otp_request_route(ctx):
    u = need_user(ctx); b = ctx.json()
    rate_limit(f"otp:{u['id']}", 5, window=600)
    try:
        return integrations.otp_request(b.get("phone") or u["phone"])
    except integrations.IntegrationError as e:
        raise ApiError(400, str(e))

@route("POST", r"/api/otp/verify")
def otp_verify_route(ctx):
    u = need_user(ctx); b = ctx.json()
    rate_limit(f"otpv:{u['id']}", 20, window=600)
    try:
        return integrations.otp_verify(b.get("phone") or u["phone"], b.get("code"))
    except integrations.IntegrationError as e:
        raise ApiError(400, str(e))

@route("GET", r"/api/maps/geocode")
def maps_geocode(ctx):
    u = need_user(ctx); rate_limit(f"geo:{u['id']}", 60, window=600)
    q = clean_str((ctx.query.get("q") or [""])[0], "Address", 200)
    try:
        return {"results": integrations.geocode(q)}
    except integrations.IntegrationError as e:
        raise ApiError(503, str(e))

@route("GET", r"/api/maps/suggest")
def maps_suggest(ctx):
    u = need_user(ctx); rate_limit(f"places:{u['id']}", 120, window=600)
    q = clean_str((ctx.query.get("q") or [""])[0], "Search text", 120)
    try:
        return {"suggestions": integrations.place_suggestions(q)}
    except integrations.IntegrationError as e:
        raise ApiError(503, str(e))

# ----------------------------------------------------------------- HTTP plumbing
class Handler(BaseHTTPRequestHandler):
    server_version = "EGEC"
    sys_version = ""

    def log_message(self, fmt, *args):
        log.info("%s %s", self.address_string(), fmt % args)

    def do_GET(self): self._handle("GET")
    def do_POST(self): self._handle("POST")
    def do_PUT(self): self._handle("PUT")
    def do_PATCH(self): self._handle("PATCH")
    def do_DELETE(self): self._handle("DELETE")

    def _security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        # Clickjacking protection. Production stays locked (DENY / 'none'). A preview host that shows the app
        # inside a frame sets EGEC_FRAME_ANCESTORS to the space-separated origins allowed to embed it.
        if not FRAME_ANCESTORS:
            self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Permissions-Policy", "geolocation=(self), camera=(self)")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' https://maps.googleapis.com; style-src 'self' 'unsafe-inline'; worker-src 'self' blob:; font-src 'self' data: https://fonts.gstatic.com; "
                         "img-src 'self' data: blob: https:; connect-src 'self' https://maps.googleapis.com https://*.googleapis.com; frame-ancestors " + FRAME_ANCESTORS_CSP + "; base-uri 'self'; form-action 'self'")

    def _send(self, status, data, ctype, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store" if ctype.startswith("application/json") else "public, max-age=300")
        self._security_headers()
        for k, v in headers: self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD": self.wfile.write(data)

    def _json(self, status, payload, ctx=None):
        data = json.dumps(payload, default=str).encode()
        self._send(status, data, "application/json; charset=utf-8", ctx.headers_out if ctx else [])

    def _handle(self, method):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path.startswith("/api/"):
            return self._api(method, parsed.path, parsed.query)
        if method not in ("GET", "HEAD"):
            return self._send(405, b"Method not allowed", "text/plain; charset=utf-8")
        return self._static(parsed.path)

    def _api(self, method, path, query):
        ctx = None
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY: raise ApiError(413, "Request is too large")
            raw = self.rfile.read(length) if length else b""
            found, path_matched = None, False
            for m, rx, fn in ROUTES:
                mo = rx.match(path)
                if mo:
                    path_matched = True
                    if m == method: found = (fn, mo.groupdict()); break
            if not found:
                raise ApiError(405 if path_matched else 404, "Method not allowed" if path_matched else "Not found")
            fn, params = found
            if method in ("POST", "PUT", "PATCH", "DELETE") and raw and "application/json" not in self.headers.get("Content-Type", ""):
                raise ApiError(415, "Send JSON (Content-Type: application/json)")
            rate_limit(f"api:{self.client_address[0]}", 600)
            ctx = Ctx(self, method, path, urllib.parse.parse_qs(query), raw, params)
            ctx.user = current_user(ctx)
            if ctx.user: rate_limit(f"user:{ctx.user['id']}", 400)
            result = fn(ctx)
            ctx.conn.commit()
            integrations.flush()  # messages are sent only once the changes are saved
            if isinstance(result, Raw):
                return self._send(200, result.data, result.ctype)
            status, payload = (result if isinstance(result, tuple) else (200, result))
            self._json(status, payload, ctx)
        except ApiError as e:
            if ctx: ctx.conn.rollback()
            integrations.discard()
            self._json(e.status, {"error": e.msg}, ctx)
        except Exception:
            if ctx: ctx.conn.rollback()
            integrations.discard()
            log.error("Unhandled error on %s %s\n%s", method, path, traceback.format_exc())
            self._json(500, {"error": "Something went wrong on our side. Please try again."}, ctx)
        finally:
            if ctx: ctx.conn.close()

    def _static(self, path):
        if path.startswith("/uploads/"):
            base, rel = UPLOAD_DIR.resolve(), path[len("/uploads/"):]
        else:
            base, rel = PUBLIC_DIR.resolve(), (path.lstrip("/") or "index.html")
        target = (base / rel).resolve()
        if not (target.is_file() and base in target.parents):
            if path.startswith("/uploads/"):
                return self._send(404, b"Not found", "text/plain; charset=utf-8")
            target = PUBLIC_DIR / "index.html"  # single-page app fallback
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix.lower() == ".svg": ctype = "application/octet-stream"  # never serve SVG (script risk)
        extra = [("Content-Security-Policy", "default-src 'none'; img-src 'self'; sandbox")] if path.startswith("/uploads/") else []
        return self._send(200, target.read_bytes(), ctype, extra)

# ----------------------------------------------------------------- demo data
def load_demo(c):
    """Test data only. Clearly flagged is_demo=1. Fictional business names; demo passwords must be changed before any deployment."""
    if c.execute("select 1 from users where email='seller@demo.egec.local'").fetchone():
        return {"note": "demo data already loaded"}
    ts = now_iso()
    cust = new_id(); sel = new_id(); riduid = new_id(); adm = None
    pw = hash_pw("Demo-Pass-123")
    c.execute("insert into users(id,name,email,phone,password_hash,role,created_at) values(?,?,?,?,?,'customer',?)", (cust, "Demo Customer", "customer@demo.egec.local", "0241234567", pw, ts))
    c.execute("insert into users(id,name,email,phone,password_hash,role,created_at) values(?,?,?,?,?,'seller',?)", (sel, "Demo Seller", "seller@demo.egec.local", "0551234567", pw, ts))
    c.execute("insert into users(id,name,email,phone,password_hash,role,created_at) values(?,?,?,?,?,'rider',?)", (riduid, "Demo Rider", "rider@demo.egec.local", "0201234567", pw, ts))
    rid = new_id()
    c.execute("insert into riders(id,user_id,vehicle,active) values(?,?,'Motorbike',1)", (rid, riduid))
    official_owner = c.execute("select id from users where role='admin' limit 1").fetchone()
    if official_owner:
        sid_off = new_id()
        c.execute("insert into stores(id,owner_id,name,description,category,phone,area,address,lat,lng,publish_location,status,created_at) values(?,?,?,?,?,?,?,?,?,?,1,'approved',?)",
                  (sid_off, official_owner["id"], "EGEC Official Store", "Our own range of groceries, kitchen and electronics.", "Groceries", "0302000000", "Prampram", "Pram Mall, Prampram", 5.7167, -0.0833, ts))
        c.execute("update settings set value=? where key='official_store_id'", (sid_off,))
    sid = new_id()
    c.execute("insert into stores(id,owner_id,name,description,category,phone,area,address,lat,lng,publish_location,status,commission_rate,created_at) values(?,?,?,?,?,?,?,?,?,?,1,'approved',0.08,?)",
              (sid, sel, "Coastal Grill Kitchen (demo)", "Demo restaurant listing. Grilled fish, jollof and Ghanaian favourites.", "Ghana Food", "0551234567", "Osu", "Oxford Street, Osu", 5.5560, -0.1830, ts))
    demo = [
        ("own", "Long Grain Rice 5kg", "Premium parboiled long-grain rice.", "Groceries", "Rice & Grains", 6500, 7500, 120, "bag"),
        ("own", "Vegetable Cooking Oil 3L", "Refined vegetable oil for everyday cooking.", "Groceries", "Oils & Spices", 5200, None, 80, "bottle"),
        ("own", "Fresh Tilapia (1kg)", "Cleaned and packed fresh tilapia.", "Groceries", "Fresh Produce", 3500, 4000, 40, "pack"),
        ("own", "50 inch 4K Smart TV", "Smart TV with HDR and built-in streaming apps.", "Electronics & TVs", "Televisions", 149900, 189900, 12, "each"),
        ("own", "Blender 1.5L", "Glass jar blender, 2-speed with pulse.", "Home & Kitchen", "Appliances", 25900, 32000, 25, "each"),
        ("own", "Non-stick Frying Pan 28cm", "Even heat, induction-friendly base.", "Home & Kitchen", "Cookware", 8900, None, 30, "each"),
        ("own", "Multivitamin (60 tablets)", "Daily vitamins for energy and immunity.", "Beauty & Health", "Vitamins", 5500, 8500, 60, "bottle"),
        ("own", "SPF 50 Sunscreen Gel", "Lightweight daily sun protection for Ghana's climate.", "Beauty & Health", "Skincare", 4200, 6500, 80, "tube"),
        ("own", "Kids Cotton T-shirt Set (3)", "Soft cotton, everyday wear.", "Baby & Kids", "Kids Clothing", 6900, None, 45, "set"),
        ("own", "Yoga Mat 6mm", "Non-slip mat with carry strap.", "Sports & Fitness", "Fitness Equipment", 7200, 9000, 20, "each"),
        ("seller", "Jollof Rice Meal Box", "Smoky party jollof with chicken and salad.", "Ghana Food", "Local Dishes", 3500, None, 30, "box"),
        ("seller", "Grilled Tilapia Platter", "Whole grilled tilapia, kelewele and pepper sauce. Serves 1–2.", "Hotels & Restaurants", "Restaurants", 8500, 9500, 15, "plate"),
        ("seller", "Waakye Special", "Waakye with shito, gari, egg and fish.", "Ghana Food", "Local Dishes", 2800, None, 40, "plate"),
    ]
    for src, name, desc, cat, sub, price, old, stock, unit in demo:
        if src == "own" and not official_owner: continue  # no admin yet → no official store for own products
        pid = new_id()
        store = sid_off if src == "own" else sid
        c.execute("insert into products(id,store_id,source,name,description,category,subcategory,brand,price,old_price,stock,unit,status,is_demo,created_at) values(?,?,?,?,?,?,?,?,?,?,?,?,'active',1,?)",
                  (pid, store, src, name, desc, cat, sub, "Demo", price, old, stock, unit, ts))
    c.execute("insert or ignore into affiliate_retailers(id,name,website,integration,notes,status) values('jumia','Jumia Ghana','https://www.jumia.com.gh','manual_import','Demo affiliate listing. Requires approval first.','pending')")
    c.execute("insert into products(id,store_id,source,affiliate_retailer_id,external_url,name,description,category,subcategory,brand,price,old_price,stock,unit,status,is_demo,created_at) values(?,NULL,'affiliate','jumia',?,?,?,?,?,?,?,?,0,'each','active',1,?)",
              (new_id(), "https://www.jumia.com.gh/", "Demo affiliate product (hidden until Jumia is approved)", "Sold by the retailer. Demo link only.", "Electronics & TVs", "Phones", "Demo", 99900, 119900, ts))
    c.commit()
    return {"demo_accounts": {"customer": "customer@demo.egec.local", "seller": "seller@demo.egec.local", "rider": "rider@demo.egec.local", "password": "Demo-Pass-123"}}

def main(argv):
    admin_email = os.environ.get("ADMIN_EMAIL"); admin_pw = os.environ.get("ADMIN_PASSWORD")
    c = connect()
    init_db(c, admin_email, admin_pw)
    if "--demo" in argv:
        info = load_demo(c)
        load_catalog_v2(c)
        c.commit()
        log.warning("DEMO DATA LOADED — do not use these accounts in production: %s", info)
    c.close()
    if "--init-only" in argv: return
    if not PAYSTACK_SECRET and PAYMENT_MODE == "paystack": log.error("PAYMENT_MODE=paystack but PAYSTACK_SECRET_KEY is empty")
    if PAYMENT_MODE == "mock": log.warning("PAYMENT_MODE=mock: TEST payments only, no money moves")
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    log.info("Easy Go Easy Come running on http://%s:%s", HOST, PORT)
    try: srv.serve_forever()
    except KeyboardInterrupt: pass

if __name__ == "__main__":
    main(sys.argv[1:])
