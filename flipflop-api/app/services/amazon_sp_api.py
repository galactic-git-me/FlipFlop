"""Small, server-side Amazon SP-API client used by cross-listing.

The client deliberately keeps credentials and refresh-token exchange out of
the admin browser. Amazon's Listings Items API is schema-driven; this module
creates the common listing attributes and returns Amazon's validation details
when a category or approval requirement still needs seller action.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote
from typing import Any

import httpx

from app.config import get_settings


_COMPETITIVE_SUMMARY_DEFAULT_RATE = 0.033
_competitive_summary_interval_seconds = 1 / _COMPETITIVE_SUMMARY_DEFAULT_RATE
_competitive_summary_next_request_at = 0.0
_competitive_summary_lock = asyncio.Lock()


class AmazonSPAPIError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        details: Any = None,
        retry_after_seconds: float | None = None,
        rate_limit_per_second: float | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.details = details
        self.retry_after_seconds = retry_after_seconds
        self.rate_limit_per_second = rate_limit_per_second

    def safe_diagnostics(self) -> dict[str, Any]:
        """Return only bounded Amazon error codes/messages, never raw bodies."""
        raw_errors = self.details.get("errors") if isinstance(self.details, dict) else None
        errors: list[dict[str, str]] = []
        if isinstance(raw_errors, list):
            for row in raw_errors[:3]:
                if not isinstance(row, dict):
                    continue
                safe: dict[str, str] = {}
                for key in ("code", "message", "details"):
                    value = row.get(key)
                    if isinstance(value, str):
                        # Strip control characters and cap server-provided text.
                        cleaned = " ".join(value.split())[:240]
                        if cleaned:
                            safe[key] = cleaned
                if safe:
                    errors.append(safe)
        return {"statusCode": self.status_code, "errors": errors}


class AmazonSPAPI:
    def __init__(self) -> None:
        settings = get_settings()
        self.client_id = settings.amazon_sp_api_client_id
        self.client_secret = settings.amazon_sp_api_client_secret
        self.refresh_token = settings.amazon_sp_api_refresh_token
        self.seller_id = settings.amazon_sp_api_seller_id
        self.marketplace_id = settings.amazon_sp_api_marketplace_id
        self.environment = settings.amazon_sp_api_environment.lower()
        self.endpoint = (
            settings.amazon_sp_api_sandbox_endpoint
            if self.environment == "sandbox"
            else settings.amazon_sp_api_endpoint
        ).rstrip("/")

    @property
    def configured(self) -> bool:
        return all((self.client_id, self.client_secret, self.refresh_token, self.seller_id, self.marketplace_id, self.endpoint))

    async def _access_token(self, client: httpx.AsyncClient) -> str:
        if not self.configured:
            raise AmazonSPAPIError("Amazon SP-API credentials are not configured on the API service.")
        response = await client.post(
            "https://api.amazon.com/auth/o2/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
        )
        if response.status_code >= 400:
            raise AmazonSPAPIError("Amazon rejected the refresh token.", status_code=response.status_code, details=_json(response))
        token = response.json().get("access_token")
        if not token:
            raise AmazonSPAPIError("Amazon token response did not contain an access token.", details=_json(response))
        return token

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        timeout = httpx.Timeout(45.0, connect=15.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            token = await self._access_token(client)
            headers = {"x-amz-access-token": token, "accept": "application/json"}
            if "json" in kwargs:
                headers["content-type"] = "application/json"
            response = await client.request(method, f"{self.endpoint}{path}", headers=headers, **kwargs)
        if response.status_code >= 400:
            try:
                retry_after = float(response.headers.get("Retry-After", ""))
            except (TypeError, ValueError):
                try:
                    retry_date = parsedate_to_datetime(response.headers.get("Retry-After", ""))
                    retry_after = max(0.0, (retry_date - datetime.now(timezone.utc)).total_seconds())
                except (TypeError, ValueError, OverflowError):
                    retry_after = None
            try:
                rate_limit = float(response.headers.get("x-amzn-RateLimit-Limit", ""))
            except (TypeError, ValueError):
                rate_limit = None
            raise AmazonSPAPIError(
                f"Amazon SP-API {method} {path} returned HTTP {response.status_code}.",
                status_code=response.status_code,
                details=_json(response),
                retry_after_seconds=retry_after if retry_after is not None and retry_after >= 0 else None,
                rate_limit_per_second=rate_limit if rate_limit is not None and rate_limit > 0 else None,
            )
        return response

    async def status(self) -> dict[str, Any]:
        response = await self._request("GET", "/sellers/v1/marketplaceParticipations")
        payload = _json(response) or {}
        participations = payload.get("payload", [])
        matching = next((item for item in participations if item.get("marketplace", {}).get("id") == self.marketplace_id), None)
        return {
            "connected": True,
            "environment": self.environment,
            "seller_id": self.seller_id,
            "marketplace_id": self.marketplace_id,
            "marketplace_found": matching is not None,
            "marketplace": matching,
        }

    async def get_listing(self, *, sku: str) -> dict[str, Any]:
        """Read the listing after an upsert so we can obtain its ASIN."""
        response = await self._request(
            "GET",
            f"/listings/2021-08-01/items/{self.seller_id}/{sku}",
            params={
                "marketplaceIds": self.marketplace_id,
                "includedData": "summaries,identifiers,issues",
            },
        )
        return _json(response) or {}

    async def withdraw_listing(self, *, sku: str) -> bool:
        """Request deletion, then require a read-back before claiming withdrawal."""
        try:
            current = await self.get_listing(sku=sku)
        except AmazonSPAPIError as exc:
            if exc.status_code == 404:
                return True
            raise
        if not any("BUYABLE" in (s.get("status") or []) for s in current.get("summaries", [])):
            return True
        await self._request("DELETE", f"/listings/2021-08-01/items/{quote(self.seller_id, safe='')}/{quote(sku, safe='')}", params={"marketplaceIds": self.marketplace_id})
        try:
            current = await self.get_listing(sku=sku)
        except AmazonSPAPIError as exc:
            if exc.status_code == 404:
                return True
            raise
        return not any("BUYABLE" in (s.get("status") or []) for s in current.get("summaries", []))

    async def paid_orders_by_sku(self) -> dict[str, str]:
        """Orders v2026-01-01: exact SKU/order identity, without buyer PII."""
        params = {"marketplaceIds": self.marketplace_id, "createdAfter": (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),
            "fulfillmentStatuses": "UNSHIPPED,PARTIALLY_SHIPPED,SHIPPED", "includedData": "FULFILLMENT", "maxResultsPerPage": 100}
        found = {}
        for _ in range(5):
            data = _json(await self._request("GET", "/orders/2026-01-01/orders", params=params)) or {}
            for order in data.get("orders", []):
                if (order.get("fulfillment") or {}).get("fulfillmentStatus") not in {"UNSHIPPED", "PARTIALLY_SHIPPED", "SHIPPED"}:
                    continue
                for item in order.get("orderItems", []):
                    sku = (item.get("product") or {}).get("sellerSku")
                    if sku and order.get("orderId") and item.get("quantityOrdered", 0) > 0:
                        found[sku] = order["orderId"]
            token = (data.get("pagination") or {}).get("nextToken")
            if not token:
                return found
            params["paginationToken"] = token
        raise AmazonSPAPIError("Amazon order scan exceeded its bounded history window; review the account before inferring sale status")

    async def search_catalog_items_by_asin(self, asins: list[str]) -> dict[str, Any]:
        """Read exact Amazon catalogue attributes for up to 20 ASINs.

        Catalog Items attributes and normalized dimensions are distinct from a
        seller offer: callers must still capture stock, price and delivery from
        the selected product page. Amazon requires the Product Listing role.
        """
        normalized=list(dict.fromkeys(str(value).strip().upper() for value in asins))
        if not normalized or len(normalized)>20 or any(not re.fullmatch(r'[A-Z0-9]{10}',value) for value in normalized):
            raise AmazonSPAPIError("Catalog Items lookup requires one to twenty valid ASINs.")
        response=await self._request("GET","/catalog/2022-04-01/items",params={
            "marketplaceIds":self.marketplace_id,
            "identifiers":",".join(normalized),
            "identifiersType":"ASIN",
            "includedData":"attributes,dimensions,identifiers,summaries",
        })
        payload=_json(response) or {}
        return payload if isinstance(payload,dict) else {}

    async def search_catalog_items_by_keywords(self, query: str, *, page_token: str | None = None) -> dict[str, Any]:
        """Search the UK Amazon catalog by keywords; offer pricing is separate."""
        normalized = " ".join(query.split())
        if not normalized or len(normalized) > 200:
            raise AmazonSPAPIError("Amazon Catalog Items keyword search requires a query of 1 to 200 characters.", status_code=422)
        params: dict[str, Any] = {
            "marketplaceIds": self.marketplace_id,
            # SP-API defines keywords as a CSV query array, not a phrase
            # string. Send each search token as an array element.
            "keywords": ",".join(normalized.split()),
            "keywordsLocale": "en_GB",
            "locale": "en_GB",
            "includedData": "summaries,identifiers,images,attributes",
            "pageSize": 20,
        }
        if page_token:
            params["pageToken"] = page_token
        for attempt in range(3):
            try:
                response = await self._request("GET", "/catalog/2022-04-01/items", params=params)
                break
            except httpx.TransportError:
                if attempt == 2:
                    raise AmazonSPAPIError(
                        "Amazon Catalog Items request failed after transient connection retries.",
                        status_code=503,
                    ) from None
                await asyncio.sleep(1.0 * (attempt + 1))
            except AmazonSPAPIError as error:
                if error.status_code not in {429, 500, 502, 503, 504} or attempt == 2:
                    raise
                if error.status_code == 429 and error.retry_after_seconds is not None:
                    delay = error.retry_after_seconds
                else:
                    delay = min(error.retry_after_seconds or (1.0 * (attempt + 1)), 8.0)
                await asyncio.sleep(max(0.0, delay))
        payload = _json(response) or {}
        return payload if isinstance(payload, dict) else {}

    async def get_competitive_summaries(self, asins: list[str]) -> dict[str, Any]:
        """Fetch new consumer offer prices for up to 20 catalog ASINs."""
        normalized = list(dict.fromkeys(str(value).strip().upper() for value in asins))
        if not normalized or len(normalized) > 20 or any(not re.fullmatch(r"[A-Z0-9]{10}", value) for value in normalized):
            raise AmazonSPAPIError("Amazon competitive pricing requires one to twenty valid ASINs.", status_code=422)
        global _competitive_summary_interval_seconds, _competitive_summary_next_request_at
        request_body = {"requests": [
                {
                    "asin": asin,
                    "marketplaceId": self.marketplace_id,
                    "includedData": ["featuredBuyingOptions", "lowestPricedOffers"],
                    "lowestPricedOffersInputs": [{"itemCondition": "New", "offerType": "Consumer"}],
                    "uri": "/products/pricing/2022-05-01/items/competitiveSummary",
                    "method": "GET",
                }
                for asin in normalized
            ]}
        async with _competitive_summary_lock:
            for attempt in range(3):
                delay = _competitive_summary_next_request_at - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                _competitive_summary_next_request_at = time.monotonic() + _competitive_summary_interval_seconds
                try:
                    response = await self._request(
                        "POST",
                        "/batches/products/pricing/2022-05-01/items/competitiveSummary",
                        json=request_body,
                    )
                except httpx.TransportError:
                    cooldown = max(
                        _competitive_summary_interval_seconds,
                        min(2 ** attempt, 8.0),
                    )
                    _competitive_summary_next_request_at = max(
                        _competitive_summary_next_request_at,
                        time.monotonic() + cooldown,
                    )
                    if attempt == 2:
                        raise AmazonSPAPIError(
                            "Amazon Competitive Summary request failed after transient connection retries.",
                            status_code=503,
                        ) from None
                    continue
                except AmazonSPAPIError as error:
                    if error.rate_limit_per_second:
                        _competitive_summary_interval_seconds = 1 / error.rate_limit_per_second
                    if error.status_code not in {429, 500, 502, 503, 504} or attempt == 2:
                        raise
                    retry_delay = (
                        error.retry_after_seconds
                        if error.retry_after_seconds is not None
                        else min(2 ** attempt, 8.0)
                    )
                    cooldown = max(_competitive_summary_interval_seconds, retry_delay)
                    _competitive_summary_next_request_at = max(
                        _competitive_summary_next_request_at,
                        time.monotonic() + cooldown,
                    )
                    if attempt == 2:
                        raise
                    continue

                try:
                    rate_limit = float(response.headers.get("x-amzn-RateLimit-Limit", ""))
                except (AttributeError, TypeError, ValueError):
                    rate_limit = 0
                if rate_limit > 0:
                    _competitive_summary_interval_seconds = 1 / rate_limit
                    _competitive_summary_next_request_at = max(
                        _competitive_summary_next_request_at,
                        time.monotonic() + _competitive_summary_interval_seconds,
                    )
                payload = _json(response) or {}
                break
        return payload if isinstance(payload, dict) else {}

    async def get_catalog_item_by_asin(self, asin: str) -> dict[str, Any]:
        """Return one exact Catalog Items match, never a neighboring result."""
        normalized = str(asin).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{10}", normalized):
            raise AmazonSPAPIError("Catalog Items lookup requires a valid ASIN.", status_code=422)
        payload = await self.search_catalog_items_by_asin([normalized])
        item = next(
            (
                candidate
                for candidate in payload.get("items", [])
                if isinstance(candidate, dict)
                and str(candidate.get("asin") or "").strip().upper() == normalized
            ),
            None,
        )
        if item is None:
            raise AmazonSPAPIError(
                f"Amazon Catalog Items did not return the requested ASIN {normalized}.",
                status_code=404,
            )
        return item

    async def upsert_listing(self, *, sku: str, title: str, description: str, bullet_points: list[str], price: float, quantity: int, condition: str, images: list[str]) -> dict[str, Any]:
        if not sku.strip():
            raise AmazonSPAPIError("Amazon listing SKU cannot be empty.")
        if price <= 0:
            raise AmazonSPAPIError("Amazon listing price must be greater than zero.")
        if not images or any(not url.startswith(("https://", "http://")) for url in images):
            raise AmazonSPAPIError("Amazon requires at least one publicly reachable product image URL.")
        from app.services.channel_images import prepare_channel_urls, require_public_images
        try:
            images = await prepare_channel_urls(images[:10], "amazon")
            await require_public_images(images, "amazon")
        except (ValueError, OSError) as exc:
            raise AmazonSPAPIError(str(exc)) from exc

        attributes: dict[str, Any] = {
            "item_name": [{"value": title[:200], "language_tag": "en_GB", "marketplace_id": self.marketplace_id}],
            "brand": [{"value": "FlipFlop", "language_tag": "en_GB", "marketplace_id": self.marketplace_id}],
            "manufacturer": [{"value": "FlipFlop", "language_tag": "en_GB", "marketplace_id": self.marketplace_id}],
            "product_description": [{"value": description[:2000], "language_tag": "en_GB", "marketplace_id": self.marketplace_id}],
            "bullet_point": [{"value": value[:500], "language_tag": "en_GB", "marketplace_id": self.marketplace_id} for value in bullet_points[:5] if value.strip()],
            "condition_type": [{"value": _condition(condition), "marketplace_id": self.marketplace_id}],
            "fulfillment_availability": [{"fulfillment_channel_code": "DEFAULT", "quantity": max(0, quantity)}],
            "purchasable_offer": [{"currency": "GBP", "our_price": [{"schedule": [{"value_with_tax": round(price, 2)}]}], "marketplace_id": self.marketplace_id}],
        }
        # Amazon supports one main product image plus up to nine secondary
        # product images for Listings Items. Keep the canonical order and
        # ignore anything beyond Amazon's supported limit.
        for index, image in enumerate(images[:10]):
            attribute = "main_product_image_locator" if index == 0 else f"other_product_image_locator_{index}"
            attributes[attribute] = [{"media_location": image, "marketplace_id": self.marketplace_id}]
        response = await self._request(
            "PUT",
            f"/listings/2021-08-01/items/{self.seller_id}/{sku}",
            params={"marketplaceIds": self.marketplace_id, "requirements": "LISTING"},
            json={"productType": get_settings().amazon_sp_api_product_type, "requirements": "LISTING", "attributes": attributes},
        )
        return _json(response) or {}


def _condition(value: str) -> str:
    normalized = value.lower().replace("_", " ")
    if "like new" in normalized or "excellent" in normalized:
        return "used_like_new"
    if "very good" in normalized:
        return "used_very_good"
    if "good" in normalized:
        return "used_good"
    return "used_acceptable"


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return {"raw": response.text[:1000]}
