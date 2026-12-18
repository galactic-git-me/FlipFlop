"""Link supplier case listings to their ``case_catalogue`` product.

``case_catalogue`` is the product record for a PC case; every supplier listing of
the same product should point at one row through ``listings.case_catalogue_id`` so
best-seller data, photos and 3D models are shared rather than repeated per listing.

Matching is exact on :func:`case_product_key` (manufacturer + model + colour). A
listing is linked only when the evidence points at exactly one catalogue row;
anything else is returned for review rather than guessed.
"""
from __future__ import annotations

import re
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


_PANEL_WORDS = {"solid": "solid", "tempered": "glass", "glass": "glass", "tg": "glass", "mesh": "mesh"}


def _variant_traits(text: str) -> tuple[bool, frozenset[str]]:
    """(has RGB lighting, side-panel kinds named) for a title or catalogue name."""
    words = set(re.findall(r"[a-z0-9]+", text.lower()))
    return bool(words & {"rgb", "argb"}), frozenset(_PANEL_WORDS[w] for w in words if w in _PANEL_WORDS)


def variants_conflict(title: str, catalogue_name: str) -> bool:
    """True when two names clearly describe different editions (RGB or panel)."""
    rgb_a, panel_a = _variant_traits(title)
    rgb_b, panel_b = _variant_traits(catalogue_name)
    return rgb_a != rgb_b or bool(panel_a and panel_b and panel_a.isdisjoint(panel_b))


def plan_links(listings: Iterable[ListingRef], catalogue: Sequence[CatalogueRef]) -> LinkPlan:
    plan = LinkPlan()
    listings = list(listings)

    # 1. Keys already proven by listings that are linked today.
    key_to_ids: dict[str, set[int]] = defaultdict(set)
    sibling_titles: dict[tuple[str, int], list[str]] = defaultdict(list)
    for item in listings:
        if item.case_catalogue_id is not None and _is_specific(item.title, item.brand, item.model):
            sibling_key = case_product_key(item.title, item.brand, item.model)
            key_to_ids[sibling_key].add(item.case_catalogue_id)
            sibling_titles[(sibling_key, item.case_catalogue_id)].append(item.title)

    # 2. Keys implied by catalogue names, kept apart so sibling evidence wins.
    name_to_ids: dict[str, set[int]] = defaultdict(set)
    catalogue_names = {row.catalogue_id: row.name for row in catalogue}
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
        # Same normalized key is not enough: RGB and side-panel editions are
        # different products, so a clash is left unresolved for review.
        if source == "name":
            candidates = {cid for cid in candidates if not variants_conflict(item.title, catalogue_names.get(cid, ""))}
        else:
            candidates = {cid for cid in candidates
                          if any(not variants_conflict(item.title, t) for t in sibling_titles[(key, cid)])}
        if not candidates and (sibling or named):
            plan.unmatched.append(item.listing_id)
            continue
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


_FILLER = {
    "pc", "case", "cases", "mid", "tower", "midtower", "atx", "gaming", "computer", "the", "and", "with", "for",
    "a", "of", "in", "to", "up", "full", "micro", "mini", "chassis", "e", "type", "c", "usb",
}
_VARIANT_WORDS = frozenset({
    "rgb", "argb", "solid", "tempered", "glass", "tg", "mesh", "black", "white", "silver", "grey", "gray", "pink", "red", "blue",
})
# A winner must clearly beat the runner-up so a near-tie goes to a human.
MIN_TITLE_SCORE = 0.6
MIN_TITLE_MARGIN = 0.1


def _tokens(text: str) -> frozenset[str]:
    return frozenset(
        token for token in re.findall(r"[a-z0-9]+", text.lower().replace("-", "")) if token not in _FILLER
    )


def resolve_by_title(listing_title: str, candidates: Mapping[int, str]) -> tuple[int | None, dict[int, float]]:
    """Pick the catalogue row whose name best matches the listing title.

    Variant details (panel, fans, RGB, colour) decide between rows that share a
    product key. Returns ``(winner_id_or_None, scores)``; no winner on a near-tie.
    """
    listing_tokens = _tokens(listing_title)
    # Variant words (lighting, panel, colour) separate rows that otherwise share
    # a name. A single row whose variant words match exactly is the answer even
    # when the rest of a long vendor title dilutes the similarity score.
    listing_variant = listing_tokens & _VARIANT_WORDS
    exact = [cid for cid, name in candidates.items() if _tokens(name) & _VARIANT_WORDS == listing_variant]
    if len(exact) == 1 and listing_variant:
        return exact[0], {cid: 1.0 if cid == exact[0] else 0.0 for cid in candidates}
    scores: dict[int, float] = {}
    for catalogue_id, name in candidates.items():
        name_tokens = _tokens(name)
        union = listing_tokens | name_tokens
        scores[catalogue_id] = round(len(listing_tokens & name_tokens) / len(union), 3) if union else 0.0
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    if not ranked or ranked[0][1] < MIN_TITLE_SCORE:
        return None, scores
    if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < MIN_TITLE_MARGIN:
        return None, scores
    return ranked[0][0], scores


_TWO_WORD_BRANDS = ("fractal design", "lian li", "cooler master", "be quiet", "silverstone", "in win", "thermaltake")
_LISTING_JUNK_PREFIX = re.compile(r"^(?:quick\s*view)\s*", re.I)


def clean_case_title(title: str) -> str:
    return _LISTING_JUNK_PREFIX.sub("", title or "").strip()


def brand_from_title(title: str) -> str:
    title = clean_case_title(title)
    lowered = title.lower()
    for brand in _TWO_WORD_BRANDS:
        if lowered.startswith(brand):
            return " ".join(word.capitalize() for word in brand.split())
    words = title.split()
    if not words:
        return "Unknown"
    # Long all-caps names are styling (CORSAIR); short ones are acronyms (NZXT, MSI).
    return words[0].capitalize() if words[0].isupper() and len(words[0]) > 5 else words[0]
