from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.schemas.autonomous_agents import AgentEvent
from app.services import autonomous_agent_handoffs
from app.services.playbook_management_agent import (
    PLAYBOOK_MANAGER_STALE_AFTER,
    PlaybookRefreshInProgress,
    _manager_run_is_fresh,
)


def test_manager_run_freshness_uses_heartbeat_and_recovers_stale_runs():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert _manager_run_is_fresh(SimpleNamespace(
        status="running", heartbeat_at=now - timedelta(seconds=30), started_at=now,
    ), now)
    assert not _manager_run_is_fresh(SimpleNamespace(
        status="running", heartbeat_at=now - PLAYBOOK_MANAGER_STALE_AFTER - timedelta(seconds=1),
        started_at=now - timedelta(hours=1),
    ), now)
    assert not _manager_run_is_fresh(SimpleNamespace(
        status="succeeded", heartbeat_at=now, started_at=now,
    ), now)


class _Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def commit(self):
        return None


@pytest.mark.asyncio
async def test_fresh_duplicate_refresh_does_not_settle_the_triggering_event(monkeypatch):
    event = AgentEvent(
        event_id="source-event-1",
        event_type="playbook_refresh_requested",
        producer="system",
        occurred_at=datetime.now(timezone.utc),
        idempotency_key="source-key-1",
    )
    monkeypatch.setattr(autonomous_agent_handoffs, "AsyncSessionLocal", _Session)
    async def pending(_db, *, event_types, **_kwargs):
        return [event] if "playbook_refresh_requested" in event_types else []

    monkeypatch.setattr(autonomous_agent_handoffs, "pending_agent_events", pending)
    process = AsyncMock(side_effect=PlaybookRefreshInProgress("active"))
    monkeypatch.setattr(autonomous_agent_handoffs, "process_playbook_event", process)
    settle = AsyncMock()
    monkeypatch.setattr(autonomous_agent_handoffs, "mark_agent_event", settle)

    result = await autonomous_agent_handoffs.run_pending_agent_handoffs()

    assert result == {"ok": True, "handled": 0, "failed": 0}
    process.assert_awaited_once_with(event)
    settle.assert_not_awaited()


@pytest.mark.asyncio
async def test_interrupted_duplicate_does_not_emit_completion_or_mark_source_complete(monkeypatch):
    event = AgentEvent(
        event_id="source-event-2",
        event_type="playbook_refresh_requested",
        producer="system",
        occurred_at=datetime.now(timezone.utc),
        idempotency_key="source-key-2",
    )
    from app.services import playbook_management_agent

    monkeypatch.setattr(
        playbook_management_agent, "run_playbook_manager_cycle",
        AsyncMock(side_effect=PlaybookRefreshInProgress("active")), raising=False,
    )
    monkeypatch.setattr(autonomous_agent_handoffs, "mark_agent_event", AsyncMock())
    monkeypatch.setattr(autonomous_agent_handoffs, "persist_agent_event", AsyncMock())

    with pytest.raises(PlaybookRefreshInProgress):
        await autonomous_agent_handoffs.process_playbook_event(event)

    autonomous_agent_handoffs.mark_agent_event.assert_not_awaited()
    autonomous_agent_handoffs.persist_agent_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_completed_handoff_is_marked_complete_and_not_redispatched(monkeypatch):
    event = AgentEvent(
        event_id="source-event-3",
        event_type="playbook_refresh_requested",
        producer="system",
        occurred_at=datetime.now(timezone.utc),
        idempotency_key="source-key-3",
    )
    completion = AgentEvent(
        event_id="completion-event-3",
        event_type="playbook_refresh_completed",
        producer="playbook",
        occurred_at=datetime.now(timezone.utc),
        idempotency_key="completion-key-3",
    )
    from app.services import playbook_management_agent

    monkeypatch.setattr(
        playbook_management_agent, "run_playbook_manager_cycle", AsyncMock(return_value=completion),
    )
    monkeypatch.setattr(autonomous_agent_handoffs, "persist_agent_event", AsyncMock())
    monkeypatch.setattr(autonomous_agent_handoffs, "mark_agent_event", AsyncMock())
    completion_row = SimpleNamespace(event_id=completion.event_id)

    class _LedgerSession(_Session):
        async def get(self, model, event_id):
            assert event_id == completion.event_id
            return completion_row

    monkeypatch.setattr(autonomous_agent_handoffs, "AsyncSessionLocal", _LedgerSession)

    await autonomous_agent_handoffs.process_playbook_event(event)

    assert [(call.args[1:], call.kwargs) for call in autonomous_agent_handoffs.mark_agent_event.await_args_list] == [
        ((completion.event_id,), {"status": "completed"}),
        ((event.event_id,), {"status": "completed"}),
    ]


@pytest.mark.asyncio
async def test_demand_and_price_triggers_share_one_auditable_refresh(monkeypatch):
    from app.services import playbook_management_agent

    events = [
        AgentEvent(
            event_id="price-event-1", event_type="component_market_price_changed",
            producer="pricing", occurred_at=datetime.now(timezone.utc),
            idempotency_key="price-key-1",
        ),
        AgentEvent(
            event_id="demand-event-1", event_type="demand_signal_batch_ready",
            producer="demand", occurred_at=datetime.now(timezone.utc),
            idempotency_key="demand-key-1",
        ),
    ]
    completion = AgentEvent(
        event_id="completion-batch-1", event_type="playbook_refresh_completed",
        producer="playbook", occurred_at=datetime.now(timezone.utc),
        idempotency_key="completion-batch-key-1",
    )
    manager = AsyncMock(return_value=completion)
    monkeypatch.setattr(playbook_management_agent, "run_playbook_manager_cycle", manager)
    monkeypatch.setattr(autonomous_agent_handoffs, "persist_agent_event", AsyncMock())
    settle = AsyncMock()
    monkeypatch.setattr(autonomous_agent_handoffs, "mark_agent_event", settle)

    class _LedgerSession(_Session):
        async def get(self, _model, event_id):
            assert event_id == completion.event_id
            return SimpleNamespace(event_id=completion.event_id)

    monkeypatch.setattr(autonomous_agent_handoffs, "AsyncSessionLocal", _LedgerSession)

    result = await autonomous_agent_handoffs.process_playbook_event_batch(events)

    assert result is completion
    manager.assert_awaited_once()
    batch_event = manager.await_args.args[0]
    assert batch_event.event_type == "playbook_refresh_requested"
    assert batch_event.payload["demand_event_ids"] == ["demand-event-1"]
    assert batch_event.payload["price_event_ids"] == ["price-event-1"]
    assert set(batch_event.evidence_refs) == {event.event_id for event in events}
    assert [(call.args[1:], call.kwargs) for call in settle.await_args_list] == [
        ((completion.event_id,), {"status": "completed"}),
        (("demand-event-1",), {"status": "completed"}),
        (("price-event-1",), {"status": "completed"}),
    ]


@pytest.mark.asyncio
async def test_dispatcher_coalesces_only_fresh_source_events(monkeypatch):
    session = _Session()
    monkeypatch.setattr(autonomous_agent_handoffs, "AsyncSessionLocal", lambda: session)
    pending = AsyncMock(return_value=[])
    monkeypatch.setattr(autonomous_agent_handoffs, "pending_agent_events", pending)

    await autonomous_agent_handoffs.run_pending_agent_handoffs()

    # Failed source batches stay retryable: no statuses override, so the
    # default (pending + failed) applies.
    assert "statuses" not in pending.await_args_list[0].kwargs
    assert pending.await_args_list[1].kwargs["event_types"] == ("playbook_refresh_requested",)


@pytest.mark.asyncio
@pytest.mark.parametrize("rebuild_queued", [False, True])
async def test_manager_respects_rebuild_priority_and_recovers_from_heartbeat_failure(monkeypatch, rebuild_queued):
    import asyncio
    from app import database
    from app.models.playbook_refresh_run import PlaybookRefreshRun
    from app.services import agent_skill_loader, playbook_management_agent
    from app.services import playbook_service

    monkeypatch.setattr(playbook_management_agent, "PLAYBOOK_MANAGER_STALE_AFTER", timedelta(milliseconds=20))
    monkeypatch.setattr(playbook_management_agent, "PLAYBOOK_MANAGER_HEARTBEAT_SECONDS", 0.001)
    monkeypatch.setattr(agent_skill_loader, "load_agent_skill", lambda _name: "skill")

    run = None
    heartbeat_attempts = 0

    class _ManagerSession(_Session):
        async def execute(self, _statement):
            class Result:
                def scalar_one(self):
                    return rebuild_queued

            return Result()

        async def get(self, model, _job_id):
            nonlocal heartbeat_attempts
            if model is PlaybookRefreshRun:
                heartbeat_attempts += 1
                if heartbeat_attempts == 1:
                    return run
                raise RuntimeError("temporary database outage")
            return None

        def add(self, value):
            nonlocal run
            run = value

        async def commit(self):
            return None

    monkeypatch.setattr(database, "AsyncSessionLocal", _ManagerSession)
    refresh_started = asyncio.Event()
    refresh_cancelled = asyncio.Event()

    async def blocked_refresh(*_args, **_kwargs):
        refresh_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            refresh_cancelled.set()
            raise

    monkeypatch.setattr(playbook_service, "refresh_playbooks", blocked_refresh)
    event = AgentEvent(
        event_id="source-event-heartbeat",
        event_type="playbook_refresh_requested",
        producer="system",
        occurred_at=datetime.now(timezone.utc),
        idempotency_key="source-key-heartbeat",
    )

    if rebuild_queued:
        with pytest.raises(PlaybookRefreshInProgress, match="rebuild has priority"):
            await playbook_management_agent.run_playbook_manager_cycle(event)
        assert not refresh_started.is_set()
        assert run is None
        return

    with pytest.raises(asyncio.CancelledError):
        await playbook_management_agent.run_playbook_manager_cycle(event)

    assert refresh_started.is_set()
    assert refresh_cancelled.is_set()
    assert heartbeat_attempts > 1
