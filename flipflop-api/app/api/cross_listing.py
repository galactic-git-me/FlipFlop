from datetime import datetime, timedelta
import os
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from typing import Literal
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_operator
from app.database import get_db
from app.models.channel_listing import ChannelListing
from app.models.listing_publish_event import ListingPublishEvent
from app.models.app_settings import AppSettings
from app.services.alerts import emit_alert
from app.services.amazon_sp_api import AmazonSPAPI, AmazonSPAPIError
from app.services.google_merchant_api import GoogleMerchantAPI, GoogleMerchantError
from app.models.manual_build import ManualBuild
from app.models.product import Product, ProductStatus

router = APIRouter(prefix="/cross-listing", tags=["cross-listing"], dependencies=[Depends(require_operator)])
INDIRECT_CHANNELS = {"onbuy", "amazon", "facebook_catalog", "vinted", "google_shopping"}


class ChannelImagesIn(BaseModel):
    build_id: int
    channel: str = Field(min_length=1, max_length=40)
    urls: list[str] = Field(default_factory=list, max_length=24)
    white_background: bool = False
    clean_photographs: bool = False
    image_ids: list[str] = Field(default_factory=list, max_length=24)
    policy_version: int | None = None


class ManualChannelStatusIn(BaseModel):
    status: Literal["live", "sold", "ended", "cancelled", "not_listed"]
    reason: str = Field(min_length=4, max_length=500)
    listing_url: str | None = Field(default=None, max_length=1000)
    external_id: str | None = Field(default=None, max_length=100)


@router.patch("/builds/{build_id}/channels/{channel}/status")
async def set_channel_status(build_id: int, channel: str, body: ManualChannelStatusIn, db: AsyncSession = Depends(get_db)):
    """Record an operator-verified marketplace status with an audit event."""
    aliases = {"ebay": "ebay_uk", "facebook": "facebook_catalog", "storefront": "flipflop_shop"}
    channel = aliases.get(channel, channel)
    allowed = {"ebay_uk", "flipflop_shop", "onbuy", "amazon", "facebook_catalog", "vinted", "google_shopping"}
    if channel not in allowed:
        raise HTTPException(422, "Unsupported sales channel")
    build = (await db.execute(select(ManualBuild).where(ManualBuild.id == build_id).with_for_update())).scalar_one_or_none()
    if not build:
        raise HTTPException(404, "Build not found")
    if body.status == "live" and (not body.listing_url or not body.external_id):
        raise HTTPException(422, "A confirmed live listing requires its vendor URL and listing ID")
    if body.status == "live":
        allowed_hosts = {
            "ebay_uk": {"ebay.co.uk", "www.ebay.co.uk"},
            "flipflop_shop": {"theflipflop.shop", "www.theflipflop.shop"},
            "onbuy": {"onbuy.com", "www.onbuy.com"},
            "amazon": {"amazon.co.uk", "www.amazon.co.uk"},
            "facebook_catalog": {"facebook.com", "www.facebook.com"},
            "vinted": {"vinted.co.uk", "www.vinted.co.uk"},
            "google_shopping": {"theflipflop.shop", "www.theflipflop.shop"},
        }
        parsed_url = urlparse(body.listing_url)
        if parsed_url.scheme != "https" or parsed_url.hostname not in allowed_hosts[channel] or parsed_url.username or parsed_url.password:
            raise HTTPException(422, "Use the confirmed HTTPS listing URL from the selected marketplace")

    row = (await db.execute(select(ChannelListing).where(
        ChannelListing.manual_build_id == build_id, ChannelListing.channel == channel,
    ).order_by(ChannelListing.id.desc()).with_for_update())).scalars().first()
    if row is None:
        row = ChannelListing(manual_build_id=build_id, channel=channel, status="draft")
        db.add(row)
        await db.flush()
    previous = row.status
    now = datetime.utcnow()
    if channel == "ebay_uk":
        ebay_status = {"live": "active", "sold": "sold", "ended": "ended", "cancelled": "ended", "not_listed": "never_listed"}[body.status]
        build.ebay_listing_status = ebay_status
        build.ebay_listing_status_checked_at = now
        if body.listing_url:
            build.ebay_listing_url = body.listing_url
        if body.external_id:
            build.ebay_listing_id = body.external_id
        if body.status == "cancelled" and build.status == "sold" and build.dispatch_status not in {"dispatched", "delivered"}:
            from app.services.inventory_lifecycle import record_sale_cancellation
            await record_sale_cancellation(db, build, source="operator_status_override")
            build.status = "built"
        elif body.status == "live" and build.status == "built":
            build.status = "listed"
        if body.status == "live":
            # The current listing is active again; the previous listing's
            # end reason remains in the publish-event history.
            build.ebay_listing_end_reason = None
        elif body.status == "cancelled":
            build.ebay_listing_end_reason = "order_cancelled"
    row.status = {"live": "published", "sold": "sold", "ended": "ended", "cancelled": "cancelled", "not_listed": "draft"}[body.status]
    if body.listing_url:
        row.listing_url = body.listing_url
    if body.external_id:
        row.external_listing_id = body.external_id
    if body.status == "live":
        row.published_at = now
        row.withdrawn_at = None
    elif body.status in {"ended", "cancelled", "not_listed"}:
        row.withdrawn_at = now
    elif body.status == "sold":
        # A manual sold correction is an inventory lifecycle event, not just
        # a label on this channel. Make the physical build unavailable and
        # persist withdrawals for every other channel in the same transaction.
        build.status = "sold"
        if build.dispatch_status not in {"dispatched", "delivered"}:
            build.dispatch_status = "awaiting_dispatch"
        from app.services.channel_sync import withdraw_other_channels
        from app.services.getting_started_jobs import ensure_manual_build_job
        from app.services.inventory_lifecycle import record_sale
        await withdraw_other_channels(db, build, source_channel=channel)
        await record_sale(db, build, build.sale_price_actual)
        await ensure_manual_build_job(db, manual_build_id=build.id)
    row.last_checked_at = now
    db.add(ListingPublishEvent(channel_listing_id=row.id, event_type="manual_status_override",
        message=body.reason.strip(), event_metadata={"build_id": build_id, "channel": channel,
            "previous_status": previous, "status": row.status, "source": "operator",
            "sale_price": build.sale_price_actual if body.status == "sold" else None,
            "currency": "GBP", "external_listing_id": row.external_listing_id,
            "listing_url": row.listing_url}))
    await db.commit()
    return {"build_id": build_id, "channel": channel, "status": body.status, "recorded_at": now.isoformat()}


async def _channel_image_previews(body: ChannelImagesIn, db: AsyncSession):
    from app.services.channel_images import image_manifest, profile_for
    build = await db.get(ManualBuild, body.build_id)
    if not build:
        raise HTTPException(404, "Build not found")
    allowed = {p.get("url") for p in build.photos or [] if isinstance(p, dict) and p.get("kind", "photo") == "photo"}
    urls = body.urls or [p["url"] for p in build.photos or [] if isinstance(p, dict) and p.get("url") in allowed]
    if not urls or any(url not in allowed for url in urls):
        raise HTTPException(422, "Choose original product photographs from this build; promotional cards belong on the website separately")
    try:
        profile = profile_for(body.channel)
        images = []
        for url in urls:
            manifest = await image_manifest(url)
            images.append({"id": manifest["id"], "policy_version": manifest["policy_version"], "source_url": url, "original_url": manifest["original_url"], **manifest["variants"][profile]})
        return images
    except (ValueError, OSError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/images/preview")
async def preview_channel_images(body: ChannelImagesIn, db: AsyncSession = Depends(get_db)):
    return {"channel": body.channel, "images": await _channel_image_previews(body, db)}


@router.post("/images/approve")
async def approve_channel_images(body: ChannelImagesIn, db: AsyncSession = Depends(get_db)):
    from app.services.channel_images import approve_variant, POLICY_VERSION
    images = await _channel_image_previews(body, db)
    if body.image_ids != [image["id"] for image in images] or body.policy_version != POLICY_VERSION:
        raise HTTPException(409, "The source photographs or format policy changed. Preview the current images before approving.")
    if not body.clean_photographs:
        raise HTTPException(422, "Confirm these are clean product photographs without promotional stickers, branding overlays or watermarks")
    try:
        for image in images:
            approve_variant(image["id"], body.channel, white_background=body.white_background)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"approved": True, "channel": body.channel, "images": [image["url"] for image in images]}


class RecreateScheduleIn(BaseModel):
    build_id: int
    channel: str = Field(min_length=2, max_length=30)
    interval_days: int = Field(ge=1, le=365)
    enabled: bool = True


class CodexHandoffResultIn(BaseModel):
    success: bool
    message: str = Field(min_length=1, max_length=500)
    external_listing_id: str | None = Field(default=None, max_length=120)
    listing_url: str | None = Field(default=None, max_length=500)


class IndirectChannelSettingsIn(BaseModel):
    interval_days: int = Field(ge=1, le=365)


class AmazonPublishIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    bullet_points: list[str] = Field(default_factory=list, max_length=8)
    price: float = Field(gt=0)
    quantity: int = Field(ge=0, le=999)
    condition: str = Field(min_length=1, max_length=60)
    images: list[str] = Field(min_length=1, max_length=12)
    sku: str | None = Field(default=None, max_length=80)


class GoogleMerchantPublishIn(BaseModel):
    images: list[str] = Field(default_factory=list, max_length=10)


async def _app_settings(db: AsyncSession) -> AppSettings:
    settings = (await db.execute(select(AppSettings).where(AppSettings.name == "default"))).scalar_one_or_none()
    if not settings:
        settings = AppSettings(name="default")
        db.add(settings)
        await db.flush()
    return settings


@router.get("/settings")
async def get_cross_listing_settings(db: AsyncSession = Depends(get_db)):
    settings = await _app_settings(db)
    return {"indirect_channel_recreate_interval_days": settings.indirect_channel_recreate_interval_days or 7}


@router.get("/amazon/status")
async def amazon_status():
    """Check the seller-authorized SP-API connection without exposing secrets."""
    client = AmazonSPAPI()
    if not client.configured:
        return {"connected": False, "configured": False, "message": "Amazon credentials are not configured on the API service."}
    try:
        result = await client.status()
        result["configured"] = True
        if not result["marketplace_found"]:
            result["connected"] = False
            result["message"] = "The seller is authorized, but the configured marketplace is not enabled for this account."
        return result
    except AmazonSPAPIError as exc:
        return {
            "connected": False,
            "configured": True,
            "environment": client.environment,
            "marketplace_id": client.marketplace_id,
            "message": f"{str(exc)} The production Amazon account or app authorization does not currently permit marketplace {client.marketplace_id}.",
            "status_code": exc.status_code,
        }


@router.get("/ebay/status")
async def ebay_listing_status(db: AsyncSession = Depends(get_db)):
    """Verify credentials for the actual listing target, not sourcing OAuth."""
    import httpx
    from app.config import get_settings
    from app.services.ebay_token_manager import get_valid_ebay_access_token
    environment = get_settings().ebay_listing_environment
    root = "https://api.sandbox.ebay.com" if environment == "sandbox" else "https://api.ebay.com"
    try:
        token = await get_valid_ebay_access_token(environment, db=db)
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(f"{root}/sell/inventory/v1/location", params={"limit": 1}, headers={"Authorization": f"Bearer {token}"})
        return {"connected": response.status_code == 200, "environment": environment,
                "message": f"eBay {environment} listing connection {'verified' if response.status_code == 200 else 'returned HTTP ' + str(response.status_code)}"}
    except (ValueError, httpx.HTTPError):
        return {"connected": False, "environment": environment, "message": f"eBay {environment} listing credentials could not be verified"}
@router.get("/google/status")
async def google_merchant_status():
    """Expose connection health without returning credentials or tokens."""
    return await GoogleMerchantAPI().verify_connection()


@router.post("/google/register-project")
async def register_google_merchant_project():
    """Perform Google's one-time project registration after account access is granted."""
    runtime = os.getenv("FLIPFLOP_RUNTIME_ENV", "development").strip().lower()
    if runtime not in {"development", "dev", "staging", "stage"}:
        raise HTTPException(409, "Run the initial Merchant Center project registration from DEV or STAGING.")
    client = GoogleMerchantAPI()
    if not client.account_id or not (client.key_json or client.key_file):
        raise HTTPException(503, "Configure GOOGLE_MERCHANT_ACCOUNT_ID and the service-account credentials first.")
    try:
        result = await client.register_gcp()
    except GoogleMerchantError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {
        "name": result.get("name"),
        "gcp_ids": result.get("gcpIds", []),
        "message": "Google Cloud project registration completed. Assign API Developer access to the service account in Merchant Center before checking the connection.",
    }


@router.post("/google/data-source")
async def create_google_merchant_data_source():
    """Create the primary API source after Google setup and registration."""
    runtime = os.getenv("FLIPFLOP_RUNTIME_ENV", "development").strip().lower()
    if runtime not in {"live", "production", "prod"}:
        raise HTTPException(409, "Merchant Center account changes are disabled outside LIVE mode.")
    client = GoogleMerchantAPI()
    if not client.account_id or not (client.key_json or client.key_file):
        raise HTTPException(503, "Configure GOOGLE_MERCHANT_ACCOUNT_ID and the service-account credentials first.")
    try:
        result = await client.create_primary_data_source()
    except GoogleMerchantError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {
        "name": result.get("name"),
        "data_source_id": result.get("dataSourceId"),
        "message": "Primary product data source created. Set GOOGLE_MERCHANT_DATA_SOURCE_ID on the API service to finish the connection.",
    }


@router.post("/google/publish/{build_id}")
async def publish_google_merchant(build_id: int, body: GoogleMerchantPublishIn, db: AsyncSession = Depends(get_db)):
    """Submit or replace one build's product input in Merchant Center."""
    runtime = os.getenv("FLIPFLOP_RUNTIME_ENV", "development").strip().lower()
    if runtime not in {"live", "production", "prod"}:
        raise HTTPException(409, "Merchant Center product writes are disabled outside LIVE mode.")
    build = await db.get(ManualBuild, build_id)
    if not build:
        raise HTTPException(404, "Build not found")
    if build.status == "sold" and build.ebay_listing_status != "active":
        raise HTTPException(409, "Sold builds cannot be submitted to Merchant Center.")
    if not build.storefront_product_id:
        raise HTTPException(409, "Publish the FlipFlop.shop product first so Google has a live product page to link to.")
    product = await db.get(Product, build.storefront_product_id)
    if not product or product.status != ProductStatus.LISTED:
        raise HTTPException(409, "The FlipFlop.shop product must be live and available before publishing to Google Shopping.")

    client = GoogleMerchantAPI()
    if not client.configured:
        raise HTTPException(503, "Google Merchant Center account, API data source, and service-account credentials are not fully configured.")
    if not client.enabled_for_writes:
        raise HTTPException(503, "Google Merchant product writes are disabled for this runtime.")
    row = (await db.execute(
        select(ChannelListing)
        .where(ChannelListing.manual_build_id == build_id, ChannelListing.channel == "google_shopping")
        .order_by(ChannelListing.created_at.desc())
    )).scalars().first()
    if not row:
        row = ChannelListing(manual_build_id=build_id, channel="google_shopping", status="publishing")
        db.add(row)
        await db.flush()
    row.status = "publishing"
    try:
        submission = await client.upsert_build(
            build,
            body.images or None,
            storefront_product=product,
        )
        row.external_listing_id = submission.offer_id
        row.listing_url = submission.product_url
        row.status = "published"
        row.published_at = row.published_at or datetime.utcnow()
        row.withdrawn_at = None
        row.last_recreate_status = "success"
        row.last_recreate_message = "Submitted to Merchant Center; Google eligibility and visibility are still processing."
        row.last_recreate_at = datetime.utcnow()
        db.add(ListingPublishEvent(
            channel_listing_id=row.id,
            event_type="google_product_submitted",
            message=row.last_recreate_message,
            event_metadata={
                "offer_id": submission.offer_id,
                "input_name": submission.input_name,
                "listing_url": submission.product_url,
                "payload_hash": submission.payload_hash,
                "selected_images": submission.selected_images,
                "google_response_name": submission.response.get("name"),
            },
        ))
        await db.commit()
        return {
            "success": True,
            "status": "published",
            "external_id": submission.offer_id,
            "listing_url": submission.product_url,
            "message": row.last_recreate_message,
        }
    except GoogleMerchantError as exc:
        row.status = "failed"
        row.last_recreate_status = "failed"
        row.last_recreate_message = str(exc)[:500]
        row.last_recreate_at = datetime.utcnow()
        db.add(ListingPublishEvent(
            channel_listing_id=row.id,
            event_type="google_product_submit_failed",
            message=row.last_recreate_message,
            event_metadata={"status_code": exc.status_code},
        ))
        await db.commit()
        raise HTTPException(502, {"message": str(exc), "status_code": exc.status_code}) from exc


@router.post("/amazon/publish/{build_id}")
async def publish_amazon(build_id: int, body: AmazonPublishIn, db: AsyncSession = Depends(get_db)):
    """Create/update the Amazon listing for a reviewed canonical build."""
    runtime = os.getenv("FLIPFLOP_RUNTIME_ENV", "development").strip().lower()
    if runtime not in {"live", "production", "prod"}:
        raise HTTPException(
            status_code=409,
            detail="Amazon listing writes are disabled outside LIVE mode; production catalogue reads remain available.",
        )
    build = await db.get(ManualBuild, build_id)
    if not build:
        raise HTTPException(status_code=404, detail="Build not found")
    if (build.status == "sold" and build.ebay_listing_status != "active") or body.quantity == 0:
        raise HTTPException(status_code=409, detail="Sold or zero-quantity builds cannot be listed on Amazon")

    sku = body.sku or f"FF-BUILD-{build_id}"
    client = AmazonSPAPI()
    if not client.configured:
        raise HTTPException(status_code=503, detail="Amazon SP-API is not configured on the API service")
    channel_listing = (await db.execute(
        select(ChannelListing)
        .where(ChannelListing.manual_build_id == build_id, ChannelListing.channel == "amazon")
        .order_by(ChannelListing.created_at.desc())
    )).scalars().first()
    if not channel_listing:
        channel_listing = ChannelListing(manual_build_id=build_id, channel="amazon", status="publishing")
        db.add(channel_listing)
        await db.flush()

    try:
        result = await client.upsert_listing(
            sku=sku,
            title=body.title,
            description=body.description,
            bullet_points=body.bullet_points,
            price=body.price,
            quantity=body.quantity,
            condition=body.condition,
            images=body.images,
        )
        # PUT listings returns submission status/issues, not reliably the
        # customer-facing ASIN. Read the item back after an accepted submit so
        # the admin can link to the real Amazon product page.
        if str(result.get("status", "")).upper() in {"ACCEPTED", "VALID"}:
            try:
                result["listing_item"] = await client.get_listing(sku=sku)
            except AmazonSPAPIError:
                # Publishing succeeded even if the follow-up read is delayed.
                # Preserve the accepted response and leave the URL unset.
                pass
        issues = result.get("issues") or []
        accepted = str(result.get("status", "")).upper() in {"ACCEPTED", "VALID"} and not issues
        live = accepted and any("BUYABLE" in (item.get("status") or [])
            for item in (result.get("listing_item") or {}).get("summaries", []) if isinstance(item, dict))
        channel_listing.status = "published" if live else "submitted" if accepted else "failed"
        channel_listing.external_listing_id = sku
        channel_listing.published_at = datetime.utcnow() if live else None
        if live:
            settings = await _app_settings(db)
            channel_listing.recreate_enabled = settings.relist_enabled_default
            channel_listing.recreate_interval_days = settings.relist_interval_days or 7
            channel_listing.next_recreate_at = (
                channel_listing.published_at
                + timedelta(days=channel_listing.recreate_interval_days)
                if channel_listing.recreate_enabled
                else None
            )
        message = "Amazon confirmed the listing is buyable." if live else "Amazon accepted the submission; live availability is not yet confirmed." if accepted else "Amazon returned listing requirements or validation issues."
        db.add(ListingPublishEvent(channel_listing_id=channel_listing.id, event_type="published" if live else "submitted" if accepted else "publish_failed", message=message, event_metadata={"sku": sku, "response": result}))
        await db.commit()
        asin = _amazon_asin(result)
        listing_url = f"https://www.amazon.co.uk/dp/{asin}" if live and asin else None
        channel_listing.listing_url = listing_url
        await db.commit()
        return {"success": accepted, "status": channel_listing.status, "sku": sku, "asin": asin, "listing_url": listing_url, "response": result, "message": message}
    except AmazonSPAPIError as exc:
        channel_listing.status = "failed"
        channel_listing.last_recreate_status = "failed"
        channel_listing.last_recreate_message = str(exc)[:500]
        db.add(ListingPublishEvent(channel_listing_id=channel_listing.id, event_type="publish_failed", message=str(exc)[:500], event_metadata={"sku": sku, "details": exc.details}))
        await db.commit()
        raise HTTPException(status_code=502, detail={"message": str(exc), "details": exc.details})


@router.put("/settings")
async def save_cross_listing_settings(body: IndirectChannelSettingsIn, db: AsyncSession = Depends(get_db)):
    settings = await _app_settings(db)
    settings.indirect_channel_recreate_interval_days = body.interval_days
    rows = (await db.execute(select(ChannelListing).where(ChannelListing.channel.in_(INDIRECT_CHANNELS)))).scalars().all()
    now = datetime.utcnow()
    for row in rows:
        row.recreate_interval_days = body.interval_days
        if row.recreate_enabled:
            row.next_recreate_at = now + timedelta(days=body.interval_days)
    await db.commit()
    return {"indirect_channel_recreate_interval_days": body.interval_days}


@router.get("/schedules")
async def list_schedules(build_id: int | None = Query(None), db: AsyncSession = Depends(get_db)):
    query = select(ChannelListing).order_by(ChannelListing.channel, ChannelListing.updated_at.desc(), ChannelListing.id.desc())
    if build_id is not None:
        query = query.where(ChannelListing.manual_build_id == build_id)
    rows = (await db.execute(query)).scalars().all()
    return [_schedule(row) for row in rows]


@router.put("/schedules")
async def save_schedule(body: RecreateScheduleIn, db: AsyncSession = Depends(get_db)):
    settings = await _app_settings(db)
    interval_days = settings.relist_interval_days or body.interval_days or 7
    if body.channel == "google_shopping":
        raise HTTPException(status_code=409, detail="Google product inputs are maintained by Merchant Center sync and do not use marketplace relisting.")
    build = await db.get(ManualBuild, body.build_id)
    if not build:
        raise HTTPException(status_code=404, detail="Build not found")
    if build.status == "sold" or build.is_archived:
        raise HTTPException(status_code=409, detail="Sold or archived builds cannot be scheduled for relisting")
    row = (await db.execute(select(ChannelListing).where(ChannelListing.manual_build_id == body.build_id, ChannelListing.channel == body.channel).order_by(ChannelListing.created_at.desc()))).scalars().first()
    if not row:
        if body.channel in {"ebay", "ebay_uk"} and build.ebay_listing_id and build.ebay_listing_status in {"active", "ended"}:
            row = ChannelListing(manual_build_id=body.build_id, channel=body.channel,
                status="published" if build.ebay_listing_status == "active" else "ended",
                external_listing_id=str(build.ebay_listing_id), listing_url=build.ebay_listing_url,
                published_at=build.listed_at or build.updated_at or datetime.utcnow())
        elif body.channel in {"storefront", "flipflop_shop"} and build.storefront_product_id:
            product = await db.get(Product, build.storefront_product_id)
            if not product or product.status != ProductStatus.LISTED:
                raise HTTPException(status_code=409, detail="The storefront product is not currently listed.")
            row = ChannelListing(manual_build_id=body.build_id, channel=body.channel, status="published",
                external_listing_id=str(product.id), listing_url=f"https://theflipflop.shop/ready-to-ship/{product.id}",
                published_at=product.created_at or build.listed_at or datetime.utcnow())
        else:
            raise HTTPException(status_code=409, detail="Only a channel with a confirmed listing can be scheduled for relisting.")
        db.add(row)
    if row.status not in {"published", "ended", "withdrawn", "submitted"}:
        raise HTTPException(status_code=409, detail="Only a channel with a confirmed listing can be scheduled for relisting.")
    row.recreate_enabled = body.enabled
    row.recreate_interval_days = interval_days
    if row.published_at is None:
        row.published_at = row.updated_at or build.listed_at or datetime.utcnow()
    row.next_recreate_at = (
        row.published_at + timedelta(days=interval_days) if body.enabled else None
    )
    row.last_recreate_status = "scheduled" if body.enabled else "paused"
    row.last_recreate_message = f"Recreate every {interval_days} day(s)."
    if body.channel in {"ebay", "ebay_uk"}:
        build.relist_enabled = body.enabled
        build.next_recreate_at = row.next_recreate_at
    await db.commit()
    await db.refresh(row)
    return _schedule(row)


@router.get("/actions")
async def list_actions(build_id: int | None = Query(None), limit: int = Query(100, ge=1, le=500), db: AsyncSession = Depends(get_db)):
    query = select(ListingPublishEvent, ChannelListing.channel, ChannelListing.manual_build_id).join(ChannelListing, ChannelListing.id == ListingPublishEvent.channel_listing_id).order_by(ListingPublishEvent.created_at.desc()).limit(limit)
    if build_id is not None:
        query = query.where(ChannelListing.manual_build_id == build_id)
    rows = (await db.execute(query)).all()
    return [{"id": event.id, "build_id": row_build_id, "channel": channel, "event_type": event.event_type, "message": event.message, "metadata": event.event_metadata, "created_at": event.created_at.isoformat() if event.created_at else None} for event, channel, row_build_id in rows]


@router.post("/actions/{event_id}/codex-result")
async def record_codex_result(event_id: int, body: CodexHandoffResultIn, db: AsyncSession = Depends(get_db)):
    if body.success:
        raise HTTPException(409, "Complete the leased Chrome job with verified vendor ID, URL and browser evidence instead")
    event = await db.get(ListingPublishEvent, event_id)
    if not event or event.event_type != "recreate_handoff_required":
        raise HTTPException(status_code=404, detail="Codex relisting handoff not found")
    row = await db.get(ChannelListing, event.channel_listing_id)
    if not row:
        raise HTTPException(status_code=404, detail="Channel listing not found")
    now = datetime.utcnow()
    if body.success:
        row.last_recreate_at = now
    row.last_recreate_status = "success" if body.success else "failed"
    row.last_recreate_message = body.message
    if body.success:
        row.status = "published"
    if body.success:
        row.external_listing_id = body.external_listing_id
        row.published_at = now
        row.withdrawn_at = None
        row.next_recreate_at = now + timedelta(days=row.recreate_interval_days or 7) if row.recreate_enabled else None
    db.add(ListingPublishEvent(
        channel_listing_id=row.id,
        event_type="recreate_created" if body.success else "recreate_failed",
        message=body.message,
        event_metadata={"build_id": row.manual_build_id, "channel": row.channel, "external_id": body.external_listing_id, "listing_url": body.listing_url, "via": "codex_browser_assist", "at": now.isoformat()},
    ))
    await db.commit()
    await emit_alert(
        code="cross_listing_recreated" if body.success else "cross_listing_recreate_failed",
        source=row.channel,
        severity="info" if body.success else "critical",
        message=f"Codex relisting {'completed' if body.success else 'failed'} for Build {row.manual_build_id} on {row.channel}: {body.message}",
        link_url="/cross-listing",
    )
    return {"ok": True, "schedule": _schedule(row)}


def _schedule(row: ChannelListing) -> dict:
    return {"id": row.id, "build_id": row.manual_build_id, "channel": row.channel, "status": row.status,
            "external_listing_id": row.external_listing_id,
            "listing_url": row.listing_url,
            "published_at": row.published_at.isoformat() if row.published_at else None,
            "withdrawn_at": row.withdrawn_at.isoformat() if row.withdrawn_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "recreate_enabled": row.recreate_enabled, "interval_days": row.recreate_interval_days,
            "next_recreate_at": row.next_recreate_at.isoformat() if row.next_recreate_at else None,
            "last_recreate_at": row.last_recreate_at.isoformat() if row.last_recreate_at else None,
            "recreate_count": row.recreate_count, "last_recreate_status": row.last_recreate_status,
            "last_recreate_message": row.last_recreate_message}


def _amazon_asin(payload: dict) -> str | None:
    """Extract an ASIN from the flexible Listings Items response shape."""
    candidates: list[object] = []
    candidates.extend(payload.get("identifiers") or [])
    candidates.extend((payload.get("listing_item") or {}).get("identifiers") or [])
    candidates.extend((payload.get("summaries") or []))
    candidates.extend((payload.get("listing_item") or {}).get("summaries") or [])
    for item in candidates:
        if not isinstance(item, dict):
            continue
        for key in ("asin", "ASIN", "asin1"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        for identifier in item.get("identifiers") or []:
            if isinstance(identifier, dict) and str(identifier.get("identifierType", "")).upper() == "ASIN":
                value = identifier.get("identifier")
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return None

