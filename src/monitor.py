#!/usr/bin/env python3
"""Check verified prices daily and email only qualifying drops."""

import json
import os
import re
import smtplib
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape
from pathlib import Path
from urllib.parse import parse_qs, unquote, urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent.parent
PRODUCTS_FILE = BASE_DIR / "products.json"
PRICES_FILE = BASE_DIR / "prices.json"


class PriceUnavailable(ValueError):
    """The source didn't establish a comparable price."""


@dataclass(frozen=True)
class Quote:
    amount: float
    selection: str


def page_key(url):
    parts = urlsplit(url)
    return (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"))


def id_text(value):
    return str(value).strip() if value is not None else ""


def schema_type(node, name):
    types = node.get("@type", [])
    return name in {id_text(t).rstrip("/").rsplit("/", 1)[-1]
                    for t in (types if isinstance(types, list) else [types])}


def availability_is_in_stock(value):
    return id_text(value).rstrip("/").rsplit("/", 1)[-1] == "InStock"


def checked_amount(raw):
    # Structured fields must contain exactly one positive amount, not a range or
    # a string combining the former and current price.
    raw = id_text(raw)
    if not re.fullmatch(r"[0-9]+(?:[.,][0-9]{1,2})?", raw):
        raise PriceUnavailable("invalid price in source")
    amount = Decimal(raw.replace(",", "."))
    if not Decimal(0) < amount < Decimal(1_000_000):
        raise PriceUnavailable("price outside supported range")
    return float(amount)


def make_quote(observations):
    if not observations:
        raise PriceUnavailable("no matching in-stock offer")
    if len(set(observations.values())) != 1:
        raise PriceUnavailable("different in-stock prices; configure a variant ID or SKU")
    return Quote(next(iter(observations.values())), json.dumps(sorted(observations)))


def record_quote(observations, key, amount):
    if key in observations and observations[key] != amount:
        raise PriceUnavailable("conflicting prices for the same offer")
    observations[key] = amount


def jsonld_nodes(data):
    if isinstance(data, list):
        for node in data:
            yield from jsonld_nodes(node)
    elif isinstance(data, dict):
        yield data
        for key in ("@graph", "mainEntity", "hasVariant"):
            yield from jsonld_nodes(data.get(key))


def node_urls(node):
    for key in ("url", "@id", "mainEntityOfPage"):
        value = node.get(key)
        if isinstance(value, dict):
            value = value.get("@id") or value.get("url")
        if isinstance(value, str) and value and not value.startswith("#"):
            yield value


def matching_product_nodes(soup, url):
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (ValueError, TypeError):
            continue
        for node in jsonld_nodes(data):
            if schema_type(node, "Product") and any(
                page_key(urljoin(url, address)) == page_key(url) for address in node_urls(node)
            ):
                yield node


def parse_html_quote(html, url, currency, variant_id="", sku="", css_selector=None):
    soup = BeautifulSoup(html, "html.parser")
    observations = {}
    for product in matching_product_nodes(soup, url):
        offers = product.get("offers", [])
        if isinstance(offers, dict):
            offers = [offers]
        if not isinstance(offers, list):
            continue
        for offer in offers:
            if not isinstance(offer, dict) or not schema_type(offer, "Offer"):
                continue
            offer_url = urljoin(url, offer.get("url") or url)
            if page_key(offer_url) != page_key(url):
                continue
            offer_variant = parse_qs(urlsplit(offer_url).query).get("variant", [""])[0]
            offer_sku = id_text(offer.get("sku") or product.get("sku"))
            if (variant_id and variant_id != offer_variant) or (sku and sku != offer_sku):
                continue
            if not availability_is_in_stock(offer.get("availability")):
                continue
            if id_text(offer.get("priceCurrency")).upper() != currency:
                raise PriceUnavailable("missing or unexpected offer currency")
            key = "variant:" + offer_variant if offer_variant else (
                "sku:" + offer_sku if offer_sku else "unlabelled-product-offer"
            )
            record_quote(observations, key, checked_amount(offer.get("price")))

    quote = make_quote(observations)
    if css_selector:
        # A visual price can corroborate an offer, never assign its identity or currency.
        try:
            matches = soup.select(css_selector)
        except (ValueError, NotImplementedError):
            raise PriceUnavailable("invalid CSS selector") from None
        if len(matches) != 1:
            raise PriceUnavailable("CSS selector did not identify one exact price")
        tag = matches[0]
        if checked_amount(tag.get("content") or tag.get("data-price-amount") or tag.get_text(strip=True)) != quote.amount:
            raise PriceUnavailable("CSS price disagrees with structured offer")
    return quote


def request_page(url):
    try:
        response = requests.get(url, timeout=25)
        response.raise_for_status()
    except requests.RequestException:
        raise PriceUnavailable("source request failed") from None
    if page_key(response.url) != page_key(url):
        raise PriceUnavailable("source redirected to a different product page")
    return response


def shopify_quote(url, handle, currency, variant_id="", sku=""):
    parts = urlsplit(url)
    endpoint = urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/") + ".json", "", ""))
    try:
        data = request_page(endpoint).json()
    except json.JSONDecodeError:
        raise PriceUnavailable("Shopify did not return valid product JSON") from None
    product = data.get("product") if isinstance(data, dict) else None
    if not isinstance(product, dict) or product.get("handle") != handle:
        raise PriceUnavailable("Shopify response did not match the product handle")
    variants = product.get("variants")
    if not isinstance(variants, list) or not variants:
        raise PriceUnavailable("no Shopify variants found")
    candidates = []
    for item in variants:
        if not isinstance(item, dict):
            continue
        item_id, item_sku = id_text(item.get("id")), id_text(item.get("sku"))
        if (variant_id and item_id != variant_id) or (sku and item_sku != sku):
            continue
        if item.get("available") is False:
            continue
        if item.get("available") is not True:
            raise PriceUnavailable("Shopify did not verify variant availability")
        if not item_id:
            raise PriceUnavailable("Shopify variant is missing its ID")
        candidates.append((item_id, item))
    if not candidates or ((variant_id or sku) and len(candidates) != 1):
        raise PriceUnavailable("configured Shopify variant is unavailable or not unique")
    observations = {}
    page_quote = None
    for item_id, item in candidates:
        actual = id_text(item.get("currency") or product.get("currency")).upper()
        amount = checked_amount(item.get("price"))
        if not actual:
            if page_quote is None:
                page_quote = parse_html_quote(request_page(url).text, url, currency, variant_id, sku)
            verified = json.loads(page_quote.selection)
            item_sku = id_text(item.get("sku"))
            same_selection = ("variant:" + item_id in verified
                              or (item_sku and "sku:" + item_sku in verified)
                              or (len(variants) == 1 and verified == ["unlabelled-product-offer"]))
            if not same_selection or page_quote.amount != amount:
                raise PriceUnavailable("Shopify and product page did not verify the same offer")
            actual = currency
        if actual != currency:
            raise PriceUnavailable("unexpected Shopify currency")
        record_quote(observations, "variant:" + item_id, amount)
    return make_quote(observations)


def get_price(url, currency, variant_id=None, sku=None, css_selector=None):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise PriceUnavailable("product URL must be HTTPS without credentials")
    currency = id_text(currency).upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise PriceUnavailable("configure a three-letter currency code")
    query_variants = parse_qs(parts.query).get("variant", [])
    variant_id, sku = id_text(variant_id), id_text(sku)
    if len(query_variants) > 1 or (variant_id and query_variants and variant_id != query_variants[0]):
        raise PriceUnavailable("conflicting variant IDs in product URL and settings")
    variant_id = variant_id or (query_variants[0] if query_variants else "")
    match = re.search(r"/products/([^/]+)/?$", parts.path)
    if match and not css_selector:
        return shopify_quote(url, unquote(match[1]), currency, variant_id, sku)
    return parse_html_quote(request_page(url).text, url, currency, variant_id, sku, css_selector)


def send_email(subject, body_html):
    smtp_host = os.environ.get("SMTP_HOST") or "smtp.gmail.com"
    smtp_port = int((os.environ.get("SMTP_PORT") or "587"))
    smtp_user = os.environ["SMTP_USER"]
    smtp_pass = os.environ["SMTP_PASS"]
    to_addr   = os.environ["NOTIFY_EMAIL"]
    if not all((smtp_user, smtp_pass, to_addr)):
        raise ValueError("Missing SMTP credentials or recipient")
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = smtp_user
    msg["To"]      = to_addr
    msg.attach(MIMEText(body_html, "html", "utf-8"))
    with smtplib.SMTP(smtp_host, smtp_port) as srv:
        srv.starttls()
        srv.login(smtp_user, smtp_pass)
        srv.sendmail(smtp_user, to_addr, msg.as_string())
    print(f"  Email sent to {to_addr}")


def build_email_body(drops):
    rows = ""
    for c in drops:
        diff  = c["new"] - c["old"]
        pct   = (diff / c["old"] * 100) if c["old"] else 0
        cur   = c.get("currency", "EUR")
        label = "DROP" if diff < 0 else "RISE"
        color = "#437a22" if diff < 0 else "#a12c7b"
        arrow = "v" if diff < 0 else "^"
        rows += (
            "<tr><td style='padding:10px 16px;border-bottom:1px solid #e5e7eb'>"
            "<a href='" + escape(c["url"]) + "' style='color:#01696f;font-weight:600;text-decoration:none'>"
            + escape(c["name"]) + "</a></td>"
            "<td style='padding:10px 16px;border-bottom:1px solid #e5e7eb;text-align:center'>"
            + f"{c['old']:.2f}" + " " + cur + "</td>"
            "<td style='padding:10px 16px;border-bottom:1px solid #e5e7eb;text-align:center;"
            "font-weight:700;color:" + color + "'>" + f"{c['new']:.2f}" + " " + cur + "</td>"
            "<td style='padding:10px 16px;border-bottom:1px solid #e5e7eb;text-align:center'>"
            + arrow + " " + label + " " + f"{abs(pct):.1f}" + "%</td></tr>"
        )
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'></head>"
        "<body style='font-family:system-ui,sans-serif;background:#f7f6f2;margin:0;padding:24px'>"
        "<div style='max-width:680px;margin:0 auto;background:#fff;border-radius:12px;"
        "box-shadow:0 4px 16px rgba(0,0,0,.08);overflow:hidden'>"
        "<div style='background:#01696f;padding:24px 32px'>"
        "<h1 style='color:#fff;margin:0;font-size:20px'>Price Monitor | Price Drop Report</h1>"
        "<p style='color:#cedcd8;margin:4px 0 0;font-size:14px'>" + ts + "</p></div>"
        "<div style='padding:24px 32px'>"
        "<p style='color:#28251d;margin:0 0 20px'>Price drop(s) detected for <strong>"
        + str(len(drops)) + "</strong> product(s):</p>"
        "<table style='width:100%;border-collapse:collapse;font-size:14px'>"
        "<thead><tr style='background:#f3f0ec'>"
        "<th style='padding:10px 16px;text-align:left;color:#7a7974'>Product</th>"
        "<th style='padding:10px 16px;text-align:center;color:#7a7974'>Old Price</th>"
        "<th style='padding:10px 16px;text-align:center;color:#7a7974'>New Price</th>"
        "<th style='padding:10px 16px;text-align:center;color:#7a7974'>Change</th>"
        "</tr></thead><tbody>" + rows + "</tbody></table></div>"
        "<div style='padding:16px 32px;background:#f7f6f2;border-top:1px solid #e5e7eb'>"
        "<p style='color:#7a7974;font-size:12px;margin:0'>Sent by your GitHub Actions Price Monitor</p>"
        "</div></div></body></html>"
    )


def main():
    products = json.loads(PRODUCTS_FILE.read_text(encoding="utf-8"))
    history = json.loads(PRICES_FILE.read_text(encoding="utf-8")) if PRICES_FILE.exists() else {}
    drops, failures = [], []
    now = datetime.now(timezone.utc).isoformat()
    succeeded = 0

    for product in products:
        if product.get("active") is False:
            continue
        pid, name, url = product["id"], product["name"], product["url"]
        currency = id_text(product.get("currency")).upper()
        threshold = float(product.get("threshold_pct", 2))
        try:
            quote = get_price(url, currency, product.get("variant_id"), product.get("sku"),
                              product.get("css_selector"))
        except PriceUnavailable as error:
            failure = f"{name!r}: {error}"
            print(f"Failed price check: {failure}", file=sys.stderr)
            failures.append(failure)
            continue

        succeeded += 1
        entry = {"price": quote.amount, "checked_at": now, "currency": currency,
                 "selection": quote.selection, "source_url": url}
        series = history.setdefault(pid, {"name": name, "url": url, "history": []})
        series.update(name=name, url=url)
        saved = series["history"]
        previous = saved[-1] if saved else {}
        comparable = all(previous.get(field) == entry[field]
                         for field in ("currency", "selection", "source_url"))
        old_price = previous.get("price") if comparable else None
        print(f"Verified price for {name!r}: {quote.amount:.2f} {currency}")
        if old_price is None:
            print("  Recording verified baseline without an alert")
        elif quote.amount < old_price:
            drop_pct = (old_price - quote.amount) / old_price * 100
            if drop_pct >= threshold:
                drops.append({"name": name, "url": url, "old": old_price,
                              "new": quote.amount, "currency": currency})
        series["history"] = (saved + [entry])[-90:]
        time.sleep(5)

    # If alert delivery fails, do not advance baselines for qualifying drops.
    # Otherwise a transient SMTP error would silently consume those alerts.
    if drops:
        send_email(f"[Price Monitor] {len(drops)} price drop(s)", build_email_body(drops))
    if succeeded:
        PRICES_FILE.write_text(json.dumps(history, indent=2, ensure_ascii=False) + "\n",
                               encoding="utf-8")
    summary = f"Verified: {succeeded}; failed: {len(failures)}; qualifying drops: {len(drops)}."
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as file:
            print("### Price Monitor", summary, sep="\n\n", file=file)
            if failures:
                print(file=file)
                for failure in failures:
                    print("- " + escape(failure), file=file)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
