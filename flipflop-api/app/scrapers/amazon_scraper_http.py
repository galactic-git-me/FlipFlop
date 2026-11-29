"""
Amazon UK Scraper - Direct HTTP client.

Uses a transparent standard HTTP client identity and stops on refusal/challenge.
"""

import asyncio
import httpx
import re
import structlog
from urllib.parse import quote_plus
from bs4 import BeautifulSoup
from typing import Optional

log = structlog.get_logger(__name__)

def _get_headers() -> dict:
    """Identify this as a normal HTTP client; do not rotate or impersonate browsers."""
    return {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-GB,en;q=0.9",
    }


async def fetch_amazon_listings_http(
    search_terms: list[str] | None = None,
    min_price: float = 10,
    max_price: float = 2500,
) -> list[dict]:
    """
    Fetch Amazon UK listings using a standard HTTP client.

    Returns list of dicts with: title, price, url, image_urls, condition
    """
    if not search_terms:
        search_terms = [
            "graphics card", "CPU", "DDR4 RAM", "DDR5 RAM",
            "NVMe SSD", "motherboard", "power supply", "PC case",
        ]

    all_results = []
    seen_urls = set()

    for term in search_terms:
        try:
            items = await _search_amazon_term_http(term, min_price, max_price)
            for item in items:
                url = item.get("url", "")
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    all_results.append(item)
        except Exception as exc:
            log.warning("amazon_http.term_error", term=term, error=str(exc))
        await asyncio.sleep(1.5)  # Keep a bounded, predictable request cadence.

    log.info("amazon_http.done", fetched=len(all_results), terms=len(search_terms))
    return all_results


async def _search_amazon_term_http(
    term: str,
    min_price: float,
    max_price: float,
) -> list[dict]:
    """Search Amazon UK for a single term using direct HTTP."""

    url = f"https://www.amazon.co.uk/s?k={quote_plus(term)}&i=computers"
    items = []

    max_retries = 2
    for attempt in range(max_retries):
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
                resp = await client.get(url, headers=_get_headers())

            if resp.status_code != 200:
                if resp.status_code in {401, 403, 429}:
                    log.warning(
                        "amazon_http.access_blocked",
                        term=term,
                        status=resp.status_code,
                        reason="Amazon refused the request; no retry or alternate identity used",
                    )
                    break
                log.warning(
                    "amazon_http.http_error",
                    term=term,
                    status=resp.status_code,
                    attempt=attempt + 1,
                )
                if attempt < max_retries - 1:
                    await asyncio.sleep(2.0)
                continue

            html = resp.text
            lowered = html[:120_000].lower()
            markers = ("captcha", "robot check", "enter the characters you see", "validatecaptcha", "sign in to continue", "cookie preferences", "privacy preferences", "consent preferences", "access denied")
            matched_marker = next((marker for marker in markers if marker in lowered), None)
            if matched_marker:
                log.warning("amazon_http.access_challenge", term=term, status=resp.status_code, reason=matched_marker)
                break
            if len(html) < 5000:  # Amazon pages are typically larger
                log.debug(
                    "amazon_http.small_response",
                    term=term,
                    size=len(html),
                    attempt=attempt + 1,
                )
                if attempt < max_retries - 1:
                    await asyncio.sleep(2.0)
                continue

            # Parse HTML with BeautifulSoup
            soup = BeautifulSoup(html, "html.parser")
            items = _extract_amazon_listings_from_html(soup, term, min_price, max_price)

            if items:  # Only log if we found results
                log.debug("amazon_http.fetch_pass", term=term, found=len(items))
                break  # Success
            if not items:
                card_count = len(soup.select('[data-component-type="s-search-result"]'))
                text = soup.get_text(" ", strip=True).lower()
                reason = "cards_present_but_extraction_failed" if card_count else "no_results" if "no results" in text or "did not match any products" in text else "unsupported_page_state"
                log.warning("amazon_http.collection_empty", term=term, reason=reason, card_count=card_count, final_url=str(resp.url), title=soup.title.get_text(strip=True)[:120] if soup.title else "")

        except Exception as exc:
            log.debug(
                "amazon_http.fetch_error",
                term=term,
                attempt=attempt + 1,
                error=str(exc),
            )
            if attempt < max_retries - 1:
                await asyncio.sleep(2.0)

    log.debug("amazon_http.term_done", term=term, found=len(items))
    return items


def _extract_amazon_listings_from_html(
    soup: BeautifulSoup, term: str, min_price: float, max_price: float
) -> list[dict]:
    """Extract product listings from Amazon search results HTML."""
    items = []
    seen = set()

    # Amazon search results use data-component-type="s-search-result"
    for result in soup.find_all("div", {"data-component-type": "s-search-result"}):
        try:
            # Search cards now include a brand h2 before the accessible
            # product-name h2; prefer the latter to avoid the useless title "AMD".
            title_el = result.select_one("h2[aria-label]") or result.find("h2")
            if not title_el:
                continue
            title = (title_el.get("aria-label") or title_el.get_text(strip=True))[:200]
            if not title:
                continue

            # URL
            link_el = result.select_one('a[href*="/dp/"], a[href*="/gp/product/"]')
            if not link_el:
                continue
            href = link_el.get("href", "")
            if not href.startswith("http"):
                href = "https://www.amazon.co.uk" + href if href.startswith("/") else ""
            if not href.startswith("http"):
                continue

            # Dedup
            url_key = href.split("?")[0]
            if url_key in seen:
                continue
            seen.add(url_key)

            # Price
            price_el = result.select_one(".a-price .a-offscreen")
            if price_el:
                price_text = price_el.get_text(strip=True).replace(",", "")
            else:
                whole_el = result.select_one(".a-price-whole")
                if not whole_el:
                    continue
                whole = re.sub(r"\D", "", whole_el.get_text())
                fraction_el = result.select_one(".a-price-fraction")
                fraction = re.sub(r"\D", "", fraction_el.get_text())[:2] if fraction_el else ""
                price_text = f"{whole}.{fraction}" if fraction else whole
            price_match = re.search(r"\d[\d,]*(?:\.\d+)?", price_text)
            if not price_match:
                continue
            try:
                price = float(price_match.group(0).replace(",", ""))
            except (ValueError, TypeError):
                continue

            if price <= 0 or not (min_price <= price <= max_price):
                continue

            # Image
            img_el = result.find("img", {"class": "s-image"})
            img_url = img_el.get("src", "") if img_el else ""

            items.append(
                {
                    "external_id": url_key,
                    "title": title,
                    "price": price,
                    "url": href,
                    "condition": "new",
                    "image_urls": [img_url] if img_url else [],
                    "seller_name": "Amazon UK",
                    "found_via_term": term,
                }
            )

        except Exception as exc:
            log.debug("amazon_http.parse_error", error=str(exc))
            continue

    return items[:20]  # Return top 20 results
