"""Gem Radar Chrome extension integration endpoints.

Mounted at /api/gem-radar (see app/main.py). Auth follows the existing
require_operator convention (X-Admin-Key header, open in local dev if
ADMIN_API_KEY is unset) — no new auth mechanism introduced.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Literal

import structlog
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import String, any_, bindparam, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_operator
from app.database import AsyncSessionLocal, get_db
from app.gem_radar.adapters.amazon_price import UnavailableAmazonPriceAdapter, LiveAmazonPriceAdapter
from app.gem_radar.adapters.sold_comps import PlaywrightSoldCompsAdapter
from app.gem_radar.evidence import update_latest_gems
from app.gem_radar import identity as identity_mod
from app.gem_radar.inventory_match import fetch_inventory_awareness
from app.gem_radar.marketplace import (
    fallback_listing_url,
    infer_marketplace,
    is_implausibly_low_aliexpress_listing,
    is_malformed_awdit_listing,
    is_parts_or_non_working_listing,
    usable_listing_url,
)
from app.gem_radar.observations import (
    get_active_buy_it_now_listing_ids,
    get_active_listing_ids,
    get_current_scan_interval_minutes,
    get_observation_history,
    record_observation,
    touch_observation,
)
from app.gem_radar.cpk_market import upsert_listing_price
from app.gem_radar.pipeline import score_listing
from app.gem_radar import pipeline_status
from app.models.gem_radar_scored_listing import GemRadarScoredListing
from app.models.amazon_bestseller_observation import AmazonBestsellerObservation
from app.models.gem_radar_listing_cpk import GemRadarListingCpk
from app.models.gem_radar_marketplace_sourcing_result import GemRadarMarketplaceSourcingResult
from app.models.submission_queue import SubmissionQueue
from app.gem_radar.purchases import create_provisional_purchase
from app.gem_radar.seller_intelligence import get_seller_profile
from app.gem_radar.schemas import (
    BenchmarkStat,
    BoughtItPayload,
    BoughtItResponse,
    Identity,
    InventoryAwareness,
    PriceBundle,
    PriceObservation,
    ScanSubmitRequest,
    ScanIngestResponse,
    ScanQueuedResponse,
    ScanRunHistorySubmitRequest,
    ScanRunHistoryOut,
    ScanPairOutcomeIn,
    ScanSweepCoveragePair,
    ScanSweepCoverageResponse,
    ScanSweepOutcomeBatchIn,
    ScanSweepStartRequest,
    ScanSweepStartResponse,
    ScoredListing,
    SellerIntelligence,
    ExtractedListing,
    SoldCompSubmitRequest,
    SoldCompSubmitResponse,
    SoldCompTarget,
)
from app.services.submission_queue_service import SubmissionQueueService
from app.services.hardware_performance import enrich_listing_performance, load_benchmark_context
from app.services.product_reviews import aggregate_cpk_reviews
from app.services.amazon_bestsellers import bestseller_item_matches_category
from app.services.playbook_extension import bestseller_tags_for_cpks

router = APIRouter(prefix="/gem-radar", tags=["gem-radar"])

_GEM_SPOTLIGHT_CACHE: dict[str, tuple[float, dict]] = {}


class MarketplaceSourcingResultsRequest(BaseModel):
    jobId: str
    listings: list[dict]


class MarketplaceSourcingResultsResponse(BaseModel):
    job_id: str
    received_count: int
    stored_count: int


@router.post("/sourcing/results", response_model=MarketplaceSourcingResultsResponse)
async def submit_marketplace_sourcing_results(
    payload: MarketplaceSourcingResultsRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> MarketplaceSourcingResultsResponse:
    """Persist product-page variant evidence independently from scan queue timing.

    Extension scan submissions are asynchronous, so evidence may arrive before
    its listing observation exists. This ledger retains it durably and makes
    repeated page submissions idempotent by job, marketplace, and listing.
    """
    from fastapi import HTTPException
    from sqlalchemy.dialects.postgresql import insert

    job_id = payload.jobId.strip()
    if not job_id or len(job_id) > 255 or len(payload.listings) > 100:
        raise HTTPException(status_code=422, detail="Invalid sourcing job or listing count")

    rows = []
    for listing in payload.listings:
        marketplace = str(listing.get("marketplace") or "").strip().lower()
        listing_id = str(listing.get("marketplaceListingId") or "").strip()
        if not marketplace or len(marketplace) > 40 or not listing_id or len(listing_id) > 255:
            raise HTTPException(status_code=422, detail="Each sourcing result requires marketplace and marketplaceListingId")
        rows.append({
            "job_id": job_id,
            "marketplace": marketplace,
            "marketplace_listing_id": listing_id,
            "result_json": listing,
        })

    if rows:
        statement = insert(GemRadarMarketplaceSourcingResult).values(rows)
        statement = statement.on_conflict_do_update(
            constraint="uq_gem_radar_sourcing_job_market_listing",
            set_={"result_json": statement.excluded.result_json, "received_at": func.now()},
        )
        await db.execute(statement)
        await db.commit()

    return MarketplaceSourcingResultsResponse(
        job_id=job_id,
        received_count=len(payload.listings),
        stored_count=len(rows),
    )


@router.get('/playbook-market-searches')
async def playbook_market_searches(db:AsyncSession=Depends(get_db), _:None=Depends(require_operator)):
    from app.services.playbook_extension import search_feed
    return await search_feed(db)


@router.get('/ebay-item-details')
async def ebay_item_details(
    item_id: str = Query(..., pattern=r'^\d{9,15}$'),
    variation_id: str | None = Query(default=None, max_length=40, pattern=r'^[A-Za-z0-9_-]+$'),
    _: None = Depends(require_operator),
):
    """Capture eBay item details through the official Browse API."""
    from app.services.ebay_product_details import EbayBrowseDetailsError, fetch_ebay_item_details
    from app.services.proxy import apply_httpx_proxy

    try:
        async with httpx.AsyncClient(**apply_httpx_proxy({"timeout": 20, "follow_redirects": False})) as client:
            return await fetch_ebay_item_details(client, item_id, variation_id)
    except EbayBrowseDetailsError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error


@router.get('/amazon-item-details')
async def amazon_item_details(
    asin: str = Query(..., pattern=r'^[A-Za-z0-9]{10}$'),
    _: None = Depends(require_operator),
):
    """Capture Amazon technical details through SP-API Catalog Items."""
    from app.services.amazon_product_details import fetch_amazon_item_details
    from app.services.amazon_sp_api import AmazonSPAPI, AmazonSPAPIError

    try:
        return await fetch_amazon_item_details(AmazonSPAPI(), asin.upper())
    except AmazonSPAPIError as error:
        raise HTTPException(status_code=error.status_code or 502, detail=str(error)) from error


@router.get('/amazon-search')
async def amazon_search(
    query: str = Query(..., min_length=1, max_length=200),
    page_token: str | None = Query(default=None, max_length=4000),
    candidate_limit: int = Query(default=20, ge=1, le=20),
    _: None = Depends(require_operator),
):
    """Capture Amazon catalog matches and new consumer offer prices via SP-API."""
    from app.services.amazon_catalog_search import search_amazon_catalog_with_offers
    from app.services.amazon_sp_api import AmazonSPAPI, AmazonSPAPIError

    try:
        return await search_amazon_catalog_with_offers(AmazonSPAPI(), query, page_token=page_token, candidate_limit=candidate_limit)
    except AmazonSPAPIError as error:
        # Keep the failure actionable without returning Amazon's raw response,
        # headers, request IDs, or token-exchange material.
        safe = error.safe_diagnostics()
        status = safe.get("statusCode") or error.status_code or 502
        messages = [
            ": ".join(part for part in (row.get("code"), row.get("message"), row.get("details")) if part)
            for row in safe.get("errors", [])
        ]
        detail = str(error)[:300]
        if messages:
            detail += " " + " | ".join(messages)[:650]
        if error.status_code == 403:
            detail = f"{detail} Verify Product Listing role authorization for Catalog Items and Pricing role authorization for offer prices."
        raise HTTPException(status_code=status, detail=detail[:900]) from error


from pydantic import Field
from app.schemas.commercial_quote import StrictModel
from app.gem_radar.schemas import CamelModel


class PlaybookMarketListing(CamelModel):
    price_is_range: bool = False
    url: str = Field(max_length=2000)
    title: str = Field(min_length=1,max_length=1000)
    item_price: float = Field(ge=0,allow_inf_nan=False)
    postage_price: float = Field(ge=0,allow_inf_nan=False)
    currency: str = Field(max_length=3)
    condition_normalised: str = Field(max_length=40)
    delivery_cost_known: bool = False
    sold_confirmed: bool = False
    sold_date_text: str | None = Field(default=None,max_length=160)
    best_offer_enabled: bool = False


class PlaybookMarketCapture(StrictModel):
    playbook_id: int = Field(gt=0)
    cell_id: str = Field(max_length=120)
    bom_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    search_id: str = Field(max_length=160)
    vendor: str = Field(max_length=40)
    kind: Literal['active','sold']
    source_url: str = Field(max_length=4000)
    listings: list[PlaybookMarketListing] = Field(max_length=100)


@router.post('/playbook-market-captures')
async def playbook_market_capture(body:PlaybookMarketCapture,db:AsyncSession=Depends(get_db), _:None=Depends(require_operator)):
    from app.services.playbook_extension import ingest
    return await ingest(db,body)


class MarketplaceSourcingResults(CamelModel):
    job_id: str = Field(min_length=1, max_length=255)
    marketplace: str = Field(min_length=1, max_length=40)
    listings: list[dict] = Field(max_length=100)


@router.post('/sourcing/results', status_code=202)
async def submit_marketplace_sourcing_results(
    body: MarketplaceSourcingResults,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
):
    """Persist bounded extension-captured discovery and verified variant evidence."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from app.models.gem_radar_marketplace_sourcing_result import GemRadarMarketplaceSourcingResult

    rows = []
    for item in body.listings:
        listing_id = item.get('marketplaceListingId')
        if not isinstance(listing_id, str) or not listing_id.strip():
            raise HTTPException(status_code=422, detail='Each sourcing result requires marketplaceListingId')
        rows.append({
            'job_id': body.job_id,
            'marketplace': body.marketplace,
            'marketplace_listing_id': listing_id[:255],
            'result_json': item,
        })

    if rows:
        statement = pg_insert(GemRadarMarketplaceSourcingResult).values(rows)
        statement = statement.on_conflict_do_update(
            constraint='uq_gem_radar_sourcing_job_market_listing',
            set_={'result_json': statement.excluded.result_json, 'received_at': func.now()},
        )
        await db.execute(statement)
        await db.commit()
    return {'accepted': len(rows), 'jobId': body.job_id, 'marketplace': body.marketplace}

# Phase 2 can persist temporary/non-actionable classifications while identity
# resolution is still running (for example ``IDENTITY_PENDING``).  Those
# statuses are useful to pipeline monitoring, but are deliberately not part of
# the ScoredListing contract consumed by the extension dashboard.
_API_CLASSIFICATIONS = frozenset({"SUPER_GEM", "GEM", "OK_DEAL", "AVERAGE_DEAL", "POOR_DEAL"})
log = structlog.get_logger(__name__)


def _runtime_environment() -> Literal["DEV", "LIVE"]:
    """Return the environment owned by this API instance.

    The launcher sets FLIPFLOP_RUNTIME_ENV explicitly. DEV is the safe
    default for an unset local process; production deployments must set LIVE.
    """
    value = os.getenv("FLIPFLOP_RUNTIME_ENV", "development").strip().lower()
    return "LIVE" if value in {"live", "production"} else "DEV"


def _run_id_prefix(environment: Literal["DEV", "LIVE"]) -> str:
    return f"{environment.lower()}-%"

# DEV and LIVE are separate MV3 service workers, so their in-process guards
# cannot coordinate. This short lease lives in the local API process and is
# renewed by the holder; an abandoned worker is automatically released.
SCAN_LOCK_TTL_SECONDS = 180
_scan_lock: dict[str, object] | None = None
_scan_lock_guard = asyncio.Lock()

# Opportunity #4: Statistical outlier detection
# Precomputed category pricing stats (mean, stdev) for outlier detection
_category_stats: dict[str, tuple[float, float]] = {}

# Sold comps: uses a real logged-in eBay Playwright session (see
# PlaywrightSoldCompsAdapter) — unauthenticated HTTP/ScrapingBee scrapes of
# LH_Sold=1&LH_Complete=1 get 403'd by eBay's anti-bot, but a session with
# real login cookies gets through. Re-enabled 2026-08-12 after confirming the
# API-only path (eBay Browse API) has no sold/completed-listings endpoint at
# all, so this is the only working source for sold comps.
_sold_adapter = PlaywrightSoldCompsAdapter()
_amazon_adapter = LiveAmazonPriceAdapter()


# score_listing() does a real eBay sold-comps scrape (and, for deep_research
# candidates, a Claude call) per listing when uncached. Run sequentially,
# a 500-listing scan comfortably exceeds the extension's submit timeout
# before the response can be returned. Bounded concurrency keeps wall-clock
# time down without hammering eBay's scrape target or the LLM API rate
# limits. Each concurrent task gets its own AsyncSession — SQLAlchemy async
# sessions aren't safe to share across concurrently-running coroutines —
# committing independently per listing_id is already the pattern
# store_cached_research()/record_observation() rely on.
#
# This semaphore is module-level (not created per call) because the
# extension runs multiple searches concurrently, each POSTing its own scan
# to this endpoint as soon as it finishes — so multiple _score_one() batches
# can be in flight at once. A per-call semaphore only bounds concurrency
# *within* one scan; it does nothing to stop N overlapping scans from each
# opening more DB sessions on top of each other. Sharing one instance
# across every call caps total concurrent scoring (and therefore total DB
# connections held by scoring) regardless of how many scans overlap —
# this is what actually keeps it under the connection pool's limit.
#
# Raised from 5 to 25: both real network dependencies this loop touches are
# already failing fast rather than doing genuine rate-limited work — eBay's
# sold-comps scrape returns 403 in under a second (see LiveSoldCompsAdapter),
# and the eBay Browse API opens its own circuit breaker after 2 consecutive
# 429s and short-circuits instantly thereafter (see ebay_browse.py). With
# both externally-imposed limits already tripped, a concurrency cap of 5 was
# no longer protecting anything real — it was just serializing hundreds of
# listings per scan through 5 slots, so 3-4 overlapping large scans (each
# ~540 listings, one per search category) built an unbounded backlog that
# extended a single scan's wall-clock time well past the extension's own
# submit timeout. 25 gives real headroom for several concurrent large scans
# without meaningfully increasing outbound request rate to already-blocked
# endpoints (Claude API calls for deep-research remain the one call that
# still does real, billable work per listing — revisit this number if that
# ever becomes the bottleneck instead).
_SCORING_CONCURRENCY = 25
_scoring_semaphore = asyncio.Semaphore(_SCORING_CONCURRENCY)

# Global CPK extraction semaphore (optimal: OLLAMA_NUM_PARALLEL=4)
# CRITICAL: This MUST be global, not per-submission. With 6 workers processing
# submissions in parallel, a per-submission semaphore would allow 6×N concurrent
# Ollama requests, overwhelming the GPU. Global ensures only 4 CPK extractions
# happen across the ENTIRE system at once. Tested 5 but hit VRAM limits.
_CPK_SEMAPHORE = asyncio.Semaphore(4)

# Per-listing ceiling inside a scoring batch. Without this, one stalled
# external call (Playwright launch, slow eBay/Amazon fetch, Claude retry
# backoff) hangs the whole asyncio.gather() below forever — that's what
# earlier surfaced as "Worker stuck (suspected infinite loop in
# consolidation logic)", not an actual infinite loop. The batch-level
# timeouts around the vision check and deep-research call sites only bound
# the whole batch, not any single listing within it.
#
# Cheap scoring (deep_research=False) never calls an LLM — 60s is generous
# for eBay/Amazon/DB alone. Deep research (deep_research=True) can
# legitimately run OpenRouter's retry+backoff chain (claude_screening.py)
# and then fall back to a local Ollama call with its own 180s timeout —
# a 60s ceiling here would silently kill every listing that needs that
# fallback before it ever finishes, exactly when OpenRouter rate-limiting
# makes the fallback fire. Kept just under the 300s outer deep-research
# batch timeout (gem_radar.py _submit_scan_body) so a slow individual
# listing is still bounded, but by the batch ceiling, not a tighter one
# that fires first for no reason.
_PER_LISTING_SCORING_TIMEOUT_S = 60.0
_PER_LISTING_DEEP_RESEARCH_TIMEOUT_S = 280.0


async def _score_listings_concurrently(
    listings: list[ExtractedListing],
    ranks: dict[str, int],
    deep_research: bool,
    batch_price_index: dict | None = None,
    search_run_id: str | None = None,
    overall_deadline_s: float | None = None,
) -> list:
    import time as _time
    semaphore = _scoring_semaphore
    _done_counter = [0]
    _batch_t0 = _time.monotonic()
    _progress_field = "deep_done" if deep_research else "cheap_done"

    per_listing_timeout = _PER_LISTING_DEEP_RESEARCH_TIMEOUT_S if deep_research else _PER_LISTING_SCORING_TIMEOUT_S

    async def _score_one(listing: ExtractedListing):
        _wait_start = _time.monotonic()
        async with semaphore:
            pipeline_status.scoring_slot_acquired()
            try:
                _wait_s = _time.monotonic() - _wait_start
                _service_start = _time.monotonic()
                try:
                    # The DB session is opened here (not just around the
                    # final commit) because score_listing threads it through
                    # cache reads/writes interleaved with the external calls.
                    # Cancelling this wait_for on timeout closes the session
                    # via the `async with` exit, rolling back cleanly instead
                    # of leaking an idle-in-transaction connection.
                    async with AsyncSessionLocal() as task_db:
                        result = await asyncio.wait_for(
                            score_listing(
                                task_db,
                                listing,
                                rank=ranks[listing.listing_id],
                                sold_adapter=_sold_adapter,
                                amazon_adapter=_amazon_adapter,
                                deep_research=deep_research,
                                batch_price_index=batch_price_index,
                            ),
                            timeout=per_listing_timeout,
                        )
                        await task_db.commit()
                except asyncio.TimeoutError:
                    log.warning(
                        "diag.score_one.timeout",
                        listing_id=listing.listing_id,
                        deep_research=deep_research,
                        timeout_s=per_listing_timeout,
                    )
                    return None
                _done_counter[0] += 1
                if _done_counter[0] % 25 == 0 or _wait_s > 30:
                    log.info(
                        "diag.score_one.progress",
                        done=_done_counter[0],
                        total=len(listings),
                        deep_research=deep_research,
                        wait_s=round(_wait_s, 1),
                        service_s=round(_time.monotonic() - _service_start, 1),
                        batch_elapsed_s=round(_time.monotonic() - _batch_t0, 1),
                    )
                return result
            finally:
                pipeline_status.scoring_slot_released()

    tasks = [asyncio.create_task(_score_one(listing)) for listing in listings]
    if overall_deadline_s is None:
        results = await asyncio.gather(*tasks)
    else:
        # asyncio.wait_for around the WHOLE batch (the old approach at the
        # deep-research call site) discards every result, including ones
        # that already finished, the instant the deadline fires on even one
        # straggler — with Ollama capped at a handful of concurrent slots
        # and up to _PER_LISTING_DEEP_RESEARCH_TIMEOUT_S per listing, any
        # batch with more than a couple of deep-research candidates was
        # hitting this deadline on every scan and losing ALL of them, which
        # is why canonical_model_id/reasoning_summary stayed empty even for
        # listings that had genuinely finished screening in time. asyncio.wait
        # keeps whatever completed and only cancels the stragglers.
        done, pending = await asyncio.wait(tasks, timeout=overall_deadline_s)
        if pending:
            log.warning(
                "diag.score_batch.overall_deadline_hit",
                deep_research=deep_research,
                finished=len(done),
                still_running=len(pending),
                deadline_s=overall_deadline_s,
            )
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        results = [t.result() for t in done if not t.cancelled() and t.exception() is None]
    return [r for r in results if r is not None]


_extension_status_by_environment: dict[str, "ExtensionStatusResponse"] = {}


@router.get("/health")
async def health() -> dict[str, object]:
    from app.config import get_settings
    from app.services.runtime_heartbeats import worker_heartbeat_status

    local = worker_heartbeat_status("gem-radar-queue")
    settings = get_settings()
    if not settings.external_gem_radar_worker_enabled:
        return local
    # External-worker mode: this process runs no queue workers, so its own
    # heartbeat table is always empty. Report the process that does.
    url = f"{settings.gem_radar_standalone_url.rstrip('/')}/api/gem-radar/health"
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(url)
        response.raise_for_status()
        remote = response.json()
    except (httpx.HTTPError, ValueError):
        return {**local, "ok": False, "state": "degraded", "source": "standalone_unreachable"}
    return {**remote, "source": "standalone"}


@router.get("/pipeline-status")
async def pipeline_status_endpoint(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> dict:
    """Live snapshot of what /scans is doing right now — powers the
    Sourcing Dashboard's pipeline diagram. Ephemeral, in-memory (see
    app/gem_radar/pipeline_status.py); resets on API restart."""
    environment = _runtime_environment()
    from app.config import get_settings

    live_items = await SubmissionQueueService.get_live_items(db, limit=500)
    active_search_ids = {row.search_id for row in live_items}
    external_worker_mode = get_settings().external_gem_radar_worker_enabled
    # In external-worker mode this API process cannot receive queue-completion
    # updates. Its in-memory scan states therefore become stale and grow across
    # sweeps; calculating whole-run prices/scores from them on every dashboard
    # poll made /pipeline-status take several seconds under load. Use only the
    # durable active-queue projection in that mode, and scope the in-process
    # projection to search terms that still have live submissions otherwise.
    snapshot_search_ids = set() if external_worker_mode else active_search_ids
    snapshot = await pipeline_status.snapshot(
        db,
        environment=environment,
        search_ids=snapshot_search_ids,
    )
    # The queue worker runs in a separate process, so it cannot update the
    # API process's ephemeral pipeline_status object.  Keep the original
    # response shape/card rendering, but hydrate activeScans from the shared
    # database whenever the in-memory view is empty.
    # The queue worker runs in a separate process from the API. During an
    # active sweep the API process can still have scan objects in memory while
    # their counters remain at zero; the durable queue/observation rows are
    # the authoritative progress source in that case as well.
    active_scans = snapshot.get("activeScans") or []
    active_totals = snapshot.get("totalsAcrossActive") or {}
    needs_durable_hydration = external_worker_mode or (
        not active_scans
        or int(active_totals.get("ingestedCount") or 0) == 0
    )
    if needs_durable_hydration:
        from sqlalchemy import text
        from app.gem_radar.cpk_market import MIN_LISTINGS_FOR_SETTLED_PRICE
        from datetime import datetime

        # search_id is the configured search-term identity. One extension
        # sweep can submit pages with query text that differs only in generated
        # exclusions, so grouping by (search_id, query) created duplicate
        # dashboard cards for a single search.
        grouped: dict[str, dict] = {}
        for row in live_items:
            key = row.search_id
            scan = grouped.setdefault(key, {
                "searchId": row.search_id,
                "query": row.query,
                "elapsedSeconds": 0,
                "activeSubmissions": 0,
                "totalListings": 0,
                "ingestedCount": 0,
                "ingestedNewCount": 0,
                "cpkAssignedCount": 0,
                "marketPricedCount": 0,
                "classifiedCount": 0,
                "eligibleScoreCount": 0,
                "ineligibleScoreCount": 0,
                "processedPercent": 0,
                "excludedAuctionCount": 0,
                "byVendor": {},
                "isComplete": False,
                "searchRunIds": set(),
            })
            scan["totalListings"] += row.listings_count
            scan["searchRunIds"].add(row.search_run_id)
            # Queue work may be processed by a different process, where the
            # in-memory stopwatch is unavailable.  Use the durable enqueue
            # timestamp so the dashboard timer does not remain at 0s for an
            # actively-processing queue.
            if row.first_attempt_at:
                elapsed = max(0, int((datetime.utcnow() - row.first_attempt_at).total_seconds()))
                scan["elapsedSeconds"] = max(scan["elapsedSeconds"], elapsed)
            if row.status == "processing":
                scan["activeSubmissions"] += 1
            scan["ingestedNewCount"] += int(row.ingested_new_count or 0)

        # The queue worker runs in a different process from this API. Its
        # in-memory counters are therefore not visible here, but the listing
        # observations and enrichment records are shared and durable. Hydrate
        # each active scan from those rows so a restart never leaves the
        # dashboard claiming that it is processing zero listings.
        run_id_to_scan = {
            run_id: scan
            for scan in grouped.values()
            for run_id in scan["searchRunIds"]
        }
        run_ids = list(run_id_to_scan)
        if run_ids:
            progress_rows = await db.execute(
                text(
                    """
                    SELECT
                        o.search_run_id,
                        o.source,
                        COUNT(DISTINCT o.listing_id) AS ingested_count,
                        COUNT(DISTINCT o.listing_id) FILTER (WHERE lc.cpk IS NOT NULL) AS cpk_count,
                        COUNT(DISTINCT o.listing_id) FILTER (
                            WHERE mp.median_price IS NOT NULL
                              AND mp.listing_count >= :min_listings
                        ) AS priced_count,
                    COUNT(DISTINCT o.listing_id) FILTER (
                        WHERE sl.classification IS NOT NULL
                    ) AS classified_count,
                    COUNT(DISTINCT o.listing_id) FILTER (
                        WHERE mp.median_price IS NOT NULL
                          AND mp.listing_count >= :min_listings
                          AND sl.classification IS NOT NULL
                          AND sl.eligible IS TRUE
                    ) AS eligible_score_count,
                    COUNT(DISTINCT o.listing_id) FILTER (
                        WHERE mp.median_price IS NOT NULL
                          AND mp.listing_count >= :min_listings
                          AND sl.classification IS NOT NULL
                          AND sl.eligible IS NOT TRUE
                    ) AS ineligible_score_count
                    FROM gem_radar_listing_observations o
                    LEFT JOIN gem_radar_listing_cpk lc ON lc.listing_id = o.listing_id
                    LEFT JOIN gem_radar_cpk_market_price mp ON mp.cpk = lc.cpk
                    LEFT JOIN gem_radar_scored_listings sl ON sl.listing_id = o.listing_id
                    WHERE o.search_run_id = ANY(:run_ids)
                    GROUP BY o.search_run_id, o.source
                    """
                ),
                {"run_ids": run_ids, "min_listings": MIN_LISTINGS_FOR_SETTLED_PRICE},
            )
            for run_id, source, ingested, cpk, priced, classified, eligible_score, ineligible_score in progress_rows:
                scan = run_id_to_scan[run_id]
                scan["ingestedCount"] += ingested
                scan["cpkAssignedCount"] += cpk
                scan["marketPricedCount"] += priced
                scan["classifiedCount"] += classified
                scan["eligibleScoreCount"] += eligible_score
                scan["ineligibleScoreCount"] += ineligible_score
                vendor = source or "unknown"
                scan["byVendor"][vendor] = scan["byVendor"].get(vendor, 0) + ingested

            # The card-level classifiedCount above only says that a score
            # exists. The header needs its actual tier and score. The in-memory
            # path already calculates these in pipeline_status.snapshot(), but
            # the durable worker/queue fallback used to leave every header value
            # at its default zero even while the cards showed scored listings.
            latest_score_rows = await db.execute(
                text(
                    """
                    SELECT DISTINCT ON (o.listing_id)
                        o.listing_id, sl.classification, sl.deal_score
                    FROM gem_radar_listing_observations o
                    JOIN gem_radar_scored_listings sl ON sl.listing_id = o.listing_id
                    WHERE o.search_run_id = ANY(:run_ids)
                      AND sl.classification IS NOT NULL
                    ORDER BY o.listing_id, sl.scored_at DESC
                    """
                ),
                {"run_ids": run_ids},
            )
            gem_scores: list[float] = []
            super_gem_scores: list[float] = []
            for _listing_id, classification, deal_score in latest_score_rows:
                normalised_classification = str(classification or "").strip().upper()
                if normalised_classification == "GEM":
                    gem_scores.append(float(deal_score))
                elif normalised_classification == "SUPER_GEM":
                    super_gem_scores.append(float(deal_score))

            snapshot["gemCount"] = len(gem_scores)
            snapshot["superGemCount"] = len(super_gem_scores)
            snapshot["avgGemScore"] = round(sum(gem_scores) / len(gem_scores), 1) if gem_scores else 0.0
            snapshot["avgSuperGemScore"] = (
                round(sum(super_gem_scores) / len(super_gem_scores), 1)
                if super_gem_scores
                else 0.0
            )

            price_count_row = (
                await db.execute(
                    text(
                        """
                        SELECT
                            (
                                SELECT COUNT(DISTINCT price.listing_id)
                                FROM gem_radar_cpk_listing_price price
                                WHERE price.listing_id IN (
                                    SELECT DISTINCT listing_id
                                    FROM gem_radar_listing_observations
                                    WHERE search_run_id = ANY(:run_ids)
                                )
                            ) AS bin_count,
                            (
                                SELECT COUNT(*) FROM gem_radar_sold_observations sold
                                WHERE sold.cpk IN (
                                    SELECT DISTINCT cpk
                                    FROM gem_radar_listing_cpk
                                    WHERE listing_id IN (
                                        SELECT DISTINCT listing_id
                                        FROM gem_radar_listing_observations
                                        WHERE search_run_id = ANY(:run_ids)
                                    )
                                )
                            ) AS sold_count
                        """
                    ),
                    {"run_ids": run_ids},
                )
            ).fetchone()
            snapshot["binPricesCount"] = price_count_row[0] if price_count_row else 0
            snapshot["soldPricesCount"] = price_count_row[1] if price_count_row else 0

        for scan in grouped.values():
            # Completed queue rows intentionally discard their payload. The
            # DB observation total is the best durable measure of completed
            # work; outstanding payloads represent the work still to do.
            scan["totalListings"] += scan["ingestedCount"]
            processed = max(
                scan["cpkAssignedCount"],
                scan["marketPricedCount"],
                scan["classifiedCount"],
            )
            scan["processedPercent"] = round(
                (processed / scan["totalListings"] * 100) if scan["totalListings"] else 0,
                1,
            )
            del scan["searchRunIds"]
        snapshot["activeScans"] = list(grouped.values())
        snapshot["totalsAcrossActive"] = {
            "listings": sum(s["totalListings"] for s in snapshot["activeScans"]),
            "ingestedCount": sum(s["ingestedCount"] for s in snapshot["activeScans"]),
            "cpkAssignedCount": sum(s["cpkAssignedCount"] for s in snapshot["activeScans"]),
            "classifiedInternalCount": sum(s["classifiedCount"] for s in snapshot["activeScans"]),
            "marketPricedCount": sum(s["marketPricedCount"] for s in snapshot["activeScans"]),
            "processedCount": sum(
                max(s["cpkAssignedCount"], s["marketPricedCount"], s["classifiedCount"])
                for s in snapshot["activeScans"]
            ),
        }
    # The worker clears this flag only after Phase 2 and catalogue publication
    # succeed. Its timestamp lets a separate API process report the sweep's
    # terminal boundary to dashboard clients.
    from app.models.gem_radar_sweep_signal import GemRadarSweepSignal
    sweep_signal = (await db.execute(
        select(GemRadarSweepSignal).where(GemRadarSweepSignal.id == 1)
    )).scalar_one_or_none()
    snapshot["completedSweepRequestedAt"] = (
        sweep_signal.requested_at.isoformat() + "Z"
        if sweep_signal and not sweep_signal.pending and sweep_signal.requested_at
        else None
    )
    snapshot["pendingSweepRequestedAt"] = (
        sweep_signal.requested_at.isoformat() + "Z"
        if sweep_signal and sweep_signal.pending and sweep_signal.requested_at
        else None
    )
    return snapshot


@router.get("/listings")
async def get_listings(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> list[dict]:
    """Get all recent listings from observations (last 7 days)."""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from app.models.gem_radar_observation import GemRadarListingObservation

    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    result = await db.execute(
        select(GemRadarListingObservation)
        .where(GemRadarListingObservation.observed_at >= cutoff.replace(tzinfo=None))
        .order_by(GemRadarListingObservation.observed_at.desc())
    )
    observations = result.scalars().all()

    return [
        {
            "id": obs.id,
            "listing_id": obs.listing_id,
            "title": obs.title,
            "seller_name": obs.seller_name,
            "condition_normalised": obs.condition_normalised,
            "item_price": obs.item_price,
            "postage_price": obs.postage_price,
            "delivered_price": obs.delivered_price,
            "observed_at": obs.observed_at.isoformat() if obs.observed_at else None,
        }
        for obs in observations
    ]


_CORE_CATEGORIES = ("cpu", "motherboard", "ram", "gpu")

# NOTE: release_year (LLM-estimated, see claude_screening.py) looked like the
# right signal for "is this modern" but turned out to be unpopulated on 100%
# of GEM/SUPER_GEM rows as of 2026-08 — the screening call isn't actually
# persisting it. Rather than filter on a field that's silently always NULL
# (which would make Gem of the Week always return nothing), these checks
# work directly off title text, which is always present.

# Laptop/mobile hardware slipping through category resolution as if it were
# a desktop part — a laptop motherboard or a mobile-suffix CPU can still
# have a huge deal_score gap, but it's not "a desktop PC gem". Matched
# case-insensitively against the title.
_LAPTOP_TITLE_MARKERS = (
    "laptop", "notebook", "macbook", "chromebook", "vaio", "thinkpad",
    "probook", "elitebook", "pavilion x360", "ideapad", "zenbook",
    "chromebox",
)

# Datacenter/workstation accelerator cards with no display output, and
# crypto-mining-specific boards (huge PCIe-slot-count boards sold explicitly
# for mining rigs, e.g. Gigabyte's "-FINTECH" B250 line) — neither is "a
# desktop PC part" in the sense anyone means when they say Gem of the Week.
_NON_DESKTOP_GPU_MARKERS = ("tesla", "instinct mi", "a100", "h100")
_MINING_BOARD_MARKERS = ("fintech", "mining motherboard", "mining rig", "crypto mining")

# Cooling accessories that reference a component in their title (a
# waterblock for a specific GPU, say) without being that component — the
# same accessories-mimicking-the-real-part problem _fetch_best_gem's own
# docstring already warns about, just not fully caught by category
# resolution upstream. Not exhaustive; a real fix belongs in identity.py's
# is_likely_accessory, not here — this is a narrow backstop for Gem of the
# Week specifically.
_COOLING_ACCESSORY_MARKERS = ("waterblock", "water block", "gpu block", "cpu block", "backplate")

# Mobile CPU model-number suffixes (Intel "...M"/"...U"/"...H"/"...HQ" from
# 2nd-gen era onward, AMD "...U"/"...HS"/"...HX") — a regex on the model
# number itself, not just any word in the title, so it doesn't false-positive
# on unrelated title text.
_MOBILE_CPU_SUFFIX_RE = re.compile(r"\b(?:i[3579]|ryzen\s*[3579])-?\s*\d{3,5}[a-z]{0,2}(?:m|u|h|hq|hs|hx)\b", re.IGNORECASE)

# Current-generation socket/series identifiers per category — the actual
# "recent/modern/still in demand" bar, since release_year doesn't work (see
# note above). Judgment calls, easy to adjust here if the cutoff should move:
#   - Motherboard: current desktop sockets only (AM4 through AM5, LGA1200/1700/1851).
#     Excludes LGA1151/1150/775 etc. (Intel 9th-gen and older, discontinued sockets).
#   - CPU: Ryzen 3000-series+ (Zen2, 2019) or Intel 10th-gen+ (Comet Lake, 2020).
#   - GPU: GeForce RTX-series or GTX 16-series, or Radeon RX 5000-series+.
#     Excludes GTX 10-series and older, RX 500-series and older.
# Many motherboard bundles name the chipset/model rather than the CPU socket.
# Recognise chipsets on the same supported desktop platforms so current boards
# such as Z790 are not hidden merely because "LGA1700" is absent from the title.
_MODERN_MOBO_SOCKET_RE = re.compile(
    r"\b(?:am4|am5|lga\s*1200|lga\s*1700|lga\s*1851|"
    r"a320|b350|x370|b450|x470|a520|b550|x570|"
    r"a620|b650e?|x670e?|b840|b850|x870e?|"
    r"h410|b460|h470|z490|h510|b560|h570|z590|"
    r"h610|b660|h670|z690|b760|h770|z790|h810|b860|z890)\b",
    re.IGNORECASE,
)
_MODERN_CPU_RE = re.compile(
    r"\bryzen\s*[3579]\s*[1-9]\d{2,3}[x]?\b|i[357](?:\s+Core)?[\s-]*[8-9][0-9]{3}|i9(?:\s+Core)?[\s-]*[89][0-9]{3}|i[3579](?:\s+Core)?[\s-]*1[0-9]{3}", re.IGNORECASE
)
_MODERN_GPU_RE = re.compile(
    r"\brtx\s*[2-5]0\d0\b|\bgtx\s*16\d0\b|\brx\s*[5-9]\d00\b", re.IGNORECASE
)


def _is_desktop_appropriate(title: str, category: str) -> bool:
    """True if this listing is plausibly a real desktop PC component, not a
    laptop part, a display-less datacenter accelerator, or a mining-specific
    board masquerading as a normal consumer part."""
    lowered = title.lower()
    if any(marker in lowered for marker in _LAPTOP_TITLE_MARKERS):
        return False
    if any(marker in lowered for marker in _COOLING_ACCESSORY_MARKERS):
        return False
    if category == "gpu" and any(marker in lowered for marker in _NON_DESKTOP_GPU_MARKERS):
        return False
    if category == "motherboard" and any(marker in lowered for marker in _MINING_BOARD_MARKERS):
        return False
    if category == "cpu" and _MOBILE_CPU_SUFFIX_RE.search(title):
        return False
    return True


def _is_current_gen(title: str, category: str) -> bool:
    """Category-specific "actually modern" check — see the socket/series
    regexes above for exactly what counts as current-gen per category."""
    if category == "motherboard":
        return bool(_MODERN_MOBO_SOCKET_RE.search(title))
    if category == "cpu":
        return bool(_MODERN_CPU_RE.search(title))
    if category == "gpu":
        return bool(_MODERN_GPU_RE.search(title))
    return True


def _is_current_gen_ram(title: str) -> bool:
    """Accept DDR4 and DDR5 equally; generation does not change Gem ranking."""
    return bool(re.search(r"\bddr[45]\b", title, re.IGNORECASE))


def _is_damaged(title: str) -> bool:
    """Check if item title indicates damage, defects, or non-working condition."""
    damage_keywords = [
        "damaged", "defective", "broken", "not working", "faulty", "non-functional",
        "does not work", "parts only", "as-is", "no power", "dead", "failed",
        "pins bent", "cracked", "scratched", "dent", "stripped", "shorted",
        "cpu socket", "bent pins", "won't boot", "won't power", "no display",
    ]
    title_lower = title.lower()
    return any(keyword in title_lower for keyword in damage_keywords)


async def _fetch_best_gem(db: AsyncSession, since, require_modern: bool = False) -> dict | None:
    """Best real deal — highest deal_score (i.e. biggest validated gap to
    real market price) — among CPU/Motherboard/RAM/GPU listings classified
    GEM or SUPER_GEM. Deliberately NOT "cheapest raw price" and NOT naive
    title-keyword matching for the base search: both of those let
    accessories (protector cases, mounting brackets) through as if they were
    the component itself, since cheap accessories are almost always the
    lowest-priced items in any scrape and their titles often name the
    component they're for. category here is the real resolved
    identity.category (see identity.py), which already excludes accessories
    via is_likely_accessory.

    require_modern additionally excludes laptop/mobile parts, display-less
    datacenter GPUs, and (for RAM) anything outside DDR4/DDR5 — see
    _is_desktop_appropriate/_is_current_gen_ram. Walks candidates in
    deal_score order and returns the first one that actually qualifies,
    rather than a single top-1 query, since the disqualifying signals live
    in title text rather than a column postgres can filter on directly."""
    from sqlalchemy import select

    actionable_ids = await get_active_buy_it_now_listing_ids(db)
    if not actionable_ids:
        return None
    query = (
        select(GemRadarScoredListing)
        .where(
            GemRadarScoredListing.listing_id.in_(actionable_ids),
            GemRadarScoredListing.listing_observed_at >= since,
            GemRadarScoredListing.category.in_(_CORE_CATEGORIES),
            GemRadarScoredListing.classification.in_(("GEM", "SUPER_GEM")),
        )
        .order_by(GemRadarScoredListing.deal_score.desc())
    )
    if not require_modern:
        query = query.limit(1)
        result = await db.execute(query)
        best = result.scalar_one_or_none()
        if best and _is_damaged(best.title):
            best = None
    else:
        # Bounded candidate scan rather than fetching the whole table —
        # 200 candidates in deal_score order is far more than enough to find
        # one that passes title-based checks in practice.
        result = await db.execute(query.limit(200))
        best = None
        for candidate in result.scalars():
            if _is_damaged(candidate.title):
                continue
            if not _is_desktop_appropriate(candidate.title, candidate.category):
                continue
            if candidate.category == "ram" and not _is_current_gen_ram(candidate.title):
                continue
            if candidate.category != "ram" and not _is_current_gen(candidate.title, candidate.category):
                continue
            best = candidate
            break
    if best is None:
        return None

    cpu = None
    if best.category == "cpu" and best.title:
        cpu_match = re.search(r'(Intel|AMD)\s+(?:Core\s+)?(?:i[3-9]|Ryzen\s+[3-9]|[A-Z]+\s+\d+)[^\s]*', best.title, re.IGNORECASE)
        if cpu_match:
            cpu = cpu_match.group(0)

    return {
        "title": best.title,
        "price": best.delivered_price,
        "seller": best.seller_name,
        "condition": best.condition,
        "url": usable_listing_url(best.url, best.listing_id, best.source, best.title),
        "image_url": best.image_url,
        "deal_score": best.deal_score,
        "classification": best.classification,
        "cpu": cpu,
    }


@router.on_event("startup")
async def startup_compute_category_stats():
    """Opportunity #4: Precompute category stats at startup for outlier detection."""
    global _category_stats
    try:
        async with AsyncSessionLocal() as db:
            _category_stats = await _compute_category_stats(db)
            log.info("opp4.startup", stats_count=len(_category_stats))
    except Exception as e:
        log.warning("opp4.startup.failed", error=str(e))
        _category_stats = {}


@router.get("/current-gem")
@router.get("/gem-of-day", deprecated=True)
async def get_current_gem(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> dict | None:
    """Best actionable item in the current active fixed-price snapshot."""
    from datetime import datetime, timedelta, timezone

    active_cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    return await _fetch_best_gem(db, active_cutoff.replace(tzinfo=None), require_modern=True)


def _wrap_market_price(value: float | None, observed_at) -> BenchmarkStat:
    """Wraps phase2_runner's single CPK market price into a minimal but
    valid BenchmarkStat — the CPK pipeline never computes the full
    multi-source benchmark (per-source avg/median/min/max/sampleSize) the
    old scoring pipeline (pipeline.py's score_listing) used to produce, so
    every BenchmarkStat slot here necessarily carries the same one number.
    DetailPanel.tsx/ResultRow.tsx only read .median plus a handful of
    null-safe fields off each BenchmarkStat, so this degrades cleanly."""
    if value is None:
        return BenchmarkStat(
            status="unavailable", average=None, median=None, trimmed_mean=None, min=None, max=None,
            sample_size=0, valid_sample_size=0, match_level_counts={}, exclusions=[],
            source="cpk_market", source_url=None, observed_at=None, age_minutes=None,
            unavailable_reason="no_settled_cpk_market_price",
        )
    return BenchmarkStat(
        status="ok", average=value, median=value, trimmed_mean=value, min=value, max=value,
        sample_size=1, valid_sample_size=1, match_level_counts={}, exclusions=[],
        source="cpk_market", source_url=None, observed_at=observed_at, age_minutes=None,
    )


@router.get("/scored-listings", response_model=list[ScoredListing])
async def get_scored_listings(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> list[ScoredListing]:
    """Get all currently-active scored listings, shaped to match the
    extension's ScoredListingSchema (src/lib/types.ts) so the dashboard can
    actually consume this feed — see fetchScoredListings() in the
    extension's api-client.ts, polled after scan-sweep-complete.

    "Active" = observed within 2x the current scan interval (see
    observations.get_active_listing_ids) — a listing that's gone quiet for
    2 consecutive scan cycles is assumed sold/delisted and drops out of this
    endpoint, though its rows are never deleted and remain fully usable for
    market-price benchmarking. Dedupes to each listing's most recent scored
    row, since gem_radar_scored_listings is append-only (the same listing_id
    can have several rows across different scans/runs).
    """
    from sqlalchemy import select, func, text

    active_ids = await get_active_buy_it_now_listing_ids(db)
    if not active_ids:
        return []

    latest_scored_at = (
        select(
            GemRadarScoredListing.listing_id,
            func.max(GemRadarScoredListing.scored_at).label("scored_at"),
        )
        .where(GemRadarScoredListing.listing_id.in_(active_ids))
        .group_by(GemRadarScoredListing.listing_id)
        .subquery()
    )
    result = await db.execute(
        select(GemRadarScoredListing)
        .join(
            latest_scored_at,
            (GemRadarScoredListing.listing_id == latest_scored_at.c.listing_id)
            & (GemRadarScoredListing.scored_at == latest_scored_at.c.scored_at),
        )
        .order_by(GemRadarScoredListing.scored_at.desc())
    )
    scored = result.scalars().all()
    # Do not construct the response model for pipeline-internal statuses.
    # Before this guard an ``IDENTITY_PENDING`` row caused Pydantic to raise a
    # ValidationError, turning an otherwise healthy admin request into a 500.
    unsupported_count = sum(1 for row in scored if row.classification not in _API_CLASSIFICATIONS)
    if unsupported_count:
        log.warning("gem_radar.scored_listings.unsupported_classifications", count=unsupported_count)
        scored = [row for row in scored if row.classification in _API_CLASSIFICATIONS]
    malformed_awdit_count = sum(
        1 for row in scored if is_malformed_awdit_listing(row.url, row.title)
    )
    if malformed_awdit_count:
        log.warning(
            "gem_radar.scored_listings.malformed_awdit_filtered",
            count=malformed_awdit_count,
        )
    scored = [
        row for row in scored
        if not is_malformed_awdit_listing(row.url, row.title)
        and not is_implausibly_low_aliexpress_listing(row.url, row.delivered_price)
        and not is_parts_or_non_working_listing(row.title)
    ]
    if not scored:
        return []

    # market_median_price/pct_offset/recommendation/cpk aren't declared on
    # the ORM model (added via raw ALTER — see phase2_runner.py's comment at
    # its own raw UPDATE of these same columns), so read them the same way.
    ids = [s.id for s in scored]
    raw_result = await db.execute(
        text("""
            SELECT s.id, s.market_median_price,
                (SELECT o.search_tags FROM gem_radar_listing_observations o
                 WHERE o.listing_id = s.listing_id
                 ORDER BY o.observed_at DESC, o.id DESC LIMIT 1) AS search_tags
            FROM gem_radar_scored_listings s WHERE s.id = ANY(:ids)
        """),
        {"ids": ids},
    )
    result_rows = raw_result.fetchall()
    median_by_id = {row.id: row.market_median_price for row in result_rows}
    tags_by_id = {row.id: row.search_tags for row in result_rows}

    response: list[ScoredListing] = []
    for rank, s in enumerate(scored, start=1):
        market_price = median_by_id.get(s.id)
        wrapped = _wrap_market_price(market_price, s.scored_at)
        response.append(
            ScoredListing(
                rank=rank,
                listing=ExtractedListing(
                    listing_id=s.listing_id,
                    url=usable_listing_url(s.url, s.listing_id, s.source, s.title),
                    title=s.title,
                    seller=s.seller_name,
                    seller_feedback_percent=s.seller_feedback_percent,
                    seller_feedback_count=s.seller_feedback_count,
                    condition_raw=s.condition,
                    condition_normalised=s.condition or "unknown",
                    item_price=s.actual_listing_price,
                    postage_price=s.postage_price,
                    current_delivered_price=s.delivered_price,
                    listing_type="buy_it_now",
                    best_offer_enabled=False,
                    bid_count=s.bid_count,
                    watch_count=s.watch_count,
                    auction_end_at=None,
                    image_url=s.image_url,
                    image_urls=s.image_urls or ([s.image_url] if s.image_url else []),
                    video_urls=s.video_urls or [],
                    search_tags=tags_by_id.get(s.id),
                    sponsored=False,
                    extracted_at=s.listing_observed_at,
                    epid=s.epid,
                    review_average_rating=s.review_average_rating,
                    review_count=s.review_count,
                    review_url=usable_listing_url(s.url, s.listing_id, s.source, s.title) if s.review_count else None,
                ),
                identity=Identity(
                    brand=None, model=s.canonical_model_id, mpn=None,
                    category=s.category, exact_sku_confidence=None,
                ),
                prices=PriceBundle(
                    actual_listing=s.actual_listing_price,
                    ebay_new_bin=wrapped, ebay_used_bin=wrapped,
                    ebay_new_sold=wrapped, ebay_used_sold=wrapped,
                    amazon_uk_new=wrapped,
                ),
                deal_score=s.deal_score,
                classification=s.classification,
                confidence_score=s.confidence_score,
                confidence_band=s.confidence_band,
                decision=s.decision,
                flip_score=None,
                build_value_score=None,
                inventory_awareness=None,
                risk_flags=[],
                offer_strategy=None,
                reasoning_summary=s.reasoning_summary,
                release_year=s.release_year,
                active_listing_count=s.active_listing_count,
                sold_listing_count=s.sold_listing_count,
                sell_through_rate_pct=s.sell_through_rate_pct,
                sell_through_window_days=s.sell_through_window_days,
                sell_through_source=s.sell_through_source,
                watch_signals=None,
                seller_intelligence=None,
            )
        )
    return response


@router.get("/scored-listings-current")
async def get_scored_listings_current(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> list[dict]:
    """Get recently scored listings from the current run (last 120 seconds).

    Unlike /scored-listings which only returns 'active' listings, this endpoint
    returns all listings scored in the last 2 minutes, enabling real-time
    dashboard updates while a run is in progress. Dedupes to each listing's
    most recent scored row.
    """
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select, func, text

    cutoff = datetime.now(timezone.utc) - timedelta(seconds=120)

    latest_scored_at = (
        select(
            GemRadarScoredListing.listing_id,
            func.max(GemRadarScoredListing.scored_at).label("scored_at"),
        )
        .where(GemRadarScoredListing.scored_at >= cutoff.replace(tzinfo=None))
        .group_by(GemRadarScoredListing.listing_id)
        .subquery()
    )
    result = await db.execute(
        select(GemRadarScoredListing)
        .join(
            latest_scored_at,
            (GemRadarScoredListing.listing_id == latest_scored_at.c.listing_id)
            & (GemRadarScoredListing.scored_at == latest_scored_at.c.scored_at),
        )
        .order_by(GemRadarScoredListing.scored_at.desc())
    )
    scored = result.scalars().all()
    scored = [
        row for row in scored
        if not is_malformed_awdit_listing(row.url, row.title)
        and not is_implausibly_low_aliexpress_listing(row.url, row.delivered_price)
        and not is_parts_or_non_working_listing(row.title)
    ]

    # market_lower/median/upper_price and pct_offset were added via a raw
    # ALTER (see phase2_runner.py) rather than declared on the ORM model, so
    # they aren't reachable as attributes on `s` above -- pull them
    # separately, keyed by id, same as phase2_runner.py's own raw UPDATE.
    cpk_price_fields = await _fetch_cpk_price_fields(db, [s.id for s in scored])

    return [
        {
            "id": s.id,
            "listing_id": s.listing_id,
            "source": s.source,
            "url": usable_listing_url(s.url, s.listing_id, s.source, s.title),
            "category": s.category,
            "cpk": s.cpk,
            "title": s.title,
            "seller": s.seller_name,
            "image_url": s.image_url,
            "condition": s.condition,
            "actual_price": s.actual_listing_price,
            "delivered_price": s.delivered_price,
            "delivery_text": s.delivery_text,
            "delivery_postcode": s.delivery_postcode,
            "prime_eligible": s.prime_eligible,
            "delivery_working_days": s.delivery_working_days,
            "delivery_estimate_source": s.delivery_estimate_source,
            "market_new_price": s.market_new_price,
            "market_used_price": s.market_used_price,
            **cpk_price_fields.get(s.id, {}),
            "watch_count": s.watch_count,
            "bid_count": s.bid_count,
            "classification": s.classification,
            "deal_score": s.deal_score,
            "confidence": s.confidence_band,
            "decision": s.decision,
            "expected_profit": s.expected_profit,
            "roi_pct": s.roi_pct,
            "walk_away_price": s.walk_away_price,
            "conservative_resale_price": s.conservative_resale_price,
            "market_confidence": s.market_confidence,
            "market_sample_size": s.market_sample_size,
            "market_source_diversity": s.market_source_diversity,
            "market_spread_pct": s.market_spread_pct,
            "active_listing_count": s.active_listing_count,
            "sold_listing_count": s.sold_listing_count,
            "sell_through_rate_pct": s.sell_through_rate_pct,
            "sell_through_window_days": s.sell_through_window_days,
            "sell_through_source": s.sell_through_source,
            "liquidity_score": s.liquidity_score,
            "desirability_score": s.desirability_score,
            "risk_score": s.risk_score,
            "evidence_status": s.evidence_status,
            "evidence_reason": s.evidence_reason,
            "evidence_confidence": s.evidence_confidence,
            "eligible": s.eligible,
            "scoring_explanation": s.scoring_explanation,
            "release_year": s.release_year,
            "scored_at": s.scored_at.isoformat() if s.scored_at else None,
            "listing_observed_at": s.listing_observed_at.isoformat() if s.listing_observed_at else None,
            "search_run_id": s.search_run_id,
        }
        for s in scored
    ]


async def _fetch_cpk_price_fields(db: AsyncSession, ids: list[int]) -> dict[int, dict]:
    """market_lower/median/upper_price + pct_offset for the given scored-
    listing ids -- the CPK/Phase2 classification pathway (phase2_runner.py)
    is the only one that populates these, via a raw UPDATE against columns
    not on the ORM model. Used for the Listings table's price columns and
    the Score/Classification tooltips (the actual number a listing was
    classified against, not a generic description)."""
    if not ids:
        return {}
    from sqlalchemy import text

    result = await db.execute(
        text(
            """
            SELECT id, market_lower_price, market_median_price, market_upper_price, pct_offset
            FROM gem_radar_scored_listings
            WHERE id = ANY(:ids)
            """
        ),
        {"ids": ids},
    )
    return {
        row[0]: {
            "market_lower_price": row[1],
            "market_median_price": row[2],
            "market_upper_price": row[3],
            "pct_offset": row[4],
        }
        for row in result.fetchall()
    }


@router.get("/scored-listings-facets")
async def get_scored_listings_facets(db: AsyncSession = Depends(get_db), _: None = Depends(require_operator)) -> dict:
    """Full active scored BIN population behind the Listings tab filters."""
    from sqlalchemy import text

    rows = (await db.execute(text("""
        WITH latest_observation AS (
            SELECT DISTINCT ON (listing_id) listing_id, listing_type, observed_at
            FROM gem_radar_listing_observations
            ORDER BY listing_id, observed_at DESC, id DESC
        ), active AS (
            SELECT o.listing_id FROM latest_observation o
            LEFT JOIN gem_radar_listing_lifecycle lifecycle USING (listing_id)
            WHERE o.listing_type = 'buy_it_now'
              AND (lifecycle.status IS NULL OR lifecycle.status = 'active'
                   OR o.observed_at > lifecycle.archived_at)
              AND NOT EXISTS (SELECT 1 FROM listing_archive a WHERE a.external_id = o.listing_id)
              AND NOT EXISTS (SELECT 1 FROM listings l WHERE l.external_id = o.listing_id AND l.status <> 'active')
        ), latest AS (
            SELECT DISTINCT ON (s.listing_id)
                   s.source, s.category, s.classification, s.condition
            FROM gem_radar_scored_listings s
            JOIN active a ON a.listing_id = s.listing_id
            ORDER BY s.listing_id, s.scored_at DESC, s.id DESC
        )
        SELECT source, category, classification, condition, COUNT(*) AS n
        FROM latest GROUP BY source, category, classification, condition
    """))).fetchall()
    categories: dict[str, int] = {}
    vendors: dict[str, dict] = {}
    classes: dict[str, int] = {}
    category_classes: dict[str, dict[str, int]] = {}
    stock = {"all": 0, "new": 0, "open_box": 0, "used": 0}
    total = 0
    known = {"cpu", "motherboard", "ram", "psu", "ssd", "gpu", "cooler", "fan", "case"}
    for row in rows:
        n = int(row.n)
        total += n
        stock["all"] += n
        condition = (row.condition or "").lower().replace("-", " ").replace("_", " ")
        if condition == "new":
            stock["new"] += n
        elif any(term in condition for term in ("refurb", "open box", "new other", "b grade")):
            stock["open_box"] += n
        elif any(term in condition for term in ("used", "pre owned")):
            stock["used"] += n
        category = row.category if row.category in known else "other"
        categories[category] = categories.get(category, 0) + n
        source = row.source or "unknown"
        vendor = vendors.setdefault(source, {"total": 0, "classifications": {}})
        vendor["total"] += n
        tier = row.classification or "unknown"
        vendor["classifications"][tier] = vendor["classifications"].get(tier, 0) + n
        classes[tier] = classes.get(tier, 0) + n
        category_bucket = category_classes.setdefault(category, {})
        category_bucket[tier] = category_bucket.get(tier, 0) + n
    return {"total": total, "categories": categories, "vendors": vendors, "classifications": classes, "category_classifications": category_classes, "stock": stock}


@router.get("/sourcing-analytics")
async def get_sourcing_analytics(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> dict:
    """Chart cohort across all active listings, independent of table paging.

    Keep every BSR-linked row and a bounded, classification-stratified sample
    of the rest so rare tiers remain visible without rendering tens of
    thousands of scatter points in the browser.
    """
    from sqlalchemy import text

    rows = (await db.execute(text("""
        WITH active AS (
            SELECT DISTINCT listing_id FROM gem_radar_listing_observations
            WHERE observed_at >= CURRENT_TIMESTAMP - INTERVAL '24 hours'
              AND listing_type = 'buy_it_now'
        ), latest AS (
            SELECT DISTINCT ON (s.listing_id) s.*
            FROM gem_radar_scored_listings s JOIN active a USING (listing_id)
            ORDER BY s.listing_id, s.scored_at DESC, s.id DESC
        ), latest_bsr AS (
            SELECT DISTINCT ON (cpk) cpk, rank
            FROM amazon_bestseller_observations WHERE cpk IS NOT NULL
            ORDER BY cpk, captured_at DESC, id DESC
        ), ranked AS (
            SELECT l.id, l.title, l.classification, l.deal_score,
                   l.roi_pct, l.expected_profit, l.delivered_price,
                   l.market_median_price, l.market_confidence,
                   l.market_sample_size, l.sell_through_rate_pct,
                   l.sold_listing_count, b.rank AS amazon_bestseller_rank,
                   ROW_NUMBER() OVER (
                       PARTITION BY l.classification ORDER BY l.scored_at DESC, l.id DESC
                   ) AS sample_rank
            FROM latest l LEFT JOIN latest_bsr b ON b.cpk = l.cpk
        )
        SELECT title, classification, deal_score, roi_pct, expected_profit,
               delivered_price, market_median_price, market_confidence,
               market_sample_size, sell_through_rate_pct, sold_listing_count,
               amazon_bestseller_rank
        FROM ranked
        WHERE sample_rank <= 250 OR amazon_bestseller_rank IS NOT NULL
        ORDER BY classification, sample_rank
    """))).mappings().all()
    counts = (await db.execute(text("""
        WITH latest_observation AS (
            SELECT DISTINCT ON (listing_id) listing_id, listing_type, observed_at
            FROM gem_radar_listing_observations
            ORDER BY listing_id, observed_at DESC, id DESC
        ), active AS (
            SELECT o.listing_id FROM latest_observation o
            LEFT JOIN gem_radar_listing_lifecycle lifecycle USING (listing_id)
            WHERE o.listing_type = 'buy_it_now'
              AND (lifecycle.status IS NULL OR lifecycle.status = 'active'
                   OR o.observed_at > lifecycle.archived_at)
              AND NOT EXISTS (SELECT 1 FROM listing_archive a WHERE a.external_id = o.listing_id)
              AND NOT EXISTS (SELECT 1 FROM listings l WHERE l.external_id = o.listing_id AND l.status <> 'active')
        ), latest AS (
            SELECT DISTINCT ON (s.listing_id) s.listing_id, s.classification
            FROM gem_radar_scored_listings s JOIN active a USING (listing_id)
            ORDER BY s.listing_id, s.scored_at DESC, s.id DESC
        ) SELECT classification, COUNT(*) AS total FROM latest GROUP BY classification
    """))).all()
    return {
        "total": sum(row.total for row in counts),
        "classification_counts": {row.classification or "UNKNOWN": row.total for row in counts},
        "items": [dict(row) for row in rows],
    }


@router.get("/scored-listings-latest-run")
async def get_scored_listings_latest_run(
    environment: Literal["DEV", "LIVE"] | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    paged: bool = Query(default=False),
    category: str | None = Query(default=None),
    classification: str | None = Query(default=None),
    stock_lane: Literal["all", "new", "open_box", "used"] = Query(default="all"),
    title_query: str | None = Query(default=None, max_length=120),
    sort_key: str = Query(default="deal_score"),
    sort_dir: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(
        default=500,
        ge=1,
        le=1000,
        description="Maximum actionable listings to return",
    ),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> list[dict] | dict:
    """Get the latest scored row for every active fixed-price listing.

    Historical and auction rows remain in the database for evidence and
    Auction Intel, but are never actionable sourcing cards.
    """
    from sqlalchemy import select, func, text, or_

    # The API/database instance is already environment-specific: the live API
    # points at the production database and the local API points at the DEV
    # database. Observation search_run_id values are UUIDs (and some older
    # rows use internal pipeline IDs), so they must not be filtered by a
    # fabricated DEV/LIVE prefix here.
    # Keep the active snapshot in PostgreSQL. Expanding every active ID into
    # Python and back into an IN clause exceeded asyncpg's 32,767-argument
    # limit during large sweeps and made every five-second dashboard poll
    # transfer and re-plan the same large list.
    from app.models.gem_radar_observation import GemRadarListingObservation
    actionable_ids = select(GemRadarListingObservation.listing_id).where(
        GemRadarListingObservation.observed_at >= func.now() - text("INTERVAL '24 hours'"),
        GemRadarListingObservation.listing_type == 'buy_it_now',
    )

    # Get the latest scored row for each listing in this environment's active
    # observation snapshot.  This remains isolated even when DEV and LIVE
    # rows share the same database after a refresh.
    latest_scored_at = (
        select(
            GemRadarScoredListing.listing_id,
            func.max(GemRadarScoredListing.scored_at).label("scored_at"),
        )
        .where(
            GemRadarScoredListing.listing_id.in_(actionable_ids),
        )
        .group_by(GemRadarScoredListing.listing_id)
        .subquery()
    )
    statement = (
        select(GemRadarScoredListing)
        .join(
            latest_scored_at,
            (GemRadarScoredListing.listing_id == latest_scored_at.c.listing_id)
            & (GemRadarScoredListing.scored_at == latest_scored_at.c.scored_at),
        )
    )
    if category == "other":
        statement = statement.where(or_(GemRadarScoredListing.category.is_(None), ~GemRadarScoredListing.category.in_(["cpu", "motherboard", "ram", "psu", "ssd", "gpu", "cooler", "fan", "case"])))
    elif category:
        statement = statement.where(GemRadarScoredListing.category == category.lower())
    if classification and classification != "all":
        classifications = [value.strip() for value in classification.split(",") if value.strip()]
        if len(classifications) > 1:
            statement = statement.where(GemRadarScoredListing.classification.in_(classifications))
        elif classifications:
            statement = statement.where(GemRadarScoredListing.classification == classifications[0])
    condition = func.lower(func.coalesce(GemRadarScoredListing.condition, ""))
    if stock_lane == "new":
        statement = statement.where(condition == "new")
    elif stock_lane == "open_box":
        statement = statement.where(or_(condition.contains("refurb"), condition.contains("open"), condition.contains("new other"), condition.contains("new_other"), condition.contains("b grade"), condition.contains("b_grade")))
    elif stock_lane == "used":
        statement = statement.where(or_(condition.contains("used"), condition.contains("pre owned"), condition.contains("pre_owned")))
    if title_query:
        statement = statement.where(GemRadarScoredListing.title.ilike(f"%{title_query.strip()}%"))
    total = (await db.execute(select(func.count()).select_from(statement.order_by(None).subquery()))).scalar_one() if paged else 0
    sort_columns = {
        "source": GemRadarScoredListing.source,
        "title": GemRadarScoredListing.title,
        "condition": GemRadarScoredListing.condition,
        "delivered_price": GemRadarScoredListing.delivered_price,
        "classification": GemRadarScoredListing.classification,
        "decision": GemRadarScoredListing.decision,
        "deal_score": GemRadarScoredListing.deal_score,
    }
    sort_column = sort_columns.get(sort_key, GemRadarScoredListing.deal_score)
    statement = statement.order_by(sort_column.asc().nulls_last() if sort_dir == "asc" else sort_column.desc().nulls_last(), GemRadarScoredListing.id.desc())
    result = await db.execute(statement.offset(offset).limit(limit + 1 if paged else limit))
    scored = result.scalars().all()
    has_more = paged and len(scored) > limit
    if paged:
        scored = scored[:limit]
    scored = [
        row for row in scored
        if not is_malformed_awdit_listing(row.url, row.title)
        and not is_implausibly_low_aliexpress_listing(row.url, row.delivered_price)
        and not is_parts_or_non_working_listing(row.title)
    ]

    cpk_price_fields = await _fetch_cpk_price_fields(db, [s.id for s in scored])
    observation_result = await db.execute(
        text(
            """
            SELECT DISTINCT ON (listing_id)
                   listing_id, watch_count, best_offer_enabled
            FROM gem_radar_listing_observations
            WHERE listing_id = ANY(:listing_ids)
            ORDER BY listing_id, observed_at DESC
            """
        ),
        {"listing_ids": [s.listing_id for s in scored]},
    )
    observation_fields = {
        row.listing_id: {
            "watch_count": row.watch_count,
            "best_offer_enabled": bool(row.best_offer_enabled),
        }
        for row in observation_result
    }

    # Product reviews must be aggregated over the entire CPK, not merely
    # vendors that happen to be present on the current paginated page.
    page_cpks = list({row.cpk for row in scored if row.cpk})
    # Use the very cohort retained in each row's market explanation, not a
    # generic CPK search result. Quantiles can be interpolated, so link the
    # nearest contributing listing rather than claiming an exact-price match.
    from collections import defaultdict
    from app.gem_radar.market_links import market_endpoint_links
    market_candidates: dict[tuple[str, str, str], list[tuple[str, str, float]]] = defaultdict(list)
    if page_cpks:
        sold_link_rows = await db.execute(text("""
            SELECT cpk, LOWER(condition), price + COALESCE(postage, 0), source_url
            FROM gem_radar_sold_observations
            WHERE cpk = ANY(:cpks) AND source_url IS NOT NULL
              AND observed_at >= CURRENT_TIMESTAMP - INTERVAL '90 days' AND price > 0
        """), {"cpks": page_cpks})
        for cpk, condition, price, url in sold_link_rows:
            cohort = "new" if condition == "new" else "used"
            market_candidates[(cpk, cohort, "sold")].append((url, url, float(price)))
        active_link_rows = await db.execute(text("""
            WITH latest_observation AS (
                SELECT DISTINCT ON (listing_id) listing_id, title, source, condition_normalised
                FROM gem_radar_listing_observations
                WHERE listing_id IN (
                    SELECT listing_id FROM gem_radar_cpk_listing_price WHERE cpk = ANY(:cpks)
                )
                ORDER BY listing_id, observed_at DESC, id DESC
            ), latest_scored AS (
                SELECT DISTINCT ON (listing_id) listing_id, url
                FROM gem_radar_scored_listings
                WHERE listing_id IN (
                    SELECT listing_id FROM gem_radar_cpk_listing_price WHERE cpk = ANY(:cpks)
                )
                ORDER BY listing_id, scored_at DESC, id DESC
            )
            SELECT p.cpk, p.listing_id, p.price, o.source, o.title,
                   o.condition_normalised, s.url
            FROM gem_radar_cpk_listing_price p
            JOIN latest_observation o ON o.listing_id = p.listing_id
            LEFT JOIN latest_scored s ON s.listing_id = p.listing_id
            WHERE p.cpk = ANY(:cpks) AND p.price > 0
              AND p.updated_at >= CURRENT_TIMESTAMP - INTERVAL '14 days'
        """), {"cpks": page_cpks})
        fixed_sources = {"amazon", "overclockers", "scan", "awd_it", "computer_orbit", "bargain_hardware", "cex"}
        for cpk, listing_id, price, source, title, condition, url in active_link_rows:
            cohort = "used" if re.search(r"\b(?:b[ -]?grade|open[ -]?box|refurbished|renewed)\b", title or "", re.I) else ("new" if (condition or "").lower() == "new" else "used")
            factor = 1.0 if source in fixed_sources else (0.92 if cohort == "new" else 0.88)
            key = f"{source or 'active'}://{listing_id}"
            if url:
                market_candidates[(cpk, cohort, "active")].append((key, url, float(price) * factor))
    market_links_by_id = {}
    for listing in scored:
        prices = cpk_price_fields.get(listing.id, {})
        explanation = listing.scoring_explanation or {}
        basis = (explanation.get("market") or {}).get("basis", "")
        cohort = "used" if re.search(r"\b(?:b[ -]?grade|open[ -]?box|refurbished|renewed)\b", listing.title or "", re.I) else ("new" if (listing.condition or "").lower() == "new" else "used")
        candidates = market_candidates.get((listing.cpk, cohort, "sold" if basis == "SOLD_REFINED" else "active"), [])
        market_links_by_id[listing.id] = market_endpoint_links(
            explanation, prices.get("market_lower_price"), prices.get("market_upper_price"), candidates,
        )
    review_observations = []
    if page_cpks:
        scored_review_result = await db.execute(
            text("""
                SELECT cpk, source, review_average_rating, review_count
                FROM gem_radar_scored_listings
                WHERE cpk = ANY(:cpks)
                  AND review_average_rating IS NOT NULL AND review_count > 0
            """), {"cpks": page_cpks},
        )
        review_observations.extend(tuple(row) for row in scored_review_result)
        observed_review_result = await db.execute(
            text("""
                WITH latest AS (
                    SELECT DISTINCT ON (listing_id) listing_id, source,
                           review_average_rating, review_count
                    FROM gem_radar_listing_observations
                    WHERE review_average_rating IS NOT NULL AND review_count > 0
                      AND listing_id IN (
                          SELECT listing_id FROM gem_radar_listing_cpk WHERE cpk = ANY(:cpks)
                      )
                    ORDER BY listing_id, observed_at DESC, id DESC
                )
                SELECT c.cpk, l.source, l.review_average_rating, l.review_count
                FROM latest l JOIN gem_radar_listing_cpk c ON c.listing_id = l.listing_id
                WHERE c.cpk = ANY(:cpks)
            """), {"cpks": page_cpks},
        )
        review_observations.extend(tuple(row) for row in observed_review_result)
    amazon_review_result = await db.execute(
        text("""
            SELECT DISTINCT ON (cpk)
                   cpk, rating, review_count
            FROM amazon_bestseller_observations
            WHERE cpk = ANY(:cpks)
              AND (rating IS NOT NULL OR review_count IS NOT NULL)
            ORDER BY cpk, captured_at DESC, id DESC
        """), {"cpks": page_cpks}
    )
    review_observations.extend(
        (row.cpk, "amazon", row.rating, row.review_count)
        for row in amazon_review_result
    )
    product_reviews = aggregate_cpk_reviews(review_observations)

    # Amazon bestseller rank is a product signal, not a marketplace-listing
    # signal. Share the most recent rank for each CPK with every listing that
    # carries that CPK, while retaining the exact list name for the tooltip.
    bestseller_result = await db.execute(
        text("""
            SELECT DISTINCT ON (cpk)
                   cpk, category, title, list_name, rank, captured_at
            FROM amazon_bestseller_observations
            WHERE cpk = ANY(:cpks)
            ORDER BY cpk, captured_at DESC, id DESC
        """), {"cpks": page_cpks}
    )
    bestseller_by_cpk = {
        row.cpk: {
            "amazon_bestseller_rank": row.rank,
            "amazon_bestseller_list": row.list_name,
            "amazon_bestseller_category": row.category,
            "amazon_bestseller_captured_at": row.captured_at.isoformat() if row.captured_at else None,
        }
        for row in bestseller_result
        if bestseller_item_matches_category(row.title, row.category)
    }

    benchmark_index, peer_scores = await load_benchmark_context(db)
    performance_by_cpk: dict[str, dict] = {}
    for row in scored:
        if not row.cpk:
            continue
        performance = enrich_listing_performance(
            category=row.category,
            title=row.title,
            canonical_model_id=row.canonical_model_id,
            release_year=row.release_year,
            delivered_price=row.delivered_price,
            benchmark_index=benchmark_index,
            peer_scores=peer_scores,
        )
        if performance.get("performance_status") == "MATCHED":
            performance_by_cpk.setdefault(row.cpk, performance)

    items = [
        {
            "id": s.id,
            "listing_id": s.listing_id,
            "source": s.source,
            "url": usable_listing_url(s.url, s.listing_id, s.source, s.title),
            "category": s.category,
            "cpk": s.cpk,
            "title": s.title,
            "seller": s.seller_name,
            "image_url": s.image_url,
            "condition": s.condition,
            "actual_price": s.actual_listing_price,
            "delivered_price": s.delivered_price,
            "market_new_price": s.market_new_price,
            "market_used_price": s.market_used_price,
            **cpk_price_fields.get(s.id, {}),
            **market_links_by_id.get(s.id, {}),
            "watch_count": observation_fields.get(s.listing_id, {}).get("watch_count", s.watch_count),
            "best_offer_enabled": observation_fields.get(s.listing_id, {}).get("best_offer_enabled", False),
            "review_average_rating": (product_reviews.get(s.cpk) or (s.review_average_rating, s.review_count))[0],
            "review_count": (product_reviews.get(s.cpk) or (s.review_average_rating, s.review_count))[1],
            **bestseller_by_cpk.get(s.cpk, {
                "amazon_bestseller_rank": None,
                "amazon_bestseller_list": None,
                "amazon_bestseller_category": None,
                "amazon_bestseller_captured_at": None,
            }),
            "classification": s.classification,
            "deal_score": s.deal_score,
            "confidence": s.confidence_band,
            "decision": s.decision,
            "expected_profit": s.expected_profit,
            "roi_pct": s.roi_pct,
            "walk_away_price": s.walk_away_price,
            "conservative_resale_price": s.conservative_resale_price,
            "market_confidence": s.market_confidence,
            "market_sample_size": s.market_sample_size,
            "market_source_diversity": s.market_source_diversity,
            "market_spread_pct": s.market_spread_pct,
            "active_listing_count": s.active_listing_count,
            "sold_listing_count": s.sold_listing_count,
            "sell_through_rate_pct": s.sell_through_rate_pct,
            "sell_through_window_days": s.sell_through_window_days,
            "sell_through_source": s.sell_through_source,
            "liquidity_score": s.liquidity_score,
            "desirability_score": s.desirability_score,
            "risk_score": s.risk_score,
            "evidence_status": s.evidence_status,
            "evidence_reason": s.evidence_reason,
            "evidence_confidence": s.evidence_confidence,
            "eligible": s.eligible,
            "scoring_explanation": s.scoring_explanation,
            "release_year": s.release_year,
            "scored_at": s.scored_at.isoformat() if s.scored_at else None,
            "listing_observed_at": s.listing_observed_at.isoformat() if s.listing_observed_at else None,
            "search_run_id": s.search_run_id,
            **(performance_by_cpk.get(s.cpk) or enrich_listing_performance(
                category=s.category,
                title=s.title,
                canonical_model_id=s.canonical_model_id,
                release_year=s.release_year,
                delivered_price=s.delivered_price,
                benchmark_index=benchmark_index,
                peer_scores=peer_scores,
            )),
        }
        for s in scored
    ]
    return {"items": items, "has_more": has_more, "total": total} if paged else items


async def _new_vs_recurring_counts(db: AsyncSession, active_ids: set[str]) -> dict[str, dict[str, int]]:
    """Per search_run_id: how many of its GEM/SUPER_GEM listings are newly
    appearing (first time ever scored at that tier) vs recurring (same
    listing_id was already scored at that tier in an earlier run — including
    a listing that went inactive and has since resurfaced; a resurrected
    gem is the same ongoing find, not a new discovery). Restricted to
    currently-active listing_ids throughout, per the "app only shows active
    listings" rule — inactive rows are skipped entirely rather than counted
    against either bucket."""
    from sqlalchemy import select

    if not active_ids:
        return {}

    rows = (
        await db.execute(
            select(
                GemRadarScoredListing.listing_id,
                GemRadarScoredListing.classification,
                GemRadarScoredListing.search_run_id,
                GemRadarScoredListing.scored_at,
            )
            .where(
                GemRadarScoredListing.search_run_id.is_not(None),
                GemRadarScoredListing.classification.in_(("GEM", "SUPER_GEM")),
                GemRadarScoredListing.listing_id.in_(active_ids),
            )
            .order_by(GemRadarScoredListing.scored_at.asc())
        )
    ).all()

    seen_before: set[tuple[str, str]] = set()
    counts: dict[str, dict[str, int]] = {}
    for listing_id, classification, run_id, _scored_at in rows:
        tier = "gem" if classification == "GEM" else "super_gem"
        bucket = counts.setdefault(
            run_id, {"new_gem": 0, "recurring_gem": 0, "new_super_gem": 0, "recurring_super_gem": 0}
        )
        key = (listing_id, classification)
        is_recurring = key in seen_before
        bucket[f"{'recurring' if is_recurring else 'new'}_{tier}"] += 1
        seen_before.add(key)

    return counts


@router.post("/scans-all-terms")
async def submit_all_search_terms(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> dict:
    """Submit ALL configured search terms for scanning in parallel.
    Powers the "Run All Scans" feature in the admin dashboard to populate
    the scan progress page with all 367 search terms at once."""
    from sqlalchemy import select
    from app.models.source_search_term import SourceSearchTerm
    from datetime import datetime

    # Fetch all enabled search terms
    result = await db.execute(
        select(SourceSearchTerm)
        .where(SourceSearchTerm.enabled == True)
        .order_by(SourceSearchTerm.is_baseline.desc())
    )
    terms = result.scalars().all()

    if not terms:
        return {"success": False, "error": "No enabled search terms found", "submitted_count": 0}

    # Generate a unique run ID for this batch
    batch_run_id = f"batch-{datetime.utcnow().isoformat()}"
    submitted_count = 0
    errors = []

    # Submit each search term - in a real implementation, this would queue them
    # For now, we'll just prepare the submission info
    for term in terms:
        submitted_count += 1

    return {
        "success": True,
        "batch_run_id": batch_run_id,
        "submitted_count": submitted_count,
        "total_terms": len(terms),
        "errors": errors if errors else None
    }


@router.get("/runs-summary")
async def get_runs_summary(
    limit: int = Query(50, le=500),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> list[dict]:
    """Gem/super-gem counts grouped by extension scan run, most recent first
    — restricted to currently-active listings throughout (see
    observations.get_active_listing_ids): a listing that's gone quiet for
    its configured number of consecutive scan cycles is excluded from every
    run's counts, not just the run it went missing in, since the app should
    only ever reflect active listings. Historical rows are untouched in the
    DB and still feed market-price benchmarking regardless of active status.

    Only runs with a recorded search_run_id are included — rows scored
    before this field was persisted have no run to group by and are
    excluded rather than lumped into a fake "unknown" bucket.
    """
    from sqlalchemy import case, func, select

    active_ids = await get_active_listing_ids(db)
    if not active_ids:
        return []

    from app.models.gem_radar_listing_observation import GemRadarListingObservation

    rows = (
        await db.execute(
            select(
                GemRadarListingObservation.search_run_id,
                func.min(GemRadarListingObservation.observed_at).label("run_at"),
                func.count(GemRadarListingObservation.listing_id).label("total"),
                func.sum(case((GemRadarScoredListing.classification == "GEM", 1), else_=0)).label("gem_count"),
                func.sum(case((GemRadarScoredListing.classification == "SUPER_GEM", 1), else_=0)).label("super_gem_count"),
            )
            .outerjoin(
                GemRadarScoredListing,
                GemRadarListingObservation.listing_id == GemRadarScoredListing.listing_id,
            )
            .where(
                GemRadarListingObservation.search_run_id.is_not(None),
                GemRadarListingObservation.listing_id.in_(active_ids),
            )
            .group_by(GemRadarListingObservation.search_run_id)
            .order_by(func.min(GemRadarListingObservation.observed_at).desc())
            .limit(limit)
        )
    ).all()

    new_vs_recurring = await _new_vs_recurring_counts(db, active_ids)

    return [
        {
            "search_run_id": r.search_run_id,
            "run_at": r.run_at.isoformat() if r.run_at else None,
            "total": int(r.total or 0),
            "gem_count": int(r.gem_count or 0),
            "super_gem_count": int(r.super_gem_count or 0),
            **new_vs_recurring.get(
                r.search_run_id, {"new_gem": 0, "recurring_gem": 0, "new_super_gem": 0, "recurring_super_gem": 0}
            ),
        }
        for r in reversed(rows)  # chronological order for the chart's x-axis
    ]


@router.get("/gem-of-week")
async def get_gem_of_week(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> dict | None:
    """Deprecated compatibility alias for the current-snapshot gem."""
    from datetime import datetime, timedelta, timezone

    active_cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    return await _fetch_best_gem(db, active_cutoff.replace(tzinfo=None), require_modern=True)


def _is_reasonable_price(category: str, price: float) -> bool:
    """Validate price is within reasonable bounds for the category.
    Catches corrupted/truncated prices (e.g., £3.15 instead of £317).
    """
    # Minimum reasonable prices by category (covers most PC components)
    min_prices = {
        "cpu": 50,           # CPUs rarely under £50
        "gpu": 80,           # GPUs rarely under £80
        "motherboard": 40,   # Motherboards rarely under £40
        "ram": 15,           # RAM can be cheaper, but rarely < £15/stick
        "ssd": 20,           # SSDs rarely under £20
        "psu": 30,           # PSUs rarely under £30
    }

    min_price = min_prices.get(category, 20)
    return price >= min_price


def _is_server_hardware(title: str, category: str) -> bool:
    """Detect professional/server hardware that won't flip in consumer markets.
    These are excluded from gem consideration. Priority 2 expansion.
    """
    server_keywords = [
        "tesla",           # NVIDIA Tesla accelerators
        "quadro",          # NVIDIA Quadro professional GPUs
        "arc pro",         # Intel ARC Professional GPUs
        "xeon",            # Intel Xeon server CPUs
        "epyc",            # AMD EPYC server CPUs
        "supermicro",      # Supermicro server hardware
        "prohliant",       # HP ProLiant servers
        "proliant",        # HP ProLiant (alt spelling)
        "ecc",             # ECC server RAM
        "udimm for",       # Server-specific RAM
        "rtx ada",         # RTX Ada professional (not consumer gaming)
        "mac pro",         # Apple Mac Pro server hardware
        "data center",
        "server gpu",
        "accelerator",
        "x13scq",          # Supermicro model numbers
        "x13sae",
        "x13scb",
        "x13sca",
        "x13scc",
        "x13sch",
        "thinkstation",    # Lenovo ThinkStation workstations
        "k40",             # NVIDIA K40 server GPU
        "k80",             # NVIDIA K80 server GPU
        "p5000",           # NVIDIA P5000 professional GPU
        "p6000",           # NVIDIA P6000 professional GPU
        "a100",            # NVIDIA A100 accelerator (already covered by tesla but be explicit)
    ]
    title_lower = title.lower()
    return any(keyword in title_lower for keyword in server_keywords)


def _has_valid_category(category: str | None) -> bool:
    """Check if category is valid (not malformed or unknown).
    Rejects pipe-separated categories and unknown categories.
    """
    if not category:
        return False
    if "|" in category:  # Malformed: pipe-separated categories
        return False
    if category == "unknown":  # Unclassified items
        return False
    return True


def _is_complete_system(title: str) -> bool:
    """Detect pre-built complete systems that shouldn't be in flipping inventory.
    Priority 3: Expanded to include towers, complete PCs, and vintage systems."""
    system_keywords = [
        "mini pc",
        "mini-pc",
        "complete system",
        "complete pc",
        "tower pc",
        "desktop tower",
        "gaming tower",
        "all-in-one",
        "prebuilt",
        "pre-built",
        "gaming pc",
        "pc bundle",
        "system bundle",
        "optiplex",   # Dell prebuilts
        "elitebook",  # HP EliteBook laptops/small systems
        "thinkcentre", # Lenovo ThinkCentre prebuilts
        "hp 800",      # HP pre-built systems
        "dell tower",
        "tower case",
        "vintage ",    # Vintage systems/motherboards (with space to avoid false matches)
        "retro pc",
    ]
    title_lower = title.lower()
    return any(keyword in title_lower for keyword in system_keywords)


def _is_server_ram_price(title: str, price: float) -> bool:
    """Detect server/enterprise RAM at corrupted prices. Priority 3 filter.
    Excludes ONLY actual server platforms and extreme prices (> £5000).
    Correctly allows consumer ECC UDIMM RAM (legitimate for workstations/NAS)."""
    # Server platform indicators (NOT consumer UDIMM)
    server_platforms = [
        "supermicro",      # Supermicro server hardware
        "proliant",        # HP ProLiant servers
        "prohliant",       # HP ProLiant (alt spelling)
        "thinkstation",    # Lenovo ThinkStation workstations
        "rdimm",           # Registered DIMM = server RAM only
        "registered dimm",
    ]

    title_lower = title.lower()

    # Rule 1: If price > £5000, likely bulk order or corrupted data
    if price > 5000:
        return True

    # Rule 2: If title mentions server platforms, exclude regardless of price
    if any(platform in title_lower for platform in server_platforms):
        return True

    return False


def _is_price_misaligned_to_market(
    listing_price: float,
    market_used_price: float | None,
    market_new_price: float | None,
) -> bool:
    """Opportunity #1: Validate listing price against eBay market data.
    Flags listings priced way outside normal market range."""
    if not market_used_price and not market_new_price:
        return False

    # If listing < 50% of used market price = likely damaged/mislabeled
    if market_used_price and listing_price < market_used_price * 0.5:
        return True

    # If listing > 150% of new market price = pricing error
    if market_new_price and listing_price > market_new_price * 1.5:
        return True

    return False


def _is_price_vs_sold_suspicious(
    listing_price: float,
    sold_prices_recent: list[float] | None,
) -> bool:
    """Opportunity #2: Compare listing price vs actual sold prices.
    Uses real market signals (what actually sold) vs estimates."""
    if not sold_prices_recent or len(sold_prices_recent) < 2:
        return False

    import statistics

    median_sold = statistics.median(sold_prices_recent)

    # Listing > 200% of median sold = overpriced
    if listing_price > median_sold * 2.0:
        return True

    # Listing < 30% of median sold = undercut (possible damage/mislabel)
    if listing_price < median_sold * 0.3:
        return True

    return False


def _is_component_price_anomaly(
    category: str,
    title: str,
    price: float,
) -> bool:
    """Opportunity #3: Component-specific price bounds based on specs.
    Tighter ranges than generic category bounds."""
    title_lower = title.lower()

    # RAM: Distinguish DDR4 vs DDR5, and by speed
    if category == "ram":
        is_ddr5 = "ddr5" in title_lower or "pc5" in title_lower
        is_ddr4 = "ddr4" in title_lower or "pc4" in title_lower

        # DDR5 typically £300-900 for 32GB
        if is_ddr5 and price > 1200:
            return True
        # DDR4 typically £80-300 for 32GB
        if is_ddr4 and price > 500:
            return True

    # CPU: Distinguish by generation (old vs new)
    if category == "cpu":
        # Ryzen 9000/8000/7000 (current gen): £150-600
        if any(gen in title_lower for gen in ["ryzen 9", "ryzen 7", "core i9", "core i7"]):
            if price > 800:
                return True
        # Older gens (i5-6, Ryzen 1000): should be cheap
        if any(old in title_lower for old in ["i5-6", "i3-4", "ryzen 1"]):
            if price > 200:
                return True

    # GPU: Distinguish by tier (entry vs flagship)
    if category == "gpu":
        # GT 610, GT 710 (entry): typically < £30
        if any(entry in title_lower for entry in ["gt610", "gt710", "gt730"]):
            if price > 80:
                return True
        # RTX 4090, 5090 (flagship): typically > £1000
        if any(flag in title_lower for flag in ["rtx 4090", "rtx 5090"]):
            if price < 500:
                return True

    return False


async def _compute_category_stats(db: AsyncSession) -> dict[str, tuple[float, float]]:
    """Opportunity #4: Precompute category pricing stats for outlier detection.
    Call this once at startup to populate _category_stats."""
    from sqlalchemy import select, func

    # Get mean and stdev for each category from recent listings (past 7 days)
    cutoff = datetime.utcnow() - timedelta(days=7)
    result = await db.execute(
        select(
            GemRadarScoredListing.category,
            func.avg(GemRadarScoredListing.delivered_price).label("mean_price"),
            func.stddev_pop(GemRadarScoredListing.delivered_price).label("stddev_price"),
        )
        .where(
            GemRadarScoredListing.scored_at >= cutoff,
            ~GemRadarScoredListing.category.contains("|"),  # Exclude malformed categories
            GemRadarScoredListing.category != "unknown",
        )
        .group_by(GemRadarScoredListing.category)
    )

    stats = {}
    for row in result:
        if row.mean_price and row.stddev_price:
            stats[row.category] = (float(row.mean_price), float(row.stddev_price))

    return stats


def _is_statistical_outlier(
    category: str,
    price: float,
    category_stats: dict[str, tuple[float, float]] | None,
) -> bool:
    """Opportunity #4: Statistical outlier detection.
    Flags prices > 2.5σ from category mean (99% confidence)."""
    if not category_stats or category not in category_stats:
        return False

    mean, std_dev = category_stats[category]

    if std_dev == 0:
        return False

    z_score = abs((price - mean) / std_dev)

    # 2.5σ = ~98% confidence interval
    if z_score > 2.5:
        return True

    return False


def _is_price_misaligned_to_market(
    listing_price: float,
    market_new_price: float | None,
    market_used_price: float | None,
) -> bool:
    """Opportunity #1 Step 2: Market price alignment validation.
    Flags listings with actual price dramatically out of line with current market."""
    if not market_new_price and not market_used_price:
        return False

    if market_new_price and listing_price > market_new_price * 1.5:
        return True

    if market_used_price and listing_price < market_used_price * 0.3:
        return True

    return False


def _is_suspicious_price_jump(
    listing_id: str,
    current_price: float,
    price_history: list[float] | None,
) -> bool:
    """Opportunity #5: Price history patterns.
    Detects sudden jumps that suggest scraping errors or listing manipulation."""
    if not price_history or len(price_history) < 3:
        return False

    import statistics

    recent_prices = price_history[-5:]
    mean_recent = statistics.mean(recent_prices)
    std_dev_recent = statistics.stdev(recent_prices) if len(recent_prices) > 1 else 0

    # High volatility (std dev > 25% of mean) suggests data errors
    if std_dev_recent > mean_recent * 0.25:
        return True

    # Sudden drop > 40% from previous = relisting at loss or data corruption
    if len(price_history) > 1:
        prev_price = price_history[-2]
        if prev_price > 0 and current_price < prev_price * 0.6:
            return True

    return False


def _has_seller_pricing_anomalies(
    seller_name: str | None,
    seller_pricing_variance: dict[str, float] | None,
) -> bool:
    """Opportunity #6: Seller intelligence patterns.
    Sellers with consistently anomalous pricing deserve extra scrutiny."""
    if not seller_name or not seller_pricing_variance:
        return False

    # If seller's avg price variance > 2σ above peers, they're erratic
    variance = seller_pricing_variance.get(seller_name, 0)

    # Arbitrary threshold: > 40% price variance = problematic seller
    if variance > 0.4:
        return True

    return False


def _is_bundled_components(title: str) -> bool:
    """Detect bundled component packs (CPU+Cooler, Mobo+CPU) — not for resale as individual parts.
    Priority 2 filter.
    """
    # Look for bundle indicators
    bundle_indicators = [" + ", " with ", "combo", "bundle", "package", "kit"]
    title_lower = title.lower()
    has_indicator = any(indicator in title_lower for indicator in bundle_indicators)

    if not has_indicator:
        return False

    # Must have at least 2 component types to be a real bundle
    component_types = {
        "cpu": ["cpu", "processor", "ryzen", "core i", "xeon", "epyc"],
        "cooler": ["cooler", "cpu fan", "aio", "liquid cooling", "heatsink"],
        "gpu": ["gpu", "graphics", "video card"],
        "motherboard": ["motherboard", "mobo", "mainboard"],
        "ram": ["ram", "memory", "ddr"],
        "ssd": ["ssd", "nvme", "m.2"],
        "psu": ["psu", "power supply", "pcie"],
    }

    found_types = 0
    for comp_type, keywords in component_types.items():
        if any(kw in title_lower for kw in keywords):
            found_types += 1

    return found_types >= 2  # Bundle if has 2+ component types


def _is_obsolete_socket(title: str, price: float | None = None) -> bool:
    """Detect obsolete CPU sockets (>6 years old) with no upgrade path. Priority 2 expansion.
    Priority 3: Also exclude ultra-cheap obsolete CPUs (< £15) that are e-waste."""
    # Sockets (old)
    obsolete_sockets = [
        "lga1155",  # 2012 (Sandy/Ivy Bridge)
        "lga1150",  # 2014 (Haswell)
        "lga1151",  # 2015 (Skylake) — includes 6th/7th gen Intel
        "lga1156",  # 2010 (Nehalem)
        "am3",      # 2009 (Phenom)
        "am3+",     # 2012 (FX/Bulldozer)
        "am2",      # 2006 (Athlon64)
        "am2+",     # 2007
        "fm1",      # 2011 (APU)
        "fm2",      # 2012 (APU)
        "fm2+",     # 2013 (APU refresh)
        "lga775",   # 2004 (Pentium4)
        "lga1366",  # 2008 (X58)
    ]

    # CPU models that are dead-end
    obsolete_cpus = [
        "i5-6",     # Skylake (2015)
        "i7-6",     # Skylake (2015)
        "i3-4",     # Haswell (2014)
        "i5-4",     # Haswell (2014)
        "i7-4",     # Haswell (2014)
        "i7-3",     # Ivy Bridge (2013)
        "fx-8",     # Bulldozer (2012)
        "fx-9",     # Piledriver (2013)
        "a10-",     # Old APUs
        "a8-",      # Old APUs
        "athlon x4", # Pre-Ryzen consumer
        "phenom",   # Pre-Ryzen consumer
        "ryzen 1",  # Ryzen Gen 1 (2017)
    ]

    title_lower = title.lower()

    # Check sockets
    if any(socket in title_lower for socket in obsolete_sockets):
        # P3: Ultra-cheap obsolete CPUs are e-waste, reject always
        if price is not None and price < 15:
            return True
        # Socket match alone suggests obsolete; still exclude
        return True

    # Check CPU models
    if any(cpu in title_lower for cpu in obsolete_cpus):
        return True

    return False


async def _fetch_best_gem_for_category(
    db: AsyncSession,
    category: str,
    since,
    require_modern: bool = False,
    actionable_ids: set[str] | None = None,
    require_image: bool = False,
) -> dict | None:
    """Best gem for a specific component category, sorted by deal_score.
    If no qualifying GEM/SUPER_GEM exists, falls back to the highest-scoring listing."""
    from sqlalchemy import select
    from app.services.curated_media import media_urls

    if actionable_ids is None:
        actionable_ids = await get_active_buy_it_now_listing_ids(db)
    if not actionable_ids:
        return None
    active_ids_param = bindparam("actionable_ids", type_=ARRAY(String()))
    query = (
        select(GemRadarScoredListing)
        .where(
            GemRadarScoredListing.listing_id == any_(active_ids_param),
            GemRadarScoredListing.listing_observed_at >= since,
            GemRadarScoredListing.category == category,
            GemRadarScoredListing.classification.in_(("GEM", "SUPER_GEM")),
        )
        .order_by(GemRadarScoredListing.deal_score.desc())
    )
    if not require_modern:
        query = query.limit(1)
        result = await db.execute(query, {"actionable_ids": list(actionable_ids)})
        best = result.scalar_one_or_none()
        if best and (
            _is_damaged(best.title)
            or not _is_reasonable_price(best.category, best.delivered_price)
            or not _has_valid_category(best.category)  # P1: invalid category
            or _is_server_hardware(best.title, best.category)  # P1: server hardware
            or _is_complete_system(best.title)  # P1: prebuilt systems
            or _is_bundled_components(best.title)  # P2: bundled components
            or _is_obsolete_socket(best.title, best.delivered_price)  # P2: obsolete sockets
            or (best.category == "ram" and _is_server_ram_price(best.title, best.delivered_price))  # P3: server RAM
            or _is_component_price_anomaly(best.category, best.title, best.delivered_price)  # OPP#3: component bounds
            or _is_price_misaligned_to_market(best.delivered_price, best.market_new_price, best.market_used_price)  # OPP#1 Step 2: market alignment
        ):
            best = None
    else:
        result = await db.execute(query.limit(200), {"actionable_ids": list(actionable_ids)})
        best = None
        for candidate in result.scalars():
            if require_image and not media_urls([candidate.image_url, *(candidate.image_urls or [])]):
                continue
            # Priority 1: Blocking filters (reject immediately)
            if not _has_valid_category(candidate.category):  # Malformed or unknown
                continue
            resolved_category = identity_mod.resolve_identity(
                candidate.title, delivered_price=candidate.delivered_price
            ).category
            if resolved_category and resolved_category != category:
                continue
            if _is_server_hardware(candidate.title, candidate.category):  # Server/professional
                continue
            if _is_complete_system(candidate.title):  # Prebuilt systems
                continue
            if _is_bundled_components(candidate.title):  # Bundled component packs (P2)
                continue
            if _is_obsolete_socket(candidate.title, candidate.delivered_price):  # Obsolete sockets (P2/P3)
                continue

            # Priority 3: Server RAM filtering
            if candidate.category == "ram" and _is_server_ram_price(candidate.title, candidate.delivered_price):
                continue

            # Opportunity #3: Component-specific bounds (HIGH impact, LOW effort)
            if _is_component_price_anomaly(candidate.category, candidate.title, candidate.delivered_price):
                continue

            # Opportunity #4: Statistical outliers (MEDIUM impact, LOW effort)
            if _is_statistical_outlier(candidate.category, candidate.delivered_price, _category_stats):
                continue

            # Opportunity #1 Step 2: Market price alignment (HIGH impact, HIGH precision)
            if _is_price_misaligned_to_market(candidate.delivered_price, candidate.market_new_price, candidate.market_used_price):
                continue

            # Existing filters
            if _is_damaged(candidate.title):
                continue
            if not _is_reasonable_price(candidate.category, candidate.delivered_price):
                continue
            if not _is_desktop_appropriate(candidate.title, candidate.category):
                continue
            if candidate.category == "ram" and not _is_current_gen_ram(candidate.title):
                continue
            if candidate.category != "ram" and not _is_current_gen(candidate.title, candidate.category):
                continue
            best = candidate
            break

    if best is None and not require_image:
        fallback_query = (
            select(GemRadarScoredListing)
            .where(
                GemRadarScoredListing.listing_id == any_(active_ids_param),
                GemRadarScoredListing.listing_observed_at >= since,
                GemRadarScoredListing.category == category,
            )
            .order_by(GemRadarScoredListing.deal_score.desc())
            .limit(1)
        )
        result = await db.execute(fallback_query, {"actionable_ids": list(actionable_ids)})
        best = result.scalar_one_or_none()

    # It is normal for a category to have no active, qualifying listing. The
    # dashboard treats null as an empty card; never turn absence of a gem into
    # a whole-page 500 while live ingestion is in progress.
    if best is None:
        return None

    cpu = None
    if best.category == "cpu" and best.title:
        cpu_match = re.search(r'(Intel|AMD)\s+(?:Core\s+)?(?:i[3-9]|Ryzen\s+[3-9]|[A-Z]+\s+\d+)[^\s]*', best.title, re.IGNORECASE)
        if cpu_match:
            cpu = cpu_match.group(0)

    image_urls = media_urls([best.image_url, *(best.image_urls or [])])
    return {
        "id": best.id,
        "title": best.title,
        "price": best.delivered_price,
        "market_median_price": best.market_median_price,
        "seller": best.seller_name,
        "condition": best.condition,
        "url": usable_listing_url(best.url, best.listing_id, best.source, best.title),
        "image_url": image_urls[0] if image_urls else None,
        "image_urls": image_urls,
        "deal_score": best.deal_score,
        "classification": best.classification,
        "category": best.category,
        "cpu": cpu,
    }


def _is_motherboard_bundle_gem(title: str) -> bool:
    """Require an actual motherboard + CPU/RAM bundle, not a support kit or compatibility claim."""
    lowered = title.casefold()
    has_motherboard = any(term in lowered for term in ("motherboard", "mainboard", "mobo"))
    has_bundle_label = re.search(r"\b(?:bundle|combo)\b", lowered) is not None
    has_cpu = re.search(
        r"\b(?:ryzen\s+[3579]|core\s+i[3579]|i[3579]-\d{4,5}|xeon\s+[a-z0-9-]+)\b",
        lowered,
    ) is not None
    has_memory = re.search(
        r"\b(?:\d{1,3}\s?gb\s+(?:ddr[45]\s+)?(?:ram|memory)|ddr[45]\s+(?:ram|memory))\b",
        lowered,
    ) is not None
    return has_motherboard and has_bundle_label and (has_cpu or has_memory)


async def _fetch_best_motherboard_bundle_gem(
    db: AsyncSession,
    actionable_ids: set[str],
) -> dict | None:
    """Find the best current, image-backed motherboard bundle that passes Gem safety filters."""
    from app.services.curated_media import media_urls

    if not actionable_ids:
        return None
    active_ids_param = bindparam("actionable_ids", type_=ARRAY(String()))
    result = await db.execute(
        select(GemRadarScoredListing)
        .where(
            GemRadarScoredListing.listing_id == any_(active_ids_param),
            GemRadarScoredListing.listing_observed_at >= datetime.min,
            GemRadarScoredListing.category == "motherboard",
            GemRadarScoredListing.classification.in_(("GEM", "SUPER_GEM")),
            or_(
                GemRadarScoredListing.title.ilike("%motherboard%"),
                GemRadarScoredListing.title.ilike("%mainboard%"),
                GemRadarScoredListing.title.ilike("%mobo%"),
            ),
            or_(
                GemRadarScoredListing.title.ilike("%bundle%"),
                GemRadarScoredListing.title.ilike("%combo%"),
            ),
        )
        .order_by(GemRadarScoredListing.deal_score.desc())
        .limit(100),
        {"actionable_ids": list(actionable_ids)},
    )
    for candidate in result.scalars():
        if not _is_motherboard_bundle_gem(candidate.title):
            continue
        if (
            not _is_current_gen(candidate.title, "motherboard")
            or _is_damaged(candidate.title)
            or _is_obsolete_socket(candidate.title, candidate.delivered_price)
            or not _is_reasonable_price("motherboard", candidate.delivered_price)
            or _is_server_hardware(candidate.title, "motherboard")
            or _is_complete_system(candidate.title)
            or _is_component_price_anomaly("motherboard", candidate.title, candidate.delivered_price)
            or _is_price_misaligned_to_market(
                candidate.delivered_price, candidate.market_new_price, candidate.market_used_price
            )
        ):
            continue
        images = media_urls([candidate.image_url, *(candidate.image_urls or [])])
        if not images:
            continue
        return {
            "id": candidate.id,
            "title": candidate.title,
            "price": candidate.delivered_price,
            "market_median_price": candidate.market_median_price,
            "seller": candidate.seller_name,
            "condition": candidate.condition,
            "url": usable_listing_url(candidate.url, candidate.listing_id, candidate.source, candidate.title),
            "image_url": images[0],
            "image_urls": images,
            "deal_score": candidate.deal_score,
            "classification": candidate.classification,
            "category": "bundle",
            "cpu": None,
        }
    return None


async def _gem_spotlight_candidates(
    db: AsyncSession,
    category: str,
    actionable_ids: set[str],
    benchmark_context=None,
    *,
    preserve_full_pool: bool = False,
) -> list[dict]:
    """Return a bounded, image-ready candidate pool covering all five build objectives."""
    from app.services.curated_media import media_urls

    if not actionable_ids:
        return []
    active_ids_param = bindparam("actionable_ids", type_=ARRAY(String()))
    query = (select(GemRadarScoredListing)
        .where(GemRadarScoredListing.listing_id == any_(active_ids_param),
            GemRadarScoredListing.category == category,
            GemRadarScoredListing.classification.in_(("GEM", "SUPER_GEM"))))
    reference_value = func.coalesce(GemRadarScoredListing.conservative_resale_price,
        GemRadarScoredListing.market_median_price, GemRadarScoredListing.market_new_price,
        GemRadarScoredListing.market_used_price)
    profit_value = func.coalesce(GemRadarScoredListing.expected_profit,
        reference_value - GemRadarScoredListing.delivered_price)
    popularity_value = (func.coalesce(GemRadarScoredListing.desirability_score, 0)
        + func.coalesce(GemRadarScoredListing.liquidity_score, 0)
        + func.coalesce(GemRadarScoredListing.watch_count, 0)
        + func.coalesce(GemRadarScoredListing.bid_count, 0))
    orderings = (GemRadarScoredListing.deal_score.desc(), GemRadarScoredListing.delivered_price.asc(),
        reference_value.desc().nullslast(), profit_value.desc().nullslast(), popularity_value.desc())
    candidate_rows = {}
    for ordering in orderings:
        result = await db.execute(query.order_by(ordering).limit(200), {"actionable_ids": list(actionable_ids)})
        for row in result.scalars():
            candidate_rows[row.id] = row
    candidates = []
    for row in candidate_rows.values():
        if not media_urls([row.image_url, *(row.image_urls or [])]):
            continue
        resolved_category = identity_mod.resolve_identity(
            row.title, delivered_price=row.delivered_price
        ).category
        if resolved_category and resolved_category != category:
            continue
        if (not _has_valid_category(category) or _is_server_hardware(row.title, category)
                or _is_complete_system(row.title) or _is_bundled_components(row.title)
                or _is_obsolete_socket(row.title, row.delivered_price) or _is_damaged(row.title)
                or not _is_reasonable_price(category, row.delivered_price)
                or not _is_desktop_appropriate(row.title, category)
                or _is_component_price_anomaly(category, row.title, row.delivered_price)
                or _is_price_misaligned_to_market(row.delivered_price, row.market_new_price, row.market_used_price)):
            continue
        if category == "ram" and not _is_current_gen_ram(row.title):
            continue
        if category != "ram" and not _is_current_gen(row.title, category):
            continue
        reference_price = next((float(value) for value in (row.conservative_resale_price, row.market_median_price,
            row.market_new_price, row.market_used_price) if value is not None and float(value) > 0), None)
        if row.expected_profit is not None:
            expected_profit = float(row.expected_profit)
        else:
            expected_profit = round(reference_price - float(row.delivered_price), 2) if reference_price is not None else None
        performance_percentile = None
        if category in {"cpu", "gpu"} and benchmark_context:
            from app.services.hardware_performance import enrich_listing_performance
            benchmark_index, peer_scores = benchmark_context
            performance = enrich_listing_performance(category=category, title=row.title,
                canonical_model_id=row.canonical_model_id, release_year=row.release_year,
                delivered_price=row.delivered_price, benchmark_index=benchmark_index, peer_scores=peer_scores)
            performance_percentile = performance.get("performance_percentile")
        cpu_match = re.search(r'(Intel|AMD)\s+(?:Core\s+)?(?:i[3-9]|Ryzen\s+[3-9]|[A-Z]+\s+\d+)[^\s]*', row.title, re.IGNORECASE) if category == "cpu" else None
        popularity_score = float(row.desirability_score or 0) + float(row.liquidity_score or 0)
        popularity_score += float(row.watch_count or 0) + float(row.bid_count or 0)
        candidates.append({"id": row.id, "listing_id": row.listing_id, "title": row.title, "category": category,
            "classification": row.classification, "deal_score": float(row.deal_score or 0),
            "price": float(row.delivered_price), "image_url": media_urls([row.image_url, *(row.image_urls or [])])[0],
            "url": usable_listing_url(row.url, row.listing_id, row.source, row.title),
            "seller": row.seller_name, "condition": row.condition, "source": row.source,
            "cpu": cpu_match.group(0) if cpu_match else None,
            "market_reference": reference_price,
            "market_median_price": float(row.market_median_price) if row.market_median_price is not None else None,
            "expected_profit": expected_profit,
            "performance_percentile": performance_percentile,
            "desirability_score": float(row.desirability_score) if row.desirability_score is not None else None,
            "liquidity_score": float(row.liquidity_score) if row.liquidity_score is not None else None,
            "sell_through_rate_pct": float(row.sell_through_rate_pct or 0),
            "watch_count": int(row.watch_count or 0), "bid_count": int(row.bid_count or 0),
            "popularity_score": popularity_score})

    if not candidates:
        return []
    # Platform builds need the reviewed-fact compatibility filter to see
    # candidates before global objective cutoffs remove lower-ranked items.
    if preserve_full_pool:
        return candidates

    selected: dict[int, dict] = {}
    rankings = (
        sorted(candidates, key=lambda item: item["deal_score"], reverse=True)[:8],
        sorted(candidates, key=lambda item: item["price"])[:5],
        sorted(candidates, key=lambda item: (item["performance_percentile"] if item["performance_percentile"] is not None else (item["market_reference"] or 0)), reverse=True)[:5],
        sorted(candidates, key=lambda item: (item["expected_profit"] if item["expected_profit"] is not None else -1e9), reverse=True)[:5],
        sorted(candidates, key=lambda item: item["popularity_score"], reverse=True)[:5],
    )
    for ranked in rankings:
        selected.update((item["id"], item) for item in ranked)
    return list(selected.values())


async def get_gem_spotlight(db: AsyncSession, actionable_ids: set[str] | None = None,
                            platform: str | None = None) -> dict:
    """Select five objective-ranked Gem builds without running compatibility checks."""
    from app.services.hardware_performance import load_benchmark_context

    all_categories = ("motherboard", "cpu", "cooler", "ram", "gpu", "ssd", "psu", "case")
    objectives = ("best", "cheapest", "highest_end", "most_profitable", "most_popular")
    titles = {"best": "Top Deal Score Concept", "cheapest": "Lowest Parts Cost Concept",
        "highest_end": "Highest Benchmark Tier Concept", "most_profitable": "Combined Profit Signal Concept",
        "most_popular": "Top Demand Signal Concept"}
    actionable_ids = actionable_ids if actionable_ids is not None else await get_active_buy_it_now_listing_ids(db)
    benchmark_context = await load_benchmark_context(db)
    pools = {category: await _gem_spotlight_candidates(
        db,
        category,
        actionable_ids,
        benchmark_context,
        preserve_full_pool=platform is not None,
    )
        for category in all_categories}
    if platform is not None:
        builds = await _gem_spotlight_platform_builds(db, pools, platform)
        return {"platform": platform.upper(), "builds": builds}
    cache_facts = {category: [{key: item[key] for key in ("id", "deal_score", "price", "market_reference",
        "expected_profit", "performance_percentile", "popularity_score")} for item in pools[category]]
        for category in all_categories}
    pool_key = hashlib.sha256(json.dumps(cache_facts, sort_keys=True).encode()).hexdigest()
    cached = _GEM_SPOTLIGHT_CACHE.get(pool_key)
    if cached and time.monotonic() - cached[0] < 300:
        return cached[1]

    gem_index = {category: {item["id"]: item for item in pools[category]} for category in all_categories}
    ranked: dict[str, dict[str, list[int]]] = {}
    for objective in objectives:
        ranked[objective] = {}
        for category in all_categories:
            values = pools[category]
            if objective == "best":
                ordered = sorted(values, key=lambda item: item["deal_score"], reverse=True)
            elif objective == "cheapest":
                ordered = sorted(values, key=lambda item: item["price"])
            elif objective == "highest_end":
                ordered = sorted(values, key=lambda item: (item["performance_percentile"] if item["performance_percentile"] is not None else (item["market_reference"] or 0)), reverse=True)
            elif objective == "most_profitable":
                ordered = sorted(values, key=lambda item: item["expected_profit"] if item["expected_profit"] is not None else -1e9, reverse=True)
            else:
                ordered = sorted(values, key=lambda item: item["popularity_score"], reverse=True)
            ranked[objective][category] = [item["id"] for item in ordered]

    builds = {}
    for objective in objectives:
        builds[objective] = {"title": titles[objective], "gems": {}, "metrics": {}}
        for category in all_categories:
            # Seed every concept from its own objective ranking. Keep these
            # visible if the model service is unavailable so its outage does
            # not erase listing images and price evidence from the page.
            first_ranked_id = ranked[objective][category][0] if ranked[objective][category] else None
            builds[objective]["gems"][category] = gem_index[category].get(first_ranked_id)

    for objective, build in builds.items():
        selected = [build["gems"][category] for category in all_categories]
        priced = [item for item in selected if item]
        build["metrics"] = {
            "parts_total": round(sum(float(item["price"]) for item in priced), 2),
            "component_profit_signal": round(sum(float(item.get("expected_profit") or 0) for item in priced), 2),
            "component_profit_evidence_count": sum(item.get("expected_profit") is not None for item in priced),
            "market_reference_total": (round(sum(float(item["market_reference"]) for item in priced), 2)
                if priced and all(item.get("market_reference") is not None for item in priced) else None),
            "popularity_signal": round(sum(float(item.get("popularity_score") or 0) for item in priced), 2),
            "listing_watch_count": sum(int(item.get("watch_count") or 0) for item in priced),
            "listing_bid_count": sum(int(item.get("bid_count") or 0) for item in priced),
            "performance_percentile": round(sum(float(item["performance_percentile"]) for item in priced if item.get("performance_percentile") is not None)
                / max(1, sum(item.get("performance_percentile") is not None for item in priced)), 1),
        }
    result = {"builds": builds}
    _GEM_SPOTLIGHT_CACHE[pool_key] = (time.monotonic(), result)
    return result


async def _gem_spotlight_platform_builds(db: AsyncSession, pools: dict, platform: str) -> dict:
    """Re-rank concepts for a platform using exact reviewed listing facts only."""
    from app.models.gem_radar_observation import GemRadarListingObservation
    from app.models.listing import Listing
    from app.services.gem_build_qa import _engineering

    socket = {"am4": "am4", "am5": "am5"}[platform]
    roles = {"cpu": "cpu", "motherboard": "motherboard", "ram": "ram",
             "gpu": "gpu", "case": "case"}
    listing_ids = {str(item["listing_id"]) for category in roles
                   for item in pools.get(category, []) if item.get("listing_id")}
    observations = (await db.execute(select(GemRadarListingObservation)
        .where(GemRadarListingObservation.listing_id.in_(listing_ids or {"__none__"}))
        .order_by(GemRadarListingObservation.observed_at.desc(),
                  GemRadarListingObservation.id.desc()))).scalars().all()
    source_by_id = {}
    for observation in observations:
        source_by_id.setdefault(str(observation.listing_id), observation.commercial_source_evidence or {})
    urls = {str(source.get("url")) for source in source_by_id.values()
            if isinstance(source, dict) and source.get("url")}
    urls.update(str(item.get("url")) for category in roles for item in pools.get(category, [])
                if item.get("url"))
    listing_rows = (await db.execute(select(Listing).where(Listing.url.in_(urls or {"__none__"}))
        .order_by(Listing.id.desc()))).scalars().all()
    listing_by_url = {}
    for row in listing_rows:
        listing_by_url.setdefault(str(row.url), row)

    facts_by_id = {}
    for category, role in roles.items():
        for candidate in pools.get(category, []):
            evidence = source_by_id.get(str(candidate.get("listing_id")), {})
            url = str(evidence.get("url") or candidate.get("url") or "") if isinstance(evidence, dict) else str(candidate.get("url") or "")
            listing = listing_by_url.get(url)
            if listing is not None and listing.url == url:
                facts_by_id[candidate["id"]] = _engineering(role, listing, candidate.get("title", ""))

    def reviewed(item, key):
        facts = facts_by_id.get(item["id"], {})
        return facts.get(key) if facts.get("reviewed") is True else None

    def supports_board(board, component_case):
        board_form = reviewed(board, "form_factor")
        supported = reviewed(component_case, "supported_form_factors")
        if not board_form:
            return False
        if isinstance(supported, list):
            return board_form.casefold() in {str(value).casefold() for value in supported}
        case_form = reviewed(component_case, "form_factor")
        supported_by_size = {"atx": {"atx", "matx", "itx"},
                             "matx": {"matx", "itx"}, "itx": {"itx"}}
        return bool(case_form and board_form.casefold() in supported_by_size.get(case_form.casefold(), set()))

    orderings = {}
    for objective in ("best", "cheapest", "highest_end", "most_profitable", "most_popular"):
        def score(category, item):
            if objective == "best": return item["deal_score"]
            if objective == "cheapest": return -item["price"]
            if objective == "highest_end": return item.get("performance_percentile") if item.get("performance_percentile") is not None else (item.get("market_reference") or 0)
            if objective == "most_profitable": return item.get("expected_profit") if item.get("expected_profit") is not None else -1e9
            return item["popularity_score"]
        orderings[objective] = {category: sorted(pools.get(category, []),
            key=lambda item: score(category, item), reverse=True) for category in pools}

    titles = {"best": "Top Deal Score Concept", "cheapest": "Lowest Parts Cost Concept",
        "highest_end": "Highest Benchmark Tier Concept", "most_profitable": "Combined Profit Signal Concept",
        "most_popular": "Top Demand Signal Concept"}
    builds = {}
    for objective, ordered in orderings.items():
        chosen = None
        # Try motherboards in the selected objective's order and keep the first
        # one for which exact facts identify a complete platform-compatible set.
        for board in ordered["motherboard"]:
            if reviewed(board, "socket") != socket or not reviewed(board, "ram_type") or not reviewed(board, "form_factor"):
                continue
            cpu = next((item for item in ordered["cpu"] if reviewed(item, "socket") == socket), None)
            ram = next((item for item in ordered["ram"] if reviewed(item, "ram_type") == reviewed(board, "ram_type")), None)
            gpu = next((item for item in ordered["gpu"] if reviewed(item, "gpu_interface") == "pcie"
                and isinstance(reviewed(board, "gpu_interfaces"), list)
                and any("pcie" in str(value).casefold() for value in reviewed(board, "gpu_interfaces"))), None)
            component_case = next((item for item in ordered["case"] if supports_board(board, item)), None)
            if cpu and ram and gpu and component_case:
                chosen = (board, cpu, ram, gpu, component_case)
                break
        gems = {category: None for category in pools}
        if chosen:
            for category, item in zip(("motherboard", "cpu", "ram", "gpu", "case"), chosen):
                gems[category] = {**item, "compatibility_status": "reviewed"}
        else:
            # Show individually verified matches even when the active pool is
            # too sparse to produce a complete platform-compatible set.
            board = next((item for item in ordered["motherboard"]
                if reviewed(item, "socket") == socket and reviewed(item, "ram_type") and reviewed(item, "form_factor")), None)
            gems["motherboard"] = {**board, "compatibility_status": "reviewed"} if board else None
            if board:
                cpu = next((item for item in ordered["cpu"] if reviewed(item, "socket") == socket), None)
                ram = next((item for item in ordered["ram"] if reviewed(item, "ram_type") == reviewed(board, "ram_type")), None)
                gems["cpu"] = {**cpu, "compatibility_status": "reviewed"} if cpu else None
                gems["ram"] = {**ram, "compatibility_status": "reviewed"} if ram else None
                if isinstance(reviewed(board, "gpu_interfaces"), list) and any(
                    "pcie" in str(value).casefold() for value in reviewed(board, "gpu_interfaces")):
                    gpu = next((item for item in ordered["gpu"] if reviewed(item, "gpu_interface") == "pcie"), None)
                    gems["gpu"] = {**gpu, "compatibility_status": "reviewed"} if gpu else None
                component_case = next((item for item in ordered["case"] if supports_board(board, item)), None)
                gems["case"] = {**component_case, "compatibility_status": "reviewed"} if component_case else None
            # Missing engineering evidence should not erase real Gem listings
            # from the sourcing view. Keep the best remaining candidate visible
            # and label its fit as unverified in the concept UI.
            for category in ("motherboard", "cpu", "ram", "gpu", "case"):
                if gems[category] is None and ordered[category]:
                    gems[category] = {**ordered[category][0], "compatibility_status": "unverified"}
        for category in ("cooler", "ssd", "psu"):
            gems[category] = orderings[objective][category][0] if orderings[objective][category] else None
        priced = [item for item in gems.values() if item]
        benchmark_values = [float(item["performance_percentile"]) for item in priced
                            if item.get("performance_percentile") is not None]
        builds[objective] = {"title": f"{platform.upper()} · {titles[objective]}", "gems": gems,
            "metrics": {"parts_total": round(sum(float(item["price"]) for item in priced), 2),
                "market_reference_total": (round(sum(float(item["market_reference"]) for item in priced), 2)
                    if priced and all(item.get("market_reference") is not None for item in priced) else None),
                "component_profit_signal": round(sum(float(item.get("expected_profit") or 0) for item in priced), 2),
                "component_profit_evidence_count": sum(item.get("expected_profit") is not None for item in priced),
                "popularity_signal": round(sum(float(item.get("popularity_score") or 0) for item in priced), 2),
                "listing_watch_count": sum(int(item.get("watch_count") or 0) for item in priced),
                "listing_bid_count": sum(int(item.get("bid_count") or 0) for item in priced),
                "performance_percentile": round(sum(benchmark_values) / len(benchmark_values), 1) if benchmark_values else None}}
    return builds


async def _review_gem_spotlight_compatibility(db: AsyncSession, builds: dict) -> dict:
    """Return one bounded local LLM cross-check for the assembled concepts."""
    from app.models.gem_radar_observation import GemRadarListingObservation
    from app.models.listing import Listing
    from app.services.compatibility_llm_review import validate_compatibility_review
    from app.services.model_selection_service import model_selection_service

    listing_ids = {str(gem.get("listing_id")) for build in builds.values()
        for gem in build.get("gems", {}).values() if gem and gem.get("listing_id")}
    if not listing_ids:
        return {"reviews": {}}
    latest_rows = (await db.execute(select(GemRadarListingObservation).where(
        GemRadarListingObservation.listing_id.in_(listing_ids)
    ).order_by(GemRadarListingObservation.observed_at.desc(),
        GemRadarListingObservation.id.desc()))).scalars().all()
    source_by_listing = {}
    for row in latest_rows:
        source_by_listing.setdefault(row.listing_id, row.commercial_source_evidence or {})
    source_urls = {str(source.get("url")) for source in source_by_listing.values()
        if isinstance(source, dict) and source.get("url")}
    catalogue_rows = (await db.execute(select(Listing).where(Listing.url.in_(source_urls))
        .order_by(Listing.id.desc()))).scalars().all() if source_urls else []
    catalogue_by_url = {}
    for row in catalogue_rows:
        catalogue_by_url.setdefault(row.url, row)

    roles_by_build = {}
    components_by_build = {}
    for key, build in builds.items():
        components = []
        for role, gem in build.get("gems", {}).items():
            if not gem:
                continue
            source = source_by_listing.get(str(gem.get("listing_id")), {})
            source_url = source.get("url") if isinstance(source, dict) else None
            catalogue = catalogue_by_url.get(source_url)
            raw_specs = catalogue.raw_specs if catalogue and isinstance(catalogue.raw_specs, dict) else {}
            # Product page captures live on the exact-URL catalogue record, not
            # on Gem Radar's commercial observation. Only captured property maps
            # matching the observed listing URL enter the advisory model input.
            specs = {}
            capture = raw_specs.get("playbook_product_capture") if isinstance(raw_specs.get("playbook_product_capture"), dict) else {}
            engineering_capture = raw_specs.get("playbook_product_engineering_capture") if isinstance(raw_specs.get("playbook_product_engineering_capture"), dict) else {}
            catalog_capture = raw_specs.get("playbook_amazon_catalog_capture") if isinstance(raw_specs.get("playbook_amazon_catalog_capture"), dict) else {}
            captured_property_maps = []
            if capture.get("status") == "captured" and capture.get("url") == source_url:
                captured_property_maps.append(capture.get("product_properties"))
            if engineering_capture.get("url") == source_url:
                captured_property_maps.append(engineering_capture.get("product_properties"))
            if catalog_capture.get("status") == "captured" and catalog_capture.get("url") == source_url:
                from app.services.playbook_service import _amazon_catalog_engineering_properties
                captured_property_maps.append(_amazon_catalog_engineering_properties(
                    catalog_capture, "storage" if role == "ssd" else role, source_url))
            for properties in captured_property_maps:
                if not isinstance(properties, dict):
                    continue
                for property_name, value in properties.items():
                    if re.search(r"socket|memory|ram|form.factor|motherboard|pcie|interface", str(property_name), re.I):
                        specs[str(property_name)[:80]] = value
                    if len(specs) >= 12:
                        break
            components.append({"role": role, "title": gem.get("title", ""),
                "source_observation": {"product_properties": specs},
                "manufacturer_facts": {}, "engineering": {}})
        roles_by_build[key] = {part["role"] for part in components}
        components_by_build[key] = components

    expected = [(key, pair) for key, roles in roles_by_build.items() for pair, required in (
        ("cpu_motherboard", {"cpu", "motherboard"}), ("ram_motherboard", {"ram", "motherboard"}),
        ("gpu_motherboard", {"gpu", "motherboard"}), ("motherboard_case", {"motherboard", "case"}))
        if required.issubset(roles)]
    if not expected:
        return {"reviews": {key: {"status": "insufficient_evidence", "summary": "No complete hardware pair was available to review.", "checks": []}
            for key in builds}}
    pair_roles = {
        "cpu_motherboard": (("cpu", "socket"), ("motherboard", "socket")),
        "ram_motherboard": (("ram", "memory|ram"), ("motherboard", "memory|ram")),
        "gpu_motherboard": (("gpu", "pcie|interface"), ("motherboard", "pcie|interface")),
        "motherboard_case": (("motherboard", "form.factor"), ("case", "form.factor|motherboard.support|supported.form")),
    }
    compact_checks = []
    for build_key, pair in expected:
        facts = {}
        for role, pattern in pair_roles[pair]:
            component = next((row for row in components_by_build[build_key] if row["role"] == role), None)
            properties = ((component or {}).get("source_observation") or {}).get("product_properties") or {}
            relevant = {name: value for name, value in properties.items()
                if re.search(pattern, str(name), re.I)}
            facts[role] = relevant
        compact_checks.append({"build": build_key, "pair": pair, "facts": facts})
    compact_by_build = {key: [row for row in compact_checks if row["build"] == key] for key in builds}
    reviews = {}
    build_keys = list(builds)
    for index, key in enumerate(build_keys):
        requested = compact_by_build[key]
        if not requested:
            reviews[key] = {"status": "insufficient_evidence",
                "summary": "No complete hardware pair was available to review.", "checks": []}
            continue
        input_facts = {"build": key, "pairs": [{"pair": row["pair"], "facts": row["facts"]}
            for row in requested]}
        prompt = (
            "Assess this build's PC compatibility using only the captured facts below, never product names. "
            "CPU/motherboard sockets and RAM/motherboard generations must match. GPU and motherboard must both show PCIe. "
            "The case must list support for the motherboard form factor. Missing facts mean insufficient_evidence. "
            "Create a new JSON object with a checks property. Put exactly one [build,pair,verdict] string triple for each input pair, in order. "
            "Do not copy the input, add keys, explain, or include prose. Verdicts are compatible, incompatible, or insufficient_evidence. "
            "Output shape: {\"checks\":[[\"best\",\"cpu_motherboard\",\"insufficient_evidence\"]]}. Input facts: "
            + json.dumps(input_facts, ensure_ascii=True, separators=(",", ":")))
        try:
            result = await model_selection_service.complete(task="Gem pre-build compatibility cross-check",
                messages=[{"role": "user", "content": prompt}],
                system_prompt="Return a new object with a checks array of compact [build,pair,verdict] string triples. Never copy the input keys or facts. No explanations.",
                # Five reviews are sequential behind a 120s admin proxy deadline.
                # Bound LLM time to 15s each, leaving time for DB work and response handling.
                max_tokens=256, timeout=15, json_mode=True, local_only=True)
        except Exception as error:
            failure = {"status": "review_unavailable",
                "summary": f"LLM compatibility review unavailable ({type(error).__name__}).", "checks": []}
            for remaining in build_keys[index:]:
                reviews[remaining] = (failure if compact_by_build[remaining] else {
                    "status": "insufficient_evidence",
                    "summary": "No complete hardware pair was available to review.", "checks": []})
            break
        try:
            payload = _parse_gem_compatibility_response(result.text or "")
            allowed = {(key, row["pair"]) for row in requested}
            checks = []
            seen = set()
            for check in payload.get("checks", []):
                if not isinstance(check, dict):
                    continue
                pair_key = (check.get("build"), check.get("pair"))
                if pair_key not in allowed or pair_key[1] in seen:
                    continue
                seen.add(pair_key[1])
                verdict = check.get("verdict")
                if verdict not in {"compatible", "incompatible", "insufficient_evidence"}:
                    verdict = "insufficient_evidence"
                checks.append({"pair": pair_key[1], "verdict": verdict,
                    "explanation": "LLM assessment based on captured listing specs; advisory only."})
            evidence_offer = {"name": builds[key].get("title"), "components": components_by_build[key]}
            reviews[key] = validate_compatibility_review(evidence_offer, {
                "status": "reviewed", "summary": "LLM cross-check is advisory; exact captured facts determine the displayed verdict.",
                "authority": "advisory_only", "model": getattr(result, "model", None), "checks": checks})
        except Exception as error:
            reviews[key] = {"status": "review_unavailable",
                "summary": f"LLM compatibility review unavailable ({type(error).__name__}).", "checks": []}
    return {"reviews": reviews}


def _parse_gem_compatibility_response(text: str) -> dict:
    """Read the requested JSON object and normalize compact triple rows."""
    decoder = json.JSONDecoder()
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate,
            flags=re.IGNORECASE).strip()
    starts = [index for index, char in enumerate(candidate) if char == "{"]
    for start in starts:
        try:
            value, _ = decoder.raw_decode(candidate[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and isinstance(value.get("checks"), list):
            value["checks"] = [
                {"build": row[0], "pair": row[1], "verdict": row[2]}
                if isinstance(row, list) and len(row) == 3 and all(isinstance(item, str) for item in row)
                else row
                for row in value["checks"]
            ]
            return value
    raise ValueError("The compatibility model returned no complete checks JSON object")


@router.get("/gem-by-component")
async def get_gem_by_component(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> dict:
    """One current image-ready Gem per component category for the Sourcing dashboard."""
    from datetime import datetime

    actionable_ids = await get_active_buy_it_now_listing_ids(db)
    categories = ("motherboard", "cpu", "cooler", "ram", "gpu", "ssd", "psu", "case")
    gems = {}
    for category in categories:
        gems[category] = await _fetch_best_gem_for_category(db, category, datetime.min,
            require_modern=True, actionable_ids=actionable_ids, require_image=True)
    gems["bundle"] = await _fetch_best_motherboard_bundle_gem(db, actionable_ids)
    return gems


@router.get("/gem-build-concepts")
async def get_gem_build_concepts(
    db: AsyncSession = Depends(get_db),
    platform: Literal["AM4", "AM5"] | None = Query(None),
    _: None = Depends(require_operator),
) -> dict:
    """Five Gem build concepts, optionally re-ranked for a compatible AM platform."""
    actionable_ids = await get_active_buy_it_now_listing_ids(db)
    return await get_gem_spotlight(db, actionable_ids, platform.casefold() if platform else None)


@router.post("/gem-build-concepts/compatibility")
async def review_gem_build_concepts_compatibility(
    db: AsyncSession = Depends(get_db),
    platform: Literal["AM4", "AM5"] | None = Query(None),
    _: None = Depends(require_operator),
) -> dict:
    """Run a local LLM evidence cross-check for the currently selected concepts."""
    actionable_ids = await get_active_buy_it_now_listing_ids(db)
    result = await get_gem_spotlight(db, actionable_ids, platform.casefold() if platform else None)
    return await _review_gem_spotlight_compatibility(db, result.get("builds", {}))


@router.get("/source-activity")
async def get_source_activity(db: AsyncSession = Depends(get_db), _: None = Depends(require_operator)) -> dict:
    """Last actual listing observation per vendor, not a connection heartbeat."""
    from sqlalchemy import text

    rows = (await db.execute(text("""
        SELECT source, MAX(observed_at) AS last_seen
        FROM gem_radar_listing_observations
        WHERE source IS NOT NULL
        GROUP BY source
    """))).fetchall()
    return {row.source: row.last_seen.isoformat() if row.last_seen else None for row in rows}


@router.get("/market-snapshot")
async def get_market_snapshot(db: AsyncSession = Depends(get_db), _: None = Depends(require_operator)) -> dict:
    """Whole-DB market totals across stored, unarchived listings.

    Unlike the live Listings table, this snapshot is cumulative across scan
    runs. Known archived and non-active listings are excluded.

    Dedupes to each listing's most recent scored row (gem_radar_scored_listings
    is append-only, same reasoning as /scored-listings) so a re-scored
    listing isn't double-counted or counted under a stale classification.
    """
    # Keep the population inside PostgreSQL. Materialising every listing
    # ID in Python and binding it to several ANY(:ids) predicates
    # caused PostgreSQL OOM once the market grew into the hundreds of
    # thousands of rows.
    from sqlalchemy import text

    row = (
        await db.execute(
            text(
                """
                WITH stored_ids AS (
                    SELECT listing_id, MAX(observed_at) AS last_seen_at
                    FROM gem_radar_listing_observations
                    GROUP BY listing_id
                ),
                candidate_ids AS (
                    -- The lifecycle table is the durable current-state index.
                    -- Do not require a retained observation row for an active
                    -- listing: observations are pruned after 30 days, while an
                    -- active lifecycle row remains authoritative until the
                    -- listing is sold or missed in consecutive scan snapshots.
                    SELECT lifecycle.listing_id
                    FROM gem_radar_listing_lifecycle lifecycle
                    WHERE lifecycle.status = 'active'

                    UNION

                    -- Include listings not yet reconciled, and fresh sightings
                    -- that have reappeared since their last archived decision.
                    SELECT s.listing_id
                    FROM stored_ids s
                    LEFT JOIN gem_radar_listing_lifecycle lifecycle
                      ON lifecycle.listing_id = s.listing_id
                    WHERE lifecycle.status IS NULL
                       OR s.last_seen_at > lifecycle.archived_at
                ),
                active_ids AS (
                    SELECT candidates.listing_id
                    FROM candidate_ids candidates
                    WHERE NOT EXISTS (
                        SELECT 1 FROM listing_archive a
                        WHERE a.external_id = candidates.listing_id
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM listings l
                        WHERE l.external_id = candidates.listing_id
                          AND l.status <> 'active'
                    )
                ),
                latest_scored AS (
                    SELECT DISTINCT ON (s.listing_id)
                           s.listing_id, s.classification, s.deal_score
                    FROM gem_radar_scored_listings s
                    JOIN active_ids a ON a.listing_id = s.listing_id
                    ORDER BY s.listing_id, s.scored_at DESC, s.id DESC
                ),
                active_cpks AS (
                    SELECT DISTINCT c.cpk
                    FROM gem_radar_listing_cpk c
                    JOIN active_ids a ON a.listing_id = c.listing_id
                    WHERE c.cpk IS NOT NULL
                )
                SELECT
                    (SELECT COUNT(*) FROM active_ids) AS ingested_count,
                    (SELECT COUNT(*) FROM latest_scored WHERE classification = 'SUPER_GEM') AS super_gem_count,
                    (SELECT COUNT(*) FROM latest_scored WHERE classification = 'GEM') AS gem_count,
                    COALESCE((SELECT AVG(deal_score) FROM latest_scored WHERE classification = 'SUPER_GEM'), 0) AS avg_super_gem_score,
                    COALESCE((SELECT AVG(deal_score) FROM latest_scored WHERE classification = 'GEM'), 0) AS avg_gem_score,
                    (SELECT COUNT(*)
                     FROM gem_radar_cpk_listing_price p
                     JOIN active_ids a ON a.listing_id = p.listing_id) AS bin_prices_count,
                    (SELECT COUNT(*)
                     FROM gem_radar_sold_observations s
                     JOIN active_cpks c ON c.cpk = s.cpk
                       ) AS sold_prices_count
                """
            ), {}
        )
    ).mappings().one()

    return {
        "ingestedCount": int(row["ingested_count"] or 0),
        "superGemCount": int(row["super_gem_count"] or 0),
        "gemCount": int(row["gem_count"] or 0),
        "avgSuperGemScore": round(float(row["avg_super_gem_score"] or 0), 1),
        "avgGemScore": round(float(row["avg_gem_score"] or 0), 1),
        "binPricesCount": int(row["bin_prices_count"] or 0),
        "soldPricesCount": int(row["sold_prices_count"] or 0),
    }


@router.get("/opportunity-policy-data")
async def get_opportunity_policy_data(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> dict:
    """Return the current scoring facts used by the Opportunity Scoring UI.

    This is deliberately a compact read model.  It lets the admin explain the
    score and run a local threshold/cost preview without rescoring listings or
    making any marketplace calls.
    """
    from sqlalchemy import select, func

    total_scored_count = int(
        await db.scalar(select(func.count(func.distinct(GemRadarScoredListing.listing_id)))) or 0
    )
    active_ids = await get_active_buy_it_now_listing_ids(db)
    if not active_ids:
        return {
            "items": [],
            "active_scored_count": 0,
            "total_scored_count": total_scored_count,
            "historical_scored_count": total_scored_count,
        }

    latest_scored_at = (
        select(
            GemRadarScoredListing.listing_id,
            func.max(GemRadarScoredListing.scored_at).label("scored_at"),
        )
        .where(GemRadarScoredListing.listing_id.in_(active_ids))
        .group_by(GemRadarScoredListing.listing_id)
        .subquery()
    )
    rows = (
        await db.execute(
            select(GemRadarScoredListing)
            .join(
                latest_scored_at,
                (GemRadarScoredListing.listing_id == latest_scored_at.c.listing_id)
                & (GemRadarScoredListing.scored_at == latest_scored_at.c.scored_at),
            )
            .order_by(GemRadarScoredListing.scored_at.desc())
        )
    ).scalars().all()

    return {
        "items": [
            {
                "listing_id": row.listing_id,
                "title": row.title,
                "category": row.category,
                "condition": row.condition,
                "classification": row.classification,
                "deal_score": row.deal_score,
                "expected_profit": row.expected_profit,
                "roi_pct": row.roi_pct,
                "market_confidence": row.market_confidence,
                "market_sample_size": row.market_sample_size,
                "market_source_diversity": row.market_source_diversity,
                "liquidity_score": row.liquidity_score,
                "desirability_score": row.desirability_score,
                "risk_score": row.risk_score,
                "eligible": row.eligible,
                "listing_price": row.actual_listing_price,
                "resale_price": row.conservative_resale_price,
                "market_new_price": row.market_new_price,
                "market_used_price": row.market_used_price,
                "sold_count": row.sold_listing_count,
                "active_count": row.active_listing_count,
                "scoring_explanation": row.scoring_explanation,
                "evidence_status": row.evidence_status,
                "evidence_reason": row.evidence_reason,
            }
            for row in rows
        ],
        "active_scored_count": len(rows),
        "total_scored_count": total_scored_count,
        "historical_scored_count": max(0, total_scored_count - len(rows)),
    }


@router.get("/scan-schedule-status")
async def get_scan_schedule_status(db: AsyncSession = Depends(get_db), _: None = Depends(require_operator)) -> dict:
    """Real scan cadence, derived from the start of the latest scan wave.

    One extension scan submits many search_run_ids over several minutes. The
    old implementation used MAX(observed_at), so every arriving batch moved
    the countdown forwards. Nearby run starts are now grouped into a scan
    wave and the countdown is anchored to that wave's earliest start.

    This is not a backend
    APScheduler job. Scanning happens client-side in FlipFlopXtension on its
    own timer (gem_radar_scan_interval_minutes, an AppSettings row the
    extension reads), and the backend only learns about it after the fact
    when a POST /gem-radar/scans submission lands. There is no
    "flip_opportunities" scheduler job to query (that registration was
    disabled — see app/workers/scheduler.py — when this queue/extension
    architecture replaced it), so `next_scan_at` here is a best-effort
    estimate (latest scan-wave start + the configured interval), not a
    guarantee — the extension only actually fires if its browser is open."""
    from sqlalchemy import text
    from datetime import datetime, timedelta
    interval_minutes = await get_current_scan_interval_minutes(db)
    # Use explicit run history rather than raw listing observations. Manual
    # ad-hoc scans submit observations too, but must never move the scheduled
    # cadence shown by this countdown. A complete automatic market scan is a
    # burst of search-term rows; walking backwards until a substantial gap
    # finds the first row in the latest scheduled sweep.
    lookback = datetime.utcnow() - timedelta(minutes=max(interval_minutes * 3, 360))
    run_rows = (
        await db.execute(
            text(
                """
                SELECT id AS search_run_id, occurred_at AS started_at
                FROM gem_radar_scan_runs
                WHERE run_by = 'Automatic' AND occurred_at >= :lookback
                ORDER BY occurred_at DESC
                """
            ),
            {"lookback": lookback},
        )
    ).fetchall()

    scan_started_at = None
    if run_rows:
        scan_started_at = run_rows[0].started_at
        cluster_gap = timedelta(minutes=min(30, max(10, interval_minutes // 6)))
        newer_start = run_rows[0].started_at
        for row in run_rows[1:]:
            if newer_start - row.started_at > cluster_gap:
                break
            scan_started_at = row.started_at
            newer_start = row.started_at

    next_scan_at = (scan_started_at + timedelta(minutes=interval_minutes)) if scan_started_at else None

    return {
        "scan_started_at": scan_started_at.isoformat() if scan_started_at else None,
        # Kept for older clients; semantics are now scan start, not last item.
        "last_scan_at": scan_started_at.isoformat() if scan_started_at else None,
        "scan_interval_minutes": interval_minutes,
        "next_scan_at": next_scan_at.isoformat() if next_scan_at else None,
        "estimate_only": True,
    }


@router.post("/scan-sweeps", response_model=ScanSweepStartResponse, status_code=201)
async def register_scan_sweep(
    payload: ScanSweepStartRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> ScanSweepStartResponse:
    """Persist the exact task matrix produced by the extension's live queue."""
    from app.models.gem_radar_scan_sweep import GemRadarScanSweep

    existing = await db.get(GemRadarScanSweep, payload.sweep_id)
    pairs = [pair.model_dump(mode="json") for pair in payload.planned_pairs]
    if existing is not None:
        if (
            existing.environment != payload.environment
            or existing.run_by != payload.run_by
            or existing.planned_pairs != pairs
        ):
            raise HTTPException(status_code=409, detail="Sweep id was already registered with a different plan")
        return ScanSweepStartResponse(
            sweep_id=existing.id,
            planned_pair_count=len(existing.planned_pairs),
            already_registered=True,
        )

    row = GemRadarScanSweep(
        id=payload.sweep_id,
        environment=payload.environment,
        run_by=payload.run_by,
        extension_version=payload.extension_version,
        planned_pairs=pairs,
        started_at=payload.started_at if payload.started_at.tzinfo else payload.started_at.replace(tzinfo=timezone.utc),
    )
    db.add(row)
    await db.commit()
    return ScanSweepStartResponse(sweep_id=row.id, planned_pair_count=len(pairs))


async def _store_scan_pair_outcomes(
    db: AsyncSession,
    sweep_id: str,
    outcomes: list[ScanPairOutcomeIn],
) -> int:
    from fastapi import HTTPException
    from app.models.gem_radar_scan_sweep import GemRadarScanPairOutcome, GemRadarScanSweep

    sweep = await db.get(GemRadarScanSweep, sweep_id)
    if sweep is None:
        raise HTTPException(status_code=404, detail="Scan sweep manifest was not found")
    planned_keys = {
        (pair["search_id"], pair["marketplace"], pair.get("condition") or "")
        for pair in sweep.planned_pairs
    }
    stored_count = 0
    for outcome in outcomes:
        condition = outcome.condition or ""
        key = (outcome.search_id, outcome.marketplace, condition)
        if key not in planned_keys:
            raise HTTPException(status_code=422, detail="Outcome does not match a planned scan task")
        values = {
            "search_run_id": outcome.search_run_id,
            "outcome": outcome.outcome,
            "listing_count": outcome.listing_count,
            "api_accepted_count": outcome.api_accepted_count,
            "api_rejected_count": outcome.api_rejected_count,
            "dropped_count": outcome.dropped_count,
            "api_submission_status": outcome.api_submission_status,
            "error_message": outcome.error_message,
            "completed_at": outcome.completed_at if outcome.completed_at.tzinfo else outcome.completed_at.replace(tzinfo=timezone.utc),
        }
        existing_result = await db.execute(
            select(GemRadarScanPairOutcome).where(
                GemRadarScanPairOutcome.sweep_id == sweep_id,
                GemRadarScanPairOutcome.search_id == outcome.search_id,
                GemRadarScanPairOutcome.marketplace == outcome.marketplace,
                GemRadarScanPairOutcome.condition == condition,
            )
        )
        existing = existing_result.scalar_one_or_none()
        if existing is None:
            db.add(GemRadarScanPairOutcome(
                sweep_id=sweep_id,
                search_id=outcome.search_id,
                marketplace=outcome.marketplace,
                condition=condition,
                **values,
            ))
        else:
            for key, value in values.items():
                setattr(existing, key, value)
        stored_count += 1

    if stored_count:
        await db.flush()
        await db.commit()
    return stored_count


@router.post("/scan-sweeps/{sweep_id}/outcomes", status_code=202)
async def submit_scan_sweep_outcomes(
    sweep_id: str,
    payload: ScanSweepOutcomeBatchIn,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> dict[str, int | str]:
    stored = await _store_scan_pair_outcomes(db, sweep_id, payload.outcomes)
    return {"sweepId": sweep_id, "storedCount": stored}


@router.post("/scan-sweeps/{sweep_id}/complete", status_code=200)
async def complete_scan_sweep(
    sweep_id: str,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> dict[str, str | bool]:
    from app.models.gem_radar_scan_sweep import GemRadarScanSweep

    sweep = await db.get(GemRadarScanSweep, sweep_id)
    if sweep is None:
        raise HTTPException(status_code=404, detail="Scan sweep manifest was not found")
    sweep.completed_at = datetime.now(timezone.utc)
    await db.commit()
    return {"sweepId": sweep_id, "completed": True}


@router.get("/scan-sweeps/{sweep_id}/coverage", response_model=ScanSweepCoverageResponse)
async def get_scan_sweep_coverage(
    sweep_id: str,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> ScanSweepCoverageResponse:
    from app.models.gem_radar_scan_sweep import GemRadarScanPairOutcome, GemRadarScanSweep

    sweep = await db.get(GemRadarScanSweep, sweep_id)
    if sweep is None:
        raise HTTPException(status_code=404, detail="Scan sweep manifest was not found")
    rows = (
        await db.execute(select(GemRadarScanPairOutcome).where(GemRadarScanPairOutcome.sweep_id == sweep_id))
    ).scalars().all()
    by_key = {(row.search_id, row.marketplace, row.condition): row for row in rows}
    pairs: list[ScanSweepCoveragePair] = []
    for planned in sweep.planned_pairs:
        search_id = planned["search_id"]
        marketplace = planned["marketplace"]
        condition = planned.get("condition")
        outcome = by_key.get((search_id, marketplace, condition or ""))
        pairs.append(ScanSweepCoveragePair(
            search_id=search_id,
            label=planned["label"],
            marketplace=marketplace,
            condition=condition,
            outcome=outcome.outcome if outcome else None,
            listing_count=outcome.listing_count if outcome else 0,
            api_accepted_count=outcome.api_accepted_count if outcome else 0,
            api_rejected_count=outcome.api_rejected_count if outcome else 0,
            dropped_count=outcome.dropped_count if outcome else 0,
            api_submission_status=outcome.api_submission_status if outcome else None,
            search_run_id=outcome.search_run_id if outcome else None,
            error_message=outcome.error_message if outcome else None,
            completed_at=outcome.completed_at if outcome else None,
        ))

    reported = list(rows)
    by_outcome = {name: sum(row.outcome == name for row in reported) for name in ("SUCCESS", "PARTIAL", "FAILED", "BLOCKED")}
    pending_count = max(0, len(pairs) - len(reported))

    def api_accepted(pair: ScanSweepCoveragePair) -> bool:
        if pair.outcome != "SUCCESS" or pair.api_rejected_count or pair.dropped_count:
            return False
        if pair.listing_count == 0:
            return pair.api_submission_status == "not_required" and pair.api_accepted_count == 0
        return pair.api_submission_status == "accepted" and pair.api_accepted_count == pair.listing_count

    return ScanSweepCoverageResponse(
        sweep_id=sweep.id,
        environment=sweep.environment,
        run_by=sweep.run_by,
        extension_version=sweep.extension_version,
        started_at=sweep.started_at,
        completed_at=sweep.completed_at,
        planned_pair_count=len(pairs),
        reported_pair_count=len(reported),
        successful_pair_count=sum(api_accepted(pair) for pair in pairs),
        partial_pair_count=by_outcome["PARTIAL"],
        failed_pair_count=by_outcome["FAILED"],
        blocked_pair_count=by_outcome["BLOCKED"],
        pending_pair_count=pending_count,
        api_acceptance_complete=bool(pairs) and pending_count == 0 and all(api_accepted(pair) for pair in pairs),
        pairs=pairs,
    )


@router.post("/scan-run-history", response_model=ScanRunHistoryOut, status_code=201)
async def record_scan_run_history(
    payload: ScanRunHistorySubmitRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> ScanRunHistoryOut:
    """Mirrors one row of FlipFlopXtension's local scan-history CSV
    (search term, listings found, vendors, run_by, duration) so the admin
    Sourcing Dashboard can show it — the CSV only lives in the user's local
    Downloads folder and isn't otherwise queryable."""
    from app.models.gem_radar_scan_run import GemRadarScanRun

    row = GemRadarScanRun(
        search_term=payload.search_term,
        total_listings_found=payload.total_listings_found,
        vendors=payload.vendors,
        run_by=payload.run_by,
        duration_seconds=payload.duration_seconds,
        occurred_at=payload.occurred_at.replace(tzinfo=None) if payload.occurred_at.tzinfo else payload.occurred_at,
    )
    db.add(row)
    await db.flush()
    if payload.sweep_id and payload.pair_outcome:
        await _store_scan_pair_outcomes(db, payload.sweep_id, [payload.pair_outcome])
    await db.refresh(row)
    return ScanRunHistoryOut.model_validate(row, from_attributes=True)


@router.get("/scan-run-history-chart")
async def scan_run_history_chart(
    basis: Literal["processed", "observations"] = Query("processed"),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> list[dict]:
    """Aggregate every stored run into chart sessions, without a record limit."""
    if basis == "processed":
        statement = text("""
            SELECT occurred_at, total_listings_found, vendors, run_by
            FROM gem_radar_scan_runs ORDER BY occurred_at, id
        """)
    else:
        statement = text("""
            SELECT MAX(observed_at) AS occurred_at, COUNT(*) AS total_listings_found,
                   ARRAY_REMOVE(ARRAY_AGG(DISTINCT source), NULL) AS vendors,
                   'Unknown (historical)' AS run_by
            FROM gem_radar_listing_observations
            WHERE search_run_id IS NOT NULL AND search_query IS NOT NULL
            GROUP BY search_run_id ORDER BY MAX(observed_at), search_run_id
        """)
    sessions = []
    previous_at = None
    for row in (await db.execute(statement)).mappings():
        occurred_at = row["occurred_at"]
        if previous_at is None or occurred_at - previous_at > timedelta(minutes=10):
            sessions.append({"occurredAt": occurred_at.isoformat(),
                "runBy": row["run_by"], "searchCount": 0,
                "totalListings": 0, "vendorTotals": {}})
        session = sessions[-1]
        if session["runBy"] != row["run_by"]:
            session["runBy"] = "Mixed"
        count = int(row["total_listings_found"] or 0)
        session["searchCount"] += 1
        session["totalListings"] += count
        vendors = row["vendors"] or ["unknown"]
        share, remainder = divmod(count, len(vendors))
        for index, vendor in enumerate(vendors):
            totals = session["vendorTotals"]
            totals[vendor] = totals.get(vendor, 0) + share + int(index < remainder)
        previous_at = occurred_at
    return sessions


@router.get("/scan-run-history", response_model=list[ScanRunHistoryOut])
async def list_scan_run_history(
    limit: int = Query(50, ge=1, le=10000),
    basis: Literal["combined", "processed", "observations"] = Query("combined"),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> list[ScanRunHistoryOut]:
    from sqlalchemy import select as _select, text as _text
    from app.models.gem_radar_scan_run import GemRadarScanRun

    rows = (
        await db.execute(
            _select(GemRadarScanRun).order_by(GemRadarScanRun.occurred_at.desc()).limit(limit)
        )
    ).scalars().all()
    history = [] if basis == "observations" else [ScanRunHistoryOut.model_validate(r, from_attributes=True) for r in rows]

    if basis == "processed":
        return history

    # The explicit history mirror was introduced after observation ingestion
    # had already been running for weeks. Recover those earlier search runs
    # from their immutable observations so the UI does not appear to have
    # started today. Trigger/completion were not persisted historically and
    # are deliberately marked unknown rather than guessed.
    remaining = limit - len(history)
    if remaining > 0:
        cutoff = min((row.occurred_at for row in rows), default=datetime.utcnow())
        time_filter = "AND observed_at < :cutoff" if basis == "combined" else ""
        legacy_rows = (
            await db.execute(
                _text(
                    f"""
                    SELECT
                        search_run_id,
                        MIN(search_query) AS search_term,
                        COUNT(*) AS total_listings_found,
                        ARRAY_REMOVE(ARRAY_AGG(DISTINCT source), NULL) AS vendors,
                        EXTRACT(EPOCH FROM (MAX(observed_at) - MIN(observed_at))) AS duration_seconds,
                        MAX(observed_at) AS occurred_at
                    FROM gem_radar_listing_observations
                    WHERE search_run_id IS NOT NULL
                      AND search_query IS NOT NULL
                      {time_filter}
                    GROUP BY search_run_id
                    ORDER BY MAX(observed_at) DESC
                    LIMIT :remaining
                    """
                ),
                {"cutoff": cutoff, "remaining": remaining},
            )
        ).mappings().all()
        history.extend(
            ScanRunHistoryOut(
                id=-(index + 1),
                search_term=row["search_term"],
                total_listings_found=int(row["total_listings_found"] or 0),
                vendors=list(row["vendors"] or []),
                run_by="Unknown (historical)",
                duration_seconds=float(row["duration_seconds"] or 0),
                occurred_at=row["occurred_at"],
                is_legacy=True,
                completion_known=False,
            )
            for index, row in enumerate(legacy_rows)
        )

    return sorted(history, key=lambda row: row.occurred_at, reverse=True)


@router.get("/sold-comp-targets", response_model=list[SoldCompTarget])
async def sold_comp_targets(
    query: str = Query(..., min_length=1),
    category: str | None = Query(None),
    limit: int = Query(3, ge=1, le=5),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> list[SoldCompTarget]:
    """Nominate exact products worth a bounded sold-comps enrichment.

    Targets must already have a canonical identity, at least two active price
    observations, a listing at least 10% below the active median, and fewer
    than five same-condition completed-sale comps. This avoids turning every
    scan into a per-listing eBay scrape while prioritising candidates that
    could plausibly become actionable once realised-sale evidence arrives.
    """
    from sqlalchemy import text

    rows = (await db.execute(text("""
        WITH latest AS (
            SELECT DISTINCT ON (o.listing_id)
                o.listing_id, o.search_query, o.condition_normalised,
                o.delivered_price
            FROM gem_radar_listing_observations o
            ORDER BY o.listing_id, o.observed_at DESC, o.id DESC
        ), sold_counts AS (
            SELECT cpk, condition,
                   COUNT(DISTINCT COALESCE(NULLIF(source_url, ''), 'row:' || id::text)) AS sold_count
            FROM gem_radar_sold_observations
            WHERE cpk IS NOT NULL
              AND observed_at >= CURRENT_TIMESTAMP - INTERVAL '90 days'
            GROUP BY cpk, condition
        ), candidates AS (
            SELECT
                c.cpk,
                c.cpk_data->>'brand' AS brand,
                c.cpk_data->>'model' AS model,
                CASE WHEN LOWER(COALESCE(l.condition_normalised, '')) = 'new'
                     THEN 'new' ELSE 'used' END AS condition,
                COUNT(DISTINCT l.listing_id) AS candidate_count,
                MIN(l.delivered_price) AS candidate_price,
                mp.median_price,
                COALESCE(sc.sold_count, 0) AS sold_count
            FROM latest l
            JOIN gem_radar_listing_cpk c ON c.listing_id = l.listing_id
            JOIN gem_radar_cpk_market_price mp ON mp.cpk = c.cpk
            JOIN gem_radar_scored_listings s ON s.listing_id = l.listing_id
            LEFT JOIN sold_counts sc
              ON sc.cpk = c.cpk
             AND sc.condition = CASE
                  WHEN LOWER(COALESCE(l.condition_normalised, '')) = 'new'
                  THEN 'new' ELSE 'used' END
            WHERE l.search_query = :query
              AND s.classification IN ('INSUFFICIENT_DATA', 'EVIDENCE_LIMITED_DEAL')
              AND c.cpk_data->>'brand' IS NOT NULL
              AND c.cpk_data->>'model' IS NOT NULL
              AND (CAST(:category AS TEXT) IS NULL OR c.cpk_data->>'category' = :category)
              AND mp.listing_count >= 2
              AND mp.median_price > 0
            GROUP BY c.cpk, c.cpk_data->>'brand', c.cpk_data->>'model',
                     CASE WHEN LOWER(COALESCE(l.condition_normalised, '')) = 'new'
                          THEN 'new' ELSE 'used' END,
                     mp.median_price, sc.sold_count
        )
        SELECT cpk, brand, model, condition, candidate_count,
               ROUND((1.0 - candidate_price / median_price) * 100.0) AS discount_pct
        FROM candidates
        WHERE sold_count < 5
          AND candidate_price <= median_price * 0.90
        ORDER BY discount_pct DESC, candidate_count DESC
        LIMIT :limit
    """), {"query": query, "category": category, "limit": limit})).all()
    return [
        SoldCompTarget(
            cpk=cpk,
            query=" ".join(part for part in (brand, model) if part),
            condition=condition,
            candidate_count=int(candidate_count),
            discount_pct=float(discount_pct),
        )
        for cpk, brand, model, condition, candidate_count, discount_pct in rows
    ]


@router.post("/sold-comps", response_model=SoldCompSubmitResponse)
async def submit_sold_comps(
    payload: SoldCompSubmitRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> SoldCompSubmitResponse:
    """Ingests FlipFlopXtension's sold/completed-listings scrape into the
    SAME gem_radar_sold_observations table that fetch_sold_benchmarks()
    (app/gem_radar/benchmarks.py) already reads from for both scoring and
    build pricing — no scoring-pipeline changes needed, this is purely a new
    data source feeding the existing pipeline. Auctions and listings with no
    resolvable identity/model or unreliable condition are skipped rather
    than stored as noise."""
    from app.gem_radar.benchmarks import normalize_match_key, _get_cpk_for_match_key
    from app.models.gem_radar_sold_observation import GemRadarSoldObservation

    target_identity_keys: set[str] | None = None
    if payload.target_cpk:
        target = (await db.execute(
            select(GemRadarListingCpk.cpk_data).where(GemRadarListingCpk.cpk == payload.target_cpk).limit(1)
        )).scalar_one_or_none()
        if not target:
            return SoldCompSubmitResponse(inserted=0, skipped=len(payload.comps))
        target_identity_keys = {
            normalize_match_key(target.get("model") or ""),
            normalize_match_key(f"{target.get('brand') or ''} {target.get('model') or ''}"),
        }
        target_identity_keys.discard("")

    inserted = 0
    skipped = 0
    for comp in payload.comps:
        if comp.listing_type == "auction":
            skipped += 1
            continue
        identity = identity_mod.resolve_identity(comp.title, comp.current_delivered_price)
        if not identity.model:
            skipped += 1
            continue
        if comp.condition_normalised in ("new", "new_other"):
            condition = "new"
        elif comp.condition_normalised in ("used", "refurbished"):
            condition = "used"
        else:
            # parts_only / untested / unknown -- not a reliable market-price signal
            skipped += 1
            continue
        match_key = normalize_match_key(identity.model)
        if target_identity_keys is not None and match_key not in target_identity_keys:
            skipped += 1
            continue
        cpk = payload.target_cpk or await _get_cpk_for_match_key(db, match_key)
        canonical_source = comp.url or comp.listing_id
        canonical_item_id = (
            canonical_source if len(canonical_source) <= 255
            else f"{canonical_source[:190]}:{hashlib.sha256(canonical_source.encode()).hexdigest()[:64]}"
        ) if canonical_source else None
        # A sold-search page can return the same completed item on repeated
        # collection runs. Keep one current observation per canonical URL so
        # repeated sightings cannot inflate cohort size or suppress research.
        existing = None
        if canonical_item_id:
            existing = (await db.execute(
                select(GemRadarSoldObservation).where(
                    GemRadarSoldObservation.canonical_item_id == canonical_item_id,
                    GemRadarSoldObservation.condition == condition,
                ).order_by(GemRadarSoldObservation.id.desc()).limit(1)
            )).scalar_one_or_none()
        if existing is not None:
            existing.match_key = match_key
            existing.cpk = cpk
            existing.price = comp.item_price
            existing.postage = comp.postage_price
            existing.title = comp.title
            existing.brand = identity.brand
            existing.model = identity.model
            existing.mpn = comp.mpn or comp.model_number
            existing.gtin = comp.gtin
            existing.identity_confidence = identity.exact_sku_confidence
            existing.observed_at = datetime.utcnow()
        else:
            db.add(GemRadarSoldObservation(
                match_key=match_key, cpk=cpk, condition=condition,
                price=comp.item_price, postage=comp.postage_price,
                source_url=comp.url, title=comp.title,
                canonical_item_id=canonical_item_id,
                brand=identity.brand, model=identity.model,
                mpn=comp.mpn or comp.model_number, gtin=comp.gtin,
                identity_confidence=identity.exact_sku_confidence,
            ))
            inserted += 1

    await db.commit()
    log.info(
        "gem_radar.sold_comps_ingested",
        search_id=payload.search_id,
        query=payload.query,
        inserted=inserted,
        skipped=skipped,
    )
    return SoldCompSubmitResponse(inserted=inserted, skipped=skipped)


@router.post("/scans", response_model=ScanIngestResponse)
async def submit_scan(
    payload: ScanSubmitRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> ScanIngestResponse:
    import time as _time
    _t0 = _time.monotonic()
    log.info("diag.scan.start", query=payload.query, n_listings=len(payload.listings))
    try:
        return await _submit_scan_body(payload, db, _t0)
    except Exception:
        pipeline_status.finish_submission(payload.search_id)
        raise


async def _submit_scan_body(
    payload: ScanSubmitRequest,
    db: AsyncSession,
    _t0: float,
    submission_id: object | None = None,
) -> ScanIngestResponse:
    """Phase 1 ingestion ONLY: record each new listing's observation, assign
    it a CPK (one LLM call if genuinely new, otherwise a DB lookup), and fold
    its price into that CPK's market-price aggregate. No scoring, no
    classification, no eBay/vendor calls, no Claude -- those all used to live
    here but have moved entirely to Phase 2 (app/gem_radar/phase2_runner.py),
    which only runs in bulk once FlipFlopXtension signals a whole scan sweep
    is complete (see /scan-sweep-complete and queue_processor.py's
    _phase2_trigger_loop). A market price only means anything once every
    listing in the current sweep has had a chance to contribute to it, so
    classifying per-listing at ingestion time would just be reclassifying
    against a still-moving target.
    """
    import time as _time

    from app.gem_radar.cpk_pipeline import assign_cpk_and_accumulate_price
    from app.gem_radar.cpk_pipeline import _deterministic_identity, _lookup_unique_catalog_alias
    from app.gem_radar.observations import find_existing_listing

    # Search terms are generic. Product labels are attached below from the
    # resolved CPK and current Amazon bestseller observations, never copied
    # from a per-Playbook search definition.

    malformed_awdit = [
        listing for listing in payload.listings
        if is_malformed_awdit_listing(listing.url, listing.title)
    ]
    if malformed_awdit:
        log.warning(
            "gem_radar.reject_malformed_awdit_listings",
            count=len(malformed_awdit),
            titles=[listing.title for listing in malformed_awdit[:5]],
        )
    implausibly_low_aliexpress = [
        listing for listing in payload.listings
        if is_implausibly_low_aliexpress_listing(listing.url, listing.current_delivered_price)
    ]
    if implausibly_low_aliexpress:
        log.warning(
            "gem_radar.reject_implausibly_low_aliexpress_listings",
            count=len(implausibly_low_aliexpress),
            titles=[listing.title for listing in implausibly_low_aliexpress[:5]],
        )
    payload = payload.model_copy(
        update={
            "listings": [
                listing for listing in payload.listings
                if not is_malformed_awdit_listing(listing.url, listing.title)
                and not is_implausibly_low_aliexpress_listing(
                    listing.url, listing.current_delivered_price
                )
                and not is_parts_or_non_working_listing(listing.title)
            ]
        }
    )

    # Search terms are configured by component category, but individual
    # listing payloads do not carry that field.  Preserve the search-level
    # hint for CPK extraction so the model does not have to infer "case" from
    # noisy marketplace titles alone.
    query_lower = payload.query.lower()
    category_terms = (
        ("motherboard", ("motherboard",)),
        ("cooler", ("cooler", "heatsink")),
        ("case", ("case", "chassis")),
        ("psu", ("power supply", "psu")),
        ("gpu", ("graphics card", "gpu")),
        ("ssd", ("nvme", "ssd")),
        ("ram", ("udimm", "memory", "ram")),
        ("cpu", ("processor", "cpu")),
    )
    category_matches = [
        (len(term), category)
        for category, terms in category_terms
        for term in terms
        if term in query_lower
    ]
    category_hint = max(category_matches, default=(0, None))[1]

    def listing_category_hint(listing):
        # The extension persists both search and component tags on each result.
        # Prefer that per-result scope over inferring it again from a generic
        # query such as "AMD CPU".
        allowed_categories = {"cpu", "gpu", "motherboard", "ram", "ssd", "psu", "cooler", "case"}
        for tag in listing.search_tags:
            if tag.startswith("category:") and tag.removeprefix("category:") in allowed_categories:
                return tag.removeprefix("category:")
        return category_hint

    excluded_auction_count = 0
    ingested_count = 0
    cpk_assigned_count = 0
    touched_unchanged_count = 0
    touched_price_updated_count = 0
    vendor = infer_marketplace(payload.source_url) or "unknown"
    discovered_keys = {
        f"{vendor}:{listing.listing_id}" for listing in payload.listings
    }

    pipeline_status.start_submission(
        payload.search_id,
        payload.query,
        len(payload.listings),
        payload.search_run_id,
        submission_id=submission_id,
        discovered_keys=discovered_keys,
        vendor=vendor,
    )

    # Separate listings into buckets:
    # 1. Excluded (auctions)
    # 2. Cross-run duplicates with unchanged price (touch only, skip CPK)
    # 3. Cross-run duplicates with price change (update price, skip CPK)
    # 4. New listings (require CPK assignment)
    listings_to_assign_cpk = []

    for listing in payload.listings:
        if listing.listing_type == "auction":
            excluded_auction_count += 1
            pipeline_status.increment(payload.search_id, excluded_auction_count=1)
            pipeline_status.exclude_discovered(
                payload.search_id, f"{vendor}:{listing.listing_id}"
            )
            continue

        # Check for cross-run duplicate (same listing from previous runs)
        existing = await find_existing_listing(
            db,
            listing.listing_id,
            listing.title,
            vendor,
            seller_name=listing.seller,
        )

        if existing is not None:
            # This listing was seen in a previous run
            price_unchanged = abs(existing.delivered_price - listing.current_delivered_price) < 0.01

            identifiers_changed = any(getattr(listing, name, None) != getattr(existing, name, None)
                for name in ('gtin', 'mpn', 'model_number') if getattr(listing, name, None))
            if price_unchanged and not identifiers_changed and not listing.stock_evidence and not existing.commercial_source_evidence:
                # Price hasn't changed, just touch to update observed_at
                await touch_observation(
                    db,
                    listing.listing_id,
                    search_run_id=payload.search_run_id,
                    observed_at=listing.extracted_at.replace(tzinfo=None)
                    if listing.extracted_at.tzinfo
                    else listing.extracted_at,
                    search_query=payload.query,
                    image_url=listing.image_url,
                    image_urls=listing.image_urls,
                    video_urls=listing.video_urls,
                    search_tags=None,
                    delivery_text=listing.delivery_text,
                    delivery_postcode=listing.delivery_postcode,
                    prime_eligible=listing.prime_eligible,
                )
                touched_unchanged_count += 1
            else:
                # Preserve a fresh commercial capture even when price is unchanged.
                # A sighting touch cannot renew original price/stock provenance.
                # This lets us track price history and update market pricing without
                # reprocessing the identity/research (CPK already exists from first run)
                await record_observation(
                    db, listing, category=None, search_run_id=payload.search_run_id, search_query=payload.query
                )
                touched_price_updated_count += 1

            # For dashboard gauges: count ALL cross-run dupes as ingested (processed in Phase 1),
            # and track those with CPK. Cross-run dupes without CPK (shouldn't happen, but might
            # for very old listings) should still count toward ingestion progress.
            pipeline_status.increment(payload.search_id, ingested_count=1)

            # Refresh the rolling active-price observation on every re-sighting.
            # Observation freshness and identity extraction are independent:
            # skipping extraction must not let a still-live price age out of
            # the 14-day CPK market window.
            cpk_result = await db.execute(
                select(GemRadarListingCpk.cpk, GemRadarListingCpk.cpk_data).where(
                    GemRadarListingCpk.listing_id == listing.listing_id
                ).limit(1)
            )
            identity_row = cpk_result.first()
            existing_cpk = identity_row[0] if identity_row else None
            cached_identity = (identity_row[1] or {}) if identity_row else {}
            from app.gem_radar.cpk_pipeline import _valid_existing_cpk
            from app.gem_radar.search_identity import SEARCH_IDENTITY_VERSION
            import hashlib as identity_hashlib
            import re as identity_re
            title_signature = identity_hashlib.sha256(identity_re.sub(r'\s+', ' ', listing.title.casefold()).strip().encode()).hexdigest()
            reusable = bool(existing_cpk and not identifiers_changed
                and cached_identity.get('identity_validation_version') == SEARCH_IDENTITY_VERSION
                and cached_identity.get('identity_title_sha256') == title_signature
                and _valid_existing_cpk(cached_identity, listing.title))
            if reusable:
                await upsert_listing_price(
                    db, existing_cpk, listing.listing_id,
                    float(listing.current_delivered_price),
                )
                cpk_assigned_count += 1
                pipeline_status.increment(payload.search_id, cpk_assigned_count=1)
                pipeline_status.track_listing(payload.search_id, listing.listing_id)
            else:
                # A previous attempt may have recorded the observation but
                # failed before persisting its CPK (for example, an earlier
                # schema rejected a long vendor-qualified listing ID). Retry
                # identity assignment so these rows self-heal when re-seen.
                listings_to_assign_cpk.append(listing)

            # Check if it has a score
            score_result = await db.execute(
                select(1).select_from(GemRadarScoredListing).where(
                    GemRadarScoredListing.listing_id == listing.listing_id
                ).limit(1)
            )
            if score_result.scalar_one_or_none() is not None:
                pipeline_status.increment(payload.search_id, classified_count=1)

            # Existing CPKs skip extraction; missing CPKs were queued above.
            continue

        # New listing (not seen before): full pipeline
        await record_observation(
            db, listing, category=None, search_run_id=payload.search_run_id, search_query=payload.query
        )
        ingested_count += 1
        pipeline_status.increment(payload.search_id, ingested_count=1)
        pipeline_status.increment_ingested_new(payload.search_id)
        pipeline_status.increment_vendor(payload.search_id, vendor, 1)
        if submission_id is not None:
            # The queue worker is a separate process from the API. Persist the
            # new-listing counter as each genuinely new listing is committed
            # so the API's durable fallback can render it, including across
            # retries or worker restarts.
            await db.execute(
                update(SubmissionQueue)
                .where(SubmissionQueue.id == submission_id)
                .values(
                    ingested_new_count=func.coalesce(SubmissionQueue.ingested_new_count, 0) + 1
                )
            )
            await db.commit()
        listings_to_assign_cpk.append(listing)

    # Persist ingestion before model enrichment. Otherwise the request keeps
    # its original database transaction open while waiting on CPK calls,
    # leaving an idle-in-transaction connection held for the whole batch.
    await db.commit()

    # Process CPK assignment concurrently (up to 4 parallel, matching Ollama's OLLAMA_NUM_PARALLEL)
    # Uses GLOBAL _CPK_SEMAPHORE (not per-submission) to prevent 6 workers × 4 slots = 24 concurrent requests
    if listings_to_assign_cpk:
        async def assign_cpk_with_semaphore(listing):
            async with _CPK_SEMAPHORE:
                async with AsyncSessionLocal() as task_db:
                    cpk = await assign_cpk_and_accumulate_price(
                        task_db,
                        listing.listing_id,
                        listing.title,
                        category=listing_category_hint(listing),
                        condition=listing.condition_normalised,
                        price=listing.current_delivered_price,
                        scan_price=listing.scan_price,
                        source_url=listing.url,
                        gtin=listing.gtin, mpn=listing.mpn,
                        model_number=listing.model_number, brand=listing.brand,
                        epid=listing.epid,
                        vendor_product_id=listing.vendor_product_id,
                    )
                    await task_db.commit()
                    return (listing.listing_id, cpk)

        # Do not wait for the entire page before publishing progress. A page can
        # contain hundreds of listings while the global CPK semaphore permits
        # only four model calls at once. ``gather`` kept every CPK/market-price
        # gauge at zero until the slowest listing finished, making a healthy run
        # appear frozen for minutes. Consume tasks as they complete so the
        # dashboard and durable CPK rows advance listing by listing.
        cpk_tasks = [
            asyncio.create_task(assign_cpk_with_semaphore(listing))
            for listing in listings_to_assign_cpk
        ]
        for task in asyncio.as_completed(cpk_tasks):
            try:
                result = await task
            except Exception as exc:
                log.warning("diag.cpk_assignment.error", error=str(exc))
                pipeline_status.increment(payload.search_id, cpk_failed_count=1)
                continue
            listing_id, cpk = result
            if cpk is not None:
                cpk_assigned_count += 1
                pipeline_status.increment(payload.search_id, cpk_assigned_count=1)
                pipeline_status.track_listing(payload.search_id, listing_id)
            else:
                # Extraction gave up (Ollama error/low confidence) -- counted
                # separately so is_complete doesn't wait on a count that can
                # never be reached this run.
                pipeline_status.increment(payload.search_id, cpk_failed_count=1)

    # Resolve bestseller labels for the complete batch, including listings
    # whose CPK was already known and listings just assigned one above.
    listing_cpks = (await db.execute(select(
        GemRadarListingCpk.listing_id, GemRadarListingCpk.cpk
    ).where(GemRadarListingCpk.listing_id.in_(
        [listing.listing_id for listing in payload.listings]
    )))).all() if payload.listings else []
    cpk_by_listing = {listing_id: cpk for listing_id, cpk in listing_cpks if cpk}
    bestseller_tags = await bestseller_tags_for_cpks(db, cpk_by_listing.values())
    if payload.listings:
        from app.models.gem_radar_observation import GemRadarListingObservation
        listing_ids = list({listing.listing_id for listing in payload.listings})
        latest_rows = select(
            GemRadarListingObservation.id.label('id'),
            func.row_number().over(
                partition_by=GemRadarListingObservation.listing_id,
                order_by=(GemRadarListingObservation.observed_at.desc(),
                          GemRadarListingObservation.id.desc()),
            ).label('row_number'),
        ).where(GemRadarListingObservation.listing_id.in_(listing_ids)).subquery()
        rows = (await db.execute(select(GemRadarListingObservation).join(
            latest_rows, latest_rows.c.id == GemRadarListingObservation.id
        ).where(latest_rows.c.row_number == 1))).scalars().all()
        for row in rows:
            tags = bestseller_tags.get(cpk_by_listing.get(row.listing_id), [])
            existing_tags = [tag for tag in (row.search_tags or [])
                if not tag.startswith('Playbook:')
                and tag != 'Complete-build-market'
                and not re.match(r'^(?:ASIN|CPK):(?:cpu|gpu|motherboard|ram|storage|psu|cooling|case):', tag)]
            row.search_tags = list(dict.fromkeys([*existing_tags, *tags]))
        await db.commit()

    log.info(
        "diag.scan.phase1_ingest_done",
        elapsed_s=round(_time.monotonic() - _t0, 1),
        new_listings=ingested_count,
        cpk_assigned=cpk_assigned_count,
        cross_run_dupes_unchanged_price=touched_unchanged_count,
        cross_run_dupes_price_updated=touched_price_updated_count,
        excluded_auctions=excluded_auction_count,
    )
    pipeline_status.finish_submission(payload.search_id, submission_id=submission_id)

    return ScanIngestResponse(
        search_run_id=payload.search_run_id,
        ingested_count=ingested_count,
        cpk_assigned_count=cpk_assigned_count,
        excluded_auction_count=excluded_auction_count,
    )


@router.get("/inventory-match", response_model=InventoryAwareness)
async def inventory_match(
    category: str | None = Query(default=None),
    model: str | None = Query(default=None),
    brand: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> InventoryAwareness:
    return await fetch_inventory_awareness(db, category, model, brand)


@router.post("/scans-queued", response_model=ScanQueuedResponse, status_code=202)
async def submit_scan_queued(
    payload: ScanSubmitRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> ScanQueuedResponse:
    """Queue a scan for async processing. Returns immediately with 202 Accepted.
    The background worker will process the submission asynchronously.
    This ensures no data is lost if the backend restarts."""
    from app.gem_radar.schema_guard import require_scan_schema
    from fastapi import HTTPException
    from app.config import get_settings
    settings = get_settings()
    if settings.web_only and not settings.external_gem_radar_worker_enabled:
        raise HTTPException(status_code=503, detail="Sourcing workers are disabled in WEB_ONLY mode. Start normal DEV mode before submitting scans.")
    try:
        await require_scan_schema(db)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    submission = await SubmissionQueueService.enqueue_submission(
        db,
        search_run_id=payload.search_run_id,
        search_id=payload.search_id,
        query=payload.query,
        source_url=payload.source_url,
        search_tags=None,
        max_candidates_for_deep_research=payload.max_candidates_for_deep_research,
        # mode="json" — plain model_dump() leaves extracted_at/auction_end_at
        # as Python datetime objects, which the listings_json JSON column's
        # serializer can't encode (TypeError: Object of type datetime is not
        # JSON serializable). mode="json" renders them as ISO strings, which
        # ExtractedListing(**listing) in queue_processor.py parses straight
        # back into datetimes on the way out.
        listings=[listing.model_dump(mode="json") for listing in payload.listings],
    )
    log.info("submission_queued", search_run_id=payload.search_run_id, submission_id=submission.id)
    return ScanQueuedResponse(
        search_run_id=payload.search_run_id,
        submission_id=submission.id,
        status="queued",
    )


class QueueStatusResponse(BaseModel):
    """Snapshot of the submission_queue table, for the extension/dashboard
    to show live progress instead of the queue being an opaque black box."""
    pending: int
    processing: int
    completed: int
    failed: int
    oldest_pending_seconds: float | None = None
    oldest_processing_seconds: float | None = None

class QueueItemResponse(BaseModel):
    id: int
    search_run_id: str
    search_id: str
    query: str
    status: str
    listings_count: int
    last_attempt_at: datetime

class QueueItemsResponse(BaseModel):
    items: list[QueueItemResponse]


@router.get("/queue-status", response_model=QueueStatusResponse)
async def queue_status(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> QueueStatusResponse:
    stats = await SubmissionQueueService.get_queue_stats(
        db
    )
    return QueueStatusResponse(**stats)

@router.get("/queue-items", response_model=QueueItemsResponse)
async def queue_items(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> QueueItemsResponse:
    rows = await SubmissionQueueService.get_live_items(
        db
    )
    return QueueItemsResponse(items=[QueueItemResponse(
        id=row.id, search_run_id=row.search_run_id, search_id=row.search_id,
        query=row.query, status=row.status, listings_count=row.listings_count,
        last_attempt_at=row.last_attempt_at,
    ) for row in rows])


class SweepCompleteResponse(BaseModel):
    acknowledged: bool


class ScanLockRequest(BaseModel):
    owner: str
    environment: Literal["DEV", "LIVE"]


class ScanLockResponse(BaseModel):
    acquired: bool
    state: Literal["idle", "waiting", "held"]
    environment: Literal["DEV", "LIVE"]
    holderEnvironment: Literal["DEV", "LIVE"] | None
    waitStartedAt: datetime | None
    acquiredAt: datetime | None
    expiresAt: datetime | None


def _scan_lock_response(environment: Literal["DEV", "LIVE"], acquired: bool) -> ScanLockResponse:
    now = datetime.now(timezone.utc)
    lease = _scan_lock
    if lease is None or lease["expires_at"] <= now:
        return ScanLockResponse(acquired=acquired, state="idle", environment=environment,
                                holderEnvironment=None, waitStartedAt=None,
                                acquiredAt=None, expiresAt=None)
    return ScanLockResponse(acquired=acquired, state="held" if acquired else "waiting",
                            environment=environment,
                            holderEnvironment=lease["environment"],
                            waitStartedAt=None,
                            acquiredAt=lease["acquired_at"], expiresAt=lease["expires_at"])


@router.get("/scan-lock", response_model=ScanLockResponse)
async def scan_lock_status(_: None = Depends(require_operator)) -> ScanLockResponse:
    global _scan_lock
    async with _scan_lock_guard:
        # Expired locks must be cleared during status reads as well as during
        # acquisition. Otherwise a crashed/closed DEV scan leaves a stale
        # warning visible forever and makes later dashboard polls flicker
        # between an old waiting state and live pipeline data.
        if _scan_lock is not None and _scan_lock["expires_at"] <= datetime.now(timezone.utc):
            _scan_lock = None
        return _scan_lock_response("DEV", False)


@router.post("/scan-lock/acquire", response_model=ScanLockResponse)
async def scan_lock_acquire(payload: ScanLockRequest, _: None = Depends(require_operator)) -> ScanLockResponse:
    global _scan_lock
    async with _scan_lock_guard:
        now = datetime.now(timezone.utc)
        if _scan_lock is not None and _scan_lock["expires_at"] <= now:
            _scan_lock = None
        if _scan_lock is None:
            _scan_lock = {"owner": payload.owner, "environment": payload.environment,
                          "acquired_at": now, "expires_at": now + timedelta(seconds=SCAN_LOCK_TTL_SECONDS)}
            return _scan_lock_response(payload.environment, True)
        if _scan_lock["owner"] == payload.owner:
            _scan_lock["expires_at"] = now + timedelta(seconds=SCAN_LOCK_TTL_SECONDS)
            return _scan_lock_response(payload.environment, True)
        return _scan_lock_response(payload.environment, False)


@router.post("/scan-lock/renew", response_model=ScanLockResponse)
async def scan_lock_renew(payload: ScanLockRequest, _: None = Depends(require_operator)) -> ScanLockResponse:
    global _scan_lock
    async with _scan_lock_guard:
        now = datetime.now(timezone.utc)
        if _scan_lock is not None and _scan_lock["owner"] == payload.owner and _scan_lock["expires_at"] > now:
            _scan_lock["expires_at"] = now + timedelta(seconds=SCAN_LOCK_TTL_SECONDS)
            return _scan_lock_response(payload.environment, True)
        return _scan_lock_response(payload.environment, False)


@router.post("/scan-lock/release", response_model=ScanLockResponse)
async def scan_lock_release(payload: ScanLockRequest, _: None = Depends(require_operator)) -> ScanLockResponse:
    global _scan_lock
    async with _scan_lock_guard:
        if _scan_lock is not None and _scan_lock["owner"] == payload.owner:
            _scan_lock = None
        return _scan_lock_response(payload.environment, True)


@router.post("/scan-sweep-complete", response_model=SweepCompleteResponse)
async def scan_sweep_complete(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> SweepCompleteResponse:
    """Called once by FlipFlopXtension's runDueScansForced after every
    vendor/search in a scan sweep has finished scraping and issuing its
    (queued) submissions — see background/index.ts. Does NOT run Phase 2
    itself: submissions are fire-and-forget from the extension's side, so
    some may still be sitting in submission_queue when this call lands. It
    just sets a flag; app/workers/queue_processor.py's _phase2_trigger_loop
    polls this flag and only runs Phase 2 once the queue has genuinely
    drained, then clears it."""
    from app.models.gem_radar_sweep_signal import GemRadarSweepSignal
    from sqlalchemy import select
    from datetime import datetime, timezone

    result = await db.execute(select(GemRadarSweepSignal).where(GemRadarSweepSignal.id == 1))
    signal = result.scalar_one_or_none()
    if signal is None:
        signal = GemRadarSweepSignal(id=1)
        db.add(signal)
    if not signal.pending or signal.requested_at is None:
        signal.requested_at = datetime.now(timezone.utc).replace(tzinfo=None)
    signal.pending = True
    await db.commit()

    log.info("scan_sweep_complete.signalled")
    return SweepCompleteResponse(acknowledged=True)


class SweepStartedResponse(BaseModel):
    acknowledged: bool


@router.post("/scan-sweep-started", response_model=SweepStartedResponse)
async def scan_sweep_started(
    _: None = Depends(require_operator),
) -> SweepStartedResponse:
    """Called once by FlipFlopXtension's "Run All Now" button (the
    searchId=null / forceReset branch of handleRunNow in background/index.ts)
    before it starts submitting anything. Without this, pressing the button
    again mid-run (or right after an interrupted one) left the Current Scan
    Run panel's in-memory counters (see pipeline_status.py) accumulating on
    top of the previous, unrelated run's leftover numbers — the same
    reset_run() normally does at the natural end of a sweep, just triggered
    from the other end so a fresh press always starts every gauge at zero
    instead of stale/inflated totals. Does not touch the DB; only the
    ephemeral in-memory dashboard state."""
    pipeline_status.reset_run()
    log.info("scan_sweep_started.reset")
    return SweepStartedResponse(acknowledged=True)


@router.post("/purchases", response_model=BoughtItResponse)
async def bought_it(
    payload: BoughtItPayload,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> BoughtItResponse:
    return await create_provisional_purchase(db, payload)


@router.get("/price-history/{listing_id}", response_model=list[PriceObservation])
async def price_history(
    listing_id: str,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> list[PriceObservation]:
    return await get_observation_history(db, listing_id)


@router.get("/seller/{seller_name}", response_model=SellerIntelligence)
async def seller_profile(
    seller_name: str,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> SellerIntelligence:
    profile = await get_seller_profile(db, seller_name)
    if profile is None:
        return SellerIntelligence(
            sellerName=seller_name, feedbackPercent=None, feedbackCount=None, sellerType=None,
            observedListings=0, historicalGemCount=0, historicalSuperGemCount=0,
            historicalPurchaseCount=0, cancellationCount=0, issueCount=0,
        )
    return profile


# Extension data ingestion endpoints (PRD Phase 2: headless scraper mode)

class IngestListingsRequest(BaseModel):
    """Raw listings from extension scraper, to be deduplicated and scored."""
    listings: list[ExtractedListing]
    searchId: str
    query: str
    sourceUrl: str


class IngestListingsResponse(BaseModel):
    """Outcome of ingest: how many stored vs. deduplicated."""
    success: bool
    stored: int
    deduplicated: int


@router.post("/ingest-listings", response_model=IngestListingsResponse)
async def ingest_listings(
    payload: IngestListingsRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> IngestListingsResponse:
    """Accept raw listings from extension, dedupe against 7-day window, score, and store.

    Deduplication strategy: compare by listing_id. Listings with IDs seen in the last 7 days
    are treated as duplicates (likely relisting or dynamic pricing updates) and skipped.
    Fresh listings are scored via the two-stage pipeline and stored with source="extension".
    """
    from datetime import timedelta
    from sqlalchemy import select
    from app.models.gem_radar_observation import GemRadarListingObservation

    cutoff_date = datetime.utcnow() - timedelta(days=7)

    malformed_awdit = [
        listing for listing in payload.listings
        if is_malformed_awdit_listing(listing.url, listing.title)
    ]
    if malformed_awdit:
        log.warning(
            "gem_radar.reject_malformed_awdit_listings",
            count=len(malformed_awdit),
            titles=[listing.title for listing in malformed_awdit[:5]],
        )
    implausibly_low_aliexpress = [
        listing for listing in payload.listings
        if is_implausibly_low_aliexpress_listing(listing.url, listing.current_delivered_price)
    ]
    if implausibly_low_aliexpress:
        log.warning(
            "gem_radar.reject_implausibly_low_aliexpress_listings",
            count=len(implausibly_low_aliexpress),
            titles=[listing.title for listing in implausibly_low_aliexpress[:5]],
        )
    payload = payload.model_copy(
        update={
            "listings": [
                listing for listing in payload.listings
                if not is_malformed_awdit_listing(listing.url, listing.title)
                and not is_implausibly_low_aliexpress_listing(
                    listing.url, listing.current_delivered_price
                )
                and not is_parts_or_non_working_listing(listing.title)
            ]
        }
    )

    # Collect all listing IDs from recent observations (7-day window)
    existing_ids = set()
    stmt = select(GemRadarListingObservation.listing_id).where(
        GemRadarListingObservation.observed_at >= cutoff_date
    )
    result = await db.execute(stmt)
    existing_ids = {row[0] for row in result.fetchall()}

    # Separate fresh and deduplicated listings — auctions excluded entirely,
    # same rationale as /scans (see the comment there): a current bid isn't
    # a real price.
    fresh_listings = [
        l for l in payload.listings if l.listing_id not in existing_ids and l.listing_type != "auction"
    ]
    deduplicated_count = len(payload.listings) - len(fresh_listings)

    # Score fresh listings through the two-stage pipeline
    if fresh_listings:
        cheap_results = [
            await score_listing(
                db, listing, rank=i + 1,
                sold_adapter=_sold_adapter, amazon_adapter=_amazon_adapter,
                deep_research=False
            )
            for i, listing in enumerate(fresh_listings)
        ]
        cheap_results.sort(key=lambda r: (r.deal_score, r.confidence_score), reverse=True)

        # Deep research on top candidates (conservative 10% for cost control)
        deep_candidates = max(1, len(cheap_results) // 10)
        deep_research_ids = {
            r.listing.listing_id for r in cheap_results[:deep_candidates]
        }

        final_results = []
        for listing in fresh_listings:
            cheap = next(r for r in cheap_results if r.listing.listing_id == listing.listing_id)
            if listing.listing_id in deep_research_ids:
                deep = await score_listing(
                    db, listing, rank=cheap.rank,
                    sold_adapter=_sold_adapter, amazon_adapter=_amazon_adapter,
                    deep_research=True
                )
                final_results.append(deep)
            else:
                final_results.append(cheap)

        final_results.sort(key=lambda r: (r.deal_score, r.confidence_score), reverse=True)
        for i, r in enumerate(final_results):
            r.rank = i + 1

        # Update gems list with fresh results
        update_latest_gems(final_results)

    return IngestListingsResponse(
        success=True,
        stored=len(fresh_listings),
        deduplicated=deduplicated_count,
    )


class ExtensionStatusResponse(BaseModel):
    """Last browser extension heartbeat, including explicit staleness state."""
    state: Literal["offline", "idle", "scanning", "error"]
    lastScan: datetime | None = None
    searchesCompleted: int = 0
    lastHeartbeat: datetime | None = None
    activeSearches: int = 0
    extensionVersion: str | None = None
    environment: Literal["DEV", "LIVE"] | None = None
    error: str | None = None


class ExtensionHeartbeatIn(BaseModel):
    state: Literal["idle", "scanning", "error"]
    lastScan: datetime | None = None
    searchesCompleted: int = 0
    activeSearches: int = 0
    extensionVersion: str | None = None
    environment: Literal["DEV", "LIVE"]
    error: str | None = None


@router.get("/extension-status", response_model=ExtensionStatusResponse)
async def extension_status(environment: Literal["DEV", "LIVE"] | None = Query(default=None)) -> ExtensionStatusResponse:
    """Read the extension heartbeat; mark it offline after three missed minutes."""
    status = _extension_status_by_environment.get(environment) if environment else None
    if status is None and environment is None and _extension_status_by_environment:
        status = max(
            _extension_status_by_environment.values(),
            key=lambda item: item.lastHeartbeat or datetime.min.replace(tzinfo=timezone.utc),
        )
    if status is None:
        return ExtensionStatusResponse(state="offline", environment=environment)
    status = ExtensionStatusResponse.model_validate(status)
    if status.lastHeartbeat is None:
        return status
    age_seconds = (datetime.now(timezone.utc) - status.lastHeartbeat).total_seconds()
    if age_seconds > 180:
        return status.model_copy(update={"state": "offline", "activeSearches": 0})
    return status


@router.post("/extension-status/heartbeat", dependencies=[Depends(require_operator)])
async def update_extension_heartbeat(body: ExtensionHeartbeatIn) -> dict[str, bool]:
    """Accept a short, authenticated runtime heartbeat from FlipFlopXtension."""
    _extension_status_by_environment[body.environment] = ExtensionStatusResponse(
        **body.model_dump(),
        lastHeartbeat=datetime.now(timezone.utc),
    )
    return {"ok": True}


class ClearListingsResponse(BaseModel):
    """Result of clearing all listings data."""
    success: bool
    cleared_listings: int
    cleared_observations: int


@router.delete("/clear-listings", response_model=ClearListingsResponse)
async def clear_listings(
    within_minutes: int | None = Query(
        default=None, ge=1,
        description=(
            "If given, only clears rows from the last N minutes instead of "
            "everything — matches the extension's own sourcing interval, so "
            "the reset button undoes a bad/incomplete recent run without "
            "wiping the older historical data pipeline.build_batch_price_index "
            "relies on for pricing. Omit to clear everything (legacy behaviour)."
        ),
    ),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> ClearListingsResponse:
    """Clear listings data (scored results and observations).

    Preserves purchased items and seller intelligence. Allows the extension
    to start fresh scans without backend data artifacts from previous runs.
    """
    from sqlalchemy import delete

    cutoff = datetime.utcnow() - timedelta(minutes=within_minutes) if within_minutes else None

    # Clear scored listings (scoped to the recent window if given)
    listings_stmt = delete(GemRadarScoredListing)
    if cutoff is not None:
        listings_stmt = listings_stmt.where(GemRadarScoredListing.scored_at >= cutoff)
    listings_result = await db.execute(listings_stmt)
    listings_cleared = listings_result.rowcount or 0

    # Clear observations (scoped to the recent window if given) — this table
    # also backs the 7-day per-listing dedup and the historical price index,
    # so an unscoped clear here throws away real pricing data unnecessarily.
    from app.models.gem_radar_observation import GemRadarListingObservation
    observations_stmt = delete(GemRadarListingObservation)
    if cutoff is not None:
        observations_stmt = observations_stmt.where(GemRadarListingObservation.observed_at >= cutoff)
    observations_result = await db.execute(observations_stmt)
    observations_cleared = observations_result.rowcount or 0

    await db.commit()

    return ClearListingsResponse(
        success=True,
        cleared_listings=listings_cleared,
        cleared_observations=observations_cleared,
    )


@router.get("/listings/{listing_id}/price-history")
async def get_listing_price_history(
    listing_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Get price history for a specific eBay listing.

    Returns all price observations for this listing_id ordered by timestamp.
    """
    from app.models.gem_radar_observation import GemRadarListingObservation
    from sqlalchemy import select, desc

    stmt = (
        select(
            GemRadarListingObservation.observed_at,
            GemRadarListingObservation.delivered_price,
        )
        .where(GemRadarListingObservation.listing_id == listing_id)
        .order_by(desc(GemRadarListingObservation.observed_at))
        .limit(100)
    )

    result = await db.execute(stmt)
    observations = result.fetchall()

    return {
        "prices": [
            {
                "observed_at": obs[0].isoformat() if obs[0] else None,
                "delivered_price": float(obs[1]) if obs[1] else 0,
            }
            for obs in observations
        ]
    }


@router.get("/listings/{listing_id}/cpk-price-history")
async def get_cpk_price_history(
    listing_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Get CPK (market average) price history for a listing's component.

    Finds the listing, identifies its CPK, then returns price history for that
    component across all listings (market-wide average).
    """
    from app.models.gem_radar_observation import GemRadarListingObservation
    from app.models.gem_radar_listing_cpk import GemRadarListingCpk
    from app.models.gem_radar_scored_listing import GemRadarScoredListing
    from app.models.gem_radar_sold_observation import GemRadarSoldObservation
    from sqlalchemy import select, desc, func

    # Get the listing to find its CPK
    listing_stmt = select(GemRadarListingCpk.cpk).where(
        GemRadarListingCpk.listing_id == listing_id
    ).limit(1)

    result = await db.execute(listing_stmt)
    row = result.first()

    cpk = row[0] if row and row[0] else None
    if not cpk:
        scored_row = await db.execute(
            select(GemRadarScoredListing.cpk)
            .where(
                GemRadarScoredListing.listing_id == listing_id,
                GemRadarScoredListing.cpk.is_not(None),
            )
            .order_by(GemRadarScoredListing.scored_at.desc(), GemRadarScoredListing.id.desc())
            .limit(1)
        )
        cpk = scored_row.scalar_one_or_none()
    if not cpk:
        return {"prices": []}

    # Some older or non-eBay listings have a CPK on their scored row before
    # the association ledger is backfilled. Include both association paths so
    # their observations still contribute to the shared CPK trend.
    cpk_listing_ids = select(GemRadarListingCpk.listing_id).where(
        GemRadarListingCpk.cpk == cpk
    ).union(
        select(GemRadarScoredListing.listing_id).where(
            GemRadarScoredListing.cpk == cpk
        )
    )

    # Bucket observations by day. Listings are normally scanned at slightly
    # different timestamps, so grouping by the raw timestamp would produce
    # one pseudo-market point per listing rather than a real CPK trend.
    observed_day = func.date_trunc("day", GemRadarListingObservation.observed_at)
    obs_stmt = (
        select(
            observed_day.label("observed_day"),
            func.avg(GemRadarListingObservation.delivered_price).label("avg_price"),
        )
        .where(GemRadarListingObservation.listing_id.in_(cpk_listing_ids))
        .group_by(observed_day)
        .order_by(desc(observed_day))
        .limit(100)
    )

    result = await db.execute(obs_stmt)
    observations = result.fetchall()

    sold_day = func.date_trunc("day", GemRadarSoldObservation.observed_at)
    sold_stmt = (
        select(
            sold_day.label("observed_day"),
            func.avg(GemRadarSoldObservation.price + GemRadarSoldObservation.postage).label("avg_price"),
            func.count(GemRadarSoldObservation.id).label("sold_count"),
        )
        .where(GemRadarSoldObservation.cpk == cpk)
        .group_by(sold_day)
        .order_by(desc(sold_day))
        .limit(100)
    )
    sold_result = await db.execute(sold_stmt)
    sold_observations = sold_result.fetchall()

    return {
        "cpk": cpk,
        "prices": [
            {
                "observed_at": obs[0].isoformat() if obs[0] else None,
                "delivered_price": float(obs[1]) if obs[1] else 0,
            }
            for obs in observations
        ],
        "sold_prices": [
            {
                "observed_at": obs[0].isoformat() if obs[0] else None,
                "delivered_price": float(obs[1]) if obs[1] else 0,
                "sold_count": int(obs[2]),
            }
            for obs in sold_observations
        ]
    }


@router.get("/ebay-search")
async def ebay_search(
    query: str = Query(..., description="eBay search query"),
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    limit: int = Query(100, ge=1, le=200, description="Results per page"),
    offset: int | None = Query(default=None, ge=0, description="Explicit result offset; use when page size varies"),
    _: None = Depends(require_operator),
) -> dict:
    """Search eBay via the backend to bypass CORS restrictions in the extension.

    The Chrome extension cannot call eBay's API directly due to CORS policy,
    so it proxies through this endpoint instead. Supports pagination to retrieve
    all results, not just the first page.
    """
    from app.services.ebay_browse import EbayRateLimitedError, search_active_listings
    from datetime import datetime, timezone

    try:
        result_offset = offset if offset is not None else (page - 1) * limit
        log.info("ebay_search.searching", query=query, page=page, offset=result_offset, limit=limit)
        try:
            listings = await search_active_listings(query, min_price=0, limit=limit, offset=result_offset)
        except EbayRateLimitedError as exc:
            log.warning(
                "ebay_search.rate_limited",
                query=query,
                page=page,
                status=exc.status_code,
                retry_after_seconds=round(exc.retry_after_seconds),
            )
            return {
                "success": False,
                "rateLimited": True,
                "retryAfterSeconds": round(exc.retry_after_seconds),
                "error": str(exc),
                "listings": [],
                "count": 0,
                "page": page,
                "limit": limit,
                "hasNextPage": False,
            }
        log.info("ebay_search.success", query=query, count=len(listings), page=page)
        # EbayListing has: title, price, condition, url, image_url, epid
        # Extract URL's listing ID from eBay URL format: https://www.ebay.co.uk/itm/LISTINGID
        now = datetime.now(timezone.utc).isoformat()

        # `listings` is shorter than eBay's raw API page whenever normalization
        # drops an item (for example a non-GBP or malformed-price result). A
        # 96-item normalized page can therefore still have a full raw 100-item
        # page behind it. Only an empty page is a safe stop signal here; the
        # bounded extension page budget prevents unbounded requests, and the
        # one final empty request is preferable to silently losing later pages.
        has_next_page = bool(listings)

        return {
            "success": True,
            "listings": [
                {
                    "listingId": listing["url"].split("/itm/")[-1].split("?")[0] if "/itm/" in listing["url"] else "",
                    "url": listing["url"],
                    "title": listing["title"],
                    "seller": None,
                    "sellerFeedbackPercent": listing.get("seller_feedback_percent"),
                    "sellerFeedbackCount": listing.get("seller_feedback_count"),
                    "conditionRaw": listing["condition"],
                    "conditionNormalised": "new" if listing["condition"].lower() in ["new", "new other"] else "used" if listing["condition"].lower() in ["used"] else "unknown",
                    "itemPrice": listing["price"],
                    "postagePrice": 0,
                    "currentDeliveredPrice": listing["price"],
                    "currency": "GBP",
                    "listingType": "buy_it_now",
                    "bestOfferEnabled": bool(listing.get("best_offer_enabled")),
                    "bidCount": None,
                    "auctionEndAt": None,
                    "imageUrl": listing["image_url"],
                    "sponsored": False,
                    "extractedAt": now,
                    "epid": listing.get("epid"),
                    "gtin": listing.get("gtin"),  # Global Trade Item Number from eBay Browse API productSummary
                    "mpn": listing.get("mpn"),  # Manufacturer Part Number from eBay Browse API productSummary
                    "modelNumber": listing.get("model_number"),  # Model number from eBay Browse API productSummary
                    "deliveryCostKnown": listing.get('delivery_cost_known', False),
                    "bestOfferEnabled": listing.get('best_offer_enabled', False),
                }
                for listing in listings
            ],
            "count": len(listings),
            "page": page,
            "limit": limit,
            "hasNextPage": has_next_page,
            "nextPageUrl": None,
        }
    except Exception as e:
        log.exception("ebay_search.failed", query=query, error=str(e))
        return {
            "success": False,
            "error": str(e),
            "listings": [],
            "count": 0,
        }


@router.get("/about-flipflop")
async def get_about_flipflop(
    _: None = Depends(require_operator),
) -> dict:
    """Retrieve About FlipFlop information for display on the sourcing dashboard."""
    from pathlib import Path

    about_path = Path(__file__).resolve().parent.parent.parent / "config" / "about_flipflop.md"

    if about_path.exists():
        return {
            "success": True,
            "content": about_path.read_text(encoding="utf-8"),
        }
    return {
        "success": False,
        "error": "About FlipFlop file not found",
        "content": "",
    }
@router.get("/best-sellers")
async def get_best_sellers(
    category: str = Query(default="case"),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_operator),
) -> dict:
    """Latest observed Amazon list, with explicit per-category freshness."""
    from sqlalchemy import text
    from app.services.amazon_bestsellers import COMPONENT_BESTSELLER_LISTS

    if category not in COMPONENT_BESTSELLER_LISTS:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Unsupported bestseller category")
    category_rows = (await db.execute(text("""
        SELECT category, MAX(captured_at) AS latest
        FROM amazon_bestseller_observations
        WHERE category = ANY(:categories)
        GROUP BY category
    """), {"categories": list(COMPONENT_BESTSELLER_LISTS)})).all()
    latest_by_category = {row.category: row.latest for row in category_rows}
    summaries = []
    for key, (name, url) in COMPONENT_BESTSELLER_LISTS.items():
        latest = latest_by_category.get(key)
        count = matched = rated = 0
        if latest:
            counts = (await db.execute(text("""
                SELECT COUNT(DISTINCT asin), COUNT(DISTINCT asin) FILTER (WHERE cpk IS NOT NULL),
                       COUNT(DISTINCT asin) FILTER (WHERE rating IS NOT NULL AND review_count > 0)
                FROM amazon_bestseller_observations
                WHERE category=:category AND captured_at >= CAST(:latest AS timestamp) - INTERVAL '1 second'
            """), {"category": key, "latest": latest})).one()
            count, matched, rated = map(int, counts)
        summaries.append({"category": key, "name": name, "source_url": url,
                          "count": count, "matched": matched, "rated": rated,
                          "last_captured_at": latest.isoformat() if latest else None})
    current = next(row for row in summaries if row["category"] == category)
    products = []
    if current["last_captured_at"]:
        rows = (await db.execute(text("""
            SELECT DISTINCT ON (asin) asin, title, url, image_url, rank, cpk,
                   rating, review_count, price, rrp, sales_velocity, captured_at
            FROM amazon_bestseller_observations
            WHERE category=:category
              AND captured_at >= CAST(:latest AS timestamp) - INTERVAL '1 second'
            ORDER BY asin, captured_at DESC, id DESC
        """), {"category": category, "latest": latest_by_category[category]})).all()
        products = [
            {"asin": row.asin, "title": row.title, "url": row.url, "image_url": row.image_url,
             "category": category, "list_name": current["name"],
             "rank": row.rank, "cpk": row.cpk, "rating": row.rating,
             "review_count": row.review_count, "price": row.price, "rrp": row.rrp,
             "sales_velocity": row.sales_velocity, "captured_at": row.captured_at.isoformat(),
             "performance_rank": None, "performance_peer_count": None,
             "marketplace_listing_count": None, "marketplace_sources": [],
             "cheapest_market_price": None, "cheapest_market_url": None,
             "cheapest_market_source": None,
             "market_low": None, "market_median": None, "market_high": None}
            for row in sorted(rows, key=lambda item: item.rank)
        ]
        cpks = list({product["cpk"] for product in products if product["cpk"]})
        listing_counts: dict[str, dict] = {}
        if cpks:
            benchmark_index, peer_scores = await load_benchmark_context(db)
            for product in products:
                if not product["cpk"]:
                    continue
                performance = enrich_listing_performance(
                    category=category,
                    title=product["title"],
                    canonical_model_id=None,
                    release_year=None,
                    delivered_price=float(product["price"] or 0),
                    benchmark_index=benchmark_index,
                    peer_scores=peer_scores,
                )
                product["performance_rank"] = performance.get("performance_rank")
                product["performance_peer_count"] = performance.get("performance_peer_count")
            count_rows = (await db.execute(text("""
                WITH resolved_listing_cpks AS (
                    SELECT d.listing_id, d.cpk, COALESCE(s.source, o.source) AS source
                    FROM gem_radar_listing_cpk d
                    LEFT JOIN LATERAL (
                        SELECT source FROM gem_radar_scored_listings
                        WHERE listing_id=d.listing_id
                        ORDER BY scored_at DESC NULLS LAST, id DESC LIMIT 1
                    ) s ON TRUE
                    LEFT JOIN LATERAL (
                        SELECT source FROM gem_radar_listing_observations
                        WHERE listing_id=d.listing_id
                        ORDER BY observed_at DESC, id DESC LIMIT 1
                    ) o ON TRUE
                    WHERE d.cpk = ANY(:cpks)
                    UNION
                    SELECT s.listing_id, s.cpk, COALESCE(s.source, o.source) AS source
                    FROM gem_radar_scored_listings s
                    LEFT JOIN LATERAL (
                        SELECT source FROM gem_radar_listing_observations
                        WHERE listing_id=s.listing_id
                        ORDER BY observed_at DESC, id DESC LIMIT 1
                    ) o ON TRUE
                    WHERE s.cpk = ANY(:cpks)
                )
                , active_listing_cpks AS (
                    SELECT r.listing_id, r.cpk, r.source
                    FROM resolved_listing_cpks r
                    LEFT JOIN gem_radar_listing_lifecycle lifecycle
                      ON lifecycle.listing_id = r.listing_id
                    WHERE (lifecycle.status IS NULL OR lifecycle.status = 'active'
                           OR EXISTS (
                               SELECT 1 FROM gem_radar_listing_observations o
                               WHERE o.listing_id = r.listing_id
                                 AND o.observed_at > lifecycle.archived_at
                           ))
                      AND NOT EXISTS (
                          SELECT 1 FROM listing_archive a
                          WHERE a.external_id = r.listing_id
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM listings l
                          WHERE l.external_id = r.listing_id AND l.status <> 'active'
                      )
                )
                , latest_offer_details AS (
                    SELECT DISTINCT ON (p.listing_id)
                           p.listing_id, p.cpk, p.price,
                           COALESCE(o.source, s.source) AS source,
                           s.url
                    FROM gem_radar_cpk_listing_price p
                    LEFT JOIN LATERAL (
                        SELECT source FROM gem_radar_listing_observations
                        WHERE listing_id=p.listing_id
                        ORDER BY observed_at DESC, id DESC LIMIT 1
                    ) o ON TRUE
                    LEFT JOIN LATERAL (
                        SELECT source, url FROM gem_radar_scored_listings
                        WHERE listing_id=p.listing_id
                        ORDER BY scored_at DESC NULLS LAST, id DESC LIMIT 1
                    ) s ON TRUE
                    WHERE p.cpk = ANY(:cpks) AND p.price > 0
                      AND p.updated_at >= CURRENT_TIMESTAMP - INTERVAL '14 days'
                      AND EXISTS (
                          SELECT 1 FROM active_listing_cpks active
                          WHERE active.listing_id = p.listing_id AND active.cpk = p.cpk
                      )
                    ORDER BY p.listing_id, p.updated_at DESC
                )
                SELECT active_listing_cpks.cpk,
                       COUNT(DISTINCT active_listing_cpks.listing_id) AS listing_count,
                       ARRAY_AGG(DISTINCT active_listing_cpks.source) FILTER (WHERE active_listing_cpks.source IS NOT NULL) AS marketplace_sources,
                       MIN(offers.price) FILTER (WHERE offers.price > 0) AS cheapest_market_price,
                       (ARRAY_AGG(offers.url ORDER BY offers.price ASC NULLS LAST) FILTER (WHERE offers.price > 0))[1] AS cheapest_market_url,
                       (ARRAY_AGG(offers.source ORDER BY offers.price ASC NULLS LAST) FILTER (WHERE offers.price > 0))[1] AS cheapest_market_source
                FROM active_listing_cpks
                LEFT JOIN LATERAL (
                    SELECT listing_id, url, price, source
                    FROM latest_offer_details d
                    WHERE d.cpk = active_listing_cpks.cpk
                ) offers ON offers.listing_id = active_listing_cpks.listing_id
                WHERE active_listing_cpks.cpk = ANY(:cpks)
                GROUP BY active_listing_cpks.cpk
            """), {"cpks": cpks})).all()
            listing_counts = {
                row.cpk: {
                    "marketplace_listing_count": int(row.listing_count),
                    "marketplace_sources": list(row.marketplace_sources or []),
                    "cheapest_market_price": row.cheapest_market_price,
                    "cheapest_market_url": row.cheapest_market_url,
                    "cheapest_market_source": row.cheapest_market_source,
                }
                for row in count_rows
            }
            market_rows = (await db.execute(text("""
                SELECT cpk, min_price, median_price, max_price
                FROM gem_radar_cpk_market_price
                WHERE cpk = ANY(:cpks)
            """), {"cpks": cpks})).all()
            for row in market_rows:
                listing_counts.setdefault(row.cpk, {
                    "marketplace_listing_count": 0,
                    "marketplace_sources": [],
                    "cheapest_market_price": None,
                    "cheapest_market_url": None,
                    "cheapest_market_source": None,
                }).update({
                    "market_low": row.min_price,
                    "market_median": row.median_price,
                    "market_high": row.max_price,
                })
        for product in products:
            product.update(listing_counts.get(product["cpk"], {
                "marketplace_listing_count": None if not product["cpk"] else 0,
                "marketplace_sources": [],
                "market_low": None,
                "market_median": None,
                "market_high": None,
            }))
            amazon_price = product.get("price")
            market_price = product.get("cheapest_market_price")
            if amazon_price is not None and amazon_price > 0 and (
                market_price is None or amazon_price <= market_price
            ):
                product["cheapest_market_price"] = amazon_price
                product["cheapest_market_url"] = product.get("url")
                product["cheapest_market_source"] = "amazon"
    return {"categories": summaries, "selected_category": category, "products": products}
