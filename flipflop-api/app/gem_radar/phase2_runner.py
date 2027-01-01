"""Phase 2 of the CPK-driven market-price system: classify every CPK-tagged
listing purely from its % offset against a settled CPK market price (see
app/gem_radar/cpk_market.py and deal_classification.py) — no LLM, no
external benchmarks. Candidate prices are also checked for conservative,
CPK-relative extraction outliers before deal classification.

Run automatically by the queue processor once a scan sweep signals
completion (see app/api/gem_radar.py's /scan-sweep-complete endpoint and
app/workers/queue_processor.py's _phase2_trigger_loop) — never call this
mid-ingestion, since a market price only means anything once every listing
in the current sweep has had a chance to contribute to it.

scripts/phase2_classify_by_market_price.py is a thin CLI wrapper around
run_phase2_classification for manual/offline re-runs.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
import re

from sqlalchemy import String, and_, bindparam, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from app.gem_radar.cpk_market import robust_active_market
from app.gem_radar.demand_velocity import record_demand_snapshot
from app.gem_radar.opportunity_scoring import OpportunityResult, SoldComparable, identity_gates, load_opportunity_policy, risk_safety_score, robust_sold_market, score_opportunity, sell_through_rate_pct
from app.gem_radar.favourite_matching import find_matching_favourite
from app.gem_radar.marketplace import fallback_listing_url
from app.models.favourite import Favourite
from app.models.gem_radar_scored_listing import GemRadarScoredListing
from app.models.gem_radar_intelligence import GemRadarDecisionEvent, PreferredComponent
from app.models.price_alert import PriceAlert, PriceAlertEvent
from app.gem_radar.identity import resolve_identity
from app.services.alerts import emit_alert
from app.services.feature_flags import FeatureFlags, is_enabled
from app.services.money import Money
from app.services.price_alert_emails import send_price_alert_email
from app.services.ebay_catalog import get_product_reviews

SEARCH_RUN_ID = "cpk-phase2-classify"
ALERT_EMAIL_OUTBOX_BATCH_SIZE = 50
ALERT_EMAIL_OUTBOX_STALE_CLAIM_MINUTES = 10


@dataclass
class Phase2Result:
    total_cpk_tagged: int
    classified_count: int
    unsettled_count: int
    classification_counts: dict[str, int] = field(default_factory=dict)
    review_source_count: int = 0
    review_saved_count: int = 0
    coverage_errors: list[str] = field(default_factory=list)


async def dispatch_pending_component_alert_emails(db: AsyncSession) -> int:
    """Deliver committed Phase 2 alert events, retaining failed sends for retry.

    The trigger event is written atomically with the alert transition. A
    separate short claim transaction prevents concurrent sweeps from sending
    the same event; DB state is committed before any SMTP/network work.
    """
    if not is_enabled(FeatureFlags.PRICE_ALERTS_EMAIL_ENABLED):
        return 0

    now = datetime.utcnow()
    stmt = (
        select(PriceAlertEvent)
        .join(PriceAlert, PriceAlert.id == PriceAlertEvent.alert_id)
        .where(
            PriceAlert.alert_type == "component",
            or_(
                and_(
                    PriceAlertEvent.email_delivery_status == "pending",
                    or_(
                        PriceAlertEvent.email_delivery_next_attempt_at.is_(None),
                        PriceAlertEvent.email_delivery_next_attempt_at <= now,
                    ),
                ),
                and_(
                    PriceAlertEvent.email_delivery_status == "processing",
                    or_(
                        PriceAlertEvent.email_delivery_claimed_at.is_(None),
                        PriceAlertEvent.email_delivery_claimed_at
                        <= now - timedelta(minutes=ALERT_EMAIL_OUTBOX_STALE_CLAIM_MINUTES),
                    ),
                ),
            ),
        )
        .order_by(PriceAlertEvent.id)
        .limit(ALERT_EMAIL_OUTBOX_BATCH_SIZE)
        .with_for_update(skip_locked=True, of=PriceAlertEvent)
    )
    events = list((await db.execute(stmt)).scalars().all())
    deliveries = []
    for event in events:
        event.email_delivery_status = "processing"
        event.email_delivery_attempts = (event.email_delivery_attempts or 0) + 1
        event.email_delivery_claimed_at = now
        event.email_delivery_next_attempt_at = None
        event.email_delivery_last_error = None
        deliveries.append((event.id, event.alert_id, event.price_gbp, event.email_delivery_attempts))
    # Release row locks and DB connections before reading any alert details or
    # contacting the email provider.
    await db.commit()

    for event_id, alert_id, price_gbp, attempts in deliveries:
        error_message = None
        sent = False
        try:
            alert = await db.get(PriceAlert, alert_id)
            if alert is None or price_gbp is None:
                error_message = "The triggered alert or its price is missing."
            else:
                sent = await send_price_alert_email(
                    db,
                    alert,
                    Money(float(price_gbp) / 100, "GBP"),
                    release_db_connection_before_send=True,
                )
                if not sent:
                    error_message = "The email provider did not confirm delivery."
        except Exception as exc:
            await db.rollback()
            error_message = str(exc)

        event = await db.get(PriceAlertEvent, event_id)
        if event is None:
            await db.rollback()
            continue
        event.email_delivery_claimed_at = None
        event.email_delivery_last_error = error_message[:1000] if error_message else None
        if sent:
            event.email_delivery_status = "sent"
            event.email_delivery_sent_at = datetime.utcnow()
            event.email_delivery_next_attempt_at = None
        else:
            event.email_delivery_status = "pending"
            retry_minutes = min(60, 2 ** min(max(attempts - 1, 0), 6))
            event.email_delivery_next_attempt_at = datetime.utcnow() + timedelta(minutes=retry_minutes)
        await db.commit()

    return len(deliveries)


def component_alert_matches_listing(
    alert: PriceAlert,
    *,
    listing_cpk: str | None,
    listing_condition: str,
    observed_at: datetime,
    now: datetime | None = None,
) -> bool:
    """Identity and freshness gate for component alerts; title text is irrelevant."""
    current_time = now or datetime.utcnow()
    return bool(
        alert.is_active
        and alert.monitoring_status in {"pending_evidence", "armed"}
        and alert.triggered_at is None
        and alert.cpk
        and listing_cpk == alert.cpk
        and (not alert.condition_cohort or listing_condition == alert.condition_cohort)
        and observed_at >= current_time - timedelta(hours=48)
    )


async def run_phase2_classification(
    db: AsyncSession, *, enrich_product_reviews: bool = True, emit_side_effects: bool = True,
) -> Phase2Result:
    if emit_side_effects:
        # Recover notifications committed by an earlier sweep before starting
        # any new classification work. Triggered alerts are intentionally not
        # selected as new matches, so their outbox records are the retry path.
        await dispatch_pending_component_alert_emails(db)
    policy = await load_opportunity_policy(db)

    result = await db.execute(
        text(
            """
            WITH latest_ids AS (
                SELECT DISTINCT ON (listing_id) id
                FROM gem_radar_listing_observations
                ORDER BY listing_id, observed_at DESC, id DESC
            )
            SELECT
                lo.listing_id, lo.title, lo.seller_name, lo.image_url, lo.image_urls, lo.video_urls,
                lo.condition_normalised AS condition, lo.item_price, lo.postage_price,
                lo.delivered_price, lo.source, lo.observed_at,
                cpk.cpk, cpk.cpk_data, lo.category AS observed_category, lo.bid_count, lo.watch_count,
                lo.epid, lo.seller_feedback_percent, lo.seller_feedback_count,
                lo.delivery_text, lo.delivery_postcode, lo.prime_eligible,
                lo.delivery_working_days, lo.delivery_estimate_source,
                lo.review_average_rating, lo.review_count,
                lo.commercial_source_evidence->>'url' AS captured_url
            FROM latest_ids latest
            JOIN gem_radar_listing_observations lo ON lo.id = latest.id
            LEFT JOIN gem_radar_listing_cpk cpk ON lo.listing_id = cpk.listing_id
            """
        )
    )
    listings = result.fetchall()

    sold_rows = (await db.execute(text("""
        SELECT cpk, LOWER(condition), price, postage, source_url,
               EXTRACT(EPOCH FROM (CURRENT_TIMESTAMP - observed_at)) / 86400.0
        FROM gem_radar_sold_observations
        WHERE cpk IS NOT NULL
          AND observed_at >= CURRENT_TIMESTAMP - make_interval(days => :lookback)
          AND price > 0
    """), {"lookback": policy.sold_lookback_days})).all()
    sold_cohorts: dict[tuple[str, str], list[SoldComparable]] = defaultdict(list)
    for index, (sold_cpk, sold_condition, sold_price, sold_postage, sold_url, sold_days) in enumerate(sold_rows, start=1):
        if index % 64 == 0:
            await asyncio.sleep(0)
        sold_cohorts[(sold_cpk, "new" if sold_condition == "new" else "used")].append(
            SoldComparable(float(sold_price), float(sold_postage or 0), sold_url, float(sold_days or 0))
        )

    # One bulk read for all fresh active cohorts. Re-querying the observation
    # join once per listing made a full rebuild O(listings × database roundtrip).
    active_rows = (await db.execute(text("""
        WITH latest AS (
            SELECT DISTINCT ON (listing_id) listing_id, title, condition_normalised, source
            FROM gem_radar_listing_observations
            ORDER BY listing_id, observed_at DESC, id DESC
        )
        SELECT p.cpk, p.listing_id, p.price, l.source,
               CASE WHEN LOWER(l.title) ~ '\\m(b[ -]?grade|open[ -]?box|refurbished|renewed)\\M' THEN 'used'
                    WHEN LOWER(COALESCE(l.condition_normalised, '')) = 'new' THEN 'new' ELSE 'used' END condition
        FROM gem_radar_cpk_listing_price p
        JOIN latest l ON l.listing_id = p.listing_id
        WHERE p.updated_at >= CURRENT_TIMESTAMP - INTERVAL '14 days' AND p.price > 0
    """))).all()
    active_cohorts: dict[tuple[str, str], list[SoldComparable]] = defaultdict(list)
    for index, (active_cpk, active_listing_id, active_price, active_source, active_condition) in enumerate(active_rows, start=1):
        if index % 64 == 0:
            await asyncio.sleep(0)
        active_cohorts[(active_cpk, active_condition)].append(
            SoldComparable(float(active_price), source_url=f"{active_source or 'active'}://{active_listing_id}")
        )

    velocity_rows = (await db.execute(text("""
        SELECT listing_id,
          CASE WHEN COUNT(watch_count) >= 2 AND EXTRACT(EPOCH FROM (MAX(observed_at)-MIN(observed_at))) > 0
            THEN GREATEST(0, (MAX(watch_count)-MIN(watch_count)) /
              (EXTRACT(EPOCH FROM (MAX(observed_at)-MIN(observed_at))) / 3600.0)) END watch_velocity,
          CASE WHEN COUNT(bid_count) >= 2 AND EXTRACT(EPOCH FROM (MAX(observed_at)-MIN(observed_at))) > 0
            THEN GREATEST(0, (MAX(bid_count)-MIN(bid_count)) /
              (EXTRACT(EPOCH FROM (MAX(observed_at)-MIN(observed_at))) / 3600.0)) END bid_velocity
        FROM gem_radar_listing_demand_history
        WHERE observed_at >= CURRENT_TIMESTAMP - INTERVAL '24 hours'
        GROUP BY listing_id
    """))).all()
    velocities = {row[0]: (float(row[1]) if row[1] is not None else None, float(row[2]) if row[2] is not None else None) for row in velocity_rows}

    favourites = (await db.execute(select(Favourite))).scalars().all() if emit_side_effects else []
    preferred_keys = set((await db.execute(select(PreferredComponent.component_key))).scalars().all())
    component_price_alerts = (await db.execute(select(PriceAlert).where(
        PriceAlert.alert_type == "component",
        PriceAlert.is_active.is_(True),
        PriceAlert.triggered_at.is_(None),
        PriceAlert.cpk.isnot(None),
        PriceAlert.monitoring_status.in_(("pending_evidence", "armed")),
    ))).scalars().all()
    alerts_by_cpk: dict[str, list[PriceAlert]] = defaultdict(list)
    if emit_side_effects and is_enabled(FeatureFlags.PRICE_ALERTS_RULES_ENABLED):
        for component_alert in component_price_alerts:
            alerts_by_cpk[component_alert.cpk].append(component_alert)
    existing_reviews = {
        listing_id: (average, count)
        for listing_id, average, count in (
            await db.execute(
                select(
                    GemRadarScoredListing.listing_id,
                    GemRadarScoredListing.review_average_rating,
                    GemRadarScoredListing.review_count,
                )
            )
        ).all()
        if average is not None or count is not None
    }

    # End the read transaction before per-listing scoring and optional external
    # review lookups. The session may have read thousands of rows above; keeping
    # that snapshot open across the scoring pass can block schema migrations.
    await db.commit()

    classified_count = 0
    unsettled_count = 0
    classification_counts: dict[str, int] = {}
    recent_amazon_count = 0
    review_source_count = 0
    review_saved_count = 0
    classified_listing_ids: set[str] = set()

    for index, row in enumerate(listings, start=1):
        if index % 32 == 0:
            await asyncio.sleep(0)
        (
            listing_id, title, seller_name, image_url, image_urls, video_urls, condition,
            item_price, postage_price, delivered_price, source, observed_at,
            cpk, cpk_data, observed_category, bid_count, watch_count,
            epid, seller_feedback_percent, seller_feedback_count,
            delivery_text, delivery_postcode, prime_eligible, delivery_working_days,
            delivery_estimate_source, observed_review_average, observed_review_count, captured_url,
        ) = row
        classified_listing_ids.add(listing_id)

        if source == "amazon" and observed_at >= datetime.utcnow() - timedelta(hours=24):
            recent_amazon_count += 1
        if observed_review_average is not None and observed_review_count is not None and observed_review_count > 0:
            review_source_count += 1

        title_condition = (title or "").lower()
        unsuitable_condition = bool((condition or "").lower() in {"parts_only", "for_parts", "untested"} or re.search(
            r"\b(?:for\s*parts|parts\s*only|not\s*working|spares?\s*(?:or|/)\s*repair)\b",
            title_condition,
        ))
        title_marks_non_new = any(term in title_condition for term in ("b grade", "b-grade", "open box", "open-box", "refurbished", "renewed"))
        normalised_condition = "new" if (condition or "").lower() == "new" and not title_marks_non_new else "used"
        category = (cpk_data or {}).get("category") or observed_category
        sold_comps = sold_cohorts.get((cpk, normalised_condition), [])
        market = robust_sold_market(sold_comps, subject_listing_id=listing_id, policy=policy) if cpk else None
        preliminary_market = False
        if not cpk:
            unsettled_count += 1
        if cpk and market is None:
            market = robust_sold_market(
                sold_comps, subject_listing_id=listing_id,
                policy=replace(policy, minimum_sold_comps=3),
            )
            preliminary_market = market is not None
            if market is None:
                market = robust_active_market(
                    active_cohorts.get((cpk, normalised_condition), []),
                    condition=normalised_condition, subject_listing_id=listing_id,
                    policy=policy,
                )
                preliminary_market = False
                if market is None:
                    unsettled_count += 1

        sold_count = len({_source.source_url or f"price:{_source.delivered_price}" for _source in sold_comps})
        active_count = max(0, len(active_cohorts.get((cpk, normalised_condition), [])) - 1)
        sell_through_rate = sell_through_rate_pct(sold_count, active_count) if cpk else None
        preferred = cpk in preferred_keys
        watch_velocity, bid_velocity = velocities.get(listing_id, (None, None))
        if unsuitable_condition:
            # Persist a terminal result so these listings do not remain blank
            # in the Scores gauge after the sweep finishes.
            opportunity = OpportunityResult(
                classification="INELIGIBLE", decision="IGNORE", score=0.0,
                expected_profit=None, roi_pct=None, walk_away_price=None,
                liquidity_score=None, desirability_score=None,
                risk_score=0.0, market=None, eligible=False,
                reasons=["Listing is for parts, repair, or untested."],
                risk_flags=["parts_or_untested"],
                evidence_status="INELIGIBLE",
                evidence_reason="parts_or_untested",
                evidence_confidence={},
            )
        elif cpk:
            opportunity = score_opportunity(
                listing_price=delivered_price, title=title, cpk_data=cpk_data,
                market=market, sold_count_90d=sold_count, active_count=active_count,
                watch_velocity=watch_velocity, bid_velocity=bid_velocity,
                policy=policy, preferred=preferred,
                extra_risk_flags=("preliminary_sold_cohort",) if preliminary_market else (),
                listing_condition=condition,
            )
        else:
            pending_identity = {"category": category, "brand": None, "model": None}
            flags = identity_gates(title, pending_identity)
            hard_vetoes = [flag for flag in flags if flag != "identity_incomplete"]
            classification = "INELIGIBLE" if hard_vetoes else ("IDENTITY_PENDING" if category else "IDENTITY_FAILED")
            decision = "IGNORE" if hard_vetoes else "INVESTIGATE"
            identity_reason = (
                hard_vetoes[0] if hard_vetoes else
                ("missing_category" if not category else "missing_brand_or_model")
            )
            opportunity = OpportunityResult(
                classification=classification, decision=decision, score=0.0,
                expected_profit=None, roi_pct=None, walk_away_price=None,
                liquidity_score=None, desirability_score=None,
                risk_score=risk_safety_score(flags), market=None,
                eligible=False,
                reasons=[f"Identity could not be resolved: {identity_reason.replace('_', ' ')}."],
                risk_flags=flags,
                evidence_status="IDENTITY_UNCERTAIN",
                evidence_reason=identity_reason,
                evidence_confidence={
                    "identity": 0.0,
                    "comparable_quality": 0.0,
                    "sold_evidence": 0.0,
                    "condition": 0.5,
                    "price_completeness": 0.0,
                    "freshness": 0.0,
                },
            )
        classification = opportunity.classification
        deal_score = opportunity.score / 10.0
        adjusted_confidence = market.confidence if market else 0.0
        recommendation = "BUY_NOW" if opportunity.decision == "BUY_NOW" else ("OFFER_DEAL" if opportunity.decision == "MAKE_OFFER" else "DO_NOT_BUY")

        # Product review rating is a per-epid external API call (7-day
        # cached, see services/ebay_catalog.py) — only worth paying for on
        # the tier the user actually acts on. OK_DEAL/AVERAGE_DEAL/POOR_DEAL
        # listings never fetch it.
        # Preserve review data extracted from the source listing.  The
        # product-review API is an optional enrichment (and is only queried
        # for GEM/SUPER_GEM eBay items), so using only existing_reviews here
        # silently discarded Amazon/Google Shopping/etc. review values before
        # they could be aggregated at CPK level.
        existing_average, existing_count = existing_reviews.get(listing_id, (None, None))
        review_average_rating = observed_review_average if observed_review_average is not None else existing_average
        review_count = observed_review_count if observed_review_count is not None else existing_count
        if enrich_product_reviews and classification in ("GEM", "SUPER_GEM") and epid:
            reviews = await get_product_reviews(epid)
            if reviews.average_rating is not None and reviews.review_count is not None:
                review_average_rating = reviews.average_rating
                review_count = reviews.review_count
        if review_average_rating is not None and review_count is not None and review_count > 0:
            review_saved_count += 1

        # Start database writes only after all per-listing external I/O is done.
        # This keeps the transaction below to one listing even when the review
        # provider is slow.
        if emit_side_effects:
            await record_demand_snapshot(
                db, listing_id, SEARCH_RUN_ID,
                watch_count, bid_count, delivered_price
            )
        for alert in alerts_by_cpk.get(cpk, []):
            alert.last_evaluated_at = datetime.utcnow()
            if not component_alert_matches_listing(
                alert, listing_cpk=cpk, listing_condition=normalised_condition,
                observed_at=observed_at,
            ):
                continue
            if alert.monitoring_status == "pending_evidence" and market is not None:
                alert.market_reference_price_gbp = round(float(market.median) * 100)
                alert.reference_basis = "market_median"
                alert.target_price_gbp = round(float(market.median) * (1 - (alert.discount_threshold_pct or 15) / 100) * 100)
                alert.reference_evidence_json = {
                    "cpk": cpk, "basis": market.basis, "median_gbp": market.median,
                    "sample_size": market.sample_size, "confidence": market.confidence,
                    "captured_at": datetime.utcnow().isoformat(),
                }
                alert.monitoring_status = "armed"
            if alert.monitoring_status != "armed" or alert.target_price_gbp is None:
                continue
            current_pennies = round(float(delivered_price) * 100)
            if current_pennies <= alert.target_price_gbp:
                # Only sources with reconstructable exact item URLs may fire.
                # Search-page fallbacks are evidence discovery, not listings.
                if source not in {"ebay", "amazon", "vinted"}:
                    continue
                exact_url = captured_url or fallback_listing_url(listing_id, source, title)
                if not exact_url:
                    continue
                alert.triggered_at = datetime.utcnow()
                alert.triggered_price_gbp = current_pennies
                alert.triggered_listing_url = exact_url
                alert.monitoring_status = "triggered"
                alert.triggered_evidence_json = {
                    "listing_id": listing_id, "url": exact_url, "title": title,
                    "cpk": cpk, "source": source, "condition": normalised_condition,
                    "item_price_gbp": float(item_price), "postage_gbp": float(postage_price or 0),
                    "delivered_price_gbp": float(delivered_price),
                    "observed_at": observed_at.isoformat(),
                }
                db.add(PriceAlertEvent(
                    alert_id=alert.id,
                    event_type="triggered",
                    price_gbp=current_pennies,
                    notes=f"{title} reached at least {alert.discount_threshold_pct or 15:.0f}% below its market reference",
                    email_delivery_status="pending",
                    email_delivery_attempts=0,
                ))

        decision = opportunity.decision

        # The scored table is the latest-current decision surface, not an
        # event ledger. A live ingestion pathway may have written this
        # listing after the run-level cleanup began, so replace it here too;
        # history remains in GemRadarDecisionEvent and observation tables.
        await db.execute(
            text("DELETE FROM gem_radar_scored_listings WHERE listing_id = :listing_id"),
            {"listing_id": listing_id},
        )
        db_row = GemRadarScoredListing(
            listing_id=listing_id,
            search_run_id=SEARCH_RUN_ID,
            source=source,
            url=captured_url or fallback_listing_url(listing_id, source, title),
            title=title,
            seller_name=seller_name,
            image_url=image_url,
            image_urls=image_urls or ([image_url] if image_url else []),
            video_urls=video_urls or [],
            condition=condition,
            category=category,
            canonical_model_id=(cpk_data or {}).get("model") if category in {"cpu", "gpu"} else None,
            epid=epid,
            seller_feedback_percent=seller_feedback_percent,
            seller_feedback_count=seller_feedback_count,
            review_average_rating=review_average_rating,
            review_count=review_count,
            actual_listing_price=item_price,
            postage_price=postage_price,
            delivered_price=delivered_price,
            delivery_text=delivery_text,
            delivery_postcode=delivery_postcode,
            prime_eligible=prime_eligible,
            delivery_working_days=delivery_working_days,
            delivery_estimate_source=delivery_estimate_source,
            bid_count=bid_count,
            watch_count=watch_count,
            classification=classification,
            deal_score=deal_score,
            confidence_score=adjusted_confidence,
            confidence_band="high" if adjusted_confidence >= 75 else ("medium" if adjusted_confidence >= 40 else "low"),
            decision=decision,
            expected_profit=opportunity.expected_profit,
            roi_pct=opportunity.roi_pct,
            walk_away_price=opportunity.walk_away_price,
            # Legacy column name; now stores the selected operational resale
            # basis (median). market_lower_price retains the downside value.
            conservative_resale_price=market.median if market else None,
            market_confidence=market.confidence if market else 0.0,
            market_sample_size=market.sample_size if market else 0,
            market_source_diversity=market.source_diversity if market else 0,
            market_spread_pct=market.spread_pct if market else None,
            active_listing_count=active_count if cpk else None,
            sold_listing_count=sold_count if cpk else None,
            sell_through_rate_pct=round(sell_through_rate, 1) if sell_through_rate is not None else None,
            sell_through_window_days=policy.sold_lookback_days if cpk else None,
            sell_through_source="sampled_cpk_condition_cohort" if cpk else None,
            liquidity_score=opportunity.liquidity_score,
            desirability_score=opportunity.desirability_score,
            risk_score=opportunity.risk_score,
            eligible=opportunity.eligible,
            scoring_explanation=opportunity.explanation(),
            evidence_status=opportunity.evidence_status,
            evidence_reason=opportunity.evidence_reason,
            evidence_confidence=opportunity.evidence_confidence,
            reasoning_summary=" ".join(opportunity.reasons),
            listing_observed_at=observed_at,
        )
        db.add(db_row)
        await db.flush()

        # Active BIN / retail-new observations are context only and are
        # refreshed by their dedicated ingestion jobs. A bulk rescore must
        # never fan out one external API request per listing or let those
        # asking prices leak into realised resale value.

        # market_lower/median/upper_price, pct_offset, recommendation, cpk
        # aren't declared on the ORM model (added via a raw ALTER — see
        # scripts/setup_deal_classification_schema.py) so set them directly.
        await db.execute(
            text(
                """
                UPDATE gem_radar_scored_listings
                SET market_lower_price = :lower,
                    market_median_price = :median,
                    market_upper_price = :upper,
                    pct_offset = :offset,
                    recommendation = :recommendation,
                    cpk = :cpk,
                    updated_at = now()
                WHERE id = :id
                """
            ),
            {
                "lower": market.lower if market else None,
                "median": market.median if market else None,
                "upper": market.upper if market else None,
                "offset": round((delivered_price - market.median) / market.median * 100, 2) if market and market.median else None,
                "recommendation": recommendation,
                "cpk": cpk,
                "id": db_row.id,
            },
        )

        classified_count += 1
        classification_counts[classification] = classification_counts.get(classification, 0) + 1

        latest_decision = (
            await db.execute(
                select(GemRadarDecisionEvent)
                .where(GemRadarDecisionEvent.listing_id == listing_id)
                .order_by(GemRadarDecisionEvent.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none() if emit_side_effects else None
        if emit_side_effects and (
            latest_decision is None
            or latest_decision.classification != classification
            or latest_decision.decision != decision
            or abs(latest_decision.score - opportunity.score) >= 0.01
            or datetime.utcnow() - latest_decision.created_at >= timedelta(hours=24)
        ):
            db.add(GemRadarDecisionEvent(
                listing_id=listing_id, classification=classification, decision=decision,
                score=opportunity.score, explanation=opportunity.explanation(),
            ))

        if classification in ("GEM", "SUPER_GEM") and favourites:
            matched_fav = find_matching_favourite(title, cpk, favourites)
            if matched_fav and listing_id not in matched_fav.matched_listing_ids:
                query_display = matched_fav.cpk if matched_fav.cpk else f"'{matched_fav.term}'"
                await emit_alert(
                    code="favourite_gem_match",
                    source="phase2_runner",
                    severity="info",
                    message=f"{classification}: {title} matches favourite {query_display} — £{delivered_price:.2f}",
                    link_url=f"/sourcing?listing={listing_id}",
                )
                matched_fav.matched_listing_ids = [*matched_fav.matched_listing_ids, listing_id]
                matched_fav.last_matched_at = datetime.utcnow()
                db.add(matched_fav)

        # Each listing is an idempotent replacement and commits atomically.
        # A failed sweep can resume/retry without retaining a transaction over
        # the next listing's CPU work or external review request.
        await db.commit()

    # Preserve the previous sweep until all listings have been rebuilt. Only
    # remove stale Phase 2 rows after the full pass succeeds.
    stale_cleanup = text(
        "DELETE FROM gem_radar_scored_listings "
        "WHERE search_run_id = :run_id AND NOT (listing_id = ANY(:listing_ids))"
    ).bindparams(bindparam("listing_ids", type_=ARRAY(String())))
    await db.execute(
        stale_cleanup,
        {"run_id": SEARCH_RUN_ID, "listing_ids": sorted(classified_listing_ids)},
    )
    await db.commit()

    if emit_side_effects:
        await dispatch_pending_component_alert_emails(db)

    return Phase2Result(
        total_cpk_tagged=len(listings),
        classified_count=classified_count,
        unsettled_count=unsettled_count,
        classification_counts=classification_counts,
        review_source_count=review_source_count,
        review_saved_count=review_saved_count,
        coverage_errors=(
            ["Amazon listings are present but no rated review observations were captured"]
            if recent_amazon_count and review_source_count == 0 else []
        ) + (["Review observations were captured but none survived scoring"] if review_source_count and review_saved_count == 0 else []),
    )
