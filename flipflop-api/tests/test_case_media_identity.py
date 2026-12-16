from app.services.component_media_identity import group_media_inventory, media_key


def _row(listing_id, variant_id, asset=None, catalogue_id=993, approved=False):
    return {
        "category": "case", "title": f"Pop Air listing {listing_id}", "listing_id": listing_id,
        "variant_ids": [variant_id], "case_catalogue_id": catalogue_id, "asset": asset,
        "main_photo_approved": approved,
    }


def test_case_listings_with_a_catalogue_product_share_one_key():
    assert media_key("case", "A", 1, 993) == media_key("case", "B", 2, 993) == ("case", "case_catalogue_993")


def test_case_without_a_catalogue_product_stays_per_listing():
    assert media_key("case", "A", 7) == ("case", "case_product_7")


def test_inventory_shows_one_row_per_case_product_with_its_model():
    asset = {"id": 5, "status": "final", "is_active": True, "model_file_available": True, "glb_ref": "/x.glb"}
    rows = [_row(1, 11), _row(2, 12, asset=asset), _row(3, 13)]

    result = group_media_inventory(rows)

    assert len(result) == 1
    shared = result[0]
    assert shared["asset"] is asset
    assert shared["product_count"] == 3
    assert shared["variant_ids"] == [11, 12, 13]
    assert shared["member_listing_ids"] == [1, 2, 3]


def test_inventory_keeps_unlinked_cases_separate():
    result = group_media_inventory([_row(1, 11, catalogue_id=None), _row(2, 12, catalogue_id=None)])

    assert len(result) == 2
    assert all(row["product_count"] == 1 for row in result)


def test_inventory_row_shows_the_newest_model_that_storefront_serves():
    old = {"id": 5, "version": 1, "status": "final", "is_active": True, "model_file_available": True, "glb_ref": "/old.glb"}
    new = {"id": 9, "version": 2, "status": "final", "is_active": True, "model_file_available": True, "glb_ref": "/new.glb"}
    # The older model's listing comes first, as catalogue variant order would give it.
    rows = [_row(1, 11, asset=old), _row(2, 12, asset=new)]

    shared = group_media_inventory(rows)[0]

    assert shared["asset"] is new
    assert shared["listing_id"] == 2


def test_shared_row_keeps_every_listings_photos_when_the_model_owner_has_none():
    asset = {"id": 5, "version": 1, "status": "final", "is_active": True, "model_file_available": True, "glb_ref": "/x.glb"}
    owner = {**_row(1, 11, asset=asset), "main_photo_url": None, "listing_image_urls": [], "main_photo_approved": False}
    sibling = {**_row(2, 12, approved=True), "main_photo_url": "https://x/b.jpg",
               "listing_image_urls": ["https://x/b.jpg", "https://x/c.jpg"]}

    shared = group_media_inventory([owner, sibling])[0]

    assert shared["asset"] is asset
    assert shared["main_photo_url"] == "https://x/b.jpg"
    assert shared["main_photo_approved"] is True
    assert shared["listing_image_urls"] == ["https://x/b.jpg", "https://x/c.jpg"]
