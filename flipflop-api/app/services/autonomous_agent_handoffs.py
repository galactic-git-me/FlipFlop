"""Persistence and dispatch for versioned agent handoff events."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.models.agent_handoff_event import AgentHandoffEvent
from app.schemas.autonomous_agents import AgentEvent


async def persist_agent_event(db: AsyncSession, event: AgentEvent | dict[str, Any]) -> bool:
    parsed = AgentEvent.model_validate(event)
    values = parsed.model_dump(mode="json")
    values["occurred_at"] = parsed.occurred_at.replace(tzinfo=None)
    statement = insert(AgentHandoffEvent).values(**values).on_conflict_do_nothing(
        index_elements=[AgentHandoffEvent.idempotency_key]
    )
    result = await db.execute(statement)
    return bool(result.rowcount)


async def pending_agent_events(
    db: AsyncSession, *, event_types: tuple[str, ...], limit: int = 100,
    statuses: tuple[str, ...] = ("pending", "failed"),
) -> list[AgentEvent]:
    rows = (await db.execute(select(AgentHandoffEvent).where(
        AgentHandoffEvent.processing_status.in_(statuses),
        AgentHandoffEvent.event_type.in_(event_types),
    ).order_by(AgentHandoffEvent.occurred_at).limit(limit))).scalars().all()
    return [AgentEvent(
        event_id=row.event_id, event_type=row.event_type, producer=row.producer,
        occurred_at=row.occurred_at.replace(tzinfo=timezone.utc),
        idempotency_key=row.idempotency_key, correlation_id=row.correlation_id,
        evidence_refs=row.evidence_refs or [], payload=row.payload or {},
    ) for row in rows]


async def run_pending_agent_handoffs() -> dict:
    """Retry durable Playbook handoffs after backend or provider interruptions."""
    from app.services.playbook_management_agent import PlaybookRefreshInProgress
    handled = 0
    failures = 0
    async with AsyncSessionLocal() as db:
        source_events = await pending_agent_events(db, event_types=(
            "demand_signal_batch_ready", "component_market_price_changed",
        ), statuses=("pending",), limit=100)
        requested_events = await pending_agent_events(db, event_types=(
            "playbook_refresh_requested",
        ), limit=1000)
    # Market and demand events point at facts already committed to their source
    # ledgers. The Playbook manager always recalculates the whole current matrix,
    # so refreshing once per observation needlessly repeats the same 24-cell
    # work. Keep every source event ID on one deterministic batch and settle
    # them only after that full refresh succeeds.
    if source_events:
        try:
            await process_playbook_event_batch(source_events)
            handled += 1
        except PlaybookRefreshInProgress:
            # A concurrent worker owns this batch's active refresh. Leave all
            # source events pending/failed for a later idempotent retry.
            pass
        except Exception as exc:
            async with AsyncSessionLocal() as db:
                error = f"{type(exc).__name__}: {exc}"
                for event in source_events:
                    await mark_agent_event(db, event.event_id, status="failed", error=error)
                await db.commit()
            failures += 1
    for event in requested_events:
        try:
            await process_playbook_event(event)
            handled += 1
        except PlaybookRefreshInProgress:
            # Preserve explicit extension/request events for a later retry.
            continue
        except Exception as exc:
            async with AsyncSessionLocal() as db:
                await mark_agent_event(db, event.event_id, status="failed", error=f"{type(exc).__name__}: {exc}")
                await db.commit()
            failures += 1
    return {"ok": failures == 0, "handled": handled, "failed": failures}


async def process_playbook_event(event: AgentEvent) -> AgentEvent:
    """Run Playbook, durably record its completion event, and settle the trigger."""
    from app.services.playbook_management_agent import run_playbook_manager_cycle

    completion = await run_playbook_manager_cycle(event)
    async with AsyncSessionLocal() as db:
        await persist_agent_event(db, completion)
        # Completion events are durable audit records, not dispatcher inputs.
        # They share the same ledger, whose default is pending for trigger events.
        completion_row = await db.get(AgentHandoffEvent, completion.event_id)
        if completion_row is not None:
            await mark_agent_event(db, completion.event_id, status="completed")
        await mark_agent_event(db, event.event_id, status="completed")
        await db.commit()
    return completion


async def process_playbook_event_batch(events: list[AgentEvent]) -> AgentEvent:
    """Refresh once for committed demand/price facts and settle every trigger."""
    if not events:
        raise ValueError("At least one Playbook source event is required")
    if any(event.event_type not in {"demand_signal_batch_ready", "component_market_price_changed"}
           for event in events):
        raise ValueError("Only demand and component price events can be coalesced")

    ordered = sorted({event.event_id: event for event in events}.values(), key=lambda event: event.event_id)
    demand_ids = sorted(event.event_id for event in ordered if event.event_type == "demand_signal_batch_ready")
    price_ids = sorted(event.event_id for event in ordered if event.event_type == "component_market_price_changed")
    identity = "\n".join(f"{event.event_type}:{event.event_id}" for event in ordered)
    digest = sha256(identity.encode("utf-8")).hexdigest()
    batch_key = f"playbook-source-batch:{digest}"
    batch_event = AgentEvent(
        event_id=str(uuid5(NAMESPACE_URL, batch_key)),
        event_type="playbook_refresh_requested",
        producer="system",
        occurred_at=max(event.occurred_at for event in ordered),
        idempotency_key=batch_key,
        correlation_id=digest[:64],
        evidence_refs=[event.event_id for event in ordered],
        payload={
            "trigger": "coalesced_committed_source_events",
            "scope": "all_segments",
            "demand_event_ids": demand_ids,
            "price_event_ids": price_ids,
        },
    )

    from app.services.playbook_management_agent import run_playbook_manager_cycle
    completion = await run_playbook_manager_cycle(batch_event)
    async with AsyncSessionLocal() as db:
        await persist_agent_event(db, completion)
        completion_row = await db.get(AgentHandoffEvent, completion.event_id)
        if completion_row is not None:
            await mark_agent_event(db, completion.event_id, status="completed")
        for event in ordered:
            await mark_agent_event(db, event.event_id, status="completed")
        await db.commit()
    return completion


async def mark_agent_event(db: AsyncSession, event_id: str, *, status: str, error: str | None = None) -> None:
    row = await db.get(AgentHandoffEvent, event_id)
    if row is None:
        return
    row.processing_status = status
    row.processed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    row.error = error
