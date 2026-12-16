from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.services.amazon_catalog_search import search_amazon_catalog_with_offers
from app.services.amazon_sp_api import AmazonSPAPI, AmazonSPAPIError


@pytest.mark.asyncio
async def test_catalog_page_token_is_forwarded_to_sp_api():
    client = AmazonSPAPI()
    response = SimpleNamespace(json=lambda: {"items": [], "pagination": {}})
    with patch.object(client, "_request", AsyncMock(return_value=response)) as request:
        await client.search_catalog_items_by_keywords("example query", page_token="next-token")

    request.assert_awaited_once_with(
        "GET",
        "/catalog/2022-04-01/items",
        params={
            "marketplaceIds": client.marketplace_id,
            "keywords": "example,query",
            "keywordsLocale": "en_GB",
            "locale": "en_GB",
            "includedData": "summaries,identifiers,images,attributes",
            "pageSize": 20,
            "pageToken": "next-token",
        },
    )


@pytest.mark.asyncio
async def test_catalog_search_preserves_next_page_token_and_reports_pagination_metadata():
    client = SimpleNamespace(
        configured=True,
        search_catalog_items_by_keywords=AsyncMock(return_value={
            "items": [{"asin": "B000000000", "summaries": [{"itemName": "Example"}]}],
            "numberOfResults": 46,
            "pagination": {"nextToken": "continuation-token"},
        }),
        get_competitive_summaries=AsyncMock(return_value={"responses": []}),
    )

    result = await search_amazon_catalog_with_offers(client, "example")

    assert result["nextPageToken"] == "continuation-token"
    assert result["diagnostics"]["catalogResultEstimate"] == 46
    assert result["diagnostics"]["hasNextPageToken"] is True


@pytest.mark.asyncio
async def test_catalog_search_filters_and_caps_candidates_before_pricing():
    client = SimpleNamespace(
        configured=True,
        search_catalog_items_by_keywords=AsyncMock(return_value={
            "items": [
                {"asin": "B000000001", "summaries": [{"itemName": "AMD Ryzen 7 CPU"}]},
                {"asin": "B000000002", "summaries": [{"itemName": "Intel Core CPU"}]},
            ],
            "pagination": {"nextToken": "next-page"},
        }),
        get_competitive_summaries=AsyncMock(return_value={"responses": []}),
    )

    result = await search_amazon_catalog_with_offers(client, "AMD CPU", candidate_limit=1)

    client.get_competitive_summaries.assert_awaited_once_with(["B000000001"])
    assert result["nextPageToken"] == "next-page"
    assert result["diagnostics"]["eligibleCandidates"] == 1


@pytest.mark.asyncio
async def test_competitive_summary_retries_quota_throttle_and_learns_rate_header():
    client = AmazonSPAPI()
    response = SimpleNamespace(
        headers={"x-amzn-RateLimit-Limit": "0.5"},
        json=lambda: {"responses": []},
    )
    with (
        patch("app.services.amazon_sp_api._competitive_summary_interval_seconds", 0),
        patch("app.services.amazon_sp_api._competitive_summary_next_request_at", 0),
        patch.object(client, "_request", AsyncMock(side_effect=[
            AmazonSPAPIError("throttled", status_code=429, retry_after_seconds=5),
            response,
        ])) as request,
        patch("app.services.amazon_sp_api.asyncio.sleep", AsyncMock()) as sleep,
    ):
        result = await client.get_competitive_summaries(["B000000000"])

    assert result == {"responses": []}
    assert request.await_count == 2
    assert sleep.await_count == 1
    assert sleep.await_args.args[0] == pytest.approx(5, abs=0.1)
    assert request.await_args_list[0].args == (
        "POST", "/batches/products/pricing/2022-05-01/items/competitiveSummary"
    )


@pytest.mark.asyncio
async def test_competitive_summary_retries_transient_oauth_transport_failure():
    client = AmazonSPAPI()
    response = SimpleNamespace(
        headers={"x-amzn-RateLimit-Limit": "0.5"},
        json=lambda: {"responses": []},
    )
    with (
        patch("app.services.amazon_sp_api._competitive_summary_interval_seconds", 0),
        patch("app.services.amazon_sp_api._competitive_summary_next_request_at", 0),
        patch.object(client, "_request", AsyncMock(side_effect=[httpx.RemoteProtocolError("disconnected"), response])) as request,
        patch("app.services.amazon_sp_api.asyncio.sleep", AsyncMock()) as sleep,
    ):
        result = await client.get_competitive_summaries(["B000000000"])

    assert result == {"responses": []}
    assert request.await_count == 2
    assert sleep.await_count == 1


@pytest.mark.asyncio
async def test_competitive_summary_retries_transient_server_errors():
    client = AmazonSPAPI()
    response = SimpleNamespace(headers={}, json=lambda: {"responses": []})
    with (
        patch("app.services.amazon_sp_api._competitive_summary_interval_seconds", 0),
        patch("app.services.amazon_sp_api._competitive_summary_next_request_at", 0),
        patch.object(client, "_request", AsyncMock(side_effect=[
            AmazonSPAPIError("temporary upstream error", status_code=500), response,
        ])) as request,
        patch("app.services.amazon_sp_api.asyncio.sleep", AsyncMock()),
    ):
        result = await client.get_competitive_summaries(["B000000000"])

    assert result == {"responses": []}
    assert request.await_count == 2


@pytest.mark.asyncio
async def test_final_competitive_summary_throttle_preserves_retry_after_for_next_search():
    client = AmazonSPAPI()
    throttled = AmazonSPAPIError("throttled", status_code=429, retry_after_seconds=120)
    with (
        patch("app.services.amazon_sp_api._competitive_summary_interval_seconds", 0),
        patch("app.services.amazon_sp_api._competitive_summary_next_request_at", 0),
        patch("app.services.amazon_sp_api.time.monotonic", return_value=100),
        patch.object(client, "_request", AsyncMock(side_effect=[throttled, throttled, throttled])),
        patch("app.services.amazon_sp_api.asyncio.sleep", AsyncMock()) as sleep,
    ):
        with pytest.raises(AmazonSPAPIError, match="throttled"):
            await client.get_competitive_summaries(["B000000000"])
        from app.services import amazon_sp_api

        assert amazon_sp_api._competitive_summary_next_request_at == 220
        assert sleep.await_count == 2
