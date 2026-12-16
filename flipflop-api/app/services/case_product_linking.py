"""Link supplier case listings to their ``case_catalogue`` product.

``case_catalogue`` is the product record for a PC case; every supplier listing of
the same product should point at one row through ``listings.case_catalogue_id`` so
best-seller data, photos and 3D models are shared rather than repeated per listing.

Matching is exact on :func:`case_product_key` (manufacturer + model + colour). A
listing is linked only when the evidence points at exactly one catalogue row;
anything else is returned for review rather than guessed.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

from app.services.case_product_key import case_product_identity, case_product_key

# An identity with fewer meaningful words than this ("black case") is too
# generic to prove two listings are the same product.
MIN_IDENTITY_WORDS = 3


@dataclass(frozen=True)
class ListingRef:
    listing_id: int
    title: str
    brand: str | None
    model: str | None
    case_catalogue_id: int | None


@dataclass(frozen=True)
class CatalogueRef:
    catalogue_id: int
    name: str
    brand: str | None


@dataclass
class LinkPlan:
    """Outcome of matching: ``links`` maps listing id -> catalogue id to write."""

    links: dict[int, int] = field(default_factory=dict)
    via_sibling: int = 0
    via_catalogue_name: int = 0
    already_linked: int = 0
    ambiguous: dict[int, list[int]] = field(default_factory=dict)
    generic: list[int] = field(default_factory=list)
    unmatched: list[int] = field(default_factory=list)


def _is_specific(title: str, brand: str | None, model: str | None) -> bool:
    return len(case_product_identity(title, brand, model).split("-")) >= MIN_IDENTITY_WORDS


def _catalogue_keys(row: CatalogueRef) -> set[str]:
    """Keys a catalogue row can be known by: its brand+name, or a full vendor title."""
    keys = {case_product_key(row.name, None, None)}
    if row.brand:
        keys.add(case_product_key(f"{row.brand} {row.name}", row.brand, row.name))
    return keys


def plan_links(listings: Iterable[ListingRef], catalogue: Sequence[CatalogueRef]) -> LinkPlan:
    plan = LinkPlan()
    listings = list(listings)

    # 1. Keys already proven by listings that are linked today.
    key_to_ids: dict[str, set[int]] = defaultdict(set)
    for item in listings:
        if item.case_catalogue_id is not None and _is_specific(item.title, item.brand, item.model):
            key_to_ids[case_product_key(item.title, item.brand, item.model)].add(item.case_catalogue_id)

    # 2. Keys implied by catalogue names, kept apart so sibling evidence wins.
    name_to_ids: dict[str, set[int]] = defaultdict(set)
    for row in catalogue:
        for key in _catalogue_keys(row):
            name_to_ids[key].add(row.catalogue_id)

    for item in listings:
        if item.case_catalogue_id is not None:
            plan.already_linked += 1
            continue
        if not _is_specific(item.title, item.brand, item.model):
            plan.generic.append(item.listing_id)
            continue
        key = case_product_key(item.title, item.brand, item.model)
        sibling = key_to_ids.get(key, set())
        named = name_to_ids.get(key, set())
        candidates, source = (sibling, "sibling") if sibling else (named, "name")
        if len(candidates) == 1:
            plan.links[item.listing_id] = next(iter(candidates))
            if source == "sibling":
                plan.via_sibling += 1
            else:
                plan.via_catalogue_name += 1
        elif candidates:
            plan.ambiguous[item.listing_id] = sorted(candidates)
        else:
            plan.unmatched.append(item.listing_id)
    return plan


def group_listings_by_product(listings: Iterable[ListingRef], links: Mapping[int, int]) -> dict[int, list[int]]:
    """Catalogue id -> listing ids, after applying ``links`` to the current state."""
    groups: dict[int, list[int]] = defaultdict(list)
    for item in listings:
        catalogue_id = links.get(item.listing_id, item.case_catalogue_id)
        if catalogue_id is not None:
            groups[catalogue_id].append(item.listing_id)
    return dict(groups)
