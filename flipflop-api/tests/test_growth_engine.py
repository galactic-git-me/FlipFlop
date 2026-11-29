"""Growth Engine Marketing MVP: publishing, approvals, flags, analytics."""
import base64
import hashlib
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select
from urllib.parse import parse_qsl

from app.models.growth import ContentAsset, SocialAccount, SocialPublication, SocialPost, SocialPostRevision
from app.models.product import Product, ProductStatus, ProductType
from app.services.growth_connectors import publish_fixture
from app.services.growth_release import FeatureNotEnabled, get_active_release, require_capability
from app.services import growth_social as social
from app.services import social_platforms, social_token_crypto


@pytest.mark.asyncio
async def test_fixture_publisher_is_idempotent():
    first = publish_fixture(platform="x", account_id=1, copy="hello", idempotency_key="post:1:rev:1:x")
    second = publish_fixture(platform="x", account_id=1, copy="hello again", idempotency_key="post:1:rev:1:x")
    assert first["simulation_id"] == second["simulation_id"]
    assert first["status"] == "simulated"
    assert first["provider_post_id"] == ""


@pytest.mark.asyncio
async def test_x_oauth_uses_one_time_state_and_pkce(db, monkeypatch):
    settings = SimpleNamespace(
        social_meta_app_id="meta-app",
        social_meta_app_secret="meta-secret",
        social_meta_redirect_uri="https://api.example.test/api/growth/social/oauth/meta/callback",
        social_x_client_id="x-client",
        social_x_client_secret="",
        social_x_redirect_uri="https://api.example.test/api/growth/social/oauth/x/callback",
    )
    monkeypatch.setattr(social_platforms, "get_settings", lambda: settings)
    await social.ensure_seed(db)
    account = (
        await db.execute(select(SocialAccount).where(SocialAccount.platform == "x"))
    ).scalar_one()

    authorization_url = await social_platforms.start_oauth(db, "x", account.id)
    params = parse_qs(urlparse(authorization_url).query)
    verifier = account.oauth_code_verifier

    assert params["client_id"] == ["x-client"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["code_challenge"] == [
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    ]
    assert hashlib.sha256(params["state"][0].encode("utf-8")).hexdigest() == account.oauth_state_hash

    consumed_account, consumed_verifier = await social_platforms._consume_oauth_state(
        db, "x", params["state"][0]
    )

    assert consumed_account.id == account.id
    assert consumed_verifier == verifier
    assert account.oauth_state_hash == ""
    with pytest.raises(social_platforms.SocialProviderError, match="expired or has already been used"):
        await social_platforms._consume_oauth_state(db, "x", params["state"][0])


@pytest.mark.asyncio
async def test_x_live_publisher_creates_post_with_encrypted_token(monkeypatch):
    monkeypatch.setattr(
        social_token_crypto,
        "get_settings",
        lambda: SimpleNamespace(
            social_token_encryption_key="test-encryption-key",
            secret_key="",
            secret_key_previous="",
            app_env="test",
        ),
    )
    account = SocialAccount(
        platform="x",
        provider_account_id="x-user-1",
        capability="full_api",
        access_token=social_token_crypto.encrypt_token("access-token"),
    )

    async def handle_request(request):
        assert request.method == "POST"
        assert request.url.path == "/2/tweets"
        assert request.headers["Authorization"] == "Bearer access-token"
        assert json.loads(request.content) == {
            "text": "A verified build is available.\n\nhttps://theflipflop.shop/builds"
        }
        return httpx.Response(201, json={"data": {"id": "post-123"}})

    transport = httpx.MockTransport(handle_request)
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        social_platforms.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(transport=transport, **kwargs),
    )

    result = await social_platforms.publish_live(
        account,
        copy="A verified build is available.",
        link_url="https://theflipflop.shop/builds",
        media=[],
    )

    assert result == {"status": "published", "provider_post_id": "post-123", "error": ""}


@pytest.mark.asyncio
async def test_release_enables_mvp_and_blocks_paid(db):
    release = await get_active_release(db)
    require_capability(release, "social_publishing")
    with pytest.raises(FeatureNotEnabled) as exc:
        require_capability(release, "paid_advertising")
    assert exc.value.code == "FEATURE_NOT_ENABLED"


@pytest.mark.asyncio
async def test_post_approve_publish_and_duplicate_retry(db):
    await social.ensure_seed(db)
    await social.set_dispatch_pause(db, paused=False, actor="owner")
    accounts = (await db.execute(select(SocialAccount))).scalars().all()
    for account in accounts:
        account.status = "connected"
        account.capability = "fixture"
    post = await social.create_post(
        db,
        {
            "platforms": ["x", "facebook"],
            "copy": "FlipFlop mid-towers are in stock this week.",
            "link_url": "https://theflipflop.shop/builds",
            "media_asset_ids": [1],
        },
    )
    post = await social.submit_for_review(db, post)
    assert post.status == "review"
    post = await social.decide_approval(db, post, approve=True, actor="owner")
    assert post.status == "approved"
    post = await social.publish_post(db, post)
    assert post.status == "needs_attention"
    assert "no external publication occurred" in post.needs_attention
    pubs = (await db.execute(select(SocialPublication).where(SocialPublication.post_id == post.id))).scalars().all()
    assert len(pubs) == 2
    assert {row.platform for row in pubs} == {"x", "facebook"}
    assert {row.status for row in pubs} == {"simulated"}
    keys = [row.idempotency_key for row in pubs]
    post = await social.publish_post(db, post)
    pubs_after = (await db.execute(select(SocialPublication).where(SocialPublication.post_id == post.id))).scalars().all()
    assert len(pubs_after) == 2
    assert sorted(row.idempotency_key for row in pubs_after) == sorted(keys)


@pytest.mark.asyncio
async def test_global_pause_blocks_approved_dispatch(db):
    await social.ensure_seed(db)
    post = await social.create_post(db, {"platforms": ["facebook"], "copy": "A factual draft."})
    post = await social.submit_for_review(db, post)
    post = await social.decide_approval(db, post, approve=True, actor="owner")
    assert post.status == "approved"

    post = await social.publish_post(db, post)

    assert post.status == "approved"
    assert "paused" in post.needs_attention.lower()
    pubs = (await db.execute(select(SocialPublication).where(SocialPublication.post_id == post.id))).scalars().all()
    assert pubs == []


@pytest.mark.asyncio
async def test_new_listed_build_creates_idempotent_meta_drafts(db):
    product = Product(
        product_type=ProductType.PREBUILT,
        title="Verified test build",
        description="An existing listed build.",
        price=799.0,
        status=ProductStatus.LISTED,
        hero_photo_url="https://assets.example.test/build.jpg",
    )
    db.add(product)
    await db.flush()

    first = await social.create_build_launch_drafts(db, product, build_id=42)
    replay = await social.create_build_launch_drafts(db, product, build_id=42)

    assert len(first) == 2
    assert replay == []
    assert {platform for post in first for platform in post.platforms} == {"facebook", "instagram"}
    revisions = (await db.execute(select(SocialPostRevision).where(SocialPostRevision.post_id.in_([p.id for p in first])))).scalars().all()
    assert all("£799.00" in revision.copy for revision in revisions)
    assert all("utm_campaign=build-launch-42-" in revision.link_url for revision in revisions)
    assert all("build-42-product-" in revision.link_url for revision in revisions)
    for revision in revisions:
        asset = await db.get(ContentAsset, revision.media_asset_ids[0])
        assert asset is not None and not asset.approved

    first[0] = await social.submit_for_review(db, first[0])
    assert first[0].status == "validation_failed"
    asset = await db.get(ContentAsset, revisions[0].media_asset_ids[0])
    asset.approved = True
    first[0] = await social.submit_for_review(db, first[0])
    assert first[0].status == "review"


@pytest.mark.asyncio
async def test_validation_requires_copy_and_approved_media(db):
    await social.ensure_seed(db)
    post = await social.create_post(db, {"platforms": ["x"], "copy": "", "media_asset_ids": []})
    post = await social.submit_for_review(db, post)
    assert post.status == "validation_failed"


@pytest.mark.asyncio
async def test_revision_invalidates_approval(db):
    await social.ensure_seed(db)
    post = await social.create_post(db, {"platforms": ["instagram"], "copy": "A compact dual-chamber case worth a look."})
    post = await social.submit_for_review(db, post)
    post = await social.decide_approval(db, post, approve=True, actor="owner")
    post = await social.revise_post(db, post, {"copy": "Updated copy after approval"})
    assert post.status == "draft"


@pytest.mark.asyncio
async def test_website_analytics_ingestion(db):
    await social.ingest_website_event(
        db,
        {"event_name": "page_view", "session_id": "abc", "path": "/", "utm": {"utm_campaign": "social-post-1"}},
    )
    summary = await social.analytics_summary(db)
    assert summary["website_events"] == 1
    assert summary["website_sessions"] == 1
    assert "Organic" in summary["label"]


@pytest.mark.asyncio
async def test_tracking_link_preserves_repeated_query_values_and_fragment(db):
    link = await social.create_tracking_link(
        db,
        destination_url="https://www.theflipflop.shop/ready-to-ship/1?keep=first&keep=second&utm_source=old#specs",
        campaign="build-launch-1",
        content="build-1-variant-a",
    )

    tracked = urlparse(social.tracked_url(link))
    params = parse_qsl(tracked.query, keep_blank_values=True)

    assert [value for key, value in params if key == "keep"] == ["first", "second"]
    assert dict(params)["utm_campaign"] == "build-launch-1"
    assert dict(params)["utm_content"] == "build-1-variant-a"
    assert tracked.fragment == "specs"
