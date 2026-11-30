from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models.channel_listing import ChannelListing
from app.models.listing_publish_event import ListingPublishEvent
from app.models.manual_build import ManualBuild
from app.models.product import Product, ProductStatus, ProductType
from app.services.google_merchant_api import (
    MerchantSubmission,
    product_input_for_build,
    product_input_for_curated_offer,
)
from app.workers import google_merchant_sync


@pytest.fixture
async def isolated_merchant_db(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(google_merchant_sync, "AsyncSessionLocal", session_factory)
    yield session_factory
    await engine.dispose()


def _merchant_settings():
    return SimpleNamespace(
        google_merchant_store_url="https://www.theflipflop.shop",
        google_merchant_content_language="en",
        google_merchant_feed_label="GB",
    )


class _FakeMerchantClient:
    enabled_for_writes = True

    def __init__(self):
        self.settings = _merchant_settings()
        self.submissions = []
        self.deleted = []

    async def upsert_build(self, build, image_urls=None, availability="IN_STOCK", storefront_product=None):
        payload, fingerprint = product_input_for_build(
            build,
            storefront_product.id,
            self.settings,
            image_urls,
            availability,
            storefront_product=storefront_product,
        )
        self.submissions.append(payload)
        attrs = payload["productAttributes"]
        return MerchantSubmission(
            offer_id=payload["offerId"],
            input_name=f"accounts/1/productInputs/{payload['offerId']}",
            product_url=attrs["link"],
            payload_hash=fingerprint,
            selected_images=[attrs["imageLink"]],
            response={"name": "accounts/1/productInputs/test"},
        )

    async def delete_build(self, build):
        self.deleted.append(build.id)
        return True

    async def delete_offer_id(self, offer_id):
        self.deleted.append(offer_id)
        return True

    async def upsert_curated_offer(self, offer):
        payload, fingerprint = product_input_for_curated_offer(offer, self.settings)
        self.submissions.append(payload)
        return MerchantSubmission(
            offer_id=payload["offerId"],
            input_name=f"accounts/1/productInputs/{payload['offerId']}",
            product_url=payload["productAttributes"]["link"],
            payload_hash=fingerprint,
            selected_images=[payload["productAttributes"]["imageLink"]],
            response={"name": "accounts/1/productInputs/test"},
        )


async def _listed_curated_build(session_factory, *, product_status=ProductStatus.LISTED):
    async with session_factory() as db:
        product = Product(
            product_type=ProductType.PREBUILT,
            title="Curated 1440p gaming PC",
            description="<p>Curated, built and tested.</p>",
            price=1499.95,
            status=product_status,
            hero_photo_url="https://cdn.theflipflop.shop/curated-pc.jpg",
            playbook_id=7,
        )
        db.add(product)
        await db.flush()
        build = ManualBuild(
            name="Curated 1440p gaming PC",
            # Listing on the storefront does not require building the machine
            # first; a Playbook purchase can trigger the physical build.
            status="built",
            storefront_product_id=product.id,
            generated_title="Legacy build title",
            generated_description="Legacy build description",
            ebay_price=1299.00,
            ebay_condition="new",
            photos=[{"url": "https://cdn.theflipflop.shop/curated-pc-gallery.jpg", "kind": "photo"}],
            evidence_data={"playbook_assignment": {"playbook_id": 7}},
        )
        db.add(build)
        await db.commit()
        return build.id, product.id


@pytest.mark.asyncio
async def test_sync_auto_submits_listed_curated_build_without_per_item_approval(isolated_merchant_db, monkeypatch):
    session_factory = isolated_merchant_db
    build_id, product_id = await _listed_curated_build(session_factory)
    client = _FakeMerchantClient()
    monkeypatch.setattr(google_merchant_sync, "GoogleMerchantAPI", lambda: client)

    result = await google_merchant_sync.run_google_merchant_sync_job()

    assert result["queued"] == 1
    assert result["updated"] == 1
    assert result["failed"] == 0
    assert len(client.submissions) == 1
    attrs = client.submissions[0]["productAttributes"]
    assert client.submissions[0]["offerId"] == f"FF-BUILD-{build_id}"
    assert attrs["link"] == f"https://www.theflipflop.shop/ready-to-ship/{product_id}"
    assert attrs["price"] == {"amountMicros": "1499950000", "currencyCode": "GBP"}
    assert attrs["title"] == "Curated 1440p gaming PC"
    assert attrs["description"] == "Curated, built and tested."

    async with session_factory() as db:
        row = (await db.execute(select(ChannelListing))).scalar_one()
        event = (await db.execute(select(ListingPublishEvent))).scalar_one()
        assert row.status == "published"
        assert row.external_listing_id == f"FF-BUILD-{build_id}"
        assert event.event_metadata["source"] == "reconciliation"

    # Reconciliation is idempotent: a fresh unchanged item is not resubmitted.
    second = await google_merchant_sync.run_google_merchant_sync_job()
    assert second["queued"] == 0
    assert second["updated"] == 0
    assert len(client.submissions) == 1


@pytest.mark.asyncio
async def test_sync_does_not_auto_submit_draft_or_reserved_products(isolated_merchant_db, monkeypatch):
    session_factory = isolated_merchant_db
    await _listed_curated_build(session_factory, product_status=ProductStatus.DRAFT)
    client = _FakeMerchantClient()
    monkeypatch.setattr(google_merchant_sync, "GoogleMerchantAPI", lambda: client)

    result = await google_merchant_sync.run_google_merchant_sync_job()

    assert result["queued"] == 0
    assert result["updated"] == 0
    assert client.submissions == []
    async with session_factory() as db:
        rows = (await db.execute(select(ChannelListing))).scalars().all()
        assert rows == []


@pytest.mark.asyncio
async def test_sync_auto_submits_live_playbook_cell_and_withdraws_it_when_unpublished(
    isolated_merchant_db, monkeypatch,
):
    from app.api import public_catalogue

    offers = [{
        "id": "FF-GVG-01",
        "name": "Galileo",
        "segment": "Great Value Gaming",
        "tier": "Budget",
        "description": "An affordable gaming desktop.",
        "use": "1080p gaming",
        "price_gbp": 799.00,
        "components": {"cpu": "Example CPU", "gpu": "Example GPU"},
    }]
    async def current_offers(_db):
        return offers

    monkeypatch.setattr(public_catalogue, "public_curated_builds", current_offers)
    client = _FakeMerchantClient()
    monkeypatch.setattr(google_merchant_sync, "GoogleMerchantAPI", lambda: client)

    result = await google_merchant_sync.run_google_merchant_sync_job()
    assert result["queued"] == 1
    assert result["updated"] == 1
    attrs = client.submissions[0]["productAttributes"]
    assert client.submissions[0]["offerId"] == "FF-CURATED-FF-GVG-01"
    assert attrs["link"] == "https://www.theflipflop.shop/curated/FF-GVG-01"
    assert attrs["price"] == {"amountMicros": "799000000", "currencyCode": "GBP"}
    assert attrs["imageLink"] == "https://www.theflipflop.shop/media/curated-segments/great-value-gaming.png"

    second = await google_merchant_sync.run_google_merchant_sync_job()
    assert second["updated"] == 0
    assert len(client.submissions) == 1

    offers.clear()
    third = await google_merchant_sync.run_google_merchant_sync_job()
    assert third["deleted"] == 1
    assert client.deleted == ["FF-CURATED-FF-GVG-01"]

