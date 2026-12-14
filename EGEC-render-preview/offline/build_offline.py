#!/usr/bin/env python3
"""Build downloads/egec-shop-offline.html: the real shop UI plus an in-browser stand-in for the API.

Data comes from the demo server (catalogue, stores, categories) and the demo database
(demo customer, active promo codes, search hints). Run from the project folder while the
demo server is running on EGEC_BASE (default http://127.0.0.1:8000).
"""
import ast
import base64
import datetime
import json
import os
import pathlib
import sqlite3
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = os.environ.get("EGEC_BASE", "http://127.0.0.1:8000")
DB = ROOT / "data" / "egec.db"
OUT = ROOT / "downloads" / "egec-shop-offline.html"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=20) as r:
        return json.load(r)


def all_products():
    items, page = [], 1
    while True:
        r = get(f"/api/products?page={page}")
        items += r["products"]
        if page >= r["pages"]:
            return items
        page += 1


def server_const(name):
    """Read a constant from server.py without importing it (the offline copy uses the same search rules)."""
    tree = ast.parse((ROOT / "server.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == name for t in node.targets):
            return ast.literal_eval(node.value)
    return None


def search_hints():
    return server_const("SEARCH_CATEGORY_HINTS") or {}


MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def shrink(raw, mime):
    """Make photos smaller for the offline file when Pillow is installed (optional). Returns (bytes, mime)."""
    try:
        import io
        from PIL import Image
    except ImportError:
        return raw, mime
    im = Image.open(io.BytesIO(raw))
    if max(im.size) <= PHOTO_MAX_SIDE:
        return raw, mime
    im = im.convert("RGB")
    im.thumbnail((PHOTO_MAX_SIDE, PHOTO_MAX_SIDE))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=80, optimize=True)
    return out.getvalue(), "image/jpeg"


PHOTO_MAX_SIDE = 480


def embed_photos(con):
    """Photos as data URIs, stored once, so the offline file shows them without a server.
    Each keeps its source, licence and credit line."""
    uploads = pathlib.Path(os.environ.get("EGEC_UPLOADS", ROOT / "uploads"))
    photos = {}
    for pid, url, source_name, source_url, licence, credit in con.execute(
            "select product_id, url, source_name, source_url, licence, credit from product_images order by position, id"):
        path = uploads / pathlib.Path(url).name
        mime = MIME.get(path.suffix.lower())
        if not mime or not path.is_file():
            continue
        raw, mime = shrink(path.read_bytes(), mime)
        data = "data:%s;base64,%s" % (mime, base64.b64encode(raw).decode("ascii"))
        photos.setdefault(pid, []).append({"url": data, "source_name": source_name, "source_url": source_url,
                                           "licence": licence, "credit": credit})
    return photos


def main():
    meta = get("/api/meta")
    # The offline copy has no maps key, no affiliate retailers and no live payment mode.
    meta.update({"maps_key": None, "retailers": [], "payment_mode": "mock", "demo_mode": True})
    products = all_products()
    stores = get("/api/stores")["stores"]

    con = sqlite3.connect(DB)
    demo = con.execute("select name, email, phone from users where email=?", ("customer@demo.egec.local",)).fetchone()
    if not demo:
        raise SystemExit("Demo customer not found in data/egec.db. Start the demo server once with --demo.")
    photos = embed_photos(con)
    promos = [{"code": c, "percent": p, "min_subtotal": m}
              for c, p, m in con.execute("select code, percent, min_subtotal from promo_codes where active=1")]
    con.close()

    data = {
        "built_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "meta": meta,
        "products": products,
        "stores": stores,
        "promos": promos,
        "hints": search_hints(),
        "aliases": server_const("SEARCH_ALIASES") or {},
        "stop": sorted(server_const("SEARCH_STOP") or []),
        "photos": photos,
        # Demo password for the demo customer (documented in SETUP.md). Not a real account.
        "demo": {"name": demo[0], "email": demo[1], "phone": demo[2], "password": "Demo-Pass-123"},
    }

    def js_safe(text):
        return text.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")

    index = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "public" / "app.css").read_text(encoding="utf-8")
    app_js = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
    shim = (ROOT / "offline" / "shop-offline.js").read_text(encoding="utf-8")

    link = '<link rel="stylesheet" href="/app.css">'
    script = '<script src="/app.js"></script>'
    for tag in (link, script):
        if index.count(tag) != 1:
            raise SystemExit(f"Expected exactly one {tag!r} in public/index.html")

    data_js = "window.EGEC_OFFLINE_DATA = " + js_safe(json.dumps(data, ensure_ascii=False)) + ";"
    html = index.replace(link, "<style>\n" + css + "\n</style>")
    html = html.replace(script, "<script>" + data_js + "</script>\n<script>" + js_safe(shim)
                        + "</script>\n<script>" + js_safe(app_js) + "</script>")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(html, encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB): {len(products)} products, {len(stores)} stores, {sum(len(v) for v in photos.values())} photos, "
          f"{len(promos)} promo codes")


if __name__ == "__main__":
    main()
