from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from app.services import playbook_service


class _ScalarResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def scalars(self):
        return self

    def all(self):
        return self.value


class _Session:
    def __init__(self, results):
        self.results = iter(results)
        self.added = []
        self.commits = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def execute(self, _statement):
        return _ScalarResult(next(self.results))

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        self.commits += 1


@pytest.mark.asyncio
async def test_stale_scheduled_rebuild_is_interrupted_and_requeued(monkeypatch):
    from app.models.playbook_refresh_run import PlaybookRefreshRun

    stale_time = playbook_service._utcnow() - timedelta(minutes=6)
    stale = PlaybookRefreshRun(
        job_id="stalled-rebuild", actor_id=0, mode="rebuild", status="running",
        phase="Waiting for scraped listings", started_at=stale_time,
        heartbeat_at=stale_time,
    )
    session = _Session([None, stale, []])
    monkeypatch.setattr("app.database.AsyncSessionLocal", lambda: session)
    run = AsyncMock()
    monkeypatch.setattr(playbook_service, "run_playbook_refresh_job", run)
    monkeypatch.setattr(playbook_service, "playbook_refresh_job_status", AsyncMock(
        return_value={"status": "succeeded", "phase": "Playbook proposals refreshed",
                      "error": None, "result": {"cells": 24}},
    ))

    result = await playbook_service.run_pending_scheduled_playbook_rebuild()

    assert stale.status == "interrupted"
    assert stale.completed_at is not None
    assert "without a heartbeat" in stale.error
    assert session.commits == 1
    assert len(session.added) == 1
    queued = session.added[0]
    assert queued.mode == "rebuild"
    assert queued.status == "queued"
    assert queued.actor_id == 0
    run.assert_awaited_once_with(queued.job_id, actor_id=0)
    assert result == {
        "ok": True, "job_id": queued.job_id, "status": "succeeded",
        "phase": "Playbook proposals refreshed", "error": None, "cells": 24,
    }


@pytest.mark.asyncio
async def test_recent_scheduled_rebuild_is_not_reclaimed(monkeypatch):
    from app.models.playbook_refresh_run import PlaybookRefreshRun

    now = playbook_service._utcnow()
    recent = PlaybookRefreshRun(
        job_id="active-rebuild", actor_id=0, mode="rebuild", status="running",
        phase="Rebuilding proposals", started_at=now, heartbeat_at=now,
    )
    session = _Session([None, recent])
    monkeypatch.setattr("app.database.AsyncSessionLocal", lambda: session)
    run = AsyncMock()
    monkeypatch.setattr(playbook_service, "run_playbook_refresh_job", run)

    result = await playbook_service.run_pending_scheduled_playbook_rebuild()

    assert result == {"ok": True, "skipped": True, "reason": "no_pending_rebuild"}
    assert recent.status == "running"
    assert session.added == []
    assert session.commits == 0
    run.assert_not_awaited()
