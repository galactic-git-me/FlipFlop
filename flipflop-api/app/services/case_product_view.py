"""Case products for the admin: best sellers first, then every other case.

A case product is a ``case_catalogue`` row. Its supplier listings, best-seller
rank, photo approval and shared 3D model are read through ``case_catalogue_id``.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.amazon_bestseller_observation import AmazonBestsellerObservation
from app.models.catalogue import CaseCatalogue, CatalogueVariant, PlaybookSlot
from app.models.component_3d_asset import AssetSubjectType, Component3DAsset, Component3DAssetStatus
from app.models.listing import Listing
from app.services.glb_files import glb_file_available
from app.services.shared_variant_assets import final_assets_by_variant

SCOPES = {
    "available": ("active", "pending_review"),
    "all": ("active", "pending_review", "hidden"),
}

# Order shown to the operator: what to do next.
STATE_LIVE = "live"
STATE_REVIEW = "model_ready"
STATE_NEEDS_MODEL = "needs_model"
STATE_NEEDS_PHOTOS = "needs_photos"


def model_state(*, has_final_model: bool, has_draft_model: bool, photos_approved: bool) -> str:
    """Where a case product is on the way to a live 3D model."""
    if has_final_model:
        return STATE_LIVE
    if has_draft_model:
        return STATE_REVIEW
    return STATE_NEEDS_MODEL if photos_approved else STATE_NEEDS_PHOTOS


def sort_key(product: dict[str, Any]) -> tuple:
    """Best sellers by rank first, then the other cases cheapest-first."""
    best = product["best_seller"]
    price = product["cheapest_price_gbp"]
    return (
        0 if best else 1,
        best["rank"] if best else 0,
        price if price is not None else float("inf"),
        product["name"].lower(),
    )


def _best_seller(observations: list[AmazonBestsellerObservation]) -> dict[str, Any] | None:
    ranked = [o for o in observations if o.rank is not None]
    if not ranked:
        return None
    top = min(ranked, key=lambda o: o.rank)
    return {"rank": top.rank, "asin": top.asin, "rating": top.rating, "review_count": top.review_count,
            "list_name": top.list_name, "captured_at": top.captured_at.isoformat() if top.captured_at else None}


async def build_case_products(db: AsyncSession, scope: str = "available") -> list[dict[str, Any]]:
    statuses = SCOPES.get(scope)
    if statuses is None:
        raise ValueError(f"Unknown scope '{scope}'")
    rows = (await db.execute(
        select(CatalogueVariant, Listing)
        .join(PlaybookSlot, PlaybookSlot.id == CatalogueVariant.slot_id)
        .join(Listing, Listing.id == CatalogueVariant.listing_id)
        .where(PlaybookSlot.slot_type == "case", CatalogueVariant.status.in_(statuses),
               Listing.case_catalogue_id.is_not(None))
        .order_by(CatalogueVariant.id)
    )).all()
    rows = [(v, l) for v, l in rows if not (l.raw_specs or {}).get("catalogue_deleted")]
    if not rows:
        return []

    variants_by_product: dict[int, list[CatalogueVariant]] = defaultdict(list)
    listings_by_product: dict[int, dict[int, Listing]] = defaultdict(dict)
    for variant, listing in rows:
        variants_by_product[listing.case_catalogue_id].append(variant)
        listings_by_product[listing.case_catalogue_id][listing.id] = listing

    products = {p.id: p for p in (await db.execute(
        select(CaseCatalogue).where(CaseCatalogue.id.in_(list(variants_by_product))))).scalars()}

    all_variants = [v for vs in variants_by_product.values() for v in vs]
    shared_final = await final_assets_by_variant(
        db, all_variants, allow_pending_review=True, include_hidden=scope == "all")
    drafts = (await db.execute(
        select(Component3DAsset, CatalogueVariant.id)
        .join(CatalogueVariant, Component3DAsset.subject_id == CatalogueVariant.id)
        .where(Component3DAsset.subject_type == AssetSubjectType.VARIANT,
               CatalogueVariant.id.in_([v.id for v in all_variants]),
               Component3DAsset.status.in_((Component3DAssetStatus.CLEANED, Component3DAssetStatus.MESHY_DRAFT)))
    )).all()
    draft_by_variant = {variant_id: asset for asset, variant_id in drafts if glb_file_available(asset.glb_ref)}

    asins = {str(((l.raw_specs or {}).get("bestseller") or {}).get("asin") or "").upper()
             for ls in listings_by_product.values() for l in ls.values()} - {""}
    observations: dict[str, list[AmazonBestsellerObservation]] = defaultdict(list)
    if asins:
        latest = (await db.execute(
            select(AmazonBestsellerObservation).where(
                AmazonBestsellerObservation.asin.in_(asins), AmazonBestsellerObservation.category == "case")
            .distinct(AmazonBestsellerObservation.asin)
            .order_by(AmazonBestsellerObservation.asin, AmazonBestsellerObservation.captured_at.desc())
        )).scalars()
        for observation in latest:
            observations[observation.asin.upper()].append(observation)

    result = []
    for product_id, variants in variants_by_product.items():
        product = products.get(product_id)
        if product is None:
            continue
        listings = list(listings_by_product[product_id].values())
        final = next((shared_final[v.id] for v in variants if v.id in shared_final
                      and glb_file_available(shared_final[v.id].glb_ref)), None)
        draft = next((draft_by_variant[v.id] for v in variants if v.id in draft_by_variant), None)
        photos_approved = any((v.asset_media_review or {}).get("main_photo_approved_url") for v in variants)
        asset = final or draft
        prices = [l.price for l in listings if l.price]
        member_asins = {str(((l.raw_specs or {}).get("bestseller") or {}).get("asin") or "").upper() for l in listings} - {""}
        result.append({
            "id": product.id, "name": product.name, "brand": product.brand, "form_factor": product.form_factor,
            "catalogue_status": product.status, "image_url": (product.images or [None])[0]
                or next((u for l in listings for u in (l.image_urls or []) if isinstance(u, str)), None),
            "rrp_gbp": product.rrp_gbp,
            "best_seller": _best_seller([o for a in member_asins for o in observations.get(a, [])]),
            "listing_count": len(listings), "vendor_count": len({l.source_name for l in listings if l.source_name}),
            "cheapest_price_gbp": min(prices) if prices else None,
            "photos_approved": photos_approved,
            "model_state": model_state(has_final_model=final is not None, has_draft_model=draft is not None,
                                       photos_approved=photos_approved),
            "model": {"asset_id": asset.id, "glb_ref": asset.glb_ref, "status": asset.status.value} if asset else None,
            "listing_ids": sorted(listings_by_product[product_id]),
        })
    return sorted(result, key=sort_key)
