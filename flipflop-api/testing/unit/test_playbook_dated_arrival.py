"""A supplier's dated arrival must preserve weekend timing in pace gates."""
import json
import unittest
from decimal import Decimal
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from app.services.playbook_product_capture import (
    max_working_days_for_calendar_duration, parse_product_capture,
)
from app.services.playbook_service import component_delivery_eligibility

URL = "https://www.overclockers.co.uk/exact-processor/PRO-INT-07479.html"


class FixedClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 27, 2, 0, tzinfo=timezone.utc)


def offer_html(stock="InStock", premium=True):
    product = {
        "@type": "Product", "name": "Exact processor", "url": URL,
        "offers": {"url": URL, "price": "199.99", "priceCurrency": "GBP",
                   "availability": "https://schema.org/" + stock},
    }
    notice = ("applies to Premium Delivery within United Kingdom"
              if premium else "collection only")
    return ('<script type="application/ld+json">' + json.dumps(product)
            + '</script><p>Order within 12 hours to get it on '
              'Tuesday, 1st of December</p><p>' + notice + '</p>')


class DatedArrivalTests(unittest.TestCase):
    def test_alibaba_requires_filtered_product_page_and_captures_high_range_plus_shipping(self):
        from app.services.playbook_product_capture import supported_product_url
        url = "https://www.alibaba.com/product-detail/Exact-GPU_1600000000000.html?verified=true&minOrder=1"
        html = '''<h1>Exact GPU</h1>
            <div class="sku" data-selected="true" data-sku-id="SKU-16G">16GB, black</div>
            <div class="price-range">GBP 100.00 - GBP 125.00</div>
            <div class="shipping">Shipping GBP 18.50; estimated delivery 35-45 business days</div>'''
        self.assertFalse(supported_product_url("https://www.alibaba.com/product-detail/Exact-GPU_1600000000000.html"))
        self.assertTrue(supported_product_url(url))
        result = parse_product_capture(html, url)
        self.assertEqual(result["status"], "captured")
        self.assertEqual(result["sku"], "SKU-16G")
        self.assertEqual(result["item_gbp"], "125.00")
        self.assertEqual(result["delivery_gbp"], "18.50")
        self.assertEqual(result["delivery_working_days"], 45)
        self.assertTrue(result["postage_verified"])
        self.assertEqual(result["stock_status"], "unknown")
        available = parse_product_capture(html.replace('data-sku-id="SKU-16G"', 'data-sku-id="SKU-16G" data-stock="8"'), url)
        unavailable = parse_product_capture(html.replace('data-sku-id="SKU-16G"', 'data-sku-id="SKU-16G" data-stock="0"'), url)
        self.assertEqual(available["stock_status"], "available")
        self.assertEqual(unavailable["stock_status"], "unavailable")
        from app.services.commerce_pricing import estimate_delivery_working_days, FulfilmentMode, SupplierOffer, Condition, supplier_allowed
        self.assertEqual(estimate_delivery_working_days("Alibaba", None), (None, "supplier_delivery_estimate_required"))
        offer = SupplierOffer("alibaba", "retail", Condition.NEW, Decimal("125"), Decimal("18.50"),
            Decimal("0"), Decimal("0"), datetime.now(timezone.utc).isoformat(), True, True, 45, Decimal("1"))
        self.assertTrue(supplier_allowed(FulfilmentMode.FLEXIBLE, offer))
        self.assertFalse(supplier_allowed(FulfilmentMode.STANDARD, offer))

    def test_alibaba_rejects_missing_variant_shipping_or_delivery_estimate(self):
        url = "https://www.alibaba.com/product-detail/Exact-GPU_1600000000000.html?verified=true&minOrder=1"
        html = '<h1>Exact GPU</h1><div class="price-range">£100 - £125</div>'
        self.assertEqual(parse_product_capture(html, url)["status"], "unresolved")

    @patch("app.services.playbook_product_capture.datetime", FixedClock)
    def test_amazon_selected_offer_uses_actual_weekdays(self):
        url = "https://www.amazon.co.uk/dp/B0DSR14511"
        html = '''<input name="ASIN" value="B0DSR14511">
            <div id="productTitle">Crucial 64GB DDR5 RAM Kit</div>
            <div id="corePrice_feature_div"><span class="a-offscreen">£739.99</span></div>
            <div id="availability">In Stock</div>
            <div id="sellerProfileTriggerId">Amazon</div>
            <div id="deliveryBlockContainer">
              <div data-csa-c-delivery-type="delivery" data-csa-c-mir-variant="DEFAULT"
                data-csa-c-delivery-price="FREE" data-csa-c-delivery-time="Tuesday, 1 December">
                FREE delivery Tuesday, 1 December
              </div>
            </div>'''
        result = parse_product_capture(html, url)
        self.assertEqual(result["status"], "captured")
        self.assertEqual(result["delivery_calendar_days"], 4)
        self.assertEqual(result["delivery_working_days"], 2)

    def test_undated_calendar_duration_stays_conservative(self):
        self.assertEqual(max_working_days_for_calendar_duration(4), 4)
        self.assertEqual(max_working_days_for_calendar_duration(7), 5)

    @patch("app.services.playbook_product_capture.datetime", FixedClock)
    def test_dated_arrival_counts_actual_weekdays_and_allows_standard(self):
        result = parse_product_capture(offer_html(), URL)
        self.assertEqual(result["delivery_calendar_days"], 4)
        self.assertEqual(result["delivery_working_days"], 2)
        source = {**result, "fresh": True, "active_listing": True}
        policy = SimpleNamespace(modes={
            "standard": SimpleNamespace(maximum_delivery_working_days=5,
                workshop_working_days=1, courier_working_days=2),
            "fast_track": SimpleNamespace(maximum_delivery_working_days=3,
                workshop_working_days=1, courier_working_days=2),
        })
        eligibility = component_delivery_eligibility({"source_observation": source}, policy)
        self.assertTrue(eligibility["standard"])
        # A 2 working-day arrival fits the Fast Track supplier window (4-day
        # total less 1 build day and 1 courier day).
        self.assertTrue(eligibility["fast_track"])

    @patch("app.services.playbook_product_capture.datetime", FixedClock)
    def test_unavailable_offer_has_no_dated_arrival_promise(self):
        result = parse_product_capture(offer_html("OutOfStock"), URL)
        self.assertNotEqual(result.get("delivery_estimate_source"),
                            "retailer_page_displayed_estimate")

    @patch("app.services.playbook_product_capture.datetime", FixedClock)
    def test_other_service_does_not_gain_premium_arrival(self):
        result = parse_product_capture(offer_html(premium=False), URL)
        self.assertNotEqual(result.get("delivery_estimate_source"),
                            "retailer_page_displayed_estimate")


if __name__ == "__main__":
    unittest.main()
