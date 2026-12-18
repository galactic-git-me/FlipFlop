from app.services.case_product_view import (
    STATE_LIVE,
    STATE_NEEDS_MODEL,
    STATE_NEEDS_PHOTOS,
    STATE_REVIEW,
    model_state,
    sort_key,
)


def _product(name, rank=None, price=None):
    best = {"rank": rank} if rank is not None else None
    return {"name": name, "best_seller": best, "cheapest_price_gbp": price}


def test_a_final_model_makes_the_product_live_even_with_a_draft():
    assert model_state(has_final_model=True, has_draft_model=True, photos_approved=False) == STATE_LIVE


def test_a_draft_model_waits_for_review():
    assert model_state(has_final_model=False, has_draft_model=True, photos_approved=True) == STATE_REVIEW


def test_approved_photos_without_a_model_need_generating():
    assert model_state(has_final_model=False, has_draft_model=False, photos_approved=True) == STATE_NEEDS_MODEL


def test_no_photos_means_photos_come_first():
    assert model_state(has_final_model=False, has_draft_model=False, photos_approved=False) == STATE_NEEDS_PHOTOS


def test_best_sellers_come_first_by_rank_then_other_cases_cheapest_first():
    products = [
        _product("Cheap other", price=40),
        _product("Rank 5", rank=5, price=90),
        _product("Rank 2", rank=2, price=120),
        _product("Dearer other", price=80),
        _product("Unpriced other"),
    ]

    names = [p["name"] for p in sorted(products, key=sort_key)]

    assert names == ["Rank 2", "Rank 5", "Cheap other", "Dearer other", "Unpriced other"]
