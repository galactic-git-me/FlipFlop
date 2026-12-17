from app.services.amazon_bestsellers import (
    _best_scored_match,
    clean_sales_velocity,
    extract_asin,
    match_row_by_bestseller,
    name_similarity,
    bestseller_item_matches_category,
    bestseller_cpk_reconciliation_rank_limit,
    _bestseller_cpk_category_aliases,
    _bestseller_motherboard_model_key,
    _valid_exact_asin_cpk,
)
from app.gem_radar.product_identity_registry import identifier_claims


class _Row:
    def __init__(self, name: str, source_url: str):
        self.name = name
        self.source_url = source_url


def test_clean_sales_velocity_rejects_card_blob():
    assert clean_sales_velocity("400+ bought in past month") == "400+ bought in past month"
    assert clean_sales_velocity("Best Sellerin Computer CasesCORSAIR FRAME 4500X") is None
    assert clean_sales_velocity(None) is None


def test_extract_asin_from_dp_url():
    assert extract_asin("https://www.amazon.co.uk/dp/B0DF7RVRW2") == "B0DF7RVRW2"
    assert extract_asin("https://www.amazon.co.uk/foo/dp/B0AAAA1111/ref=sr_1") == "B0AAAA1111"
    assert extract_asin(None) is None


def test_cross_retail_identity_retry_excludes_marketplace_scoped_asin():
    claims = identifier_claims(
        title="GIGABYTE B850 EAGLE WIFI7 ICE motherboard",
        category="motherboard",
        source_url="https://www.amazon.co.uk/dp/B0F4HH1J7D",
        include_marketplace_identifiers=False,
    )
    assert all(claim["kind"] != "asin" for claim in claims)


def test_cpk_reconciliation_covers_top_20_and_top_100_cases():
    assert bestseller_cpk_reconciliation_rank_limit("motherboard") == 20
    assert bestseller_cpk_reconciliation_rank_limit("case") == 100
    assert set(_bestseller_cpk_category_aliases("storage")) == {"storage", "ssd"}
    assert set(_bestseller_cpk_category_aliases("cooler")) == {"cooler", "cooling"}
    board = "GIGABYTE B850 EAGLE WIFI7 ICE motherboard"
    board_key = _bestseller_motherboard_model_key(board)
    assert board_key == "b850eaglewifi7ice"
    assert board_key in "gigabyte-b850-eagle-wifi7-ice".replace("-", "")
    assert board_key not in "gigabyte-b850-eagle-wifi7".replace("-", "")


def test_exact_asin_accepts_incomplete_cpk_facts_but_rejects_conflicts():
    title = "KingSpec 1TB Internal SSD"
    data = {"category": "ssd", "brand": "KingSpec", "model": None,
            "specs": {"capacity_gb": 1000}}
    assert _valid_exact_asin_cpk(data, title, "storage")
    assert not _valid_exact_asin_cpk({**data, "category": "motherboard"}, title, "storage")
    assert not _valid_exact_asin_cpk({**data, "identity_status": "conflict"}, title, "storage")


def test_name_similarity_ignores_case_words():
    assert name_similarity("HYTE Y60 PC Case", "HYTE Y60 Case") > 0.8


def test_match_prefers_asin_over_title():
    rows = [
        _Row("Unrelated tower", "https://www.amazon.co.uk/dp/B0AAAA1111"),
        _Row("HYTE Y60", "https://www.amazon.co.uk/foo/dp/B0BBBB2222?psc=1"),
    ]
    matched = match_row_by_bestseller(
        {"asin": "B0BBBB2222", "title": "Completely different title"},
        rows,
    )
    assert matched is rows[1]


def test_match_falls_back_to_fuzzy_title():
    rows = [_Row("Lian Li Lancool 217 Black ATX", "https://example.com/no-asin")]
    matched = match_row_by_bestseller(
        {"asin": "B0ZZZZZZZZ", "title": "Lian Li Lancool 217 PC Case Black"},
        rows,
    )
    assert matched is rows[0]


def test_component_match_treats_storage_as_ssd():
    rows = [{
        "category": "ssd",
        "cpk": "cpk-1",
        "title": "Samsung 990 Pro 2TB NVMe SSD",
        "url": "https://www.ebay.co.uk/itm/123",
    }]
    matched = _best_scored_match(
        {"title": "Samsung 990 Pro 2TB NVMe SSD", "asin": "B0AAAA1111"},
        rows,
        "storage",
    )
    assert matched is rows[0]


def test_component_match_rejects_ambiguous_title_variants():
    rows = [
        {
            "category": "gpu",
            "cpk": "cpk-1",
            "title": "NVIDIA GeForce RTX 4070 12GB Gaming OC",
            "url": "https://www.ebay.co.uk/itm/123",
        },
        {
            "category": "gpu",
            "cpk": "cpk-2",
            "title": "NVIDIA GeForce RTX 4070 12GB Gaming XT",
            "url": "https://www.ebay.co.uk/itm/456",
        },
    ]
    assert _best_scored_match(
        {"title": "NVIDIA GeForce RTX 4070 12GB Gaming", "asin": "B0AAAA1111"},
        rows,
        "gpu",
    ) is None


def test_duplicate_vendor_rows_same_cpk_do_not_make_match_ambiguous():
    rows = [
        {"category": "cpu", "cpk": "same", "title": "AMD Ryzen 7 7700 CPU"},
        {"category": "cpu", "cpk": "same", "title": "AMD Ryzen 7 7700 CPU"},
    ]
    assert _best_scored_match({"title": "AMD Ryzen 7 7700 CPU"}, rows, "cpu")["cpk"] == "same"


def test_conflicted_exact_asin_does_not_fall_through_to_title_match():
    rows = [
        {"category": "motherboard", "cpk": "wrong", "title": "B850 EAGLE WIFI7 ICE",
         "url": "https://amazon.co.uk/dp/B0F4HH1J7D", "identity_valid": False},
        {"category": "motherboard", "cpk": "fuzzy", "title": "GIGABYTE B850 EAGLE WIFI7 ICE",
         "url": "https://example.com/board"},
    ]
    assert _best_scored_match(
        {"asin": "B0F4HH1J7D", "title": "GIGABYTE B850 EAGLE WIFI7 ICE motherboard"},
        rows, "motherboard",
    ) is None


def test_bestseller_category_rejects_redirected_browse_lists():
    assert bestseller_item_matches_category("AMD Ryzen 7 7700 Desktop Processor", "cpu")
    assert not bestseller_item_matches_category("Gaming PC Ryzen 5 RTX 5060 32GB RAM", "cpu")
    assert not bestseller_item_matches_category("AM5 Contact Sealing Frame Ryzen 7000 CPU", "cpu")
    assert not bestseller_item_matches_category("15W Power Supply Charger Compatible with Echo Dot", "psu")
    assert not bestseller_item_matches_category("RTX 5060 Graphics Card", "motherboard")
    assert not bestseller_item_matches_category("Raspberry Pi 3 Model B Motherboard", "motherboard")
    assert not bestseller_item_matches_category("LTO 8 Data Cartridge", "storage")
    assert bestseller_item_matches_category("Corsair Vengeance DDR5 Desktop Memory DIMM 32GB", "ram")
    assert bestseller_item_matches_category("Kingston DDR4 288-pin UDIMM 16GB Desktop RAM", "ram")
    assert not bestseller_item_matches_category("Crucial DDR5 32GB SO-DIMM Laptop Memory", "ram")
    assert not bestseller_item_matches_category("128GB DDR4 Registered Server RDIMM", "ram")
    assert not bestseller_item_matches_category("32GB DDR3 Desktop DIMM Memory", "ram")
