"""eBay Catalog API client for product review ratings.

Fetches aggregate review data (average rating + review count) for a catalog
product identified by its epid — a different endpoint from the Browse API
used by ebay_browse.py (which only returns live-listing prices, no review
data). Only ever called for SUPER_GEM/GEM-classified listings (see
phase2_runner.py) since it's a per-epid external call with its own rate
limit, gated behind a 7-day Redis cache mirroring sold_comps_cache.py's
pattern rather than a new caching mechanism.

Reference: https://developer.ebay.com/api-docs/commerce/catalog/resources/product/methods/getProduct
"""
from __future__ import annotations

import json
import asyncio
import time
from collections import OrderedDict
from dataclasses import dataclass

import httpx
import redis.asyncio as redis
import structlog

from app.api.ebay_compliance import _get_app_token, _ebay_api_root
from app.config import get_settings

log = structlog.get_logger(__name__)

_MARKETPLACE_ID = "EBAY_GB"
_CACHE_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days — mirrors sold_comps_cache.py
_NEGATIVE_CACHE_TTL_SECONDS = 5 * 60
_MEMORY_CACHE_MAX_ENTRIES = 10_000
_CACHE_KEY_PREFIX = "ebay_catalog_reviews:"
_FAILURE_STREAK_THRESHOLD = 3
_ACCESS_FAILURE_COOLDOWN_SECONDS = 15 * 60
_TRANSIENT_FAILURE_COOLDOWN_SECONDS = 60

_catalog_failure_streak = 0
_catalog_circuit_open_until = 0.0


@dataclass
class ProductReviews:
    average_rating: float | None
    review_count: int | None


_EMPTY = ProductReviews(average_rating=None, review_count=None)


class EbayCatalogReviewCache:
    """Use Redis when configured, with a bounded process-local fallback.

    Review enrichment is optional and can run across thousands of historical
    listings during Phase 2. Without the local fallback, an absent Redis URL
    turns every sweep into one eBay request per matching listing.
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._redis: redis.Redis | None = None
        self._memory: OrderedDict[str, tuple[float, ProductReviews]] = OrderedDict()

    async def connect(self) -> None:
        if not self._settings.redis_url:
            log.info("ebay_catalog_cache.memory_fallback_enabled", max_entries=_MEMORY_CACHE_MAX_ENTRIES)
            return
        try:
            self._redis = await redis.from_url(self._settings.redis_url, decode_responses=True)
            await self._redis.ping()
            log.info("ebay_catalog_cache.connected")
        except Exception as exc:
            log.warning("ebay_catalog_cache.connection_failed", error=str(exc))
            self._redis = None

    async def get(self, epid: str) -> ProductReviews | None:
        now = time.monotonic()
        memory_entry = self._memory.get(epid)
        if memory_entry is not None:
            expires_at, reviews = memory_entry
            if expires_at > now:
                self._memory.move_to_end(epid)
                return reviews
            self._memory.pop(epid, None)

        if not self._redis:
            return None
        try:
            raw = await self._redis.get(f"{_CACHE_KEY_PREFIX}{epid}")
            if not raw:
                return None
            data = json.loads(raw)
            reviews = ProductReviews(average_rating=data.get("average_rating"), review_count=data.get("review_count"))
            ttl = _cache_ttl(reviews)
            self._remember(epid, reviews, ttl)
            return reviews
        except Exception as exc:
            log.warning("ebay_catalog_cache.get_failed", epid=epid, error=str(exc))
            return None

    def _remember(self, epid: str, reviews: ProductReviews, ttl: int) -> None:
        self._memory[epid] = (time.monotonic() + ttl, reviews)
        self._memory.move_to_end(epid)
        while len(self._memory) > _MEMORY_CACHE_MAX_ENTRIES:
            self._memory.popitem(last=False)

    async def set(self, epid: str, reviews: ProductReviews) -> None:
        ttl = _cache_ttl(reviews)
        self._remember(epid, reviews, ttl)
        if not self._redis:
            return
        try:
            data = {"average_rating": reviews.average_rating, "review_count": reviews.review_count}
            await self._redis.setex(f"{_CACHE_KEY_PREFIX}{epid}", ttl, json.dumps(data))
        except Exception as exc:
            log.warning("ebay_catalog_cache.set_failed", epid=epid, error=str(exc))


def _cache_ttl(reviews: ProductReviews) -> int:
    if reviews.average_rating is not None and reviews.review_count is not None:
        return _CACHE_TTL_SECONDS
    return _NEGATIVE_CACHE_TTL_SECONDS


_cache_instance: EbayCatalogReviewCache | None = None
_cache_lock = asyncio.Lock()


async def _get_cache() -> EbayCatalogReviewCache:
    global _cache_instance
    if _cache_instance is None:
        async with _cache_lock:
            if _cache_instance is None:
                _cache_instance = EbayCatalogReviewCache()
                await _cache_instance.connect()
    return _cache_instance


def _catalog_circuit_is_open() -> bool:
    return _catalog_circuit_open_until > time.monotonic()


def _record_catalog_failure(*, reason: str, cooldown_seconds: int) -> None:
    global _catalog_failure_streak, _catalog_circuit_open_until
    _catalog_failure_streak += 1
    if _catalog_failure_streak < _FAILURE_STREAK_THRESHOLD:
        return
    _catalog_circuit_open_until = time.monotonic() + cooldown_seconds
    _catalog_failure_streak = 0
    log.warning(
        "ebay_catalog.circuit_opened",
        reason=reason,
        cooldown_seconds=cooldown_seconds,
    )


async def _fetch_product_reviews(token: str, epid: str) -> ProductReviews:
    global _catalog_failure_streak, _catalog_circuit_open_until
    if _catalog_circuit_is_open():
        return _EMPTY

    root = _ebay_api_root()
    url = f"{root}/commerce/catalog/v1_beta/product/{epid}"
    headers = {
        "Authorization": f"Bearer {token}",
        "X-EBAY-C-MARKETPLACE-ID": _MARKETPLACE_ID,
    }
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        log.warning("ebay_catalog.request_failed", epid=epid, error=str(exc))
        _record_catalog_failure(reason="transport", cooldown_seconds=_TRANSIENT_FAILURE_COOLDOWN_SECONDS)
        return _EMPTY

    if resp.status_code != 200:
        if resp.status_code in {401, 403}:
            _record_catalog_failure(reason=f"http_{resp.status_code}", cooldown_seconds=_ACCESS_FAILURE_COOLDOWN_SECONDS)
        elif resp.status_code == 429:
            _catalog_circuit_open_until = time.monotonic() + _TRANSIENT_FAILURE_COOLDOWN_SECONDS
            _catalog_failure_streak = 0
            log.warning("ebay_catalog.circuit_opened", reason="http_429", cooldown_seconds=_TRANSIENT_FAILURE_COOLDOWN_SECONDS)
        elif resp.status_code >= 500:
            _record_catalog_failure(reason=f"http_{resp.status_code}", cooldown_seconds=_TRANSIENT_FAILURE_COOLDOWN_SECONDS)
        else:
            _catalog_failure_streak = 0
        log.warning("ebay_catalog.get_product_failed", epid=epid, status=resp.status_code)
        return _EMPTY

    _catalog_failure_streak = 0
    _catalog_circuit_open_until = 0.0

    review_rating = (resp.json() or {}).get("reviewRating") or {}
    try:
        average_rating = float(review_rating["averageRating"]) if review_rating.get("averageRating") is not None else None
    except (ValueError, TypeError):
        average_rating = None
    try:
        review_count = int(review_rating["reviewCount"]) if review_rating.get("reviewCount") is not None else None
    except (ValueError, TypeError):
        review_count = None

    return ProductReviews(average_rating=average_rating, review_count=review_count)


async def get_product_reviews(epid: str) -> ProductReviews:
    """Fetch (cached, 7 days) average rating + review count for a catalog
    product. Callers must gate this to GEM/SUPER_GEM-classified listings
    (see phase2_runner.py) — it's an extra per-epid API call, not part of
    the free Browse API search response used for prices/seller feedback."""
    cache = await _get_cache()
    cached = await cache.get(epid)
    if cached is not None:
        return cached

    if _catalog_circuit_is_open():
        await cache.set(epid, _EMPTY)
        return _EMPTY

    token = await _get_app_token()
    if not token:
        log.warning("ebay_catalog.no_token")
        _record_catalog_failure(reason="missing_token", cooldown_seconds=_ACCESS_FAILURE_COOLDOWN_SECONDS)
        await cache.set(epid, _EMPTY)
        return _EMPTY

    reviews = await _fetch_product_reviews(token, epid)
    await cache.set(epid, reviews)
    return reviews
