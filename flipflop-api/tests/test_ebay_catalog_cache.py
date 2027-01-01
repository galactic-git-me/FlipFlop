from types import SimpleNamespace

import httpx
import pytest

from app.services import ebay_catalog


@pytest.mark.asyncio
async def test_review_cache_uses_bounded_memory_when_redis_is_unconfigured(monkeypatch):
    monkeypatch.setattr(ebay_catalog, "get_settings", lambda: SimpleNamespace(redis_url=""))
    cache = ebay_catalog.EbayCatalogReviewCache()
    await cache.connect()

    reviews = ebay_catalog.ProductReviews(average_rating=4.7, review_count=82)
    await cache.set("epid-1", reviews)
    await cache.set("epid-2", ebay_catalog._EMPTY)

    assert await cache.get("epid-1") == reviews
    assert await cache.get("epid-2") == ebay_catalog._EMPTY
    assert cache._memory["epid-1"][0] - cache._memory["epid-2"][0] > 6 * 24 * 60 * 60
    assert len(cache._memory) <= ebay_catalog._MEMORY_CACHE_MAX_ENTRIES


@pytest.mark.asyncio
async def test_repeated_catalog_403_opens_circuit_and_stops_requests(monkeypatch):
    monkeypatch.setattr(ebay_catalog, "_catalog_failure_streak", 0)
    monkeypatch.setattr(ebay_catalog, "_catalog_circuit_open_until", 0.0)
    monkeypatch.setattr(ebay_catalog, "_ebay_api_root", lambda: "https://api.ebay.com")
    requests = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(403, request=request, json={"error": "forbidden"})

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        ebay_catalog.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(transport=httpx.MockTransport(respond), **kwargs),
    )

    for index in range(8):
        result = await ebay_catalog._fetch_product_reviews("test-token", f"epid-{index}")
        assert result == ebay_catalog._EMPTY

    assert requests == ebay_catalog._FAILURE_STREAK_THRESHOLD
    assert ebay_catalog._catalog_circuit_is_open()
