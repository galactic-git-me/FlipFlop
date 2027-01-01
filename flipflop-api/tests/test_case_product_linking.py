from app.services.case_product_linking import (
    CatalogueRef,
    ListingRef,
    brand_from_title,
    clean_case_title,
    group_listings_by_product,
    plan_links,
    resolve_by_title,
)


def _listing(listing_id, title, catalogue_id=None, brand=None, model=None):
    return ListingRef(listing_id, title, brand, model, catalogue_id)


def test_unlinked_listing_follows_a_linked_sibling_of_the_same_product():
    listings = [
        _listing(1, "NZXT H5 Flow Black ATX Mid Tower PC Case", catalogue_id=10),
        _listing(2, "NZXT H5 Flow Black ATX Mid Tower PC Case"),
    ]

    plan = plan_links(listings, [])

    assert plan.links == {2: 10}
    assert plan.via_sibling == 1
    assert plan.already_linked == 1


def test_unlinked_listing_matches_a_catalogue_row_by_brand_and_name():
    plan = plan_links(
        [_listing(5, "Lian Li O11 Vision Compact ATX Case")],
        [CatalogueRef(7, "O11 Vision Compact", "Lian Li")],
    )

    assert plan.links == {5: 7}
    assert plan.via_catalogue_name == 1


def test_multiple_catalogue_rows_for_one_key_are_left_for_review():
    plan = plan_links(
        [_listing(5, "Lian Li O11 Vision Compact Black ATX Case")],
        [CatalogueRef(7, "O11 Vision Compact Black", "Lian Li"), CatalogueRef(8, "Lian Li O11 Vision Compact Black", "Lian Li")],
    )

    assert plan.links == {}
    assert plan.ambiguous == {5: [7, 8]}


def test_a_listing_with_a_colour_does_not_match_a_colourless_catalogue_row():
    plan = plan_links(
        [_listing(5, "Lian Li O11 Vision Compact Black ATX Case")],
        [CatalogueRef(7, "O11 Vision Compact", "Lian Li")],
    )

    assert plan.links == {}
    assert plan.unmatched == [5]


def test_colour_variants_are_different_products():
    plan = plan_links(
        [_listing(2, "NZXT H5 Flow White ATX Mid Tower PC Case")],
        [CatalogueRef(10, "NZXT H5 Flow Black ATX Mid Tower PC Case", "NZXT")],
    )

    assert plan.links == {}
    assert plan.unmatched == [2]


def test_generic_titles_are_never_linked():
    plan = plan_links([_listing(3, "Black Case")], [CatalogueRef(1, "Black Case", None)])

    assert plan.links == {}
    assert plan.generic == [3]


def test_groups_show_listings_sharing_one_product():
    listings = [_listing(1, "A B C case", catalogue_id=10), _listing(2, "A B C case")]

    assert group_listings_by_product(listings, {2: 10}) == {10: [1, 2]}


POP_AIR = {
    660: "Fractal Design Pop Air Black – Solid – Honeycomb Mesh Front – Solid side panel - Three 120 mm fans included",
    923: "Fractal Design Pop Air RGB Black - Tempered Glass Clear Tint - Honeycomb Mesh Front – TG side panel - Three 120 mm RGB fans",
    993: "Fractal Design Pop Air Black - Tempered Glass Clear Tint - Honeycomb Mesh Front – TG side panel - Three 120 mm fans",
}


def test_one_rgb_word_separates_otherwise_identical_catalogue_rows():
    winner, _ = resolve_by_title("Fractal Design Pop Air Black - Tempered Glass Clear Tint - Honeycomb Mesh Front - TG side panel", POP_AIR)

    assert winner == 993


def test_rgb_listing_picks_the_rgb_row():
    winner, _ = resolve_by_title("Fractal Design Pop Air RGB Black Tempered Glass TG side panel Honeycomb Mesh", POP_AIR)

    assert winner == 923


def test_a_title_that_names_no_variant_is_not_guessed():
    winner, _ = resolve_by_title("Fractal Design Pop Air", POP_AIR)

    assert winner is None


def test_brand_is_read_from_the_title_and_junk_prefixes_are_removed():
    assert clean_case_title("Quick viewFractal Design Define 7 XL") == "Fractal Design Define 7 XL"
    assert brand_from_title("Quick viewFractal Design Define 7 XL") == "Fractal Design"
    assert brand_from_title("LIAN LI LANCOOL 207 BLACK") == "Lian Li"
    assert brand_from_title("NZXT H5 FLOW 2024 BLACK") == "NZXT"
    assert brand_from_title("CORSAIR 3500X White") == "Corsair"


def test_single_name_match_with_conflicting_rgb_or_panel_is_left_unresolved():
    from app.services.case_product_linking import CatalogueRef, ListingRef, plan_links

    catalogue = [CatalogueRef(9, "Fractal Design Pop Air Black - Solid side panel", "Fractal Design")]
    clash = ListingRef(1, "Fractal Design Pop Air RGB Black - Tempered Glass Clear Tint", "Fractal Design", None, None)
    exact = ListingRef(2, "Fractal Design Pop Air Black - Solid side panel", "Fractal Design", None, None)

    plan = plan_links([clash, exact], catalogue)

    assert plan.links == {2: 9}
    assert plan.unmatched == [1]


def test_sibling_link_is_not_inherited_across_rgb_or_panel_editions():
    from app.services.case_product_linking import ListingRef, plan_links

    linked = ListingRef(1, "Fractal Design Pop Air Black - Solid side panel", "Fractal Design", None, 9)
    clash = ListingRef(2, "Fractal Design Pop Air RGB Black - Tempered Glass Clear Tint", "Fractal Design", None, None)
    same = ListingRef(3, "Fractal Design Pop Air Black - Solid side panel", "Fractal Design", None, None)

    plan = plan_links([linked, clash, same], [])

    assert plan.links == {3: 9}
    assert plan.unmatched == [2]
