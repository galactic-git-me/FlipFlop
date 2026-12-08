"""
Catalogue layer service functions.

Called by:
  - Hourly scrape jobs (auto_publish_gems, check_freshness, update_prices)
  - Daily digest job (send_review_digest)
  - Admin API (approve_variant, reject_variant)
"""
from __future__ import annotations

import math
import logging
import os
from datetime import datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalogue import PlaybookSlot, CatalogueVariant
from app.models.listing import Listing, Classification, ListingStatus
from app.services.classifier import detect_component_category
from app.services.alerts import emit_alert

log = logging.getLogger(__name__)

# Maps classifier output → catalogue slot_type.
# Every purchasable hardware role needed for a complete Playbook BOM.
_CATEGORY_TO_SLOT: dict[str, str] = {
    "os": "os",
    "cpu": "cpu",
    "gpu": "gpu",
    "ram": "ram",
    "ssd": "storage",
    "storage": "storage",
    "motherboard": "motherboard",
    "psu": "psu",
    "cooler": "cooling",
    "cooling": "cooling",
    "case": "case",
}

FRESH_WINDOW_HOURS = 2
CURATED_FRESH_WINDOW_HOURS = 24
MIN_GEM_SCORE = 40


async def sync_gem_radar_catalogue_listings(db: AsyncSession) -> int:
    """Materialise current Gem Radar gems into the legacy Listing catalogue.

    Gem Radar deliberately keeps its current scrape/scoring surface in the
    observation and scored-listing tables.  The original catalogue service,
    however, was written against ``listings`` and therefore silently stopped
    seeing extension-produced opportunities.  Keep the catalogue schema and
    its approval workflow intact, but synchronise the current runtime
    environment's actionable component rows into the table it already uses.

    This is intentionally scoped to current buy-it-now observations and GEM /
    SUPER_GEM classifications.  Raw sourcing results remain in the sourcing
    feed; the catalogue is a curated product subset, not a copy of every
    scraped listing.
    """
    environment = os.getenv("FLIPFLOP_RUNTIME_ENV", "development").strip().lower()
    run_prefix = "live-%" if environment in {"live", "production"} else "dev-%"
    # Remove stale catalogue materialisation when a previously scored GEM is
    # later identified as an implausibly cheap CPK outlier.  Without this
    # cleanup, correcting the score would still leave the old Listing and its
    # CatalogueVariant visible until a separate freshness expiry.
    await db.execute(
        text(
            """
            WITH outliers AS (
                SELECT DISTINCT s.listing_id
                FROM gem_radar_scored_listings s
                JOIN gem_radar_listing_observations o ON o.listing_id = s.listing_id
                WHERE o.observed_at >= CURRENT_TIMESTAMP - INTERVAL '24 hours'
                  AND o.listing_type = 'buy_it_now'
                  AND o.search_run_id LIKE :run_prefix
                  AND s.category IN ('cpu', 'gpu', 'ram', 'ssd', 'storage', 'motherboard', 'psu', 'cooler', 'case')
                  AND s.market_median_price > 0
                  AND s.delivered_price > 0
                  AND s.delivered_price <= s.market_median_price * 0.25
                  AND (s.market_median_price - s.delivered_price) >= 25
            )
            UPDATE listings l
               SET classification = 'unclassified', status = 'removed'
             WHERE l.external_id IN (SELECT listing_id FROM outliers)
            """
        ),
        {"run_prefix": run_prefix},
    )
    await db.execute(
        text(
            """
            UPDATE catalogue_variants v
               SET status = 'hidden', reject_reason = 'Removed: extreme CPK-relative price outlier'
             FROM listings l
             WHERE v.listing_id = l.id
               AND l.status = 'removed'
               AND l.classification = 'unclassified'
               AND (v.status = 'active' OR v.status = 'pending_review')
            """
        )
    )
    result = await db.execute(
        text(
            """
            WITH current_ids AS (
                SELECT DISTINCT o.listing_id
                FROM gem_radar_listing_observations o
                WHERE o.observed_at >= CURRENT_TIMESTAMP - INTERVAL '24 hours'
                  AND o.listing_type = 'buy_it_now'
                  AND o.search_run_id LIKE :run_prefix
            )
            SELECT DISTINCT ON (s.listing_id)
                   s.listing_id, s.source, s.url, s.title, s.seller_name,
                   s.image_url, s.condition, s.actual_listing_price,
                   s.delivered_price, s.category, s.classification,
                   s.deal_score, s.expected_profit, s.market_lower_price,
                   s.market_median_price, s.market_upper_price,
                   s.listing_observed_at
            FROM gem_radar_scored_listings s
            JOIN current_ids i ON i.listing_id = s.listing_id
            WHERE s.classification IN ('GEM', 'SUPER_GEM')
              AND s.category IN ('cpu', 'gpu', 'ram', 'ssd', 'storage', 'motherboard', 'psu', 'cooler', 'cooling', 'case')
              AND (s.condition IS NULL OR lower(s.condition) NOT IN ('for_parts', 'parts_only', 'untested'))
              AND lower(s.title) NOT LIKE '%for parts%'
              AND lower(s.title) NOT LIKE '%parts only%'
              AND lower(s.title) NOT LIKE '%not working%'
              AND lower(s.title) NOT LIKE '%spares or repair%'
              AND NOT (
                  s.market_median_price > 0
                  AND s.delivered_price > 0
                  AND s.delivered_price <= s.market_median_price * 0.25
                  AND (s.market_median_price - s.delivered_price) >= 25
              )
              AND s.listing_id NOT LIKE '%206450130546%'
            ORDER BY s.listing_id, s.scored_at DESC NULLS LAST, s.id DESC
            """
        ),
        {"run_prefix": run_prefix},
    )
    rows = result.mappings().all()
    if not rows:
        return 0

    external_ids = [str(row["listing_id"]) for row in rows]
    existing_result = await db.execute(
        # Playbook catalogue sync also locks overlapping listings. Acquire this
        # batch in primary-key order before mutating any row so concurrent
        # catalogue writers use the same lock order and cannot form a cycle.
        select(Listing)
        .where(Listing.external_id.in_(external_ids))
        .order_by(Listing.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    existing = {listing.external_id: listing for listing in existing_result.scalars().all()}
    now = datetime.utcnow()

    for row in rows:
        external_id = str(row["listing_id"])
        listing = existing.get(external_id)
        image_urls = [row["image_url"]] if row["image_url"] else []
        price = float(row["actual_listing_price"] or row["delivered_price"] or 0)
        values = {
            "source_id": 0,
            "source_name": row["source"] or "eBay",
            "source_confidence": "browser_verified",
            "title": row["title"] or external_id,
            "url": row["url"] or "",
            "image_urls": image_urls,
            "price": price,
            "condition": row["condition"],
            "gem_score": float(row["deal_score"] or 0) * 10,
            "classification": Classification.gem if row["classification"] == "GEM" else Classification.amazing_gem,
            "estimated_profit": row["expected_profit"],
            "resale_low": row["market_lower_price"],
            "estimated_resale": row["market_median_price"],
            "resale_high": row["market_upper_price"],
            "listing_type": "buy_it_now",
            "status": ListingStatus.active,
            "raw_specs": {"gem_radar_category": row["category"]},
            "last_seen_at": row["listing_observed_at"] or now,
        }
        if listing is None:
            listing = Listing(
                external_id=external_id,
                first_seen_at=row["listing_observed_at"] or now,
                **values,
            )
            db.add(listing)
            existing[external_id] = listing
        else:
            values["raw_specs"] = {**(listing.raw_specs or {}), **values["raw_specs"]}
            for key, value in values.items():
                setattr(listing, key, value)

    await db.flush()
    return len(rows)


def compute_display_price(scrape_price: float) -> float:
    """Return scrape_price × 1.15 rounded up to the nearest £5."""
    return math.ceil(scrape_price * 1.15 / 5) * 5


def determine_tier(gem_score: float, slot: PlaybookSlot) -> str:
    """Return 'budget', 'mid', or 'high' based on gem_score and slot score bands."""
    if gem_score >= slot.score_band_high[0]:
        return "high"
    if gem_score >= slot.score_band_mid[0]:
        return "mid"
    return "budget"


def infer_slot_type(title: str, category: str | None = None) -> str | None:
    """
    Derive catalogue slot_type from listing title using the existing classifier.
    Returns None for complete PCs and accessories, never for a required BOM role.
    """
    # Gem Radar's resolved identity category is authoritative.  Fall back to
    # the legacy title classifier only for manually-created Listing rows.
    raw = category or detect_component_category(title)
    return _CATEGORY_TO_SLOT.get(raw) if raw else None


async def auto_publish_gems(db: AsyncSession) -> int:
    """
    Step A: For every active gem listing, create a pending_review CatalogueVariant
    for each matching PlaybookSlot if one doesn't already exist.
    Returns the number of new variants created.
    """
    gem_classifications = (Classification.gem.value, Classification.amazing_gem.value)
    result = await db.execute(
        select(Listing).where(
            Listing.classification.in_(gem_classifications),
            Listing.gem_score >= MIN_GEM_SCORE,
            Listing.status == ListingStatus.active,
            Listing.price.is_not(None),
            Listing.condition.notin_(("for_parts", "parts_only", "untested")),
            ~Listing.title.ilike("%for parts%"),
            ~Listing.title.ilike("%parts only%"),
            ~Listing.title.ilike("%not working%"),
            ~Listing.title.ilike("%spares or repair%"),
            ~Listing.external_id.ilike("%206450130546%"),
        )
    )
    gem_listings = result.scalars().all()

    slots_result = await db.execute(select(PlaybookSlot))
    all_slots = slots_result.scalars().all()

    slots_by_type: dict[str, list[PlaybookSlot]] = {}
    for slot in all_slots:
        slots_by_type.setdefault(slot.slot_type, []).append(slot)

    existing_result = await db.execute(
        select(CatalogueVariant.listing_id, CatalogueVariant.slot_id)
    )
    existing_pairs = {(r.listing_id, r.slot_id) for r in existing_result}

    created = 0
    now = datetime.utcnow().isoformat()

    for listing in gem_listings:
        if (listing.raw_specs or {}).get("catalogue_deleted"):
            continue
        slot_type = infer_slot_type(
            listing.title,
            (listing.raw_specs or {}).get("gem_radar_category") if isinstance(listing.raw_specs, dict) else None,
        )
        if not slot_type:
            continue
        for slot in slots_by_type.get(slot_type, []):
            if (listing.id, slot.id) in existing_pairs:
                continue
            tier = determine_tier(listing.gem_score, slot)
            variant = CatalogueVariant(
                listing_id=listing.id,
                slot_id=slot.id,
                status="pending_review",
                display_price=compute_display_price(listing.price),
                tier=tier,
                consecutive_misses=0,
                last_seen_at=now,
                auto_published_at=now,
            )
            db.add(variant)
            existing_pairs.add((listing.id, slot.id))
            created += 1

    await db.commit()
    log.info("auto_publish_gems: created %d new variants", created)
    return created


async def check_freshness(db: AsyncSession, *, curated_only=False) -> int:
    """
    Step B: Increment consecutive_misses for variants whose listing hasn't been
    seen in the last FRESH_WINDOW_HOURS. Hide at 2 misses; reinstate only
    after a capture is fresh again, preserving pending review status.
    Returns the number of variants hidden.
    """
    cutoff = datetime.utcnow() - timedelta(hours=FRESH_WINDOW_HOURS)
    curated_cutoff = datetime.utcnow() - timedelta(hours=CURATED_FRESH_WINDOW_HOURS)

    result = await db.execute(
        select(CatalogueVariant, Listing)
        .join(Listing, CatalogueVariant.listing_id == Listing.id)
        .where(CatalogueVariant.status.in_(["active", "pending_review"]),
            CatalogueVariant.curated_for_builds.is_(True) if curated_only else True)
    )
    rows = result.all()

    hidden = 0
    newly_hidden_ids: set[int] = set()
    now = datetime.utcnow().isoformat()

    for variant, listing in rows:
        last_seen = listing.last_seen_at  # datetime object from DateTime column
        item_cutoff=curated_cutoff if variant.curated_for_builds else cutoff
        if last_seen and last_seen >= item_cutoff:
            variant.consecutive_misses = 0
            variant.last_seen_at = now
        else:
            variant.consecutive_misses += 1
            if variant.consecutive_misses >= 2:
                if not variant.reject_reason:
                    variant.reject_reason = f'freshness:{variant.status}'
                variant.status = "hidden"
                hidden += 1
                newly_hidden_ids.add(variant.id)

    q = (
        select(CatalogueVariant, Listing)
        .join(Listing, CatalogueVariant.listing_id == Listing.id)
        .where(CatalogueVariant.status == "hidden",
            CatalogueVariant.curated_for_builds.is_(True) if curated_only else True)
    )
    if newly_hidden_ids:
        # The session identity map already contains variants hidden above.
        # Avoid expanding their IDs into a giant NOT IN list: a full refresh
        # can exceed PostgreSQL/asyncpg's 32,767 bind-parameter limit.
        hidden_result = await db.execute(q)
        hidden_rows = hidden_result.all()
    else:
        hidden_rows = (await db.execute(q)).all()

    for variant, listing in hidden_rows:
        if variant.id in newly_hidden_ids:
            continue
        last_seen = listing.last_seen_at  # datetime object
        reason=variant.reject_reason or ''
        item_cutoff=curated_cutoff if variant.curated_for_builds else cutoff
        if (last_seen and last_seen >= item_cutoff and variant.consecutive_misses >= 2
                and (not reason or reason in {'freshness:active','freshness:pending_review'})):
            previous=reason.removeprefix('freshness:') if reason else 'active'
            # Legacy freshness hides did not save the previous status. Never
            # turn an unreviewed software source into an approved catalogue
            # product merely because its supplier page was seen again.
            raw=listing.raw_specs or {}
            if raw.get('gamers_outlet', {}).get('operator_approval_required') and not (
                    raw.get('playbook_licence_source_review') or {}).get('reviewed'):
                previous='pending_review'
            variant.status = previous
            variant.reject_reason = None
            variant.consecutive_misses = 0
            variant.last_seen_at = now

    await db.commit()
    log.info("check_freshness: hid %d variants", hidden)
    return hidden


async def update_prices(db: AsyncSession) -> int:
    """
    Step C: Recalculate display_price for all active variants from current listing price.
    Returns the number of variants updated.
    """
    result = await db.execute(
        select(CatalogueVariant, Listing)
        .join(Listing, CatalogueVariant.listing_id == Listing.id)
        .where(
            CatalogueVariant.status == "active",
            Listing.price.is_not(None),
        )
    )
    rows = result.all()

    updated = 0
    for variant, listing in rows:
        new_price = compute_display_price(listing.price)
        if new_price != variant.display_price:
            variant.display_price = new_price
            updated += 1

    await db.commit()
    log.info("update_prices: updated %d variant prices", updated)
    return updated


async def send_review_digest(db: AsyncSession) -> None:
    """
    Step D: Emit an alert if any variants are pending review.
    Called once daily at 08:00 by the scheduler.
    """
    result = await db.execute(
        select(CatalogueVariant).where(CatalogueVariant.status == "pending_review")
    )
    pending = result.scalars().all()
    count = len(pending)
    if count > 0:
        await emit_alert(
            code="CATALOGUE_REVIEW_PENDING",
            source="catalogue_service",
            message=f"Catalogue review: {count} new variants awaiting approval",
            severity="info",
        )
        log.info("send_review_digest: emitted alert for %d pending variants", count)


async def approve_variant(
    db: AsyncSession, variant_id: int, reviewed_by: str = "admin"
) -> CatalogueVariant | None:
    result = await db.execute(
        select(CatalogueVariant).where(CatalogueVariant.id == variant_id)
    )
    variant = result.scalar_one_or_none()
    if not variant:
        return None
    listing = await db.get(Listing, variant.listing_id)
    if listing and (listing.raw_specs or {}).get("catalogue_deleted"):
        raise ValueError("Component was permanently deleted from the catalogue")
    variant.status = "active"
    variant.reviewed_at = datetime.utcnow().isoformat()
    variant.reviewed_by = reviewed_by
    variant.reject_reason = None
    await db.commit()
    await db.refresh(variant)
    return variant


async def reject_variant(
    db: AsyncSession, variant_id: int, reason: str, reviewed_by: str = "admin"
) -> CatalogueVariant | None:
    result = await db.execute(
        select(CatalogueVariant).where(CatalogueVariant.id == variant_id)
    )
    variant = result.scalar_one_or_none()
    if not variant:
        return None
    variant.status = "rejected"
    variant.reviewed_at = datetime.utcnow().isoformat()
    variant.reviewed_by = reviewed_by
    variant.reject_reason = reason
    await db.commit()
    await db.refresh(variant)
    return variant


async def run_catalogue_pipeline(db: AsyncSession) -> dict:
    """Runs Steps A+B+C in sequence. Called hourly by scheduler."""
    synced = await sync_gem_radar_catalogue_listings(db)
    created = await auto_publish_gems(db)
    hidden = await check_freshness(db)
    updated = await update_prices(db)
    from app.services.catalogue_cpk import reconcile_active_catalogue_cpks
    cpk_reconciliation = await reconcile_active_catalogue_cpks(db)
    return {"listings_synced": synced, "variants_created": created, "variants_hidden": hidden,
            "prices_updated": updated, "catalogue_cpk": cpk_reconciliation}


async def run_catalogue_pipeline_job() -> dict:
    """Self-contained wrapper for scheduler — opens its own DB session."""
    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        return await run_catalogue_pipeline(db)


async def run_catalogue_digest_job() -> dict:
    """Self-contained wrapper for scheduler — opens its own DB session."""
    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        await send_review_digest(db)
        return {"ok": True}
