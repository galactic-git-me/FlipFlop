from datetime import datetime, timedelta

import pytest

from app.models.growth import PaidAdCampaign
from app.services import growth_ads as ads


def campaign_payload(**overrides):
    starts = datetime.utcnow() + timedelta(days=1)
    ends = starts + timedelta(days=7)
    payload = {
        "provider": "google",
        "objective": "traffic",
        "name": "Test campaign",
        "destination_url": "https://theflipflop.shop/ready-to-ship/2",
        "creative_copy": "Review this PC build.",
        "daily_budget_minor": 500,
        "total_budget_minor": 2500,
        "starts_at": starts.isoformat(),
        "ends_at": ends.isoformat(),
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_paid_campaign_requires_configured_caps_before_submission(db):
    campaign = await ads.create_campaign(db, campaign_payload(), actor="owner", idempotency_key="campaign-1")
    with pytest.raises(ValueError, match="disabled"):
        await ads.submit_campaign(db, campaign, actor="owner")
    assert campaign.status == "draft"


@pytest.mark.asyncio
async def test_paid_campaign_requires_approval_and_launch_remains_blocked(db):
    await ads.set_policy(db, daily_cap_minor=1000, monthly_cap_minor=10000, actor="owner")
    campaign = await ads.create_campaign(db, campaign_payload(), actor="owner", idempotency_key="campaign-2")
    await ads.submit_campaign(db, campaign, actor="owner")
    assert campaign.status == "pending_approval"
    await ads.decide_campaign(db, campaign, approve=True, actor="owner")
    assert campaign.status == "approved"
    assert campaign.provider_campaign_id == ""


@pytest.mark.asyncio
async def test_paid_campaign_caps_block_submission(db):
    await ads.set_policy(db, daily_cap_minor=400, monthly_cap_minor=10000, actor="owner")
    campaign = await ads.create_campaign(db, campaign_payload(), actor="owner", idempotency_key="campaign-3")
    with pytest.raises(ValueError, match="daily spend cap"):
        await ads.submit_campaign(db, campaign, actor="owner")


def test_paid_campaign_rejects_non_https_destination_and_invalid_budget():
    with pytest.raises(ValueError, match="HTTPS"):
        ads.validate_campaign_payload(campaign_payload(destination_url="http://example.com"))
    with pytest.raises(ValueError, match="positive integer pence"):
        ads.validate_campaign_payload(campaign_payload(daily_budget_minor=3000, total_budget_minor=2500))
