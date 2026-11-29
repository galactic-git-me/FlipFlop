"""HTTP boundary for the Growth Engine Marketing MVP."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.growth import ApprovalRequest, ContentAsset, GrowthAuditEvent, GrowthDispatchControl, SocialAccount, SocialPost, TrackingLink
from app.models.admin_user import AdminUser
from app.routes.admin_auth import get_current_admin
from app.services import growth_social as social
from app.services import growth_ads as ads
from app.services import social_platforms
from app.config import get_settings
from app.services.growth_release import FeatureNotEnabled, get_active_release, serialize_release

router = APIRouter(prefix="/growth", tags=["growth"])


def _error(error: Exception) -> HTTPException:
    if isinstance(error, FeatureNotEnabled):
        return HTTPException(409, {"code": error.code, "capability": error.capability})
    if isinstance(error, PermissionError):
        return HTTPException(403, str(error))
    return HTTPException(422, str(error))


async def _serialize_post(db: AsyncSession, post: SocialPost) -> dict:
    """Attach the immutable current revision without leaking ORM objects."""
    return social.serialize_post(post, await social.latest_revision(db, post.id))


@router.get("/release", dependencies=[Depends(get_current_admin)])
async def release(db: AsyncSession = Depends(get_db)):
    return serialize_release(await get_active_release(db))


@router.get("/command-centre", dependencies=[Depends(get_current_admin)])
async def command_centre(db: AsyncSession = Depends(get_db)):
    return await social.command_centre(db)


@router.get("/social/accounts", dependencies=[Depends(get_current_admin)])
async def accounts(db: AsyncSession = Depends(get_db)):
    await social.ensure_seed(db)
    return {"items": await social.list_accounts(db)}


@router.post("/social/oauth/{platform}/start", dependencies=[Depends(get_current_admin)])
async def start_social_oauth(
    platform: str,
    payload: dict[str, Any] | None = None,
    db: AsyncSession = Depends(get_db),
):
    await social.ensure_seed(db)
    account_id = (payload or {}).get("account_id")
    if account_id is not None and (not isinstance(account_id, int) or isinstance(account_id, bool)):
        raise HTTPException(422, "account_id must be an integer")
    try:
        return {"url": await social_platforms.start_oauth(db, platform, account_id)}
    except social_platforms.SocialProviderError as exc:
        raise HTTPException(409, str(exc)) from exc


def _social_callback_url(**params: str) -> str:
    settings = get_settings()
    admin_url = (settings.admin_frontend_url or settings.frontend_url).rstrip("/")
    return f"{admin_url}/advertising-growth?{urlencode(params)}"


@router.get("/social/oauth/meta/callback")
async def meta_social_oauth_callback(
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
):
    if error or not code or not state:
        return RedirectResponse(_social_callback_url(social_error="meta_authorization_cancelled"))
    try:
        count = await social_platforms.complete_oauth(db, "meta", code, state)
    except social_platforms.SocialProviderError:
        return RedirectResponse(_social_callback_url(social_error="meta_connection_failed"))
    return RedirectResponse(_social_callback_url(social_connected="meta", social_accounts=str(count)))


@router.get("/social/oauth/x/callback")
async def x_social_oauth_callback(
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
):
    if error or not code or not state:
        return RedirectResponse(_social_callback_url(social_error="x_authorization_cancelled"))
    try:
        await social_platforms.complete_oauth(db, "x", code, state)
    except social_platforms.SocialProviderError:
        return RedirectResponse(_social_callback_url(social_error="x_connection_failed"))
    return RedirectResponse(_social_callback_url(social_connected="x", social_accounts="1"))


@router.post("/social/accounts/{account_id}/disconnect", dependencies=[Depends(get_current_admin)])
async def disconnect_social_account(
    account_id: int,
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    account = await db.get(SocialAccount, account_id)
    if account is None:
        raise HTTPException(404, "Social account not found")
    await social_platforms.disconnect_account(account)
    await social.audit(db, "account.disconnected", admin.email, "social_account", account.id)
    return social.serialize_account(account)


@router.get("/assets", dependencies=[Depends(get_current_admin)])
async def assets(db: AsyncSession = Depends(get_db)):
    await social.ensure_seed(db)
    return {"items": await social.list_assets(db)}


@router.patch("/assets/{asset_id}", dependencies=[Depends(get_current_admin)])
async def review_asset(asset_id: int, payload: dict[str, Any], admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    asset = await db.get(ContentAsset, asset_id)
    if asset is None:
        raise HTTPException(404, "Content asset not found")
    approved = payload.get("approved")
    if not isinstance(approved, bool):
        raise HTTPException(422, "approved must be a boolean")
    asset.approved = approved
    await social.audit(db, "asset.approved" if approved else "asset.rejected", admin.email, "content_asset", asset.id, {"title": asset.title})
    return social.serialize_asset(asset)


@router.get("/social/posts", dependencies=[Depends(get_current_admin)])
async def posts(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(SocialPost).order_by(SocialPost.updated_at.desc()))).scalars().all()
    return {"items": [await _serialize_post(db, row) for row in rows]}


@router.post("/social/posts", status_code=201, dependencies=[Depends(get_current_admin)])
async def create_post(payload: dict[str, Any], admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    try:
        post = await social.create_post(db, payload, actor=admin.email)
        return await _serialize_post(db, post)
    except Exception as exc:
        raise _error(exc) from exc


@router.patch("/social/posts/{post_id}", dependencies=[Depends(get_current_admin)])
async def revise_post(post_id: int, payload: dict[str, Any], admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    post = await db.get(SocialPost, post_id)
    if not post:
        raise HTTPException(404, "Social post not found")
    try:
        post = await social.revise_post(db, post, payload, actor=admin.email)
        return await _serialize_post(db, post)
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/social/posts/{post_id}/submit", dependencies=[Depends(get_current_admin)])
async def submit_post(post_id: int, payload: dict[str, Any] | None = None, admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    post = await db.get(SocialPost, post_id)
    if not post:
        raise HTTPException(404, "Social post not found")
    try:
        post = await social.submit_for_review(db, post, actor=admin.email)
        return await _serialize_post(db, post)
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/social/posts/{post_id}/approval", dependencies=[Depends(get_current_admin)])
async def decide_post(post_id: int, payload: dict[str, Any], admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    post = await db.get(SocialPost, post_id)
    if not post:
        raise HTTPException(404, "Social post not found")
    approve = payload.get("approve")
    if not isinstance(approve, bool):
        raise HTTPException(422, "approve must be a boolean")
    try:
        post = await social.decide_approval(db, post, approve=approve, actor=admin.email, reason=str(payload.get("reason") or ""))
        return await _serialize_post(db, post)
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/social/posts/{post_id}/execute", dependencies=[Depends(get_current_admin)])
async def execute_post(post_id: int, payload: dict[str, Any] | None = None, admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    post = await db.get(SocialPost, post_id)
    if not post:
        raise HTTPException(404, "Social post not found")
    try:
        post = await social.schedule_or_publish(db, post, actor=admin.email)
        return await _serialize_post(db, post)
    except Exception as exc:
        raise _error(exc) from exc


@router.get("/approvals", dependencies=[Depends(get_current_admin)])
async def approvals(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(ApprovalRequest).order_by(ApprovalRequest.created_at.desc()))).scalars().all()
    return {"items": [{"id": row.id, "subject_type": row.subject_type, "subject_id": row.subject_id, "action": row.action, "status": row.status, "requested_by": row.requested_by, "decided_by": row.decided_by, "reason": row.reason, "expires_at": row.expires_at.isoformat() if row.expires_at else None} for row in rows]}


@router.get("/audit", dependencies=[Depends(get_current_admin)])
async def audit(limit: int = 100, db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(GrowthAuditEvent).order_by(GrowthAuditEvent.created_at.desc()).limit(min(max(limit, 1), 500)))).scalars().all()
    return {"items": [{"id": row.id, "actor": row.actor, "action": row.action, "subject_type": row.subject_type, "subject_id": row.subject_id, "detail": row.detail, "created_at": row.created_at.isoformat() if row.created_at else None} for row in rows]}


@router.post("/analytics/events", status_code=202)
async def ingest_event(payload: dict[str, Any], db: AsyncSession = Depends(get_db)):
    try:
        event = await social.ingest_website_event(db, payload)
        return {"id": event.id, "status": "accepted"}
    except Exception as exc:
        raise _error(exc) from exc


@router.get("/analytics", dependencies=[Depends(get_current_admin)])
async def analytics(db: AsyncSession = Depends(get_db)):
    return await social.analytics_summary(db)


@router.get("/paid-ads/spend-policy", dependencies=[Depends(get_current_admin)])
async def paid_ad_spend_policy(db: AsyncSession = Depends(get_db)):
    return ads.serialize_policy(await ads.get_policy(db))


@router.put("/paid-ads/spend-policy", dependencies=[Depends(get_current_admin)])
async def update_paid_ad_spend_policy(payload: dict[str, Any], admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    daily = payload.get("daily_cap_minor")
    monthly = payload.get("monthly_cap_minor")
    if any(not isinstance(value, int) or isinstance(value, bool) for value in (daily, monthly)):
        raise HTTPException(422, "Spend caps must be integer pence")
    try:
        policy = await ads.set_policy(db, daily_cap_minor=daily, monthly_cap_minor=monthly, actor=admin.email)
        return ads.serialize_policy(policy)
    except Exception as exc:
        raise _error(exc) from exc


@router.get("/paid-ads/campaigns", dependencies=[Depends(get_current_admin)])
async def list_paid_ad_campaigns(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(ads.PaidAdCampaign).order_by(ads.PaidAdCampaign.created_at.desc()))).scalars().all()
    return {"items": [ads.serialize_campaign(row) for row in rows]}


@router.post("/paid-ads/campaigns", dependencies=[Depends(get_current_admin)])
async def create_paid_ad_campaign(payload: dict[str, Any], request: Request, admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    key = request.headers.get("Idempotency-Key", "")
    try:
        row = await ads.create_campaign(db, payload, actor=admin.email, idempotency_key=key)
        return ads.serialize_campaign(row)
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/paid-ads/campaigns/{campaign_id}/submit", dependencies=[Depends(get_current_admin)])
async def submit_paid_ad_campaign(campaign_id: int, admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    row = await db.get(ads.PaidAdCampaign, campaign_id)
    if row is None:
        raise HTTPException(404, "Paid campaign not found")
    try:
        return ads.serialize_campaign(await ads.submit_campaign(db, row, actor=admin.email))
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/paid-ads/campaigns/{campaign_id}/approval", dependencies=[Depends(get_current_admin)])
async def decide_paid_ad_campaign(campaign_id: int, payload: dict[str, Any], admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    row = await db.get(ads.PaidAdCampaign, campaign_id)
    if row is None:
        raise HTTPException(404, "Paid campaign not found")
    approve = payload.get("approve")
    if not isinstance(approve, bool):
        raise HTTPException(422, "approve must be a boolean")
    try:
        return ads.serialize_campaign(await ads.decide_campaign(db, row, approve=approve, actor=admin.email, reason=str(payload.get("reason") or "")))
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/paid-ads/campaigns/{campaign_id}/launch", dependencies=[Depends(get_current_admin)])
async def launch_paid_ad_campaign(campaign_id: int):
    # Hard stop until a provider adapter passes the paid-acquisition launch gate.
    raise HTTPException(409, {"code": "PAID_AD_CONNECTOR_UNAVAILABLE", "detail": "No verified paid-ad connector is enabled. Campaign remains approved but will not spend."})


@router.post("/dispatch-control", dependencies=[Depends(get_current_admin)])
async def update_dispatch_control(payload: dict[str, Any], admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    paused = payload.get("is_paused")
    if not isinstance(paused, bool):
        raise HTTPException(422, "is_paused must be a boolean")
    control = await social.set_dispatch_pause(
        db,
        paused=paused,
        actor=admin.email,
        reason=str(payload.get("reason") or ""),
    )
    return _serialize_dispatch_control(control)


@router.patch("/social/accounts/{account_id}", dependencies=[Depends(get_current_admin)])
async def disable_social_account(account_id: int, payload: dict[str, Any], admin: AdminUser = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    account = await db.get(SocialAccount, account_id)
    if account is None:
        raise HTTPException(404, "Social account not found")
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(422, "enabled must be a boolean")
    if enabled:
        if (
            account.capability != "full_api"
            or account.platform not in social_platforms.SUPPORTED_PLATFORMS
            or not account.provider_account_id
            or not account.access_token
        ):
            raise HTTPException(409, "A verified live provider connection is required before an account can be enabled")
        siblings = (
            await db.execute(
                select(SocialAccount).where(
                    SocialAccount.platform == account.platform,
                    SocialAccount.id != account.id,
                    SocialAccount.status == "connected",
                )
            )
        ).scalars().all()
        for sibling in siblings:
            sibling.status = "disabled"
            sibling.health = "disabled"
            sibling.health_detail = "Another account for this platform was selected."
        account.status = "connected"
        account.health = "healthy"
        account.health_detail = "Enabled by administrator"
    else:
        account.status = "disabled"
        account.health = "disabled"
        account.health_detail = "Disabled by administrator"
    await social.audit(db, "account.enabled" if enabled else "account.disabled", admin.email, "social_account", account.id)
    return social.serialize_account(account)


def _serialize_dispatch_control(control: GrowthDispatchControl) -> dict:
    return {
        "is_paused": control.is_paused,
        "reason": control.reason,
        "updated_by": control.updated_by,
        "updated_at": control.updated_at.isoformat() if control.updated_at else None,
    }


@router.get("/track/{slug}")
async def follow_tracking_link(slug: str, request: Request, db: AsyncSession = Depends(get_db)):
    link = (await db.execute(select(TrackingLink).where(TrackingLink.slug == slug))).scalar_one_or_none()
    if not link:
        raise HTTPException(404, "Tracking link not found")
    link.click_count += 1
    await social.ingest_website_event(db, {"event_name": "tracked_link_click", "session_id": request.headers.get("x-session-id", ""), "path": request.url.path, "utm": {"utm_source": link.utm_source, "utm_medium": link.utm_medium, "utm_campaign": link.utm_campaign, "utm_content": link.utm_content}})
    return RedirectResponse(social.tracked_url(link), status_code=307)
