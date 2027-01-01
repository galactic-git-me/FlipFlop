from types import SimpleNamespace

import pytest

from app.services.google_merchant_api import GoogleMerchantError, product_input_for_build


@pytest.fixture
def merchant_settings():
    return SimpleNamespace(
        google_merchant_store_url="https://www.theflipflop.shop",
        google_merchant_content_language="en",
        google_merchant_feed_label="GB",
    )


@pytest.fixture
def build():
    return SimpleNamespace(
        id=2,
        status="listed",
        ebay_price=1400.00,
        generated_title="PROMETHEUS | Gaming PC",
        generated_description="<p>Built and tested.</p>",
        photos=[{"url": "https://cdn.theflipflop.shop/build-2.jpg", "kind": "photo"}],
        hero_photo_url="https://cdn.theflipflop.shop/hero-2.jpg",
        ebay_condition="USED_EXCELLENT",
    )


def test_product_input_uses_saved_price_public_page_and_selected_images(build, merchant_settings):
    payload, fingerprint = product_input_for_build(
        build,
        42,
        merchant_settings,
        ["https://cdn.theflipflop.shop/hero-2.jpg", "https://cdn.theflipflop.shop/build-2.jpg"],
    )

    attrs = payload["productAttributes"]
    assert payload["offerId"] == "FF-BUILD-2"
    assert attrs["price"] == {"amountMicros": "1400000000", "currencyCode": "GBP"}
    assert attrs["link"] == "https://www.theflipflop.shop/ready-to-ship/42"
    assert attrs["condition"] == "USED"
    assert attrs["description"] == "Built and tested."
    assert attrs["imageLink"] == "https://cdn.theflipflop.shop/hero-2.jpg"
    assert attrs["additionalImageLinks"] == ["https://cdn.theflipflop.shop/build-2.jpg"]
    assert len(fingerprint) == 64


@pytest.mark.parametrize("availability", ["IN_STOCK", "OUT_OF_STOCK"])
def test_availability_is_part_of_synced_product_input(build, merchant_settings, availability):
    payload, _ = product_input_for_build(build, 42, merchant_settings, availability=availability)
    assert payload["productAttributes"]["availability"] == availability


def test_product_input_rejects_missing_price(build, merchant_settings):
    build.ebay_price = None
    with pytest.raises(GoogleMerchantError, match="saved listing price"):
        product_input_for_build(build, 42, merchant_settings)


def test_product_input_rejects_non_public_image(build, merchant_settings):
    with pytest.raises(GoogleMerchantError, match="publicly reachable HTTPS"):
        product_input_for_build(build, 42, merchant_settings, ["http://localhost/image.jpg"])


def test_product_input_uses_original_photos_when_channel_derivatives_are_selected(build, merchant_settings):
    payload, _ = product_input_for_build(
        build,
        42,
        merchant_settings,
        [
            "https://www.theflipflop.shop/api/uploads/channel-images/missing/marketplace-v1.jpg",
            "https://www.theflipflop.shop/api/uploads/channel-images/missing/marketplace-v1.jpg",
        ],
    )

    attrs = payload["productAttributes"]
    assert attrs["imageLink"] == "https://cdn.theflipflop.shop/hero-2.jpg"
    assert attrs["additionalImageLinks"] == ["https://cdn.theflipflop.shop/build-2.jpg"]


def test_product_input_caps_original_photo_fallback_at_merchant_limit(build, merchant_settings):
    build.photos = [
        {"kind": "photo", "url": f"https://cdn.theflipflop.shop/photo-{index}.jpg"}
        for index in range(12)
    ]

    payload, _ = product_input_for_build(
        build,
        42,
        merchant_settings,
        ["https://www.theflipflop.shop/api/uploads/channel-images/missing/marketplace-v1.jpg"],
    )

    attrs = payload["productAttributes"]
    images = [attrs["imageLink"], *attrs.get("additionalImageLinks", [])]
    assert len(images) == 10
    assert images[0] == "https://cdn.theflipflop.shop/hero-2.jpg"


@pytest.mark.parametrize("description", [
    "<p>Condition: New (other) — opened packaging / tested only</p>"
    "<p>Newly assembled and fully tested custom gaming PC.</p>",
    "Condition: New (other) — opened packaging / tested only. "
    "Newly assembled and fully tested custom gaming PC.",
])
def test_product_input_rewrites_stale_condition_label_and_keeps_details(
    build, merchant_settings, description
):
    build.generated_description = description

    payload, _ = product_input_for_build(build, 42, merchant_settings)

    assert payload["productAttributes"]["condition"] == "USED"
    assert payload["productAttributes"]["description"].startswith(
        "Condition: Used — opened packaging / tested only"
    )
    assert "Newly assembled and fully tested" in payload["productAttributes"]["description"]


def test_product_input_rejects_sold_build(build, merchant_settings):
    build.status = "sold"
    with pytest.raises(GoogleMerchantError, match="Sold builds"):
        product_input_for_build(build, 42, merchant_settings)
