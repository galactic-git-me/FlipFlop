from app.services.case_product_linking import CatalogueRef, ListingRef, group_listings_by_product, plan_links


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
