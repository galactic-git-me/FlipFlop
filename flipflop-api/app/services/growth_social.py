"""Social post lifecycle for the Growth Engine Marketing MVP."""
from __future__ import annotations

from datetime import datetime, timedelta
import secrets
from urllib.parse import urlencode, urlparse, urlunparse, parse_qsl

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.growth import (
    ApprovalRequest,
    AnalyticsEvent,
    ConnectorExecution,
    ContentAsset,
    GrowthAuditEvent,
    GrowthDispatchControl,
    PerformanceSnapshot,
    SocialAccount,
    SocialPost,
    SocialPostRevision,
    SocialPublication,
    TrackingLink,
)
from app.services.growth_connectors import (
    LIVE_PUBLISHER_PLATFORMS,
    PLATFORM_CAPS,
    character_limit,
)
from app.services.growth_release import FeatureNotEnabled, get_active_release, require_capability
from app.services import social_platforms

VALID_TRANSITIONS = {
    "draft": {"review", "validation_failed"},
    "validation_failed": {"draft", "review"},
    "review": {"approved", "rejected", "draft"},
    "approved": {"scheduled", "publishing", "draft"},
    "scheduled": {"publishing", "cancelled", "draft"},
    "publishing": {"published", "needs_attention", "timed_out"},
    "published": {"reconciled"},
    "rejected": {"draft"},
    "cancelled": {"draft"},
    "timed_out": {"needs_attention", "cancelled"},
    "needs_attention": {"publishing", "cancelled", "draft"},
    "reconciled": set(),
}

DEFAULT_ACCOUNTS = (
    ("facebook", "FlipFlop Facebook", "@theflipflop"),
    ("instagram", "FlipFlop Instagram", "@theflipflop.shop"),
    ("x", "FlipFlop on X", "@theflipflop"),
)

# Campaign creative already prepared and reviewed in the repository. These URLs
# are served by the API's existing read-only /api/builds static mount.
PROMETHEUS_CAMPAIGN_ASSETS = (
    {
        "kind": "image",
        "title": "Prometheus Black Friday · Meta feed",
        "url": "/api/builds/002/social-ad/platform-previews/assets/meta-feed-1080x1350.png",
        "alt_text": "FlipFlop Prometheus gaming PC Black Friday portrait advert",
        "provenance": "User-requested Prometheus campaign creative; builds/002/social-ad/platform-previews/assets/meta-feed-1080x1350.png",
    },
    {
        "kind": "image",
        "title": "Prometheus Black Friday · X feed",
        "url": "/api/builds/002/social-ad/platform-previews/assets/x-feed-1200x628.png",
        "alt_text": "FlipFlop Prometheus gaming PC Black Friday wide advert",
        "provenance": "User-requested Prometheus campaign creative; builds/002/social-ad/platform-previews/assets/x-feed-1200x628.png",
    },
    {
        "kind": "video",
        "title": "Prometheus Black Friday · vertical showcase",
        "url": "/api/builds/002/social-ad/platform-previews/assets/vertical-1080x1920.mp4",
        "alt_text": "Animated vertical showcase of the Prometheus gaming PC",
        "provenance": "User-requested Prometheus campaign creative; builds/002/social-ad/platform-previews/assets/vertical-1080x1920.mp4",
    },
)


def _now() -> datetime:
    return datetime.utcnow()


async def get_dispatch_control(db: AsyncSession, *, lock: bool = False) -> GrowthDispatchControl:
    statement = select(GrowthDispatchControl).where(GrowthDispatchControl.id == 1)
    if lock:
        statement = statement.with_for_update()
    control = (await db.execute(statement)).scalar_one_or_none()
    if control is None:
        control = GrowthDispatchControl(
            id=1,
            is_paused=True,
            reason="Publishing remains paused until a live provider is verified",
            updated_by="system",
        )
        db.add(control)
        await db.flush()
    return control


async def set_dispatch_pause(db: AsyncSession, *, paused: bool, actor: str, reason: str = "") -> GrowthDispatchControl:
    control = await get_dispatch_control(db, lock=True)
    control.is_paused = paused
    control.reason = reason.strip()[:500] if paused else ""
    control.updated_by = actor
    control.updated_at = _now()
    await audit(db, "publishing.paused" if paused else "publishing.resumed", actor, "dispatch_control", 1, {"reason": control.reason})
    return control


async def audit(db: AsyncSession, action: str, actor: str, subject_type: str, subject_id, detail: dict | None = None):
    db.add(
        GrowthAuditEvent(
            actor=actor,
            action=action,
            subject_type=subject_type,
            subject_id=str(subject_id),
            detail=detail or {},
        )
    )


async def ensure_seed(db: AsyncSession) -> None:
    await get_active_release(db)
    existing = (await db.execute(select(SocialAccount))).scalars().all()
    if not existing:
        for platform, name, handle in DEFAULT_ACCOUNTS:
            db.add(
                SocialAccount(
                    platform=platform,
                    display_name=name,
                    handle=handle,
                    status="not_configured",
                    capability=PLATFORM_CAPS.get(platform, "fixture"),
                    health="not_configured",
                    last_checked_at=_now(),
                )
            )
    assets = (await db.execute(select(ContentAsset))).scalars().all()
    if not assets:
        db.add(
            ContentAsset(
                kind="image",
                title="FlipFlop cube mark",
                url="/pics/flipflop-glow-transparent.png",
                alt_text="FlipFlop glowing cube logo on a dark background",
                approved=True,
                provenance="Owned FlipFlop brand asset",
            )
        )
    existing_urls = {asset.url for asset in assets}
    for asset in PROMETHEUS_CAMPAIGN_ASSETS:
        if asset["url"] not in existing_urls:
            db.add(ContentAsset(**asset, approved=True))
    await db.flush()


async def list_accounts(db: AsyncSession) -> list[dict]:
    rows = (await db.execute(select(SocialAccount).order_by(SocialAccount.platform))).scalars().all()
    return [serialize_account(row) for row in rows]


async def list_assets(db: AsyncSession) -> list[dict]:
    rows = (await db.execute(select(ContentAsset).order_by(ContentAsset.created_at.desc()))).scalars().all()
    return [serialize_asset(row) for row in rows]


async def create_build_launch_drafts(db: AsyncSession, product, *, build_id: int) -> list[SocialPost]:
    """Create idempotent, approval-required drafts for a newly listed build."""
    from app.models.product import Product, ProductStatus, ProductType

    product = (await db.execute(select(Product).where(Product.id == product.id).with_for_update())).scalar_one_or_none()
    if product is None:
        return []

    if product.product_type != ProductType.PREBUILT or product.status != ProductStatus.LISTED:
        return []
    if not product.title or not product.price or product.price <= 0 or not product.hero_photo_url:
        return []
    release = await get_active_release(db)
    if "social_publishing" not in (release.enabled_capabilities or []):
        return []
    await ensure_seed(db)

    image = (await db.execute(select(ContentAsset).where(ContentAsset.url == product.hero_photo_url).limit(1))).scalar_one_or_none()
    if image is None:
        image = ContentAsset(
            kind="image",
            title=f"{product.title} storefront hero",
            url=product.hero_photo_url,
            alt_text=f"{product.title} PC build",
            approved=False,
            provenance=f"Existing public Ready-to-Ship listing, product {product.id}; proposed for social use and awaiting operator approval",
        )
        db.add(image)
        await db.flush()

    product_url = f"https://www.theflipflop.shop/ready-to-ship/{product.id}"
    launch_revision = (product.updated_at or product.created_at or _now()).strftime("%Y%m%d%H%M%S%f")
    source_ref = f"build-launch:build:{build_id}:product:{product.id}:revision:{launch_revision}"
    existing_rows = (await db.execute(select(SocialPost.platforms).where(SocialPost.source_ref == source_ref))).scalars().all()
    existing_platforms = {platform for platforms in existing_rows for platform in (platforms or [])}
    created: list[SocialPost] = []
    for platform in ("facebook", "instagram"):
        if platform in existing_platforms or platform not in (release.enabled_channels or []):
            continue
        copy = f"Meet {product.title}. Available now for £{product.price:,.2f} at FlipFlop. View the full specification and current availability: {product_url}"
        created.append(await create_post(db, {
            "platforms": [platform],
            "source_type": "build",
            "source_ref": source_ref,
            "copy": copy,
            "platform_variants": {platform: copy},
            "media_asset_ids": [image.id],
            "link_url": product_url,
            "tracking_campaign": f"build-launch-{build_id}-{launch_revision}",
            "tracking_content": f"build-{build_id}-product-{product.id}-{launch_revision}-{platform}",
        }, actor="growth_event"))
    return created


def serialize_account(row: SocialAccount) -> dict:
    status = "not_configured" if row.capability == "fixture" and row.status == "connected" else row.status
    return {
        "id": row.id,
        "platform": row.platform,
        "display_name": row.display_name,
        "handle": row.handle,
        "status": status,
        "capability": row.capability,
        "is_connected": bool(row.provider_account_id and row.access_token),
        "live_adapter_available": row.platform in LIVE_PUBLISHER_PLATFORMS,
        "health": row.health,
        "health_detail": row.health_detail,
        "last_checked_at": row.last_checked_at.isoformat() if row.last_checked_at else None,
        "publish_mode": (
            "Development fixture only; no external publication"
            if row.capability == "fixture"
            else "Assisted publication"
            if row.capability == "assisted"
            else "Analytics-only"
            if row.capability == "analytics_only"
            else "Live API publisher available"
            if row.platform in LIVE_PUBLISHER_PLATFORMS
            else "No live publisher adapter registered"
        ),
    }


def serialize_asset(row: ContentAsset) -> dict:
    from app.services.channel_images import cached_variant_url
    return {
        "id": row.id,
        "kind": row.kind,
        "title": row.title,
        "url": cached_variant_url(row.url, "social") or row.url,
        "original_url": row.url,
        "alt_text": row.alt_text,
        "approved": row.approved,
        "provenance": row.provenance,
    }


def serialize_revision(row: SocialPostRevision) -> dict:
    return {
        "id": row.id,
        "post_id": row.post_id,
        "version": row.version,
        "copy": row.copy,
        "platform_variants": row.platform_variants or {},
        "media_asset_ids": row.media_asset_ids or [],
        "link_url": row.link_url,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def serialize_post(post: SocialPost, revision: SocialPostRevision | None = None, extras: dict | None = None) -> dict:
    payload = {
        "id": post.id,
        "status": post.status,
        "platforms": post.platforms or [],
        "source_type": post.source_type,
        "source_ref": post.source_ref,
        "author": post.author,
        "scheduled_for": post.scheduled_for.isoformat() if post.scheduled_for else None,
        "published_at": post.published_at.isoformat() if post.published_at else None,
        "tracking_link_id": post.tracking_link_id,
        "needs_attention": post.needs_attention,
        "created_at": post.created_at.isoformat() if post.created_at else None,
        "revision": serialize_revision(revision) if revision else None,
    }
    if extras:
        payload.update(extras)
    return payload


async def latest_revision(db: AsyncSession, post_id: int) -> SocialPostRevision | None:
    return (
        await db.execute(
            select(SocialPostRevision)
            .where(SocialPostRevision.post_id == post_id)
            .order_by(SocialPostRevision.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def validate_revision(platforms: list[str], revision: SocialPostRevision, assets: list[ContentAsset]) -> list[str]:
    errors: list[str] = []
    if not platforms:
        errors.append("Select at least one destination platform")
    variants = revision.platform_variants or {}
    for platform in platforms:
        copy = (variants.get(platform) or revision.copy or "").strip()
        if not copy:
            errors.append(f"{platform} copy is required")
        elif len(copy) > character_limit(platform):
            errors.append(f"{platform} copy exceeds {character_limit(platform)} characters")
    asset_map = {asset.id: asset for asset in assets}
    for asset_id in revision.media_asset_ids or []:
        asset = asset_map.get(int(asset_id))
        if asset is None:
            errors.append(f"Media asset {asset_id} was not found")
            continue
        if not asset.approved:
            errors.append(f"{asset.title} is not an approved media asset")
        if asset.kind == "image" and not (asset.alt_text or "").strip():
            errors.append(f"{asset.title} needs alternative text")
    return errors


async def _assets_for(db: AsyncSession, ids: list) -> list[ContentAsset]:
    if not ids:
        return []
    rows = (await db.execute(select(ContentAsset).where(ContentAsset.id.in_([int(i) for i in ids])))).scalars().all()
    return list(rows)


async def create_post(db: AsyncSession, payload: dict, actor: str = "owner") -> SocialPost:
    release = await get_active_release(db)
    require_capability(release, "social_publishing")
    await ensure_seed(db)
    post = SocialPost(
        status="draft",
        platforms=payload.get("platforms") or [],
        source_type=payload.get("source_type") or "manual",
        source_ref=payload.get("source_ref") or "",
        author=actor,
        scheduled_for=_parse_dt(payload.get("scheduled_for")),
    )
    db.add(post)
    await db.flush()
    revision = SocialPostRevision(
        post_id=post.id,
        version=1,
        copy=payload.get("copy") or "",
        platform_variants=payload.get("platform_variants") or {},
        media_asset_ids=payload.get("media_asset_ids") or [],
        link_url=payload.get("link_url") or "",
        created_by=actor,
    )
    db.add(revision)
    await db.flush()
    if payload.get("link_url"):
        link = await create_tracking_link(
            db,
            destination_url=payload["link_url"],
            campaign=str(payload.get("tracking_campaign") or f"social-post-{post.id}"),
            content=str(payload.get("tracking_content") or post.id),
        )
        post.tracking_link_id = link.id
        revision.link_url = tracked_url(link)
    await audit(db, "post.created", actor, "social_post", post.id)
    return post


async def revise_post(db: AsyncSession, post: SocialPost, payload: dict, actor: str = "owner") -> SocialPost:
    current = await latest_revision(db, post.id)
    version = (current.version if current else 0) + 1
    revision = SocialPostRevision(
        post_id=post.id,
        version=version,
        copy=payload.get("copy", current.copy if current else ""),
        platform_variants=payload.get("platform_variants", current.platform_variants if current else {}),
        media_asset_ids=payload.get("media_asset_ids", current.media_asset_ids if current else []),
        link_url=payload.get("link_url", current.link_url if current else ""),
        created_by=actor,
    )
    db.add(revision)
    if payload.get("platforms") is not None:
        post.platforms = payload["platforms"]
    if payload.get("scheduled_for") is not None:
        post.scheduled_for = _parse_dt(payload.get("scheduled_for"))
    if post.status in {"approved", "scheduled", "review"}:
        post.status = "draft"
        await _expire_approvals(db, post.id, "revision_invalidated_approval")
    post.updated_at = _now()
    await audit(db, "post.revised", actor, "social_post", post.id, {"version": version})
    return post


async def submit_for_review(db: AsyncSession, post: SocialPost, actor: str = "owner") -> SocialPost:
    release = await get_active_release(db)
    require_capability(release, "approvals")
    revision = await latest_revision(db, post.id)
    if not revision:
        raise ValueError("Post has no revision")
    assets = await _assets_for(db, revision.media_asset_ids or [])
    errors = validate_revision(post.platforms or [], revision, assets)
    if errors:
        post.status = "validation_failed"
        post.needs_attention = "; ".join(errors)
        await audit(db, "post.validation_failed", actor, "social_post", post.id, {"errors": errors})
        return post
    post.status = "review"
    post.needs_attention = ""
    hours = release.approval_validity_hours or 24
    db.add(
        ApprovalRequest(
            subject_type="social_post",
            subject_id=post.id,
            revision_id=revision.id,
            action="publish",
            status="pending",
            requested_by=actor,
            expires_at=_now() + timedelta(hours=hours),
        )
    )
    await audit(db, "post.submitted", actor, "social_post", post.id, {"revision_id": revision.id})
    return post


async def decide_approval(
    db: AsyncSession,
    post: SocialPost,
    *,
    approve: bool,
    actor: str,
    reason: str = "",
) -> SocialPost:
    release = await get_active_release(db)
    revision = await latest_revision(db, post.id)
    request = await _open_approval(db, post.id)
    if request is None:
        raise ValueError("No pending approval")
    if release.separation_of_duties and actor == request.requested_by:
        raise PermissionError("Author cannot approve their own post while separation of duties is enabled")
    if request.expires_at and request.expires_at < _now():
        request.status = "expired"
        post.status = "draft"
        await audit(db, "approval.expired", actor, "social_post", post.id)
        return post
    request.status = "approved" if approve else "rejected"
    request.decided_by = actor
    request.reason = reason
    request.decided_at = _now()
    post.status = "approved" if approve else "rejected"
    await audit(
        db,
        "post.approved" if approve else "post.rejected",
        actor,
        "social_post",
        post.id,
        {"revision_id": revision.id if revision else None, "reason": reason},
    )
    return post


async def schedule_or_publish(db: AsyncSession, post: SocialPost, actor: str = "owner") -> SocialPost:
    if post.status != "approved":
        raise ValueError("Post must be approved before scheduling or publishing")
    if post.scheduled_for and post.scheduled_for > _now():
        post.status = "scheduled"
        await audit(db, "post.scheduled", actor, "social_post", post.id, {"scheduled_for": post.scheduled_for.isoformat()})
        return post
    return await publish_post(db, post, actor=actor)


async def publish_post(db: AsyncSession, post: SocialPost, actor: str = "system") -> SocialPost:
    release = await get_active_release(db)
    require_capability(release, "social_publishing")
    # A confirmed publication is a successful idempotent retry, not an invalid
    # state transition. Never create another provider action for it.
    if post.status == "published":
        return post
    if post.status not in {"approved", "scheduled", "needs_attention", "publishing"}:
        raise ValueError("Post is not ready to publish")
    control = await get_dispatch_control(db, lock=True)
    if control.is_paused:
        post.needs_attention = control.reason or "Publishing is paused"
        await audit(db, "post.dispatch_blocked", actor, "social_post", post.id, {"reason": post.needs_attention})
        return post
    revision = await latest_revision(db, post.id)
    if not revision:
        raise ValueError("Post has no revision")
    from app.services.channel_images import prepare_channel_urls
    assets = await _assets_for(db, revision.media_asset_ids or [])
    if len(assets) != len(revision.media_asset_ids or []):
        raise ValueError("One or more approved media assets are no longer available")
    media_items: list[dict] = []
    for asset in assets:
        if asset.kind == "image" and (post.source_type in {"build", "manual_build", "product", "ready_to_ship"}
                                     or "/api/builds/" in asset.url or "/api/uploads/manual_builds/" in asset.url):
            urls = await prepare_channel_urls([asset.url], "social")
            media_items.append({"kind": "image", "url": urls[0], "alt_text": asset.alt_text})
        elif asset.kind in {"image", "video"}:
            media_items.append(
                {"kind": asset.kind, "url": social_platforms.public_media_url(asset.url), "alt_text": asset.alt_text}
            )
        else:
            raise ValueError(f"{asset.title} is not a publishable image or video")
    media_urls = [item["url"] for item in media_items]
    link_url = revision.link_url
    if post.tracking_link_id:
        tracking_link = await db.get(TrackingLink, post.tracking_link_id)
        if tracking_link is not None:
            link_url = tracked_url(tracking_link)
    post.status = "publishing"
    accounts = (
        await db.execute(select(SocialAccount).where(SocialAccount.platform.in_(post.platforms or [])))
    ).scalars().all()
    account_by_platform: dict[str, list[SocialAccount]] = {}
    for row in accounts:
        if row.status == "connected":
            account_by_platform.setdefault(row.platform, []).append(row)
    any_failed = False
    any_unknown = False
    failure_messages: list[str] = []
    for platform in post.platforms or []:
        connected_accounts = account_by_platform.get(platform, [])
        if not connected_accounts:
            any_failed = True
            failure_messages.append(f"{platform} account is not connected for publishing")
            continue
        if len(connected_accounts) != 1:
            any_failed = True
            failure_messages.append(f"Select exactly one connected {platform} account before publishing")
            continue
        account = connected_accounts[0]
        if account.capability == "assisted":
            any_failed = True
            failure_messages.append(f"{platform} requires assisted publication")
            continue
        if account.capability == "analytics_only":
            any_failed = True
            failure_messages.append(f"{platform} is configured for analytics only")
            continue
        key = f"post:{post.id}:rev:{revision.id}:{platform}"
        existing = (
            await db.execute(select(SocialPublication).where(SocialPublication.idempotency_key == key))
        ).scalar_one_or_none()
        if existing and existing.status == "published":
            continue
        if existing and existing.status in {"timed_out", "unknown", "publishing"}:
            any_unknown = True
            continue
        copy = (revision.platform_variants or {}).get(platform) or revision.copy
        if account.capability == "fixture":
            result = {
                "status": "simulated",
                "provider_post_id": "",
                "error": "Fixture adapter only; no external publication occurred",
                "confirmed_at": None,
            }
        elif account.capability == "full_api" and platform in LIVE_PUBLISHER_PLATFORMS:
            publication = existing or SocialPublication(
                post_id=post.id,
                revision_id=revision.id,
                account_id=account.id,
                platform=platform,
                idempotency_key=key,
            )
            publication.status = "publishing"
            publication.error = ""
            publication.attempted_at = _now()
            if existing is None:
                db.add(publication)
            await db.flush()
            await db.commit()
            try:
                result = await social_platforms.publish_live(
                    account,
                    copy=copy,
                    link_url=link_url,
                    media=media_items,
                )
            except social_platforms.SocialProviderError as exc:
                result = {
                    "status": "unknown" if exc.outcome_unknown else "failed",
                    "provider_post_id": "",
                    "error": str(exc),
                    "confirmed_at": None,
                }
        else:
            result = {
                "status": "failed",
                "provider_post_id": "",
                "error": "No live publisher adapter is registered for this platform",
                "confirmed_at": None,
            }
        if not (account.capability == "full_api" and platform in LIVE_PUBLISHER_PLATFORMS):
            publication = existing or SocialPublication(
                post_id=post.id,
                revision_id=revision.id,
                account_id=account.id,
                platform=platform,
                idempotency_key=key,
            )
        publication.status = result["status"]
        publication.provider_post_id = result["provider_post_id"]
        publication.error = result["error"]
        publication.attempted_at = _now()
        if result["status"] == "published":
            publication.confirmed_at = _now()
            metrics = result.get("metrics")
            if isinstance(metrics, dict) and metrics:
                db.add(PerformanceSnapshot(
                    subject_type="post",
                    subject_id=str(post.id),
                    provider=platform,
                    metrics=metrics,
                    retrieved_at=_now(),
                    freshness_seconds=0,
                    source_record=result["provider_post_id"],
                ))
        elif result["status"] == "unknown":
            any_unknown = True
            failure_messages.append(result["error"] or f"{platform} publication result is unknown")
        else:
            any_failed = True
            if result["error"]:
                failure_messages.append(result["error"])
        if existing is None:
            db.add(publication)
        db.add(
            ConnectorExecution(
                connector=platform,
                action="publish",
                idempotency_key=key,
                status=publication.status,
                request_payload={"copy": copy, "account_id": account.id, "media_urls": media_urls},
                response_payload=result,
            )
        )
    if any_unknown:
        post.status = "timed_out"
        post.needs_attention = "Provider result is unknown — reconcile before retrying"
    elif any_failed:
        post.status = "needs_attention"
        post.needs_attention = "; ".join(failure_messages) or "One or more platforms failed to publish"
    else:
        post.status = "published"
        post.published_at = _now()
        post.needs_attention = ""
    await audit(db, f"post.{post.status}", actor, "social_post", post.id, {"status": post.status})
    return post


async def publish_due_posts(db: AsyncSession) -> dict:
    try:
        release = await get_active_release(db)
        require_capability(release, "social_publishing")
    except FeatureNotEnabled:
        return {"published": 0, "skipped": "FEATURE_NOT_ENABLED"}
    control = await get_dispatch_control(db)
    if control.is_paused:
        return {"published": 0, "skipped": "GLOBAL_PAUSED", "reason": control.reason}
    due = (
        await db.execute(
            select(SocialPost).where(
                SocialPost.status == "scheduled",
                SocialPost.scheduled_for <= _now(),
            )
        )
    ).scalars().all()
    count = 0
    for post in due:
        await publish_post(db, post, actor="scheduler")
        count += 1
    await db.commit()
    return {"published": count}


async def create_tracking_link(
    db: AsyncSession,
    *,
    destination_url: str,
    campaign: str,
    content: str = "",
    source: str = "social",
    medium: str = "organic",
) -> TrackingLink:
    release = await get_active_release(db)
    require_capability(release, "tracked_links")
    slug = secrets.token_urlsafe(6).replace("_", "").replace("-", "")[:10]
    link = TrackingLink(
        slug=slug,
        destination_url=destination_url,
        utm_source=source,
        utm_medium=medium,
        utm_campaign=campaign,
        utm_content=content,
    )
    db.add(link)
    await db.flush()
    return link


def tracked_url(link: TrackingLink) -> str:
    parsed = urlparse(link.destination_url)
    tracking = {
        "utm_source": link.utm_source,
        "utm_medium": link.utm_medium,
        "utm_campaign": link.utm_campaign,
        "utm_content": link.utm_content or link.slug,
    }
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key not in tracking
    ]
    query.extend(tracking.items())
    return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))


async def ingest_website_event(db: AsyncSession, payload: dict) -> AnalyticsEvent:
    release = await get_active_release(db)
    require_capability(release, "website_analytics")
    event = AnalyticsEvent(
        source=payload.get("source") or "website",
        event_name=payload.get("event_name") or "page_view",
        session_id=payload.get("session_id") or "",
        path=payload.get("path") or "",
        utm=payload.get("utm") or {},
        properties=payload.get("properties") or {},
        occurred_at=_parse_dt(payload.get("occurred_at")) or _now(),
    )
    db.add(event)
    await db.flush()
    return event


async def analytics_summary(db: AsyncSession) -> dict:
    events = (await db.execute(select(AnalyticsEvent))).scalars().all()
    snapshots = (await db.execute(select(PerformanceSnapshot))).scalars().all()
    sessions = len({event.session_id for event in events if event.session_id})
    latest = max((row.retrieved_at for row in snapshots), default=None)
    return {
        "website_events": len(events),
        "website_sessions": sessions,
        "utm_visits": sum(1 for event in events if event.utm),
        "post_snapshots": len(snapshots),
        "freshness": latest.isoformat() if latest else None,
        "source": "internal_ingestion",
        "label": "Organic metrics and website sessions only",
    }


async def run_curated_analytics_retention() -> dict:
    """Delete consented first-party journey events after the published 90-day window."""
    from app.database import AsyncSessionLocal
    cutoff=_now()-timedelta(days=90)
    async with AsyncSessionLocal() as db:
        result=await db.execute(delete(AnalyticsEvent).where(
            AnalyticsEvent.source=='curated_journey',AnalyticsEvent.occurred_at<cutoff))
        await db.commit()
        return {'ok':True,'deleted':result.rowcount or 0,'retention_days':90}


async def command_centre(db: AsyncSession) -> dict:
    await ensure_seed(db)
    posts = (await db.execute(select(SocialPost))).scalars().all()
    approvals = (
        await db.execute(select(ApprovalRequest).where(ApprovalRequest.status == "pending"))
    ).scalars().all()
    accounts = (await db.execute(select(SocialAccount))).scalars().all()
    summary = await analytics_summary(db)
    control = await get_dispatch_control(db)
    today = _now().date()
    return {
        "approvals_pending": len(approvals),
        "drafts": sum(1 for post in posts if post.status == "draft"),
        "scheduled_today": sum(
            1
            for post in posts
            if post.status == "scheduled" and post.scheduled_for and post.scheduled_for.date() == today
        ),
        "needs_attention": sum(1 for post in posts if post.status in {"needs_attention", "timed_out", "validation_failed"}),
        "published": sum(1 for post in posts if post.status == "published"),
        "account_health": [
            {"id": row.id, "platform": row.platform, "health": row.health, **serialize_account(row)}
            for row in accounts
        ],
        "dispatch_control": {
            "is_paused": control.is_paused,
            "reason": control.reason,
            "updated_by": control.updated_by,
            "updated_at": control.updated_at.isoformat() if control.updated_at else None,
        },
        "analytics": summary,
        "roadmap_hidden_claims": [
            "Revenue attributed to growth activity is not shown in Marketing MVP",
            "Advertising spend is a later-phase capability",
        ],
    }


def _parse_dt(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).replace(tzinfo=None)
    except ValueError:
        return None


async def _open_approval(db: AsyncSession, post_id: int) -> ApprovalRequest | None:
    return (
        await db.execute(
            select(ApprovalRequest)
            .where(
                ApprovalRequest.subject_type == "social_post",
                ApprovalRequest.subject_id == post_id,
                ApprovalRequest.status == "pending",
            )
            .order_by(ApprovalRequest.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _expire_approvals(db: AsyncSession, post_id: int, reason: str) -> None:
    rows = (
        await db.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.subject_type == "social_post",
                ApprovalRequest.subject_id == post_id,
                ApprovalRequest.status == "pending",
            )
        )
    ).scalars().all()
    for row in rows:
        row.status = "revoked"
        row.reason = reason
        row.decided_at = _now()
