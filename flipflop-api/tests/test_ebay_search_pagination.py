"""Regression coverage for extension-facing eBay pagination."""

from unittest.mock import AsyncMock, patch

import pytest

from app.api.gem_radar import ebay_search


@pytest.mark.asyncio
async def test_short_normalized_ebay_page_still_has_next_page() -> None:
    """Filtered results must not make a full raw eBay page look terminal."""
    listing = {
        "url": "https://www.ebay.co.uk/itm/123",
        "title": "AMD Ryzen Processor",
        "condition": "Used",
        "price": 100.0,
        "image_url": None,
    }
    normalized_page = [listing.copy() for _ in range(96)]

    with patch(
        "app.services.ebay_browse.search_active_listings",
        new=AsyncMock(return_value=normalized_page),
    ):
        result = await ebay_search(query="AMD CPU", page=1, limit=100, _=None)

    assert result["count"] == 96
    assert result["hasNextPage"] is True


@pytest.mark.asyncio
async def test_explicit_offset_does_not_change_when_page_limit_shrinks() -> None:
    """The extension's budget-limited page size must not rewind eBay pagination."""
    listing = {
        "url": "https://www.ebay.co.uk/itm/123",
        "title": "AMD Ryzen Processor",
        "condition": "Used",
        "price": 100.0,
        "image_url": None,
    }

    with patch(
        "app.services.ebay_browse.search_active_listings",
        new=AsyncMock(return_value=[listing]),
    ) as search:
        result = await ebay_search(query="AMD CPU", page=6, limit=2, offset=502, _=None)

    search.assert_awaited_once_with("AMD CPU", min_price=0, limit=2, offset=502)
    assert result["count"] == 1


@pytest.mark.asyncio
async def test_rate_limited_ebay_search_is_not_reported_as_empty_success() -> None:
    from app.services.ebay_browse import EbayRateLimitedError

    with patch(
        "app.services.ebay_browse.search_active_listings",
        new=AsyncMock(side_effect=EbayRateLimitedError(1800)),
    ):
        result = await ebay_search(query="AMD CPU", page=1, limit=100, _=None)

    assert result["success"] is False
    assert result["rateLimited"] is True
    assert result["retryAfterSeconds"] == 1800
    assert result["count"] == 0
