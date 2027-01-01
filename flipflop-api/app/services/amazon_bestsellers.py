"""
Amazon Best Sellers scraper for PC cases.
Captures bestseller ranking to show which cases are trending.
Uses Playwright to handle JS-rendered content.
Matches by ASIN + fuzzy product name matching against the `cases` table
(and `parts` if any case rows still live there).
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime

from difflib import SequenceMatcher
from sqlalchemy import select, update, text, or_
import structlog

from app.database import AsyncSessionLocal
from app.models.case import Case
from app.models.part import Part, PartCategory
from app.models.amazon_bestseller_observation import AmazonBestsellerObservation
from app.models.gem_radar_scored_listing import GemRadarScoredListing
from app.models.gem_radar_listing_cpk import GemRadarListingCpk
from app.gem_radar.product_identifiers import (
    categories_compatible, extract_asin as extract_marketplace_asin,
    identity_conflicts, normalise_brand, title_brand,
)
from app.gem_radar.cpk_pipeline import _valid_existing_cpk
from app.services.case_product_key import case_product_key
from app.services.browser_pool import managed_playwright
from app.swarms.cases import RawCase, _make_pw_context, _upsert_case

log = structlog.get_logger(__name__)

BESTSELLER_URL = (
    "https://www.amazon.co.uk/Best-Sellers-Computers-Accessories-Computer-Cases/"
    "zgbs/computers/430498031/"
)
OPERATING_SYSTEM_BESTSELLER_LIST_NAME = "Amazon Operating Systems Best Sellers"
# Amazon's component bestseller pages.  The list name is stored with every
# daily observation so the UI can explain exactly what a rank means.
COMPONENT_BESTSELLER_LISTS = {
    # Amazon Seller Central permits physical full-retail software; digital
    # downloads and activation-key listings are filtered below.
    "os": (OPERATING_SYSTEM_BESTSELLER_LIST_NAME, "https://www.amazon.co.uk/gp/bestsellers/software/599948"),
    "cpu": ("CPUs", "https://www.amazon.co.uk/zgbs/computers/430515031/"),
    "gpu": ("Graphics Cards", "https://www.amazon.co.uk/zgbs/computers/430500031/"),
    "ram": ("Computer Memory", "https://www.amazon.co.uk/zgbs/computers/430511031/"),
    "storage": ("Internal Solid State Drives", "https://www.amazon.co.uk/zgbs/computers/430505031/"),
    "motherboard": ("Motherboards", "https://www.amazon.co.uk/zgbs/computers/430512031/"),
    "psu": ("Power Supplies", "https://www.amazon.co.uk/zgbs/computers/430514031/"),
    "cooler": ("Fans & Cooling", "https://www.amazon.co.uk/zgbs/computers/430499031/"),
    "case": ("Computer Cases", BESTSELLER_URL),
}

_EXTRACT_JS = """(rankOffset = 0) => {
    const out = [];
    const seen = new Set();
    let cards = Array.from(document.querySelectorAll('#gridItemRoot'));
    if (cards.length === 0) {
        cards = Array.from(document.querySelectorAll('.zg-grid-general-faceout'));
    }
    if (cards.length === 0) {
        cards = Array.from(document.querySelectorAll('div[data-asin]'));
    }

    const parseRank = (card, fallbackIndex) => {
        const rankEl = card.querySelector('.zg-bdg-text, .zg-bdg-badge, span.zg-badge-text');
        const raw = (rankEl?.textContent || '').replace(/[^0-9]/g, '');
        const parsed = raw ? parseInt(raw, 10) : NaN;
        return Number.isFinite(parsed) && parsed > 0 ? parsed : rankOffset + fallbackIndex;
    };

    cards.forEach((item, index) => {
        const imgEl = item.querySelector('img');
        const linkEl = item.querySelector('a[href*="/dp/"]') || item.querySelector('a.a-link-normal');
        let title = (imgEl?.alt || '').trim();
        if (!title) {
            const titleEl = item.querySelector('div[class*="line-clamp"], .p13n-sc-truncated, span.a-size-base');
            title = (titleEl?.textContent || '').trim();
        }
        let href = linkEl?.href || linkEl?.getAttribute('href') || '';
        if (href.startsWith('/')) href = 'https://www.amazon.co.uk' + href;
        const asinAttr = item.getAttribute('data-asin') || '';
        const asinMatch = href.match(/\\/dp\\/([A-Z0-9]{10})/i);
        const asin = asinAttr || (asinMatch ? asinMatch[1] : '');
        if (!title || !asin || seen.has(asin)) return;
        seen.add(asin);
        if (!href) href = 'https://www.amazon.co.uk/dp/' + asin;

        const ratingAlt = item.querySelector('.a-icon-alt')?.textContent || '';
        const ratingMatch = ratingAlt.match(/([0-9.]+)\\s+out of/);
        const reviewText = item.querySelector('a[href*="#customerReviews"] span, span.a-size-small')?.textContent || '';
        const reviewDigits = reviewText.replace(/[^0-9]/g, '');
        const bought = Array.from(item.querySelectorAll('span'))
            .map((el) => (el.textContent || '').trim())
            .find((t) => t.length < 60 && /bought in (the )?past month/i.test(t));
        const strike = item.querySelector('.a-price[data-a-strike="true"] .a-offscreen, .a-text-price .a-offscreen');
        const priceWhole = item.querySelector('.a-price:not([data-a-strike="true"]) .a-offscreen, .a-color-price, [class*="p13n-sc-price_"]');

        const parseMoney = (text) => {
            if (!text) return null;
            // Bestseller costs feed GBP catalogue prices. Accept only an
            // explicit sterling amount in UK decimal notation; never strip
            // a comma/locale decimal marker and silently inflate the value.
            const match = text.match(/£\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)(?![0-9]|[.,][0-9])/);
            if (!match) return null;
            const n = match[1].replace(/,/g, '');
            const v = parseFloat(n);
            return Number.isFinite(v) && v > 0 ? v : null;
        };

        out.push({
            rank: parseRank(item, index + 1),
            title: title.slice(0, 200),
            asin,
            url: href.split('?')[0],
            image_url: imgEl ? (imgEl.src || '') : '',
            rating: ratingMatch ? parseFloat(ratingMatch[1]) : null,
            review_count: reviewDigits ? parseInt(reviewDigits, 10) : null,
            sales_velocity: bought ? bought.slice(0, 80) : null,
            rrp: parseMoney(strike?.textContent),
            price: parseMoney(priceWhole?.textContent),
        });
    });
    return out.slice(0, 50);
}"""


def parse_bestseller_money_script():
    """Return the extraction script's actual parser as a callable JS function."""
    start = _EXTRACT_JS.index('        const parseMoney = (text) => {')
    end = _EXTRACT_JS.index('\n\n        out.push({', start)
    body = _EXTRACT_JS[start:end].replace('        const parseMoney = (text) => {', 'return (text) => {', 1)
    return f"(() => {{ {body}\n}})()"


async def _load_bestseller_page(page, url: str, rank_offset: int) -> tuple[list[dict], str | None, bool]:
    """Scroll one bestseller page to its end and return products/next URL/completion."""
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_selector("#gridItemRoot, .zg-grid-general-faceout, div[data-asin]", timeout=15000)
            selector = "#gridItemRoot"
            if await page.locator(selector).count() == 0:
                selector = ".zg-grid-general-faceout"
            if await page.locator(selector).count() == 0:
                selector = "div[data-asin]"
            previous_count = -1
            stable_rounds = 0
            for _ in range(80):
                cards = await page.locator(selector).count()
                if cards == previous_count:
                    stable_rounds += 1
                else:
                    stable_rounds = 0
                    previous_count = cards
                await page.locator(selector).last.scroll_into_view_if_needed()
                await page.mouse.wheel(0, 1800)
                await page.wait_for_timeout(350)
                at_bottom = await page.evaluate("window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 8")
                if at_bottom and stable_rounds >= 3:
                    break
            else:
                raise ValueError(f"Amazon bestseller page did not reach a stable bottom: {url}")
            items = await page.evaluate(_EXTRACT_JS, rank_offset)
            next_selector = 'a[aria-label="Go to next page"], li.a-last:not(.a-disabled) a'
            next_href = await page.locator(next_selector).first.get_attribute("href") if await page.locator(next_selector).count() else None
            next_url = page.url.split("#")[0]
            if next_href:
                from urllib.parse import urljoin
                next_url = urljoin(page.url, next_href).split("#")[0]
            return items, next_url if next_href else None, True
        except Exception as exc:
            last_error = exc
            if attempt < 2:
                await asyncio.sleep(2 * (attempt + 1))
    raise ValueError(f"Amazon bestseller page failed after 3 attempts: {url}: {last_error}")


async def _capture_component_bestseller_category(
    context,
    category: str,
    list_name: str,
    base_url: str,
    semaphore: asyncio.Semaphore,
) -> tuple[dict[str, dict], int, Exception | None]:
    """Fetch one category's pages in its own tab, within the shared page cap."""
    async with semaphore:
        page = None
        try:
            page = await context.new_page()
            items: list[dict] = []
            page_urls: set[str] = set()
            url: str | None = base_url
            page_num = 1
            while url:
                normalized_url = url.split("#")[0]
                if normalized_url in page_urls:
                    raise ValueError(f"Amazon bestseller pagination loop detected at {normalized_url}")
                page_urls.add(normalized_url)
                page_items, next_url, page_complete = await _load_bestseller_page(
                    page, normalized_url, (page_num - 1) * 50
                )
                if not page_complete:
                    raise ValueError(f"Amazon bestseller page {page_num} was not fully traversed")
                page_title = (await page.title()).lower()
                if not bestseller_page_matches_title(page_title, list_name, category):
                    raise ValueError(f"unexpected Amazon list page: {page_title[:100]}")
                items.extend(page_items)
                if next_url and next_url in page_urls:
                    raise ValueError(f"Amazon bestseller next-page link loops to {next_url}")
                url = next_url
                page_num += 1
                if page_num > 100:
                    raise ValueError(f"Amazon bestseller pagination exceeded 100 pages for {category}")

            if not page_urls:
                raise ValueError(f"{category} bestseller list had no pages")
            unique: dict[str, dict] = {}
            for item in items:
                asin = (item.get("asin") or "").upper()
                if asin and (asin not in unique or item["rank"] < unique[asin]["rank"]):
                    item["asin"] = asin
                    unique[asin] = item
            if not unique:
                raise ValueError(f"{category} bestseller pages yielded no products")
            return unique, len(page_urls), None
        except Exception as exc:
            return {}, 0, exc
        finally:
            if page is not None:
                try:
                    await page.close()
                except Exception as exc:
                    log.debug("bestsellers.category_page_close_failed", category=category, error=str(exc))


def extract_asin(url: str | None) -> str | None:
    return extract_marketplace_asin(url)


def clean_sales_velocity(text: str | None) -> str | None:
    if not text:
        return None
    cleaned = str(text).strip()
    if len(cleaned) < 60 and "bought" in cleaned.lower():
        return cleaned
    return None


def name_similarity(a: str, b: str) -> float:
    """Calculate similarity between two product names (0-1)."""
    a_lower = a.lower().replace("pc case", "").replace("case", "").strip()
    b_lower = b.lower().replace("pc case", "").replace("case", "").strip()
    return SequenceMatcher(None, a_lower, b_lower).ratio()


def match_row_by_bestseller(item: dict, rows: list) -> object | None:
    asin = (item.get("asin") or "").upper()
    if asin:
        for row in rows:
            row_asin = extract_asin(getattr(row, "source_url", None))
            if row_asin == asin:
                return row
            source_url = getattr(row, "source_url", None) or ""
            if asin in source_url.upper():
                return row

    best_similarity = 0.7
    matching = None
    title = item.get("title") or ""
    for row in rows:
        sim = name_similarity(title, getattr(row, "name", "") or "")
        if sim > best_similarity:
            best_similarity = sim
            matching = row
    return matching


async def scrape_amazon_bestsellers() -> dict:
    """
    Scrape Amazon UK bestseller rankings for PC cases and stamp `bestseller_rank`
    onto matching catalogue rows. Unmatched bestsellers are inserted into `cases`
    so the top-30 3D queue is not blocked on an earlier listing scrape.
    """
    results = {
        "scraped": 0,
        "matched": 0,
        "created": 0,
        "errors": 0,
    }

    async with managed_playwright() as p:
        try:
            browser, context = await _make_pw_context(p)
        except Exception as exc:
            log.warning("bestsellers.browser_error", error=str(exc))
            results["errors"] += 1
            return results

        page = await context.new_page()
        try:
            raw: list[dict] = []
            for page_num in (1, 2):
                url = BESTSELLER_URL if page_num == 1 else f"{BESTSELLER_URL}?pg={page_num}"
                log.info("bestsellers.scraping", url=url, page=page_num)
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                try:
                    await page.wait_for_selector(
                        "#gridItemRoot, .zg-grid-general-faceout, div[data-asin]",
                        timeout=15000,
                    )
                except Exception as exc:
                    log.debug("bestsellers.wait_selector_timeout", page=page_num, error=str(exc))
                await asyncio.sleep(3)
                page_items = await page.evaluate(_EXTRACT_JS, (page_num - 1) * 50)
                log.info("bestsellers.extracted", page=page_num, count=len(page_items))
                raw.extend(page_items)

            # Keep the best (lowest) rank per ASIN.
            by_asin: dict[str, dict] = {}
            for item in raw:
                asin = (item.get("asin") or "").upper()
                if not asin:
                    continue
                previous = by_asin.get(asin)
                if previous is None or int(item["rank"]) < int(previous["rank"]):
                    item["asin"] = asin
                    by_asin[asin] = item
            items = sorted(by_asin.values(), key=lambda row: int(row["rank"]))
            results["scraped"] = len(items)

            async with AsyncSessionLocal() as db:
                case_rows = (await db.execute(select(Case))).scalars().all()
                # Do not load the legacy Part ORM model here.  Some deployed
                # databases predate the optional `parts.rrp` column, and an
                # ORM SELECT expands to every model column before the rank
                # update can run.  The component rank path uses the scored
                # CPK table and no longer depends on this legacy case table.
                part_rows = []

                await db.execute(update(Case).values(bestseller_rank=None))
                await db.execute(
                    update(Case)
                    .where(Case.sales_velocity.is_not(None))
                    .where(~Case.sales_velocity.ilike("%bought%"))
                    .values(sales_velocity=None)
                )
                amazon_by_asin = {
                    extract_asin(row.source_url): row for row in case_rows
                    if row.source_site.lower() == "amazon" and extract_asin(row.source_url)
                }
                amazon_by_cpk = {
                    case_product_key(row.name, row.brand, row.model): row for row in case_rows
                    if row.source_site.lower() == "amazon"
                }
                for item in items:
                    item_cpk = case_product_key(item["title"])
                    matching_case = amazon_by_asin.get(item["asin"]) or amazon_by_cpk.get(item_cpk)
                    matching_part = match_row_by_bestseller(item, part_rows)

                    if matching_case:
                        matching_case.bestseller_rank = int(item["rank"])
                        if item.get("rating"):
                            matching_case.rating = item["rating"]
                        if item.get("review_count"):
                            matching_case.review_count = item["review_count"]
                        demand = clean_sales_velocity(item.get("sales_velocity"))
                        if demand:
                            matching_case.sales_velocity = demand
                        if item.get("rrp"):
                            matching_case.rrp = item["rrp"]
                        if item.get("price"):
                            matching_case.price = item["price"]
                            matching_case.price_new = item["price"]
                        matching_case.source_url = item["url"]
                        matching_case.image_url = item.get("image_url") or matching_case.image_url
                        matching_case.updated_at = datetime.utcnow()
                        results["matched"] += 1
                    else:
                        created = Case(
                            name=item["title"],
                            price=float(item["price"] or 0),
                            price_new=float(item["price"] or 0),
                            source_site="Amazon",
                            source_url=item["url"],
                            image_url=item.get("image_url") or "",
                            rating=item.get("rating"),
                            review_count=item.get("review_count"),
                            sales_velocity=clean_sales_velocity(item.get("sales_velocity")),
                            rrp=item.get("rrp"),
                            bestseller_rank=int(item["rank"]),
                        )
                        db.add(created)
                        case_rows.append(created)
                        results["created"] += 1
                    amazon_by_asin[item["asin"]] = matching_case or created
                    amazon_by_cpk[item_cpk] = matching_case or created

                    if matching_part:
                        matching_part.bestseller_rank = int(item["rank"])
                    elif not matching_case:
                        await _upsert_case(db, RawCase(
                            name=item["title"],
                            price=float(item["price"] or 0),
                            source_site="Amazon",
                            source_url=item["url"],
                            image_url=item.get("image_url") or "",
                            theme="Bestseller",
                            rating=item.get("rating"),
                            review_count=item.get("review_count"),
                            sales_velocity=item.get("sales_velocity"),
                            rrp=item.get("rrp"),
                        ))

                await db.commit()

            log.info(
                "bestsellers.complete",
                scraped=results["scraped"],
                matched=results["matched"],
                created=results["created"],
            )

        except Exception as exc:
            log.error("bestsellers.error", error=str(exc))
            results["errors"] += 1
        finally:
            await page.close()
            await context.close()
            await browser.close()

    return results


def _best_scored_match(item: dict, rows: list[dict], category: str) -> dict | None:
    """Match an Amazon product to the strongest current CPK row."""
    # The identity/scoring pipeline calls SSDs ``ssd`` and coolers ``cooler``;
    # the Amazon bestseller list configuration historically used the broader
    # ``storage``/``cooling`` labels.  Treat those as aliases or the whole
    # bestseller list is scraped successfully but never attached to a CPK.
    category_aliases = {
        "storage": {"storage", "ssd"},
        "ssd": {"storage", "ssd"},
        "cooler": {"cooler", "cooling"},
        "cooling": {"cooler", "cooling"},
    }
    accepted_categories = category_aliases.get(category, {category})
    asin = (item.get("asin") or "").upper()
    if asin:
        # ASIN is the strongest available identity for Amazon marketplace
        # listings. If we have an exact listing, use it only when its CPK is
        # present and its resolved category agrees. Do not fall through to a
        # fuzzy title match when the exact row is unclassified or conflicted.
        exact_rows = [
            row for row in rows
            if extract_asin(row.get("url")) == asin
            or str(row.get("listing_id") or "").upper() == asin
        ]
        if exact_rows:
            exact_cpk_rows = [
                row for row in exact_rows
                if row.get("cpk")
                and row.get("identity_valid", True)
                and categories_compatible(category, row.get("category"))
            ]
            distinct_cpks = {row["cpk"] for row in exact_cpk_rows}
            return exact_cpk_rows[0] if len(distinct_cpks) == 1 else None

    candidates = [
        row for row in rows
        if (row["category"] or "").lower() in accepted_categories
    ]
    # A full sweep contains tens of thousands of scored rows. Compare the
    # expensive sequence ratio only for plausible same-product candidates.
    generic = {"the", "for", "with", "and", "computer", "gaming", "case", "pc", "black", "white", "rgb", "argb"}
    item_tokens = set(re.findall(r"[a-z0-9]{3,}", (item.get("title") or "").lower())) - generic
    # Without an exact ASIN listing, keep title matching conservative rather
    # than attaching a rank to an ambiguous product variant.
    scored_by_cpk: dict[str, tuple[float, dict]] = {}
    for row in candidates:
        if not row.get("cpk"):
            continue
        row_tokens = set(re.findall(r"[a-z0-9]{3,}", (row["title"] or "").lower())) - generic
        if len(item_tokens & row_tokens) < 2:
            continue
        similarity = name_similarity(item.get("title") or "", row["title"] or "")
        previous = scored_by_cpk.get(row["cpk"])
        if previous is None or similarity > previous[0]:
            scored_by_cpk[row["cpk"]] = (similarity, row)
    scored = sorted(scored_by_cpk.values(), key=lambda value: value[0], reverse=True)
    if not scored or scored[0][0] <= 0.66:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.05:
        return None
    return scored[0][1]


def _valid_exact_asin_cpk(data: dict | None, title: str, category: str) -> bool:
    """An exact ASIN may bridge incomplete CPK facts, but not contradictions."""
    return bool(
        data and data.get("category")
        and categories_compatible(category, data.get("category"))
        and not identity_conflicts(title, data, category)
    )


def _bestseller_cpk_category_aliases(category: str) -> tuple[str, str]:
    """Return the stored CPK category labels accepted for an Amazon list."""
    return {"storage": ("storage", "ssd"), "cooler": ("cooler", "cooling")}.get(
        category, (category, category)
    )


def _bestseller_motherboard_model_key(title: str) -> str | None:
    """Keep board-specific suffixes such as ICE/WIFI7 in model comparisons."""
    chipset = re.search(
        r"\b(?:[ax]\d{3}|[bhzq]\d{2,3})[a-z]{0,2}(?:-[a-z0-9]+)?\b",
        title,
        re.IGNORECASE,
    )
    if not chipset:
        return None
    generic = {
        "motherboard", "mainboard", "mobo", "atx", "matx", "m-atx", "micro",
        "mini-itx", "itx", "eatx", "ddr3", "ddr4", "ddr5", "socket", "am4",
        "am5", "lga1151", "lga1200", "lga1700", "lga1851", "for", "with",
        "supports", "support", "and", "cpu", "cpus", "processor", "intel", "amd",
    }
    parts = [chipset.group(0)]
    for word in title[chipset.end():].split()[:6]:
        token = re.sub(r"[^a-z0-9-]", "", word.casefold())
        if not token or token in generic:
            break
        parts.append(token)
    return re.sub(r"[^a-z0-9]", "", "".join(parts).casefold())


async def _best_exact_model_cpk(db, title: str, category: str) -> dict | None:
    """Find one existing, validated CPK by exact normalized brand + model."""
    brand = normalise_brand(title_brand(title))
    if not brand:
        return None
    from app.gem_radar.search_identity import manufacturer_part
    part = manufacturer_part(title, brand)
    if part and part.get("status") == "conflict":
        return None
    expected_mpn = part["mpn"] if part and part.get("status") == "identified" else None
    # A model substring alone is not enough: every candidate below must also
    # pass the shared exact variant/category/brand gates. Where the title has
    # an MPN, require it to agree with the candidate CPK.
    category_label, category_alias = _bestseller_cpk_category_aliases(category)
    rows = (await db.execute(text("""
        SELECT listing_id, cpk, cpk_data
        FROM gem_radar_listing_cpk
        WHERE cpk_data->>'category' IN (:category_label, :category_alias)
    """), {"category_label": category_label, "category_alias": category_alias})).mappings().all()
    title_key = re.sub(r"[^a-z0-9]", "", title.casefold())
    board_model_key = (_bestseller_motherboard_model_key(title)
                       if category == "motherboard" else None)
    generic_models = {
        "case", "pccase", "computercase", "motherboard", "mainboard",
        "graphicscard", "gpu", "powersupply", "psu", "memory", "ram",
        "cooler", "cpucooler", "processor", "ssd", "solidstate",
    }
    by_cpk: dict[str, dict] = {}
    for row in rows:
        data = row["cpk_data"] or {}
        model = re.sub(r"[^a-z0-9]", "", str(data.get("model") or "").casefold())
        cpk_mpns = {
            re.sub(r"[^a-z0-9]", "", str(claim.get("value") or "").casefold())
            for claim in data.get("identity_claims", [])
            if claim.get("kind") == "mpn"
        }
        if (normalise_brand(data.get("brand")) != brand or len(model) < 5
                or model in generic_models
                or model not in title_key or not _valid_existing_cpk(data, title)):
            continue
        if category == "motherboard" and (not board_model_key or board_model_key not in model):
            continue
        if expected_mpn:
            normalized_mpn = re.sub(r"[^a-z0-9]", "", expected_mpn.casefold())
            if normalized_mpn not in cpk_mpns and normalized_mpn not in model:
                continue
        elif category == "cpu":
            normalized_title = re.sub(r"[^a-z0-9]", "", title.casefold())
            cpu_code = re.search(
                r"(?:ryzen[3579]|threadripper[0-9]*)\d{4,5}(?:x3d|x|g)?"
                r"|corei[3579]\d{4,5}[a-z]{0,3}"
                r"|coreultra[3579]\d{4,5}[a-z]{0,3}(?:plus)?",
                normalized_title,
            )
            if not cpu_code or cpu_code[0] not in model:
                continue
        candidate = by_cpk.setdefault(row["cpk"], {"cpk": row["cpk"], "models": set(),
                                                    "listing_ids": set(), "data": data})
        candidate["models"].add(model)
        candidate["listing_ids"].add(row["listing_id"])
    if not by_cpk:
        return None
    # Prefer the most specific exact model, then the CPK with the broadest
    # existing retailer coverage. A tie is ambiguous and remains unlinked.
    specificity = max(max(map(len, row["models"])) for row in by_cpk.values())
    best = [row for row in by_cpk.values()
            if max(map(len, row["models"])) == specificity]
    breadth = max(len(row["listing_ids"]) for row in best)
    best = [row for row in best if len(row["listing_ids"]) == breadth]
    if len(best) != 1:
        return None
    return {"cpk": best[0]["cpk"], "data": best[0]["data"]}


async def _persist_bestseller_asin_cpk(db, asin: str, url: str | None, identity: dict) -> None:
    """Persist an independently verified CPK on the exact Amazon product."""
    cpk = identity["cpk"]
    data = {**(identity.get("data") or {}), "cpk": cpk}
    encoded = json.dumps(data)
    await db.execute(text("""
        INSERT INTO gem_radar_listing_cpk (listing_id, cpk, cpk_data, cpk_confidence)
        VALUES (:asin, :cpk, CAST(:data AS jsonb), 1.0)
        ON CONFLICT (listing_id) DO UPDATE SET cpk = EXCLUDED.cpk,
            cpk_data = EXCLUDED.cpk_data, cpk_confidence = EXCLUDED.cpk_confidence,
            updated_at = CURRENT_TIMESTAMP
    """), {"asin": asin, "cpk": cpk, "data": encoded})
    asin_pattern = f"%{asin}%"
    durable_ids = (await db.execute(text("""
        SELECT listing_id FROM gem_radar_listing_cpk WHERE listing_id ILIKE :pattern
    """), {"pattern": asin_pattern})).scalars().all()
    for listing_id in durable_ids:
        if extract_marketplace_asin(listing_id) == asin:
            await db.execute(text("""
                UPDATE gem_radar_listing_cpk SET cpk = :cpk, cpk_data = CAST(:data AS jsonb),
                    cpk_confidence = 1.0, updated_at = CURRENT_TIMESTAMP
                WHERE listing_id = :listing_id
            """), {"cpk": cpk, "data": encoded, "listing_id": listing_id})
    scored_ids = (await db.execute(text("""
        SELECT DISTINCT listing_id FROM gem_radar_scored_listings WHERE listing_id ILIKE :pattern
    """), {"pattern": asin_pattern})).scalars().all()
    for listing_id in scored_ids:
        if extract_marketplace_asin(listing_id) == asin:
            await db.execute(text("""
                UPDATE gem_radar_scored_listings SET cpk = :cpk WHERE listing_id = :listing_id
            """), {"cpk": cpk, "listing_id": listing_id})
    from app.gem_radar.product_identity_registry import registry_available
    if await registry_available(db):
        await db.execute(text("""
            INSERT INTO canonical_component_products(cpk, identity)
            VALUES (:cpk, CAST(:data AS jsonb)) ON CONFLICT (cpk) DO NOTHING
        """), {"cpk": cpk, "data": encoded})
        await db.execute(text("""
            INSERT INTO canonical_component_identifiers(kind, namespace, value, cpk, evidence)
            VALUES ('asin', 'amazon.co.uk', :asin, :cpk, CAST(:evidence AS jsonb))
            ON CONFLICT (kind, namespace, value) DO UPDATE SET
                cpk = EXCLUDED.cpk, evidence = EXCLUDED.evidence
        """), {"asin": asin, "cpk": cpk, "evidence": json.dumps({
            "source_url": url, "reason": "ranked_bestseller_cross_retail_identity_match",
            "resolver_version": 2,
        })})


def bestseller_item_matches_category(title: str, category: str) -> bool:
    """Reject Amazon redirects/incorrect browse-node lists before ranking them."""
    value = title.lower()
    if category != "os":
        from app.gem_radar.identity import is_full_system_listing
        if is_full_system_listing(title):
            return False
    if category == "os":
        # Playbook dual-boot cells explicitly require Ubuntu 24.04 LTS. Keep
        # older Linux images and unrelated software out of this catalogue.
        if re.search(r"\bubuntu\s*[-–]?\s*24\.04(?:\.\d+)?(?:\s+lts)?\b", value):
            return not bool(re.search(r"\b(?:digital|download|activation key|product key|license key|licence key|esd)\b", value))
        windows = bool(re.search(r"\bwindows\s+11\b", value))
        edition = bool(re.search(r"\b(?:home|pro)\b", value))
        physical_retail = bool(re.search(r"\b(?:fpp|full packaged product|retail usb|usb retail|retail dvd)\b", value))
        exact_microsoft_retail = bool(re.search(r"\bmicrosoft\s+windows\s+11\s+(?:home|pro)\b", value))
        disallowed_delivery = bool(re.search(r"\b(?:digital|download|activation key|product key|license key|licence key|esd|system builder|oem)\b", value))
        return windows and edition and (physical_retail or exact_microsoft_retail) and not disallowed_delivery
    if category == "cpu":
        return bool(re.search(r"\b(?:ryzen|threadripper|core\s+i[3579]|core\s+ultra|processor|cpu)\b", value)) and not bool(re.search(r"\b(?:motherboard|cooler|cooling|heatsink|contact\s+(?:sealing\s+)?frame|retention\s+frame|bracket|mount|laptop|thermal\s+paste)\b", value))
    if category == "gpu":
        return bool(re.search(r"\b(?:graphics\s+card|geforce|radeon|rtx\s*\d|gtx\s*\d|rx\s*\d|(?:intel\s+)?arc\s+[ab]\d{3,4})\b", value)) and not bool(re.search(r'\b(?:laptop|replacement\s+fan|backplate|riser|water\s*block)\b',value))
    if category == "motherboard":
        return (bool(re.search(r"\b(?:motherboard|mainboard)\b", value))
                and not bool(re.search(r"\b(?:raspberry\s*pi|single[- ]board\s+computer|arduino)\b", value)))
    if category == "storage":
        return bool(re.search(r"\b(?:ssd|solid\s+state)\b", value)) and not bool(re.search(r"\b(?:hdd|hard\s+drive|cartridge|tape)\b", value))
    if category == "case":
        return bool(re.search(r"\b(?:pc\s+case|computer\s+case|chassis|mid[- ]tower|full[- ]tower)\b", value))
    if category == "ram":
        desktop_module = bool(re.search(
            r"\b(?:desktop|pc memory|gaming memory|u[- ]?dimm|dimms?|(?:240|288)[- ]pin)\b",
            value,
        ))
        desktop_ddr = bool(re.search(r"\bddr[45]\b", value))
        excluded = bool(re.search(
            r"\b(?:so[- ]?dimm|sodimm|laptop|notebook|camm|server|rdimm|lr[- ]?dimm|registered|optane|ddr[- ]?t|persistent memory)\b",
            value,
        ))
        return desktop_module and desktop_ddr and not excluded
    if category == "psu":
        if re.search(r"\b(?:charger|adapter|echo\s+dot|router|laptop)\b", value):
            return False
        return bool(re.search(r"\b(?:power\s+supply|psu)\b", value))
    if category == "cooler":
        # Amazon's broad "Fans & Cooling" node also contains thermal paste,
        # pads, case fans, laptop cooling pads, and other accessories. Keep
        # only actual CPU cooling assemblies in the curated cooler category.
        if re.search(r"\b(?:thermal\s+paste|paste|thermal\s+compound|thermal\s+grease|thermal\s+pad|cooling\s+pad|case\s+fan|fan\s+hub)\b", value):
            return False
        return bool(re.search(
            r"\b(?:cpu\s+(?:air\s+|liquid\s+)?cooler|air\s+cooler|liquid\s+cooler|aio|all[- ]in[- ]one\s+(?:cpu\s+)?cooler|cpu\s+heatsink)\b",
            value,
        ))
    return False


def bestseller_page_matches_title(page_title: str, list_name: str, category: str) -> bool:
    title=page_title.casefold()
    return list_name.casefold() in title or (category=='os' and 'best sellers' in title and 'operating system' in title)


def bestseller_cpk_reconciliation_rank_limit(category: str) -> int:
    """Legacy reporting value retained for compatibility; ingestion does not use it as a gate."""
    return 100 if category == "case" else 20


async def scrape_amazon_component_bestsellers(categories: list[str] | None = None, *, reconcile_catalogue: bool = True) -> dict:
    """Capture daily Amazon bestseller ranks for all supported PC components.

    Ranks are historical observations.  A current scored listing is matched
    to an Amazon item by ASIN where possible, then conservatively by title and
    category.  The CPK is stored on the observation, allowing every
    marketplace listing for that product to inherit the same rank in the
    catalogue.
    """
    selected_lists = {key: value for key, value in COMPONENT_BESTSELLER_LISTS.items()
                      if categories is None or key in categories}
    if not selected_lists or (categories is not None and len(selected_lists) != len(set(categories))):
        raise ValueError("Unknown or empty Amazon bestseller category selection")
    results = {"scraped": 0, "matched": 0, "cross_retail_relinked": 0,
               "categories": 0, "errors": 0, "category_results": {}}
    async with managed_playwright() as p:
        browser, context = await _make_pw_context(p)
        try:
            async with AsyncSessionLocal() as db:
                scored_rows = (await db.execute(
                    select(
                        GemRadarScoredListing.listing_id,
                        GemRadarScoredListing.category,
                        GemRadarScoredListing.cpk,
                        GemRadarScoredListing.title,
                        GemRadarScoredListing.url,
                        GemRadarScoredListing.scored_at,
                    ).where(or_(
                        GemRadarScoredListing.cpk.is_not(None),
                        GemRadarScoredListing.source.in_(("amazon", "google_shopping")),
                    )).order_by(GemRadarScoredListing.scored_at.desc().nulls_last())
                )).mappings().all()
                scored = [dict(row) for row in scored_rows if row["cpk"] is not None]
                latest_marketplace_by_listing = {}
                for row in scored_rows:
                    latest_marketplace_by_listing.setdefault(row["listing_id"], row)
                asin_marketplace_rows = {
                    listing_id: row
                    for listing_id, row in latest_marketplace_by_listing.items()
                    if extract_asin(row.get("url")) or extract_asin(listing_id)
                }
                durable_cpk_by_listing = {}
                if asin_marketplace_rows:
                    durable_rows = (await db.execute(
                        select(
                            GemRadarListingCpk.listing_id,
                            GemRadarListingCpk.cpk,
                            GemRadarListingCpk.cpk_data,
                        ).where(GemRadarListingCpk.listing_id.in_(asin_marketplace_rows))
                    )).mappings().all()
                    durable_cpk_by_listing = {row["listing_id"]: dict(row) for row in durable_rows}
                # A scored Amazon row is still an exact ASIN candidate only
                # when its durable CPK assignment passes category and fact
                # contradiction checks. Scored snapshots can retain stale CPKs.
                for row in scored:
                    asin = extract_asin(row.get("url")) or extract_asin(row.get("listing_id"))
                    if not asin:
                        continue
                    durable = durable_cpk_by_listing.get(row["listing_id"])
                    data = (durable or {}).get("cpk_data") or {}
                    row["identity_valid"] = bool(
                        durable and _valid_exact_asin_cpk(
                            data, row.get("title") or "",
                            data.get("category") or row.get("category"),
                        )
                    )
                    if durable:
                        row["cpk"] = durable["cpk"]
                        row["category"] = data.get("category") or row.get("category")
                marketplace_by_asin: dict[str, list[dict]] = {}
                for row in asin_marketplace_rows.values():
                    amazon_row = dict(row)
                    asin = extract_asin(amazon_row.get("url")) or str(amazon_row.get("listing_id") or "").upper()
                    if asin:
                        durable = durable_cpk_by_listing.get(amazon_row["listing_id"])
                        identity_data = (durable or {}).get("cpk_data") or {}
                        amazon_row["cpk"] = (durable or {}).get("cpk")
                        amazon_row["category"] = identity_data.get("category") or amazon_row.get("category")
                        amazon_row["identity_valid"] = bool(
                            durable and _valid_exact_asin_cpk(
                                identity_data, amazon_row.get("title") or "",
                                identity_data.get("category") or amazon_row.get("category"),
                            )
                        )
                        marketplace_by_asin.setdefault(asin, []).append(amazon_row)

                # Keep one browser process but overlap two independent list
                # pages. The global browser pool still serializes this scraper
                # against other app scrapers; this cap only reduces waiting
                # between the Playbook's own category pages.
                category_semaphore = asyncio.Semaphore(2)
                captured_categories = await asyncio.gather(*(
                    _capture_component_bestseller_category(
                        context, category, list_name, base_url, category_semaphore
                    )
                    for category, (list_name, base_url) in selected_lists.items()
                ))

                # Durable ASIN→CPK rows can exist without a corresponding
                # current GemRadar score. Load exact ASIN and ASIN-bearing
                # listing IDs directly so those existing cross-retailer links
                # are not invisible to the bestseller matcher.
                captured_by_asin: dict[str, list[tuple[str, dict]]] = {}
                for (category, _), (unique, _, error) in zip(selected_lists.items(), captured_categories):
                    if error is None:
                        for item in unique.values():
                            captured_by_asin.setdefault(item["asin"], []).append((category, item))
                if captured_by_asin:
                    asin_terms = []
                    for asin in captured_by_asin:
                        asin_terms.extend((
                            GemRadarListingCpk.listing_id == asin,
                            GemRadarListingCpk.listing_id.ilike(f"%{asin}%"),
                        ))
                    durable_asin_rows = (await db.execute(select(
                        GemRadarListingCpk.listing_id,
                        GemRadarListingCpk.cpk,
                        GemRadarListingCpk.cpk_data,
                    ).where(or_(*asin_terms)))).mappings().all()
                    for durable in durable_asin_rows:
                        asin = extract_asin(durable["listing_id"])
                        captured_matches = captured_by_asin.get(asin or "", [])
                        data = durable["cpk_data"] or {}
                        if not durable["cpk"]:
                            continue
                        for category, item in captured_matches:
                            if not _valid_exact_asin_cpk(data, item["title"], category):
                                continue
                            marketplace_by_asin.setdefault(asin, []).append({
                                "listing_id": durable["listing_id"],
                                "category": data.get("category"),
                                "cpk": durable["cpk"],
                                "title": item["title"],
                                "url": item.get("url"),
                                "identity_valid": True,
                            })

                for (category, (list_name, _)), (unique, page_count, capture_error) in zip(
                    selected_lists.items(), captured_categories
                ):
                    if capture_error is not None:
                        await db.rollback()
                        log.warning("bestsellers.category_error", category=category, error=str(capture_error))
                        results["errors"] += 1
                        results["category_results"][category] = {"status": "failed", "error": str(capture_error)}
                        continue
                    try:
                        match_categories = set(_bestseller_cpk_category_aliases(category))
                        scored_for_category = [
                            row for row in scored
                            if (row.get("category") or "").lower() in match_categories
                        ]
                        valid_items = [item for item in unique.values() if bestseller_item_matches_category(item["title"], category)]
                        # Retain historical behavior for other component lists,
                        # but never persist unrelated products from Amazon's
                        # broad cooling node into the CPU cooler catalogue.
                        captured_items = valid_items if category == "cooler" else list(unique.values())
                        category_matched = 0
                        category_priced = sum(item.get("price") is not None for item in valid_items)
                        category_scraped = category_matched_total = 0
                        for item in sorted(captured_items, key=lambda value: value["rank"]):
                            # Preserve every Amazon rank in the admin list, even when
                            # Amazon places an unrelated item in this source category.
                            exact_rows = marketplace_by_asin.get(item["asin"], [])
                            match = (_best_scored_match(item, [*scored_for_category, *exact_rows], category)
                                     if bestseller_item_matches_category(item["title"], category) else None)
                            # Every accepted bestseller has an exact Amazon
                            # product key. If no current marketplace row or
                            # unique title candidate exists, retain it as an
                            # ASIN-anchored CPK so later vendor sightings can
                            # attach through that ASIN or a safe title alias.
                            if match is None and bestseller_item_matches_category(item["title"], category):
                                from app.gem_radar.product_identity_registry import resolve_identifiers
                                identity = await resolve_identifiers(
                                    db, title=item["title"], category=category,
                                    source_url=item.get("url"),
                                )
                                # A stale marketplace alias must not hide an exact
                                # manufacturer/model identity shared with other
                                # retailers. Retry without marketplace-scoped IDs and
                                # accept this path only when it resolves to an existing
                                # compatible CPK, never when it proposes a new one.
                                needs_marketplace_alias_retry = bool(
                                    identity and (
                                        identity.get("status") == "conflict"
                                        or (identity.get("status") == "matched"
                                            and not _valid_existing_cpk(
                                                identity.get("data") or {}, item["title"]
                                            ))
                                    )
                                )
                                if needs_marketplace_alias_retry:
                                    cross_retail = await resolve_identifiers(
                                        db, title=item["title"], category=category,
                                        source_url=item.get("url"), persist=False,
                                        include_marketplace_identifiers=False,
                                    )
                                    if (cross_retail and cross_retail.get("status") == "matched"
                                            and cross_retail.get("cpk")
                                            and _valid_existing_cpk(
                                                cross_retail.get("data") or {}, item["title"]
                                            )
                                            and categories_compatible(
                                                category, (cross_retail.get("data") or {}).get("category")
                                            )):
                                        identity = await resolve_identifiers(
                                            db, title=item["title"], category=category,
                                            source_url=item.get("url"),
                                            include_marketplace_identifiers=False,
                                        )
                                        if (identity and identity.get("status") == "matched"
                                                and identity.get("cpk") == cross_retail["cpk"]
                                                and _valid_existing_cpk(
                                                    identity.get("data") or {}, item["title"]
                                                )):
                                            identity = {**identity, "data": identity.get("data") or cross_retail.get("data")}
                                if (identity and identity.get("status") == "matched"
                                        and not _valid_existing_cpk(
                                            identity.get("data") or {}, item["title"]
                                        )):
                                    identity = None
                                # Some older CPKs have validated manufacturer
                                # and model facts but no registry alias. Use an
                                # exact model substring with compatible
                                # category/brand/variant checks and a unique
                                # most-specific, best-covered CPK.
                                if not identity or identity.get("status") != "matched":
                                    exact_model = await _best_exact_model_cpk(db, item["title"], category)
                                    if exact_model:
                                        identity = {"status": "matched", **exact_model}
                                if (identity and identity.get("status") == "matched"
                                        and identity.get("cpk")
                                        and _valid_existing_cpk(identity.get("data") or {}, item["title"])
                                        and categories_compatible(category, (identity.get("data") or {}).get("category"))):
                                    await _persist_bestseller_asin_cpk(
                                        db, item["asin"], item.get("url"), identity
                                    )
                                    results["cross_retail_relinked"] += 1
                                    match = {"cpk": identity["cpk"]}
                                if identity and identity.get("status") == "conflict":
                                    # A strong identifier disagreement remains
                                    # unresolved. An ASIN-only fallback still
                                    # gives the exact Amazon product its own key
                                    # when weaker title/MPN aliases collide.
                                    identity = await resolve_identifiers(
                                        db, title=item["title"], category=category,
                                        source_url=item.get("url"),
                                        include_title_alias=False,
                                        include_manufacturer_part=False,
                                        use_search_identity=False,
                                    )
                                if identity and identity.get("status") in {"matched", "new"}:
                                    match = {"cpk":identity["cpk"]}
                            db.add(AmazonBestsellerObservation(
                                category=category,
                                list_name=list_name,
                                asin=item["asin"],
                                title=item["title"],
                                url=item.get("url"),
                                image_url=item.get("image_url"),
                                rank=int(item["rank"]),
                                cpk=match["cpk"] if match else None,
                                rating=item.get("rating"),
                                review_count=item.get("review_count"),
                                price=item.get("price"),
                                rrp=item.get("rrp"),
                                sales_velocity=clean_sales_velocity(item.get("sales_velocity")),
                            ))
                            category_scraped += 1
                            if match:
                                category_matched_total += 1
                                category_matched += 1
                        await db.commit()
                        results["scraped"] += category_scraped
                        results["matched"] += category_matched_total
                        results["categories"] += 1
                        results["category_results"][category] = {"status": "ok", "pages": page_count, "parsed": len(unique), "valid": len(valid_items), "matched": category_matched, "priced": category_priced}
                    except Exception as exc:
                        await db.rollback()
                        log.warning("bestsellers.category_error", category=category, error=str(exc))
                        results["errors"] += 1
                        results["category_results"][category] = {"status": "failed", "error": str(exc)}
        finally:
            await context.close()
            await browser.close()
    results["ok"] = results["errors"] == 0 and results["categories"] == len(selected_lists)
    if not results["ok"]:
        results["reason"] = f"pagination_failed: {results['categories']}/{len(selected_lists)} lists completed, {results['errors']} errors"
    log.info("bestsellers.components_complete", **results)
    if reconcile_catalogue and results.get("ok") is True:
        from app.services.bestseller_catalogue_sync import sync_bestseller_catalogues
        from app.services.playbook_service import enqueue_scheduled_playbook_rebuild
        async with AsyncSessionLocal() as catalogue_db:
            results["catalogue_sync"] = await sync_bestseller_catalogues(catalogue_db, check_free_software=False)
            await catalogue_db.commit()
        await enqueue_scheduled_playbook_rebuild("Amazon rankings changed the shared Curated catalogue")
    return results


async def backfill_recent_bestseller_prices() -> dict[str, int]:
    """Refresh offer fields on already-captured ASINs without rematching CPKs."""
    updated: dict[str, int] = {}
    async with managed_playwright() as p:
        browser, context = await _make_pw_context(p)
        page = await context.new_page()
        try:
            async with AsyncSessionLocal() as db:
                for category, (_, base_url) in COMPONENT_BESTSELLER_LISTS.items():
                    count = 0
                    url: str | None = base_url
                    page_num = 1
                    seen_pages: set[str] = set()
                    items: list[dict] = []
                    while url:
                        if url in seen_pages:
                            raise ValueError(f"Amazon bestseller pagination loop detected at {url}")
                        seen_pages.add(url)
                        page_items, url, _ = await _load_bestseller_page(page, url, (page_num - 1) * 50)
                        items.extend(page_items)
                        page_num += 1
                    for item in items:
                        if item.get("price") is None:
                            continue
                        result = await db.execute(text("""
                            UPDATE amazon_bestseller_observations
                            SET price=:price, rrp=:rrp, sales_velocity=:sales_velocity
                            WHERE category=:category AND asin=:asin
                              AND captured_at >= CURRENT_TIMESTAMP - INTERVAL '24 hours'
                        """), {"price": item["price"], "rrp": item.get("rrp"),
                               "sales_velocity": clean_sales_velocity(item.get("sales_velocity")),
                               "category": category, "asin": item["asin"]})
                        count += result.rowcount or 0
                    if count == 0:
                        raise RuntimeError(f"No recent {category} bestseller prices could be backfilled")
                    updated[category] = count
                    await db.commit()
        finally:
            await page.close()
            await context.close()
            await browser.close()
    return updated
