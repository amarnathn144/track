import re
import sys
import os
import random
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
import db

CURRENCY_RE = re.compile(r"([\$\€\£\₹\¥])")
PRICE_RE = re.compile(r"[\$\€\£\₹\¥]?\s*([\d,]+(?:\.\d{1,2})?)")

_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36 Edg/123.0.0.0",
]


def _extract(text):
    m = PRICE_RE.search(text.replace(" ", " "))
    if m:
        price = float(m.group(1).replace(",", ""))
        cur = CURRENCY_RE.search(text)
        return price, cur.group(1) if cur else "₹"
    return None, "₹"


def _from_schema_org(html):
    """Extract price from schema.org JSON-LD or offers regex — first match wins."""
    import json
    pattern = re.compile(r'<script[^>]+type=[^>]*ld.json[^>]*>(.*?)</script>', re.DOTALL)
    for m in pattern.finditer(html):
        try:
            data = json.loads(m.group(1))
            offers = data.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0]
            price = offers.get("price") or offers.get("Price")
            currency = offers.get("priceCurrency", "INR")
            if price:
                symbol = "₹" if currency == "INR" else ("$" if currency == "USD" else currency)
                return float(price), symbol
        except Exception:
            continue
    m = re.search(r'"offers"\s*:\s*\{[^}]*"price"\s*:\s*(\d+(?:\.\d+)?)[^}]*"priceCurrency"\s*:\s*"([^"]+)"', html)
    if m:
        symbol = "₹" if m.group(2) == "INR" else ("$" if m.group(2) == "USD" else m.group(2))
        return float(m.group(1)), symbol
    return None, "₹"


def _amazon(soup):
    for sel in ["span.a-price > span.a-offscreen", ".a-price .a-offscreen", "#priceblock_ourprice"]:
        tag = soup.select_one(sel)
        if tag:
            return _extract(tag.get_text(strip=True))
    return None, "$"


def _generic(soup):
    for tag in soup.find_all(lambda t: t.name in ("span", "div", "p", "strong")
                              and any("price" in c.lower() for c in t.get("class", []))):
        text = tag.get_text(strip=True)
        p, c = _extract(text)
        if p and p > 0:
            return p, c
    for tag in soup.find_all(["span", "div", "p", "strong"]):
        text = tag.get_text(strip=True)
        if CURRENCY_RE.search(text) and len(text) < 20:
            p, c = _extract(text)
            if p and p > 0:
                return p, c
    return None, "$"


def _get_title(soup):
    tag = soup.find("title")
    if not tag:
        return None
    title = tag.get_text(strip=True)
    for suffix in [" - Amazon", " | Amazon", " - Flipkart", " | Flipkart"]:
        title = title.replace(suffix, "")
    return title[:100]


def fetch_price(url, browser):
    context = browser.new_context(
        user_agent=random.choice(_USER_AGENTS),
        viewport={"width": 1280, "height": 800},
        locale="en-IN",
    )
    page = context.new_page()
    page.route("**/*", lambda route: route.abort()
               if route.request.resource_type in ("image", "media", "font")
               else route.continue_())
    try:
        page.goto(url, wait_until="networkidle", timeout=40000)
        page.wait_for_timeout(1500)
        html = page.content()
    except PWTimeout:
        raise RuntimeError("Timed out")
    finally:
        context.close()

    soup = BeautifulSoup(html, "html.parser")
    title = _get_title(soup)

    # Try schema.org / variant JSON first — most reliable across all sites
    price, currency = _from_schema_org(html)

    # Fallback to site-specific CSS selectors
    if price is None:
        domain = url.lower()
        if "amazon." in domain:
            price, currency = _amazon(soup)
        else:
            price, currency = _generic(soup)

    return price, currency, title


def main():
    import argparse, requests as req_lib

    parser = argparse.ArgumentParser()
    parser.add_argument("--api", help="Deployed app URL e.g. https://your-app.railway.app")
    parser.add_argument("--key", help="API key (or set API_KEY env var)")
    args = parser.parse_args()

    api_url = args.api or os.getenv("TRACKER_API_URL")
    api_key = args.key or os.getenv("API_KEY")

    # Always read products from the deployed API if --api given, else local DB
    if api_url:
        resp = req_lib.get(f"{api_url.rstrip('/')}/api/products")
        resp.raise_for_status()
        products = resp.json()
    else:
        db.init_db()
        products = db.get_all_products()

    if not products:
        print("No products in the tracker. Add some via the website first.")
        return

    print(f"\nChecking {len(products)} product(s)...\n")
    print("-" * 60)

    alerts = []
    push_results = []  # collected for API push

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)

        for p in products:
            name = p["name"] or p["url"][:50]
            print(f"  {name}")
            print(f"  {p['url'][:70]}...")
            try:
                price, currency, title = fetch_price(p["url"], browser)

                if price:
                    prev_price = p["current_price"]
                    base_price = p["base_price"]
                    target_pct = p["target_pct"]

                    if base_price is None:
                        base_price = price

                    # % change vs last check
                    change_str = ""
                    if prev_price:
                        diff_pct = ((price - prev_price) / prev_price) * 100
                        if diff_pct < 0:
                            change_str = f"  ↓ {abs(diff_pct):.1f}% from last check"
                        elif diff_pct > 0:
                            change_str = f"  ↑ {diff_pct:.1f}% from last check"
                        else:
                            change_str = "  → no change"

                    # % drop from base
                    drop_from_base = ((price - base_price) / base_price) * 100
                    base_str = f"  (base: {currency}{base_price:,.0f}, {drop_from_base:+.1f}%)"

                    alerted = False
                    target_str = ""
                    if target_pct:
                        if drop_from_base <= -target_pct:
                            target_str = f"  🎯 TARGET DROP REACHED! (>{target_pct}% drop from base)"
                            alerted = True
                            alerts.append((name, currency, price, base_price, drop_from_base, target_pct))
                        else:
                            remaining = target_pct + drop_from_base
                            target_str = f"  (need {remaining:.1f}% more drop to hit -{target_pct}% target)"

                    print(f"  Price : {currency}{price:,.2f}{change_str}{base_str}{target_str}")

                    # Write locally if no API, else queue for push
                    if not api_url:
                        db.update_product_price(p["id"], price, currency)
                        db.add_price_history(p["id"], price)
                        if title and p["name"] == p["url"][:80]:
                            db.update_product_name(p["id"], title)
                        db.set_alerted(p["id"], alerted)
                    else:
                        push_results.append({
                            "id": p["id"],
                            "price": price,
                            "currency": currency,
                            "name": title if (title and p["name"] == p["url"][:80]) else None,
                            "alerted": alerted,
                        })
                else:
                    print(f"  Price : Could not extract price")

            except Exception as e:
                print(f"  Error : {e}")

            print()

        browser.close()

    # Push results to deployed API
    if api_url and push_results:
        print("Pushing results to deployed app...")
        resp = req_lib.post(
            f"{api_url.rstrip('/')}/api/update-prices",
            json={"results": push_results},
            headers={"X-API-Key": api_key or ""},
        )
        if resp.ok:
            print(f"Done — {resp.json()['updated']} product(s) updated on server.")
        else:
            print(f"Push failed: {resp.status_code} {resp.text}")

    print("-" * 60)
    if alerts:
        print(f"\n🎯 {len(alerts)} product(s) hit drop target:\n")
        for name, currency, price, base, drop, tgt in alerts:
            print(f"  • {name}: {currency}{price:,.2f}  ({abs(drop):.1f}% below base of {currency}{base:,.0f}, target was {tgt}%)")
    else:
        print("\nNo products have hit their drop target yet.")
    print()


if __name__ == "__main__":
    main()
