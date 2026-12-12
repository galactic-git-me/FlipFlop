from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.amazon_catalog_search import search_amazon_catalog_with_offers
from app.services.amazon_sp_api import AmazonSPAPI, AmazonSPAPIError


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
            AmazonSPAPIError("throttled", status_code=429, retry_after_seconds=0),
            response,
        ])) as request,
    ):
        result = await client.get_competitive_summaries(["B000000000"])

    assert result == {"responses": []}
    assert request.await_count == 2
    assert request.await_args_list[0].args == (
        "POST", "/batches/products/pricing/2022-05-01/items/competitiveSummary"
    )
