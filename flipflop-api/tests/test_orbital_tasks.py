from contextlib import asynccontextmanager
from datetime import datetime
import httpx

from app.models.orbital_task_outbox import OrbitalTaskOutbox
from app.services import orbital_tasks


async def test_outbox_is_idempotent_and_keeps_event_durable(db):
    event = {
        "event_id": "sale:ORDER-123",
        "event_type": "sale.completed",
        "order_id": "ORDER-123",
        "product_type": "prebuilt",
        "product_name": "Example PC",
    }
    first = await orbital_tasks.enqueue_orbital_task_event(db, event)
    duplicate = await orbital_tasks.enqueue_orbital_task_event(db, event)
    assert first.id == duplicate.id
    assert first.payload == event
    assert first.delivered_at is None


async def test_flip_sale_and_build_events_have_stable_prebuilt_identity(db):
    class Flip:
        id = 73

    class Listing:
        title = "RX build"

    sale = await orbital_tasks.enqueue_flip_sale(db, Flip(), Listing(), sale_platform="eBay")
    build = await orbital_tasks.enqueue_flip_build_phase(db, Flip(), Listing())
    assert sale.event_key == "sale:flip-73"
    assert sale.payload["product_type"] == "prebuilt"
    assert sale.payload["product_name"] == "RX build"
    assert build.event_key == "build-phase:flip-73"
    assert build.payload["event_type"] == "build.phase_started"


async def test_outbox_retries_failed_delivery_then_marks_success(db, monkeypatch):
    event = {"event_id": "build-phase:ORDER-456", "event_type": "build.phase_started", "order_id": "ORDER-456"}
    row = await orbital_tasks.enqueue_orbital_task_event(db, event)
    await db.commit()
    responses = [httpx.Response(503, request=httpx.Request("POST", "http://orbital.test")),
                 httpx.Response(200, json={"status": "accepted"}, request=httpx.Request("POST", "http://orbital.test"))]
    calls = []

    class MockClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url, json=None, headers=None):
            calls.append((url, json, headers))
            return responses.pop(0)

    monkeypatch.setattr(orbital_tasks.httpx, "AsyncClient", MockClient)
    monkeypatch.setenv("ORBITAL_TASKS_WEBHOOK_URL", "http://orbital.test/api/webhooks/flipflop")
    monkeypatch.setenv("FLIPFLOP_WEBHOOK_SECRET", "test-secret")
    @asynccontextmanager
    async def session_scope():
        yield db
    monkeypatch.setattr(orbital_tasks, "AsyncSessionLocal", session_scope)

    first = await orbital_tasks.deliver_pending_orbital_task_events()
    assert first == {"status": "complete", "delivered": 0, "pending": 1}
    await db.refresh(row)
    assert row.attempts == 1 and row.delivered_at is None and row.last_error
    row.next_attempt_at = datetime(2000, 1, 1)
    await db.commit()

    second = await orbital_tasks.deliver_pending_orbital_task_events()
    assert second == {"status": "complete", "delivered": 1, "pending": 0}
    await db.refresh(row)
    assert row.delivered_at is not None and row.last_error is None
    assert calls[0][1] == {"event": event}
    assert calls[0][2]["x-flipflop-webhook-secret"] == "test-secret"
