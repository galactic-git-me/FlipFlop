"""Safe paid-ad campaign drafts and spend approval; no provider launch adapter."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.growth import ApprovalRequest, GrowthAuditEvent, PaidAdCampaign, PaidAdSpendPolicy

PROVIDERS = {"google", "facebook", "reddit", "chatgpt"}
OBJECTIVES = {"traffic", "sales", "leads", "awareness"}
COMMITTED = {"pending_approval", "approved", "active"}


async def get_policy(db: AsyncSession) -> PaidAdSpendPolicy:
    policy = await db.get(PaidAdSpendPolicy, 1)
    if policy is None:
        policy = PaidAdSpendPolicy(id=1, daily_cap_minor=0, monthly_cap_minor=0, enabled=False)
        db.add(policy)
        await db.flush()
    return policy


def serialize_campaign(row: PaidAdCampaign) -> dict:
    return {
        "id": row.id, "provider": row.provider, "name": row.name,
        "objective": row.objective, "destination_url": row.destination_url,
        "creative_copy": row.creative_copy, "daily_budget_minor": row.daily_budget_minor,
        "total_budget_minor": row.total_budget_minor, "currency": row.currency,
        "starts_at": row.starts_at.isoformat(), "ends_at": row.ends_at.isoformat(),
        "status": row.status, "created_by": row.created_by,
        "approved_by": row.approved_by, "approved_at": row.approved_at.isoformat() if row.approved_at else None,
        "provider_campaign_id": row.provider_campaign_id, "created_at": row.created_at.isoformat(),
    }


def serialize_policy(row: PaidAdSpendPolicy) -> dict:
    return {"daily_cap_minor": row.daily_cap_minor, "monthly_cap_minor": row.monthly_cap_minor,
            "currency": row.currency, "enabled": row.enabled, "updated_by": row.updated_by,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None}


async def set_policy(db: AsyncSession, *, daily_cap_minor: int, monthly_cap_minor: int, actor: str) -> PaidAdSpendPolicy:
    if daily_cap_minor < 0 or monthly_cap_minor < 0:
        raise ValueError("Spend caps must be zero or greater")
    if daily_cap_minor > monthly_cap_minor:
        raise ValueError("Daily cap cannot exceed monthly cap")
    policy = await get_policy(db)
    policy.daily_cap_minor = daily_cap_minor
    policy.monthly_cap_minor = monthly_cap_minor
    policy.enabled = daily_cap_minor > 0 and monthly_cap_minor > 0
    policy.updated_by = actor
    policy.updated_at = datetime.utcnow()
    db.add(GrowthAuditEvent(actor=actor, action="paid_ads.spend_policy_updated", subject_type="paid_ad_spend_policy", subject_id="1",
                            detail={"daily_cap_minor": daily_cap_minor, "monthly_cap_minor": monthly_cap_minor, "currency": "GBP"}))
    await db.flush()
    return policy


def validate_campaign_payload(payload: dict) -> dict:
    provider = payload.get("provider")
    objective = payload.get("objective")
    name = str(payload.get("name") or "").strip()
    destination = str(payload.get("destination_url") or "").strip()
    copy = str(payload.get("creative_copy") or "").strip()
    if provider not in PROVIDERS:
        raise ValueError("provider must be google, facebook, reddit, or chatgpt")
    if objective not in OBJECTIVES:
        raise ValueError("objective must be traffic, sales, leads, or awareness")
    if not name or len(name) > 200:
        raise ValueError("Campaign name is required and must be at most 200 characters")
    parsed = urlparse(destination)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("Destination must be a public HTTPS URL")
    daily = payload.get("daily_budget_minor")
    total = payload.get("total_budget_minor")
    if any(not isinstance(value, int) or isinstance(value, bool) for value in (daily, total)) or daily <= 0 or total < daily:
        raise ValueError("Budgets must be positive integer pence, with total budget at least the daily budget")
    starts = _date(payload.get("starts_at"), "starts_at")
    ends = _date(payload.get("ends_at"), "ends_at")
    if starts >= ends:
        raise ValueError("Campaign end must be after start")
    if len(copy) > 10000:
        raise ValueError("Creative copy is too long")
    return {"provider": provider, "objective": objective, "name": name, "destination_url": destination,
            "creative_copy": copy, "daily_budget_minor": daily, "total_budget_minor": total,
            "starts_at": starts, "ends_at": ends}


def _date(value, name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an ISO date/time") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


async def create_campaign(db: AsyncSession, payload: dict, *, actor: str, idempotency_key: str) -> PaidAdCampaign:
    if not idempotency_key or len(idempotency_key) > 120:
        raise ValueError("A valid idempotency key is required")
    existing = (await db.execute(select(PaidAdCampaign).where(PaidAdCampaign.idempotency_key == idempotency_key))).scalar_one_or_none()
    if existing:
        return existing
    values = validate_campaign_payload(payload)
    row = PaidAdCampaign(**values, currency="GBP", status="draft", idempotency_key=idempotency_key, created_by=actor)
    db.add(row)
    await db.flush()
    db.add(GrowthAuditEvent(actor=actor, action="paid_campaign.created", subject_type="paid_campaign", subject_id=str(row.id),
                            detail={"provider": row.provider, "daily_budget_minor": row.daily_budget_minor,
                                    "total_budget_minor": row.total_budget_minor, "currency": row.currency}))
    await db.flush()
    return row


async def submit_campaign(db: AsyncSession, row: PaidAdCampaign, *, actor: str) -> PaidAdCampaign:
    if row.status != "draft":
        raise ValueError("Only draft campaigns can be submitted")
    policy = await get_policy(db)
    if not policy.enabled or policy.daily_cap_minor <= 0 or policy.monthly_cap_minor <= 0:
        raise ValueError("Paid ads are disabled until positive daily and monthly spend caps are configured")
    if row.starts_at <= datetime.utcnow() or row.ends_at <= datetime.utcnow():
        raise ValueError("Campaign schedule must be in the future")
    if row.daily_budget_minor > policy.daily_cap_minor:
        raise ValueError("Campaign daily budget exceeds the configured daily spend cap")
    committed_total = (await db.execute(select(func.coalesce(func.sum(PaidAdCampaign.total_budget_minor), 0)).where(PaidAdCampaign.status.in_(COMMITTED)))).scalar_one()
    committed_daily = (await db.execute(select(func.coalesce(func.sum(PaidAdCampaign.daily_budget_minor), 0)).where(PaidAdCampaign.status.in_(COMMITTED)))).scalar_one()
    if committed_daily + row.daily_budget_minor > policy.daily_cap_minor:
        raise ValueError("Campaign daily budget would exceed the remaining daily spend cap")
    if committed_total + row.total_budget_minor > policy.monthly_cap_minor:
        raise ValueError("Campaign total would exceed the remaining monthly spend cap")
    row.status = "pending_approval"
    db.add(ApprovalRequest(subject_type="paid_campaign", subject_id=row.id, action="launch_paid_campaign", status="pending",
                           requested_by=actor, reason="Approval covers this exact provider, budget, schedule and creative.",
                           expires_at=datetime.utcnow() + timedelta(hours=24)))
    db.add(GrowthAuditEvent(actor=actor, action="paid_campaign.submitted", subject_type="paid_campaign", subject_id=str(row.id),
                            detail={"daily_budget_minor": row.daily_budget_minor, "total_budget_minor": row.total_budget_minor,
                                    "currency": row.currency, "launch_enabled": False}))
    await db.flush()
    return row


async def decide_campaign(db: AsyncSession, row: PaidAdCampaign, *, approve: bool, actor: str, reason: str = "") -> PaidAdCampaign:
    if row.status != "pending_approval":
        raise ValueError("Campaign is not awaiting approval")
    request = (await db.execute(select(ApprovalRequest).where(ApprovalRequest.subject_type == "paid_campaign",
                         ApprovalRequest.subject_id == row.id, ApprovalRequest.status == "pending").order_by(ApprovalRequest.id.desc()).limit(1))).scalar_one_or_none()
    if request is None:
        raise ValueError("Pending campaign approval was not found")
    if request.expires_at and request.expires_at <= datetime.utcnow():
        request.status = "expired"
        row.status = "draft"
        await db.flush()
        raise ValueError("Campaign approval expired; submit it again for review")
    if approve:
        policy = await get_policy(db)
        if not policy.enabled or row.daily_budget_minor > policy.daily_cap_minor:
            raise ValueError("Spend policy changed or is disabled; campaign cannot be approved")
        committed_total = (await db.execute(select(func.coalesce(func.sum(PaidAdCampaign.total_budget_minor), 0)).where(PaidAdCampaign.status.in_(COMMITTED)))).scalar_one()
        committed_daily = (await db.execute(select(func.coalesce(func.sum(PaidAdCampaign.daily_budget_minor), 0)).where(PaidAdCampaign.status.in_(COMMITTED)))).scalar_one()
        if committed_daily > policy.daily_cap_minor:
            raise ValueError("Current pending and approved campaigns exceed the daily spend cap")
        if committed_total > policy.monthly_cap_minor:
            raise ValueError("Current pending and approved campaigns exceed the monthly spend cap")
        request.status = "approved"
        row.status = "approved"
        row.approved_by = actor
        row.approved_at = datetime.utcnow()
    else:
        request.status = "rejected"
        row.status = "rejected"
    request.decided_by = actor
    request.reason = reason[:2000]
    request.decided_at = datetime.utcnow()
    db.add(GrowthAuditEvent(actor=actor, action="paid_campaign.approved" if approve else "paid_campaign.rejected",
                            subject_type="paid_campaign", subject_id=str(row.id),
                            detail={"reason": reason[:500], "launch_enabled": False}))
    await db.flush()
    return row

