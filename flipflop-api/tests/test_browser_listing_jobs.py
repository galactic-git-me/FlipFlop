from datetime import datetime, timedelta
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from app.models.manual_build import ManualBuild
from app.models.channel_listing import ChannelListing
from app.models.browser_listing_job import BrowserListingJob
from app.services.browser_listing_jobs import enqueue_browser_job, complete_browser_job, validate_listing_url
from app.api.browser_listing_jobs import claim, heartbeat, preflight, LeaseIn, require_worker
from app.api.cross_listing import set_channel_status, ManualChannelStatusIn


@pytest.fixture(autouse=True)
def stub_image_derivative(monkeypatch):
    """Keep queue tests offline; derivative rendering has its own tests."""
    from app.services import channel_images

    async def prepare(urls, channel, *, require_review=True):
        return urls

    monkeypatch.setattr(channel_images, "prepare_channel_urls", prepare)


@pytest.fixture(autouse=True)
def mock_image_preparation(monkeypatch):
    monkeypatch.setattr("app.services.channel_images.prepare_channel_urls", AsyncMock(side_effect=lambda urls, channel: urls))


async def make_build(db):
    build = ManualBuild(name="PROMETHEUS", status="built", generated_title="PROMETHEUS Gaming PC",
        generated_description="A tested PC with its saved specification.", ebay_price=1400,
        photos=[{"url": "https://www.theflipflop.shop/api/uploads/pc.jpg", "kind": "photo"}],
        components=[], is_archived=False)
    db.add(build)
    await db.flush()
    return build


@pytest.mark.asyncio
async def test_duplicate_submit_reuses_pending_job_and_saved_price(db):
    build = await make_build(db)
    build.last_evaluation = {"mid": 1450}
    a = await enqueue_browser_job(db, build.id, "vinted")
    b = await enqueue_browser_job(db, build.id, "vinted")
    assert a.id == b.id
    assert a.payload["listing"]["price"] == 1400
    assert a.payload["listing"]["delivery_only"] is True
    assert a.payload["listing"]["collection_allowed"] is False


@pytest.mark.asyncio
async def test_success_saves_url_and_advances_only_after_browser_evidence(db):
    build = await make_build(db)
    job = await enqueue_browser_job(db, build.id, "vinted", operation="relist")
    row = await db.get(ChannelListing, job.channel_listing_id)
    old_due = datetime.utcnow() - timedelta(days=2)
    row.recreate_enabled, row.next_recreate_at = True, old_due
    row.recreate_count = 0
    with pytest.raises(ValueError, match="evidence"):
        await complete_browser_job(db, job, status="succeeded", message="done", listing_url="https://www.vinted.co.uk/items/123", external_id="123")
    assert row.next_recreate_at == old_due
    url = "https://www.vinted.co.uk/items/123-gaming-pc"
    evidence = {"verified_at": datetime.utcnow().isoformat(), "title": job.payload["listing"]["title"], "price": 1400, "url": url}
    await complete_browser_job(db, job, status="succeeded", message="Confirmed", listing_url=url, external_id="123", evidence=evidence)
    assert row.listing_url == url and row.external_listing_id == "123"
    assert row.status == "published" and row.recreate_count == 1 and row.next_recreate_at > old_due


@pytest.mark.asyncio
async def test_blocked_job_preserves_last_confirmed_listing_and_due_clock(db):
    build = await make_build(db)
    job = await enqueue_browser_job(db, build.id, "vinted", operation="relist")
    row = await db.get(ChannelListing, job.channel_listing_id)
    row.status, row.listing_url, row.external_listing_id = "published", "https://www.vinted.co.uk/items/12", "12"
    old_due = row.next_recreate_at = datetime.utcnow() - timedelta(days=1)
    await complete_browser_job(db, job, status="blocked", message="MFA needed")
    assert row.status == "published" and row.external_listing_id == "12" and row.next_recreate_at == old_due
    assert (await enqueue_browser_job(db, build.id, "vinted")).id == job.id


@pytest.mark.asyncio
async def test_sold_build_cannot_be_queued(db):
    build = await make_build(db)
    build.status = "sold"
    with pytest.raises(ValueError, match="Sold"):
        await enqueue_browser_job(db, build.id, "onbuy")


@pytest.mark.asyncio
async def test_operator_channel_status_correction_is_audited(db):
    build = await make_build(db)
    build.status = "sold"
    row = await set_channel_status(build.id, "ebay_uk", ManualChannelStatusIn(
        status="cancelled", reason="Buyer cancellation confirmed in seller account"), db)
    saved = (await db.execute(select(ChannelListing).where(
        ChannelListing.manual_build_id == build.id, ChannelListing.channel == "ebay_uk",
    ))).scalar_one()
    from app.models.listing_publish_event import ListingPublishEvent
    event = (await db.execute(select(ListingPublishEvent).where(
        ListingPublishEvent.channel_listing_id == saved.id,
        ListingPublishEvent.event_type == "manual_status_override",
    ))).scalar_one()
    assert row["status"] == "cancelled"
    assert saved.status == "cancelled"
    assert event.event_metadata["previous_status"] == "draft"
    assert event.message == "Buyer cancellation confirmed in seller account"
    assert build.status == "built"


@pytest.mark.asyncio
async def test_operator_marking_channel_sold_withdraws_other_channels(db):
    build = await make_build(db)
    ebay = ChannelListing(
        manual_build_id=build.id,
        channel="ebay_uk",
        status="published",
        external_listing_id="198786792744",
        listing_url="https://www.ebay.co.uk/itm/198786792744",
    )
    vinted = ChannelListing(
        manual_build_id=build.id,
        channel="vinted",
        status="published",
        external_listing_id="vinted-123",
        listing_url="https://www.vinted.co.uk/items/vinted-123",
    )
    db.add_all([ebay, vinted])
    await db.flush()

    result = await set_channel_status(
        build.id,
        "ebay_uk",
        ManualChannelStatusIn(status="sold", reason="Verified sold in seller account"),
        db,
    )

    assert result["status"] == "sold"
    assert build.status == "sold"
    assert ebay.status == "sold"
    assert vinted.status == "withdrawal_pending"
    withdrawal = (await db.execute(select(BrowserListingJob).where(
        BrowserListingJob.channel_listing_id == vinted.id,
        BrowserListingJob.operation == "withdraw",
    ))).scalar_one()
    assert withdrawal.status == "queued"

    from app.api.manual_builds import list_sold_build_alerts
    alert = next(item for item in await list_sold_build_alerts(db) if item["id"] == build.id)
    assert alert["sale_channel"] == "ebay_uk"
    assert alert["sale_source"] == "operator"
    assert alert["sale_event_id"] is not None
    assert alert["withdrawn_channels"] == [{"channel": "vinted", "status": "withdrawal_pending"}]


@pytest.mark.asyncio
async def test_operator_cannot_mark_live_without_vendor_identity(db):
    build = await make_build(db)
    with pytest.raises(HTTPException, match="confirmed live listing"):
        await set_channel_status(build.id, "vinted", ManualChannelStatusIn(
            status="live", reason="Verified listing manually"), db)


@pytest.mark.asyncio
async def test_expired_worker_is_not_blindly_retried(db):
    build = await make_build(db)
    job = await enqueue_browser_job(db, build.id, "vinted")
    job.status, job.lease_token, job.lease_until = "running", "x" * 64, datetime.utcnow() - timedelta(minutes=1)
    await db.flush()
    assert await claim(db) is None
    assert job.status == "needs_review"
    with pytest.raises(HTTPException) as error:
        await heartbeat(job.id, LeaseIn(lease_token="x" * 64), db)
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_changed_saved_price_blocks_final_submit(db):
    build = await make_build(db)
    job = await enqueue_browser_job(db, build.id, "vinted")
    claimed = await claim(db)
    build.ebay_price = 1390
    await db.flush()
    with pytest.raises(HTTPException) as error:
        await preflight(job.id, LeaseIn(lease_token=claimed["lease_token"]), db)
    assert error.value.status_code == 409


@pytest.mark.parametrize("url", ["https://vinted.co.uk.evil.test/items/1", "https://www.vinted.co.uk/login", "javascript:alert(1)", "http://www.vinted.co.uk/items/1", "https://user:secret@www.vinted.co.uk/items/1", "https://www.facebook.com/marketplace/item/12"])
def test_result_url_rejects_wrong_host_login_pages_and_unsafe_schemes(url):
    with pytest.raises(ValueError):
        validate_listing_url("vinted", url)


def test_worker_auth_fails_closed_and_is_separate_from_operator(monkeypatch):
    monkeypatch.delenv("CROSS_LISTING_WORKER_KEY", raising=False)
    with pytest.raises(HTTPException): require_worker("anything")
    monkeypatch.setenv("CROSS_LISTING_WORKER_KEY", "worker-secret")
    with pytest.raises(HTTPException): require_worker("operator-secret")
    require_worker("worker-secret")


@pytest.mark.asyncio
async def test_ebay_schedule_uses_saved_canonical_data_and_only_advances_on_success(db, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.workers.manual_build_lifecycle import _recreate_manual_build
    build = await make_build(db)
    build.ebay_price, build.generated_title = 1400, "PROMETHEUS Gaming PC"
    old_due = build.next_recreate_at = datetime.utcnow() - timedelta(days=1)
    post = AsyncMock(return_value=SimpleNamespace(success=False))
    monkeypatch.setattr("app.api.manual_builds.post_to_ebay", post)
    assert await _recreate_manual_build(build, db) == "not_ready"
    assert build.next_recreate_at == old_due and build.ebay_price == 1400
    post.return_value = SimpleNamespace(success=True)
    assert await _recreate_manual_build(build, db) == "published"
    assert build.next_recreate_at > old_due
    assert post.call_args.args[1].price == 1400
    assert post.call_args.args[1].title == "PROMETHEUS Gaming PC"
    assert build.generated_title == "PROMETHEUS Gaming PC" and build.ebay_price == 1400


@pytest.mark.asyncio
async def test_concurrent_submits_and_claims_cannot_duplicate_a_job():
    import asyncio
    from app.database import AsyncSessionLocal
    from sqlalchemy import delete
    from app.models.listing_publish_event import ListingPublishEvent
    async with AsyncSessionLocal() as db:
        build = await make_build(db)
        await db.commit()
        build_id = build.id
    async def submit():
        async with AsyncSessionLocal() as db:
            job = await enqueue_browser_job(db, build_id, "vinted")
            await db.commit()
            return job.id
    try:
        ids = await asyncio.gather(submit(), submit())
        assert ids[0] == ids[1]
        async def take():
            async with AsyncSessionLocal() as db:
                return await claim(db)
        claims = await asyncio.gather(take(), take())
        assert sum(item is not None for item in claims) == 1
    finally:
        # This test uses the disposable PostgreSQL database rather than the
        # per-test SQLite fixture, so remove its dependent rows explicitly.
        async with AsyncSessionLocal() as db:
            listing_ids = select(ChannelListing.id).where(ChannelListing.manual_build_id == build_id)
            await db.execute(delete(BrowserListingJob).where(BrowserListingJob.channel_listing_id.in_(listing_ids)))
            await db.execute(delete(ListingPublishEvent).where(ListingPublishEvent.channel_listing_id.in_(listing_ids)))
            await db.execute(delete(ChannelListing).where(ChannelListing.manual_build_id == build_id))
            await db.execute(delete(ManualBuild).where(ManualBuild.id == build_id))
            await db.commit()


@pytest.mark.asyncio
async def test_api_identity_updates_one_channel_and_retains_other_vendor_links(db):
    from app.services.channel_listing_identity import save_confirmed_identity
    build = await make_build(db)
    await save_confirmed_identity(db, build, "ebay_uk", "123", "https://www.ebay.co.uk/itm/123")
    await save_confirmed_identity(db, build, "flipflop_shop", "5", "https://www.theflipflop.shop/ready-to-ship/5")
    await save_confirmed_identity(db, build, "ebay_uk", "456", "https://www.ebay.co.uk/itm/456")
    rows = (await db.execute(select(ChannelListing).where(ChannelListing.manual_build_id == build.id))).scalars().all()
    assert len(rows) == 2
    links = {row.channel: row.listing_url for row in rows}
    assert links["ebay_uk"] == "https://www.ebay.co.uk/itm/456"
    assert links["flipflop_shop"] == "https://www.theflipflop.shop/ready-to-ship/5"

@pytest.mark.asyncio
async def test_sale_fanout_cancels_update_and_queues_withdrawal(db):
    from app.services.channel_sync import enqueue_operation, withdraw_other_channels
    build = await make_build(db)
    build.relist_enabled = True
    source = ChannelListing(manual_build_id=build.id, channel="vinted", status="published", external_listing_id="123")
    other = ChannelListing(manual_build_id=build.id, channel="ebay_uk", status="published", external_listing_id="456")
    db.add_all([source, other]); await db.flush()
    update = await enqueue_operation(db, build, other, "update")
    build.status = "sold"
    await withdraw_other_channels(db, build, "vinted")
    jobs = (await db.execute(select(BrowserListingJob).where(BrowserListingJob.channel_listing_id == other.id))).scalars().all()
    assert source.status == "sold" and other.status == "withdrawal_pending"
    assert not build.relist_enabled and update.status == "cancelled"
    assert any(job.operation == "withdraw" and job.status == "queued" for job in jobs)


@pytest.mark.asyncio
async def test_legacy_id_is_reconciled_before_updates(db):
    from app.workers.channel_sync import plan_sync
    build = await make_build(db)
    build.ebay_listing_id = "123456"
    await db.flush()
    await plan_sync(db)
    row = (await db.execute(select(ChannelListing).where(ChannelListing.manual_build_id == build.id))).scalar_one()
    jobs = (await db.execute(select(BrowserListingJob).where(BrowserListingJob.channel_listing_id == row.id))).scalars().all()
    assert row.status == "submitted"
    assert {job.operation for job in jobs} == {"inspect"}
