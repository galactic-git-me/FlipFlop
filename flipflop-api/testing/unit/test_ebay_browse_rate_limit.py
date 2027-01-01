from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.services import ebay_browse


def test_retry_after_parses_seconds_and_caps_provider_value() -> None:
    assert ebay_browse._parse_retry_after("90") == 90
    assert ebay_browse._parse_retry_after("999999") == ebay_browse._RATE_LIMIT_RETRY_AFTER_MAX_S
    assert ebay_browse._parse_retry_after("0") is None


def test_retry_after_parses_http_date() -> None:
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)

    assert ebay_browse._parse_retry_after(
        "Mon, 14 Dec 2026 12:05:00 GMT", now=now
    ) == 300


@pytest.mark.asyncio
async def test_rate_limit_opens_shared_cooldown_and_short_circuits_next_request(monkeypatch) -> None:
    calls = 0

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, *_args, **_kwargs):
            nonlocal calls
            calls += 1
            return httpx.Response(429, headers={"Retry-After": "3600"})

    monkeypatch.setattr(ebay_browse, "_consecutive_429_failures", 0)
    monkeypatch.setattr(ebay_browse, "_circuit_open_until", 0.0)
    monkeypatch.setattr(ebay_browse, "_wait_for_api_slot", lambda: _no_wait())
    monkeypatch.setattr(ebay_browse.httpx, "AsyncClient", lambda **_kwargs: FakeClient())

    with pytest.raises(ebay_browse.EbayRateLimitedError) as first:
        await ebay_browse._search("token", "AMD CPU", "USED", min_price=0)
    assert first.value.retry_after_seconds == pytest.approx(3600, abs=2)

    with pytest.raises(ebay_browse.EbayRateLimitedError) as second:
        await ebay_browse._search("token", "Intel CPU", "USED", min_price=0)

    assert second.value.retry_after_seconds > 3500
    assert calls == 1


async def _no_wait() -> None:
    return None


@pytest.mark.asyncio
async def test_missing_retry_after_uses_exponential_cooldown(monkeypatch) -> None:
    now = 1_000.0
    calls = 0

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, *_args, **_kwargs):
            nonlocal calls
            calls += 1
            return httpx.Response(429)

    monkeypatch.setattr(ebay_browse, "_consecutive_429_failures", 0)
    monkeypatch.setattr(ebay_browse, "_circuit_open_until", 0.0)
    monkeypatch.setattr(ebay_browse, "_EBAY_API_MAX_RETRIES", 0)
    monkeypatch.setattr(ebay_browse, "_wait_for_api_slot", lambda: _no_wait())
    monkeypatch.setattr(ebay_browse, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(ebay_browse.httpx, "AsyncClient", lambda **_kwargs: FakeClient())

    with pytest.raises(ebay_browse.EbayRateLimitedError) as first:
        await ebay_browse._search("token", "AMD CPU", "USED", min_price=0)
    assert first.value.retry_after_seconds == pytest.approx(60, abs=1)

    now += 61
    with pytest.raises(ebay_browse.EbayRateLimitedError) as second:
        await ebay_browse._search("token", "Intel CPU", "USED", min_price=0)

    assert second.value.retry_after_seconds == pytest.approx(120, abs=1)
    assert calls == 2
