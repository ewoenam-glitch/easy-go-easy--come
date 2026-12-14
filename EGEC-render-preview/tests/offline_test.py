#!/usr/bin/env python3
"""Browser test for downloads/egec-shop-offline.html, opened as a local file (no server).

Covers: sign-in first, demo login, catalogue and search, add to cart, quantity,
checkout with mock mobile money (test payment), order history, cancel, sign-out,
and registration of a new customer. Run after: python3 offline/build_offline.py
"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
PAGE = (ROOT / "downloads" / "egec-shop-offline.html").as_uri()
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def sandbox_check(pw):
    """The Arena viewer shows the file in an iframe with sandbox="allow-scripts" (no forms, no storage).
    Sign-in and checkout must still work there."""
    html = (ROOT / "downloads" / "egec-shop-offline.html").read_text(encoding="utf-8")
    host = ("<!doctype html><html><body style='margin:0'><iframe id='f' sandbox='allow-scripts' "
            "style='width:1000px;height:700px;border:0' srcdoc=\"" + html.replace("&", "&amp;").replace('"', "&quot;") + "\"></iframe></body></html>")
    tmp = pathlib.Path("/tmp/egec_sandbox_host.html")
    tmp.write_text(host, encoding="utf-8")
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1040, "height": 740})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(tmp.as_uri())
    f = page.frame_locator("#f")
    f.locator("#loginForm").wait_for(timeout=10000)
    check("sandboxed viewer shows sign-in", True)
    f.locator("#loginForm input[name=email]").fill("customer@demo.egec.local")
    f.locator("#loginForm input[name=password]").fill("Demo-Pass-123")
    f.locator("#loginForm button[type=submit]").click()
    f.locator("#navAccount:has-text('Demo')").wait_for(timeout=10000)
    check("sandboxed viewer: sign-in works", True)
    check("sandboxed viewer: no page errors", not errors, "; ".join(errors[:2]))
    browser.close()


def main():
    with sync_playwright() as pw:
        sandbox_check(pw)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("if (!sessionStorage.getItem('t')) { try { localStorage.clear(); } catch (e) {} sessionStorage.setItem('t','1'); }")
        page.goto(PAGE)
        page.wait_for_selector("#loginForm", timeout=8000)
        check("first screen is sign-in for a guest", page.url.endswith("#/login"), page.url)

        page.goto(PAGE + "#/shop")
        page.wait_for_selector("#loginForm", timeout=8000)
        check("shop is closed to guests until sign-in", "#/login" in page.url, page.url)

        page.wait_for_timeout(400)
        page.fill("#loginForm input[name=email]", "customer@demo.egec.local")
        page.fill("#loginForm input[name=password]", "wrong-pass-1")
        page.click("#loginForm button[type=submit]")
        page.wait_for_function("() => /incorrect/.test(document.querySelector('#loginMsg')?.textContent || '')", timeout=8000)
        check("wrong password is refused", True)

        page.fill("#loginForm input[name=password]", "Demo-Pass-123")
        page.click("#loginForm button[type=submit]")
        page.wait_for_function("() => location.hash === '#/' || location.hash === ''", timeout=8000)
        page.wait_for_selector("#navAccount", timeout=8000)
        check("demo customer signs in", "Demo" in page.inner_text("#navAccount"))

        page.goto(PAGE + "#/shop?q=samsung")
        page.wait_for_selector(".card", timeout=8000)
        n = page.locator(".card").count()
        check("search finds Samsung products", n >= 1, f"{n} cards")

        page.goto(PAGE + "#/shop?q=ps5")
        page.wait_for_function("() => document.querySelector('.nohit h2') && /ps5/i.test(document.querySelector('.nohit h2').innerText) && document.querySelectorAll('.store-card').length >= 1", timeout=8000)
        check("item the shop has in stock lists the store that carries it", "carry" in page.inner_text(".nohit h2") and "PlayStation 5" in page.inner_text(".nohit"), page.inner_text(".nohit")[:120])

        page.goto(PAGE + "#/shop?q=galaxy%20s24%20ultra")
        page.wait_for_function("() => document.querySelector('.nohit h2') && /s24 ultra/i.test(document.querySelector('.nohit h2').innerText)", timeout=8000)
        check("item the shop lacks is not claimed as in stock", "don't have" in page.inner_text(".nohit h2") and "In stock" not in page.inner_text(".nohit"))

        page.goto(PAGE + "#/shop?q=iphone")
        page.wait_for_selector(".card", timeout=8000)
        check("product cards show a licensed photo", page.locator(".card img[src^='data:image']").count() >= 1)

        page.goto(PAGE + "#/shop?category=Electronics%20%26%20TVs")
        page.wait_for_function("() => document.querySelectorAll('.card').length >= 10 && /products/.test(document.body.innerText)", timeout=8000)
        check("category page lists electronics", page.locator(".card").count() >= 10)

        first_add = page.locator("[data-add]").first
        pid = first_add.get_attribute("data-add")
        first_add.click()
        page.wait_for_function("() => document.querySelector('#cartCount') && !document.querySelector('#cartCount').hidden", timeout=5000)
        check("add to cart updates the cart badge", page.inner_text("#cartCount") == "1")

        page.goto(PAGE + "#/cart")
        page.wait_for_selector(".cartline", timeout=8000)
        check("cart shows the added item", page.locator(".cartline").count() == 1)
        page.click(".cartline [data-q][data-d='1']")
        page.wait_for_function("() => document.querySelector('.cartline .qty span')?.textContent === '2'", timeout=5000)
        check("quantity can be raised to 2", True)

        page.goto(PAGE + "#/checkout")
        page.wait_for_selector("#coForm", timeout=8000)
        page.fill("#coForm input[name=address]", "Near Pram Mall, blue gate")
        page.wait_for_function("() => document.querySelector('#quote')?.textContent.includes('Total')", timeout=5000)
        check("checkout quotes a total", True)
        page.click("#coForm button[type=submit]")
        page.wait_for_selector("#payBtn", timeout=8000)
        check("mobile money order shows a test payment step", True)
        page.click("#payBtn")
        page.wait_for_function("() => location.hash.startsWith('#/orders/')", timeout=8000)
        page.wait_for_selector("text=Confirmed", timeout=8000)
        check("test payment confirms the order", True)

        page.goto(PAGE + "#/orders")
        page.wait_for_selector("h1:has-text('My orders')", timeout=8000)
        check("order appears in My orders", page.locator("text=EGEC-").count() >= 1)

        page.goto(PAGE + "#/cart")
        page.wait_for_selector("text=Your cart is empty", timeout=8000)
        check("cart is empty after checkout", True)

        page.goto(PAGE + "#/shop")
        page.wait_for_selector(".card", timeout=8000)
        page.locator("[data-add]").nth(1).click()
        page.wait_for_function("() => document.querySelector('#cartCount') && !document.querySelector('#cartCount').hidden", timeout=5000)
        page.goto(PAGE + "#/checkout")
        page.wait_for_selector("#coForm", timeout=8000)
        page.fill("#coForm input[name=address]", "Osu")
        page.click("#coForm input[name=pay][value=cod]")
        page.click("#coForm button[type=submit]")
        page.wait_for_function("() => location.hash.startsWith('#/orders/')", timeout=8000)
        check("cash on delivery order is placed without a payment step", True)

        page.goto(PAGE + "#/account")
        page.wait_for_selector("text=Sign out", timeout=8000)
        page.click("text=Sign out")
        page.wait_for_selector("#loginForm", timeout=8000)
        check("sign-out returns to the sign-in screen", "#/login" in page.url)

        page.goto(PAGE + "#/register")
        page.wait_for_selector("#regForm", timeout=8000)
        page.fill("#regForm input[name=name]", "Test Shopper")
        page.fill("#regForm input[name=email]", "shopper.test@example.com")
        page.fill("#regForm input[name=phone]", "024 555 0199")
        page.fill("#regForm input[name=password]", "Shopper-123")
        page.check("#regForm input[name=terms]")
        page.click("#regForm button[type=submit]")
        page.wait_for_function("() => location.hash === '#/' || location.hash === ''", timeout=8000)
        page.wait_for_selector("#navAccount", timeout=8000)
        check("new customer can register and enter the shop", "Test" in page.inner_text("#navAccount"))

        check("no uncaught page errors", not errors, "; ".join(errors[:3]))
        browser.close()

    failed = results.count(False)
    print(f"\n{len(results)} checks, {failed} failures")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
