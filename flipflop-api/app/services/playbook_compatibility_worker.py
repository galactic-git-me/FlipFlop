"""Durable compatibility reviews without holding a database transaction for Qwen."""
import asyncio
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models.playbook import PlaybookProposal
from app.services.compatibility_llm_review import (
    compatibility_evidence_fingerprint, review_compatibility_evidence,
)


def _timestamp(value):
    try:
        parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except (TypeError,ValueError):
        return None


async def run_pending_workshop_reviews(limit=1):
    from app.services.workshop_compatibility import (
        review_workshop_build, workshop_fingerprint, workshop_ready,
    )

    return await _run_reviews(
        limit, "workshop_compatibility_review", workshop_fingerprint,
        review_workshop_build, workshop_ready,
    )


async def run_pending_playbook_compatibility_reviews(limit=3):
    return await _run_reviews(
        limit, "compatibility_review", compatibility_evidence_fingerprint,
        review_compatibility_evidence,
    )


async def _run_reviews(limit, field, fingerprint, review_build, eligible=None):
    """Claim a bounded batch, release DB connections, then save each exact result.

    Pending claims recover after a worker restart. Unavailable models back off
    for fifteen minutes. A changed physical BOM discards the obsolete result.
    """
    now=datetime.now(timezone.utc)
    claimed=[]
    async with AsyncSessionLocal() as db:
        rows=(await db.execute(select(PlaybookProposal).where(
            PlaybookProposal.status=='pending', PlaybookProposal.action=='UPDATE',
        ).order_by(PlaybookProposal.updated_at,PlaybookProposal.id)
            .with_for_update(skip_locked=True))).scalars().all()
        completed={
            result['input_sha256']:result
            for row in rows
            if (result := (row.proposed_data or {}).get(field) or {}).get('status') == 'completed'
            and result.get('input_sha256')
        } if eligible is not None else {}
        for proposal in rows:
            if len(claimed)>=limit:
                break
            if (proposal.demand_signals or {}).get('source')!='catalogue_playbook_service_v1':
                continue
            snapshot=deepcopy(proposal.proposed_data or {})
            review=snapshot.get(field) or {}
            evidence_hash=fingerprint(snapshot)
            if eligible is not None:
                if not eligible(snapshot):
                    continue
                if review.get('input_sha256') != evidence_hash:
                    review={}
                if review.get('status') == 'completed':
                    continue
                cached=completed.get(evidence_hash)
                if cached:
                    snapshot[field]=deepcopy(cached)
                    proposal.proposed_data=snapshot
                    continue
            elif review.get('status') not in {'review_pending','review_unavailable'}:
                continue
            started=_timestamp(review.get('started_at'))
            retry=_timestamp(review.get('next_retry_at'))
            if retry and retry>now or started and now-started<timedelta(minutes=6):
                continue
            claim_id=str(uuid4())
            snapshot[field]={
                'status':'review_pending','summary':'Local compatibility assessment is queued or running.',
                'checks':[],'authority':'advisory_only','started_at':now.isoformat(),
                'claim_id':claim_id,'input_sha256':evidence_hash,
                'attempts':int(review.get('attempts') or 0)+1,
            }
            proposal.proposed_data=deepcopy(snapshot)
            claimed.append((proposal.id,snapshot,claim_id,evidence_hash))
        await db.commit()

    async def assess(item):
        proposal_id,snapshot,claim_id,evidence_hash=item
        try:
            result=await review_build(snapshot)
        except Exception as error:
            result={'status':'review_unavailable',
                'summary':f'Local compatibility review unavailable ({type(error).__name__}); automatic retry is scheduled.',
                'checks':[],'authority':'advisory_only',
                'next_retry_at':(datetime.now(timezone.utc)+timedelta(minutes=15)).isoformat()}
        result.update(input_sha256=evidence_hash,
            attempts=snapshot[field]['attempts'],
            completed_at=datetime.now(timezone.utc).isoformat())
        async with AsyncSessionLocal() as db:
            proposal=await db.get(PlaybookProposal,proposal_id,with_for_update=True)
            current=deepcopy(proposal.proposed_data or {}) if proposal else {}
            if (proposal is None or proposal.status!='pending'
                    or fingerprint(current)!=evidence_hash):
                return 'superseded'
            current_review=current.get(field) or {}
            if current_review.get('claim_id') not in ({claim_id} if eligible is not None else {None,claim_id}):
                return 'superseded'
            current[field]=result
            proposal.proposed_data=current
            await db.commit()
        return result['status']

    statuses=await asyncio.gather(*(assess(item) for item in claimed))
    return {'claimed':len(claimed),'results':dict(Counter(statuses)),
        'published':False}
