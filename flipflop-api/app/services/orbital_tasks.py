"""Durably publish FlipFlop sale/build lifecycle events to Orbital Tasks."""

from datetime import datetime, timedelta
import os

import httpx
from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models.orbital_task_outbox import OrbitalTaskOutbox


async def enqueue_orbital_task_event(db, payload: dict) -> OrbitalTaskOutbox:
    event_id = str(payload.get("event_id") or "").strip()
    if not event_id:
        raise ValueError("Orbital task event requires a stable event_id")
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        insert = None
    if insert is not None:
        statement = insert(OrbitalTaskOutbox).values(event_key=event_id, payload=payload)
        result = await db.execute(statement.on_conflict_do_nothing(index_elements=[OrbitalTaskOutbox.event_key]).returning(OrbitalTaskOutbox.id))
        inserted_id = result.scalar_one_or_none()
        if inserted_id is not None:
            return await db.get(OrbitalTaskOutbox, inserted_id)
        return (await db.execute(select(OrbitalTaskOutbox).where(OrbitalTaskOutbox.event_key == event_id))).scalar_one()
    row = (await db.execute(select(OrbitalTaskOutbox).where(OrbitalTaskOutbox.event_key == event_id))).scalar_one_or_none()
    if row:
        return row
    row = OrbitalTaskOutbox(event_key=event_id, payload=payload)
    db.add(row)
    await db.flush()
    return row


async def enqueue_flip_sale(db, flip, listing, *, sale_platform: str, sold_at: datetime | None = None) -> OrbitalTaskOutbox:
    return await enqueue_orbital_task_event(db, {
        "event_id": f"sale:flip-{flip.id}",
        "event_type": "sale.completed",
        "order_id": f"flip-{flip.id}",
        "product_type": "prebuilt",
        "product_name": (listing.title if listing else None) or f"FlipFlop PC {flip.id}",
        "channel": sale_platform,
        "occurred_at": (sold_at or datetime.utcnow()).isoformat(),
    })


async def enqueue_flip_build_phase(db, flip, listing, *, started_at: datetime | None = None) -> OrbitalTaskOutbox:
    return await enqueue_orbital_task_event(db, {
        "event_id": f"build-phase:flip-{flip.id}",
        "event_type": "build.phase_started",
        "order_id": f"flip-{flip.id}",
        "product_type": "prebuilt",
        "product_name": (listing.title if listing else None) or f"FlipFlop PC {flip.id}",
        "occurred_at": (started_at or datetime.utcnow()).isoformat(),
    })


async def deliver_pending_orbital_task_events() -> dict:
    url = os.getenv("ORBITAL_TASKS_WEBHOOK_URL", "").strip()
    secret = os.getenv("FLIPFLOP_WEBHOOK_SECRET", "").strip()
    if not url or not secret:
        return {"status": "not_configured", "delivered": 0, "pending": 0}
    delivered = 0
    pending = 0
    now = datetime.utcnow()
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(OrbitalTaskOutbox)
            .where(OrbitalTaskOutbox.delivered_at.is_(None), OrbitalTaskOutbox.attempts < 12,
                   OrbitalTaskOutbox.next_attempt_at <= now)
            .order_by(OrbitalTaskOutbox.id)
            .limit(20)
            .with_for_update(skip_locked=True)
        )).scalars().all()
        for row in rows:
            try:
                async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
                    response = await client.post(url, json={"event": row.payload}, headers={"x-flipflop-webhook-secret": secret})
                    response.raise_for_status()
                row.delivered_at = datetime.utcnow()
                row.last_error = None
                delivered += 1
            except Exception as exc:
                row.attempts += 1
                row.last_error = str(exc)[:1000]
                row.next_attempt_at = datetime.utcnow() + timedelta(seconds=min(3600, 30 * (2 ** min(row.attempts - 1, 7))))
                pending += 1
        await db.commit()
    return {"status": "complete", "delivered": delivered, "pending": pending}
