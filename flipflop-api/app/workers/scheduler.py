"""
APScheduler wrapper — manages all swarm cron jobs.
"""
import asyncio
from collections import deque
from datetime import datetime, timezone, timedelta
from time import perf_counter
from typing import Awaitable, Callable
import json
from pathlib import Path
from functools import partial
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from app.config import get_settings
# Cases swarm: feeds PC case data for 3D model sourcing workflow
# Other swarms (flip_opportunities, upgrade_parts, accessories) are handled by FlipFlopXtension
from app.swarms.cases import run_cases_swarm
from app.services.demand_agent import run_demand_agent_cycle
from app.services.playbook_evolution import run_playbook_evolution
from app.services.autonomous_loop import run_autonomous_cycle
from app.services.outcome_capture import capture_outcomes_and_check_retrain
from app.services.retraining_pipeline import run_retraining_if_ready
from app.services.alerts import emit_alert, check_stale_retrain_checkpoint, send_manual_build_activity_digest, send_daily_activity_digest
from app.services.compliant_market_ingestion import run_compliant_market_ingestion
from app.services.benchmark_refresh_job import run_benchmark_refresh
from app.services.ram_watcher import run_ram_watcher
from app.services.price_refresh import run_price_refresh
from app.services.catalogue_service import run_catalogue_pipeline_job, run_catalogue_digest_job
from app.services.catalogue_marketing_copy import run_marketing_copy_maintenance
from app.workers.recreate_cycle import run_deferred_publish_job, run_recreate_cycle_job
from app.workers.manual_build_scheduler import run_deferred_manual_build_publish_job
from app.workers.markdown_event import run_markdown_event_scan_job, run_manual_build_markdown_event_scan_job
from app.workers.offer_poll import run_offer_poll_job, run_send_to_watchers_job
from app.workers.manual_build_lifecycle import (
    run_manual_build_offer_poll_job,
    run_manual_build_send_to_watchers_job,
    run_manual_build_recreate_cycle_job,
)
from app.workers.cross_listing_recreate import run_cross_listing_recreate_job
from app.workers.google_merchant_sync import run_google_merchant_sync_job
from app.workers.delivery_followup import run_delivery_followup_job
from app.workers.warranty_reserve import run_warranty_reserve_job
from app.services.shipment_notifications import retry_pending_dispatch_notifications
from app.services.customer_problem_notifications import retry_pending_customer_problem_notifications
from app.services.parcel2go_notifications import retry_pending_tracking_notifications
from app.workers.message_poll import run_message_poll_job
from app.workers.case_content_sourcing import run_case_content_sourcing
from app.workers.overclockers_gallery import run_overclockers_gallery_sourcing
from app.services.amazon_bestsellers import scrape_amazon_component_bestsellers
from app.services.ai_build_generator import generate_ai_builds
from app.services.email_monitor import EmailMonitor
from app.services.ebay_sales_tracker import get_tracker as get_ebay_sales_tracker
from app.database import get_db
from app.services.growth_social import publish_due_posts
import structlog

log = structlog.get_logger(__name__)
settings = get_settings()

_scheduler: AsyncIOScheduler | None = None
_job_history: dict[str, deque[dict]] = {
    "cases": deque(maxlen=50),
    "commercial_reconciliation": deque(maxlen=50),
    "curated_analytics_retention": deque(maxlen=50),
    "case_content_sourcing": deque(maxlen=50),
    "amazon_case_bestsellers": deque(maxlen=50),
    "amazon_component_bestsellers": deque(maxlen=50),
    "external_demand": deque(maxlen=50),
    "pricing_agent": deque(maxlen=50),
    "extension_batch_agent": deque(maxlen=50),
    "agent_handoff_dispatch": deque(maxlen=50),
    "playbook_evolution": deque(maxlen=50),
    "autonomous": deque(maxlen=50),
    "outcome_capture": deque(maxlen=50),
    "model_retraining": deque(maxlen=50),
    "retrain_checkpoint_watchdog": deque(maxlen=50),
    "compliant_market_ingestion": deque(maxlen=50),
    "benchmark_refresh_daily": deque(maxlen=50),
    "benchmark_refresh_weekly": deque(maxlen=50),
    "price_refresh": deque(maxlen=50),
    "ram_watcher": deque(maxlen=50),
    "catalogue_pipeline": deque(maxlen=50),
    "catalogue_digest": deque(maxlen=50),
    "deferred_publish": deque(maxlen=50),
    "manual_build_deferred_publish": deque(maxlen=50),
    "recreate_cycle": deque(maxlen=50),
    "manual_build_recreate_cycle": deque(maxlen=50),
    "markdown_event_scan": deque(maxlen=50),
    "manual_build_markdown_event_scan": deque(maxlen=50),
    "offer_poll": deque(maxlen=50),
    "manual_build_offer_poll": deque(maxlen=50),
    "send_to_watchers": deque(maxlen=50),
    "manual_build_send_to_watchers": deque(maxlen=50),
    "message_poll": deque(maxlen=50),
    "ai_build_generator": deque(maxlen=50),
    "email_monitor": deque(maxlen=50),
    "ebay_sales_tracker": deque(maxlen=50),
    "channel_sync": deque(maxlen=50),
    "warranty_reserve": deque(maxlen=50),
    "dispatch_notification_retry": deque(maxlen=50),
    "customer_problem_notification_retry": deque(maxlen=50),
    "parcel2go_notification_retry": deque(maxlen=50),
}
_running_jobs: set[str] = set()
_STATE_FILE = Path(__file__).resolve().parents[2] / "data" / "scheduler_state.json"


def _load_state() -> dict:
    try:
        if not _STATE_FILE.exists():
            return {}
        return json.loads(_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    try:
        _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _STATE_FILE.write_text(json.dumps(state, ensure_ascii=True, indent=2), encoding="utf-8")
    except Exception as exc:
        # Best-effort persistence only; scheduler should still run if this fails.
        log.warning("scheduler.state_save_failed", error=str(exc))


def _mark_success(job_id: str, finished_at: datetime) -> None:
    state = _load_state()
    state[job_id] = {"last_success_at": finished_at.isoformat()}
    _save_state(state)


def _next_run_for(job_id: str, interval_minutes: int, now: datetime) -> datetime:
    """
    Return next run time for a periodic job.
    If the last successful run was recent (inside interval), delay startup run
    so we don't rescan immediately after backend restart.
    """
    state = _load_state()
    rec = state.get(job_id) if isinstance(state, dict) else None
    if not isinstance(rec, dict):
        return now
    ts = rec.get("last_success_at")
    if not isinstance(ts, str):
        return now
    try:
        last_success = datetime.fromisoformat(ts)
        if last_success.tzinfo is None:
            last_success = last_success.replace(tzinfo=timezone.utc)
        elapsed = now - last_success.astimezone(timezone.utc)
        interval = timedelta(minutes=max(1, interval_minutes))
        if elapsed < interval:
            return now + (interval - elapsed)
    except Exception:
        return now
    return now


def _last_success_at(job_id: str) -> datetime | None:
    state = _load_state()
    rec = state.get(job_id) if isinstance(state, dict) else None
    if not isinstance(rec, dict):
        return None
    ts = rec.get("last_success_at")
    if not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _is_due(job_id: str, interval_minutes: int) -> bool:
    last = _last_success_at(job_id)
    if last is None:
        return True
    elapsed = datetime.now(timezone.utc) - last
    return elapsed >= timedelta(minutes=max(1, int(interval_minutes)))


def _push_history(job_id: str, status: str, started_at: datetime, finished_at: datetime | None, message: str):
    duration_ms = None
    if finished_at is not None:
        duration_ms = int((finished_at - started_at).total_seconds() * 1000)
    _job_history.setdefault(job_id, deque(maxlen=50)).appendleft(
        {
            "id": f"{job_id}-{int(started_at.timestamp() * 1000)}",
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat() if finished_at else None,
            "status": status,
            "message": message,
            "duration_ms": duration_ms,
        }
    )


async def _run_job_with_history(job_id: str, fn: Callable[[], Awaitable[dict]]) -> dict:
    if job_id in _running_jobs:
        # Job is already running — don't push a new history entry; the existing
        # "running" entry already reflects the true state correctly.
        log.info("job.deduplicated.already_running", job_id=job_id)
        return {"ok": False, "skipped": True, "reason": "already_running"}

    _running_jobs.add(job_id)
    started = datetime.now(timezone.utc)
    t0 = perf_counter()
    _push_history(job_id, "running", started, None, "Job started")
    try:
        result = await fn()
        finished = datetime.now(timezone.utc)
        took_ms = int((perf_counter() - t0) * 1000)
        if job_id == "amazon_component_bestsellers" and isinstance(result, dict) and result.get("ok") is False:
            raise RuntimeError(str(result.get("reason") or result.get("category_results") or "incomplete bestseller coverage"))
        if isinstance(result, dict) and result.get("ok") is False:
            reason = str(result.get("reason") or "not_ready")
            summary = f"Skipped ({reason}, {took_ms}ms)"
            _push_history(job_id, "skipped", started, finished, summary)
        else:
            summary = f"Completed ({took_ms}ms)"
            _push_history(job_id, "success", started, finished, summary)
            _mark_success(job_id, finished)
        return result
    except Exception as exc:
        finished = datetime.now(timezone.utc)
        _push_history(job_id, "failed", started, finished, str(exc))
        try:
            await emit_alert(
                code="job_failed",
                source=job_id,
                severity="critical",
                message=f"Scheduled job '{job_id}' failed: {exc}",
            )
        except Exception as alert_exc:
            log.warning("job.failed.alert_emit_error", job_id=job_id, error=str(alert_exc))
        raise
    finally:
        _running_jobs.discard(job_id)


async def run_email_monitor() -> dict:
    """Wrapper for email monitor job — handles database session creation."""
    if not settings.email_monitor_enabled:
        return {"ok": False, "reason": "email_monitor_disabled"}

    try:
        async for db in get_db():
            monitor = EmailMonitor()
            await monitor.run(db)
        return {"ok": True}
    except Exception as e:
        log.error("email_monitor.run_failed", error=str(e))
        raise


async def run_ebay_sales_tracker() -> dict:
    """Wrapper for the eBay sales poll job — checks every eBay-listed flip
    against eBay's order API and marks it sold when a paid order appears."""
    if not settings.ebay_reselling_enabled:
        return {"ok": False, "reason": "ebay_reselling_disabled"}

    tracker = get_ebay_sales_tracker()
    return await tracker.poll_sales()


async def run_growth_social_publisher() -> dict:
    """Process only due posts that already passed the approval workflow."""
    async for db in get_db():
        result = await publish_due_posts(db)
        return {"ok": True, **result}


async def run_component_manual_discovery() -> dict:
    """Fetch a small batch of newly added Playbook component manuals."""
    from app.services.component_manual_discovery import discover_playbook_component_manuals
    async for db in get_db():
        return await discover_playbook_component_manuals(db, batch_size=3)
    return {"scanned": 0, "attempted": 0, "downloaded": 0}


def get_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler()
    return _scheduler


def start_scheduler():
    scheduler = get_scheduler()

    now = datetime.now(timezone.utc)
    from app.services.log_maintenance import run_log_maintenance_job
    scheduler.add_job(
        _run_job_with_history, trigger=IntervalTrigger(hours=1),
        id="log_maintenance", name="Local log size maintenance",
        kwargs={"job_id": "log_maintenance", "fn": run_log_maintenance_job},
        replace_existing=True, max_instances=1, coalesce=True,
        next_run_time=now + timedelta(minutes=5),
    )
    from app.services.pricing_agent import run_pricing_agent_cycle
    from app.services.extension_batch_agent import run_extension_batch_handoff
    from app.services.autonomous_agent_handoffs import run_pending_agent_handoffs
    scheduler.add_job(
        _run_job_with_history, trigger=IntervalTrigger(hours=6),
        id="component_manual_discovery", name="Playbook component user guides",
        kwargs={"job_id": "component_manual_discovery", "fn": run_component_manual_discovery},
        replace_existing=True, max_instances=1, coalesce=True,
        next_run_time=now + timedelta(minutes=3),
    )
    if settings.commercial_reconciliation_enabled:
        from app.services.playbook_service import (run_scheduled_playbook_refresh,
            run_pending_scheduled_playbook_rebuild)
        scheduler.add_job(
            _run_job_with_history, trigger=IntervalTrigger(hours=1),
            id='playbook_catalogue_refresh', name='Catalogue-owned Playbook proposals',
            kwargs={'job_id':'playbook_catalogue_refresh','fn':run_scheduled_playbook_refresh},
            replace_existing=True, max_instances=1, coalesce=True,
            next_run_time=now + timedelta(minutes=2),
        )
        # Exact product-page evidence (price, stock, delivery estimate) must be
        # under 24 hours old. Capture it twice a day on its own schedule so it
        # never waits behind a Playbook rebuild.
        from app.services.playbook_product_capture import run_scheduled_evidence_capture
        scheduler.add_job(
            _run_job_with_history, trigger=CronTrigger(hour='6,18', minute=15),
            id='playbook_evidence_capture', name='Twice-daily exact supplier evidence capture',
            kwargs={'job_id':'playbook_evidence_capture','fn':run_scheduled_evidence_capture},
            replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=3600,
        )
        from app.services.commercial_reconciliation import run_commercial_reconciliation
        scheduler.add_job(
            _run_job_with_history, trigger=IntervalTrigger(hours=1),
            id='commercial_reconciliation', name='Commercial evidence reconciliation',
            kwargs={'job_id':'commercial_reconciliation','fn':run_commercial_reconciliation},
            replace_existing=True, max_instances=1, coalesce=True,
            next_run_time=now + timedelta(minutes=1),
        )
        scheduler.add_job(
            _run_job_with_history, trigger=IntervalTrigger(minutes=1),
            id='playbook_rebuild_queue', name='Changed-fact Playbook rebuild queue',
            kwargs={'job_id':'playbook_rebuild_queue','fn':run_pending_scheduled_playbook_rebuild},
            replace_existing=True, max_instances=1, coalesce=True,
            next_run_time=now + timedelta(seconds=30),
        )
        from app.services.playbook_compatibility_worker import run_pending_playbook_compatibility_reviews
        scheduler.add_job(
            _run_job_with_history, trigger=IntervalTrigger(minutes=1),
            id='playbook_compatibility_reviews', name='Pending Playbook compatibility reviews',
            kwargs={'job_id':'playbook_compatibility_reviews','fn':run_pending_playbook_compatibility_reviews},
            replace_existing=True, max_instances=1, coalesce=True,
            next_run_time=now + timedelta(seconds=45),
        )
        from app.services.playbook_compatibility_worker import run_pending_workshop_reviews
        scheduler.add_job(
            _run_job_with_history, trigger=IntervalTrigger(minutes=1),
            id='playbook_workshop_reviews', name='Playbook workshop compatibility reviews',
            kwargs={'job_id':'playbook_workshop_reviews','fn':run_pending_workshop_reviews},
            replace_existing=True, max_instances=1, coalesce=True,
            next_run_time=now + timedelta(seconds=55),
        )
    from app.services.playbook_mvp import audit_live_playbook_availability
    async def run_playbook_availability_watchdog():
        from sqlalchemy import select
        from app.models.playbook import Playbook
        async for db in get_db():
            parents = {row.name: row for row in (await db.execute(select(Playbook))).scalars().all()}
            return await audit_live_playbook_availability(db, parents)
        return {'ok': True, 'checked': 0, 'paused': []}
    scheduler.add_job(
        _run_job_with_history, trigger=IntervalTrigger(minutes=2),
        id='playbook_availability_watchdog', name='Fail-closed live Playbook inventory audit',
        kwargs={'job_id': 'playbook_availability_watchdog', 'fn': run_playbook_availability_watchdog},
        replace_existing=True, max_instances=1, coalesce=True,
        next_run_time=now + timedelta(seconds=20),
    )
    # DISABLED: Backend scraper swarms replaced by FlipFlopXtension
    # flip_next = _next_run_for("flip_opportunities", settings.flip_scan_interval_minutes, now)
    # upgrade_start = now
    # cases_start = now
    # accessories_start = now
    # Keep startup deterministic: external_demand + playbook_evolution are handled
    # by run_startup_bootstrap(). Delay their scheduled cron jobs (and other hourly
    # analysis jobs) to avoid duplicate/overlapping execution at app boot.
    external_demand_start = now + timedelta(hours=1)
    playbook_evolution_start = now + timedelta(hours=1)
    autonomous_start = now + timedelta(hours=1)
    outcome_capture_start = now + timedelta(hours=1)
    model_retraining_start = now + timedelta(hours=1)
    retrain_watchdog_start = now + timedelta(hours=1)
    compliant_ingestion_start = now + timedelta(hours=1)

    # DISABLED: Scraping is handled entirely by FlipFlopXtension (browser extension).
    # Backend swarms are legacy code — data sourcing was moved to the extension.
    # Keeping these disabled to avoid duplicate scraping.
    # Uncomment below if you want to re-enable backend-side scraping.

    # scheduler.add_job(
    #     _run_job_with_history,
    #     trigger=IntervalTrigger(minutes=settings.flip_scan_interval_minutes),
    #     id="flip_opportunities",
    #     name="Flip Opportunities Swarm",
    #     kwargs={"job_id": "flip_opportunities", "fn": partial(run_flip_opportunities_swarm, "main")},
    #     replace_existing=True,
    #     max_instances=1,
    #     next_run_time=flip_next,
    # )
    #
    # scheduler.add_job(
    #     _run_job_with_history,
    #     trigger=IntervalTrigger(minutes=settings.flip_scan_interval_minutes),
    #     id="upgrade_parts",
    #     name="Upgrade Parts Swarm",
    #     kwargs={"job_id": "upgrade_parts", "fn": partial(run_upgrade_parts_swarm, "main")},
    #     replace_existing=True,
    #     max_instances=1,
    #     next_run_time=upgrade_start,
    # )
    #
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=24),
        id="cases",
        name="Cases Catalogue Swarm",
        kwargs={"job_id": "cases", "fn": partial(run_cases_swarm, "main")},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(hours=24),  # Run 24 hours from now, not immediately
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=settings.case_content_sourcing_interval_minutes),
        id="case_content_sourcing",
        name="Case Photo & YouTube Full Queue",
        kwargs={"job_id": "case_content_sourcing", "fn": run_case_content_sourcing},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(seconds=20),
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=30),
        id="overclockers_gallery_sourcing",
        name="Overclockers Product Galleries",
        kwargs={"job_id": "overclockers_gallery_sourcing", "fn": run_overclockers_gallery_sourcing},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(seconds=30),
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=settings.amazon_case_bestsellers_interval_hours),
        id="amazon_component_bestsellers",
        name="Amazon Component Best Sellers",
        kwargs={"job_id": "amazon_component_bestsellers", "fn": scrape_amazon_component_bestsellers},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(minutes=2),
    )
    #
    # scheduler.add_job(
    #     _run_job_with_history,
    #     trigger=IntervalTrigger(minutes=settings.flip_scan_interval_minutes),
    #     id="accessories",
    #     name="Accessories Swarm",
    #     kwargs={"job_id": "accessories", "fn": partial(run_accessories_swarm, "main")},
    #     replace_existing=True,
    #     max_instances=1,
    #     next_run_time=accessories_start,
    # )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=1),
        id="external_demand",
        name="External Demand Signals",
        kwargs={"job_id": "external_demand", "fn": run_demand_agent_cycle},
        replace_existing=True,
        max_instances=1,
        next_run_time=external_demand_start,
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(days=1),
        id="pricing_agent",
        name="Autonomous component pricing evidence",
        kwargs={"job_id": "pricing_agent", "fn": run_pricing_agent_cycle},
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        next_run_time=now + timedelta(minutes=4),
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=5),
        id="extension_batch_agent",
        name="Debounced Extension batch Playbook handoff",
        kwargs={"job_id": "extension_batch_agent", "fn": run_extension_batch_handoff},
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        next_run_time=now + timedelta(minutes=6),
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=1),
        id="agent_handoff_dispatch",
        name="Retry durable autonomous agent handoffs",
        kwargs={"job_id": "agent_handoff_dispatch", "fn": run_pending_agent_handoffs},
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        next_run_time=now + timedelta(minutes=2),
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=1),
        id="playbook_evolution",
        name="Playbook Evolution",
        kwargs={"job_id": "playbook_evolution", "fn": run_playbook_evolution},
        replace_existing=True,
        max_instances=1,
        next_run_time=playbook_evolution_start,
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=1),
        id="autonomous",
        name="Autonomous",
        kwargs={"job_id": "autonomous", "fn": run_autonomous_cycle},
        replace_existing=True,
        max_instances=1,
        next_run_time=autonomous_start,
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=1),
        id="outcome_capture",
        name="Outcome Capture",
        kwargs={"job_id": "outcome_capture", "fn": capture_outcomes_and_check_retrain},
        replace_existing=True,
        max_instances=1,
        next_run_time=outcome_capture_start,
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=1),
        id="model_retraining",
        name="Model Retraining",
        kwargs={"job_id": "model_retraining", "fn": run_retraining_if_ready},
        replace_existing=True,
        max_instances=1,
        next_run_time=model_retraining_start,
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=1),
        id="retrain_checkpoint_watchdog",
        name="Retrain Checkpoint Watchdog",
        kwargs={"job_id": "retrain_checkpoint_watchdog", "fn": check_stale_retrain_checkpoint},
        replace_existing=True,
        max_instances=1,
        next_run_time=retrain_watchdog_start,
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=1),
        id="compliant_market_ingestion",
        name="Compliant Market Ingestion",
        kwargs={"job_id": "compliant_market_ingestion", "fn": run_compliant_market_ingestion},
        replace_existing=True,
        max_instances=1,
        next_run_time=compliant_ingestion_start,
    )

    benchmark_daily_start = now + timedelta(hours=2)
    benchmark_weekly_start = now + timedelta(hours=3)
    price_refresh_start = now + timedelta(minutes=5)  # first run shortly after startup

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=24),
        id="benchmark_refresh_daily",
        name="Benchmark Refresh (Daily)",
        kwargs={"job_id": "benchmark_refresh_daily", "fn": partial(run_benchmark_refresh, "daily")},
        replace_existing=True,
        max_instances=1,
        next_run_time=benchmark_daily_start,
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(days=7),
        id="benchmark_refresh_weekly",
        name="Benchmark Refresh (Weekly)",
        kwargs={"job_id": "benchmark_refresh_weekly", "fn": partial(run_benchmark_refresh, "weekly")},
        replace_existing=True,
        max_instances=1,
        next_run_time=benchmark_weekly_start,
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=24),
        id="price_refresh",
        name="Component Price Refresh (eBay UK Sold)",
        kwargs={"job_id": "price_refresh", "fn": run_price_refresh},
        replace_existing=True,
        max_instances=1,
        next_run_time=price_refresh_start,
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=15),
        id="ram_watcher",
        name="RAM Price Watcher",
        kwargs={"job_id": "ram_watcher", "fn": run_ram_watcher},
        replace_existing=True,
        max_instances=1,
        next_run_time=now,
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=1),
        id="catalogue_pipeline",
        name="Catalogue Pipeline (auto-publish, freshness, prices)",
        kwargs={"job_id": "catalogue_pipeline", "fn": run_catalogue_pipeline_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(hours=1),
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger="cron",
        hour=8,
        minute=0,
        id="catalogue_digest",
        name="Catalogue Review Digest",
        kwargs={"job_id": "catalogue_digest", "fn": run_catalogue_digest_job},
        replace_existing=True,
        max_instances=1,
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger="cron",
        hour=8,
        minute=5,
        timezone="Europe/London",
        id="manual_build_activity_digest",
        name="Manual Build Sales and Refund Activity Digest",
        kwargs={"job_id": "manual_build_activity_digest", "fn": send_manual_build_activity_digest},
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger="cron",
        hour=8,
        minute=10,
        timezone="Europe/London",
        id="daily_urgent_activity_digest",
        name="Daily urgent activity digest",
        kwargs={"job_id": "daily_urgent_activity_digest", "fn": send_daily_activity_digest},
        replace_existing=True,
        max_instances=1,
    )

    # Playbook rows 1, 2, 3, 5, 6, 9, 36, 46 — freshness/recreate cycle
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=15),
        id="deferred_publish",
        name="Deferred Listing Publish",
        kwargs={"job_id": "deferred_publish", "fn": run_deferred_publish_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now,
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=15),
        id="manual_build_deferred_publish",
        name="Manual Build Deferred Listing Publish",
        kwargs={"job_id": "manual_build_deferred_publish", "fn": run_deferred_manual_build_publish_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now,
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=1),
        id="recreate_cycle",
        name="Relist/Recreate Cycle",
        kwargs={"job_id": "recreate_cycle", "fn": run_recreate_cycle_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now,
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=24),
        id="markdown_event_scan",
        name="Markdown Event Candidate Scan",
        kwargs={"job_id": "markdown_event_scan", "fn": run_markdown_event_scan_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(hours=4),
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=1),
        id="manual_build_recreate_cycle",
        name="Manual Build Relist/Recreate Cycle",
        kwargs={"job_id": "manual_build_recreate_cycle", "fn": run_manual_build_recreate_cycle_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now,
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=5),
        id="cross_listing_recreate",
        name="Cross-listing End & Recreate",
        kwargs={"job_id": "cross_listing_recreate", "fn": run_cross_listing_recreate_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(seconds=30),
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=2),
        id="google_merchant_sync",
        name="Google Merchant inventory reconciliation",
        kwargs={"job_id": "google_merchant_sync", "fn": run_google_merchant_sync_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(seconds=60),
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=5),
        id="delivery_followup",
        name="Post-delivery Customer Follow-up",
        kwargs={"job_id": "delivery_followup", "fn": run_delivery_followup_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(seconds=45),
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=24),
        id="warranty_reserve",
        name="Warranty Reserve Expiry Review",
        kwargs={"job_id": "warranty_reserve", "fn": run_warranty_reserve_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(minutes=10),
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=24),
        id="manual_build_markdown_event_scan",
        name="Manual Build Markdown Event Candidate Scan",
        kwargs={"job_id": "manual_build_markdown_event_scan", "fn": run_manual_build_markdown_event_scan_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(hours=4),
    )

    # Playbook rows 8, 21, 45, 47 — offer/message polling. Every job here
    # no-ops (logged, cheap) until an eBay refresh token is configured.
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=30),
        id="offer_poll",
        name="Best-Offer Poll",
        kwargs={"job_id": "offer_poll", "fn": run_offer_poll_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now,
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=12),
        id="send_to_watchers",
        name="Send Offers to Watchers",
        kwargs={"job_id": "send_to_watchers", "fn": run_send_to_watchers_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now,
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=30),
        id="manual_build_offer_poll",
        name="Manual Build Best-Offer Poll",
        kwargs={"job_id": "manual_build_offer_poll", "fn": run_manual_build_offer_poll_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now,
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=12),
        id="manual_build_send_to_watchers",
        name="Manual Build Send Offers to Watchers",
        kwargs={"job_id": "manual_build_send_to_watchers", "fn": run_manual_build_send_to_watchers_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now,
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=30),
        id="message_poll",
        name="Buyer Message Response-Time Alert",
        kwargs={"job_id": "message_poll", "fn": run_message_poll_job},
        replace_existing=True,
        max_instances=1,
        next_run_time=now,
    )
    scheduler.add_job(
        _run_job_with_history,
        # Tied to the same configured refresh period as the sourcing swarms
        # (settings.flip_scan_interval_minutes) rather than a fixed interval,
        # so tightening/loosening that one setting also speeds up/slows down
        # how often new AI builds get generated.
        trigger=IntervalTrigger(minutes=settings.flip_scan_interval_minutes),
        id="ai_build_generator",
        name="AI-Generated Builds (Gem/Super Gem combos, eBay-validated)",
        kwargs={"job_id": "ai_build_generator", "fn": generate_ai_builds},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(minutes=10),
    )

    if settings.email_monitor_enabled:
        scheduler.add_job(
            _run_job_with_history,
            trigger=IntervalTrigger(minutes=5),
            id="email_monitor",
            name="Email Monitor (receipts + sales)",
            kwargs={"job_id": "email_monitor", "fn": run_email_monitor},
            replace_existing=True,
            max_instances=1,
            next_run_time=now + timedelta(minutes=1),
        )

    from app.workers.channel_sync import run_channel_sync_job
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=5),
        id="channel_sync",
        name="Cross-channel listing reconciliation",
        kwargs={"job_id": "channel_sync", "fn": run_channel_sync_job},
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        next_run_time=now + timedelta(minutes=1),
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=2),
        id="catalogue_marketing_copy",
        name="Catalogue product guides and upgrade descriptions",
        kwargs={"job_id": "catalogue_marketing_copy", "fn": run_marketing_copy_maintenance},
        replace_existing=True, max_instances=1, coalesce=True,
        next_run_time=now + timedelta(seconds=30),
    )
    from app.services.growth_social import run_curated_analytics_retention
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(hours=24),
        id="curated_analytics_retention",
        name="Delete expired consented Playbook journey analytics",
        kwargs={"job_id": "curated_analytics_retention", "fn": run_curated_analytics_retention},
        replace_existing=True, max_instances=1, coalesce=True,
        next_run_time=now + timedelta(hours=24),
    )
    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=1),
        id="growth_social_publisher",
        name="Growth Engine Social Publisher",
        kwargs={"job_id": "growth_social_publisher", "fn": run_growth_social_publisher},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(minutes=1),
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=5),
        id="dispatch_notification_retry",
        name="Retry direct-storefront dispatch notifications",
        kwargs={"job_id": "dispatch_notification_retry", "fn": retry_pending_dispatch_notifications},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(minutes=5),
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=5),
        id="customer_problem_notification_retry",
        name="Retry direct customer aftercare notifications",
        kwargs={"job_id": "customer_problem_notification_retry", "fn": retry_pending_customer_problem_notifications},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(minutes=5),
    )

    scheduler.add_job(
        _run_job_with_history,
        trigger=IntervalTrigger(minutes=5),
        id="parcel2go_notification_retry",
        name="Retry direct-customer courier tracking notifications",
        kwargs={"job_id": "parcel2go_notification_retry", "fn": retry_pending_tracking_notifications},
        replace_existing=True,
        max_instances=1,
        next_run_time=now + timedelta(minutes=5),
    )

    if settings.ebay_reselling_enabled:
        scheduler.add_job(
            _run_job_with_history,
            trigger=IntervalTrigger(minutes=5),
            id="ebay_sales_tracker",
            name="eBay Sales Tracker (order API poll)",
            kwargs={"job_id": "ebay_sales_tracker", "fn": run_ebay_sales_tracker},
            replace_existing=True,
            max_instances=1,
            next_run_time=now + timedelta(minutes=2),
        )

    scheduler.start()
    log.info("scheduler.started", jobs=len(scheduler.get_jobs()))


async def run_startup_bootstrap() -> dict:
    """
    One-shot startup bootstrap (data sourcing disabled — handled by FlipFlopXtension):
      1) Skip flip opportunities scraper (backend swarms disabled, extension handles sourcing)
      2) Pull external demand (lightweight)
      3) Run playbook evolution
    Swarms run sequentially to avoid database locks.
    """
    log.info("startup_bootstrap.start")

    # DISABLED: Flip opportunities scraper replaced by FlipFlopXtension
    # flip_opp = None
    # try:
    #     flip_opp = await _run_job_with_history("flip_opportunities", partial(run_flip_opportunities_swarm, "startup"))
    #     log.info("startup_bootstrap.flip_opportunities_done", status=flip_opp.get("ok"), listings=flip_opp.get("listings_found", 0))
    # except Exception as e:
    #     log.error("startup_bootstrap.flip_opportunities_failed", error=str(e))
    #     flip_opp = {"ok": False, "error": str(e)}

    # Wait before next job to ensure database is unlocked
    # await asyncio.sleep(2)
    flip_opp = None

    demand = None
    try:
        demand = await _run_job_with_history("external_demand", run_demand_agent_cycle)
        log.info("startup_bootstrap.external_demand_done", status=demand.get("ok"))
    except Exception as e:
        log.error("startup_bootstrap.external_demand_failed", error=str(e))
        demand = {"ok": False, "error": str(e)}

    evolution = None
    try:
        evolution = await _run_job_with_history("playbook_evolution", run_playbook_evolution)
        log.info("startup_bootstrap.playbook_evolution_done", status=evolution.get("ok"))
    except Exception as e:
        log.error("startup_bootstrap.playbook_evolution_failed", error=str(e))
        evolution = {"ok": False, "error": str(e)}

    out = {
        "ok": True,
        "steps": {
            "flip_opportunities": flip_opp,
            "external_demand": demand,
            "playbook_evolution": evolution
        }
    }
    log.info("startup_bootstrap.done", summary=out)
    return out


def stop_scheduler():
    scheduler = get_scheduler()
    if scheduler.running:
        scheduler.shutdown()
        log.info("scheduler.stopped")


async def trigger_swarm(swarm_id: str) -> dict:
    """Manually trigger a swarm by ID."""
    # Cases swarm re-enabled (uses direct httpx method)
    # flip_opportunities, upgrade_parts, accessories still disabled
    if swarm_id in ("flip_opportunities", "upgrade_parts", "accessories"):
        return {"ok": False, "reason": "Backend scrapers disabled — data sourcing handled by FlipFlopXtension"}
    if swarm_id == "cases":
        return await _run_job_with_history("cases", partial(run_cases_swarm, "main"))
    if swarm_id == "case_content_sourcing":
        return await _run_job_with_history("case_content_sourcing", run_case_content_sourcing)
    if swarm_id in ("amazon_case_bestsellers", "amazon_component_bestsellers"):
        return await _run_job_with_history("amazon_component_bestsellers", scrape_amazon_component_bestsellers)
    if swarm_id == "external_demand":
        return await _run_job_with_history("external_demand", run_demand_agent_cycle)
    if swarm_id == "playbook_evolution":
        return await _run_job_with_history("playbook_evolution", run_playbook_evolution)
    if swarm_id == "autonomous":
        return await _run_job_with_history("autonomous", run_autonomous_cycle)
    if swarm_id == "outcome_capture":
        return await _run_job_with_history("outcome_capture", capture_outcomes_and_check_retrain)
    if swarm_id == "model_retraining":
        return await _run_job_with_history("model_retraining", run_retraining_if_ready)
    if swarm_id == "compliant_market_ingestion":
        return await _run_job_with_history("compliant_market_ingestion", run_compliant_market_ingestion)
    if swarm_id == "benchmark_refresh_daily":
        return await _run_job_with_history("benchmark_refresh_daily", partial(run_benchmark_refresh, "daily"))
    if swarm_id == "benchmark_refresh_weekly":
        return await _run_job_with_history("benchmark_refresh_weekly", partial(run_benchmark_refresh, "weekly"))
    if swarm_id == "price_refresh":
        return await _run_job_with_history("price_refresh", run_price_refresh)
    if swarm_id == "ram_watcher":
        return await _run_job_with_history("ram_watcher", run_ram_watcher)
    if swarm_id == "catalogue_pipeline":
        return await _run_job_with_history("catalogue_pipeline", run_catalogue_pipeline_job)
    if swarm_id == "catalogue_digest":
        return await _run_job_with_history("catalogue_digest", run_catalogue_digest_job)
    if swarm_id == "ai_build_generator":
        return await _run_job_with_history("ai_build_generator", generate_ai_builds)
    raise ValueError(f"Unknown swarm: {swarm_id!r}")


def get_swarm_status() -> list[dict]:
    scheduler = get_scheduler()
    return [
        {
            "id": job.id,
            "name": job.name,
            "next_run": job.next_run_time.isoformat() if job.next_run_time else None,
            "running": scheduler.running,
        }
        for job in scheduler.get_jobs()
    ]


def set_job_enabled(job_id: str, enabled: bool) -> bool:
    scheduler = get_scheduler()
    if enabled:
        scheduler.resume_job(job_id)
    else:
        scheduler.pause_job(job_id)
    return True


def list_job_runs(job_id: str) -> list[dict]:
    return list(_job_history.get(job_id, []))
