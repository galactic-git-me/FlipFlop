"""
AliExpress Scraper - Extract budget PC components and cases using Playwright

Target: AliExpress for PC cases, RAM, SSDs, GPUs, PSUs (budget options)
Strategy: Use Playwright with JS evaluation for client-side rendered content
Requires: Playwright browser environment
"""

import asyncio
import random
from urllib.parse import quote_plus
import structlog
from typing import Optional
from app.services.playwright_scraper import managed_playwright, _launch_browser

log = structlog.get_logger(__name__)


async def fetch_aliexpress_listings(
    search_terms: list[str] | None = None,
    min_price: float = 5,
    max_price: float = 2500,
    *,
    include_outcome: bool = False,
) -> list[dict] | dict:
    """
    Fetch AliExpress listings using Playwright JS evaluation.

    Returns list of dicts with: title, price, url, image_urls, condition
    """
    if not search_terms:
        search_terms = [
            "PC case", "motherboard", "DDR4 RAM", "DDR5 RAM",
            "NVMe SSD", "power supply", "GPU cooler",
        ]

    all_results = []
    seen_urls = set()
    source_outcomes = []

    for term in search_terms:
        try:
            items, term_status, term_reason = await _search_aliexpress_term(term, min_price, max_price)
            source_outcomes.append({"term": term, "status": term_status, "reason": term_reason})
            for item in items:
                url = item.get("url", "")
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    all_results.append(item)
        except Exception as exc:
            source_outcomes.append({"term": term, "status": "source_failed", "reason": str(exc)[:250]})
            log.warning("aliexpress.term_error", term=term, error=str(exc))
        await asyncio.sleep(1.0)  # Rate limiting between searches

    log.info("aliexpress.done", fetched=len(all_results), terms=len(search_terms))
    statuses = {row["status"] for row in source_outcomes}
    status = "captured" if all_results else "access_challenge" if "access_challenge" in statuses else "source_failed" if statuses & {"source_failed", "unsupported_page", "extraction_failed"} else "no_results"
    reason = "Listings collected." if all_results else "; ".join(row["reason"] for row in source_outcomes if row["reason"]) or "Search completed with no matching listings."
    result = {"items": all_results, "status": status, "reason": reason, "term_outcomes": source_outcomes}
    return result if include_outcome else all_results


async def _search_aliexpress_term(
    term: str,
    min_price: float,
    max_price: float,
) -> tuple[list[dict], str, str]:
    """Search AliExpress for a single term using Playwright."""

    url = f"https://www.aliexpress.com/wholesale?SearchText={quote_plus(term)}"
    items = []

    async with managed_playwright() as p:
        try:
            browser, context = await _launch_browser(p)
        except Exception as exc:
            log.warning("aliexpress.browser_error", term=term, error=str(exc))
            return [], "source_failed", f"Browser startup failed: {exc}"

        page = await context.new_page()
        try:
            response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                await page.wait_for_selector('a.search-card-item[href*="/item/"], [data-testid="organic-list-offer"]', timeout=12000)
            except Exception:
                log.warning("aliexpress.results_selector_missing", term=term, final_url=page.url)

            await asyncio.sleep(random.uniform(1.5, 2.5))

            page_state = await page.evaluate("""() => ({title:document.title, url:location.href, text:document.body?.innerText?.slice(0,12000) || ''})""")
            challenge_text = (page_state.get("title", "") + " " + page_state.get("text", "")).lower()
            if any(marker in challenge_text for marker in ("captcha", "robot check", "verify you are", "security verification", "access denied", "sign in to continue")):
                log.warning("aliexpress.access_challenge", term=term, status=response.status if response else None, title=page_state.get("title", "")[:120])
                return [], "access_challenge", "A CAPTCHA, robot check, sign-in or access-denied page was displayed."
            if response and response.status in {401, 403, 429}:
                log.warning("aliexpress.access_blocked", term=term, status=response.status, final_url=page.url, title=page_state.get("title", "")[:120])
                return [], "access_challenge", f"Request was blocked with HTTP {response.status}."

            # JS evaluation to extract results from client-side rendered content
            raw = await page.evaluate(r"""() => {
                const out = [];
                const seen = new Set();
                document.querySelectorAll('a.search-card-item[href*="/item/"], [data-testid="organic-list-offer"]').forEach(item => {
                    try {
                        const titleEl = item.querySelector('h3') ||
                                       item.querySelector('[data-testid="organic-list-offer-card-title"]') ||
                                       item.querySelector('h2') ||
                                       item.querySelector('[class*="Title"]');
                        const linkEl = (item.matches('a[href*="/item/"]') ? item : null) ||
                                      item.querySelector('a[href*="/item/"]') ||
                                      item.querySelector('a.organic-item-link');
                        const priceEl = item.querySelector('[data-testid="price-main"]') ||
                                       item.querySelector('[class*="Price"]');
                        const imgEl = item.querySelector('img[alt]');
                        const deliveryEl = item.querySelector('[class*="delivery"], [class*="Delivery"]');

                        if (!titleEl || !linkEl) return;

                        const title = titleEl.textContent.trim().slice(0, 200);
                        if (!title) return;

                        let href = linkEl.href || linkEl.getAttribute('href') || '';
                        if (!href.startsWith('http')) return;

                        const key = href.split('?')[0];
                        if (seen.has(key)) return;
                        seen.add(key);

                        let price = 0;
                        const priceText = (priceEl?.textContent || item.innerText || '').trim();
                        const gbpMatch = priceText.match(/[£￡]\s*([\d,]+(?:\.\d{1,2})?)/);
                        if (gbpMatch) price = parseFloat(gbpMatch[1].replace(/,/g, ''));

                        if (price <= 0) return;

                        let deliveryDays = null;
                        if (deliveryEl) {
                            const deliveryText = deliveryEl.textContent;
                            const match = deliveryText.match(/(\d+)/);
                            if (match) deliveryDays = parseInt(match[1]);
                        }

                        out.push({title, price, href, img: imgEl ? imgEl.src : '', deliveryDays});
                    } catch (e) {}
                });
                return out.slice(0, 20);
            }""")
            if not raw:
                card_count = await page.locator('a.search-card-item[href*="/item/"], [data-testid="organic-list-offer"]').count()
                text_state = page_state.get("text", "").lower()
                reason = "cards_present_but_extraction_failed" if card_count else "no_results" if "no results" in text_state else "unsupported_page_state"
                log.warning("aliexpress.collection_empty", term=term, reason=reason, status=response.status if response else None, final_url=page.url, title=page_state.get("title", "")[:120])
                if reason == "no_results":
                    return [], "no_results", "Search completed and the page states there are no results."
                if reason == "unsupported_page_state":
                    return [], "unsupported_page", "No supported product cards or explicit no-results state was found."
                return [], "extraction_failed", "Product cards were present but their fields could not be extracted."

            # Parse results
            for item in raw:
                try:
                    title = str(item.get("title", "")).strip()[:200]
                    if not title:
                        continue

                    price = float(item.get("price", 0) or 0)
                    if price <= 0 or price > 10000:
                        continue

                    if not (min_price <= price <= max_price):
                        continue

                    href = str(item.get("href", ""))
                    if not href.startswith("http"):
                        continue

                    items.append({
                        "external_id": href.split('?')[0],
                        "title": title,
                        "price": price,
                        "url": href,
                        "condition": "new",
                        "image_urls": [str(item.get("img", ""))] if item.get("img") else [],
                        "seller_name": "AliExpress",
                        "found_via_term": term,
                        "estimated_delivery_days": item.get("deliveryDays"),
                    })
                except (ValueError, TypeError):
                    continue

        except Exception as exc:
            log.warning("aliexpress.scrape_error", term=term, error=str(exc))
        finally:
            try:
                await page.close()
                await context.close()
            except Exception:
                pass

    log.debug("aliexpress.term_done", term=term, found=len(items))
    return items, ("captured" if items else "extraction_failed"), ("Listings extracted." if items else "Cards were present but no valid listings remained after parsing and price filtering.")
