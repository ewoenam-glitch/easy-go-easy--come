#!/usr/bin/env python3
"""Find and import licensed product photos from Wikimedia Commons (stdlib only).

Only files whose licence allows commercial use with credit are accepted:
CC0, public domain, CC BY and CC BY-SA. Anything NC (non-commercial), ND (no derivatives) or unknown is refused.
Every imported photo keeps: source page (Commons file page), author, licence name, and the credit line shown in the shop.

Commands
  python3 tools/product_photos.py candidates "Samsung Galaxy A15" [more queries...]
  python3 tools/product_photos.py import tools/photo_manifest.json

Manifest: a JSON list of {"product_name": "...exact product name in the shop...", "file": "File:Name.jpg", "note": "optional"}.
Use "note" when the photo shows a related model; it is added to the credit line shown under the photo.
Environment: EGEC_DB (default data/egec.db), EGEC_UPLOADS (default uploads).
"""
import html, json, os, re, secrets, sqlite3, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = "https://commons.wikimedia.org/w/api.php"
UA = "EasyGoEasyCome-marketplace/1.0 (product photo import; contact: admin@demo.egec.local)"
MAX_BYTES = 3 * 1024 * 1024
SOURCE_NAME = "Wikimedia Commons"


def api(params):
    q = urllib.parse.urlencode({**params, "format": "json", "formatversion": "2"})
    req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def strip_html(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def classify(licence_key, licence_name):
    """Return (licence_code, licence_text) or None when the licence is not allowed for a shop."""
    key = (licence_key or "").lower()
    name = (licence_name or "").lower()
    if "nc" in key.split("-") or "nd" in key.split("-") or "-nc" in key or "-nd" in key or "nc" in name.split() or "nd" in name.split():
        return None
    if key.startswith("cc0") or key == "pd" or "public domain" in name:
        return ("cc0", licence_name or "CC0 public domain")
    if key.startswith("cc-by-sa"):
        return ("cc_by_sa", licence_name or "CC BY-SA")
    if key.startswith("cc-by-"):
        return ("cc_by", licence_name or "CC BY")
    return None


def search(query, limit=6):
    data = api({"action": "query", "list": "search", "srsearch": query, "srnamespace": 6, "srlimit": limit})
    return [h["title"] for h in data.get("query", {}).get("search", [])]


def file_info(title):
    data = api({"action": "query", "titles": title, "prop": "imageinfo", "iiprop": "url|mime|size|extmetadata",
                "iiurlwidth": 800})
    pages = data.get("query", {}).get("pages", [])
    if not pages or "imageinfo" not in pages[0]:
        return None
    ii = pages[0]["imageinfo"][0]
    meta = ii.get("extmetadata", {})
    return {
        "title": title,
        "page": ii.get("descriptionurl"),
        "mime": ii.get("mime"),
        "thumb": ii.get("thumburl") or ii.get("url"),
        "licence_key": meta.get("License", {}).get("value", ""),
        "licence_name": meta.get("LicenseShortName", {}).get("value", ""),
        "artist": strip_html(meta.get("Artist", {}).get("value", "")) or "Unknown author",
        "description": strip_html(meta.get("ImageDescription", {}).get("value", ""))[:160],
    }


def cmd_candidates(queries):
    for q in queries:
        print(f"\n== {q}")
        for title in search(q):
            info = file_info(title)
            if not info:
                continue
            ok = classify(info["licence_key"], info["licence_name"])
            tag = f"OK  {ok[0]}" if ok else "REFUSED"
            print(f"  [{tag}] {title}  | {info['licence_name'] or info['licence_key']} | {info['artist'][:50]} | {info['mime']}")
            time.sleep(0.2)


def download(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("file too large")
    return data


def sniff(raw):
    if raw[:8] == b"\x89PNG\r\n\x1a\n": return "png"
    if raw[:3] == b"\xff\xd8\xff": return "jpg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP": return "webp"
    return None


def cmd_import(manifest_path):
    db_path = Path(os.environ.get("EGEC_DB", ROOT / "data" / "egec.db"))
    uploads = Path(os.environ.get("EGEC_UPLOADS", ROOT / "uploads"))
    uploads.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    admin = conn.execute("select id from users where role='admin' order by created_at limit 1").fetchone()
    if not admin:
        sys.exit("No admin account in this database. Start the server with ADMIN_EMAIL and ADMIN_PASSWORD first.")
    done, skipped = 0, []
    for item in manifest:
        p = conn.execute("select id, name from products where name=?", (item["product_name"],)).fetchone()
        if not p:
            skipped.append(f"{item['product_name']}: product not found"); continue
        if conn.execute("select 1 from product_images where product_id=? and source_url=?", (p["id"], item["file"])).fetchone():
            continue  # already imported
        try:
            info = file_info(item["file"])
            if not info: raise ValueError("file not found on Commons")
            ok = classify(info["licence_key"], info["licence_name"])
            if not ok: raise ValueError(f"licence not allowed ({info['licence_name'] or info['licence_key']})")
            if info["mime"] not in ("image/jpeg", "image/png", "image/webp"): raise ValueError(f"not a photo ({info['mime']})")
            raw = download(info["thumb"])
            kind = sniff(raw)
            if not kind: raise ValueError("downloaded file is not a valid image")
            fname = f"{secrets.token_hex(16)}.{kind}"
            (uploads / fname).write_bytes(raw)
            code, licence_text = ok
            credit = f"{info['artist']} / {licence_text} / via Wikimedia Commons"
            if item.get("note"):
                credit += f" — {item['note']}"
            count = conn.execute("select count(*) from product_images where product_id=?", (p["id"],)).fetchone()[0]
            conn.execute("""insert into product_images(product_id,url,position,source_name,source_url,licence_code,licence,credit,uploaded_by,uploaded_at)
                            values(?,?,?,?,?,?,?,?,?,?)""",
                         (p["id"], f"/uploads/{fname}", count, SOURCE_NAME, info["page"], code, licence_text, credit, admin["id"],
                          datetime.now(timezone.utc).isoformat(timespec="seconds")))
            conn.commit()
            done += 1
            print(f"imported: {p['name']}  <- {item['file']}  ({licence_text})")
        except Exception as e:  # keep going; report at the end
            skipped.append(f"{item['product_name']}: {e}")
        time.sleep(0.3)
    print(f"\n{done} imported, {len(skipped)} skipped")
    for s in skipped: print("  skipped:", s)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "candidates":
        cmd_candidates(sys.argv[2:])
    elif len(sys.argv) == 3 and sys.argv[1] == "import":
        cmd_import(sys.argv[2])
    else:
        print(__doc__)
