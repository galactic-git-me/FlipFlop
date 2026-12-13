"""Regression tests for Gem Radar pipeline status calculations."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.gem_radar.pipeline_status import is_scan_complete
from app.gem_radar import pipeline_status
from app.api import gem_radar


def _complete(**overrides: int) -> bool:
    values = {
        "active_submissions": 0,
        "queued_submissions": 0,
        "ingested_count": 1_850,
        "cpk_assigned_count": 1_814,
        "cpk_failed_count": 36,
        "market_priced_count": 1_487,
        "eligible_score_count": 719,
        "ineligible_score_count": 416,
    }
    values.update(overrides)
    return is_scan_complete(**values)


def test_scan_with_blank_scores_segment_is_not_complete() -> None:
    """The Intel CPU example has 352 market-priced listings still unscored."""
    assert not _complete()


def test_scan_is_complete_when_every_market_price_has_terminal_score() -> None:
    assert _complete(ineligible_score_count=768)


def test_cpk_failure_is_terminal_but_a_live_submission_is_not() -> None:
    assert not _complete(ineligible_score_count=768, active_submissions=1)


def test_pipeline_snapshot_can_skip_stale_searches_without_database_work(monkeypatch) -> None:
    """External workers cannot update API memory, so old sweep state is ignored."""
    stale = pipeline_status.SearchRunState(search_id="old-search", query="old query")
    stale.search_run_ids.add("DEV-old-run")
    monkeypatch.setattr(pipeline_status, "_active", {"old-search": stale})

    class UnexpectedDatabaseQuery:
        async def execute(self, *_args, **_kwargs):
            raise AssertionError("Stale in-memory searches must not trigger DB queries")

    snapshot = asyncio.run(
        pipeline_status.snapshot(
            UnexpectedDatabaseQuery(),
            environment="DEV",
            search_ids=set(),
        )
    )

    assert snapshot["activeScans"] == []
    assert snapshot["totalsAcrossActive"]["ingestedCount"] == 0


def test_pipeline_endpoint_keeps_drained_searches_until_phase2_reset(monkeypatch) -> None:
    """Queue drain is not the end of the current run; Phase 2 still enriches it."""

    class Result:
        @staticmethod
        def scalar_one_or_none():
            return None

    async def run() -> None:
        db = SimpleNamespace(execute=AsyncMock(return_value=Result()))
        live_items = [SimpleNamespace(search_id="still-in-current-sweep")]
        snapshot = {
            "activeScans": [{"searchId": "still-in-current-sweep", "classifiedCount": 4}],
            "totalsAcrossActive": {"ingestedCount": 4},
        }
        get_live_items = AsyncMock(return_value=live_items)
        build_snapshot = AsyncMock(return_value=snapshot)
        monkeypatch.setattr(gem_radar.SubmissionQueueService, "get_live_items", get_live_items)
        monkeypatch.setattr(gem_radar.pipeline_status, "snapshot", build_snapshot)
        monkeypatch.setattr(gem_radar, "_runtime_environment", lambda: "DEV")
        monkeypatch.setattr(
            "app.config.get_settings",
            lambda: SimpleNamespace(external_gem_radar_worker_enabled=False),
        )

        result = await gem_radar.pipeline_status_endpoint(db=db, _=None)

        assert build_snapshot.await_args.kwargs["search_ids"] is None
        assert result["activeScans"] == snapshot["activeScans"]

    asyncio.run(run())
