from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException

from app.api.configurator_admin import (
    FullPcMarketCapture,
    ResearchMarketPriceRequest,
    _default_full_pc_search_terms,
    _estimate_full_pc_selling_price,
    _full_pc_specification_hash,
    _normalize_full_pc_spec,
    research_market_price,
)


def capture(index: int, **changes) -> dict:
    value = {
        "source": "eBay sold/completed", "evidence_type": "confirmed_sold",
        "title": f"Desktop Ryzen and RTX PC {index}",
        "url": f"https://www.ebay.co.uk/itm/12345678901{index}",
        "item_price": 500 + index * 10, "postage": 12.5, "currency": "GBP",
        "condition": "used", "availability": "sold", "specification_match": "exact",
        "confirmed_sold": True, "best_offer_accepted": False,
    }
    return {**value, **changes}


class FullPcResearchContractTests(IsolatedAsyncioTestCase):
    def test_hash_normalization_ignores_whitespace_case_and_key_order(self):
        left = ResearchMarketPriceRequest(cpu=" Ryzen 7 9800X3D ", gpu=" RTX 5080 ", ram="64GB DDR5", storage="2TB NVMe")
        right = ResearchMarketPriceRequest(gpu="rtx 5080", cpu="ryzen 7 9800x3d", ram="64gb ddr5", storage="2tb nvme")
        self.assertEqual(_full_pc_specification_hash(_normalize_full_pc_spec(left)),
                         _full_pc_specification_hash(_normalize_full_pc_spec(right)))

    def test_generated_search_terms_include_optional_build_parts_without_duplicates(self):
        spec = {"cpu": "Ryzen 7", "gpu": "RTX 5080", "ram": "64GB DDR5", "storage": "2TB NVMe", "motherboard": "B850", "case": "Mesh case"}
        self.assertEqual(_default_full_pc_search_terms(spec), [
            "Ryzen 7 RTX 5080 64GB DDR5 2TB NVMe B850 Mesh case",
            "Ryzen 7 RTX 5080 64GB DDR5 2TB NVMe",
        ])

    def test_estimate_requires_three_distinct_exact_known_postage_sales(self):
        rows = [capture(i) for i in range(3)]
        sources = [{"source": "eBay sold/completed", "items": rows}]
        estimate, basis = _estimate_full_pc_selling_price(sources)
        self.assertEqual(estimate, 522.5)
        self.assertIn("3 distinct exact-spec eBay used sold transactions", basis)

        rows[2]["best_offer_accepted"] = True
        self.assertIsNone(_estimate_full_pc_selling_price(sources)[0])
        rows[2]["best_offer_accepted"] = False
        rows[2]["postage"] = None
        self.assertIsNone(_estimate_full_pc_selling_price(sources)[0])

    def test_condition_and_specification_cohorts_are_not_mixed(self):
        sources = [{"source": "eBay sold/completed", "items": [
            capture(1), capture(2, condition="new"), capture(3),
            capture(4, specification_match="close"),
        ]}]
        self.assertIsNone(_estimate_full_pc_selling_price(sources)[0])

    def test_request_rejects_missing_core_build_parts(self):
        from pydantic import ValidationError

        with self.assertRaises(ValidationError):
            ResearchMarketPriceRequest(cpu="Ryzen 7", gpu="RTX 5080", ram="64GB")

    def test_marketplace_queries_keep_the_exact_model_without_broadening(self):
        from app.services.component_search import _get_component_search_terms

        self.assertEqual(_get_component_search_terms("AMD Ryzen 7 9800X3D"), ["AMD Ryzen 7 9800X3D"])
        self.assertEqual(_get_component_search_terms("GeForce RTX 5080 16GB"), ["GeForce RTX 5080 16GB"])
        self.assertEqual(_get_component_search_terms("64GB DDR5-6000"), ["64GB DDR5-6000"])

    def test_vinted_prices_accept_actor_numbers_and_gbp_glyphs_but_not_foreign_currency(self):
        from app.scrapers.vinted_scraper import _parse_vinted_item

        base = {"title": "AMD Ryzen 7 9800X3D", "url": "https://www.vinted.co.uk/items/1234567890"}
        for value in (109.99, "£109.99", "￡109.99", "109.99 GBP"):
            self.assertEqual(_parse_vinted_item({**base, "price": value}, "AMD Ryzen 7 9800X3D", 5, 2500)["price"], 109.99)
        self.assertIsNone(_parse_vinted_item({**base, "price": "$109.99"}, "AMD Ryzen 7 9800X3D", 5, 2500))

    async def test_vinted_missing_credentials_are_reported_without_changing_legacy_list_result(self):
        from app.scrapers.vinted_scraper import VintedScraperConfig, fetch_vinted_listings

        original = VintedScraperConfig.apify_api_token
        VintedScraperConfig.apify_api_token = ""
        try:
            self.assertEqual(await fetch_vinted_listings(search_terms=["RTX 5080"]), [])
            outcome = await fetch_vinted_listings(search_terms=["RTX 5080"], include_outcome=True)
        finally:
            VintedScraperConfig.apify_api_token = original
        self.assertEqual(outcome["status"], "source_failed")
        self.assertIn("not configured", outcome["reason"])

    async def test_persists_capture_and_withholds_estimate_without_three_sales(self):
        body = ResearchMarketPriceRequest(cpu="Ryzen 7 9800X3D", gpu="RTX 5080", ram="64GB DDR5", storage="2TB NVMe",
            captures=[FullPcMarketCapture(**capture(1))])
        db = SimpleNamespace(add=Mock(), commit=AsyncMock())
        result = await research_market_price(body, db)
        saved = db.add.call_args.args[0]
        self.assertEqual(saved.status, "research_only")
        self.assertEqual(saved.evidence_json["sources"][0]["items"][0]["price_basis"], "item_plus_postage")
        self.assertIsNone(result["estimated_selling_price"])
        from app.api.configurator_admin import ResearchMarketPriceResponse
        response = ResearchMarketPriceResponse.model_validate(result)
        self.assertIsNone(response.suggested_selling_price_estimate)
        self.assertFalse(saved.decision_json["approved"])

    async def test_sources_keep_sold_active_retailer_component_and_valuation_types_separate(self):
        body = ResearchMarketPriceRequest(cpu="Ryzen 7", gpu="RTX 5080", ram="64GB DDR5", storage="2TB NVMe")
        db = SimpleNamespace(add=Mock(), commit=AsyncMock())
        result = await research_market_price(body, db)
        sources = {row["source"]: row for row in result["sources"]}
        self.assertEqual(sources["eBay sold/completed"]["evidence_type"], "confirmed_sold")
        self.assertEqual(sources["eBay active"]["evidence_type"], "active_asking")
        self.assertEqual(sources["PC Atlas"]["evidence_type"], "third_party_estimate")
        self.assertEqual(sources["Component retailers"]["evidence_type"], "component_price")
        self.assertIn("amazon.co.uk", [item["host"].split(" · ")[-1] for item in sources["Component retailers"]["retailer_links"]])
        self.assertIn("computerorbit.com", [item["host"] for item in sources["AWD-IT, Newegg UK, Bargain Hardware, Scan, Overclockers, eBuyer, Amazon UK, Computer Orbit"]["retailer_links"]])
        self.assertEqual(sources["PC Atlas"]["source_url"], "https://pcatlas.co.uk/pc-value")
        self.assertEqual(sources["PC Atlas"]["status"], "not_accessed")
        self.assertTrue(sources["PC Atlas"]["reason"])

    async def test_generated_and_edited_terms_are_deduplicated_and_source_outcomes_preserved(self):
        body = ResearchMarketPriceRequest(cpu="Ryzen 7", gpu="RTX 5080", ram="64GB DDR5", storage="2TB NVMe",
            search_terms=["  Ryzen 7 RTX 5080  ", "Ryzen 7 RTX 5080"],
            source_outcomes=[{"source": "PC Atlas", "status": "access_challenge", "reason": "Verification page shown"}])
        db = SimpleNamespace(add=Mock(), commit=AsyncMock())
        result = await research_market_price(body, db)
        self.assertEqual(result["search_terms"], ["Ryzen 7 RTX 5080"])
        atlas = next(source for source in result["sources"] if source["source"] == "PC Atlas")
        self.assertEqual(atlas["status"], "access_challenge")
        self.assertEqual(atlas["reason"], "Verification page shown")

    def test_whitespace_only_required_specification_is_rejected(self):
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            ResearchMarketPriceRequest(cpu="  ", gpu="RTX 5080", ram="64GB DDR5", storage="2TB NVMe")

    async def test_best_offer_capture_cannot_be_confirmed_sale_price(self):
        body = ResearchMarketPriceRequest(cpu="Ryzen 7 9800X3D", gpu="RTX 5080", ram="64GB DDR5", storage="2TB NVMe",
            captures=[FullPcMarketCapture(**capture(1, best_offer_accepted=True))])
        db = SimpleNamespace(add=Mock(), commit=AsyncMock())
        with self.assertRaises(HTTPException):
            await research_market_price(body, db)
        db.add.assert_not_called()


if __name__ == "__main__":
    import unittest
    unittest.main()
