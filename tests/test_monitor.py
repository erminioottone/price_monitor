import io
import json
import runpy
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from src import monitor

PRODUCT = "https://shop.example/item/jacket"
SHOPIFY = "https://shop.example/products/jacket"
ENTRY = Path(monitor.__file__)


def offer(price, currency="EUR", stock="InStock", **fields):
    return {"@type": "Offer", "price": price, "priceCurrency": currency,
            "availability": "https://schema.org/" + stock, **fields}


def page(*products):
    return '<script type="application/ld+json">' + json.dumps({"@graph": products}) + "</script>"


def product(url, *offers):
    return {"@type": "Product", "url": url, "offers": list(offers)}


def response(url, *, html="", payload=None):
    return Mock(url=url, text=html, **{"json.return_value": payload})


def shopify_data(*variants, handle="jacket", currency="EUR"):
    return {"product": {"handle": handle, "currency": currency, "variants": list(variants)}}


def variant(pid, price, available=True):
    return {"id": pid, "sku": "JACKET-" + str(pid), "price": price, "available": available}


class OfflineTests(unittest.TestCase):
    def setUp(self):
        self.http = self.enterContext(patch.object(requests, "get", side_effect=AssertionError("network not mocked")))
        self.smtp = self.enterContext(patch("smtplib.SMTP", side_effect=AssertionError("email not mocked")))
        self.enterContext(patch("time.sleep"))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))

    def use_response(self, result):
        self.http.side_effect = None
        self.http.return_value = result

    def test_exact_product_not_recommendation_or_global_price(self):
        html = page(product(PRODUCT, offer("165.00", sku="L")),
                    product("https://shop.example/item/socks", offer(15))) + '<span class="price">10</span>'
        self.use_response(response(PRODUCT, html=html))
        self.assertEqual(monitor.get_price(PRODUCT, "EUR").amount, 165)

    def test_reject_ambiguous_prices_select_exact_sku(self):
        self.use_response(response(PRODUCT, html=page(product(PRODUCT, offer(100, sku="M"), offer(120, sku="L")))))
        with self.assertRaisesRegex(monitor.PriceUnavailable, "different in-stock"):
            monitor.get_price(PRODUCT, "EUR")
        self.assertEqual(monitor.get_price(PRODUCT, "EUR", sku="L").amount, 120)

    def test_aggregate_stock_and_currency_never_guess(self):
        for unsafe in (offer(95, "USD"), offer(95, stock="OutOfStock"),
                       {"@type": "AggregateOffer", "lowPrice": 15, "priceCurrency": "EUR"}):
            with self.subTest(unsafe=unsafe):
                self.use_response(response(PRODUCT, html=page(product(PRODUCT, unsafe))))
                with self.assertRaises(monitor.PriceUnavailable):
                    monitor.get_price(PRODUCT, "EUR")

    def test_redirect_to_different_product_is_rejected(self):
        self.use_response(response(PRODUCT + "-other", html=page(product(PRODUCT, offer(90)))))
        with self.assertRaisesRegex(monitor.PriceUnavailable, "redirected"):
            monitor.get_price(PRODUCT, "EUR")

    def test_css_can_only_confirm_one_verified_price(self):
        html = page(product(PRODUCT, offer(95))) + '<meta id="one" content="95.00"><div id="bad">12</div>'
        self.use_response(response(PRODUCT, html=html))
        self.assertEqual(monitor.get_price(PRODUCT, "EUR", css_selector="#one").amount, 95)
        with self.assertRaisesRegex(monitor.PriceUnavailable, "disagrees"):
            monitor.get_price(PRODUCT, "EUR", css_selector="#bad")

    def test_shopify_uses_variant_not_rank_and_checks_availability(self):
        self.use_response(response(SHOPIFY + ".json", payload=shopify_data(
            variant(3, 5, available=False), variant(2, 110), variant(1, 150))))
        self.assertEqual(monitor.get_price(SHOPIFY + "?variant=1", "EUR").amount, 150)
        with self.assertRaisesRegex(monitor.PriceUnavailable, "different in-stock"):
            monitor.get_price(SHOPIFY, "EUR")
        with self.assertRaisesRegex(monitor.PriceUnavailable, "unavailable"):
            monitor.get_price(SHOPIFY, "EUR", variant_id=3)

    def test_shopify_uniform_same_identity_and_reject_wrong_handle(self):
        self.use_response(response(SHOPIFY + ".json", payload=shopify_data(variant(2, 150), variant(1, 150))))
        self.assertEqual(json.loads(monitor.get_price(SHOPIFY, "EUR").selection), ["variant:1", "variant:2"])
        self.use_response(response(SHOPIFY + ".json", payload=shopify_data(variant(1, 15), handle="different")))
        with self.assertRaisesRegex(monitor.PriceUnavailable, "handle"):
            monitor.get_price(SHOPIFY, "EUR")

    def test_shopify_missing_currency_requires_same_selection_in_html(self):
        payload = shopify_data(variant(1, 150), currency=None)
        self.http.side_effect = [
            response(SHOPIFY + ".json", payload=payload),
            response(SHOPIFY, html=page(product(SHOPIFY, offer(150, url=SHOPIFY + "?variant=1")))),
        ]
        self.assertEqual(monitor.get_price(SHOPIFY + "?variant=1", "EUR").amount, 150)
        self.http.side_effect = [
            response(SHOPIFY + ".json", payload=payload),
            response(SHOPIFY, html=page(product(SHOPIFY, offer(150, url=SHOPIFY + "?variant=2")))),
        ]
        with self.assertRaises(monitor.PriceUnavailable):
            monitor.get_price(SHOPIFY + "?variant=1", "EUR")

    def test_cli_partial_failure_and_legacy_baseline_then_verified_drop(self):
        # Execute the same file used by Actions as __main__, relocating its data
        # files and mocking every external effect.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            script = root / "src" / ENTRY.name
            script.write_bytes(ENTRY.read_bytes())
            never = PRODUCT + "-missing"
            config = [{"id": pid, "name": pid, "url": url, "currency": "EUR", "threshold_pct": 5}
                      for pid, url in (("coat", PRODUCT), ("missing", never))]
            (root / "products.json").write_text(json.dumps(config))
            history = root / "prices.json"
            history.write_text(json.dumps({"coat": {"history": [{"price": 500}]}}))
            summary = root / "step-summary.md"
            with patch.dict("os.environ", {"GITHUB_STEP_SUMMARY": str(summary), "SMTP_USER": "mock@example.com",
                                           "SMTP_PASS": "mock", "NOTIFY_EMAIL": "mock@example.com"}):
                for observed, emails in ((200, 0), (160, 1), (156, 1)):
                    result = response(PRODUCT, html=page(product(PRODUCT, offer(observed))))
                    self.http.side_effect = [result, requests.HTTPError("blocked")]
                    self.smtp.side_effect = None
                    with self.assertRaises(SystemExit) as exit_code:
                        runpy.run_path(str(script), run_name="__main__")
                    self.assertEqual(exit_code.exception.code, 1)
                    self.assertEqual(self.smtp.call_count, emails)
                    persisted = json.loads(history.read_text())
                    self.assertNotIn("missing", persisted)
                    self.assertEqual(persisted["coat"]["history"][-1]["price"], observed)
                self.assertIn("failed: 1", summary.read_text())
                self.assertIn("source request failed", summary.read_text())


if __name__ == "__main__":
    unittest.main()
