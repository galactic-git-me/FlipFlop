"""Catalogue-owned Playbook offers: assemble, cost, check and propose centrally.

The service never treats a bestseller rank as stock or an unknown measurement
as compatible. Proposals retain source links; approval accepts their revision,
not operator-entered numbers.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
import hashlib
import json
import re
from urllib.parse import urlsplit
from uuid import uuid4
from sqlalchemy import bindparam, select, text
from fastapi import HTTPException
from app.models.catalogue import CatalogueVariant, PlaybookSlot, CaseCatalogue
from app.models.configurator import ConfiguratorCatalogueVisibility
from app.models.curated_build_segment import CuratedBuildSegment
from app.models.listing import Listing
from app.models.motherboard_spec import MotherboardSpec
from app.models.playbook import Playbook, PlaybookProposal
from app.models.order import Order, OrderStatus
from app.models.growth import AnalyticsEvent
from app.models.playbook_refresh_run import PlaybookRefreshRun
from app.models.app_settings import AppSettings
from app.services.curated_build_policy import definitions
from app.services.commercial_readiness import fingerprint, source_preview, source_preview_many
from app.services.commercial_pilot_policy import APPROVED_TIER_FLOORS
from app.services.commercial_pilot_policy import DELIVERY_CEILINGS, BUILD_WORKING_DAYS, COURIER_WORKING_DAYS, SUPPLIER_ARRIVAL_WINDOW
from app.services.studio_fit import engineering_specs, evaluate_playbook_fit as evaluate_fit

from app.services.playbook_mvp import mvp_enabled, mvp_mode, prepare_candidates, publication_limit_reason, commercial_revision_payload
from app.services.compatibility_engine import _infer_cpu_socket, _extract_ram_type
from app.services.benchmark_normaliser import normalise_cpu, normalise_gpu
from app.services.bestseller_catalogue_sync import HARDWARE_ROLES, sync_bestseller_catalogues, amazon_asin
from app.services.amazon_bestsellers import bestseller_item_matches_category


def _evaluate_playbook_fit(parts, case, *, gpu_required=True):
    return evaluate_fit(parts, case, gpu_required=gpu_required)


def _case_fit_blocked(checks):
    """A proven board/PSU mismatch, or an unverified board fit, rejects a case."""
    return any(
        (check.get('code') in {'BOARD_FIT', 'PSU_FORMAT', 'PSU_LENGTH'} and check.get('severity') == 'error')
        or (check.get('code') == 'BOARD_FIT' and check.get('severity') == 'unknown')
        for check in checks)


MODES=('fast_track','standard','flexible')
SOURCE='catalogue_playbook_service_v1'

PLAYBOOK_REFRESH_HEARTBEAT_SECONDS=15
PLAYBOOK_REFRESH_STALE_AFTER=timedelta(minutes=5)
PLAYBOOK_PROPOSAL_REBUILD_TIMEOUT_SECONDS=600
PLAYBOOK_SCRAPE_QUIET_SECONDS=45
PLAYBOOK_SCRAPE_WAIT_SECONDS=10
PLAYBOOK_SCRAPE_MAX_WAIT_SECONDS=7200


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _lock_playbook_mutations(db):
    """Serialize proposal writes without contending with catalogue CPK writers."""
    await db.execute(text('SELECT pg_advisory_xact_lock(61311, 13)'))


def _playbook_refresh_run_payload(row):
    return {'job_id':row.job_id,'mode':row.mode,'status':row.status,'phase':row.phase,
        'started_at':row.started_at.replace(tzinfo=timezone.utc).isoformat(),
        'completed_at':row.completed_at.replace(tzinfo=timezone.utc).isoformat() if row.completed_at else None,
        'error':row.error,'result':row.result}


async def start_playbook_refresh_job(db,actor_id,mode='refresh'):
    """Persist the job before returning so API reloads cannot erase its status."""
    await db.execute(text('SELECT pg_advisory_xact_lock(61311, 2)'))
    if mode=='refresh':
        rebuild=(await db.execute(select(PlaybookRefreshRun).where(
            PlaybookRefreshRun.actor_id==0,PlaybookRefreshRun.mode=='rebuild',
            PlaybookRefreshRun.status=='queued'
        ).order_by(PlaybookRefreshRun.started_at.asc()).limit(1))).scalar_one_or_none()
        if rebuild:
            payload=_playbook_refresh_run_payload(rebuild)
            await db.rollback()
            return {**payload,'started':False,'reason':'prioritized_rebuild_pending'}
    active=(await db.execute(select(PlaybookRefreshRun).where(
        PlaybookRefreshRun.status.in_(('queued','running'))
    ).order_by(PlaybookRefreshRun.started_at.desc()).limit(1).with_for_update())).scalar_one_or_none()
    now=_utcnow()
    if active:
        last_progress=active.heartbeat_at or active.started_at
        if now-last_progress<=PLAYBOOK_REFRESH_STALE_AFTER:
            payload=_playbook_refresh_run_payload(active)
            await db.rollback()
            return {**payload,'started':False}
        active.status='interrupted'
        active.phase='Interrupted after the queued job stopped progressing'
        active.completed_at=now
        active.error='The Playbook job remained queued or running without a heartbeat.'
        await db.flush()
    row=PlaybookRefreshRun(job_id=str(uuid4()),actor_id=actor_id,mode=mode,status='queued',
        phase='Queued proposal rebuild' if mode=='rebuild' else 'Queued source refresh',
        started_at=now,heartbeat_at=now)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {**_playbook_refresh_run_payload(row),'started':True,'actor_id':actor_id}


async def list_active_playbook_refresh_jobs(db, *, limit: int, offset: int):
    result = await db.execute(
        select(PlaybookRefreshRun)
        .where(PlaybookRefreshRun.status.in_(('queued', 'running')))
        .order_by(PlaybookRefreshRun.started_at.desc(), PlaybookRefreshRun.job_id)
        .offset(offset)
        .limit(limit + 1)
    )
    rows = result.scalars().all()
    now = _utcnow()
    jobs = []
    for row in rows[:limit]:
        last_progress = row.heartbeat_at or row.started_at
        jobs.append({
            'job_id': row.job_id,
            'mode': row.mode,
            'status': row.status,
            'heartbeat_at': last_progress.replace(tzinfo=timezone.utc).isoformat(),
            'progress_stale': now - last_progress > PLAYBOOK_REFRESH_STALE_AFTER,
        })
    return {'jobs': jobs, 'next_offset': offset + limit if len(rows) > limit else None}


async def playbook_refresh_job_status(db,job_id):
    row=await db.get(PlaybookRefreshRun,job_id)
    if row is None:
        raise HTTPException(
            404,
            'Playbook refresh job not found. Use GET '
            '/api/commerce-intelligence/playbook-service/refresh/jobs/active '
            'to find the full ID of an active refresh or rebuild.',
        )
    payload=_playbook_refresh_run_payload(row)
    last_progress=row.heartbeat_at or row.started_at
    payload['progress_stale']=bool(row.status in {'queued','running'}
        and _utcnow()-last_progress>PLAYBOOK_REFRESH_STALE_AFTER)
    return payload


async def _update_playbook_refresh_run(job_id,**changes):
    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        row=await db.get(PlaybookRefreshRun,job_id)
        if row is None:
            return
        for key,value in changes.items():
            setattr(row,key,value)
        await db.commit()


async def run_playbook_refresh_job(job_id,actor_id):
    import asyncio
    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        await db.execute(text('SELECT pg_advisory_xact_lock(61311, 4)'))
        row=await db.get(PlaybookRefreshRun,job_id)
        if row is None or row.status!='queued' or row.actor_id!=actor_id:
            return
        mode=row.mode
        phase_state={'phase':'Rebuilding proposals from captured catalogue facts' if mode=='rebuild'
            else 'Collecting Amazon hardware demand and selected Gamers Outlet software offers'}
        row.status='running';row.phase=phase_state['phase'];row.heartbeat_at=_utcnow()
        await db.commit()

    async def heartbeat():
        while True:
            await asyncio.sleep(PLAYBOOK_REFRESH_HEARTBEAT_SECONDS)
            await _update_playbook_refresh_run(job_id,phase=phase_state['phase'],heartbeat_at=_utcnow())

    job_task=asyncio.current_task()
    heartbeat_task=asyncio.create_task(heartbeat())
    try:
        progress=lambda phase: phase_state.update(phase=phase)
        result=(await run_playbook_rebuild(actor_id,progress=progress) if mode=='rebuild'
                else await run_playbook_refresh(actor_id,progress=progress))
        await _update_playbook_refresh_run(job_id,status='succeeded',phase='Playbook proposals refreshed',
            heartbeat_at=_utcnow(),completed_at=_utcnow(),result=result,error=None)
    except Exception as error:
        await _update_playbook_refresh_run(job_id,status='failed',phase='Playbook refresh failed',
            heartbeat_at=_utcnow(),completed_at=_utcnow(),error=f'{type(error).__name__}: {error}')
    except asyncio.CancelledError:
        if mode!='refresh':
            raise
        await _update_playbook_refresh_run(job_id,status='interrupted',
            phase='Source refresh preempted for a prioritized Playbook rebuild',
            heartbeat_at=_utcnow(),completed_at=_utcnow(),
            error='A queued proposal rebuild took priority over source collection.')
        await run_pending_scheduled_playbook_rebuild()
    finally:
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass


async def run_scheduled_playbook_refresh():
    """Run the hourly catalogue refresh with the same durable status as admin runs."""
    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        job=await start_playbook_refresh_job(db,actor_id=0,mode='refresh')
    if not job.get('started'):
        return {'ok':True,'skipped':True,'reason':'another Playbook refresh is active',
            'job_id':job.get('job_id')}
    await run_playbook_refresh_job(job['job_id'],actor_id=0)
    async with AsyncSessionLocal() as db:
        result=await playbook_refresh_job_status(db,job['job_id'])
    return {'ok':result['status']=='succeeded','job_id':job['job_id'],
        'status':result['status'],'phase':result['phase'],'error':result['error'],
        'cells':(result.get('result') or {}).get('cells',0)}


async def enqueue_scheduled_playbook_rebuild(reason):
    """Coalesce changed commercial facts into a durable, automatic rebuild."""
    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        await db.execute(text('SELECT pg_advisory_xact_lock(61311, 2)'))
        queued=(await db.execute(select(PlaybookRefreshRun).where(
            PlaybookRefreshRun.actor_id==0,PlaybookRefreshRun.mode=='rebuild',
            PlaybookRefreshRun.status=='queued'
        ).order_by(PlaybookRefreshRun.started_at.desc()).limit(1).with_for_update())).scalar_one_or_none()
        if queued:
            result=_playbook_refresh_run_payload(queued)
            await db.rollback()
            return {**result,'started':False,'coalesced':True}
        now=_utcnow()
        row=PlaybookRefreshRun(job_id=str(uuid4()),actor_id=0,mode='rebuild',status='queued',
            phase=f'Queued automatic rebuild: {reason}',started_at=now,heartbeat_at=now)
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return {**_playbook_refresh_run_payload(row),'started':True,'actor_id':0}


async def run_pending_scheduled_playbook_rebuild():
    """Run a queued rebuild, recovering a scheduled run that lost its heartbeat."""
    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        queued=(await db.execute(select(PlaybookRefreshRun).where(
            PlaybookRefreshRun.actor_id==0,PlaybookRefreshRun.mode=='rebuild',
            PlaybookRefreshRun.status=='queued'
        ).order_by(PlaybookRefreshRun.started_at.asc()).limit(1))).scalar_one_or_none()
        if queued is None:
            stale_run=(await db.execute(select(PlaybookRefreshRun).where(
                PlaybookRefreshRun.actor_id==0,PlaybookRefreshRun.mode=='rebuild',
                PlaybookRefreshRun.status=='running'
            ).order_by(PlaybookRefreshRun.started_at.desc()).limit(1).with_for_update())).scalar_one_or_none()
            now=_utcnow()
            last_progress=(stale_run.heartbeat_at or stale_run.started_at) if stale_run else None
            if stale_run is None or now-last_progress<=PLAYBOOK_REFRESH_STALE_AFTER:
                return {'ok':True,'skipped':True,'reason':'no_pending_rebuild'}
            stale_run.status='interrupted'
            stale_run.phase='Interrupted after the scheduled rebuild stopped progressing'
            stale_run.completed_at=now
            stale_run.error='The scheduled Playbook rebuild remained running without a heartbeat.'
            queued=PlaybookRefreshRun(job_id=str(uuid4()),actor_id=0,mode='rebuild',status='queued',
                phase=f'Requeued after stale scheduled rebuild {stale_run.job_id}',
                started_at=now,heartbeat_at=now)
            db.add(queued)
            await db.commit()
        active=(await db.execute(select(PlaybookRefreshRun).where(
            PlaybookRefreshRun.status.in_(('queued','running')),
            PlaybookRefreshRun.job_id!=queued.job_id
        ).with_for_update())).scalars().all()
        now=_utcnow()
        live=[]
        stale=[]
        for row in active:
            last_progress=row.heartbeat_at or row.started_at
            if now-last_progress>PLAYBOOK_REFRESH_STALE_AFTER:
                stale.append(row)
            else:
                live.append(row)
        for row in stale:
            row.status='interrupted'
            row.phase='Interrupted to release the queue for a prioritized Playbook rebuild'
            row.completed_at=now
            row.error='No heartbeat within the stale-job window; a queued rebuild took priority.'
        if stale:
            await db.commit()
        if live:
            return {'ok':True,'skipped':True,'reason':'another_playbook_job_is_active',
                'job_id':queued.job_id}
        job_id=queued.job_id
    await run_playbook_refresh_job(job_id,actor_id=0)
    async with AsyncSessionLocal() as db:
        result=await playbook_refresh_job_status(db,job_id)
    return {'ok':result['status']=='succeeded','job_id':job_id,'status':result['status'],
        'phase':result['phase'],'error':result['error'],
        'cells':(result.get('result') or {}).get('cells',0)}


async def run_playbook_rebuild(actor_id=0,progress=None):
    """Recalculate proposals from persisted catalogue facts without remote collection."""
    import asyncio
    from app.database import AsyncSessionLocal
    definitions_by_id={row['id']:row for row in definitions()['builds']}
    offers=[]
    catalogue_sync=None
    cpk_reconciled=False
    # Wait for the durable Gem Radar intake to drain and remain quiet before
    # taking the catalogue identity lock. Each poll uses its own short session
    # so the scrape workers can continue committing listings.
    quiet_since=None
    wait_started=asyncio.get_running_loop().time()
    while True:
        async with AsyncSessionLocal() as queue_db:
            queued_counts=(await queue_db.execute(text("""
                SELECT count(*) FILTER (WHERE status='pending') AS pending,
                       count(*) FILTER (WHERE status='processing') AS processing
                FROM submission_queue
                WHERE status IN ('pending','processing')
            """))).mappings().one()
        pending=int(queued_counts['pending'] or 0)
        processing=int(queued_counts['processing'] or 0)
        now=asyncio.get_running_loop().time()
        if not pending and not processing:
            quiet_since=quiet_since or now
            quiet_for=now-quiet_since
            if quiet_for>=PLAYBOOK_SCRAPE_QUIET_SECONDS:
                break
            phase=f"Waiting for scraped listings quiet window: {PLAYBOOK_SCRAPE_QUIET_SECONDS-int(quiet_for)}s"
        else:
            quiet_since=None
            phase=f"Waiting for scraped listings: {pending} queued, {processing} processing"
        if progress:
            progress(phase)
        if now-wait_started>=PLAYBOOK_SCRAPE_MAX_WAIT_SECONDS:
            if progress:
                progress(f"Scrape queue wait reached 2 hours ({pending} queued, {processing} processing); continuing with captured evidence")
            break
        await asyncio.sleep(PLAYBOOK_SCRAPE_WAIT_SECONDS)
    # Exact-page captures may have supplied a current price after the previous
    # catalogue sync. Link those persisted offers before rebuilding so an
    # operator-triggered rebuild does not require another retailer scrape.
    async with AsyncSessionLocal() as db:
        catalogue_sync=await sync_bestseller_catalogues(db,check_free_software=False)
        # Catalogue sync holds a transaction-scoped advisory lock while it
        # links supplier captures. Commit those links before the slower
        # proposal rebuild so other refresh workers can make progress.
        await db.commit()
    # Reconcile catalogue identities once after the scrape queue has gone
    # quiet. Keep the shared CPK lock out of every per-cell transaction.
    async with AsyncSessionLocal() as db:
        if progress:
            progress('Reconciling catalogue identities after the scrape quiet window')
        await db.execute(text('SELECT pg_advisory_xact_lock(61311, 1)'))
        from app.services.catalogue_cpk import reconcile_active_catalogue_cpks
        cpk_reconciliation=await reconcile_active_catalogue_cpks(db,allow_model_extraction=False)
        await db.commit()
    catalogue_sync={**catalogue_sync,'catalogue_cpk':cpk_reconciliation}
    if cpk_reconciliation.get('asin_observations_backfilled',0):
        async with AsyncSessionLocal() as db:
            relinked=await sync_bestseller_catalogues(db,check_free_software=False)
            await db.commit()
        catalogue_sync={**catalogue_sync,'post_identity_catalogue_sync':relinked}
    cpk_reconciled=True
    # Keep each segment's three cells in its own short transaction. The full
    # matrix can exceed the DEV database's idle-transaction lifetime, and a
    # timeout then discards every proposal update from the entire pass.
    complete_hardware=0
    ready_for_approval=0
    cells=0
    for definition in definitions_by_id.values():
        cell_id=definition['id']
        if progress:
            progress(f"Rebuilding {cell_id} from captured catalogue facts")
        async with AsyncSessionLocal() as db:
            await db.execute(text("SET LOCAL idle_in_transaction_session_timeout = '15min'"))
            result=await asyncio.wait_for(refresh_playbooks(db,actor_id,progress=progress,
                catalogue_sync=catalogue_sync,maintain_live_offers=False,defer_compatibility=True,
                allow_model_identity_extraction=False,reconcile_catalogue_cpks=not cpk_reconciled,
                import_verified_prices=True,cell_ids=[cell_id]),timeout=PLAYBOOK_PROPOSAL_REBUILD_TIMEOUT_SECONDS)
            await db.commit()
        cpk_reconciled=True
        offers.extend(result['offers'])
        cells+=result['cells']
        complete_hardware+=result['complete_hardware']
        ready_for_approval+=result['ready_for_approval']
        if not catalogue_sync.get('catalogue_cpk') and result.get('catalogue_sync'):
            catalogue_sync=result['catalogue_sync']

    result={'cells':cells,'complete_hardware':complete_hardware,
        'ready_for_approval':ready_for_approval,'offers':offers,'catalogue_sync':catalogue_sync}
    pending_review_ids=[row['cell_id'] for row in offers
        if (row.get('compatibility_review') or {}).get('status')=='review_pending']
    async with AsyncSessionLocal() as db:
        parents={row.name:row for row in (await db.execute(select(Playbook).where(Playbook.status=='active'))).scalars().all()}
        from app.services.playbook_mvp import restore_replacements_only
        result['replacement_restoration']=await restore_replacements_only(db,parents,offers)
        replacement_ids=set(result['replacement_restoration']['restored'])
        if replacement_ids:
            from app.services.playbook_mvp import maintain_offers
            maintenance=await maintain_offers(db,parents,[offer for offer in result['offers']
                if offer.get('cell_id') in replacement_ids])
            result['replacement_restoration']={**result['replacement_restoration'],**maintenance}
        await db.commit()
    if pending_review_ids:
        from app.services.playbook_compatibility_worker import run_pending_playbook_compatibility_reviews
        review_summary={'claimed':0,'results':{}}
        while review_summary['claimed']<len(pending_review_ids):
            batch=await run_pending_playbook_compatibility_reviews(
                min(3,len(pending_review_ids)-review_summary['claimed']))
            review_summary['claimed']+=batch['claimed']
            for status,count in batch['results'].items():
                review_summary['results'][status]=review_summary['results'].get(status,0)+count
            if not batch['claimed']:
                break
        result['compatibility_review']=review_summary
        # Replacements that were awaiting a durable compatibility result were
        # intentionally not restored during the proposal transaction above.
        # Reload the saved reviews and re-run the narrow prior-live restoration
        # gate now that the advisory worker has committed its result.
        async with AsyncSessionLocal() as db:
            parents={row.name:row for row in (await db.execute(select(Playbook).where(
                Playbook.status=='active'))).scalars().all()}
            proposals=(await db.execute(select(PlaybookProposal).where(
                PlaybookProposal.status=='pending',PlaybookProposal.action=='UPDATE'))).scalars().all()
            proposals_by_cell={}
            for proposal in proposals:
                data=proposal.proposed_data if isinstance(proposal.proposed_data,dict) else {}
                cell_id=data.get('cell_id')
                if cell_id and (proposal.demand_signals or {}).get('source')==SOURCE:
                    proposals_by_cell[cell_id]=proposal
            for offer in result['offers']:
                proposal=proposals_by_cell.get(offer.get('cell_id'))
                if proposal:
                    data=proposal.proposed_data if isinstance(proposal.proposed_data,dict) else {}
                    offer['compatibility_review']=deepcopy(data.get('compatibility_review') or {})
            from app.services.playbook_mvp import restore_replacements_only
            late_restoration=await restore_replacements_only(db,parents,result['offers'])
            late_ids=set(late_restoration['restored'])
            if late_ids:
                from app.services.playbook_mvp import maintain_offers
                maintenance=await maintain_offers(db,parents,[offer for offer in result['offers']
                    if offer.get('cell_id') in late_ids])
                late_restoration={**late_restoration,**maintenance}
            await db.commit()
            existing=result.get('replacement_restoration') or {'restored':[],'blocked':[]}
            result['replacement_restoration']={
                **existing,
                'restored':list(dict.fromkeys(existing.get('restored',[])+late_restoration.get('restored',[]))),
                'blocked':existing.get('blocked',[])+late_restoration.get('blocked',[]),
                'published':late_restoration.get('published',[]),
                'paused':late_restoration.get('paused',[]),
                'exceptions':late_restoration.get('exceptions',[]),
            }
    return {'cells':result['cells'],'complete_hardware':result['complete_hardware'],
        'ready_for_approval':result['ready_for_approval'],'catalogue_sync':catalogue_sync,
        'maintenance':result.get('maintenance'),'replacement_restoration':result.get('replacement_restoration'),
        'published':bool((result.get('maintenance') or {}).get('published'))}


def _decimal(value):
    try:
        amount=Decimal(str(value))
        return amount if amount.is_finite() and amount>=0 else None
    except Exception:
        return None


def _money(value):
    return str(Decimal(str(value)).quantize(Decimal('.01'),rounding=ROUND_CEILING))


def apply_cell_budget_gate(offer, budget_max):
    """Do not mark a complete-build quote ready above its configured tier cap.

    Budget filters an offer; it does not authorize the proposal builder to
    silently lower the authored capability or exceed the customer's ceiling.
    Keep the quote visible for review while disabling the over-budget pace.
    """
    if budget_max is None and str(offer.get('tier') or '').casefold() == 'high-end':
        # The authored 24-cell budget matrix defines High-end as unbounded.
        # A NULL cap is therefore intentional for this tier, not missing
        # configuration. The minimum range and commercial/margin checks remain
        # independently enforced by their existing gates.
        return offer
    if budget_max is None:
        reason = 'Configured cell budget ceiling is missing'
        if reason not in offer.setdefault('blockers', []):
            offer['blockers'].append(reason)
        for quote in (offer.get('delivery_products') or {}).values():
            quote['available'] = False
            quote['reason'] = '; '.join(filter(None, (quote.get('reason'), reason)))
        return offer
    ceiling = _decimal(budget_max)
    if ceiling is None:
        offer.setdefault('blockers', []).append('Configured cell budget ceiling is invalid')
        return offer
    for mode, quote in (offer.get('delivery_products') or {}).items():
        price = _decimal(quote.get('recommended_price_gbp'))
        if price is None or price <= ceiling:
            continue
        quote['available'] = False
        budget_reason=(f"Full-build price £{_money(price)} exceeds the {offer.get('tier', 'cell')} "
                       f"budget ceiling £{_money(ceiling)}")
        quote['reason']='; '.join(filter(None,(quote.get('reason'),budget_reason)))
        offer.setdefault('blockers', []).append(f'{mode}: {budget_reason}')
    return offer


def _playbook_revision_payload(offer,parent):
    """Keep demand provenance inspectable without making unchanged BOMs volatile."""
    payload=commercial_revision_payload(offer) if mvp_mode(parent) else deepcopy(offer)
    def strip_selection_metadata(value):
        if isinstance(value,dict):
            return {key:strip_selection_metadata(item) for key,item in value.items()
                if key not in {'selection_rationale','demand_evidence','_selection_trace'}}
        if isinstance(value,list):
            return [strip_selection_metadata(item) for item in value]
        return value
    return strip_selection_metadata(payload)


async def apply_configured_cell_budget_gate(db, definition, parent, offer):
    """Apply the current cell cap consistently when creating and approving drafts."""
    cell_budget=(await db.execute(select(CuratedBuildSegment).where(
        CuratedBuildSegment.customer_type==definition['segment'],
        CuratedBuildSegment.budget_level==definition['tier']))).scalar_one_or_none()
    if cell_budget is None:
        offer.setdefault('blockers', []).append('Configured customer budget range is missing')
    else:
        apply_cell_budget_gate(offer,cell_budget.budget_max)
    offer['revision_sha256']=fingerprint(
        _playbook_revision_payload(offer,parent))
    return offer


def _candidate_source_prices(catalogue_price, source):
    """Prefer a fresh exact-source quote; retain linked listing price for estimates only."""
    current = _decimal(source.get('item_gbp')) if source else None
    verified = bool(source and source.get('fresh') and source.get('commercial_capture_verified')
        and current is not None and (current > 0 or source.get('evidence_kind')=='official_free_software'
            and current==0))
    # A previous exact-source capture is preferable to an untracked catalogue
    # snapshot for estimates. Listing.price is the final fallback. Neither
    # stale source observations nor Listing.price unlock procurement gates.
    previous = (_decimal(source.get('item_gbp')) if source
        and source.get('commercial_capture_verified') else None)
    snapshot = _decimal(catalogue_price)
    item = current if verified else (previous if previous is not None and previous > 0
        else snapshot if snapshot is not None and snapshot > 0 else None)
    postage = (_decimal(source.get('delivery_gbp'))
        if verified and source and source.get('postage_verified') else None)
    return item, postage, verified


def _apply_exact_source_core_engineering(role,listing,source,engineering,*,allow_title_facts=True):
    """Use only explicitly stated core fit facts from the exact product source."""
    if not isinstance(source,dict) or source.get('url')!=listing.url:
        return engineering
    values=_source_engineering_values(role,source.get('product_properties'),listing.title if allow_title_facts else None)
    core_fields={
        'cpu':{'socket','integrated_graphics'},
        'motherboard':{'socket','ram_type','form_factor','gpu_interfaces'},
        'ram':{'ram_type'},
        'gpu':{'gpu_interface'},
        'case':{'supported_form_factors'},
    }.get(role,set())
    selected={key:values[key] for key in core_fields if key in values}
    if not selected:
        return engineering
    current=dict(engineering or {})
    actor=str(current.get('reviewed_by') or '')
    conflicts={key:{'existing':current[key],'captured':value}
        for key,value in selected.items() if key in current and current[key]!=value}
    if conflicts and current.get('reviewed') is True and actor and not actor.startswith('automation:'):
        return {**current,'reviewed':False,'reference_conflicts':conflicts}
    return {**current,**selected,'reviewed':True,
        'source_url':listing.url,'reviewed_by':'automation:exact-source-core-facts',
        'reviewed_at':source.get('observed_at') or _utcnow().isoformat(),
        'source_fingerprint':fingerprint({'listing_id':listing.id,'url':listing.url,'facts':selected})}


def _current_suggested_supplier_source(part):
    """Promote a fresh exact stored offer into the draft's source snapshot.

    The matched offer is still only proposal evidence. Supplier approval and
    the normal publication checks remain required. Unknown inbound postage
    uses the owner's £0 costing fallback and stays labelled as an assumption.
    """
    offer=part.get('suggested_supplier_offer') or {}
    url=str(offer.get('url') or '')
    if str(part.get('role') or '').startswith('os'):
        from app.services.commercial_quote_evidence import supplier_identity
        if supplier_identity(offer.get('source'), url) != supplier_identity(
                part.get('source'), part.get('source_url')):
            return None
    from app.services.playbook_product_capture import supported_product_url
    if (not supported_product_url(url) or offer.get('commercial_capture_verified') is not True
            or offer.get('condition')!='new' or offer.get('listing_type')!='buy_it_now'
            or offer.get('stock_status') not in {'available','in_stock'}
            or not offer.get('stock_evidence')):
        return None
    try:
        observed=datetime.fromisoformat(str(offer['observed_at']).replace('Z','+00:00'))
        if observed.tzinfo is None:
            return None
        age=(datetime.now(timezone.utc)-observed.astimezone(timezone.utc)).total_seconds()
        item=Decimal(str(offer['item_gbp']))
        delivery=Decimal(str(offer['delivery_gbp'])) if offer.get('postage_verified') is True else None
    except (KeyError,ValueError,TypeError,ArithmeticError):
        return None
    if not 0<=age<=86400 or not item.is_finite() or item<=0 or delivery is not None and (
            not delivery.is_finite() or delivery<0):
        return None
    delivery_days=offer.get('delivery_working_days')
    delivery_source=offer.get('delivery_estimate_source')
    if delivery_days is None:
        from app.services.commerce_pricing import estimate_delivery_working_days
        delivery_days,default_source=estimate_delivery_working_days(
            str(offer.get('source') or 'retail'),None,offer.get('prime_eligible'))
        delivery_source=delivery_source or default_source
    source={
        'listing_db_id':offer.get('listing_db_id'),
        'listing_id':str(offer.get('listing_id') or part.get('listing_id') or ''),
        'observation_id':offer.get('observation_id'),
        'title':offer.get('title'),
        'mpn':offer.get('mpn'),
        'cpk':offer.get('cpk'),
        'cpk_data':offer.get('cpk_data'),
        'playbook_product_capture':offer.get('playbook_product_capture'),
        'observed_at':observed.astimezone(timezone.utc).isoformat(),
        'url':url,'source':offer.get('source'),'condition':'new','listing_type':'buy_it_now',
        'item_gbp':str(item.quantize(Decimal('.01'))),
        'delivery_gbp':str(delivery.quantize(Decimal('.01'))) if delivery is not None else '0.00',
        'postage_verified':delivery is not None,
        'postage_assumption':None if delivery is not None else 'owner-approved-zero-fallback',
        'stock_status':'available','stock_evidence':offer.get('stock_evidence'),
        'active_listing':True,'commercial_capture_verified':True,
        'licence_source_reviewed':offer.get('licence_source_reviewed') is True,
        'licence_review_fingerprint':offer.get('licence_review_fingerprint'),
        'delivery_working_days':delivery_days,
        'delivery_estimate_source':delivery_source or (
            'owner_fallback' if delivery is None else 'captured_supplier_observation'),
        'prime_eligible':offer.get('prime_eligible'),'identity_source':'exact_supplier_observation',
        'fresh':True,'lifecycle_status':None,'lifecycle_updated_at':None,
    }
    source['fingerprint']=fingerprint(source)
    return source


def _supplier_fact_is_approvable(part,source):
    from app.services.commercial_quote_evidence import supplier_identity
    from app.services.commercial_readiness import same_listing_product
    from app.services.playbook_product_capture import supported_product_url
    url=source.get('url') or ''
    item=_decimal(source.get('item_gbp'));postage=_decimal(source.get('delivery_gbp'))
    if source.get('evidence_kind')=='official_free_software':
        from urllib.parse import urlsplit
        try:
            parsed=urlsplit(url)
        except ValueError:
            return False
        return bool(part.get('role')=='os_secondary' and parsed.scheme=='https'
            and parsed.hostname=='releases.ubuntu.com' and source.get('identity_source')=='official_free_software'
            and source.get('condition')=='new' and source.get('listing_type')=='software_download'
            and source.get('fresh') and source.get('commercial_capture_verified')
            and source.get('active_listing') and source.get('stock_status')=='available'
            and item==0 and postage==0 and source.get('delivery_working_days')==0)
    identity=supplier_identity(source.get('source'),url)
    # Gem Radar can supply exact, current UK retailer captures from these
    # configured sources. Keep the same evidence gates for every source; do
    # not require a particular retailer when the product identity is exact.
    accepted_identity=identity in {'amazon','overclockers','scan','ebuyer',
        'computer_orbit','awd_it','ccl','corsair','alpha_components','hardvance','senetic','morecoco',
        'pcupgrade','pcpowerup','xinixworld'}
    if identity == 'gamers_outlet':
        accepted_identity=bool(part.get('role','').startswith('os'))
    postage_is_usable=(source.get('postage_verified') is True and postage is not None
        or source.get('postage_assumption')=='owner-approved-zero-fallback' and postage==0)
    exact_product=(url==part.get('source_url') or same_listing_product(url,part.get('source_url')))
    if not exact_product and source.get('title'):
        # Cross-retailer evidence must prove the same exact model. The source
        # URL cannot be compared with the catalogue retailer URL, so validate
        # the captured supplier title through the same strict product matcher
        # used to build the offer index.
        from app.services.playbook_stored_offers import same_product
        exact_product=same_product({**part,'role':part.get('role')},source)
    return bool(source.get('fresh') and source.get('commercial_capture_verified')
        and source.get('active_listing') and source.get('condition')=='new'
        and source.get('listing_type')=='buy_it_now' and source.get('stock_status')=='available'
        and source.get('stock_evidence') and postage_is_usable
        and item is not None and item>0 and supported_product_url(url)
        and accepted_identity and exact_product)


def _supplier_snapshot_matches_current(proposed, current):
    """Compare commercial facts, not incidental metadata from two capture paths.

    Proposal assembly may use the exact supplier observation while the review
    endpoint resolves the same listing through its retailer-page capture. The
    IDs and descriptive properties differ, but supplier evidence is still the
    same when its identity, price, condition, stock and chronology agree.
    """
    from urllib.parse import urlsplit
    from datetime import datetime
    def timestamp(value):
        try:
            parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
            return parsed if parsed.tzinfo is not None else None
        except (TypeError,ValueError):
            return None
    old_url=str(proposed.get('url') or '')
    new_url=str(current.get('url') or '')
    try:
        old=urlsplit(old_url);new=urlsplit(new_url)
    except ValueError:
        return False
    from app.services.commercial_readiness import same_listing_product
    same_url=(old_url==new_url or same_listing_product(old_url,new_url) or
        old.scheme=='https' and new.scheme=='https' and old.hostname==new.hostname
        and old.hostname in {'amazon.co.uk','www.amazon.co.uk'}
        and old.path.rstrip('/')==new.path.rstrip('/'))
    default_estimates={'vendor_default','prime_default','next_day_retailer_default','saved_vendor_default',
        'configured_vendor_default','owner_fallback'}
    old_default=proposed.get('delivery_estimate_source') in default_estimates
    new_default=current.get('delivery_estimate_source') in default_estimates
    arrival_matches=(old_default and new_default) or (
        not old_default and not new_default
        and proposed.get('delivery_working_days')==current.get('delivery_working_days'))
    old_price=_decimal(proposed.get('item_gbp'))
    new_price=_decimal(current.get('item_gbp'))
    old_time=timestamp(proposed.get('observed_at'))
    new_time=timestamp(current.get('observed_at'))
    if not (same_url and old_price is not None and old_price==new_price
            and proposed.get('condition')=='new' and current.get('condition')=='new'
            and proposed.get('active_listing') is True and current.get('active_listing') is True
            and proposed.get('stock_status')=='available' and current.get('stock_status')=='available'
            and arrival_matches
            and proposed.get('prime_eligible')==current.get('prime_eligible')
            and proposed.get('commercial_capture_verified') is True
            and current.get('commercial_capture_verified') is True
            and old_time is not None and new_time is not None and new_time>=old_time):
        return False
    # A previously verified non-zero postage amount cannot silently become a
    # zero fallback. Unknown postage may be refreshed to a recorded amount.
    if proposed.get('postage_verified') is True:
        old_delivery=_decimal(proposed.get('delivery_gbp'))
        new_delivery=_decimal(current.get('delivery_gbp'))
        zero_fallback=(old_delivery==0 and new_delivery==0
            and current.get('postage_assumption')=='owner-approved-zero-fallback')
        if old_delivery is None or (old_delivery!=new_delivery and not zero_fallback):
            return False
    return True


async def _persisted_supplier_snapshot_is_current(db, part, proposed, current):
    """Revalidate a newer exact matched offer when the catalogue preview lags it."""
    from app.models.gem_radar_observation import GemRadarListingObservation
    from app.services.commercial_quote_evidence import supplier_identity
    from app.services.playbook_product_capture import supported_product_url
    if proposed.get('listing_db_id'):
        try:
            captured_listing=await db.get(Listing,int(proposed['listing_db_id']))
        except (TypeError,ValueError):
            captured_listing=None
        if captured_listing is not None:
            from app.services.commercial_readiness import source_preview,same_listing_product
            page=await source_preview(db,captured_listing)
            page_url=str((page or {}).get('url') or '')
            proposed_url=str(proposed.get('url') or '')
            if (page and page.get('identity_source')=='exact_retailer_product_page'
                    and page.get('fresh') is True
                    and page.get('commercial_capture_verified') is True
                    and page.get('condition')=='new'
                    and page.get('listing_type')=='buy_it_now'
                    and page.get('stock_status')=='available'
                    and page.get('active_listing') is True
                    and page.get('stock_evidence')
                    and same_listing_product(page_url,captured_listing.url)
                    and same_listing_product(page_url,proposed_url)
                    and supplier_identity(captured_listing.source_name,page_url)
                        ==supplier_identity(proposed.get('source'),proposed_url)
                    and supported_product_url(page_url)):
                return _supplier_snapshot_matches_current(proposed,page)
    try:
        observation=await db.get(GemRadarListingObservation,int(proposed.get('observation_id')))
        observed=datetime.fromisoformat(str(proposed['observed_at']).replace('Z','+00:00'))
        item=Decimal(str(proposed['item_gbp']))
    except (TypeError,ValueError,KeyError,ArithmeticError):
        return False
    capture=(observation.commercial_source_evidence or {}) if observation else {}
    from app.services.commercial_source import search_listing_availability
    stock_status, stock_evidence, _ = search_listing_availability(
        capture.get('stock_status'), capture.get('stock_evidence'),
        listing_type=observation.listing_type if observation else 'unknown')
    url=str(proposed.get('url') or '')
    same_url=(capture.get('url')==url and url==part.get('source_url'))
    if not same_url:
        return False
    if not (observed.tzinfo is not None and 0<=(datetime.now(timezone.utc)-observed.astimezone(timezone.utc)).total_seconds()<=86400
            and observation.condition_normalised=='new' and observation.listing_type=='buy_it_now'
            and _decimal(capture.get('item_gbp'))==item
            and stock_status=='available' and stock_evidence
            and supported_product_url(url)
            and supplier_identity(observation.source,url)==supplier_identity(proposed.get('source'),url)):
        return False
    # Only a newer capture of this same supplier product can supersede the
    # selected observation. A newer catalogue observation from a different
    # retailer is not evidence that this independently captured offer changed.
    current_time=None
    try:
        current_time=datetime.fromisoformat(str(current.get('observed_at')).replace('Z','+00:00')) if current else None
    except ValueError:
        pass
    current_url=str((current or {}).get('url') or '')
    same_exact_product=current_url==url
    if not same_exact_product and current_url:
        from app.services.commercial_readiness import same_listing_product
        same_exact_product=same_listing_product(current_url,url)
    if (same_exact_product and current_time is not None and current_time.tzinfo is not None
            and current_time>observed):
        return _supplier_snapshot_matches_current(proposed,current)
    return True


def _model_tokens(value):
    return set(re.findall(r'[a-z]+\d+[a-z0-9]*|\d{3,5}[a-z0-9]*',value.casefold()))


def _verified_windows_licence_listing(listing):
    """Recognise a captured Windows key listing; legal review is owner-managed."""
    raw=listing.raw_specs if isinstance(listing.raw_specs,dict) else {}
    supplier=raw.get('gamers_outlet') or {}
    capture=raw.get('playbook_product_capture') if isinstance(raw.get('playbook_product_capture'),dict) else {}
    title=capture.get('title') or listing.title
    expected_edition=re.search(r'\bwindows\s+11\s+(home|pro)\b',listing.title,re.I)
    captured_edition=re.search(r'\bwindows\s+11\s+(home|pro)\b',title,re.I)
    handle=supplier.get('handle')
    captured_handle=capture.get('supplier_product_handle')
    from app.services.playbook_product_capture import supported_product_url
    return bool(getattr(listing,'source_name',None)=='Gamers Outlet' and supplier.get('category')=='os' and supplier.get('handle')
        and capture.get('status')=='captured' and capture.get('digital_product') is True
        and capture.get('url')==listing.url and supported_product_url(listing.url)
        and handle==captured_handle and expected_edition and captured_edition
        and expected_edition.group(1).casefold()==captured_edition.group(1).casefold())


def _candidate_key(candidate, preferred):
    wanted=_model_tokens(preferred)
    present=_model_tokens(candidate['title'])
    suggested=candidate.get('suggested_supplier_offer') or {}
    price=_decimal(suggested.get('item_gbp',candidate.get('listing_price_gbp')))
    quantity=candidate.get('quantity') or 1
    if suggested and price is not None:
        price*=quantity
    postage=(_decimal(suggested.get('delivery_gbp',candidate.get('supplier_postage_gbp'))) or Decimal(0))
    if suggested:
        postage*=quantity
    # Range membership already carries the bestseller signal. For a draft,
    # favour the required identity and affordable parts within that range;
    # missing delivery/approval metadata must not force a costly alternative.
    stock=(suggested.get('stock_status') or (candidate.get('source_observation') or {}).get('stock_status'))
    stock_priority=1
    try:
        observed=datetime.fromisoformat(str(suggested.get('observed_at') or candidate.get('price_observed_at')).replace('Z','+00:00'))
        age=(datetime.now(timezone.utc)-observed.replace(tzinfo=observed.tzinfo or timezone.utc)).total_seconds()
        if 0<=age<=86400:
            stock_priority=0 if stock in {'available','in_stock'} else 2 if stock=='unavailable' else 1
    except (ValueError,TypeError):
        pass
    # Fresh exact stock takes precedence over model preference and old prices.
    # This lets the assembler move to a capable in-stock catalogue alternative
    # instead of repeatedly selecting a product the supplier has sold out of.
    # Availability here is only a selection hint; publication still rechecks
    # exact source, compatibility, media, economics and the configured limits.
    condition=suggested.get('condition') or (candidate.get('source_observation') or {}).get('condition')
    return (stock_priority, condition!='new', price is None, -len(wanted&present),
            price + postage
                if price is not None else Decimal('Infinity'),
            candidate.get('rank') or 10000, candidate['variant_id'])


async def _stock_replacements(db, offer, parent, candidates):
    """Explain active catalogue replacements for unavailable or inactive BOM parts."""
    managed=((parent.pricing_model or {}).get('managed_offers') or {}).get(offer['cell_id']) or {}
    previous={part.get('role'):part for part in managed.get('components',[]) if part.get('role')}
    if not previous:
        segment=(await db.execute(select(CuratedBuildSegment).where(
            CuratedBuildSegment.customer_type==offer['segment'],
            CuratedBuildSegment.budget_level==offer['tier']))).scalar_one_or_none()
        if segment:
            previous={role:{'role':role,'variant_id':variant_id}
                for role,variant_id in (segment.components or {}).items()}
    current={part['variant_id']:part for part in candidates}
    selected={part.get('role'):part for part in offer.get('components',[]) if part.get('role')}
    replacements=[]
    for role,old in previous.items():
        new=selected.get(role)
        if not new or old.get('variant_id')==new.get('variant_id'):
            continue
        old_variant=await db.get(CatalogueVariant,old.get('variant_id'))
        old_listing=await db.get(Listing,old_variant.listing_id) if old_variant else None
        unavailable=(current.get(old.get('variant_id')) or {}).get('source_observation') or {}
        if not unavailable and old_listing:
            unavailable=await source_preview(db,old_listing) or {}
        source_out=bool(unavailable.get('stock_status')=='unavailable' and unavailable.get('fresh'))
        listing_active=(getattr(old_listing.status,'value',old_listing.status)=='active') if old_listing else False
        variant_active=bool(old_variant and old_variant.status=='active')
        catalogue_out=not variant_active or not listing_active
        if not source_out and not catalogue_out:
            continue
        replacements.append({
            'role':role,
            'from_variant_id':old.get('variant_id'),
            'from_title':old.get('title') or (old_listing.title if old_listing else None),
            'from_source_url':old.get('source_url') or (old_listing.url if old_listing else None),
            'trigger':'supplier_out_of_stock' if source_out else 'catalogue_part_inactive',
            'from_stock_status':unavailable.get('stock_status'),
            'stock_evidence':unavailable.get('stock_evidence'),
            'from_catalogue_status':old_variant.status if old_variant else 'missing',
            'from_listing_status':getattr(old_listing.status,'value',old_listing.status) if old_listing else 'missing',
            'to_variant_id':new.get('variant_id'),
            'to_title':new.get('title'),
            'to_source_url':new.get('source_url'),
            'status':'proposed',
            'reason':('Fresh exact supplier evidence reports the live component out of stock.' if source_out else
                'The saved build component is no longer active in the shared catalogue.')+
                ' This active catalogue alternative was selected for full Playbook revalidation.'})
    if replacements:
        offer['availability_replacements']=replacements
        offer['revision_sha256']=fingerprint(_playbook_revision_payload(offer,parent))
    return offer


def _plausible_role_candidate(role,title):
    """Reject exact-title category mismatches before a catalogue offer is assembled."""
    text=re.sub(r'[™®©]','',str(title or ''))
    if re.search(r'\bb[ -]grade\b|\bb[ -]stock\b|\brefurbished\b',text,re.I):
        return False
    if role in {'cpu', 'gpu', 'motherboard', 'ram', 'storage', 'storage_secondary', 'psu'}:
        # A complete system can mention the exact chip without being that part.
        from app.gem_radar.identity import is_full_system_listing
        if is_full_system_listing(text):
            return False
    if role == 'wireless_adapter':
        return bool(re.search(r'\b(?:wi[ -]?fi|wireless)\b', text, re.I)
            and bool(re.search(r'\b(?:adapter|card)\b', text, re.I)))
    if role=='cpu':
        if (re.search(r'\b\d+\s*GB\s+(?:RAM|DDR)',text,re.I)
                and re.search(r'\b\d+\s*(?:GB|TB)\s+(?:SSD|NVMe|HDD)',text,re.I)):
            return False
        # Exclude packaging and accessories even when a marketplace category
        # labels them as processors. Keep the recognized family and model in
        # the title so compatibility and benchmark lookups have a real identity.
        family=(r'\b(?:ryzen(?:sets)?\s+(?:ai\s+)?[3579]\s+\d{3,5}[a-z0-9]*'
            r'|ryzen\s+threadripper(?:\s+pro)?\s+\d{4,5}[a-z0-9]*'
            r'|threadripper(?:\s+pro)?\s+\d{4,5}[a-z0-9]*'
            r'|core\s+ultra\s+[3579]\s+(?:processor\s+)?\d{3,5}[a-z0-9]*(?:\s+plus)?'
            r'|core\s+i[3579]\s*-?\s*\d{4,5}[a-z0-9]*'
            r'|xeon\s+[a-z0-9-]+|pentium\s+[a-z0-9-]+|celeron\s+[a-z0-9-]+)\b')
        return bool(re.search(family,text,re.I)) and not re.search(
            r'\b(?:packaging|clamshell|holder|protector|tray\s+only|sticker|decal|mounting\s+bracket|bundle|motherboard|laptop|notebook|mini[- ]?pc)\b|\b[2-9]\d*\s+units\b',text,re.I)
    if role=='motherboard':
        if re.search(r'\bfit for\b',text,re.I): return False
        board=bool(re.search(r'\b(?:motherboard|mother\s+board|mainboard)\b',text,re.I)
            or (re.search(r'\b(?:b|x|a|z|h)\d{3,4}[a-z]?\b',text,re.I)
                and re.search(r'\b(?:am[45]|lga\s*\d{4,5}|atx|micro[- ]?atx|mini[- ]?itx)\b',text,re.I)))
        return board and not re.search(r'\b(?:socket\s+protector|tray\s+only|replacement\s+socket|cover\s+only|repair\s+kit)\b',text,re.I)
    if role=='ram':
        # Amazon's category gate suits captured bestseller rows, but supplier
        # listings often omit "desktop" or "DIMM". Reject only laptop/server
        # form factors here; later checks still require a capacity-labelled kit.
        if re.search(r'\b(?:SO[- ]?DIMM|SODIMM|laptop|notebook|CAMM|Optane|DDR[- ]?T|persistent memory)\b',text,re.I):
            return False
        if re.search(r'\b(?:processor|motherboard|mainboard)\b',text,re.I):
            return False
        capacity=bool(re.search(r'\b\d+\s*gb\b|\b\d+\s*x\s*\d+\s*gb\b',text,re.I))
        memory_label=bool(re.search(r'\b(?:ram|memory|dimm|rdimm|sodimm)\b',text,re.I))
        channel_kit=bool(re.search(r'\b(?:single|dual|quad|octa)[ -]channel(?:\s+kit)?\b',text,re.I))
        explicit_kit=bool(re.search(r'\bddr[345]\b',text,re.I)
            and re.search(r'\b\d{4,5}\s*(?:mhz|mt\s*/?\s*s)\b',text,re.I)
            and re.search(r'\bcl\s*\d{1,2}\b',text,re.I)
            and re.search(r'\(\s*\d+\s*x\s*\d+\s*gb\s*\)',text,re.I))
        return capacity and (memory_label or channel_kit or explicit_kit)
    if role in {'storage','storage_secondary'}:
        has_drive_identity=bool(re.search(r'\b(?:ssd|nvme|hdd|hard\s+drive|solid\s+state\s+drive)\b',text,re.I))
        accessory=bool(re.search(r'\b(?:cover\s+only|enclosure|adapter|docking\s+station|hub|case\s+only)\b',text,re.I))
        external=bool(re.search(r'\b(?:external|portable|USB)\b',text,re.I))
        heatsink_only=bool(re.search(r'\b(?:heatsink|heat\s+sink)\b',text,re.I))
        # Product SSD listings often include a factory heatsink in the title.
        # Reject heatsink accessories, but keep a capacity-bearing drive whose
        # own title identifies it as an SSD/NVMe/HDD.
        capacity_bearing_drive=bool(re.search(r'(?<!\d)\d+(?:\.\d+)?\s*(?:TB|GB)\b',text,re.I))
        return has_drive_identity and not external and not accessory and (not heatsink_only or capacity_bearing_drive)
    if role=='gpu':
        identity=(r'\b(?:geforce\s+)?(?:rtx|gtx)\s*(?:\d{3,4}|a\s*\d{3,4})\b'
            r'|\b(?:radeon\s+)?rx\s*\d{4}\b|\b(?:radeon\s+)?(?:ai\s+pro|pro)\s+r?\d{3,5}\b'
            r'|\b(?:intel\s+)?arc\s+[ab]\d{3,4}\b|\bquadro\s+(?:rtx\s*)?[a-z0-9-]+\b')
        return bool(re.search(identity,text,re.I)) and not re.search(
            r'\b(?:backplate|riser|bracket|adapter|water\s*block|replacement\s+fan|fan\s+only|no\s+gpu|decoration|collectible|replica|dummy|laptop|notebook|erazer|chassis|pc\s+case)\b',text,re.I)
    if role=='psu':
        # Marketplace categories sometimes place low-voltage adapters in PC
        # power supplies. Require a computer PSU form factor and rated wattage.
        pc_supply=bool(re.search(r'\b(?:atx|sfx|tfx|flex\s+atx|pc\s+power\s+supply|computer\s+power\s+supply|psu)\b',text,re.I))
        wattage=bool(re.search(r'\b\d{3,4}\s*w\b|\b(?:rm|cx|hx|ax|sf|tx|vs)\d{3,4}[a-z]?\b',text,re.I))
        accessory=bool(re.search(r'\b(?:led\s+strip|probe\s+signal\s+lamp|signal\s+lamp|universal\s+regulated\s+switching\s+adapter|transformers?|dc\s+adapter|keyboard|recliner)\b',text,re.I))
        return pc_supply and wattage and not accessory
    if role=='cooling':
        return bool(re.search(r'\b(?:cpu\s+cooler|air\s+cooler|liquid\s+cooler|aio\s+(?:liquid\s+)?cooler|cpu\s+heatsink|cpu\s+water\s+cooling)\b',text,re.I))
    if role=='case':
        if re.search(r'\b(?:dust\s+filters?|fan\s+(?:dust\s+)?filters?|filter\s+(?:cover|mesh)|replacement\s+(?:panel|glass)|case\s+fans?|screw\s+kit|pc\s+case\s+(?:feet|stand|cover))\b',text,re.I):
            return False
        if re.search(r'\b(?:raspberry\s*pi|pi\s*5|hailo|mini\s*pc\s+case|vertical\s+gpu\s+kit|riser\s+kit|test\s+bench|open\s+(?:case|chassis))\b',text,re.I):
            return False
        from app.services.playbook_component_facts import manufacturer_facts
        known_case=(manufacturer_facts('case',text).get('supported_form_factors')
            and not re.search(r'\b(?:panels?|brackets?|cables?|covers?|mounts?|stands?|fans?)\b',text,re.I))
        return bool(re.search(r'\b(?:pc\s+case|computer\s+case|mid[- ]tower|mini[- ]tower|full[- ]tower|pc\s+chassis|computer\s+chassis|gaming\s+chassis)\b',text,re.I)
            or known_case)
    return True


def _upgrade_quality_verified(role,base,target,metric='overall_score'):
    if role in {'cpu','gpu'}:
        before=base.get('performance_evidence') or {};after=target.get('performance_evidence') or {}
        return bool(before.get(metric) is not None and after.get(metric) is not None
            and before.get('benchmark_source') and before.get('benchmark_source')==after.get('benchmark_source')
            and (before.get('confidence_score') or 0)>=0.8 and (after.get('confidence_score') or 0)>=0.8
            and after[metric]>before[metric])
    before=base.get('engineering') or {};after=target.get('engineering') or {}
    if before.get('reviewed') is not True or after.get('reviewed') is not True:return False
    if role in {'ram','storage','storage_secondary'}:
        from app.services.curated_build_policy import _capacity_gb
        old=_capacity_gb(base.get('title'));new=_capacity_gb(target.get('title'))
        interface='ram_type' if role=='ram' else 'storage_interface'
        if not (old and new and new>old and before.get(interface)
                and before.get(interface)==after.get(interface)):return False
        if role=='ram':
            for requirement in ('ecc','rdimm'):
                required=bool(re.search(r'\b'+requirement+r'\b',base.get('title',''),re.I))
                if requirement=='ecc' and re.search(r'\bnon[ -]?ecc\b',base.get('title',''),re.I):required=False
                if required and (
                        not re.search(r'\b'+requirement+r'\b',target.get('title',''),re.I)
                        or requirement=='ecc' and re.search(r'\bnon[ -]?ecc\b',target.get('title',''),re.I)):
                    return False
        return True
    fields={'psu':('wattage',),'cooling':('cooling_capacity_w',),
        'motherboard':('ram_slots','m2_slots')}.get(role)
    if fields is None:return False
    values=[(_decimal(before.get(key)),_decimal(after.get(key))) for key in fields]
    return all(a is not None and b is not None and b>=a for a,b in values) and any(b>a for a,b in values)


def _distinct_storage_devices(parts):
    # Both storage roles must resolve to distinct supplier listings. A second
    # catalogue variant for the same listing is not a second sourcing option.
    drives=[part.get('listing_id') or part.get('variant_id')
        for role,part in parts.items() if role in {'storage','storage_secondary'}]
    return len(drives)<2 or all(drives) and len(set(drives))==len(drives)


def _publication_upgrade_rows(offer):
    """Translate only evidence-backed, compatible generated upsells to the customer contract."""
    selected={part['role']:part for part in offer.get('components',[])}
    result=[]
    for item in offer.get('upsells',[]):
        role=item.get('role');part=item.get('component') or {};base=selected.get(role)
        source=part.get('source_observation') or {}
        if (role=='case' or role.startswith('os') or base is None
                or not item.get('quality_verified')
                or not _upgrade_quality_verified(role,base,part,item.get('performance_metric') or 'overall_score')
                or not part.get('catalogue_approved') or not _supplier_fact_is_approvable(part,source)
                or not part.get('slot_id') or not part.get('variant_id')):
            continue
        if not _distinct_storage_devices({**selected,role:part}):continue
        if role in {'cpu','gpu'}:
            metric=item.get('performance_metric') or 'overall_score'
            base_evidence=base.get('performance_evidence') or {}
            upgrade_evidence=part.get('performance_evidence') or {}
            if (not base_evidence.get(metric) or not upgrade_evidence.get(metric)
                    or base_evidence.get('benchmark_source')!=upgrade_evidence.get('benchmark_source')
                    or (base_evidence.get('confidence_score') or 0)<0.8
                    or (upgrade_evidence.get('confidence_score') or 0)<0.8
                    or upgrade_evidence[metric]<=base_evidence[metric]):
                continue
        base_price=_decimal(base.get('listing_price_gbp'))
        target_price=_decimal(part.get('listing_price_gbp'))
        if base_price is None or target_price is None or target_price<=base_price:
            continue
        result.append({
            'candidate_index':len(result),'category':role,'from_sku':base['title'],'to_sku':part['title'],
            'slot_id':int(part['slot_id']),'target_variant_id':int(part['variant_id']),
            'target_title':part['title'],'target_display_price':float(part.get('display_price') or target_price),
            'playbook_service':True,
        })
    return result


def required_roles(definition):
    integrated='integrated' in definition.get('components',{}).get('gpu','').casefold()
    return tuple(role for role in HARDWARE_ROLES if role!='gpu' or not integrated)


def required_parts(definition):
    components=definition.get('components',{})
    storage_items=[item.strip() for item in str(components.get('storage') or '').split('+') if item.strip()]
    os_spec=str(components.get('os') or '')
    roles=list(required_roles(definition))
    if len(storage_items)>1:
        roles.append('storage_secondary')
    if os_spec:
        roles.append('os')
        if ('ubuntu' in os_spec.casefold() and 'windows' in os_spec.casefold()
                and not re.search(r'\b(?:vm|option)\b',os_spec,re.I)):
            roles.append('os_secondary')
    return tuple(roles)


def required_hardware_parts(definition):
    return tuple(role for role in required_parts(definition) if not role.startswith('os'))


def unmodelled_required_components(definition):
    """Return authored BOM shapes beyond the service's explicit multi-slot model."""
    components=definition.get('components',{})
    blockers=[]
    storage_items=[item.strip() for item in str(components.get('storage') or '').split('+') if item.strip()]
    if len(storage_items)>2:
        blockers.append('Automatic BOM assembly currently supports at most two authored storage devices')
    return blockers


def withhold_incomplete_bom_prices(delivery,missing_components):
    """Never quote one-slot costs as a price for an authored multi-part BOM."""
    if not missing_components:
        return delivery
    reason='The complete authored build is not represented: '+'; '.join(missing_components)
    for offer in delivery.values():
        offer.update(available=False,recommended_price_gbp=None,estimated_profit_gbp=None,
            difference_from_standard_gbp=None,reason=reason,recommended_component_variant_ids=[],
            profit_floor_gbp=None,estimated_total_cost_gbp=None,net_revenue_gbp=None,vat_gbp=None)
    return delivery


def _planning_integrated_graphics(candidate):
    if 'integrated_graphics' in (candidate.get('manufacturer_facts') or {}):
        return candidate['manufacturer_facts']['integrated_graphics'] is True
    if (candidate.get('engineering') or {}).get('integrated_graphics') is True:
        return True
    title = candidate.get('title') or ''
    # Explicit source wording is enough to retain a planning candidate; it does
    # not turn unreviewed engineering into verified compatibility.
    return bool(re.search(r'\bintegrated\s+(?:radeon\s+)?graphics\b|\bradeon graphics (?:included|built[- ]in)\b', title, re.I)
        or re.search(r'\bryzen\s+[3579]\s+\d{4,5}g\b', title, re.I))


def _planning_socket(candidate):
    if re.search(r'\b79\d{2}wx\b',candidate.get('title') or '',re.I):
        return 'str5'
    socket = (candidate.get('manufacturer_facts') or {}).get('socket') or _infer_cpu_socket(candidate.get('title') or '')
    if socket:
        return socket
    socket = (candidate.get('planning_engineering') or candidate.get('engineering') or {}).get('socket')
    if socket:
        return _infer_cpu_socket(str(socket)) or re.sub(r'[^a-z0-9]', '', str(socket).casefold())
    properties = (candidate.get('source_observation') or {}).get('product_properties') or {}
    labelled = ' '.join(str(value) for key,value in properties.items()
        if re.sub(r'[^a-z]', '', key.casefold()) in {'cpusocket','cpusockettype','sockettype','processorsocket'})
    inferred=_infer_cpu_socket(labelled) or _infer_cpu_socket(candidate.get('title') or '')
    if not inferred and candidate.get('role')=='cpu':
        # Desktop Ryzen model numbers fix the socket: 5000-series is AM4, 7000/8000/9000 are AM5.
        ryzen=re.search(r'ryzen\W*(?:\w+\W+)?(?:ai\W+)?(?:[3579]\W+)?(?:pro\W+)?([5789])\d{3}',candidate.get('title') or '',re.I)
        if ryzen:
            return 'am4' if ryzen.group(1)=='5' else 'am5'
    if inferred or candidate.get('role')!='motherboard':
        return inferred
    # Board listings often name only the chipset, which fixes the socket.
    chipset=re.search(r'\b(z890|b860|h810|z790|h770|b760|z690|h670|b660|h610|x870e?|b850|b840|x670e?|b650e?|a620)\b',
        candidate.get('title') or '',re.I)
    if not chipset:
        return None
    name=chipset.group(1).casefold()
    return 'lga1851' if name in {'z890','b860','h810'} else 'am5' if re.match(r'(?:x[68]70|b8[45]0|b650|a620)',name) else 'lga1700'


def _planning_memory_generation(candidate):
    """Infer only an explicit DDR generation from board facts or title."""
    facts = {**(candidate.get('engineering') or {}),
        **(candidate.get('planning_engineering') or {}),
        **(candidate.get('manufacturer_facts') or {})}
    generation = _extract_ram_type(str(facts.get('ram_type') or ''))
    title = str(candidate.get('title') or '')
    if generation:
        return generation
    return _extract_ram_type(title) or ('ddr4' if re.search(r'\bD4\b', title, re.I)
        else 'ddr5' if re.search(r'\bD5\b', title, re.I) else None)


def _authored_platform_socket(definition, preferred_cpu=''):
    constraints = definition.get('constraints') or {}
    authored = (constraints.get('cpu') or {}).get('socket')
    authored = authored or _infer_cpu_socket(preferred_cpu)
    return (_infer_cpu_socket(str(authored)) or re.sub(r'[^a-z0-9]', '', str(authored).casefold())) if authored else None


def _authored_memory_generation(definition, preferred_ram=''):
    constraints = definition.get('constraints') or {}
    memory = constraints.get('memory') or {}
    authored = memory.get('generation') or memory.get('ram_type') or preferred_ram
    return _extract_ram_type(str(authored or ''))


def _candidate_capacity(candidate):
    from app.services.curated_build_policy import _capacity_gb
    return (_capacity_gb(candidate.get('title') or '') or 0)*(candidate.get('quantity') or 1)


def _ram_layout_facts(title, properties=None, quantity=1):
    """Read the physical kit layout and rated profile without guessing missing facts."""
    text_value=str(title or '')
    layout=re.search(r'(?<!\d)(\d+)\s*[x×]\s*(\d+(?:\.\d+)?)\s*GB\b',text_value,re.I)
    module_count=int(layout.group(1))*max(1,int(quantity or 1)) if layout else None
    module_gb=Decimal(layout.group(2)) if layout else None
    properties=properties if isinstance(properties,dict) else {}
    if module_count is None:
        for key,value in properties.items():
            normalized=re.sub(r'[^a-z]','',str(key).casefold())
            if normalized in {'numberofmodules','numberofmemorymodules','memorylayoutmodulesxsize'}:
                match=re.search(r'(\d+)\s*[x×]\s*(\d+(?:\.\d+)?)\s*GB',str(value),re.I)
                if match:
                    module_count=int(match.group(1))*max(1,int(quantity or 1))
                    module_gb=Decimal(match.group(2))
                    break
    speed_match=re.search(r'(?<!\d)(\d{4,5})\s*(?:MT\s*/?\s*S|MTS|MHz)\b',text_value,re.I)
    speed=int(speed_match.group(1)) if speed_match else None
    latency_match=re.search(r'\bCL\s*(\d{1,3})\b',text_value,re.I)
    if latency_match is None:
        # Retailers also label CAS explicitly as C30 or PC5-48000C30.
        # A suffix buried in a manufacturer's SKU is not a specification.
        latency_match=re.search(r'(?:\bC\s*|\bPC[345][- ]\d{4,6}C)(\d{1,3})\b',text_value,re.I)
    latency=int(latency_match.group(1)) if latency_match else None
    for key,value in properties.items():
        normalized=re.sub(r'[^a-z]','',str(key).casefold())
        if speed is None and normalized in {'memoryspeed','datatransferrate','memoryclockspeed'}:
            found=re.search(r'(?<!\d)(\d{4,5})\b',str(value))
            if found:speed=int(found.group(1))
        if latency is None and normalized in {'columnaddressstrobelatency','caslatency'}:
            found=re.search(r'\b(\d{1,3})\b',str(value))
            if found:latency=int(found.group(1))
    return {'modules':module_count,'module_gb':module_gb,'speed':speed,'cas_latency':latency}


def _ram_quantity(candidate, minimum):
    """Represent separately purchased identical server DIMMs explicitly."""
    capacity=_candidate_capacity(candidate)
    if (not capacity or capacity>=minimum or not re.search(r'\bRDIMM\b',candidate['title'],re.I)
            or not re.search(r'\b1\s*x\s*\d+\s*GB\b',candidate['title'],re.I)
            or minimum%capacity or minimum/capacity>8):
        return candidate
    quantity=int(minimum/capacity)
    result=deepcopy(candidate)
    result.update(quantity=quantity,unit_price_gbp=candidate.get('listing_price_gbp'))
    for key in ('listing_price_gbp','supplier_postage_gbp','landed_gbp'):
        value=_decimal(candidate.get(key))
        result[key]=_money(value*quantity) if value is not None else None
    if result.get('suggested_supplier_offer'):
        supplier=result['suggested_supplier_offer']
        supplier.update(quantity=quantity,unit_item_gbp=supplier.get('item_gbp'))
    result['engineering']={**(result.get('engineering') or {}),'ram_modules':quantity}
    result['planning_engineering']={**(result.get('planning_engineering') or {}),'ram_modules':quantity}
    return result


def _planning_vram(candidate):
    if (candidate.get('manufacturer_facts') or {}).get('vram_gb'):
        return candidate['manufacturer_facts']['vram_gb']
    from app.services.curated_build_policy import _capacity_gb
    properties = (candidate.get('source_observation') or {}).get('product_properties') or {}
    for key,value in properties.items():
        if re.sub(r'[^a-z]', '', key.casefold()) in {'graphicsramsize','graphicscardram','graphicsram','videomemorysize'}:
            capacity = _capacity_gb(str(value))
            if capacity is not None:
                return capacity
    title = candidate.get('title') or ''
    short = re.search(r'\b(\d{1,2})G\b', title, re.I)
    return _capacity_gb(title) or (float(short.group(1)) if short else None)


def _selected_fit_passes(checks, selected_roles, complete):
    # Once both sides of a relationship have been selected, unrelated later
    # parts cannot supply its absent evidence. Prune that branch immediately.
    return not any(check['severity']=='error' or check['severity']=='unknown' and
        (complete or bool(check.get('affected')) and set(check['affected']).issubset(selected_roles))
        for check in checks)


def _pending_requirement_candidate_matches(candidate, definition):
    """Admit only exact, evidence-backed bestseller gap fills into pending drafts."""
    if not candidate.get('draft_requirement_candidate'):
        return False
    role=candidate.get('role')
    components=definition.get('components') or {}
    specification=components.get(role)
    if role=='storage_secondary':
        drives=[item.strip() for item in str(components.get('storage') or '').split('+') if item.strip()]
        specification=drives[1] if len(drives)>1 else components.get(role)
    if not specification:
        return False
    from app.services.playbook_requirement_catalogue import matches_requirement
    return matches_requirement(role,candidate.get('title') or '',str(specification))


def _is_full_atx_board(board):
    board_text=board['title'].casefold()
    board_factor=str((board.get('engineering') or {}).get('form_factor') or '')
    return (board_factor.upper()=='ATX' or bool(re.search(r'\batx\b',board_text)
        and not re.search(r'micro[ -]?atx|\bmatx\b|mini[ -]?itx',board_text)))


def only_small_atx(title):
    """A "Micro ATX" case is not a full-ATX case even though its title says ATX."""
    rest=re.sub(r'micro[ -]?atx|\bm-?atx\b|\bmini[ -]?itx\b','',title,flags=re.I)
    return bool(re.search(r'micro[ -]?atx|\bm-?atx\b',title,re.I)) and not re.search(r'\batx\b',rest,re.I)


def assemble_components(definition, candidates, *, delivery_mode=None, performance_baselines=None,
        fit_check=None, case_fit_check=None, preferred_case_variant_id=None, search_limit=100000, tier=None):
    """Assemble a draft, searching reviewed alternatives when a fit predicate is supplied."""
    pools={role:[] for role in (*HARDWARE_ROLES,'storage_secondary','os','os_secondary')}
    storage_items=[item.strip() for item in str(definition.get('components',{}).get('storage') or '').split('+') if item.strip()]
    for candidate in candidates:
        pending_requirement=_pending_requirement_candidate_matches(candidate,definition)
        if (candidate.get('catalogue_approved') is False
                and not candidate.get('draft_software_candidate') and not pending_requirement):
            continue
        role=candidate['role']
        if not _plausible_role_candidate(role,candidate.get('title')):
            continue
        if delivery_mode is not None and not (candidate.get('delivery_eligibility') or {}).get(delivery_mode,False):
            continue
        constraints=definition.get('constraints') or {}
        # Reconstructed capability profiles can constrain architecture more
        # tightly than legacy benchmark tiers. Unknown facts cannot satisfy it.
        if role in {'cpu','motherboard'} and (socket:=(constraints.get('cpu') or {}).get('socket')):
            required_socket=_infer_cpu_socket(socket) or re.sub(r'[^a-z0-9]','',socket.casefold())
            if _planning_socket(candidate)!=required_socket:
                continue
        if role=='ram' and (memory:=constraints.get('memory')):
            if memory.get('module_type')=='ECC RDIMM' and not re.search(r'\b(?:RDIMM|registered)\b',candidate['title'],re.I):
                continue
            if memory.get('module_type')=='UDIMM' and re.search(r'\b(?:RDIMM|registered|SO[- ]?DIMM)\b',candidate['title'],re.I):
                continue
        if role in pools:
            pools[role].append(candidate)
    def case_is_compatible(chosen, row):
        board = chosen.get('motherboard')
        if board and _is_full_atx_board(board):
            if only_small_atx(row['title']):
                return False
            if case_fit_check is None:
                form_factor = (row.get('engineering') or {}).get('form_factor')
                if form_factor in {'micro_atx', 'mini_itx'} or re.search(
                    r'\ba3\b|\bmini[ -]?itx\b', row['title'], re.I
                ):
                    return False
        return case_fit_check is None or case_fit_check(chosen, row)

    def choices(role,chosen):
        preferred=(storage_items[1] if role=='storage_secondary' and len(storage_items)>1 else
            str(definition.get('components',{}).get('os') or '').split('+',1)[0].strip()
            if role=='os' else
            'Ubuntu 24.04 LTS' if role=='os_secondary' else
            definition.get('components',{}).get(role,''))
        values=sorted(pools[role],key=lambda row:_candidate_key(row,preferred))
        if role in HARDWARE_ROLES:
            def supplier_condition(row):
                offer=row.get('suggested_supplier_offer') or {}
                source=row.get('source_observation') or {}
                return offer.get('condition') or source.get('condition')
            # Do not select a used offer when the exact catalogue role has a
            # current new-condition supplier alternative.
            new_offers=[row for row in values if supplier_condition(row)=='new']
            if new_offers:
                values=new_offers
        if role=='os':
            os_requirement=str(definition.get('components',{}).get('os') or '')
            edition='pro' if re.search(r'\bpro\b',os_requirement,re.I) else 'home'
            # The owner explicitly retained Gamers Outlet as the Windows
            # supplier. Do not silently switch the Playbook to another key
            # seller when a cheaper or otherwise eligible listing exists.
            from urllib.parse import urlsplit
            values=[row for row in values if (urlsplit(str(row.get('source_url') or '')).hostname or '').casefold()
                in {'gamers-outlet.net','www.gamers-outlet.net'}]
            values=[row for row in values if 'windows 11' in row['title'].casefold()
                and re.search(r'\b'+edition+r'\b',row['title'],re.I)]
        if role=='os_secondary':
            values=[row for row in values if 'ubuntu' in row['title'].casefold()
                and '24.04' in row['title']]
        if role in {'cpu','gpu'} and preferred:
            normalise=normalise_cpu if role=='cpu' else normalise_gpu
            target_model=normalise(preferred)
            exact=[row for row in values if normalise(row['title'])==target_model]
            baseline=(performance_baselines or {}).get(role)
            metric=baseline.get('metric') if baseline else None
            target=baseline.get(metric) if baseline and metric else None
            exact_has_authored_source=any(
                _candidate_key(row,preferred)[0]==0
                and ((row.get('suggested_supplier_offer') or {}).get('stock_status')
                    or (row.get('source_observation') or {}).get('stock_status')) in {'available','in_stock'}
                and _planning_socket(row)==_infer_cpu_socket(preferred)
                and (role!='cpu' or 'gpu' in required_roles(definition)
                    or _planning_integrated_graphics(row))
                for row in exact)
            qualified=[]
            if target is not None and baseline.get('benchmark_source'):
                qualified=[row for row in values if
                    (evidence:=row.get('performance_evidence'))
                    and evidence.get('benchmark_source')==baseline['benchmark_source']
                    and (evidence.get('confidence_score') or 0)>=0.8
                    and evidence.get(metric) is not None and evidence[metric]>=target]
            # The authored CPU/GPU benchmark is the minimum segment-fit floor.
            # A priced bestseller below it cannot silently enter this cell.
            if qualified:
                values=qualified
            elif exact_has_authored_source or exact:
                values=exact
            else:
                values=[]
            if role=='gpu':
                from app.services.curated_build_policy import _capacity_gb
                minimum_vram=_capacity_gb(preferred)
                if minimum_vram:
                    values=[row for row in values if (_planning_vram(row) or 0)>=minimum_vram]
        if role in {'cpu','motherboard'}:
            required_socket=_authored_platform_socket(definition,
                str(definition.get('components',{}).get('cpu') or ''))
            if required_socket:
                values=[row for row in values if _planning_socket(row)==required_socket]
        if role=='motherboard':
            required_generation=_authored_memory_generation(definition,
                str(definition.get('components',{}).get('ram') or ''))
            if required_generation:
                values=[row for row in values if _planning_memory_generation(row)==required_generation]
        if role=='cpu' and 'gpu' not in required_roles(definition):
            values=[row for row in values if _planning_integrated_graphics(row)]
        if role=='cpu' and normalise_cpu(preferred)=='5600g':
            # This exact authored integrated-graphics CPU has a fresh Alpha
            # capture in the local catalogue. Prefer it over the OOS OCUK
            # duplicate while keeping the exact-model requirement unchanged.
            alpha=[row for row in values if (row.get('external_listing_id') or '')=='alpha-components:9002'
                and row.get('source_observation',{}).get('stock_status') in {'available','in_stock'}
                and row.get('catalogue_approved')]
            if alpha:
                values=alpha+ [row for row in values if row not in alpha]
        if role in {'ram','storage'}:
            from app.services.curated_build_policy import _capacity_gb
            minimum=_capacity_gb(preferred)
            if minimum:
                if role=='ram':
                    values=[_ram_quantity(row,minimum) for row in values]
                    required_layout=_ram_layout_facts(preferred)
                    required_capacity=minimum
                    required_generation=re.search(r'\bDDR\s*([345])\b',preferred,re.I)
                    required_speed_match=re.search(r'\bDDR\s*[345]\s*[- ]\s*(\d{4,5})\b',preferred,re.I)
                    required_speed=int(required_speed_match.group(1)) if required_speed_match else None
                    required_latency_match=re.search(r'\bCL\s*(\d{1,3})\b',preferred,re.I)
                    required_latency=int(required_latency_match.group(1)) if required_latency_match else None
                    matched=[]
                    for row in values:
                        properties=(row.get('source_observation') or {}).get('product_properties') or {}
                        actual=_ram_layout_facts(row.get('title'),properties,row.get('quantity') or 1)
                        if _candidate_capacity(row)<required_capacity:
                            continue
                        if required_layout['modules'] is not None and actual['modules']!=required_layout['modules']:
                            continue
                        if required_layout['module_gb'] is not None and (actual['module_gb'] is None or actual['module_gb']<required_layout['module_gb']):
                            continue
                        if required_generation and not re.search(r'\bDDR\s*'+required_generation.group(1)+r'\b',row['title'],re.I):
                            continue
                        if required_speed is not None and actual['speed']!=required_speed:
                            continue
                        # At the required memory generation and compatible kit layout,
                        # and rated speed, a lower CAS latency is a valid
                        # equal-or-better substitute (e.g. CL32 for CL38).
                        # A higher latency or an unknown CL must not satisfy
                        # the authored requirement.
                        if required_latency is not None and (actual['cas_latency'] is None
                                or actual['cas_latency']>required_latency):
                            continue
                        matched.append(row)
                    values=matched
                else:
                    values=[row for row in values if _candidate_capacity(row)>=minimum]
        if role=='ram':
            server_memory=bool(re.search(r'\b(?:threadripper|rdimm)\b',
                str(definition.get('components',{}).get('cpu',''))+' '+str(preferred),re.I))
            values=[row for row in values if bool(re.search(r'\bRDIMM\b|registered',row['title'],re.I))==server_memory]
            if minimum:
                # Capacity is a hard authored requirement: choose the smallest
                # kit that satisfies it first, then use fresh stock and cost
                # to break ties. Letting stock priority outrank capacity made
                # an in-stock 128 GB kit displace a stale 32 GB fit in every
                # ordinary desktop build, inflating its BOM by thousands.
                values.sort(key=lambda row:(_candidate_capacity(row)-minimum,*_candidate_key(row,preferred)))
            # Capacity alone cannot replace the authored platform architecture.
            board_generation=_extract_ram_type((chosen.get('motherboard') or {}).get('title',''))
            family=re.search(r'\b(?:LPDDR[345]X?|DDR[345])\b',board_generation or str(preferred),re.I)
            if family:
                values=[row for row in values if re.search(r'\b'+re.escape(family.group())+r'\b',row['title'],re.I)]
            if re.search(r'\b(?:SO[- ]?DIMM|SODIMM)\b',str(preferred),re.I):
                values=[row for row in values if re.search(r'\bSO[- ]?DIMM\b',row['title'],re.I)]
            elif family and not family.group().upper().startswith('LPDDR'):
                values=[row for row in values if not re.search(r'\bSO[- ]?DIMM\b',row['title'],re.I)]
        if role in {'storage','storage_secondary'}:
            # Base build storage is internal; USB/portable offers are not a
            # substitute even when their headline capacity is larger.
            values=[row for row in values if not re.search(r'\b(?:external|portable|USB)\b',row['title'],re.I)]
            values=[row for row in values if re.search(r'\bnvme\b|\bsata\b|\bm\.2\b|\bpcie\b',row['title'],re.I)]
            interface=re.search(r'\b(?:NVMe|SATA)\b',str(preferred),re.I)
            if interface:
                values=[row for row in values if re.search(r'\b'+interface.group()+r'\b',row['title'],re.I)]
            if role=='storage' and minimum:
                values.sort(key=lambda row:((_capacity_gb(row['title']) or minimum)-minimum,
                                            *_candidate_key(row,preferred)))
        if role=='storage_secondary':
            from app.services.curated_build_policy import _capacity_gb
            minimum=_capacity_gb(preferred)
            if minimum:
                values=[row for row in values if (_capacity_gb(row['title']) or 0)>=minimum]
            primary=chosen.get('storage')
            if primary:
                values=[row for row in values if row['variant_id']!=primary['variant_id']
                    and (not row.get('listing_id') or row['listing_id']!=primary.get('listing_id'))]
        if role=='psu':
            requirement = re.search(r'\b(\d{3,4})\s*w\b', preferred, re.I)
            if requirement:
                minimum_watts = int(requirement.group(1))
                def watts(row):
                    labelled = (row.get('engineering') or {}).get('wattage')
                    match = re.search(r'\b(\d{3,4})\s*w\b', row['title'], re.I)
                    try: return int(labelled) if labelled is not None else int(match.group(1)) if match else 0
                    except (ValueError, TypeError): return 0
                values = [row for row in values if watts(row) >= minimum_watts]
        if role=='cooling' and chosen.get('cpu') and _planning_socket(chosen['cpu'])=='str5':
            values=[row for row in values if re.search(r'\b(?:s?tr5|sp6)\b',row['title'],re.I)]
        elif role=='cooling' and chosen.get('cpu'):
            socket=_planning_socket(chosen['cpu'])
            values=[row for row in values if not (row.get('planning_engineering') or {}).get('supported_sockets')
                or socket in row['planning_engineering']['supported_sockets']]
        if role=='case' and chosen.get('cpu') and _planning_socket(chosen['cpu'])=='str5':
            # This authored EEB workstation cannot use a cheap desktop chassis.
            from app.services.playbook_requirement_catalogue import matches_requirement
            def verified_eeb_case(row):
                facts={**(row.get('engineering') or {}),**(row.get('manufacturer_facts') or {})}
                return facts.get('reviewed') is True and any(
                    re.sub(r'[^a-z]','',str(factor).casefold()) in {'ssieeb','eeb'}
                    for factor in facts.get('supported_form_factors',[]))
            values=[row for row in values if matches_requirement('case',row['title'],preferred) or verified_eeb_case(row)]
        if role=='motherboard' and chosen.get('cpu'):
            socket=_planning_socket(chosen['cpu'])
            if socket:
                values=[row for row in values if _planning_socket(row)==socket.casefold()
                    or (_planning_socket(row) is None and _model_tokens(preferred)
                        and _model_tokens(preferred).issubset(_model_tokens(row['title'])))]
        if role=='motherboard':
            required_generation=_authored_memory_generation(definition,
                str(definition.get('components',{}).get('ram') or ''))
            if required_generation:
                values=[row for row in values if _planning_memory_generation(row)==required_generation]
        # Amazon bestsellers define the product pool. Keep platform,
        # performance and capacity requirements above, then let the
        # compatibility checks validate a different selected board.
        if role=='ram' and chosen.get('motherboard'):
            generation=_planning_memory_generation(chosen['motherboard'])
            if generation:
                values=[row for row in values if _extract_ram_type(row['title'])==generation]
        if role=='case':
            values.sort(key=lambda row:(not bool(row.get('manufacturer_facts')),*_candidate_key(row,preferred)))
        if role=='case':
            values = [row for row in values if case_is_compatible(chosen, row)]
            # Prefer compact, affordable cases for lower tiers while retaining
            # every compatible alternative in the reviewable selection list.
            from app.services.playbook_selection import _landed_cost
            tier_name=tier or definition.get('tier')
            if tier_name in {'Budget','Mid-range','High-end'}:
                priced=[row for row in values if _landed_cost(row) is not None]
                if priced:
                    percentile={'Budget':10,'Mid-range':50,'High-end':90}[tier_name]
                    ordered_costs=sorted(_landed_cost(row) for row in priced)
                    target=ordered_costs[max(0,min(len(ordered_costs)-1,
                        (len(ordered_costs)*percentile+99)//100-1))]
                    values=sorted(values,key=lambda row:(
                        _landed_cost(row) is None,
                        abs(_landed_cost(row)-target) if _landed_cost(row) is not None else Decimal('Infinity'),
                        row.get('case_catalogue_id') or 0,row.get('variant_id') or 0))
                else:
                    values=sorted(values,key=lambda row:(row.get('case_catalogue_id') or 0,row.get('variant_id') or 0))
            else:
                values=sorted(values,key=lambda row:(row.get('case_catalogue_id') or 0,row.get('variant_id') or 0))
            saved=next((row for row in values if row.get('variant_id')==preferred_case_variant_id),None)
            if saved is not None:
                values=[saved]+[row for row in values if row is not saved]
            elif values:
                seed=int(hashlib.sha256(str(definition.get('id') or definition.get('name') or '').encode()).hexdigest()[:8],16)
                offset=seed%len(values)
                values=values[offset:]+values[:offset]
            return [{**row,'_selection_trace':{'status':'randomized_compatible_case','tier':tier or definition.get('tier'),
                'role':'case','rule':'stable pseudo-random default among current cases that fit the selected motherboard; compatible alternatives remain selectable',
                'eligible_candidate_count':len(values),'tier_order_position':position,
                'motherboard_variant_id':(chosen.get('motherboard') or {}).get('variant_id')}}
                for position,row in enumerate(values,1)]
        from app.services.playbook_selection import tier_order
        return tier_order(values,role,tier or definition.get('tier'),preferred,
            definition.get('use') or definition.get('segment') or '',
            (performance_baselines or {}).get(role))
    unpinned_choices=choices
    def choices(role,chosen):
        # An authored build may pin the exact catalogue listing for a role
        # (``pins``: role -> listing id). A pin is the owner's explicit pick,
        # so it replaces the ranking and authored-spec filters, but only
        # while that listing is still an eligible candidate in the pool;
        # otherwise the normal ranking applies and the cell reports the gap.
        pin=(definition.get('pins') or {}).get(role)
        # A saved case selection outranks the authored default pin, and a pin
        # is only honoured while the listing has a current supplier and a
        # landed price, so stale or sold-out evidence cannot be pinned past.
        if role=='case' and preferred_case_variant_id is not None:
            pin=None
        if pin is not None:
            from app.services.playbook_selection import _has_current_supplier,_landed_cost
            pinned=[row for row in pools[role] if str(row.get('listing_id'))==str(pin)
                and _has_current_supplier(row) and _landed_cost(row) is not None]
            if role=='motherboard' and chosen.get('cpu'):
                # A pinned board never overrides the socket of the CPU that
                # was actually selected; otherwise a substituted CPU would
                # be priced on an incompatible board.
                cpu_socket=_planning_socket(chosen['cpu'])
                pinned=[row for row in pinned if not cpu_socket
                    or _planning_socket(row)==cpu_socket]
            if role=='ram' and chosen.get('motherboard'):
                family=_planning_memory_generation(chosen['motherboard'])
                if family:
                    pinned=[row for row in pinned if _extract_ram_type(row['title']) in (None,family)]
            if role=='case':
                pinned = [row for row in pinned if case_is_compatible(chosen, row)]
            if pinned:
                row=deepcopy(sorted(pinned,key=lambda row:_candidate_key(row,''))[0])
                row['_selection_trace']={'status':'authored_pin','role':role,'tier':tier or definition.get('tier'),
                    'rule':'authored build pins this catalogue listing; it is used while the listing is an eligible candidate'}
                return [row]
        return unpinned_choices(role,chosen)
    chosen={};blockers=[]
    from app.services.playbook_selection import _has_current_supplier
    roles=required_parts(definition)
    for role in roles:
        values=choices(role,chosen)
        if values:chosen[role]=deepcopy(values[0])
        elif not pools[role]:
            blockers.append(f'No exact-ASIN current Amazon bestseller {role} product with a linked supplier listing is eligible for this cell')
        elif tier in {'Budget','Mid-range'} and any(_has_current_supplier(row) for row in pools[role]):
            blockers.append(f'No current segment-fit {role} product has a verified landed item price and postage basis for the {tier} tier')
        elif tier in {'Budget','Mid-range'}:
            blockers.append(f'No fresh active supplier listing is available for the segment-fit {role} candidates')
        elif tier=='High-end' and role in {'cpu','gpu'}:
            blockers.append(f'No comparable same-source, high-confidence {role.upper()} benchmark meets this cell performance floor')
        else:
            blockers.append(f"No {role} candidate meets this cell's authored platform, capacity or physical-fit requirements")
    if fit_check is None:
        return chosen,blockers
    # Only core compatibility roles need reviewed engineering input for the
    # publication gate. Storage, cooling and PSU measurement gaps stay visible
    # as workshop work and must not exhaust the compatible-candidate search.
    core_roles={'cpu','motherboard','ram','gpu'}
    if any(not any((row.get('engineering') or {}).get('reviewed') is True
            or (row.get('manufacturer_facts') or {}).get('reviewed') is True
            for row in pools[role])
            for role in roles if role in core_roles):
        return chosen,blockers
    # Check motherboard-to-case fit before walking combinations of storage,
    # PSU, cooling and software, which do not change the Playbook gate.
    search_roles=tuple(role for role in ('cpu','motherboard','ram','gpu','case') if role in roles)+tuple(
        role for role in roles if role not in core_roles and role!='case')
    remaining=search_limit
    def search(index,selected):
        nonlocal remaining
        if index==len(search_roles):return deepcopy(selected) if fit_check(selected,True) else None
        role=search_roles[index]
        for value in choices(role,selected):
            if role in core_roles and not (
                    (value.get('engineering') or {}).get('reviewed') is True
                    or (value.get('manufacturer_facts') or {}).get('reviewed') is True):
                continue
            if remaining<=0:return None
            remaining-=1
            selected[role]=value
            if fit_check(selected,False):
                result=search(index+1,selected)
                if result is not None:return result
            selected.pop(role,None)
        return None
    compatible=search(0,{})
    if compatible is not None:return compatible,[]
    blockers.append('Compatible catalogue search reached its bounded search limit' if remaining<=0
        else 'No fully verified compatible catalogue combination meets this cell requirements')
    return chosen,blockers


def automatic_policy(parts, definition, parent, settings, *, definition_sha256_override=None,
        include_market=True, version=1, repricing_targets=None):
    from app.schemas.commercial_quote import CellCommercialPolicy
    from app.services.commercial_quote_evidence import definition_hash
    landed=sum((_decimal(part.get('landed_gbp')) or Decimal(0) for part in parts.values()),Decimal(0))
    floor,margin=APPROVED_TIER_FLOORS[definition['tier']]
    floor=Decimal(floor)
    target=max(floor,_decimal((parent.profit_strategy or {}).get('target_profit_gbp')) or floor)
    courier=_decimal(getattr(settings,'opportunity_delivery_fallback_gbp',None))
    if courier is None:
        courier = Decimal('20.00')
    if not parts:
        return None
    modes={}
    for mode in MODES:
        configured_days=getattr(settings,{'fast_track':'speedy_curated_custom_days','standard':'standard_curated_custom_days','flexible':'flexible_curated_custom_days'}[mode],None)
        target_days=(None if mode=='flexible' else configured_days
            if isinstance(configured_days,int) and not isinstance(configured_days,bool) else None)
        if mode=='flexible':
            # Flexible is explicitly unpromised; its arrival estimate is internal
            # sourcing evidence and the legacy settings field is not a gate.
            target_days=None
        if mode!='flexible' and (not isinstance(target_days,int) or isinstance(target_days,bool) or target_days<1):
            return None
        modes[mode]={'costs':{'build_labour':'0.00','packaging':'6.00','outbound_delivery':_money(courier),
            'insurance':'15.00','payment_fixed':'0.20','expected_failure_cost':'0.00',
            'allocated_overhead':_money(landed*Decimal('.10')),'other_variable_costs':'0.00'},
            'minimum_contribution_gbp':str(floor if mode=='flexible' else target),
            'minimum_margin_fraction':margin,
            'repricing_price_gbp':str((repricing_targets or {}).get(mode)) if (repricing_targets or {}).get(mode) is not None else None,
            'premium_gbp':str(getattr(settings,'speedy_delivery_price_gbp',0) if mode=='fast_track' else 0),
            'workshop_working_days':BUILD_WORKING_DAYS,'courier_working_days':COURIER_WORKING_DAYS[mode],
            'maximum_delivery_working_days':None if mode=='flexible' else target_days}
    mappings={part['slot_id']:(part['variant_id'],f"variant:{part['variant_id']}") for role,part in parts.items() if role!='case'}
    case=parts.get('case') or {}
    case_id=case.get('case_catalogue_id')
    case_key=f'case:{case_id}' if case_id else f"variant:{case.get('variant_id')}"
    from app.services.playbook_market import approved_market
    market = approved_market(parent, definition, parts) if include_market else None
    market_policy = {key: market.get(key) for key in ('condition','sold_median_gbp','sold_p75_gbp',
        'sold_sample_size','minimum_sold_sample_size','cap_method','observed_at',
        'evidence_source','evidence_ref')} if market else None
    return CellCommercialPolicy.model_validate({'version':version,
        'definition_sha256':definition_sha256_override or definition_hash(definition),
        'required_part_keys':[value[1] for value in mappings.values()]+([case_key] if case else []),
        'part_quantities':{f"variant:{part['variant_id']}":part['quantity']
            for role,part in parts.items() if role!='case' and (part.get('quantity') or 1)>1},
        'condition':'new','vat_rate':'0','payment_rate':'.0315','warranty_rate':'.05','returns_rate':'.02',
        'market':market_policy,'market_tolerance_fraction':'0','modes':modes,'checkout_enabled':False,
        'checkout_slot_parts':mappings,'checkout_case':(case_id,case_key) if case_id else None,
        'enabled_modes':list(MODES)})


def publication_delivery_policy(policy, offer):
    """Publish only reviewed available paces; the catalogue's base pace is Standard."""
    delivery=offer.get('delivery_products') or {}
    enabled=[]
    for mode in MODES:
        quote=delivery.get(mode) or {}
        price=_decimal(quote.get('recommended_price_gbp'))
        if quote.get('available') is True and price is not None and price.is_finite() and price>0:
            enabled.append(mode)
    if 'standard' not in enabled:
        raise HTTPException(409,'Standard delivery must be available before publishing the build')
    return policy.model_copy(update={'enabled_modes':enabled})


def _missing_evidence_reason(part, source, mode):
    """Say exactly which supplier fact is missing instead of a catch-all."""
    if part.get('pace_source_missing'):
        return 'no current supplier offer meets this pace'
    if not source:
        return 'no supplier offer captured'
    if not source.get('active_listing'):
        return 'listing is not active'
    if source.get('stock_status')!='available':
        return f"not in stock (status: {source.get('stock_status') or 'unknown'})"
    if not source.get('fresh'):
        return f"offer is older than 24 hours (last captured {source.get('observed_at') or 'never'})"
    if source.get('condition') not in (None,'new'):
        return f"only a {source.get('condition')} offer is available; a new one is preferred"
    days=source.get('delivery_working_days')
    if not isinstance(days,int) or isinstance(days,bool):
        return 'no delivery estimate on the offer'
    return f"arrival estimate ({source.get('delivery_estimate_source') or 'unlabelled'}) is not trusted for {mode.replace('_',' ')}"


def component_delivery_eligibility(part, policy):

    # Use the same fresh, exact new supplier capture that will be promoted into
    # the draft. The catalogue page can still describe an older/used offer for
    # this product; letting that stale snapshot decide delivery eligibility can
    # incorrectly discard the authored CPU (or another exact part) during the
    # Standard-mode reassembly.
    source=_current_suggested_supplier_source(part) or part.get('source_observation') or {}
    current=source.get('fresh') and source.get('active_listing') and source.get('stock_status')=='available'
    days,estimate_source=_supplier_arrival_estimate(part,source)
    from app.services.playbook_pace_sources import arrival_qualifies
    limits={**SUPPLIER_ARRIVAL_WINDOW,'flexible':None}
    return {mode:bool(current and mode in limits and (limits[mode] is None
        or arrival_qualifies(source,mode) and days is not None and 0<=days<=limits[mode]))
        for mode in policy.modes}


def _supplier_arrival_estimate(part, source=None):
    """Use captured arrival days or the saved vendor default, never a postage value."""
    source=source if isinstance(source,dict) else part.get('source_observation') or {}
    days=source.get('delivery_working_days')
    if isinstance(days,int) and not isinstance(days,bool) and days>=0:
        return days,source.get('delivery_estimate_source') or 'captured listing estimate'
    suggested=part.get('suggested_supplier_offer') or {}
    url=source.get('url') or suggested.get('url') or part.get('source_url') or ''
    vendor=source.get('source') or suggested.get('source') or ''
    # Prefer the marketplace host to a merchant/seller label from the page.
    # For example, an Amazon offer may name the third-party seller as source.
    try:
        host=(urlsplit(str(url)).hostname or '').casefold()
    except ValueError:
        host=''
    if host=='amazon.co.uk' or host.endswith('.amazon.co.uk'):
        vendor='Amazon UK'
    elif host=='ebay.co.uk' or host.endswith('.ebay.co.uk') or host=='ebay.com' or host.endswith('.ebay.com'):
        vendor='eBay'
    elif host=='vinted.co.uk' or host.endswith('.vinted.co.uk'):
        vendor='Vinted'
    elif host=='alibaba.com' or host.endswith('.alibaba.com'):
        vendor='Alibaba'
    if not vendor and url:
        vendor=host
    if not vendor:
        # The normal retail fallback is three working days. A missing vendor
        # identity cannot prove delivery eligibility, but it should not leave
        # an empty ETA or be confused with a postage charge.
        return 3,'general_supplier_default'
    prime=source.get('prime_eligible')
    if prime is None:
        prime=suggested.get('prime_eligible')
    from app.services.commerce_pricing import estimate_delivery_working_days
    return estimate_delivery_working_days(str(vendor),None,prime)


def _store_supplier_arrival_default(part):
    """Add the applicable vendor ETA to the proposal, keeping it labelled as an estimate."""
    source=part.get('source_observation')
    if not isinstance(source,dict):
        return
    days=source.get('delivery_working_days')
    if isinstance(days,int) and not isinstance(days,bool) and days>=0:
        return
    days,estimate_source=_supplier_arrival_estimate(part,source)
    if days is not None:
        part['source_observation']={**source,'delivery_working_days':days,
            'delivery_estimate_source':estimate_source or 'vendor_default'}


def _parts_for_delivery_pace(parts, mode, pace_sources):
    """Price the exact BOM from the best current supplier source for one pace.

    ``component_pace_sources`` has already enforced exact identity, freshness,
    stock, condition, vendor, postage, and delivery eligibility. Keep the
    selected component variants fixed while allowing the supplier offer (and
    therefore the landed cost) to differ by delivery pace.
    """
    selected = {role: dict(part) for role, part in parts.items()}
    if pace_sources is None:
        return selected
    offers = pace_sources.get(mode) or []
    by_role = {str(option.get('role')): option for option in offers}
    for role, part in selected.items():
        option = by_role.get(str(role))
        same_variant = bool(option and option.get('variant_id') == part.get('variant_id'))
        sources = list(option.get('sources') or []) if same_variant and option.get('available') else []
        if mode == 'flexible':
            # Flexible may attempt an auction for up to a week, but its price
            # must be safe if no auction is won. Base the quote on a confirmed
            # fixed-price/retail fallback, never an unawarded auction amount.
            fallbacks = [source for source in sources
                if str(source.get('listing_type') or '').casefold() in {
                    'buy_it_now', 'fixed_price', 'retail', 'software_download'}]
            if not fallbacks:
                standard_option = next((row for row in pace_sources.get('standard', [])
                    if row.get('role') == role and row.get('variant_id') == part.get('variant_id')), None)
                fallbacks = list(standard_option.get('sources') or []) if standard_option else []
            sources = fallbacks
        if not sources:
            part['source_observation'] = {'fresh': False, 'active_listing': False,
                'stock_status': 'unknown', 'condition': None}
            part['suggested_supplier_offer'] = None
            part['pace_source_missing'] = True
            continue
        source = min(sources, key=lambda row: (
            _decimal(row.get('item_gbp')) is None,
            (_decimal(row.get('item_gbp')) or Decimal('Infinity'))
            + (_decimal(row.get('delivery_gbp')) or Decimal(0))))
        item = _decimal(source.get('item_gbp'))
        postage = _decimal(source.get('delivery_gbp'))
        official_free_software = False
        if str(role).startswith('os') and item == 0 and postage == 0:
            from urllib.parse import urlsplit
            try:
                official_free_software = (
                    urlsplit(str(source.get('url') or '')).hostname == 'releases.ubuntu.com'
                    and source.get('source') == 'Ubuntu'
                    and source.get('listing_type') == 'software_download')
            except ValueError:
                official_free_software = False
        if (item is None or item < 0 or (item == 0 and not official_free_software)
                or postage is None or postage < 0):
            part['source_observation'] = {'fresh': False, 'active_listing': False,
                'stock_status': 'unknown', 'condition': None}
            part['suggested_supplier_offer'] = None
            part['pace_source_missing'] = True
            continue
        quantity = int(option.get('quantity') or part.get('quantity') or 1)
        if quantity < 1:
            quantity = 1
        item_total = item * quantity
        postage_total = postage * quantity
        snapshot = {**source, 'fresh': True, 'active_listing': True,
            'stock_status': 'available', 'condition': 'new', 'listing_type': 'buy_it_now',
            'commercial_capture_verified': True}
        part.update(listing_price_gbp=_money(item_total),
            unit_price_gbp=_money(item),
            supplier_postage_gbp=_money(postage_total) if source.get('postage_verified') is True else None,
            supplier_postage_assumption=(None if source.get('postage_verified') is True
                else source.get('postage_assumption') or 'owner-approved-zero-fallback'),
            source_url=source.get('url'), source_observation=snapshot,
            suggested_supplier_offer=None, pace_source_missing=False)
    return selected


def _eligible_flexible_auctions(parts, pace_sources, *, now=None):
    """Return exact selected-part auctions that are active and end within 7 days."""
    now=now or datetime.now(timezone.utc)
    latest=now+timedelta(days=7)
    eligible=[]
    for option in (pace_sources or {}).get('flexible',[]):
        role=option.get('role')
        selected=parts.get(role)
        if (not option.get('available') or selected is None
                or option.get('variant_id')!=selected.get('variant_id')):
            continue
        for source in option.get('sources') or []:
            if str(source.get('listing_type') or '').casefold()!='auction':
                continue
            try:
                ends_at=datetime.fromisoformat(str(source['listing_ends_at']).replace('Z','+00:00'))
            except (KeyError,TypeError,ValueError):
                continue
            if ends_at.tzinfo is None:
                continue
            ends_at=ends_at.astimezone(timezone.utc)
            if not now<ends_at<=latest or not source.get('url'):
                continue
            eligible.append({'role':role,'variant_id':option.get('variant_id'),
                'source':source.get('source'),'url':source['url'],
                'item_gbp':source.get('item_gbp'),'delivery_working_days':source.get('delivery_working_days'),
                'listing_ends_at':ends_at.isoformat()})
    return eligible


def estimate_delivery_products(parts, definition, parent, settings, *, pace_sources=None, apply_repricing=False):
    from app.services.playbook_commercial_quote import mode_economics
    required=set(required_parts(definition))
    allowed_roles=required | ({'wireless_adapter'} if 'wireless_adapter' in parts else set())
    missing_roles=required-set(parts)
    if missing_roles or set(parts)!=allowed_roles:
        reason='Current exact supplier data is missing: '+', '.join(
            [f'{role}: catalogue product' for role in sorted(missing_roles)] or ['complete landed costs'])
        return {mode:{'available':False,'recommended_price_gbp':None,
                     'reason':reason} for mode in MODES}
    outputs={}
    for mode in MODES:
        mode_parts=_parts_for_delivery_pace(parts,mode,pace_sources)
        missing_prices=[role for role,part in mode_parts.items()
            if _decimal(part.get('listing_price_gbp')) is None]
        if missing_prices:
            outputs[mode]={'available':False,'recommended_price_gbp':None,
                'reason':'Current exact supplier item price is missing for: '+', '.join(sorted(missing_prices))}
            continue
        # Unknown inbound postage remains a labelled £0 costing fallback.
        landed=sum((_decimal(part.get('listing_price_gbp')) or Decimal(0))
            + (_decimal(part.get('supplier_postage_gbp')) or Decimal(0))
            for part in mode_parts.values())
        repricing_targets={}
        if apply_repricing:
            baseline=_baseline_for_repricing(parent,definition['id'])
            position=_cumulative_repricing_position(baseline,mode,
                {'component_pace_options':pace_sources or {}},threshold=Decimal('0.05')) if baseline else None
            if position is not None and position.get('repricing_price_gbp') is not None:
                repricing_targets[mode]=position['repricing_price_gbp']
        policy=automatic_policy(mode_parts,definition,parent,settings,repricing_targets=repricing_targets)
        if policy is None:
            outputs[mode]={'available':False,'recommended_price_gbp':None,
                'reason':'Automatic business rule refresh is required'}
            continue
        ineligible=[role for role,part in mode_parts.items()
            if part.get('pace_source_missing') or not component_delivery_eligibility(part,policy)[mode]]
        ineligible_details=[]
        for role in ineligible:
            source=(mode_parts[role].get('source_observation') or {})
            days,arrival_source=_supplier_arrival_estimate(mode_parts[role],source)
            if (source.get('fresh') and source.get('active_listing')
                    and source.get('stock_status')=='available'
                    and isinstance(days,int) and not isinstance(days,bool) and days>=0):
                estimate=arrival_source or 'supplier estimate'
                commitment=policy.modes[mode].maximum_delivery_working_days
                ineligible_details.append(
                    f"{role} ({days} working-day arrival from {estimate}; the selected delivery option cannot meet its {commitment}-working-day total after build and courier)"
                )
            else:
                ineligible_details.append(f'{role} ({_missing_evidence_reason(mode_parts[role],source,mode)})')
        postage_assumptions=[f"{part.get('role') or role}: £0.00 fallback" for role,part in mode_parts.items()
            if (part.get('supplier_postage_assumption')=='owner-approved-zero-fallback'
                or (part.get('source_observation') or {}).get('postage_verified') is not True)]
        if ineligible:
            economics=mode_economics(policy,policy.modes[mode],landed)
            outputs[mode]={'available':False,'recommended_price_gbp':None,
                'estimated_profit_gbp':_money(economics['contribution']),
                'profit_floor_gbp':_money(economics['floor']),
                'estimated_total_cost_gbp':_money(economics['true_cost']),
                'maximum_delivery_working_days':policy.modes[mode].maximum_delivery_working_days,
                'ineligible_component_roles':ineligible,
                'reason':'This delivery option is unavailable because: '+', '.join(ineligible_details),
                'postage_assumptions':postage_assumptions,
                'cost_basis':'owner_approved_pilot_and_current_application_delivery_allowance'}
            supplier_times=[_supplier_arrival_estimate(part)[0] for part in mode_parts.values()]
            supplier_days=max(supplier_times) if supplier_times and all(
                isinstance(days,int) and not isinstance(days,bool) and days>=0 for days in supplier_times) else None
            rule=policy.modes[mode]
            outputs[mode].update(supplier_arrival_working_days=supplier_days,
                workshop_wait_working_days=None,workshop_working_days=rule.workshop_working_days,
                courier_working_days=rule.courier_working_days,
                maximum_delivery_working_days=rule.maximum_delivery_working_days,
                delivery_promised=mode!='flexible',
                estimated_delivery_working_days=(supplier_days+rule.workshop_working_days+rule.courier_working_days)
                    if mode!='flexible' and supplier_days is not None else None,
                expected_delivery_working_days=(supplier_days+rule.workshop_working_days+rule.courier_working_days)
                    if mode!='flexible' and supplier_days is not None else None,
                timing_basis='proposed_from_delivery_target' if mode!='flexible' else 'flexible_vendor_fallback')
            continue
        economics=mode_economics(policy,policy.modes[mode],landed)
        price=economics['price'];profit=economics['contribution']
        if definition.get('tier') == 'High-end' and mode == 'standard' and (
                policy.market is not None and policy.market.sold_p75_gbp is not None
                and price > policy.market.sold_p75_gbp):
            outputs[mode]={'available':False,'recommended_price_gbp':None,'estimated_profit_gbp':None,
                'profit_floor_gbp':_money(economics['floor']),
                'market_cap_gbp':_money(policy.market.sold_p75_gbp),
                'estimated_total_cost_gbp':_money(economics['true_cost']),
                'reason':'Full cost and approved margin floor exceed the reviewed sold-price P75; revise the build or leave unpublished'}
            continue
        outputs[mode]={'available':True,'recommended_price_gbp':_money(price),
            'estimated_profit_gbp':_money(profit),'estimated_margin_fraction':str(profit/economics['net']),
            'profit_floor_gbp':_money(economics['floor']),
            'estimated_total_cost_gbp':_money(economics['true_cost']),
            'net_revenue_gbp':_money(economics['net']),
            'vat_gbp':_money(price-economics['net']),
            'costs':{**{key:str(value) for key,value in policy.modes[mode].costs.model_dump().items()},
                'parts_and_supplier_postage_gbp':_money(landed),
                **{key:str(value) for key,value in economics['charges'].items()}},
            'reason':'Proposed from current item costs; unknown supplier postage defaults to £0.00. Source availability, delivery ETA and compatibility must pass before approval.',
            'pricing_basis':('full_cost_plus_approved_margin_fallback' if definition.get('tier')=='High-end'
                and mode=='standard' and (policy.market is None or policy.market.sold_p75_gbp is None)
                else 'full_cost_plus_approved_margin'),
            'market_evidence_note':('No reviewed eight-sale complete-PC P75 is available; this draft uses the approved full-cost margin floor.'
                if definition.get('tier')=='High-end' and mode=='standard'
                and (policy.market is None or policy.market.sold_p75_gbp is None) else None),
            'postage_assumptions':postage_assumptions,
            'cost_basis':'owner_approved_pilot_and_current_application_delivery_allowance'}
        supplier_times=[_supplier_arrival_estimate(part)[0] for part in mode_parts.values()]
        supplier_days=max(supplier_times) if supplier_times and all(
            isinstance(days,int) and not isinstance(days,bool) and days>=0 for days in supplier_times) else None
        rule=policy.modes[mode]
        product=outputs[mode]
        auction_options=(_eligible_flexible_auctions(mode_parts,pace_sources)
            if mode=='flexible' and pace_sources is not None else [])
        flexible_expected=(17 if auction_options else
            supplier_days+rule.workshop_working_days+rule.courier_working_days
            if supplier_days is not None else None)
        product.update(supplier_arrival_working_days=supplier_days,workshop_wait_working_days=None,
            workshop_working_days=rule.workshop_working_days,courier_working_days=rule.courier_working_days,
            maximum_delivery_working_days=rule.maximum_delivery_working_days,
            delivery_promised=mode!='flexible',
            estimated_delivery_working_days=(supplier_days+rule.workshop_working_days+rule.courier_working_days)
                if mode!='flexible' and supplier_days is not None else (flexible_expected if mode=='flexible' else None),
            expected_delivery_working_days=(supplier_days+rule.workshop_working_days+rule.courier_working_days)
                if mode!='flexible' and supplier_days is not None else (flexible_expected if mode=='flexible' else None),
            timing_basis=(('flexible_auction_then_vendor_fallback' if auction_options else 'flexible_vendor_fallback') if mode=='flexible'
                else 'proposed_from_delivery_target'),
            selected_supplier_sources=[{'role':role,'variant_id':part.get('variant_id'),
                'url':(part.get('source_observation') or {}).get('url'),
                'source':(part.get('source_observation') or {}).get('source'),
                'listing_type':(part.get('source_observation') or {}).get('listing_type'),
                'item_gbp':part.get('listing_price_gbp'),
                'delivery_gbp':(part.get('source_observation') or {}).get('delivery_gbp'),
                'postage_verified':(part.get('source_observation') or {}).get('postage_verified'),
                'delivery_working_days':_supplier_arrival_estimate(part)[0]}
                for role,part in mode_parts.items()])
        if mode == 'flexible':
            product['auction_options']=auction_options
    standard_price=outputs['standard']['recommended_price_gbp']
    standard=Decimal(standard_price) if standard_price is not None else None
    for mode,offer in outputs.items():
        offer['difference_from_standard_gbp']=_money(Decimal(offer['recommended_price_gbp'])-standard) if standard is not None and offer['recommended_price_gbp'] is not None else None
    return outputs


async def _catalogue_candidates(db,parent_id,catalogue,source_cache=None,variant_ids=None):
    source_cache={} if source_cache is None else source_cache
    from sqlalchemy import or_
    filters=[
        PlaybookSlot.playbook_id==parent_id,
        CatalogueVariant.curated_for_builds.is_(True),
        CatalogueVariant.status.in_(('active','pending_review')),
        or_(Listing.price.is_(None),Listing.price>0,(PlaybookSlot.slot_type=='os_secondary')&(Listing.price==0)),
        Listing.status=='active',
    ]
    if variant_ids is not None:
        # Release reassessment must use the exact BOM just reviewed; an empty
        # set deliberately returns no candidates rather than widening scope.
        filters.append(CatalogueVariant.id.in_(set(variant_ids)))
    rows=(await db.execute(select(CatalogueVariant,Listing,PlaybookSlot).join(Listing,Listing.id==CatalogueVariant.listing_id)
        .join(PlaybookSlot,PlaybookSlot.id==CatalogueVariant.slot_id).where(*filters))).all()
    # Reuse only exact, human-reviewed reference-board evidence. Fuzzy board
    # matches are useful for exploratory configurator warnings, but cannot
    # certify a Playbook component for sale.
    board_specs=(await db.execute(select(MotherboardSpec).where(MotherboardSpec.reviewed.is_(True)))).scalars().all()
    grouped={role:[] for role in (*HARDWARE_ROLES,'storage_secondary','os','os_secondary','wireless_adapter')}
    for variant,listing,slot in rows:
        if slot.slot_type not in grouped:
            continue
        bestseller=(listing.raw_specs or {}).get('bestseller') or {}
        grouped[slot.slot_type].append((variant,listing,slot,bestseller))
    selected=[]
    for role,items in grouped.items():
        if role in HARDWARE_ROLES or role=='storage_secondary':
            eligible=[]
            for row in items:
                variant,listing,slot,bestseller=row
                raw=listing.raw_specs if isinstance(listing.raw_specs,dict) else {}
                range_reason=raw.get('curated_range') if isinstance(raw.get('curated_range'),dict) else {}
                asin=str(bestseller.get('asin') or amazon_asin(listing.url) or '').upper()
                rank=bestseller.get('rank')

                source_url=bestseller.get('url') or listing.url
                from app.services.playbook_selection import (authored_requirement_candidate_allowed,
                    bestseller_candidate_allowed)
                pin=raw.get('curated_range_pin')
                requirement_source=raw.get('playbook_requirement_source')
                authored_requirement=authored_requirement_candidate_allowed(
                    slot_role=slot.slot_type,listing_url=listing.url,range_pin=pin,
                    requirement_source=requirement_source)
                if authored_requirement or bestseller_candidate_allowed(asin=asin,
                        linked_asin=amazon_asin(source_url),rank=rank,
                        rank_current=bestseller.get('rank_current') is True,
                        range_reason=range_reason):
                    eligible.append(row)
            items=eligible
        items.sort(key=lambda row:(row[0].status!='active',row[3].get('rank') or 10000,
            row[1].price is None, row[1].price if row[1].price is not None else 0, row[0].id))
        # Rank is a tie-break, not a source-pool cap: evaluate every eligible
        # current product so items beyond rank 20/100 remain selectable.
        for variant,listing,slot,bestseller in items:
            if not _plausible_role_candidate(slot.slot_type,listing.title):
                continue
            if slot.slot_type=='os' and not _verified_windows_licence_listing(listing):
                continue
            raw=listing.raw_specs if isinstance(listing.raw_specs,dict) else {}
            free_software=raw.get('playbook_free_software')
            if slot.slot_type=='os_secondary' and listing.price==0 and not (
                    isinstance(free_software,dict) and free_software.get('kind')=='official_free_os_download'):
                continue
            selected.append((role,variant,listing,slot,bestseller,raw,free_software))
    pending=[row[2] for row in selected if row[2].id not in source_cache]
    if pending:
        source_cache.update(await source_preview_many(db,pending))
    from app.services.shared_variant_assets import final_assets_by_variant, approved_model_photos
    from app.services.curated_media import media_urls
    ready_assets=await final_assets_by_variant(db,[variant for _,variant,*_ in selected],
        allow_pending_review=True)
    ready_ids=set(ready_assets)
    external_ids={listing.external_id for _,_,listing,_,_,_,_ in selected}
    catalogue_identities={}
    cpk_identities={}
    bestseller_cpks={str(row[4].get('cpk')) for row in selected
        if isinstance(row[4],dict) and row[4].get('cpk') and not str(row[4].get('cpk')).startswith('asin:')}
    if external_ids:
        identity_query=text("""
            SELECT listing_id,cpk,cpk_data,cpk_confidence
            FROM gem_radar_listing_cpk
            WHERE listing_id IN :listing_ids OR cpk IN :cpks
        """).bindparams(bindparam('listing_ids', expanding=True), bindparam('cpks', expanding=True))
        identity_rows=(await db.execute(identity_query,
            {'listing_ids':list(external_ids),'cpks':list(bestseller_cpks)})).mappings().all()
        catalogue_identities={row['listing_id']:dict(row) for row in identity_rows}
        for identity_row in identity_rows:
            if identity_row['cpk']:
                cpk_identities.setdefault(identity_row['cpk'],[]).append(dict(identity_row))
    from app.services.catalogue_cpk import identity_is_usable
    candidates=[]
    import asyncio
    for position, (role,variant,listing,slot,bestseller,raw,free_software) in enumerate(selected):
        if position % 32 == 0:
            await asyncio.sleep(0)
        if isinstance(free_software,dict) and free_software.get('kind')=='official_free_os_download':
            from app.services.commercial_readiness import official_free_software_preview
            source=official_free_software_preview(listing,free_software)
        else:
            source=source_cache.get(listing.id)
            if source is None and raw.get('playbook_requirement_source'):
                source={**raw['playbook_requirement_source'],'source':listing.source_name,
                    'fresh':False,'commercial_capture_verified':False}
        licence_review=(raw.get('playbook_licence_source_review')
            if isinstance(raw.get('playbook_licence_source_review'),dict) else {})
        software_customer_offering_enabled=_software_customer_offering_is_enabled(
            role,source,licence_review)
        # Fresh source price/postage is authoritative for procurement. When
        # absent, the linked listing's own price remains estimate-only.
        item,postage,source_price_verified=_candidate_source_prices(listing.price,source)
        invalidate_conflicting_product_engineering(listing,role)
        engineering=engineering_specs(listing.raw_specs)
        if role=='motherboard':
            from app.services.motherboard_matching import match_exact_reviewed_motherboard_spec
            board=match_exact_reviewed_motherboard_spec(listing.title,board_specs)
            if board:
                reference={'socket':board.socket,'ram_type':board.ram_type,'ram_slots':board.ram_slots,
                    'form_factor':board.form_factor,'m2_slots':board.m2_slots,'reviewed':True}
                if isinstance(board.pcie_x16_slots,int) and board.pcie_x16_slots>0:
                    reference['gpu_interfaces']=['pcie']
                capture=((board.raw_ai_response or {}).get('manufacturer_source_capture') or {})
                capture_evidence=capture.get('field_evidence') or {}
                wireless_evidence=str(capture_evidence.get('wifi') or '')
                wireless_url=str(capture.get('source_url') or '')
                wireless_host=(urlsplit(wireless_url).hostname or '').casefold()
                if (board.wifi is True and re.search(r'\bbluetooth\b',wireless_evidence,re.I)
                        and wireless_host in {'asus.com','www.asus.com','rog.asus.com',
                                              'msi.com','www.msi.com'}):
                    reference.update(wifi=True,bluetooth=True,wireless_reference_url=wireless_url)
                # A conflict between two approved records is still unknown
                # to this service; never silently choose one source.
                suggestion=_playbook_engineering_suggestion(listing,role)
                source_values=(suggestion or {}).get('suggested_specs') or {}
                source_conflicts=set((suggestion or {}).get('conflicted_fields') or []).intersection(reference)
                invalidation=((listing.raw_specs or {}).get('configurator') or {}).get('review_invalidation') or {}
                mismatches={key for key,value in reference.items() if key!='reviewed' and value is not None
                    and (key in engineering and engineering[key]!=value
                        or key in source_values and source_values[key]!=value)}
                if not source_conflicts and not mismatches and not invalidation:
                    engineering={**engineering,**{key:value for key,value in reference.items() if value is not None},
                        'engineering_reference':f'motherboard_specs:{board.canonical_model}'}
                else:
                    engineering={**engineering,'reviewed':False,
                        'reference_conflicts':sorted(source_conflicts|mismatches
                            |set(invalidation.get('conflicted_fields') or []))}
        from app.services.playbook_component_facts import resolve_primary_engineering
        engineering=resolve_primary_engineering({'role':role,'title':listing.title,
            'asin':amazon_asin(listing.url),
            'engineering':engineering})
        invalidation=((listing.raw_specs or {}).get('configurator') or {}).get('review_invalidation') or {}
        if invalidation:
            engineering={**engineering,'reviewed':False,
                'reference_conflicts':sorted(set(engineering.get('reference_conflicts') or [])
                    |set(invalidation.get('conflicted_fields') or []))}
        engineering=_apply_exact_source_core_engineering(role,listing,source,engineering)
        identity=catalogue_identities.get(listing.external_id) or {}
        identity_data=identity.get('cpk_data') or {}
        product_cpk=(identity.get('cpk') if identity.get('cpk')
                     and identity_is_usable(listing.title,identity_data,{role}) else None)
        # Amazon's bestseller CPK links this durable product anchor to
        # supplier observations. Reuse only a unique, valid identity.
        if not product_cpk:
            amazon_cpk=bestseller.get('cpk') if isinstance(bestseller,dict) else None
            matching=[row for row in cpk_identities.get(amazon_cpk,[])
                if identity_is_usable(listing.title,row.get('cpk_data') or {},{role})] if amazon_cpk else []
            unique_cpks={row.get('cpk') for row in matching if row.get('cpk')}
            unique_data={json.dumps(row.get('cpk_data') or {},sort_keys=True,default=str) for row in matching}
            if len(unique_cpks)==1 and len(unique_data)==1:
                product_cpk=next(iter(unique_cpks))
                identity_data=matching[0].get('cpk_data') or {}
            elif amazon_cpk and not cpk_identities.get(amazon_cpk):
                # Retain the ASIN observation's source CPK when no identity
                # row exists yet. Supplier metadata is validated below before
                # it can populate or update this canonical identity.
                product_cpk=amazon_cpk
        requirement_source=raw.get('playbook_requirement_source') or {}
        requirement_discovery=raw.get('playbook_requirement_discovery') or {}
        discovered_bestseller=requirement_discovery.get('source')=='amazon_bestseller'
        bestseller_asin=bestseller.get('asin') or (requirement_discovery.get('asin') if discovered_bestseller else None)
        bestseller_rank=bestseller.get('rank') or (requirement_discovery.get('rank') if discovered_bestseller else None)
        captured_requirement_source=bool(requirement_source or discovered_bestseller)
        draft_requirement_candidate=bool(
            variant.status=='pending_review' and captured_requirement_source
            and listing.listing_type=='buy_it_now'
            and amazon_asin(listing.url)==str(bestseller_asin or '').upper()
            and bestseller_rank
            and source_price_verified and isinstance(source,dict)
            and source.get('fresh') is True
            and source.get('commercial_capture_verified') is True
            and source.get('active_listing') is True
            and source.get('stock_status') in {'available','in_stock'}
            and bool(source.get('stock_evidence'))
            and source.get('condition')=='new'
            and source.get('postage_verified') is True)
        source_item=_decimal(source.get('item_gbp')) if isinstance(source,dict) else None
        source_price_basis=('fresh_supplier_capture' if source_price_verified else
            'linked_supplier_observation_snapshot' if source_item is not None and source_item>0 else
            'linked_catalogue_price_snapshot' if item is not None else 'missing')
        candidates.append({'role':role,'variant_id':variant.id,'slot_id':slot.id,'listing_id':listing.id,
            'title':listing.title,'external_listing_id':listing.external_id,
            'source_url':(source or {}).get('url') or listing.url,
            'amazon_listing_url':(bestseller.get('url') if amazon_asin(bestseller.get('url')) else
                listing.url if amazon_asin(listing.url) else None),
            'images':media_urls(listing.image_urls or []),
            'listing_price_gbp':_money(item) if item is not None else None,
            'source_price_verified':source_price_verified,
            'source_price_basis':source_price_basis,
            'draft_requirement_candidate':draft_requirement_candidate,
            'display_price':_money(variant.display_price) if variant.display_price is not None else None,
            'supplier_postage_gbp':_money(postage if postage is not None else Decimal('0.00')),
            'supplier_postage_assumption':('captured' if source and source.get('postage_verified')
                else 'owner-approved-zero-fallback'),
            'landed_gbp':_money(item+(postage if postage is not None else Decimal('0.00'))) if item is not None else None,
            'catalogue':'curated',
            'catalogue_approved':variant.status=='active',
            'catalogue_status':variant.status,
            # Cost an exact captured licence in the proposal while its source
            # review is pending. This never makes it eligible for publication.
            'draft_software_candidate':bool(role=='os' and _verified_windows_licence_listing(listing)
                and not (source or {}).get('licence_source_reviewed')
                and (variant.status in {'active','pending_review'} or variant.status=='hidden'
                    and (variant.consecutive_misses or 0)>=2
                    and (not variant.reject_reason or variant.reject_reason.startswith('freshness:')))),
            'software_customer_offering_enabled':software_customer_offering_enabled,
            'media_ready':role.startswith('os') or variant.id in ready_ids,
            'photo_ready':role.startswith('os') or bool(approved_model_photos(variant)),
            'photo_approval_status':(variant.asset_media_review or {}).get('status'),
            'media_preparation_status':((variant.asset_media_review or {}).get('media_preparation') or {}).get('status'),
            'model_generation_status':((variant.asset_media_review or {}).get('generation') or {}).get('status'),
            'not_live_reason':None if role.startswith('os') or variant.id in ready_ids else (
                'Choose one to four product photos for the 3D model' if not (
                    1 <= len((variant.asset_media_review or {}).get('model_image_urls') or
                        ((variant.asset_media_review or {}).get('image_urls') or [])) <= 4
                ) else
                'An active final model matching the chosen 3D reference photos is required'),
            'rank':bestseller_rank,'asin':bestseller_asin,
            'rank_current':bestseller.get('rank_current') is not False,
            'amazon_rating':bestseller.get('rating'),
            'amazon_review_count':bestseller.get('review_count'),
            'amazon_sales_velocity':bestseller.get('sales_velocity'),
            'amazon_captured_at':bestseller.get('captured_at'),
            'curated_range':raw.get('curated_range'),
            # The durable listing identity is the canonical source for all
            # active catalogue products. Bestseller and authored requirement
            # CPK values remain fallbacks for rows awaiting reconciliation.
            'cpk':product_cpk,
            'cpk_data':identity_data if product_cpk else None,
                'price_observed_at':(source or {}).get('observed_at'),
            'source_observation':source,'engineering':engineering,
            'playbook_verified_specs':raw.get('playbook_verified_specs') if isinstance(raw.get('playbook_verified_specs'),dict) else {},
            'case_catalogue_id':listing.case_catalogue_id})
    from app.services.playbook_stored_offers import stored_offers, match_supplier_offers
    from app.services.playbook_component_facts import manufacturer_facts
    offers=await stored_offers(db,{part.get('cpk') for part in candidates})
    for part in candidates:
        # Only compare detached data in the thread. Keep the session on this loop.
        matched_offers, valid_supplier_offers, part['suggested_supplier_offer'] = await asyncio.to_thread(
            match_supplier_offers, part, offers)
        valid_supplier_offers.sort(key=lambda offer:(Decimal(str(offer['item_gbp']))
            +Decimal(str(offer.get('delivery_gbp') or '0')),
            str(offer.get('source') or ''),str(offer.get('url') or '')))
        part['supplier_offers']=[{key:offer.get(key) for key in (
            'source','title','url','item_gbp','delivery_gbp','postage_verified','mpn','cpk','cpk_data',
            'postage_assumption','observed_at','stock_status','condition','match_basis',
            'observation_id','listing_id','listing_type','stock_evidence','commercial_capture_verified',
            'delivery_working_days','delivery_estimate_source','prime_eligible','listing_db_id',
            'playbook_product_capture')}
            for offer in valid_supplier_offers]
        from app.gem_radar.product_identity_registry import registry_available
        if part.get('cpk') and not part.get('cpk_data') and not await registry_available(db):
            # Supplier observations carry the shared CPK identity. Enrich the
            # Amazon ASIN row only if exactly one specific identity validates
            # against both exact product titles; this makes the join durable.
            from app.services.catalogue_cpk import identity_is_usable
            identities={}
            for offer in matched_offers:
                data=offer.get('cpk_data') or {}
                if (offer.get('cpk')==part['cpk']
                        and identity_is_usable(part['title'],data,{part['role']})
                        and identity_is_usable(offer['title'],data,{part['role']})):
                    identities[json.dumps(data,sort_keys=True,default=str)]=data
            if len(identities)==1 and part.get('external_listing_id'):
                data=dict(next(iter(identities.values())))
                data.update(cpk=part['cpk'],catalogue_identity_match='exact_bestseller_and_supplier_cpk')
                part['cpk_data']=data
                await db.execute(text("""
                    INSERT INTO gem_radar_listing_cpk
                        (listing_id,cpk,cpk_data,cpk_confidence,updated_at)
                    VALUES (:listing_id,:cpk,CAST(:cpk_data AS jsonb),:confidence,CURRENT_TIMESTAMP)
                    ON CONFLICT (listing_id) DO UPDATE SET
                        cpk=EXCLUDED.cpk,cpk_data=EXCLUDED.cpk_data,
                        cpk_confidence=EXCLUDED.cpk_confidence,updated_at=CURRENT_TIMESTAMP
                """),{'listing_id':part['external_listing_id'],'cpk':part['cpk'],
                    'cpk_data':json.dumps(data),'confidence':0.95})
        part.pop('external_listing_id',None)
        part['manufacturer_facts']=manufacturer_facts(part['role'],part['title'],part.get('asin'))
        cache=db.info.setdefault('playbook_planning_specs',{})
        if part['listing_id'] not in cache:
            listing=next(row[2] for row in selected if row[2].id==part['listing_id'])
            suggestion=_playbook_engineering_suggestion(listing,part['role'])
            cache[part['listing_id']]=(suggestion or {}).get('suggested_specs') or {}
        part['planning_engineering']={**part['engineering'],**cache[part['listing_id']],**part['manufacturer_facts'],
            **(part.get('playbook_verified_specs') or {})}
    return candidates


def _performance_context(definition,benchmark_index):
    from app.services.hardware_performance import _normalise_for_category
    context=(definition.get('segment','')+' '+definition.get('use','')).casefold()
    baselines={}
    for role,normalise in (('cpu',normalise_cpu),('gpu',normalise_gpu)):
        preferred=definition.get('components',{}).get(role,'')
        if not preferred or role=='gpu' and 'integrated' in preferred.casefold(): continue
        norm=normalise(preferred)
        baseline=(benchmark_index or {}).get((role,norm))
        if (role=='gpu' and baseline and 'ada' in preferred.casefold()
                and 'ada' not in baseline.model.casefold()):
            continue  # A GRID/vGPU record is not this physical Ada workstation card.
        requested_metric=('workstation_score' if any(word in context for word in ('creation','workstation','software development','ai'))
            else 'gaming_score' if role=='gpu' and 'gaming' in context else 'overall_score')
        # PassMark imports currently provide CPU Mark / 3D GPU score only. Keep
        # same-source, same-metric comparisons usable when a workload-specific
        # field is absent, while exposing that limitation in the evidence.
        metric=requested_metric
        if baseline and getattr(baseline,metric,None) is None and getattr(baseline,'overall_score',None) is not None:
            metric='overall_score'
        if baseline and getattr(baseline,metric,None) is not None and (baseline.confidence_score or 0)>=0.8:
            baselines[role]={'model':baseline.model,'normalized_model':norm,'metric':metric,
                'benchmark_source':baseline.benchmark_source,'confidence_score':baseline.confidence_score,
                'source_url':baseline.source_url,metric:getattr(baseline,metric),
                'requested_metric':requested_metric,
                'workload_specific_metric_available':metric==requested_metric}
    return baselines


def _candidate_performance(role,title,benchmark_index):
    from app.services.hardware_performance import _normalise_for_category
    if role not in {'cpu','gpu'} or not benchmark_index:return None
    normalised=_normalise_for_category(role,title)
    row=benchmark_index.get((role,normalised)) if normalised else None
    if not row:return None
    if role=='gpu' and 'ada' in title.casefold() and 'ada' not in row.model.casefold():
        return None
    return {'model':row.model,'normalized_model':normalised,'benchmark_source':row.benchmark_source,
        'confidence_score':row.confidence_score,'source_url':row.source_url,
        'overall_score':row.overall_score,'gaming_score':row.gaming_score,
        'workstation_score':row.workstation_score}


def media_candidate_pool(candidates):
    """Prefer live products; retain blocked roles for internal research only."""
    ready_roles={part['role'] for part in candidates if part.get('media_ready') is True}
    return [part for part in candidates
            if part['role'] not in ready_roles or part.get('media_ready') is True]


def _software_customer_offering_is_enabled(role, source, licence_review):
    """Require exact independent distribution evidence for customer OS offers."""
    if not str(role or '').startswith('os'):
        return True
    source=source if isinstance(source,dict) else {}
    licence_review=licence_review if isinstance(licence_review,dict) else {}
    if (source.get('fresh') is True and source.get('active_listing') is True
            and source.get('evidence_kind')=='official_free_software'):
        return True
    return bool(source.get('fresh') is True and source.get('active_listing') is True
        and licence_review.get('reviewed') is True
        and licence_review.get('licence_entitlement_independently_verified') is True
        and licence_review.get('customer_offering_enabled') is True
        and licence_review.get('licence_review_fingerprint')
            ==source.get('licence_review_fingerprint'))


async def paid_component_sales(db, window_days=90):
    """Count exact variants in paid, non-cancelled curated orders for proposal ranking."""
    from collections import Counter
    cutoff=_utcnow()-timedelta(days=window_days)
    rows=(await db.execute(select(Order.specs,Order.stripe_payment_intent_id).where(
        Order.created_at>=cutoff,Order.created_at<=_utcnow(),
        Order.status!=OrderStatus.CANCELLED,Order.refund_id.is_(None)))).all()
    by_cell={}
    all_cells=Counter()
    for specs,payment_intent_id in rows:
        if not isinstance(specs,dict):
            continue
        payment=specs.get('payment_evidence') if isinstance(specs.get('payment_evidence'),dict) else {}
        if payment.get('status')!='succeeded' and not payment_intent_id:
            continue
        cell_id=str(specs.get('curated_build_id') or '').strip()
        if not cell_id:
            continue
        variants={row.get('variant_id') for row in (specs.get('slots') or [])
            if isinstance(row,dict) and isinstance(row.get('variant_id'),int)
            and not isinstance(row.get('variant_id'),bool)}
        variants.update(row.get('variant_id',row.get('target_variant_id'))
            for row in (specs.get('playbook_upgrades') or [])
            if isinstance(row,dict) and isinstance(row.get('variant_id',row.get('target_variant_id')),int)
            and not isinstance(row.get('variant_id',row.get('target_variant_id')),bool))
        counts=by_cell.setdefault(cell_id,Counter())
        for variant_id in variants:
            counts[variant_id]+=1
            all_cells[variant_id]+=1
    return {'by_cell':dict(by_cell),'all_cells':all_cells}


async def build_cell_offer(db,definition,parent,settings,candidates,benchmark_index=None,
        paid_component_sales=None):
    paid_component_sales=paid_component_sales or {'by_cell':{},'all_cells':{}}
    saved_segment=(await db.execute(select(CuratedBuildSegment).where(
        CuratedBuildSegment.customer_type==definition['segment'],
        CuratedBuildSegment.budget_level==definition['tier']))).scalar_one_or_none()
    preferred_case_variant_id=(saved_segment.components or {}).get('case') if saved_segment else None
    if preferred_case_variant_id is None:
        previous_offer=((parent.pricing_model or {}).get('managed_offers') or {}).get(definition['id']) or {}
        prior_case=next((part for part in previous_offer.get('components') or [] if part.get('role')=='case'),None)
        preferred_case_variant_id=prior_case.get('variant_id') if prior_case else None
    cell_sales=paid_component_sales['by_cell'].get(definition['id'],{})
    all_sales=paid_component_sales['all_cells']
    # Media readiness is a publication gate, never a product-identity filter.
    candidates=list(candidates)
    baselines=_performance_context(definition,benchmark_index or {})
    candidates=[{**candidate,'performance_evidence':candidate.get('performance_evidence') or
        _candidate_performance(candidate['role'],candidate['title'],benchmark_index or {}),
        'cell_paid_orders_90d':cell_sales.get(candidate['variant_id'],0),
        'all_cell_paid_orders_90d':all_sales.get(candidate['variant_id'],0)} for candidate in candidates]
    from app.services.playbook_selection import load_demand_evidence, _landed_cost, _has_current_supplier
    try:
        demand_snapshot=await load_demand_evidence(db,candidates,definition)
    except Exception as exc:
        demand_snapshot={'status':'demand_snapshot_unavailable','reason_type':type(exc).__name__,
            'evidence_by_variant':{},'google_trends_topics':[],
            'google_trends_status':'unavailable','steam_status':'unavailable'}
    evidence_by_variant=demand_snapshot.get('evidence_by_variant') or {}
    candidates=[{**candidate,'demand_evidence':evidence_by_variant.get(str(candidate.get('variant_id')),
        {'status':demand_snapshot.get('status','missing'),'google_trends':{
            'status':demand_snapshot.get('google_trends_status','missing'),
            'topics':demand_snapshot.get('google_trends_topics') or []},
         'steam_hardware':{'status':demand_snapshot.get('steam_status','missing')}})}
        for candidate in candidates]
    def fit_engineering(part):
        """Use exact-model manufacturer references alongside reviewed catalogue facts."""
        return {**(part.get('engineering') or {}),**(part.get('manufacturer_facts') or {})}
    case_ids={part['case_catalogue_id'] for part in candidates if part.get('case_catalogue_id')}
    case_rows=(await db.execute(select(CaseCatalogue).where(CaseCatalogue.id.in_(case_ids)))).scalars().all() if case_ids else []
    cases={case.id:case for case in case_rows}
    def chassis_for(selected):
        part=selected.get('case') or {}
        case=cases.get(part.get('case_catalogue_id'))
        chassis={'form_factor':case.form_factor,'max_gpu_length_mm':case.max_gpu_length_mm,
            'max_cooler_height_mm':case.max_cooler_height_mm,'radiator_support':case.radiator_support} if case else {}
        specs=fit_engineering(part)
        return {**chassis,**specs,'engineering':specs}
    def case_fit_check(selected,candidate):
        case=cases.get(candidate.get('case_catalogue_id'))
        if (not case or getattr(case.status,'value',case.status)!='active'
                or candidate.get('catalogue_approved') is not True
                or not _has_current_supplier(candidate) or _landed_cost(candidate) is None):return False
        selected_parts={role:{**fit_engineering(part),'reviewed':True}
            for role,part in selected.items() if role!='case' and not role.startswith('os')}
        selected_parts['case']={**fit_engineering(candidate),'reviewed':True}
        checks=_evaluate_playbook_fit(selected_parts,chassis_for({**selected,'case':candidate}),
            gpu_required='gpu' in required_roles(definition))
        return not _case_fit_blocked(checks)
    def complete_case_fit(candidate):
        selected={role:value for role,value in parts.items() if role!='case'}
        selected['case']=candidate
        engineering={role:fit_engineering(part) for role,part in selected.items()
            if role!='case' and not role.startswith('os')}
        checks=_evaluate_playbook_fit(engineering,chassis_for(selected),
            gpu_required='gpu' in required_roles(definition))
        return not _case_fit_blocked(checks)
    parts,blockers=assemble_components(definition,candidates,performance_baselines=baselines,
        fit_check=None,case_fit_check=case_fit_check,preferred_case_variant_id=preferred_case_variant_id,tier=definition.get('tier'))
    for part in parts.values():
        _store_supplier_arrival_default(part)
    for role,part in parts.items():
        normalise=normalise_cpu if role=='cpu' else normalise_gpu
        if role in baselines and normalise(definition['components'].get(role,''))!=normalise(part['title']):
            part['performance_comparison']={'baseline':baselines[role],
                'selected':part.get('performance_evidence'),'meets_or_exceeds':bool(part.get('performance_evidence'))}
    policy=automatic_policy(parts,definition,parent,settings) if parts else None
    if policy:
        candidates=[{**part,'delivery_eligibility':component_delivery_eligibility(part,policy)} for part in candidates]
        parts={role:{**part,'delivery_eligibility':component_delivery_eligibility(part,policy)} for role,part in parts.items()}
        # One published configuration is shared across delivery choices. Keep
        # that BOM feasible for the default Standard promise; faster modes can
        # then remain unavailable when any selected supplier misses their tighter
        # deadline. Requiring fully reviewed engineering here would hide useful
        # source and price proposals before the operator can review the facts.
        standard_parts,standard_blockers=assemble_components(definition,candidates,
            delivery_mode='standard',performance_baselines=baselines,fit_check=None,
            case_fit_check=case_fit_check,preferred_case_variant_id=preferred_case_variant_id,tier=definition.get('tier'))
        if set(standard_parts)==set(required_parts(definition)) and not standard_blockers:
            standard_policy=automatic_policy(standard_parts,definition,parent,settings)
            if standard_policy:
                policy=standard_policy
                candidates=[{**part,'delivery_eligibility':component_delivery_eligibility(part,policy)}
                    for part in candidates]
            parts={role:{**part,'delivery_eligibility':component_delivery_eligibility(part,policy)}
                for role,part in standard_parts.items()}
            selected_roles=set(parts)
            blockers=[message for message in blockers if not any(
                message==f'Automatic sourcing needs a matching {role} catalogue product'
                for role in selected_roles)]
    for part in parts.values():
        _store_supplier_arrival_default(part)
    # Apply exact newer supplier captures after the optional Standard-delivery
    # reassembly above. That second assembly can otherwise restore the original
    # catalogue snapshot (often with unknown condition) and discard the fresh,
    # exact new/stock evidence selected for the proposal.
    for part in parts.values():
        stored_source=_current_suggested_supplier_source(part)
        current_source=part.get('source_observation') or {}
        if stored_source and current_source.get('observation_id')!=stored_source.get('observation_id'):
            item=Decimal(stored_source['item_gbp'])
            delivery=(Decimal(stored_source['delivery_gbp'])
                if stored_source.get('postage_verified') else Decimal('0.00'))
            quantity=part.get('quantity') or 1
            part.update(source_observation=stored_source,source_url=stored_source['url'],
                price_observed_at=stored_source['observed_at'],listing_price_gbp=_money(item*quantity),
                supplier_postage_gbp=_money(delivery*quantity),
                supplier_postage_assumption=('captured' if stored_source.get('postage_verified')
                    else 'owner-approved-zero-fallback'),
                landed_gbp=_money((item+delivery)*quantity),source_price_verified=True)
    from app.services.playbook_planning_checks import wireless_extra_required
    missing_radios=wireless_extra_required(parts.get('motherboard'))
    wireless_extra=None
    wireless_missing_bom=[]
    if missing_radios:
        adapter=next((part for part in candidates if part.get('role')=='wireless_adapter'
            and part.get('planning_engineering',{}).get('wifi') is True
            and part.get('planning_engineering',{}).get('bluetooth') is True
            and part.get('listing_id') and part.get('source_url')),None)
        if adapter:
            parts['wireless_adapter']=dict(adapter)
            if policy:
                parts['wireless_adapter']['delivery_eligibility']=component_delivery_eligibility(adapter,policy)
            wireless_extra={**adapter,'provides':['Wi-Fi','Bluetooth'],
                'missing_on_motherboard':missing_radios,'source_status':'catalogue_candidate'}
        else:
            wireless_missing_bom=['wireless_adapter: no linked catalogue listing is available']
            blockers.append('Link a Wi-Fi/Bluetooth adapter listing; motherboard connectivity is missing or unverified for '
                +' and '.join(missing_radios))
    # Windows remains an OS choice in the Playbook. Distribution entitlement
    # describes whether the exact licence may be offered to a customer; it does
    # not determine whether the hardware build itself can be published.
    for role,part in parts.items():
        if not role.startswith('os') and role!='wireless_adapter' and not part.get('photo_ready'):
            blockers.append(f"{role}: approve the product photos in the Playbook")
        if not role.startswith('os') and not part.get('media_ready'):
            blockers.append(f"{role}: approve a finished 3D model in the Playbook")
    engineering={role:fit_engineering(part) for role,part in parts.items() if role!='case' and not role.startswith('os')}
    chassis=chassis_for(parts)
    checks=_evaluate_playbook_fit(engineering,chassis,gpu_required='gpu' in required_roles(definition))
    compatible=not any(check['severity'] in {'error','unknown'} for check in checks)
    required=set(required_parts(definition))
    allowed=required|({'wireless_adapter'} if 'wireless_adapter' in parts else set())
    availability=required.issubset(parts) and set(parts).issubset(allowed)
    if missing_radios and wireless_extra is None:
        availability=False
    for role,part in parts.items():
        if not part.get('listing_id') or not part.get('source_url'):
            availability=False
    if not availability:
        missing_listings=[role for role,part in parts.items() if not part.get('listing_id') or not part.get('source_url')]
        blockers.append('Link a supplier listing for: '+', '.join(missing_listings or sorted(required-set(parts))))
    if definition.get('components',{}).get('os') and 'os' not in parts:
        blockers.append('Automatic sourcing must link the operating-system licence and its cost from the catalogue')
    unmodelled_components=unmodelled_required_components(definition)
    blockers.extend(unmodelled_components)
    from app.services.playbook_pace_sources import component_pace_sources
    commercial_policy=automatic_policy(parts,definition,parent,settings)
    pace_sources=await component_pace_sources(parts,commercial_policy,db)
    delivery=estimate_delivery_products(parts,definition,parent,settings,pace_sources=pace_sources,apply_repricing=True)
    delivery=withhold_incomplete_bom_prices(delivery,[*unmodelled_components,*wireless_missing_bom])
    if definition.get('components',{}).get('os') and 'os' not in parts:
        for row in delivery.values():
            row.update(recommended_price_gbp=None,estimated_profit_gbp=None,
                profit_floor_gbp=None,estimated_total_cost_gbp=None,net_revenue_gbp=None,vat_gbp=None,
                reason='The complete build price requires a sourced operating-system licence')
    for mode,row in delivery.items():
        if row['recommended_price_gbp'] is None and mode=='standard':
            if not (unmodelled_components and str(row['reason']).startswith(
                    'The complete authored build is not represented:')):
                blockers.append(f"{mode}: {row['reason']}")
    if not blockers:
        from app.services.commercial_quote_evidence import assess_stored_cell
        from app.services.commercial_checkout import current_capacity_ids
        from types import SimpleNamespace
        # Proposal generation must never persist supplier facts as "reviewed".
        # The operator's explicit supplier-review action is the only importer;
        # this read-only assessment uses previously approved evidence, if any.
        policy=automatic_policy(parts,definition,parent,settings)
        policy=_lock_policy_to_offer_prices(policy,{'delivery_products':delivery})
        capacities=await current_capacity_ids(db)
        body=SimpleNamespace(curated_build_id=definition['id'],capacity_evidence_ids=capacities,nonnew_consent=False,
            model_dump=lambda **_: {'curated_build_id':definition['id'],'capacity_evidence_ids':capacities})
        flexible_auction_available=bool(_eligible_flexible_auctions(parts,pace_sources))
        assessed,_=await assess_stored_cell(db,parent,definition,policy,body,
            flexible_auction_available=flexible_auction_available)
        for mode,quote in assessed['modes'].items():
            if mode not in policy.enabled_modes:
                delivery[mode].update(available=False, recommended_price_gbp=None, reason='Not offered in the MVP')
                continue
            if not quote['offerable']:
                delivery[mode].update(available=False,reason=quote['reason'],recommended_price_gbp=None)
                if mode=='standard':
                    blockers.append(f"{mode}: {quote['reason']}")
            else:
                delivery[mode].update(available=True,recommended_price_gbp=quote['price_gbp'],
                    estimated_profit_gbp=quote['contribution_gbp'],
                    profit_floor_gbp=quote.get('profit_floor_gbp'),
                    estimated_total_cost_gbp=quote.get('true_cost_gbp'),
                    net_revenue_gbp=quote.get('net_revenue_gbp'),
                    vat_gbp=_money(Decimal(quote['price_gbp'])-Decimal(quote['net_revenue_gbp'])) if quote.get('net_revenue_gbp') is not None else None,
                    delivery_working_days=quote['delivery_working_days'],
                    difference_from_standard_gbp=quote.get('difference_from_standard_gbp'),
                    reason='Exact source, full cost, compatibility and workshop checks passed; awaiting approval')
                delivery[mode].update({key:quote[key] for key in (
                    'supplier_arrival_working_days','workshop_wait_working_days','workshop_working_days',
                    'courier_working_days','maximum_delivery_working_days',
                    'expected_delivery_working_days') if key in quote})
                delivery[mode].update(estimated_delivery_working_days=quote.get(
                    'expected_delivery_working_days',quote['delivery_working_days']),
                    delivery_promised=mode!='flexible',
                    timing_basis=(('flexible_auction_then_vendor_fallback' if flexible_auction_available
                        else 'flexible_vendor_fallback') if mode=='flexible'
                        else 'reviewed_workshop_policy'))
    upsells=[]
    for role,selected in ([] if unmodelled_components or mvp_mode(parent) else parts.items()):
        if role=='case' or role.startswith('os'):
            continue
        alternatives=[part for part in candidates if part['role']==role and part['variant_id']!=selected['variant_id']]
        metric=baselines.get(role,{}).get('metric','overall_score')
        for alternative in sorted(alternatives,key=lambda row:(not _upgrade_quality_verified(role,selected,row,metric),
                *_candidate_key(row,definition.get('components',{}).get(role,''))))[:3]:
            upgraded={**parts,role:alternative}
            upgraded_checks=_evaluate_playbook_fit({key:value['engineering'] for key,value in upgraded.items() if key not in {'case','os'}},
                {**alternative['engineering'],'engineering':alternative['engineering']} if role=='case' else chassis,
                gpu_required='gpu' in required_roles(definition))
            if not _distinct_storage_devices(upgraded):
                upgraded_checks.append({'code':'DISTINCT_STORAGE_DEVICES','severity':'error',
                    'message':'Each authored drive requires a separately represented catalogue device.',
                    'affected':['storage','storage_secondary']})
            quality_verified=_upgrade_quality_verified(role,selected,alternative,metric)
            upgraded_policy=automatic_policy(upgraded,definition,parent,settings)
            upgraded_pace_sources=await component_pace_sources(upgraded,upgraded_policy,db)
            upgraded_quotes=estimate_delivery_products(upgraded,definition,parent,settings,
                pace_sources=upgraded_pace_sources)
            alternative={**alternative,'delivery_eligibility':component_delivery_eligibility(alternative,upgraded_policy) if upgraded_policy else {mode:False for mode in MODES}}
            upsells.append({'role':role,'component':alternative,'delivery_products':upgraded_quotes,
                'compatibility_verified':not any(check['severity'] in {'error','unknown'} for check in upgraded_checks),
                'quality_verified':quality_verified,'performance_metric':baselines.get(role,{}).get('metric','overall_score'),
                'checks':upgraded_checks})
    for mode,product in delivery.items():
        # A shared BOM must never masquerade as a Fast Track recommendation
        # when even one of its parts misses the customer commitment.
        product['recommended_component_variant_ids']=[part['variant_id'] for part in parts.values()] if product['recommended_price_gbp'] is not None else []
    selection_rationale={
        'version':1,'segment':definition['segment'],'tier':definition['tier'],
        'authored_workload':definition.get('use'),
        'candidate_pool_rule':'All current eligible Amazon UK bestseller products with exact ASIN/URL identity, or an explicitly recorded authored requirement exception, enter physical-role selection; each selected role still needs an underlying supplier listing.',
        'segment_fit_rule':'Apply each role\'s authored cell specification and workload-related benchmark floor before tier ordering; then run the existing full-build compatibility and local review gates.',
        'tier_rule':{'Budget':'nearest-rank 10th percentile of verified landed cost','Mid-range':'nearest-rank 50th percentile of verified landed cost','High-end':'nearest-rank 90th percentile of verified landed cost after the authored performance floor'}[definition['tier']],
        'percentile_method':'nearest-rank over distinct current segment-fit products with verified landed price; performance remains an eligibility floor, demand evidence only breaks ties',
        'demand_snapshot':{key:value for key,value in demand_snapshot.items()
            if key not in {'evidence_by_variant'}},
        'component_selections':[{
            'role':part.get('role'),'variant_id':part.get('variant_id'),'title':part.get('title'),
            'asin':part.get('asin'),'cpk':part.get('cpk'),
            'amazon_listing_url':part.get('amazon_listing_url'),
            'supplier_listing_url':((part.get('source_observation') or {}).get('url')
                or (part.get('suggested_supplier_offer') or {}).get('url')),
            'supplier_source':((part.get('source_observation') or {}).get('source')
                or (part.get('suggested_supplier_offer') or {}).get('source')),
            'curated_range':part.get('curated_range'),
            'landed_cost_gbp':part.get('landed_gbp'),
            'selection':part.get('_selection_trace'),
        } for part in parts.values()]}
    offer={'cell_id':definition['id'],'playbook_id':parent.id,'segment':definition['segment'],'tier':definition['tier'],
        'name':definition['name'],'description':definition.get('description'),'intended_use':definition.get('use'),
        'components':[{key:value for key,value in part.items()
            if key not in {'demand_evidence','_selection_trace'}} for part in parts.values()],
        'case_choices':[{**part,'deterministic_fit_verified':complete_case_fit(part),
            'is_default':part.get('variant_id')==(parts.get('case') or {}).get('variant_id'),
            'landed_cost_delta_gbp':(_money((_decimal(part.get('landed_gbp')) or Decimal(0))
                - (_decimal((parts.get('case') or {}).get('landed_gbp')) or Decimal(0)))
                if _decimal(part.get('landed_gbp')) is not None and _decimal((parts.get('case') or {}).get('landed_gbp')) is not None else None)}
            for part in candidates if part['role']=='case' and case_fit_check(
                {role:value for role,value in parts.items() if role!='case'},part)
            and _has_current_supplier(part)
            and _landed_cost(part) is not None],
        'paid_order_signal_window_days':90,
        'delivery_eligible_variant_ids':{mode:[part['variant_id'] for part in candidates
            if (part.get('delivery_eligibility') or {}).get(mode,False)] for mode in MODES},
        'delivery_products':delivery,'component_pace_options':pace_sources,
        'upsells':upsells,'compatibility':{'verified':compatible,'checks':checks},
        'recommended_selling_price_gbp':delivery['standard']['recommended_price_gbp'],
        'source_available':availability,'purchasable':False,'blockers':blockers,
        'catalogue_review_required':any(not part['catalogue_approved'] for part in parts.values()),
        'complete_hardware':set(required_hardware_parts(definition)).issubset(parts)
            and not unmodelled_components,
        'required_hardware_count':len(required_roles(definition)),'source':SOURCE}
    from app.services.playbook_planning_checks import assess
    offer['planning_compatibility']=assess(definition,offer)
    fit_checks=[check for check in checks if check['stage']=='publication']
    verdict=('incompatible' if any(check['severity']=='error' for check in fit_checks)
        else 'compatible' if compatible else 'insufficient_evidence')
    offer['compatibility_review']={
        'status':verdict, 'authority':'source_specifications',
        'summary':'CPU socket, memory generation, graphics interface and motherboard form factor.',
        'checks':[{'pair':check['code'], 'verdict':_FIT_VERDICTS[check['severity']], 'message':check['message'],
        # Keep the fields the Playbook book reads for each check.
        'explanation':check['message'],'evidence':[]} for check in fit_checks],
    }

    if missing_radios:
        offer['required_extras']=[wireless_extra] if wireless_extra else [{
            'role':'wireless_adapter','title':'Combined Wi-Fi and Bluetooth adapter',
            'provides':['Wi-Fi','Bluetooth'],'missing_on_motherboard':missing_radios,
            'listing_price_gbp':None,'source_status':'needs_current_supplier_offer'}]
    publishable_ids={row['target_variant_id'] for row in _publication_upgrade_rows(offer)}
    from app.services.playbook_market import approved_market
    offer['market_evidence_batch_id'] = (approved_market(parent, definition, parts) or {}).get('batch_id')
    for item in offer['upsells']:
        item['publication_eligible']=item['component']['variant_id'] in publishable_ids
    offer['revision_sha256']=fingerprint(_playbook_revision_payload(offer,parent))
    return offer


async def approve_proposal(db,proposal_id,revision,actor_id):
    """Rebuild the exact reviewed offer before enabling any sale."""
    await _lock_playbook_mutations(db)
    proposal=(await db.execute(select(PlaybookProposal).where(PlaybookProposal.id==proposal_id)
        .with_for_update())).scalar_one_or_none()
    if proposal is None or (proposal.demand_signals or {}).get('source')!=SOURCE:
        raise HTTPException(404,'Generated Playbook proposal not found')
    if proposal.status!='pending' or proposal.proposed_data.get('revision_sha256')!=revision:
        raise HTTPException(409,'The proposal changed; reload before reviewing')
    parent=(await db.execute(select(Playbook).where(Playbook.id==proposal.playbook_id)
        .with_for_update())).scalar_one()
    definition=next((row for row in definitions()['builds'] if row['id']==proposal.proposed_data['cell_id']),None)
    if definition is None or parent.name!=definition['segment'] or getattr(parent.status,'value',parent.status)!='active':
        raise HTTPException(409,'The active segment definition changed; refresh the proposal')
    from app.services.hardware_performance import load_benchmark_context
    benchmark_index,_=await load_benchmark_context(db)
    candidates=await _catalogue_candidates(db,parent.id,'curated')
    # Proposal refresh normalizes exact source/manufacturer engineering facts
    # before it selects the BOM. Repeat that same non-price-mutating step here
    # before comparing revisions; using raw candidates selected a different
    # motherboard/adapter set from the proposal and made every review appear
    # stale. Supplier prices and stock are still rebuilt and checked below.
    candidates=await prepare_candidates(db,parent,candidates,reconcile_prices=True)
    current=await build_cell_offer(db,definition,parent,await db.get(AppSettings,1),
        candidates,benchmark_index,
        await paid_component_sales(db))
    current=await _stock_replacements(db,current,parent,candidates)
    current=await apply_configured_cell_budget_gate(db,definition,parent,current)
    if current['revision_sha256']!=revision:
        raise HTTPException(409,'Catalogue products, prices or availability changed; refresh and review the new proposal')
    repricing_baseline=_baseline_for_repricing(parent,definition['id'])
    current['price_change_review']=component_price_change_review(repricing_baseline,current)
    limit_reason=publication_limit_reason(parent,definition,current) if mvp_enabled(parent) else None
    if limit_reason:
        raise HTTPException(409,limit_reason)
    if current['blockers']:
        raise HTTPException(409,{'message':'The service must complete source checks before approval',
            'service_work_remaining':current['blockers']})
    # The checkout adapter revalidates capacity and exact supplier observations.
    # Source facts cannot be approved through operator-entered replacements.
    from app.services.catalogue_price_import import import_current_catalogue_prices
    from app.services.commercial_quote_evidence import assess_stored_cell
    from app.services.commercial_checkout import current_capacity_ids
    from types import SimpleNamespace
    parts={part['role']:part for part in current['components']}
    policy=automatic_policy(parts,definition,parent,await db.get(AppSettings,1))
    if policy is None:
        raise HTTPException(409,'The automatic commercial policy is not complete')
    policy=_lock_policy_to_offer_prices(policy,current)
    policy=publication_delivery_policy(policy,current)
    publication_upgrades=_publication_upgrade_rows(current)
    source_parts={}
    for role,part in parts.items():
        key=f"case:{part['case_catalogue_id']}" if role=='case' and part.get('case_catalogue_id') else f"variant:{part['variant_id']}"
        source_parts[key]={'role':role,'part_key':key,'source':part['source_observation']}
    for upgrade in publication_upgrades:
        part=next(row['component'] for row in current['upsells']
            if row['component']['variant_id']==upgrade['target_variant_id'])
        key=f"variant:{part['variant_id']}"
        source_parts[key]={'role':upgrade['category'],'part_key':key,'source':part['source_observation']}
    imported=await import_current_catalogue_prices(db,list(source_parts.values()),actor_id)
    if imported['blocked']:
        raise HTTPException(409,{'message':'Source collection is incomplete','service_work_remaining':imported['blocked']})
    capacities=await current_capacity_ids(db)
    body=SimpleNamespace(curated_build_id=definition['id'],capacity_evidence_ids=capacities,nonnew_consent=False,
        model_dump=lambda **_: {'curated_build_id':definition['id'],'capacity_evidence_ids':capacities})
    assessment,_=await assess_stored_cell(db,parent,definition,policy,body)
    for mode,quote in assessment['modes'].items():
        if mode not in policy.enabled_modes:
            continue
        if not quote['offerable'] or Decimal(quote['price_gbp'])!=Decimal(current['delivery_products'][mode]['recommended_price_gbp']):
            raise HTTPException(409,'Current source and workshop evidence must support every enabled reviewed price')

    # The exact proposal approval is also the Playbook publication approval.
    # Publish the same server-selected BOM and Standard price through the
    # existing customer catalogue only after source, fit, economics, capacity,
    # and revision checks above have passed.
    cell=(await db.execute(select(CuratedBuildSegment).where(
        CuratedBuildSegment.customer_type==definition['segment'],
        CuratedBuildSegment.budget_level==definition['tier'],
    ).with_for_update())).scalar_one_or_none()
    if cell is None:
        cell=CuratedBuildSegment(customer_type=definition['segment'],budget_level=definition['tier'])
        db.add(cell)
    chosen={part['role']:part for part in current['components']}
    cell.components={role:int(part['variant_id']) for role,part in chosen.items()
        if part.get('variant_id') is not None}
    cell.selling_price=float(current['delivery_products']['standard']['recommended_price_gbp'])
    cell.proposed_selling_price=cell.selling_price
    cell.component_cost_snapshot=float(sum((_decimal(part.get('landed_gbp')) or Decimal(0)
        for part in chosen.values()),Decimal(0)))
    cell.availability_status='in_stock'
    cell.approved_upgrades=publication_upgrades

    # A proposal-scoped approval may activate only the exact selected catalogue
    # rows whose supplier evidence was imported above. Visibility stays scoped
    # to this Playbook slot; it does not expose the items in other segments.
    published_parts=[*chosen.values(),*(next(row['component'] for row in current['upsells']
        if row['component']['variant_id']==upgrade['target_variant_id']) for upgrade in publication_upgrades)]
    for part in published_parts:
        variant=(await db.execute(select(CatalogueVariant).where(
            CatalogueVariant.id==part['variant_id'],CatalogueVariant.slot_id==part['slot_id'],
        ).with_for_update())).scalar_one_or_none()
        listing=await db.get(Listing,part['listing_id']) if part.get('listing_id') else None
        if (variant is None or not variant.curated_for_builds
                or listing is None or getattr(listing.status,'value',listing.status)!='active'):
            raise HTTPException(409,'A selected catalogue product changed before publication')
        variant.status='active'
        visibility=(await db.execute(select(ConfiguratorCatalogueVisibility).where(
            ConfiguratorCatalogueVisibility.playbook_slot_id==part['slot_id'],
            ConfiguratorCatalogueVisibility.catalogue_variant_id==part['variant_id'],
        ).with_for_update())).scalar_one_or_none()
        if visibility is None:
            visibility=ConfiguratorCatalogueVisibility(playbook_slot_id=part['slot_id'],
                catalogue_variant_id=part['variant_id'],is_publicly_visible=True)
            db.add(visibility)
        else:
            visibility.is_publicly_visible=True

    from app.api.public_catalogue import public_playbook_slots, public_list_cases
    from app.services.curated_publication import publication_snapshot, PublicationError
    try:
        publication_snapshot(definition,cell,await public_playbook_slots(parent.id,db),
            await public_list_cases(db),require_live=False)
    except PublicationError as exc:
        cell.is_live=False
        raise HTTPException(409,{'message':'The generated build passed commercial review but the storefront publication checks failed',
            'publication_blocker':str(exc)}) from exc
    cell.is_live=True
    from app.services.playbook_book import record_cell_event
    record_cell_event(db,definition['id'],'offer_published','Automatic publication within owner-enabled MVP rules' if actor_id==0 else 'Operator approved the exact checked proposal',
        {'approved_revision':((parent.pricing_model or {}).get('managed_offers') or {}).get(definition['id'],{}).get('revision_sha256')},
        {'approved_revision':revision,'selling_price':cell.selling_price,'components':cell.components,'is_live':True},actor_id)

    pricing=dict(parent.pricing_model or {})
    cells=dict(pricing.get('commercial_cells') or {})
    policy=policy.model_copy(update={'version':int((cells.get(definition['id']) or {}).get('version',0))+1,'checkout_enabled':True})
    cells[definition['id']]=policy.model_dump(mode='json')
    managed=dict(pricing.get('managed_offers') or {})
    previous_managed=deepcopy(managed.get(definition['id']) or {})
    managed[definition['id']]={**current,'approved_revision_sha256':revision,'approved_policy_version':policy.version,'approved_at':datetime.now(timezone.utc).isoformat(),
        'published_upgrade_candidate_indexes':[row['candidate_index'] for row in publication_upgrades]}
    repricing_baselines=dict(pricing.get('repricing_baselines') or {})
    existing_baseline=repricing_baselines.get(definition['id'])
    review=current.get('price_change_review') or {}
    legacy_baseline_incomplete=bool(previous_managed and not previous_managed.get('component_pace_options'))
    if not existing_baseline or legacy_baseline_incomplete or (actor_id!=0 and review.get('required')):
        baseline_source=(current if legacy_baseline_incomplete or actor_id!=0 and review.get('required') else previous_managed or current)
        repricing_baselines[definition['id']]={**_repricing_snapshot(baseline_source),
            'repricing_baseline_revision_sha256':revision if baseline_source is current else baseline_source.get('approved_revision_sha256') or baseline_source.get('revision_sha256'),
            'repricing_baseline_updated_at':datetime.now(timezone.utc).isoformat(),
            'repricing_baseline_reason':('owner_approved_cumulative_reprice' if actor_id!=0 and review.get('required') else
                'baseline_initialized_from_current_due_legacy_missing_costs' if legacy_baseline_incomplete else
                'migrated_existing_managed_offer' if previous_managed else 'initial_approved_price')}
    if actor_id!=0 and review.get('required') and mvp_enabled(parent):
        rules=dict(pricing.get('mvp_autonomy') or {})
        anchors=dict(rules.get('price_anchors') or {})
        anchors[definition['id']]=current['delivery_products']['standard']['recommended_price_gbp']
        pricing['mvp_autonomy']={**rules,'price_anchors':anchors}
    parent.pricing_model={**pricing,'commercial_cells':cells,'managed_offers':managed,
        'repricing_baselines':repricing_baselines}
    proposal.status='approved';proposal.resolved_at=datetime.utcnow();proposal.resolved_by=str(actor_id)
    await db.flush()
    return {'proposal_id':proposal.id,'status':'approved','published':True,'policy_version':policy.version,
        'cell_id':definition['id'],'curated_segment_id':cell.id}


async def _reviewed_supplier_source_is_current(db,part,proposed,current,reviewed_fingerprint):
    if (not proposed.get('fingerprint')
            or proposed.get('fingerprint')!=reviewed_fingerprint):
        return False
    return (current is not None and _supplier_snapshot_matches_current(proposed,current)
        or await _persisted_supplier_snapshot_is_current(db,part,proposed,current))


async def approve_current_supplier_sources(db,proposal_id,revision,actor_id,source_evidence=None):
    """Persist only exact, fresh supplier facts the operator explicitly reviewed."""
    from app.models.commerce_evidence import PriceQuoteSnapshot
    from app.services.commercial_readiness import product_key
    from app.services.catalogue_price_import import import_current_catalogue_prices
    await _lock_playbook_mutations(db)
    proposal=(await db.execute(select(PlaybookProposal).where(PlaybookProposal.id==proposal_id)
        .with_for_update())).scalar_one_or_none()
    if proposal is None or (proposal.demand_signals or {}).get('source')!=SOURCE:
        raise HTTPException(404,'Generated Playbook proposal not found')
    # A background Playbook rebuild can replace component choices while the
    # operator is reviewing supplier evidence. Keep the review bound to the
    # exact (role, listing, fingerprint) tuple they saw: unchanged captures can
    # still be recorded, while changed/new listings are returned as pending.
    # A proposal revision change alone must not discard the whole review.
    if proposal.status!='pending':
        raise HTTPException(409,'This proposal is no longer pending supplier review')
    parent=(await db.execute(select(Playbook).where(Playbook.id==proposal.playbook_id)
        .with_for_update())).scalar_one()
    cell_id=proposal.proposed_data.get('cell_id')
    definition=next((row for row in definitions()['builds'] if row['id']==cell_id),None)
    if definition is None or parent.name!=definition['segment'] or getattr(parent.status,'value',parent.status)!='active':
        raise HTTPException(409,'The active segment definition changed; refresh the proposal')

    approved=[];pending_roles=[]
    reviewed_fingerprints={(item.get('role'),int(item.get('listing_id') or 0)):item.get('fingerprint')
        for item in (source_evidence or [])}
    for part in proposal.proposed_data.get('components',[]):
        role=part.get('role'); proposed=part.get('source_observation') or {}
        listing_id=part.get('listing_id')
        reviewed_fingerprint=reviewed_fingerprints.get((role,int(listing_id or 0)))
        # When the caller supplies an explicit subset, inspect only those exact
        # rows. This keeps bulk review scoped to the captures the operator saw
        # and avoids repeating source-preview work for every unrelated BOM part.
        if source_evidence is not None and not reviewed_fingerprint:
            continue
        if not proposed:
            pending_roles.append(role);continue
        listing=await db.get(Listing,listing_id) if listing_id else None
        current=await source_preview(db,listing) if listing else None
        if source_evidence is not None:
            # A saved vendor-ETA default or a harmless representation change
            # (for example "0.00" -> "0") can change a legacy fingerprint.
            # If the operator reviewed this proposal's fingerprint and its
            # exact supplier facts still match the current source preview,
            # retain the review. A changed price, stock state, condition,
            # listing identity or captured postage still fails the snapshot
            # comparison below.
            reviewed_same_snapshot=await _reviewed_supplier_source_is_current(
                db,part,proposed,current,reviewed_fingerprint)
            if (not proposed.get('fingerprint') or not reviewed_fingerprint
                    or ((current or {}).get('fingerprint')!=reviewed_fingerprint and not reviewed_same_snapshot)):
                pending_roles.append(role)
                continue
        review_source=current
        persisted_supplier_snapshot = await _persisted_supplier_snapshot_is_current(db,part,proposed,current)
        if current is None:
            if persisted_supplier_snapshot:
                current={};review_source=proposed
            elif source_evidence is not None:
                pending_roles.append(role)
                continue
            else:
                raise HTTPException(409,'A supplier capture changed or disappeared; refresh before approving source evidence')
        if (current.get('fingerprint')!=proposed.get('fingerprint')
                and not _supplier_snapshot_matches_current(proposed,current)
                and not persisted_supplier_snapshot):
            # A changed component must not invalidate evidence already reviewed
            # for the other parts in this build. Keep it pending so the UI can
            # report partial progress and load a fresh capture for this role.
            if source_evidence is not None:
                pending_roles.append(role)
                continue
            raise HTTPException(409,'A supplier capture changed; refresh before approving source evidence')
        if persisted_supplier_snapshot:
            # A freshly observed exact cross-vendor offer can be newer than
            # the catalogue listing preview. Import the source that was
            # reviewed and revalidated from its immutable observation rather
            # than the catalogue's older retailer snapshot.
            review_source=proposed
        if (current.get('fingerprint')!=proposed.get('fingerprint')
                and not _supplier_snapshot_matches_current(proposed,current)
                and not persisted_supplier_snapshot):
            review_source=proposed
        if not _supplier_fact_is_approvable(part,review_source):
            pending_roles.append(role);continue
        source_url=str(review_source.get('url') or '')
        canonical_url=str(part.get('source_url') or '')
        from app.services.commercial_readiness import same_listing_product
        if len(source_url)>500 and same_listing_product(source_url,canonical_url):
            review_source={**review_source,'url':canonical_url}
            review_source['fingerprint']=fingerprint({key:value for key,value in review_source.items()
                if key not in {'fingerprint','fresh'}})
        part_key=(f"case:{part['case_catalogue_id']}" if role=='case' and part.get('case_catalogue_id')
                  else f"variant:{part['variant_id']}")
        approved.append({'role':role,'part_key':part_key,'source':review_source})

    result=await import_current_catalogue_prices(db,[
        {'role':row['role'],'part_key':row['part_key'],'source':row['source']} for row in approved],actor_id)
    if result['blocked']:
        raise HTTPException(409,{'message':'Supplier evidence changed or failed validation','service_work_remaining':result['blocked']})
    audit=PriceQuoteSnapshot(product_key=product_key(parent.id,cell_id),status='evidence_import',
        created_by_admin_id=actor_id,evidence_json={'proposal_id':proposal.id,'revision_sha256':revision,
            'approved_roles':[row['role'] for row in approved],
            'sources':[row['source'] for row in approved]},
        decision_json={'imported_ids':result['imported'],'reused_ids':result['reused'],
            'pending_roles':pending_roles,'checkout_changed':False,'prices_published':False})
    db.add(audit)
    await db.flush()
    return {'proposal_id':proposal.id,'imported':result['imported'],'reused':result['reused'],
        'pending_roles':pending_roles,'audit_id':audit.id,'checkout_changed':False,'prices_published':False}


def _gamers_outlet_terms_url(listing):
    host=(urlsplit(str(listing.url or '')).hostname or '').casefold()
    if host not in {'gamers-outlet.net','www.gamers-outlet.net'}:
        raise HTTPException(404,'Gamers Outlet supplier listing not found')
    return 'https://www.gamers-outlet.net/en/terms-and-conditions'


async def approve_gamers_outlet_licence_source(db,listing_id,licence_review_fingerprint,actor_id):
    """Approve an exact software listing for internal Playbook OS catalogue use."""
    from app.models.commerce_evidence import PriceQuoteSnapshot
    from app.models.catalogue import CatalogueVariant, PlaybookSlot
    from app.services.commercial_readiness import source_preview
    listing=(await db.execute(select(Listing).where(Listing.id==listing_id).with_for_update())).scalar_one_or_none()
    if listing is None or listing.source_name!='Gamers Outlet':
        raise HTTPException(404,'Software supplier Playbook product not found')
    raw=listing.raw_specs if isinstance(listing.raw_specs,dict) else {}
    capture=raw.get('playbook_product_capture') if isinstance(raw.get('playbook_product_capture'),dict) else {}
    supplier=raw.get('gamers_outlet') or {}
    current=await source_preview(db,listing)
    category=supplier.get('category')
    if (category not in {'os','office','ai_subscription'} or capture.get('status')!='captured'
            or capture.get('licence_review_required') is not True
            or current is None or not current.get('fresh')
            or current.get('licence_review_fingerprint')!=licence_review_fingerprint):
        raise HTTPException(409,'The exact software licence facts changed or are stale; refresh them before review')
    properties=current.get('product_properties') or {}
    license_type=str(properties.get('License type (supplier listing)') or '').casefold()
    unique_claim=str(properties.get('Key uniqueness (supplier claim)') or '').casefold()
    if category=='os' and (license_type not in {'oem','retail'} or 'not guaranteed' in unique_claim):
        raise HTTPException(409,'This listing does not identify a single-device OEM/Retail offer suitable for Playbook review')
    previous=raw.get('playbook_licence_source_review') or {}
    terms_url=_gamers_outlet_terms_url(listing)
    reused=bool(previous.get('reviewed') is True
        and previous.get('licence_review_fingerprint')==licence_review_fingerprint)
    reviewed_at=(previous.get('reviewed_at') if reused else datetime.now(timezone.utc).isoformat())
    if not reused:
        listing.raw_specs={**raw,'playbook_licence_source_review':{
            'reviewed':True,'reviewed_by_admin_id':actor_id,'reviewed_at':reviewed_at,
            'licence_review_fingerprint':licence_review_fingerprint,
            'licence_entitlement_independently_verified':False,'customer_offering_enabled':False,
            'review_scope':('Operator approved this exact listing as an internal Playbook OS catalogue candidate after reviewing licence type, device scope, activation claims and supplier terms.' if category=='os' else
                'Operator reviewed this exact Office/software subscription supplier listing for possible Playbook merchandising. This review does not approve a customer price, segment inclusion, entitlement, resale authorization or storefront publication.'),
            'product_category':category,
            'terms_url':terms_url}}
    variants=(await db.execute(select(CatalogueVariant,PlaybookSlot.playbook_id)
        .join(PlaybookSlot,PlaybookSlot.id==CatalogueVariant.slot_id)
        .where(CatalogueVariant.listing_id==listing.id,PlaybookSlot.slot_type=='os')
        .with_for_update())).all()
    activated=[]
    for variant,playbook_id in variants:
        approved_hidden_candidate=(variant.status=='hidden'
            and variant.reject_reason=='operator_approval_required')
        if variant.status!='pending_review' and not approved_hidden_candidate:
            continue
        variant.status='active'
        variant.reviewed_at=reviewed_at
        variant.reviewed_by=str(actor_id)
        variant.updated_at=reviewed_at
        activated.append({'variant_id':variant.id,'playbook_id':playbook_id})
    supplier_key='gamers_outlet'
    audit=PriceQuoteSnapshot(product_key=f'{supplier_key}_licence_source:{listing.id}',
        status='supplier_licence_source_review',created_by_admin_id=actor_id,
        evidence_json={'listing_id':listing.id,'title':listing.title,'source':listing.source_name,
            'source_url':listing.url,'licence_review_fingerprint':licence_review_fingerprint,
            'product_properties':properties,'terms_url':terms_url,
            'activated_catalogue_links':activated,'product_category':category},
        decision_json={'reviewed':True,'licence_entitlement_independently_verified':False,
            'automatic_resale_authorization_claimed':False,'internal_os_catalogue_approved':category=='os',
            'software_source_review_only':category!='os','customer_offering_enabled':False,
            'prices_published':False,'checkout_changed':False})
    db.add(audit)
    await db.flush()
    return {'listing_id':listing.id,'reviewed':True,'reused':reused,'category':category,
        'activated_catalogue_links':len(activated),'audit_id':audit.id,
        'prices_published':False,'checkout_changed':False,'customer_offering_enabled':False}


async def gamers_outlet_licence_candidates(db):
    """Return exact captured Gamers Outlet software listings for admin review."""
    from app.models.catalogue import CatalogueVariant, PlaybookSlot
    rows=(await db.execute(select(Listing).where(Listing.source_name=='Gamers Outlet')
        .order_by(Listing.title,Listing.id))).scalars().all()
    result=[]
    for listing in rows:
        raw=listing.raw_specs if isinstance(listing.raw_specs,dict) else {}
        capture=raw.get('playbook_product_capture') if isinstance(raw.get('playbook_product_capture'),dict) else {}
        supplier=raw.get('gamers_outlet') or {}
        if supplier.get('category') not in {'os','office','ai_subscription'} or capture.get('status')!='captured':
            continue
        observation=await source_preview(db,listing)
        if observation is None:
            continue
        variants=(await db.execute(select(CatalogueVariant.status,PlaybookSlot.playbook_id)
            .join(PlaybookSlot,PlaybookSlot.id==CatalogueVariant.slot_id)
            .where(CatalogueVariant.listing_id==listing.id,PlaybookSlot.slot_type=='os')
            .order_by(PlaybookSlot.playbook_id))).all()
        review=raw.get('playbook_licence_source_review') or {}
        result.append({'listing_id':listing.id,'title':listing.title,'url':listing.url,
            'supplier_name':listing.source_name,
            'price_gbp':observation.get('item_gbp'),'image_url':(listing.image_urls or [None])[0],
            'seller_product_claims':capture.get('seller_product_claims'),
            'supplier_handle':capture.get('supplier_product_handle'),
            'digital_product':capture.get('digital_product') is True,
            'licence_review_fingerprint':observation.get('licence_review_fingerprint'),
            'licence_source_reviewed':observation.get('licence_source_reviewed') is True,
            'fresh':observation.get('fresh') is True,'stock_status':observation.get('stock_status'),
            'stock_evidence':observation.get('stock_evidence'),
            'product_properties':observation.get('product_properties') or {},
            'catalogue_statuses':[{'playbook_id':row.playbook_id,'status':row.status} for row in variants],
            'terms_url':_gamers_outlet_terms_url(listing),
            'category':supplier.get('category'),'customer_offering_enabled':False})
    return result


async def approve_all_current_supplier_sources(db,expected_proposals,actor_id):
    """Batch-review only current proposal IDs and the exact source facts shown."""
    await _lock_playbook_mutations(db)
    rows=await current_proposals(db)
    expected={item['proposal_id']:item for item in expected_proposals}
    actual={row['proposal_id']:row for row in rows}
    if not expected:
        raise HTTPException(422,'Select at least one proposal for supplier review')
    # The scheduled Playbook thread can add, resolve or replace proposals while
    # the review page is open. Review the still-pending IDs only; exact role,
    # listing and capture fingerprints below prevent stale/new facts from being
    # approved. Missing IDs are reported instead of cancelling the whole batch.
    current=[row for row in rows if row['proposal_id'] in expected]
    totals={'proposals':len(current),'skipped_proposals':len(expected)-len(current),
        'imported':0,'reused':0,'pending_roles':[],'prices_published':False}
    for row in current:
        result=await approve_current_supplier_sources(db,row['proposal_id'],row['revision_sha256'],actor_id,
            expected[row['proposal_id']].get('source_evidence'))
        totals['imported']+=result['imported']
        totals['reused']+=result['reused']
        totals['pending_roles'].extend({'cell_id':row['cell_id'],'role':role} for role in result['pending_roles'])
    return totals


def _repricing_snapshot(offer):
    offer=offer or {}
    return {'revision_sha256':offer.get('revision_sha256'),
        'approved_revision_sha256':offer.get('approved_revision_sha256'),
        'delivery_products':deepcopy(offer.get('delivery_products') or {}),
        'component_pace_options':deepcopy(offer.get('component_pace_options') or {})}


def _baseline_for_repricing(parent, cell_id):
    pricing=parent.pricing_model or {}
    return ((pricing.get('repricing_baselines') or {}).get(cell_id)
        or (pricing.get('managed_offers') or {}).get(cell_id) or {})


def _lock_policy_to_offer_prices(policy, offer):
    if policy is None:return None
    for mode,quote in (offer.get('delivery_products') or {}).items():
        price=quote.get('recommended_price_gbp') if isinstance(quote,dict) else None
        if mode in policy.modes and price is not None:
            policy.modes[mode].repricing_price_gbp=Decimal(str(price))
    return policy


def _baseline_pace_costs(offer, mode):
    costs={}
    pace_options=offer.get('component_pace_options') or {}
    for option in pace_options.get(mode) or []:
        sources=option.get('sources') or []
        if mode=='flexible':
            fixed=[source for source in sources if str(source.get('listing_type') or '').casefold()
                in {'buy_it_now','fixed_price','retail','software_download'}]
            if not fixed:
                standard=next((row for row in pace_options.get('standard') or []
                    if row.get('role')==option.get('role') and row.get('variant_id')==option.get('variant_id')),None)
                fixed=list(standard.get('sources') or []) if standard else []
            sources=fixed
        if not sources or not option.get('role'):continue
        source=sources[0]
        try:
            item=Decimal(str(source['item_gbp']))
            delivery=Decimal(str(source.get('delivery_gbp') or '0'))
            quantity=Decimal(str(option.get('quantity') or 1))
        except (KeyError,TypeError,ValueError,ArithmeticError):
            continue
        if not all(value.is_finite() and value>=0 for value in (item,delivery,quantity)) or quantity<=0:continue
        costs[str(option['role'])]={'landed_gbp':(item+delivery)*quantity,
            'postage_verified':source.get('postage_verified') is True,
            'supplier_url':source.get('url'),'variant_id':option.get('variant_id')}
    return costs


# A warning is an advisory missing fact (PSU format/length): never claim it fits.
_FIT_VERDICTS={'pass':'compatible','error':'incompatible',
    'unknown':'insufficient_evidence','warning':'insufficient_evidence'}


def _cumulative_repricing_position(baseline, mode, current_offer, *, threshold=Decimal('0.05')):
    previous_quote=((baseline.get('delivery_products') or {}).get(mode) or {})
    previous_price=previous_quote.get('recommended_price_gbp')
    if previous_price is None:return None
    try:previous_price=Decimal(str(previous_price))
    except (TypeError,ValueError,ArithmeticError):return None
    if not previous_price.is_finite() or previous_price<=0:return None
    old=_baseline_pace_costs(baseline,mode)
    new=_baseline_pace_costs(current_offer,mode)
    roles=set(old)|set(new)
    if not roles or any(role not in old or role not in new
            or not old[role]['postage_verified'] or not new[role]['postage_verified'] for role in roles):
        return {'status':'review_incomplete','required':True,'reason':'landed_cost_evidence_incomplete',
            'previous_build_price_gbp':str(previous_price),'repricing_price_gbp':str(previous_price),
            'old_landed_gbp':None,'new_landed_gbp':None,'change_gbp':None,'change_fraction':None,'components':[]}
    old_total=sum((old[role]['landed_gbp'] for role in roles),Decimal(0))
    new_total=sum((new[role]['landed_gbp'] for role in roles),Decimal(0))
    delta=new_total-old_total
    if old_total<=0:
        required=True
        movement=None
    else:
        movement=abs(delta)/old_total
        required=movement>=threshold
    # Below 5%, the price moves £-for-£ automatically, but the cost baseline
    # remains frozen until the owner approves the threshold-triggered reprice.
    target=previous_price+delta
    component_changes=[{'role':role,'old_landed_gbp':str(old[role]['landed_gbp']),
        'new_landed_gbp':str(new[role]['landed_gbp']),
        'change_gbp':str(new[role]['landed_gbp']-old[role]['landed_gbp']),
        'old_supplier_url':old[role].get('supplier_url'),'new_supplier_url':new[role].get('supplier_url'),
        'old_variant_id':old[role].get('variant_id'),'new_variant_id':new[role].get('variant_id')}
        for role in sorted(roles) if old[role]['landed_gbp']!=new[role]['landed_gbp']]
    return {'status':'approval_required' if required else 'below_threshold',
        'required':required,'reason':'cumulative_landed_cost_change_at_or_above_threshold' if required else None,
        'previous_build_price_gbp':str(previous_price),'repricing_price_gbp':str(target),
        'old_landed_gbp':str(old_total),'new_landed_gbp':str(new_total),
        'change_gbp':str(delta),'change_fraction':str(movement) if movement is not None else None,
        'threshold_fraction':str(threshold),'components':component_changes}


def component_price_change_review(previous_offer, current_offer, *, threshold=Decimal('0.05')):
    """Compare cumulative per-pace BOM cost with the last owner-approved repricing."""
    if not previous_offer:
        return {'required':False,'threshold_fraction':str(threshold),'changes':[]}
    if not previous_offer.get('component_pace_options'):
        old_prices=previous_offer.get('delivery_products') or {}
        new_prices=(current_offer or {}).get('delivery_products') or {}
        changes=[]
        for mode in ('standard','fast_track','flexible'):
            old_price=(old_prices.get(mode) or {}).get('recommended_price_gbp')
            new_price=(new_prices.get(mode) or {}).get('recommended_price_gbp')
            if old_price is None or new_price is None:
                continue
            current_costs=_baseline_pace_costs(current_offer or {},mode)
            current_is_verified=bool(current_costs) and all(
                item['postage_verified'] for item in current_costs.values())
            changes.append({'mode':mode,'review_reason':'repricing_baseline_missing',
                'old_build_price_gbp':old_price,'new_build_price_gbp':new_price,
                'old_landed_gbp':None,
                'new_landed_gbp':(str(sum((item['landed_gbp'] for item in current_costs.values()),Decimal(0)))
                    if current_is_verified else None),
                'change_gbp':None,'change_fraction':None,'threshold_fraction':str(threshold),
                'components':([{'role':role,'old_landed_gbp':None,
                    'new_landed_gbp':str(item['landed_gbp']),'change_gbp':None}
                    for role,item in sorted(current_costs.items())] if current_is_verified else [])})
        return {'required':bool(changes),'threshold_fraction':str(threshold),'changes':changes}
    changes=[]
    for mode in ('standard','fast_track','flexible'):
        old_quote=((previous_offer.get('delivery_products') or {}).get(mode) or {})
        if old_quote.get('recommended_price_gbp') is None:continue
        old=_baseline_pace_costs(previous_offer,mode)
        new=_baseline_pace_costs(current_offer or {},mode)
        roles=set(old)|set(new)
        if not roles:continue
        position=_cumulative_repricing_position(previous_offer,mode,current_offer or {},threshold=threshold)
        if position is None:continue
        if not position.get('required'):continue
        changes.append({'mode':mode,'review_reason':position.get('reason'),
            'old_build_price_gbp':position.get('previous_build_price_gbp'),
            'new_build_price_gbp':position.get('repricing_price_gbp'),
            'old_landed_gbp':position.get('old_landed_gbp'),
            'new_landed_gbp':position.get('new_landed_gbp'),
            'change_gbp':position.get('change_gbp'),
            'change_fraction':position.get('change_fraction'),
            'threshold_fraction':position.get('threshold_fraction'),
            'components':position.get('components') or []})
    return {'required':bool(changes),'threshold_fraction':str(threshold),'changes':changes}


async def refresh_playbooks(db,actor_id=0,progress=None,*,catalogue_sync=None, maintain_live_offers=True,
        resolve_missing=True, cell_ids=None, defer_compatibility=True, allow_model_identity_extraction=True,
        reconcile_catalogue_cpks=True, import_verified_prices=False):
    import asyncio
    if cell_ids is not None and (not cell_ids or set(cell_ids)-{row['id'] for row in definitions()['builds']}):
        raise HTTPException(422,'Choose existing Playbook cell IDs to rebuild')
    if progress: progress('Linking captured catalogue products')
    sync=catalogue_sync if catalogue_sync is not None else await sync_bestseller_catalogues(db)
    from app.services.catalogue_cpk import reconcile_active_catalogue_cpks
    if reconcile_catalogue_cpks:
        # Lock only while the catalogue identity pass is actually writing.
        # Commit immediately afterwards to release the scraper's shared CPK lock.
        await db.execute(text('SELECT pg_advisory_xact_lock(61311, 1)'))
        cpk_reconciliation=await reconcile_active_catalogue_cpks(db,
            allow_model_extraction=resolve_missing and allow_model_identity_extraction)
        await db.commit()
    else:
        cpk_reconciliation={'skipped':'already_reconciled_for_chunked_rebuild'}
    # Proposal updates and approvals serialize on a separate lock; scrape CPK
    # writers must never hold up a cell whose identity phase is already done.
    await _lock_playbook_mutations(db)
    sync={**sync,'catalogue_cpk':cpk_reconciliation}
    if cpk_reconciliation.get('asin_observations_backfilled',0):
        relinked=await sync_bestseller_catalogues(db,check_free_software=False)
        sync={**sync,'post_identity_catalogue_sync':relinked}
    parents={row.name:row for row in (await db.execute(select(Playbook).where(Playbook.status=='active'))).scalars().all()}
    settings=await db.get(AppSettings,1)
    from app.services.hardware_performance import load_benchmark_context
    benchmark_index,_=await load_benchmark_context(db)
    paid_sales=await paid_component_sales(db)
    pools={};offers=[];source_cache={};prepared=set()
    compatibility_slots=asyncio.Semaphore(3)
    for definition in definitions()['builds']:
        if cell_ids is not None and definition['id'] not in cell_ids:
            continue
        parent=parents.get(definition['segment'])
        if parent is None:
            raise HTTPException(409,f"Automatic Playbook bootstrap needs the {definition['segment']} segment")
        if parent.id not in pools:
            if progress: progress(f"Loading {parent.name} catalogue candidates")
            pools[parent.id]=await _catalogue_candidates(db,parent.id,'curated',source_cache)
        if parent.id not in prepared:
            # Exact-source validation is preparation, not publication authority.
            # Live offers keep commercial evidence imports behind the live policy.
            # A proposal rebuild may also record fresh, exact, new retail captures
            # (import_current_catalogue_prices enforces that); approval still
            # needs the operator, and nothing here publishes a price.
            pools[parent.id]=await prepare_candidates(db,parent,pools[parent.id],
                reconcile_prices=(maintain_live_offers and mvp_enabled(parent)) or import_verified_prices)
            prepared.add(parent.id)
        if progress: progress(f"Rechecking {definition['id']} compatibility and delivery prices")
        offer=await build_cell_offer(db,definition,parent,settings,pools[parent.id],benchmark_index,paid_sales)
        offer=await _stock_replacements(db,offer,parent,pools[parent.id])
        offer=await apply_configured_cell_budget_gate(db,definition,parent,offer)
        approved_offer=_baseline_for_repricing(parent,definition['id'])
        offer['price_change_review']=component_price_change_review(approved_offer,offer)
        history=(await db.execute(select(PlaybookProposal).where(PlaybookProposal.playbook_id==parent.id,
            PlaybookProposal.action=='UPDATE').order_by(PlaybookProposal.id.desc()))).scalars().all()
        previous=next((row for row in history if (row.demand_signals or {}).get('source')==SOURCE
            and (row.proposed_data or {}).get('cell_id')==definition['id']),None)
        workshop_review=(previous.proposed_data or {}).get('workshop_compatibility_review') if previous else None
        if workshop_review:
            from app.services.workshop_compatibility import workshop_fingerprint
            if workshop_review.get('input_sha256')==workshop_fingerprint(offer):
                offer['workshop_compatibility_review']=deepcopy(workshop_review)
        unchanged=bool(previous and (previous.proposed_data or {}).get('revision_sha256')==offer['revision_sha256'])
        if unchanged and previous.status=='approved':
            # A previously approved offer can be paused by the source watchdog.
            # If its supplier evidence recovers without changing the commercial
            # revision, recreate a pending review proposal so restoration still
            # passes the same compatibility and approval gates.
            from app.models.curated_build_segment import CuratedBuildSegment
            managed=((parent.pricing_model or {}).get('managed_offers') or {}).get(definition['id']) or {}
            paused_segment=(await db.execute(select(CuratedBuildSegment).where(
                CuratedBuildSegment.customer_type==definition['segment'],
                CuratedBuildSegment.budget_level==definition['tier']))).scalar_one_or_none()
            if not (managed.get('approved_revision_sha256') and paused_segment and not paused_segment.is_live):
                offers.append(offer)
                continue
        elif unchanged and previous.status!='pending':
            # Preserve an operator's explicit rejection (or other resolved
            # state); only an approved offer may enter recovery review again.
            offers.append(offer)
            continue
        if unchanged and previous.status=='pending':
            previous.proposed_data=deepcopy(offer)
            offers.append(offer)
            continue
        from app.services.playbook_book import record_cell_event
        old_offer=(previous.proposed_data or {}) if previous else {}
        def audit_state(value):
            return {key:value.get(key) for key in ('revision_sha256','components','delivery_products','blockers','availability_replacements','price_change_review','selection_rationale')}
        record_cell_event(db,definition['id'],'proposal_recalculated',
            ('Unavailable or inactive build components triggered active-catalogue replacements and full Playbook revalidation'
                if offer.get('availability_replacements') else
                'Catalogue refresh recalculated selected products, prices and blockers; no live offer was changed'),
            audit_state(old_offer),audit_state(offer),actor_id)
        existing=previous if previous and previous.status=='pending' else None
        if existing is None:
            existing=PlaybookProposal(playbook_id=parent.id,action='UPDATE',status='pending',
                reason=('Availability replacement candidate; compatibility, exact source, pricing and publication rules rechecked'
                    if offer.get('availability_replacements') else
                    'Automatically assembled from the curated catalogue and exact source listings'),
                proposed_data=deepcopy(offer),demand_signals={'source':SOURCE})
            db.add(existing)
        else:
            # Keep a separate immutable-before-review snapshot. Sharing the
            # same dict lets the later LLM mutation also mutate SQLAlchemy's
            # remembered old JSON value, so its final assignment is not
            # detected and the saved review remains review_pending.
            existing.proposed_data=deepcopy(offer)
            if offer.get('availability_replacements'):
                existing.reason='Availability replacement candidate; compatibility, exact source, pricing and publication rules rechecked'
        if (offer.get('price_change_review') or {}).get('required'):
            existing.reason='Owner review required: cumulative landed-cost movement is at or above 5% or cost evidence is incomplete'
        offers.append(offer)
    await db.flush()
    if resolve_missing and not maintain_live_offers:
        from app.services.playbook_requirement_catalogue import link_missing_requirements
        repairs=await link_missing_requirements(db,offers)
        if repairs['linked']:
            if progress: progress(f"Linked {repairs['linked']} required supplier products; rebuilding complete drafts")
            result=await refresh_playbooks(db,actor_id,progress=progress,catalogue_sync=sync,
                maintain_live_offers=False,resolve_missing=False,cell_ids=cell_ids,
                allow_model_identity_extraction=allow_model_identity_extraction,
                reconcile_catalogue_cpks=reconcile_catalogue_cpks)
            result['requirement_repairs']=repairs
            return result
    from app.services.playbook_mvp import maintain_offers
    maintenance=(await maintain_offers(db,parents,offers) if maintain_live_offers else
        {'published':[], 'restored':[], 'paused':[], 'exceptions':[], 'skipped':'proposal_only_rebuild'})
    return {'maintenance':maintenance,'catalogue_sync':sync,'cells':len(offers),'complete_hardware':sum(row['complete_hardware'] for row in offers),
        'ready_for_approval':sum(not row['blockers'] for row in offers),'offers':offers}


async def current_proposals(db, *, offset=0, limit=None):
    query=select(PlaybookProposal).where(PlaybookProposal.action=='UPDATE',
        PlaybookProposal.status=='pending',
        PlaybookProposal.demand_signals['source'].as_string()==SOURCE
    ).order_by(PlaybookProposal.id.desc())
    if limit is not None:
        query=query.offset(offset).limit(limit)
    rows=(await db.execute(query)).scalars().all()
    now=_utcnow()
    recent=(await db.execute(select(Order.specs,Order.created_at,Order.stripe_payment_intent_id)
        .where(Order.created_at>=now-timedelta(days=60),Order.created_at<=now,
            Order.status!=OrderStatus.CANCELLED,Order.refund_id.is_(None))
        .order_by(Order.created_at.desc()))).all()
    sales_by_cell={}
    for specs,created_at,payment_intent_id in recent:
        if not isinstance(specs,dict):
            continue
        payment=specs.get('payment_evidence') if isinstance(specs.get('payment_evidence'),dict) else {}
        if payment.get('status')!='succeeded' and not payment_intent_id:
            continue
        cell_id=str(specs.get('curated_build_id') or '').strip()
        if not cell_id:
            continue
        item=sales_by_cell.setdefault(cell_id,{'last_30_days':0,'previous_30_days':0,
            'delivery_options':{'fast_track':0,'standard':0,'flexible':0},'last_paid_order_at':None})
        age=now-created_at
        if age<=timedelta(days=30):
            item['last_30_days']+=1
        else:
            item['previous_30_days']+=1
        quote=specs.get('commercial_quote') if isinstance(specs.get('commercial_quote'),dict) else {}
        mode=str(specs.get('delivery_option') or quote.get('delivery_option') or '').casefold()
        if mode in item['delivery_options']:
            item['delivery_options'][mode]+=1
        if item['last_paid_order_at'] is None:
            item['last_paid_order_at']=created_at.replace(tzinfo=timezone.utc).isoformat()
    journey_rows=(await db.execute(select(AnalyticsEvent.event_name,AnalyticsEvent.session_id,
        AnalyticsEvent.properties).where(AnalyticsEvent.source=='curated_journey',
        AnalyticsEvent.occurred_at>=now-timedelta(days=30)))).all()
    journey_by_cell={}
    event_metric={'curated_build_view':'view_sessions','component_selected':'configured_sessions',
        'case_selected':'configured_sessions','build_added_to_cart':'cart_sessions',
        'checkout_started':'checkout_sessions'}
    for event_name,session,properties in journey_rows:
        cell_id=(properties or {}).get('curated_build_id') if isinstance(properties,dict) else None
        metric=event_metric.get(event_name)
        if not cell_id or not metric or not session:
            continue
        item=journey_by_cell.setdefault(cell_id,{'view_sessions':set(),'configured_sessions':set(),
            'cart_sessions':set(),'checkout_sessions':set()})
        item[metric].add(session)
    journey_counts={cell_id:{key:len(sessions) for key,sessions in metrics.items()}
        for cell_id,metrics in journey_by_cell.items()}
    positions={row['id']:index for index,row in enumerate(definitions()['builds'])}
    items=[{'proposal_id':row.id,**row.proposed_data} for row in rows
        if (row.demand_signals or {}).get('source')==SOURCE]
    for item in items:
        # Pace-specific source options are used by storefront/public catalogue
        # consumers, not this supplier review workspace. They duplicate source
        # captures already present on each component and needlessly enlarge the
        # operator proposal response.
        item.pop('component_pace_options', None)
        item['storefront_sales']=sales_by_cell.get(item['cell_id'],{
            'last_30_days':0,'previous_30_days':0,
            'delivery_options':{'fast_track':0,'standard':0,'flexible':0},'last_paid_order_at':None})
        item['consented_journey']=journey_counts.get(item['cell_id'],{
            'view_sessions':0,'configured_sessions':0,'cart_sessions':0,'checkout_sessions':0})
    return sorted(items,key=lambda row:positions.get(row['cell_id'],10000))


async def annotate_supplier_cost_reviews(db, proposals):
    """Expose whether an operator saved the exact capture shown in each proposal."""
    from copy import deepcopy
    from app.models.commerce_evidence import SupplierOfferEvidence
    from app.services.commercial_source_validation import (bounded_evidence_reference,
        delivery_estimate_source_label)
    from datetime import datetime, timezone
    from decimal import Decimal, InvalidOperation

    proposals = deepcopy(proposals)
    expected = {}
    for proposal in proposals:
        for part in proposal.get('components', []):
            source = part.get('source_observation') or {}
            fingerprint = source.get('fingerprint')
            observation_id = source.get('observation_id')
            url = source.get('url')
            if not fingerprint or not url:
                continue
            part_key = (f"case:{part['case_catalogue_id']}" if part.get('role') == 'case'
                and part.get('case_catalogue_id') else f"variant:{part.get('variant_id')}")
            evidence_ref = bounded_evidence_reference(str(url))
            # Suggested offers assembled from an immutable product capture can
            # have no Gem Radar observation ID. Their review is still saved as
            # a URL-bound supplier snapshot, so retain the exact facts to match.
            evidence_source = (f"catalogue_import:{observation_id}:{fingerprint[:16]}"
                if observation_id else None)
            expected[(part_key, evidence_ref)] = (source, evidence_source)

    if not expected:
        return proposals
    rows = (await db.execute(select(SupplierOfferEvidence).where(
        SupplierOfferEvidence.part_key.in_({key[0] for key in expected}),
        SupplierOfferEvidence.evidence_ref.in_({key[1] for key in expected}),
        SupplierOfferEvidence.captured_by_admin_id > 0,
    ).order_by(SupplierOfferEvidence.id.desc()))).scalars().all()
    saved = {}
    for row in rows:
        saved.setdefault((row.part_key, row.evidence_ref), []).append(row)

    def same_saved_snapshot(source, row):
        try:
            observed = datetime.fromisoformat(str(source.get('observed_at') or '').replace('Z', '+00:00'))
            if observed.tzinfo is None:
                return False
            item = Decimal(str(source.get('item_gbp')))
            delivery = Decimal(str(source.get('delivery_gbp') if source.get('postage_verified') is True else '0'))
        except (ValueError, TypeError, InvalidOperation):
            return False
        expected_stock = bool(source.get('active_listing') and source.get('stock_status') in {'available', 'in_stock'})
        expected_delivery_source = delivery_estimate_source_label(source.get('delivery_estimate_source'))
        return bool(
            row.condition == source.get('condition')
            and row.item_gbp == item
            and row.delivery_gbp == delivery
            and row.stock_confirmed is expected_stock
            and row.observed_at.astimezone(timezone.utc) == observed.astimezone(timezone.utc)
            and row.delivery_working_days == source.get('delivery_working_days')
            and row.delivery_estimate_source == expected_delivery_source
        )
    for proposal in proposals:
        for part in proposal.get('components', []):
            source = part.get('source_observation')
            if not isinstance(source, dict):
                continue
            part_key = (f"case:{part['case_catalogue_id']}" if part.get('role') == 'case'
                and part.get('case_catalogue_id') else f"variant:{part.get('variant_id')}")
            evidence_ref = bounded_evidence_reference(str(source.get('url') or ''))
            candidates = saved.get((part_key, evidence_ref), [])
            observation_id = source.get('observation_id')
            evidence_source = (f"catalogue_import:{observation_id}:{str(source.get('fingerprint') or '')[:16]}"
                if observation_id else None)
            row = next((candidate for candidate in candidates
                if (evidence_source and candidate.evidence_source == evidence_source)
                or same_saved_snapshot(source, candidate)), None)
            part['source_observation'] = {**source,
                'supplier_cost_reviewed': bool(row),
                'supplier_cost_reviewed_at': row.captured_at.isoformat() if row else None}
    return proposals


async def list_motherboard_engineering_suggestions(db):
    """Expose only Playbook-linked, unreviewed research for operator review."""
    rows=(await db.execute(select(MotherboardSpec).where(MotherboardSpec.source.in_(('ai_generated','manufacturer_capture','listing_title')),
        MotherboardSpec.reviewed.is_(False)).order_by(MotherboardSpec.id))).scalars().all()
    suggestions=[]
    for row in rows:
        evidence=row.raw_ai_response if isinstance(row.raw_ai_response,dict) else {}
        if not evidence.get('playbook_source_url') or not evidence.get('playbook_source_title'):
            continue
        manufacturer=evidence.get('manufacturer_source_capture') or {}
        suggestions.append({'id':row.id,'canonical_model':row.canonical_model,'brand':row.brand,
            'socket':row.socket,'ram_type':row.ram_type,'ram_slots':row.ram_slots,
            'max_ram_gb':row.max_ram_gb,'form_factor':row.form_factor,
            'chipset':row.chipset,'m2_slots':row.m2_slots,'sata_ports':row.sata_ports,
            'source_title':evidence['playbook_source_title'],'source_url':evidence['playbook_source_url'],
            'manufacturer_source_url':manufacturer.get('source_url'),
            'manufacturer_source_title':manufacturer.get('source_title'),
            'manufacturer_source_captured_at':manufacturer.get('captured_at'),
            'manufacturer_facts_captured':bool(manufacturer.get('facts')),
            'listing_title_facts_captured':bool((evidence.get('listing_title_fact_capture') or {}).get('facts')),
            'source_basis':evidence.get('research_basis')})
    return suggestions


_PLAYBOOK_ENGINEERING_FIELDS={
    'cpu': {'socket':('socket','cpu socket'),'power_w':('tdp','processor base power','thermal design power')},
    'motherboard': {'socket':('cpu socket','processor socket'),'ram_type':('memory type','supported memory','system memory type','ram memory technology'),
        'ram_slots':('memory slots','number of memory slots','available memory slots'),'form_factor':('form factor','motherboard form factor'),
        'm2_slots':('m.2 slots','m.2 socket count'),'sata_ports':('sata ports','sata connectors','total sata ports')},
    'gpu': {'length_mm':('graphics card length','gpu length','card length'),
        'gpu_interface':('graphics card interface','gpu interface','pci express interface'),
        'power_w':('graphics card power','gpu power','total graphics power')},
    'ram': {'ram_type':('memory technology','memory type'),'ram_modules':('number of modules','memory modules'),
        'ram_height_mm':('memory module height','ram height')},
    'cooling': {'supported_sockets':('socket compatibility','supported cpu sockets'),
        'height_mm':('cooler height','heatsink height'),'radiator_mm':('radiator size','radiator length'),
        'ram_clearance_mm':('ram clearance','memory clearance'),
        'front_radiator_depth_mm':('front radiator thickness','front radiator depth')},
    'psu': {'wattage':('wattage','maximum power','power output','rated power'),'form_factor':('power supply form factor','psu form factor'),
        'length_mm':('power supply length','psu length'),'psu_connectors':('power connectors','connector configuration')},
    'storage': {'storage_interface':('interface','storage interface'),'m2_length':('m.2 form factor','m.2 length')},
    'storage_secondary': {'storage_interface':('interface','storage interface'),'m2_length':('m.2 form factor','m.2 length')},
    'case': {'max_gpu_length_mm':('maximum gpu length','maximum graphics card length'),
        'max_cooler_height_mm':('maximum cpu cooler height','maximum cooler height'),
        'max_psu_length_mm':('maximum power supply length','maximum psu length')},
}

# These are the same typed fields consumed by studio_fit's reviewed records.
# Only explicitly labelled source values may enter a suggestion.
_PLAYBOOK_ENGINEERING_FIELDS['cpu']['cpu_id']=('cpu id','processor model number')
_PLAYBOOK_ENGINEERING_FIELDS['cpu']['integrated_graphics']=('integrated graphics','processor graphics included')
_PLAYBOOK_ENGINEERING_FIELDS['cooling']['cooling_capacity_w']=('cooling capacity','rated cooling capacity')
_PLAYBOOK_ENGINEERING_FIELDS['motherboard'].update({
    'gpu_interfaces':('graphics card interface','gpu interface','pci express interface'),
    'storage_interfaces':('supported storage interfaces',),
    'm2_lengths':('supported m.2 lengths',),
    'bios_cpu_ids':('bios supported cpu ids',),
})
_PLAYBOOK_ENGINEERING_FIELDS['gpu']['gpu_power_connectors']=('required power connectors','gpu power connectors')
_PLAYBOOK_ENGINEERING_FIELDS['case'].update({
    'psu_form_factors':('supported psu form factors',),
    'supported_form_factors':('supported motherboard form factors',),
    'sata_bays':('sata drive bays',),
})


def _structured_engineering_value(target,value):
    """Parse explicit source lists/counts without guessing omitted capabilities."""
    if target in {'psu_connectors','gpu_power_connectors'}:
        connectors={}
        aliases={'8-pin':'8pin','6-pin':'6pin','12vhpwr':'12vhpwr','12v-2x6':'12v2x6'}
        for item in re.split(r'\s*[;,]\s*',value):
            match=re.fullmatch(r'(\d+)\s*[x×]\s*(8-pin|6-pin|12vhpwr|12v-2x6)',item.strip(),re.I)
            if not match:return None
            key=aliases[match.group(2).casefold()]
            if key in connectors:return None
            connectors[key]=int(match.group(1))
        return connectors or None
    items=[item.strip() for item in re.split(r'\s*[;,]\s*',value)]
    if not items or any(not item for item in items):return None
    if target=='m2_lengths':
        return [int(item) for item in items] if all(re.fullmatch(r'\d{4,5}',item) for item in items) else None
    if target in {'gpu_interface','gpu_interfaces'}:
        if all(re.search(r'(?i)\bPCI\s*[- ]?(?:Express|e)\b',item) for item in items):
            return 'pcie' if target=='gpu_interface' else ['pcie']
        return None
    if target=='storage_interfaces':
        return [item.casefold() for item in items] if all(item.casefold() in {'nvme','sata'} for item in items) else None
    if target in {'psu_form_factors','supported_form_factors'}:
        return [item.casefold() for item in items] if all(item.casefold() in {'atx','matx','itx','sfx','sfx-l','e-atx'} for item in items) else None
    if target in {'cpu_id','bios_cpu_ids'}:
        if not all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}',item) for item in items):return None
        return items[0] if target=='cpu_id' and len(items)==1 else items if target=='bios_cpu_ids' else None
    return None


def _source_engineering_values(role,properties,title=None,*,conflicts=None):
    """Extract only explicitly labelled catalogue-page values; never infer fit facts."""
    import re
    fields=_PLAYBOOK_ENGINEERING_FIELDS.get(role,{})
    source_maps=properties if isinstance(properties,list) else [properties]
    by_label={}
    for source_map in source_maps:
        for label,value in (source_map or {}).items():
            if value is None:continue
            normalized=re.sub(r'[^a-z0-9.]+',' ',str(label).casefold()).strip()
            by_label.setdefault(normalized,[]).extend(str(item).strip()
                for item in (value if isinstance(value,list) else [value]))
    result={}
    ambiguous=set()
    numeric={'power_w','length_mm','height_mm','radiator_mm','ram_clearance_mm','ram_slots','ram_modules','m2_slots','sata_bays','sata_ports','wattage','cooling_capacity_w','m2_length','ram_height_mm','front_radiator_depth_mm','max_gpu_length_mm','max_cooler_height_mm','max_psu_length_mm'}
    for target,labels in fields.items():
        values=[value for label in labels for value in by_label.get(label,[]) if value]
        if target=='socket':
            values=[re.sub(r'\s+','',re.sub(r'(?i)^socket\s+','',value)).casefold() for value in values]
        elif target=='ram_type':
            values=[re.sub(r'(?i)\s+SDRAM$','',value).replace(' ','').casefold() for value in values]
        elif target in {'storage_interface','form_factor'}:
            aliases={'micro-atx':'matx','micro atx':'matx','m-atx':'matx','mini-itx':'itx'} if target=='form_factor' else {}
            values=[aliases.get(value.casefold(),value.casefold()) for value in values]
        elif target in numeric:
            normalized=[]
            for value in values:
                number=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:w|watts?|mm|slots?|modules?|ports?)?\s*',value,re.I)
                normalized.append(format(Decimal(number.group(1)).normalize(),'f') if number else value)
            values=normalized
        if len(set(values))!=1:
            if values:ambiguous.add(target)
            continue
        value=values[0]
        if target=='integrated_graphics':
            if value.casefold() in {'yes','true','included'}:result[target]=True
            elif value.casefold() in {'no','false','none','not included'}:result[target]=False
        elif target in numeric:
            match=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:w|watts?|mm|slots?|modules?|ports?)?\s*',value,re.I)
            if not match: continue
            number=float(match.group(1))
            if not number.is_integer(): continue
            result[target]=int(number)
        elif target in {'socket','ram_type','storage_interface','form_factor'}:
            if target=='socket':value=re.sub(r'(?i)^socket\s+','',value)
            if target=='ram_type':value=re.sub(r'(?i)\s+SDRAM$','',value)
            match={'socket':r'(?i)(?:AM[2345]|sTRX4|sTR5|LGA\s*\d{4,5})',
                'ram_type':r'(?i)DDR[345]', 'storage_interface':r'(?i)(?:NVMe|SATA)',
                'form_factor':r'(?i)(?:ATX|micro-ATX|mATX|mini-ITX|E-ATX|SFX-L?|ATX12VO)'}[target]
            found=re.fullmatch(match,value)
            if found:
                canonical=found.group(0).replace(' ','').casefold()
                if target=='form_factor': canonical={'micro-atx':'matx','mini-itx':'itx','sfx':'sfx','sfx-l':'sfx-l'}.get(canonical,canonical)
                result[target]=canonical
        elif target=='supported_sockets':
            matches=re.findall(r'(?i)(?:AM[2345]|sTRX4|sTR5|LGA\s*\d{4,5})',value)
            if matches and len(matches)<=12: result[target]=list(dict.fromkeys(item.replace(' ','').casefold() for item in matches))
        elif target in {'gpu_interface','gpu_interfaces','psu_connectors','gpu_power_connectors','storage_interfaces','m2_lengths',
                'bios_cpu_ids','cpu_id','psu_form_factors','supported_form_factors'}:
            parsed=_structured_engineering_value(target,value)
            if parsed is not None:result[target]=parsed
    title=str(title or '')
    title_values={}
    if role=='cpu':
        sockets=set(re.findall(r'(?i)\b(AM[2345]|LGA\s*\d{4,5})\s*(?:socket)?\b',title))
        powers=set(re.findall(r'(?i)\b(\d{2,3})\s*W\s*TDP\b',title))
        if len(sockets)==1:title_values['socket']=next(iter(sockets)).replace(' ','').casefold()
        if len(powers)==1:title_values['power_w']=int(next(iter(powers)))
        if re.search(r'(?i)\b(?:no|without)\s+(?:integrated\s+)?(?:radeon\s+)?graphics\b|\b(?:integrated\s+)?(?:radeon\s+)?graphics\s+not\s+included\b',title):
            title_values['integrated_graphics']=False
        elif re.search(r'(?i)\bintegrated\s+(?:radeon\s+)?graphics\b|\b(?:radeon\s+)?graphics\s+included\b',title):
            title_values['integrated_graphics']=True
    elif role=='motherboard':
        from app.services.motherboard_spec_ai import title_verified_motherboard_facts
        verified=title_verified_motherboard_facts(title)
        title_values={key:value for key,value in verified.items()
            if key in {'socket','ram_type','ram_slots','form_factor','m2_slots','sata_ports'}}
    elif role=='ram':
        types=set(re.findall(r'(?i)\bDDR[345]\b',title))
        modules=set(re.findall(r'(?i)\b(\d+)\s*[x×]\s*\d+\s*GB\b',title))
        if len(types)==1:title_values['ram_type']=next(iter(types)).casefold()
        if len(modules)==1:title_values['ram_modules']=int(next(iter(modules)))
    elif role in {'storage','storage_secondary'}:
        lengths=set(re.findall(r'(?i)\bM\.2\s*(\d{4})\b',title))
        interfaces=set(re.findall(r'(?i)\b(NVMe|SATA)\b',title))
        if len(lengths)==1:title_values['m2_length']=int(next(iter(lengths)))
        if len(interfaces)==1:title_values['storage_interface']=next(iter(interfaces)).casefold()
    elif role=='psu':
        watts=set(re.findall(r'(?i)\b(\d{3,4})\s*W\b',title))
        if len(watts)==1:title_values['wattage']=int(next(iter(watts)))
    elif role=='cooling' and re.search(r'(?i)\b(?:socket|compatible|compatibility|supports?)\b',title):
        sockets=list(dict.fromkeys(item.replace(' ','').casefold() for item in
            re.findall(r'(?i)\b(?:AM[2345]|LGA\s*\d{4,5})\b',title)))
        if sockets:title_values['supported_sockets']=sockets
    elif role=='gpu':
        lengths=set(re.findall(r'(?i)\b(?:graphics card|gpu|card)\s+length\s*[:=]?\s*(\d{2,3})\s*mm\b',title))
        if len(lengths)==1:title_values['length_mm']=int(next(iter(lengths)))
    elif role=='case':
        gpu=set(re.findall(r'(?i)\b(?:max(?:imum)?\s+)?(?:graphics card|gpu)\s+length\s*[:=]?\s*(\d{2,3})\s*mm\b',title))
        cooler=set(re.findall(r'(?i)\b(?:max(?:imum)?\s+)?(?:cpu\s+)?cooler\s+height\s*[:=]?\s*(\d{2,3})\s*mm\b',title))
        if len(gpu)==1:title_values['max_gpu_length_mm']=int(next(iter(gpu)))
        if len(cooler)==1:title_values['max_cooler_height_mm']=int(next(iter(cooler)))
    if role=='gpu' and re.search(r'(?i)\bPCI(?:[- ]?Express|e)\b',title):
        title_values['gpu_interface']='pcie'
    if role=='motherboard' and re.search(r'(?i)\bPCI(?:[- ]?Express|e)\s*[0-9.]*\s*x\s*16\b',title):
        title_values['gpu_interfaces']=['pcie']
    for key,value in title_values.items():
        if key in ambiguous:continue
        if key in result and result[key]!=value:
            result.pop(key)
            ambiguous.add(key)
        else:result.setdefault(key,value)
    if conflicts is not None:conflicts.update(ambiguous)
    return result


def _playbook_engineering_suggestion(listing,role):
    import hashlib,json
    raw=listing.raw_specs if isinstance(listing.raw_specs,dict) else {}
    capture=raw.get('playbook_product_capture') if isinstance(raw.get('playbook_product_capture'),dict) else {}
    engineering_capture=(raw.get('playbook_product_engineering_capture')
        if isinstance(raw.get('playbook_product_engineering_capture'),dict) else {})
    engineering_capture_matches=(engineering_capture.get('url')==listing.url
        and isinstance(engineering_capture.get('product_properties'),dict))
    commercial_capture_matches=(capture.get('status')=='captured' and capture.get('url')==listing.url)
    capture_matches=engineering_capture_matches or commercial_capture_matches
    retailer_properties=(engineering_capture.get('product_properties') if engineering_capture_matches
        and engineering_capture.get('product_properties') else
        capture.get('product_properties') if commercial_capture_matches
        and isinstance(capture.get('product_properties'),dict) else {})
    catalog_capture=raw.get('playbook_amazon_catalog_capture') if isinstance(raw.get('playbook_amazon_catalog_capture'),dict) else {}
    catalog_properties=_amazon_catalog_engineering_properties(catalog_capture,role,listing.url)
    source_title=(engineering_capture.get('title') if engineering_capture_matches else None) or (
        capture.get('title') if capture.get('url')==listing.url else None) or listing.title
    conflicts=set()
    values=_source_engineering_values(role,[retailer_properties,catalog_properties],source_title,conflicts=conflicts)
    current=raw.get('configurator') or {}
    changes={key:{'reviewed':current[key],'captured':value} for key,value in values.items()
        if key in current and current[key]!=value} if current.get('reviewed') is True or current.get('review_invalidation') else {}
    required_fields=set(_PLAYBOOK_ENGINEERING_FIELDS.get(role,{}))
    evidence={'listing_id':listing.id,'role':role,'source_url':listing.url,
        'source_title':source_title,'captured_at':(
            engineering_capture.get('observed_at') if engineering_capture_matches else capture.get('observed_at')),
        'retailer_properties':retailer_properties,'amazon_catalog_properties':catalog_properties,
        'amazon_catalog_capture':catalog_capture,'suggested_specs':values,
        'previously_reviewed_specs':({key:value for key,value in current.items()
            if key in required_fields and key not in {'reviewed'} }
            if current.get('reviewed') is True and current.get('source_url')==listing.url else {}),
        'previously_reviewed_at':current.get('reviewed_at') if current.get('reviewed') is True
            and current.get('source_url')==listing.url else None,
        'missing_fields':sorted(required_fields-set(values)),
        'capture_status':('captured' if commercial_capture_matches else
            capture.get('status') if capture.get('url')==listing.url else 'not_captured_for_current_url'),
        'conflicted_fields':sorted(conflicts),'reviewed_value_changes':changes}
    fingerprint=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    status=('source_conflict' if conflicts else 'review_ready' if values else
            'needs_source_facts' if capture_matches else 'needs_product_capture')
    return {**evidence,'status':status,
        'properties':{'retailer':retailer_properties,'amazon_catalog':catalog_properties},'fingerprint':fingerprint}


def invalidate_conflicting_product_engineering(listing,role):
    """Retain the operator's old review in history, but stop certifying changed facts."""
    raw=dict(listing.raw_specs or {});current=raw.get('configurator') or {}
    if current.get('reviewed') is not True:return False
    reviewed_title=str(current.get('reviewed_product_title') or '').strip().casefold()
    current_title=str(listing.title or '').strip().casefold()
    same_reviewed_product=bool(reviewed_title and reviewed_title==current_title)
    if current.get('source_url') and current['source_url']!=listing.url and not same_reviewed_product:
        changes={'source_url':{'reviewed':current['source_url'],'captured':listing.url}}
        conflicting=set()
        source_fingerprint=fingerprint({'listing_id':listing.id,'changed_source_url':changes})
    else:
        suggestion=_playbook_engineering_suggestion(listing,role)
        if not suggestion:return False
        conflicting=set(suggestion['conflicted_fields']).intersection(current)
        changes=suggestion['reviewed_value_changes']
        if not conflicting and not changes:return False
        conflicting.update(changes)
        source_fingerprint=suggestion['fingerprint']
    history=list(raw.get('configurator_review_history') or [])
    history.append({'review':deepcopy(current),'superseded_by_source_fingerprint':source_fingerprint,
        'invalidated_at':datetime.now(timezone.utc).isoformat()})
    raw['configurator_review_history']=history
    raw['configurator']={**current,'reviewed':False,'review_invalidation':{
        'source_fingerprint':source_fingerprint,'conflicted_fields':sorted(conflicting),
        'reviewed_value_changes':changes}}
    listing.raw_specs=raw
    return True


def _amazon_catalog_engineering_properties(capture,role,listing_url):
    """Keep whitelisted labelled SP-API attributes; never treat item/package dimensions as fit data."""
    import re
    from urllib.parse import urlsplit
    match=re.search(r'/(?:dp|gp/product)/([A-Z0-9]{10})(?:/|$)',urlsplit(listing_url).path,re.I)
    if (capture.get('status')!='captured' or not match
            or capture.get('url')!=listing_url or str(capture.get('asin','')).upper()!=match.group(1).upper()):
        return {}
    aliases={
        'cpu':{'cpu_socket':'CPU Socket','processor_socket':'Processor Socket','socket_type':'Socket',
            'thermal_design_power':'TDP','tdp':'TDP','processor_base_power':'Processor Base Power'},
        'motherboard':{'cpu_socket':'CPU Socket','processor_socket':'Processor Socket','socket_type':'Socket',
            'memory_type':'Memory Type','ram_type':'Memory Type','form_factor':'Form Factor',
            'number_of_memory_slots':'Memory Slots','memory_slots':'Memory Slots','m2_slots':'M.2 Slots'},
        'gpu':{'graphics_card_length':'Graphics Card Length','gpu_length':'GPU Length'},
        'ram':{'memory_technology':'Memory Technology','memory_type':'Memory Type','number_of_memory_modules':'Number of Modules',
            'module_count':'Number of Modules','memory_module_height':'Memory Module Height'},
        'cooling':{'socket_compatibility':'Socket Compatibility','compatible_sockets':'Supported CPU Sockets',
            'cpu_cooler_height':'Cooler Height','cooler_height':'Cooler Height','radiator_size':'Radiator Size',
            'ram_clearance':'RAM Clearance'},
        'psu':{'wattage':'Wattage','rated_power':'Rated Power','psu_form_factor':'Power Supply Form Factor',
            'power_supply_length':'Power Supply Length'},
        'storage':{'storage_interface':'Storage Interface','interface':'Interface','m2_length':'M.2 Length','m2_size':'M.2 Form Factor'},
        'storage_secondary':{'storage_interface':'Storage Interface','interface':'Interface','m2_length':'M.2 Length','m2_size':'M.2 Form Factor'},
        'case':{'maximum_gpu_length':'Maximum GPU Length','max_gpu_length':'GPU Length','maximum_graphics_card_length':'Maximum Graphics Card Length',
            'maximum_cpu_cooler_height':'Maximum CPU Cooler Height','max_cooler_height':'Maximum Cooler Height',
            'maximum_power_supply_length':'Maximum Power Supply Length'},
    }.get(role,{})
    attributes=capture.get('attributes') if isinstance(capture.get('attributes'),dict) else {}
    result={}
    def values(node):
        if isinstance(node,list):return [value for item in node for value in values(item)]
        if not isinstance(node,dict):return [str(node)] if isinstance(node,(str,int,float)) else []
        if 'value' in node:
            value=node.get('value')
            if not isinstance(value,(str,int,float)):return []
            unit=node.get('unit') or node.get('unit_of_measure')
            if isinstance(unit,dict):unit=unit.get('value')
            unit={'millimeters':'mm','millimeter':'mm','watts':'W','watt':'W'}.get(str(unit).casefold(),unit)
            return [f'{value} {unit}' if unit else str(value)]
        return []
    for key,label in aliases.items():
        raw=attributes.get(key)
        found=list(dict.fromkeys(values(raw)))
        if found:result[label]=', '.join(found)
    return result


async def list_playbook_product_engineering_suggestions(db):
    """Return exact selected product facts requiring an operator compatibility review."""
    from app.models.listing import Listing
    proposals=await current_proposals(db)
    roles={}
    for proposal in proposals:
        for part in proposal.get('components',[]):
            if part.get('listing_id') and part.get('role') in _PLAYBOOK_ENGINEERING_FIELDS:
                roles.setdefault(part['listing_id'],part['role'])
        for upgrade in proposal.get('upsells',[]):
            part=upgrade.get('component') or {}
            if part.get('listing_id') and part.get('role') in _PLAYBOOK_ENGINEERING_FIELDS:
                roles.setdefault(part['listing_id'],part['role'])
    if not roles:return []
    listings=(await db.execute(select(Listing).where(Listing.id.in_(roles)).order_by(Listing.id))).scalars().all()
    suggestions=[]
    for listing in listings:
        suggestion=_playbook_engineering_suggestion(listing,roles[listing.id])
        current=(listing.raw_specs or {}).get('configurator') or {}
        if (suggestion['status']=='review_ready' and not suggestion['conflicted_fields']
                and current.get('reviewed') is True and current.get('source_url')==suggestion['source_url']
                and all(current.get(key)==value for key,value in suggestion['suggested_specs'].items())):
            continue
        suggestions.append(suggestion)
    return suggestions


async def approve_playbook_product_engineering(db,listing_id,fingerprint,actor,*,replace_reviewed_values=False):
    from fastapi import HTTPException
    from app.models.listing import Listing
    listing=(await db.execute(select(Listing).where(Listing.id==listing_id).with_for_update()
        .execution_options(populate_existing=True))).scalar_one_or_none()
    if listing is None:raise HTTPException(404,'Playbook catalogue product not found')
    roles={}
    for proposal in await current_proposals(db):
        for part in proposal.get('components',[]):
            if part.get('listing_id'):roles.setdefault(part['listing_id'],part.get('role'))
        for upgrade in proposal.get('upsells',[]):
            part=upgrade.get('component') or {}
            if part.get('listing_id'):roles.setdefault(part['listing_id'],part.get('role'))
    suggestion=_playbook_engineering_suggestion(listing,roles.get(listing_id,''))
    if not suggestion or suggestion['status']!='review_ready' or not suggestion['suggested_specs']:
        raise HTTPException(409,'No exact source-backed engineering facts are available to approve; collect the product or manufacturer specifications first')
    if suggestion['fingerprint']!=fingerprint:
        raise HTTPException(409,'The exact source capture or suggested facts changed; refresh before reviewing')
    if suggestion['conflicted_fields']:
        raise HTTPException(409,'The current source contains contradictory specification values; resolve the source conflict before approval')
    raw=dict(listing.raw_specs or {});current=raw.get('configurator') if isinstance(raw.get('configurator'),dict) else {}
    conflicts={key:(current[key],value) for key,value in suggestion['suggested_specs'].items()
        if key in current and current[key]!=value}
    previously_reviewed=current.get('reviewed') is True or bool(current.get('review_invalidation'))
    if conflicts and previously_reviewed and not replace_reviewed_values:
        raise HTTPException(409,'Review the previous and captured values and explicitly approve their replacement')
    if conflicts and previously_reviewed and not current.get('review_invalidation'):
        raw['configurator_review_history']=[*(raw.get('configurator_review_history') or []),
            {'review':deepcopy(current),'replaced_by':getattr(actor,'email',str(actor)),
             'replaced_at':datetime.now(timezone.utc).isoformat()}]
    current={key:value for key,value in current.items() if key!='review_invalidation'}
    raw['configurator']={**current,**suggestion['suggested_specs'],'reviewed':True,
        'source_url':suggestion['source_url'],'source_capture_at':suggestion['captured_at'],
        'source_properties':suggestion['properties'],'source_role':suggestion['role'],
        'reviewed_by':getattr(actor,'email',str(actor)),
        'reviewed_at':datetime.utcnow().isoformat()}
    listing.raw_specs=raw
    await db.flush()
    return {'listing_id':listing.id,'role':suggestion['role'],'approved_specs':suggestion['suggested_specs'],
        'reviewed':True,'published':False}


async def research_playbook_motherboard_specs(db, progress=None):
    """Capture exact official board specifications for review; never auto-approve."""
    from app.services.motherboard_spec_ai import extract_motherboard_spec, title_verified_motherboard_facts
    from app.services.playbook_motherboard_sources import (capture_official_motherboard_facts,
        _known_official_candidates,_model_name_prefix)
    from app.services.motherboard_matching import _normalize
    proposals=await current_proposals(db)
    parts=[]
    for proposal in proposals:
        parts.extend(part for part in proposal.get('components',[]) if part.get('role')=='motherboard')
        parts.extend(item.get('component') or {} for item in proposal.get('upsells',[])
            if item.get('role')=='motherboard')
    unique={part.get('listing_id'):part for part in parts if part.get('listing_id') and part.get('title')}
    known=(await db.execute(select(MotherboardSpec))).scalars().all()
    known_keys={_normalize(row.canonical_model) for row in known}
    pending_titles={_normalize((row.raw_ai_response or {}).get('playbook_source_title',''))
        for row in known if isinstance(row.raw_ai_response,dict) and not row.reviewed}
    known_by_title={_normalize((row.raw_ai_response or {}).get('playbook_source_title','')):row
        for row in known if isinstance(row.raw_ai_response,dict)
        and (row.raw_ai_response or {}).get('playbook_source_title')}
    created=[];updated=[];unresolved=[];manufacturer_unresolved=[];listing_titled=[]
    skipped=0;manufacturer_attempted=0
    manufacturer_captured=0
    # Search a small number each hour: official pages are fetched only for
    # exact active proposal models, under the brand's own domain, then saved
    # as review-required evidence. Subsequent cycles cover the remaining board
    # references without queuing a burst of web searches.
    manufacturer_limit=5
    # Spend the limited manufacturer fetch budget first on models with a
    # deterministic official product URL; this prevents the initial catalogue
    # ordering from starving later ROG/PRIME/TUF boards on every hourly pass.
    ordered_parts=sorted(unique.values(),key=lambda part:not _known_official_candidates(part['title']))
    research_parts=ordered_parts[:32]
    for index,part in enumerate(research_parts,1):
        if progress:
            progress(f'Researching motherboard source facts {index}/{len(research_parts)}')
        title=part['title'];normalized=_normalize(title)
        existing=known_by_title.get(normalized)
        if existing is None:
            exact=[row for row in known if _normalize(row.canonical_model)
                and _normalize(row.canonical_model) in normalized]
            existing=exact[0] if len(exact)==1 else None
        if existing and existing.source not in {'ai_generated','manufacturer_capture','listing_title'}:
            skipped+=1;continue
        existing_evidence=(existing.raw_ai_response if existing and isinstance(existing.raw_ai_response,dict) else {})
        prior_capture=existing_evidence.get('manufacturer_source_capture')
        title_retry=existing_evidence.get('manufacturer_source_attempted_at')
        retry_recent=False
        if title_retry:
            try:
                retry_time=datetime.fromisoformat(title_retry)
                if retry_time.tzinfo is None: retry_time=retry_time.replace(tzinfo=timezone.utc)
                retry_recent=datetime.now(timezone.utc)-retry_time<timedelta(hours=24)
            except (TypeError,ValueError):
                retry_recent=False
        if existing and existing.source=='listing_title' and retry_recent:
            skipped+=1;continue
        enrich_approved_title=bool(existing and existing.reviewed
            and existing.source=='listing_title' and not isinstance(prior_capture,dict))
        if existing and ((existing.reviewed and not enrich_approved_title) or
                (isinstance(prior_capture,dict) and prior_capture.get('facts') and prior_capture.get('source_url'))):
            skipped+=1;continue
        manufacturer=None
        attempted_manufacturer=False
        if manufacturer_attempted<manufacturer_limit:
            manufacturer_attempted+=1
            attempted_manufacturer=True
            try:
                manufacturer=await capture_official_motherboard_facts(title)
            except Exception:
                manufacturer=None
        if manufacturer:
            facts=manufacturer['facts']
            evidence={**(existing.raw_ai_response or {} if existing and isinstance(existing.raw_ai_response,dict) else {}),
                'playbook_source_title':title,'playbook_source_url':part.get('source_url'),
                'research_basis':'official_manufacturer_product_spec_page',
                'manufacturer_source_capture':manufacturer,'review_required':True}
            if attempted_manufacturer:
                evidence['manufacturer_source_attempted_at']=datetime.now(timezone.utc).isoformat()
            if enrich_approved_title:
                evidence['previous_approved_facts']={field:getattr(existing,field) for field in
                    ('socket','chipset','ram_type','ram_slots','max_ram_gb','pcie_x16_slots',
                     'm2_slots','sata_ports','form_factor','wifi')}
            if existing:
                row=existing;updated.append({'canonical_model':row.canonical_model,'source_title':title})
            else:
                prefix=re.split(r'\b(?:motherboard|mother\s+board|mainboard|socket|supports|supporting)\b',
                    title,maxsplit=1,flags=re.I)[0].strip(' ,:-')
                brand=next((value for value in ('MSI','ASUS','GIGABYTE','ASRock','BIOSTAR')
                    if value.casefold() in title.casefold()),None)
                canonical=prefix[:200] or manufacturer.get('source_title') or title[:200]
                canonical_key=_normalize(canonical)
                collision=next((row for row in known if _normalize(row.canonical_model)==canonical_key),None)
                if collision:
                    if collision.reviewed or collision.source not in {'ai_generated','manufacturer_capture','listing_title'}:
                        skipped+=1;continue
                    row=collision;updated.append({'canonical_model':row.canonical_model,'source_title':title})
                else:
                    row=MotherboardSpec(canonical_model=canonical,brand=brand,source='manufacturer_capture',
                        reviewed=False,raw_ai_response=evidence)
                    db.add(row);created.append({'canonical_model':canonical,'source_title':title})
                    known.append(row);known_keys.add(canonical_key);pending_titles.add(normalized)
            row.source='manufacturer_capture';row.ai_confidence=None
            if enrich_approved_title:
                row.reviewed=False;row.reviewed_by=None
            row.ai_reasoning='Captured from the linked official manufacturer specification page; pending operator review.'
            row.raw_ai_response=evidence
            for field in ('socket','chipset','ram_type','ram_slots','max_ram_gb','pcie_x16_slots',
                    'm2_slots','sata_ports','form_factor','wifi'):
                setattr(row,field,facts.get(field))
            if existing and not any(item.get('canonical_model')==row.canonical_model for item in updated):
                updated.append({'canonical_model':row.canonical_model,'source_title':title})
            known_keys.add(_normalize(row.canonical_model));pending_titles.add(normalized)
            known_by_title[normalized]=row;manufacturer_captured+=1
            continue
        if attempted_manufacturer:
            manufacturer_unresolved.append(title)
            if enrich_approved_title and existing:
                existing.raw_ai_response={**existing_evidence,
                    'manufacturer_source_attempted_at':datetime.now(timezone.utc).isoformat()}
                skipped+=1;continue
        elif enrich_approved_title:
            # Do not rewrite an approved title-based record when the bounded
            # manufacturer-capture budget is exhausted. Its evidence must be
            # explicitly re-reviewed if any captured fact changes.
            skipped+=1;continue
        title_facts=title_verified_motherboard_facts(title)
        canonical=_model_name_prefix(title)[:200]
        if (title_facts.get('socket') and title_facts.get('ram_type')
                and len(title_facts)>=3 and canonical
                and _normalize(canonical) in normalized):
            canonical_key=_normalize(canonical)
            collision=next((row for row in known if _normalize(row.canonical_model)==canonical_key),None)
            if collision and (collision.reviewed or collision.source not in
                    {'ai_generated','manufacturer_capture','listing_title'}):
                skipped+=1;continue
            row=collision or existing
            is_new=row is None
            if is_new:
                brand=next((value for value in ('MSI','ASUS','GIGABYTE','ASRock','BIOSTAR')
                    if value.casefold() in title.casefold()),None)
                row=MotherboardSpec(canonical_model=canonical,brand=brand,source='listing_title',
                    reviewed=False,raw_ai_response={})
                db.add(row);known.append(row)
                created.append({'canonical_model':canonical,'source_title':title})
            else:
                row.canonical_model=canonical
                row.source='listing_title'
                updated.append({'canonical_model':canonical,'source_title':title})
            field_evidence={field:f'Literal in exact linked catalogue title: {title}'
                for field in title_facts}
            title_capture={'facts':title_facts,'field_evidence':field_evidence,
                'source_title':title,'source_url':part.get('source_url'),'review_required':True}
            row.ai_confidence=None
            row.ai_reasoning='Literal compatibility facts captured from the exact linked catalogue title; pending operator review.'
            row.raw_ai_response={'playbook_source_title':title,'playbook_source_url':part.get('source_url'),
                'research_basis':'exact_catalogue_listing_title',
                'listing_title_fact_capture':title_capture,'review_required':True}
            if attempted_manufacturer:
                row.raw_ai_response['manufacturer_source_attempted_at']=datetime.now(timezone.utc).isoformat()
            for field in ('socket','chipset','ram_type','ram_slots','max_ram_gb','pcie_x16_slots',
                    'm2_slots','sata_ports','form_factor','wifi'):
                setattr(row,field,title_facts.get(field))
            known_keys.add(canonical_key);pending_titles.add(normalized);known_by_title[normalized]=row
            listing_titled.append(title)
            continue
        if existing or any(key and key in normalized for key in known_keys) or normalized in pending_titles:
            skipped+=1;continue
        try:
            result=await extract_motherboard_spec(title,free_only=True)
        except Exception:
            result=None
        if not result or not result.recognised or not result.canonical_model:
            unresolved.append(title);continue
        if _normalize(result.canonical_model) not in normalized:
            unresolved.append(title);continue
        verified=title_verified_motherboard_facts(title)
        if not verified:
            unresolved.append(title);continue
        canonical_key=_normalize(result.canonical_model)
        if canonical_key in known_keys or canonical_key in pending_titles:
            skipped+=1;continue
        evidence={**result.raw,'playbook_source_title':title,
            'playbook_source_url':part.get('source_url'),'research_basis':'exact_catalogue_listing_title',
            'review_required':True}
        row=MotherboardSpec(canonical_model=result.canonical_model,brand=result.brand,
            socket=verified.get('socket'),chipset=verified.get('chipset'),ram_type=verified.get('ram_type'),
            ram_slots=verified.get('ram_slots'),max_ram_gb=verified.get('max_ram_gb'),
            pcie_x16_slots=verified.get('pcie_x16_slots'),m2_slots=verified.get('m2_slots'),
            sata_ports=verified.get('sata_ports'),form_factor=verified.get('form_factor'),wifi=verified.get('wifi'),
            source='ai_generated',ai_confidence=result.confidence,ai_reasoning=str(result.reasoning or '')[:500],
            reviewed=False,raw_ai_response=evidence)
        db.add(row);created.append({'canonical_model':row.canonical_model,'source_title':title})
        known_keys.add(canonical_key);pending_titles.add(normalized)
    await db.flush()
    return {'created':created,'created_count':len(created),'updated':updated,
        'manufacturer_capture':{'attempted':manufacturer_attempted,'captured':manufacturer_captured,
            'unresolved':max(0,manufacturer_attempted-manufacturer_captured),
            'unresolved_titles':manufacturer_unresolved},
        'listing_title':{'captured':len(listing_titled),
            'titles':listing_titled,'reviewed':False},
        'skipped':skipped,'unresolved':unresolved,'reviewed':False,'published':False}


async def approve_playbook_motherboard_spec(db,spec_id,actor):
    from app.models.motherboard_spec import MotherboardSpec
    row=await db.get(MotherboardSpec,spec_id)
    evidence=row.raw_ai_response if row and isinstance(row.raw_ai_response,dict) else {}
    if row is None or row.source not in {'ai_generated','manufacturer_capture','listing_title'} or row.reviewed or not evidence.get('playbook_source_url'):
        raise HTTPException(404,'Unreviewed Playbook motherboard research not found')
    captured=evidence.get('manufacturer_source_capture')
    if row.source=='manufacturer_capture' and (not isinstance(captured,dict)
            or captured.get('review_required') is not True or not captured.get('source_url')
            or not captured.get('field_evidence')):
        raise HTTPException(409,'Official manufacturer evidence is incomplete; refresh the source before reviewing')
    if row.source=='manufacturer_capture':
        from app.services.playbook_motherboard_sources import _allowed_official_url,_manufacturer_domains
        source_title=evidence.get('playbook_source_title','')
        facts=captured.get('facts') or {}
        expected_fields=('socket','chipset','ram_type','ram_slots','max_ram_gb','pcie_x16_slots',
            'm2_slots','sata_ports','form_factor','wifi')
        if (not _allowed_official_url(captured['source_url'],_manufacturer_domains(source_title))
                or len(facts)<3 or facts.get('socket') is None or facts.get('ram_type') is None
                or any(getattr(row,field)!=facts.get(field) for field in expected_fields)):
            raise HTTPException(409,'Manufacturer facts no longer match the exact captured source; refresh before reviewing')
    if row.source=='listing_title':
        from app.services.motherboard_spec_ai import title_verified_motherboard_facts
        captured=evidence.get('listing_title_fact_capture')
        source_title=evidence.get('playbook_source_title','')
        facts=title_verified_motherboard_facts(source_title)
        expected_fields=('socket','chipset','ram_type','ram_slots','max_ram_gb','pcie_x16_slots',
            'm2_slots','sata_ports','form_factor','wifi')
        if (not isinstance(captured,dict) or captured.get('review_required') is not True
                or captured.get('source_title')!=source_title
                or captured.get('source_url')!=evidence.get('playbook_source_url')
                or captured.get('facts')!=facts or len(facts)<3
                or not facts.get('socket') or not facts.get('ram_type')
                or any(getattr(row,field)!=facts.get(field) for field in expected_fields)):
            raise HTTPException(409,'Exact listing-title facts changed or are incomplete; refresh before reviewing')
    from app.services.motherboard_matching import _normalize
    source_title=evidence.get('playbook_source_title','')
    if not source_title or _normalize(row.canonical_model) not in _normalize(source_title):
        raise HTTPException(409,'The research model does not exactly match its catalogue source title')
    row.reviewed=True;row.reviewed_by=getattr(actor,'email',str(actor))
    await db.flush()
    return {'id':row.id,'canonical_model':row.canonical_model,'reviewed':True,'published':False}


async def reject_proposal(db, proposal_id, revision, actor_id):
    await _lock_playbook_mutations(db)
    proposal=(await db.execute(select(PlaybookProposal).where(PlaybookProposal.id==proposal_id)
        .with_for_update())).scalar_one_or_none()
    if proposal is None or (proposal.demand_signals or {}).get('source')!=SOURCE:
        raise HTTPException(404,'Generated Playbook proposal not found')
    if proposal.status!='pending' or (proposal.proposed_data or {}).get('revision_sha256')!=revision:
        raise HTTPException(409,'The proposal changed; reload before reviewing')
    proposal.status='rejected'
    proposal.resolved_at=datetime.utcnow()
    proposal.resolved_by=str(actor_id)
    proposal.rejection_reason='Operator rejected the generated build proposal'
    await db.flush()
    return {'proposal_id':proposal.id,'status':proposal.status,'published':False}


async def run_playbook_refresh(actor_id=0,progress=None):
    import asyncio
    from time import perf_counter
    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        from app.services.amazon_bestsellers import scrape_amazon_component_bestsellers
        from app.services.bestseller_catalogue_sync import sync_bestseller_catalogues
        from app.services.playbook_product_capture import (
            refresh_bestseller_identity_details, refresh_selected_product_facts,
        )
        stage_seconds={}
        async def timed_stage(name,operation):
            started=perf_counter()
            try:
                return await operation()
            finally:
                stage_seconds[name]=round(perf_counter()-started,3)

        try:
            # Amazon remains the hardware demand/catalogue source. Software
            # prices and evidence come from the selected Gamers Outlet capture.
            bestseller_refresh=await timed_stage('amazon_bestsellers_seconds',lambda:
                scrape_amazon_component_bestsellers(
                    categories=['cpu','gpu','ram','storage','motherboard','psu','cooler','case'], reconcile_catalogue=False))
        except Exception as error:
            # Keep the existing catalogue usable when Amazon blocks a refresh;
            # no approval or publication is implied by source collection.
            bestseller_refresh={'errors':1,'categories':0,'error':type(error).__name__}
        if progress: progress('Refreshing selected Gamers Outlet software offers')
        from app.models.listing import Listing
        software_listings=(await db.execute(select(Listing).where(
            Listing.status=='active',Listing.source_name=='Gamers Outlet'))).scalars().all()
        software_ids=[row.id for row in software_listings
            if ((row.raw_specs or {}).get('gamers_outlet') or {}).get('category') in {'os','office'}]
        gamers_outlet_refresh=await timed_stage('gamers_outlet_seconds',lambda:
            refresh_selected_product_facts(db,limit=max(8,len(software_ids)),listing_ids=software_ids,force=True)
            if software_ids else asyncio.sleep(0,result={'attempted':0,'captured':0,'retained':0,
                'unresolved':0,'published':False,'reason':'No selected Gamers Outlet software listings'}))
        await db.commit()
        if progress: progress('Linking captured source products into Playbook catalogues')
        catalogue_sync=await timed_stage('catalogue_sync_seconds',lambda:sync_bestseller_catalogues(db))
        await db.commit()
        if progress: progress('Finding exact Amazon identities for missing authored requirements')
        from app.services.playbook_requirement_sources import discover_missing_requirement_sources
        requirement_discovery = await timed_stage('requirement_discovery_seconds',lambda:discover_missing_requirement_sources(db))
        await db.commit()
        if progress: progress('Refreshing exact supplier prices, stock and delivery facts')
        capture=await timed_stage('exact_product_capture_seconds',lambda:refresh_selected_product_facts(db))
        await db.commit()
        if progress: progress('Capturing exact identifiers from current Amazon bestseller product pages')
        bestseller_identity_capture=await timed_stage(
            'bestseller_identity_capture_seconds',
            lambda: refresh_bestseller_identity_details(db, limit=64))
        await db.commit()
        if progress: progress('Reconciling Amazon ASINs, global identifiers and manufacturer/model identities')
        from app.services.catalogue_cpk import reconcile_active_catalogue_cpks
        bestseller_cpk_reconciliation=await timed_stage(
            'bestseller_cpk_reconciliation_seconds',
            lambda: reconcile_active_catalogue_cpks(db))
        await db.commit()
        if progress: progress('Linking newly captured offers into Playbook catalogues')
        catalogue_sync_after_capture=await timed_stage('catalogue_sync_after_capture_seconds',
            lambda:sync_bestseller_catalogues(db,check_free_software=False))
        await db.commit()
        if progress: progress('Rebuilding all segment proposals and compatibility checks')
        result=await timed_stage('proposal_rebuild_seconds',lambda:
            asyncio.wait_for(refresh_playbooks(db,actor_id),timeout=PLAYBOOK_PROPOSAL_REBUILD_TIMEOUT_SECONDS))
        await db.commit()
        # Compatibility research is part of Playbook's refresh loop. Store
        # generated motherboard facts only as review-required suggestions; this
        # never marks them verified and cannot publish a build.
        try:
            if progress: progress('Researching missing motherboard compatibility references')
            engineering_research=await timed_stage('engineering_research_seconds',lambda:asyncio.wait_for(
                research_playbook_motherboard_specs(db,progress=progress),timeout=300))
            await db.commit()
        except asyncio.TimeoutError:
            await db.rollback()
            engineering_research={'created_count':0,'unresolved':[],
                'reviewed':False,'published':False,'status':'timed_out'}
        except Exception as error:
            await db.rollback()
            engineering_research={'created_count':0,'unresolved':[],
                'reviewed':False,'published':False,'status':type(error).__name__}
        return {**{key:value for key,value in result.items() if key not in {'offers','catalogue_sync'}},
            'catalogue_sync':catalogue_sync,'catalogue_sync_after_capture':catalogue_sync_after_capture,
            'bestseller_refresh':bestseller_refresh,
            'bestseller_identity_capture':bestseller_identity_capture,
            'bestseller_cpk_reconciliation':bestseller_cpk_reconciliation,
            'gamers_outlet_refresh':gamers_outlet_refresh,'product_capture':capture,'requirement_discovery':requirement_discovery,
            'engineering_research':engineering_research,'stage_seconds':stage_seconds}
