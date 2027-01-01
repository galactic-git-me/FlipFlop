from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.gem_radar.phase2_runner import dispatch_pending_component_alert_emails


def outbox_event(**overrides):
    values = {
        "id": 41,
        "alert_id": 9,
        "price_gbp": 7999,
        "email_delivery_status": "pending",
        "email_delivery_attempts": 0,
        "email_delivery_next_attempt_at": None,
        "email_delivery_claimed_at": None,
        "email_delivery_sent_at": None,
        "email_delivery_last_error": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def fake_session(event, alert):
    db = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [event]
    db.execute = AsyncMock(return_value=result)
    db.get = AsyncMock(side_effect=[alert, event])
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


@pytest.mark.asyncio
async def test_dispatch_marks_committed_component_trigger_as_sent(monkeypatch):
    event = outbox_event(email_delivery_attempts=2)
    alert = SimpleNamespace(id=9, alert_type="component", user_email="owner@example.com")
    db = fake_session(event, alert)
    sender = AsyncMock(return_value=True)
    monkeypatch.setattr("app.gem_radar.phase2_runner.is_enabled", lambda _flag: True)
    monkeypatch.setattr("app.gem_radar.phase2_runner.send_price_alert_email", sender)

    dispatched = await dispatch_pending_component_alert_emails(db)

    assert dispatched == 1
    assert event.email_delivery_status == "sent"
    assert event.email_delivery_attempts == 3
    assert event.email_delivery_sent_at is not None
    assert event.email_delivery_claimed_at is None
    sender.assert_awaited_once()
    assert sender.await_args.kwargs["release_db_connection_before_send"] is True
    assert db.commit.await_count == 2


@pytest.mark.asyncio
async def test_failed_delivery_remains_retryable_with_backoff(monkeypatch):
    event = outbox_event()
    alert = SimpleNamespace(id=9, alert_type="component", user_email="owner@example.com")
    db = fake_session(event, alert)
    monkeypatch.setattr("app.gem_radar.phase2_runner.is_enabled", lambda _flag: True)
    monkeypatch.setattr(
        "app.gem_radar.phase2_runner.send_price_alert_email",
        AsyncMock(return_value=False),
    )

    before = datetime.utcnow()
    dispatched = await dispatch_pending_component_alert_emails(db)

    assert dispatched == 1
    assert event.email_delivery_status == "pending"
    assert event.email_delivery_attempts == 1
    assert event.email_delivery_claimed_at is None
    assert event.email_delivery_last_error
    assert event.email_delivery_next_attempt_at >= before + timedelta(minutes=1)
    assert event.email_delivery_next_attempt_at <= datetime.utcnow() + timedelta(minutes=1)


@pytest.mark.asyncio
async def test_email_kill_switch_leaves_outbox_untouched(monkeypatch):
    db = MagicMock()
    db.execute = AsyncMock()
    db.commit = AsyncMock()
    monkeypatch.setattr("app.gem_radar.phase2_runner.is_enabled", lambda _flag: False)

    assert await dispatch_pending_component_alert_emails(db) == 0
    db.execute.assert_not_awaited()
    db.commit.assert_not_awaited()
