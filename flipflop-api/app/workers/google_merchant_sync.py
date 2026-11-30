"""Durable-by-reconciliation Google Merchant product and stock synchronizer."""
from __future__ import annotations

from datetime import datetime, timedelta

import structlog
from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models.channel_listing import ChannelListing
from app.models.google_merchant_curated_listing import GoogleMerchantCuratedListing
from app.models.listing_publish_event import ListingPublishEvent
from app.models.manual_build import ManualBuild
from app.models.product import Product, ProductStatus, ProductType
from app.services.google_merchant_api import (
    GoogleMerchantAPI,
    GoogleMerchantError,
    product_input_for_build,
    product_input_for_curated_offer,
)

log = structlog.get_logger(__name__)


async def _queue_listed_storefront_builds(db, now: datetime) -> int:
    """Queue every live purchasable prebuilt, including curated physical builds.

    Curated-for-you stock is a normal PREBUILT Product once it is published.
    Draft Playbook offers and configurable templates are intentionally excluded:
    they have no fixed, buyable Ready-to-Ship product page yet.
    """
    eligible = (await db.execute(
        select(ManualBuild, Product)
        .join(Product, Product.id == ManualBuild.storefront_product_id)
        .where(
            # The storefront publication endpoint changes Product.status but
            # intentionally does not mutate the separate marketplace build
            # lifecycle (which may remain "built"). Product.status is the
            # authoritative signal that the /ready-to-ship page is live.
            ManualBuild.status.in_(("built", "listed")),
            ManualBuild.is_archived.is_(False),
            Product.product_type == ProductType.PREBUILT,
            Product.status == ProductStatus.LISTED,
        )
        .order_by(ManualBuild.id)
    )).all()
    if not eligible:
        return 0

    build_ids = [build.id for build, _product in eligible]
    existing = (await db.execute(
        select(ChannelListing)
        .where(
            ChannelListing.channel == "google_shopping",
            ChannelListing.manual_build_id.in_(build_ids),
        )
        .order_by(ChannelListing.id)
    )).scalars().all()
    latest_by_build = {row.manual_build_id: row for row in existing}

    queued = 0
    for build, product in eligible:
        row = latest_by_build.get(build.id)
        if row is None:
            row = ChannelListing(
                manual_build_id=build.id,
                channel="google_shopping",
                status="sync_pending",
                last_recreate_status="queued",
                last_recreate_message="Automatically queued because this purchasable storefront build is listed.",
            )
            db.add(row)
            latest_by_build[build.id] = row
            queued += 1
            continue

        if row.status not in {"withdrawn", "failed"}:
            continue
        source_updated_at = max(
            (value for value in (build.updated_at, product.updated_at) if value is not None),
            default=None,
        )
        # Respect a deliberate Merchant withdrawal or permanent Google rejection
        # until the source listing changes; retrying an unchanged 4xx every two
        # minutes would create noise without improving eligibility.
        if row.last_recreate_at and source_updated_at and source_updated_at <= row.last_recreate_at:
            continue
        row.status = "sync_pending"
        row.withdrawn_at = None
        row.last_recreate_status = "queued"
        row.last_recreate_message = "Automatically re-queued after the listed storefront build changed."
        queued += 1

    if queued:
        await db.flush()
    return queued


def _curated_offer_image_url(segment: str, store_url: str) -> str:
    """Use the same segment artwork shown on the curated storefront collection."""
    import re

    slug = re.sub(r"[^a-z0-9]+", "-", segment.casefold()).strip("-")
    return f"{store_url.rstrip('/')}/media/curated-segments/{slug}.png"


async def _sync_curated_offers(db, client: GoogleMerchantAPI, now: datetime) -> dict[str, int]:
    """Reconcile published, orderable Playbook cells independently of built stock."""
    # This public projection is also the storefront's source of truth: it only
    # returns live cells whose published components and base price pass the
    # same publication gate customers see before purchase.
    from app.api.public_catalogue import public_curated_builds

    offers = await public_curated_builds(db)
    active_ids = {str(offer.get("id") or "") for offer in offers}
    rows = (await db.execute(select(GoogleMerchantCuratedListing))).scalars().all()
    by_id = {row.curated_build_id: row for row in rows}
    result = {"queued": 0, "updated": 0, "deleted": 0, "failed": 0}

    for offer in offers:
        cell_id = str(offer.get("id") or "")
        if not cell_id:
            continue
        image_url = _curated_offer_image_url(str(offer.get("segment") or ""), client.settings.google_merchant_store_url)
        enriched = {**offer, "image_url": image_url}
        row = by_id.get(cell_id)
        if row is None:
            row = GoogleMerchantCuratedListing(
                curated_build_id=cell_id,
                offer_id=f"FF-CURATED-{cell_id}",
                status="sync_pending",
            )
            db.add(row)
            by_id[cell_id] = row
            result["queued"] += 1
        try:
            _payload, fingerprint = product_input_for_curated_offer(enriched, client.settings)
            if row.status == "published" and row.last_payload_hash == fingerprint:
                continue
            submission = await client.upsert_curated_offer(enriched)
            row.offer_id = submission.offer_id
            row.status = "published"
            row.listing_url = submission.product_url
            row.last_payload_hash = submission.payload_hash
            row.last_synced_at = now
            row.last_error = None
            result["updated"] += 1
        except GoogleMerchantError as exc:
            row.status = "sync_pending" if exc.status_code is None or exc.status_code == 429 or (exc.status_code and exc.status_code >= 500) else "failed"
            row.last_error = str(exc)[:500]
            row.last_synced_at = now
            result["failed"] += 1
            log.error("google_merchant_sync.curated_offer_failed", curated_build_id=cell_id, status=exc.status_code, error=str(exc))

    # Remove offers that were unpublished or no longer pass the storefront's
    # availability/pricing gate. Deletion is idempotent and prevents stale SKUs.
    for cell_id, row in by_id.items():
        if cell_id in active_ids or row.status == "withdrawn":
            continue
        try:
            await client.delete_offer_id(row.offer_id)
            row.status = "withdrawn"
            row.last_error = None
            row.last_synced_at = now
            result["deleted"] += 1
        except GoogleMerchantError as exc:
            row.status = "withdrawal_pending"
            row.last_error = str(exc)[:500]
            row.last_synced_at = now
            result["failed"] += 1
            log.error("google_merchant_sync.curated_offer_withdraw_failed", curated_build_id=cell_id, error=str(exc))
    return result


async def run_google_merchant_sync_job() -> dict[str, int | str]:
    """Reconcile Google product inputs against build and storefront reality.

    A hash check avoids routine writes. A 25-day refresh keeps Google's
    product data current before its 30-day expiration window. Sale withdrawals
    retry while pending; content/price/stock updates follow the latest build.
    """
    client = GoogleMerchantAPI()
    if not client.enabled_for_writes:
        return {"skipped": "Google Merchant writes are not configured or enabled."}

    updated = deleted = failed = queued = 0
    now = datetime.utcnow()
    async with AsyncSessionLocal() as db:
        queued = await _queue_listed_storefront_builds(db, now)
        rows = (await db.execute(
            select(ChannelListing).where(
                ChannelListing.channel == "google_shopping",
                ChannelListing.status.in_(["published", "sync_pending", "withdrawal_pending"]),
            ).order_by(ChannelListing.id)
        )).scalars().all()

        for row in rows:
            build = await db.get(ManualBuild, row.manual_build_id)
            if not build:
                row.status = "withdrawal_pending"
                try:
                    await client.delete_offer_id(f"FF-BUILD-{row.manual_build_id}")
                    row.status = "withdrawn"
                    row.withdrawn_at = row.withdrawn_at or now
                    row.last_recreate_status = "success"
                    row.last_recreate_message = "Google Merchant product input deleted; canonical build is unavailable."
                    deleted += 1
                except GoogleMerchantError as exc:
                    row.last_recreate_status = "failed"
                    row.last_recreate_message = str(exc)[:500]
                    failed += 1
                continue

            product = await db.get(Product, build.storefront_product_id) if build.storefront_product_id else None
            sold_or_withdrawn = (
                build.status == "sold"
                or not product
                or product.status in {ProductStatus.SOLD, ProductStatus.WITHDRAWN, ProductStatus.DRAFT}
                or product.product_type != ProductType.PREBUILT
            )
            if sold_or_withdrawn:
                try:
                    await client.delete_build(build)
                    row.status = "withdrawn"
                    row.withdrawn_at = row.withdrawn_at or now
                    row.last_recreate_status = "success"
                    row.last_recreate_message = "Google Merchant product input is deleted."
                    db.add(ListingPublishEvent(
                        channel_listing_id=row.id,
                        event_type="google_product_withdrawn",
                        message=row.last_recreate_message,
                        event_metadata={"build_id": build.id, "channel": row.channel, "at": now.isoformat(), "source": "reconciliation"},
                    ))
                    deleted += 1
                except GoogleMerchantError as exc:
                    row.status = "withdrawal_pending"
                    row.last_recreate_status = "failed"
                    row.last_recreate_message = str(exc)[:500]
                    failed += 1
                    log.error("google_merchant_sync.withdraw_failed", build_id=build.id, error=str(exc))
                continue

            availability = "OUT_OF_STOCK" if product.status == ProductStatus.RESERVED else "IN_STOCK"
            last_event = (await db.execute(
                select(ListingPublishEvent)
                .where(
                    ListingPublishEvent.channel_listing_id == row.id,
                    ListingPublishEvent.event_type.in_(["google_product_submitted", "google_product_updated"]),
                )
                .order_by(ListingPublishEvent.created_at.desc())
                .limit(1)
            )).scalars().first()
            last_meta = (last_event.event_metadata or {}) if last_event else {}
            fingerprint: str | None = None
            try:
                payload, fingerprint = product_input_for_build(
                    build,
                    product.id,
                    client.settings,
                    last_meta.get("selected_images"),
                    availability,
                    storefront_product=product,
                )
                fresh = bool(last_event and last_event.created_at and last_event.created_at >= now - timedelta(days=25))
                if row.status == "published" and last_meta.get("payload_hash") == fingerprint and fresh:
                    continue
                submission = await client.upsert_build(
                    build,
                    image_urls=last_meta.get("selected_images"),
                    availability=availability,
                    storefront_product=product,
                )
                row.external_listing_id = submission.offer_id
                row.status = "published"
                row.published_at = row.published_at or now
                row.withdrawn_at = None
                row.last_recreate_status = "success"
                row.last_recreate_message = "Google Merchant product input is synchronized; eligibility is processed asynchronously."
                row.last_recreate_at = now
                row.last_payload_hash = fingerprint
                db.add(ListingPublishEvent(
                    channel_listing_id=row.id,
                    event_type="google_product_updated",
                    message=row.last_recreate_message,
                    event_metadata={
                        "offer_id": submission.offer_id,
                        "input_name": submission.input_name,
                        "listing_url": submission.product_url,
                        "payload_hash": submission.payload_hash,
                        "selected_images": payload["productAttributes"].get("imageLink") and [
                            payload["productAttributes"]["imageLink"],
                            *payload["productAttributes"].get("additionalImageLinks", []),
                        ],
                        "at": now.isoformat(),
                        "source": "reconciliation",
                    },
                ))
                updated += 1
            except GoogleMerchantError as exc:
                row.last_recreate_status = "failed"
                row.last_recreate_message = str(exc)[:500]
                row.last_recreate_at = now
                if fingerprint is not None:
                    row.last_payload_hash = fingerprint
                row.status = "sync_pending" if exc.status_code is None or exc.status_code == 429 or (exc.status_code and exc.status_code >= 500) else "failed"
                failed += 1
                db.add(ListingPublishEvent(
                    channel_listing_id=row.id,
                    event_type="google_product_sync_failed",
                    message=row.last_recreate_message,
                    event_metadata={
                        "build_id": build.id,
                        "status_code": exc.status_code,
                        "payload_hash": row.last_payload_hash,
                        "source": "automatic_reconciliation",
                    },
                ))
                log.error("google_merchant_sync.upsert_failed", build_id=build.id, status=exc.status_code, error=str(exc))

        curated = await _sync_curated_offers(db, client, now)
        queued += curated["queued"]
        updated += curated["updated"]
        deleted += curated["deleted"]
        failed += curated["failed"]

        await db.commit()
    return {"queued": queued, "updated": updated, "deleted": deleted, "failed": failed}

