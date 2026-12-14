from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.api.gem_radar import (
    get_scan_sweep_coverage,
    register_scan_sweep,
    submit_scan_sweep_outcomes,
)
from app.gem_radar.schemas import (
    ScanPairOutcomeIn,
    ScanSweepOutcomeBatchIn,
    ScanSweepStartRequest,
)


def manifest() -> ScanSweepStartRequest:
    return ScanSweepStartRequest.model_validate({
        "sweepId": "sweep-coverage-test",
        "environment": "DEV",
        "runBy": "Manual",
        "extensionVersion": "0.1.0",
        "startedAt": datetime.now(timezone.utc).isoformat(),
        "plannedPairs": [
            {"searchId": "cpu", "label": "CPU", "marketplace": "ebay"},
            {"searchId": "cpu", "label": "CPU", "marketplace": "google_shopping", "condition": "new"},
        ],
    })


def pair_outcome(**overrides) -> ScanPairOutcomeIn:
    return ScanPairOutcomeIn.model_validate({
        "searchId": "cpu",
        "searchRunId": "dev-run-1",
        "marketplace": "ebay",
        "outcome": "SUCCESS",
        "listingCount": 2,
        "apiAcceptedCount": 2,
        "apiRejectedCount": 0,
        "droppedCount": 0,
        "apiSubmissionStatus": "accepted",
        "completedAt": datetime.now(timezone.utc).isoformat(),
        **overrides,
    })


@pytest.mark.asyncio
async def test_scan_sweep_coverage_counts_success_and_zero_result(db):
    await register_scan_sweep(manifest(), db, None)
    outcomes = ScanSweepOutcomeBatchIn(outcomes=[
        pair_outcome(),
        pair_outcome(
            searchRunId="dev-run-empty",
            marketplace="google_shopping",
            condition="new",
            listingCount=0,
            apiAcceptedCount=0,
            apiSubmissionStatus="not_required",
        ),
    ])

    result = await submit_scan_sweep_outcomes("sweep-coverage-test", outcomes, db, None)
    coverage = await get_scan_sweep_coverage("sweep-coverage-test", db, None)

    assert result["storedCount"] == 2
    assert coverage.planned_pair_count == 2
    assert coverage.reported_pair_count == 2
    assert coverage.successful_pair_count == 2
    assert coverage.pending_pair_count == 0
    assert coverage.api_acceptance_complete is True


@pytest.mark.asyncio
async def test_scan_sweep_coverage_keeps_missing_tasks_pending(db):
    await register_scan_sweep(manifest(), db, None)
    await submit_scan_sweep_outcomes(
        "sweep-coverage-test",
        ScanSweepOutcomeBatchIn(outcomes=[pair_outcome()]),
        db,
        None,
    )

    coverage = await get_scan_sweep_coverage("sweep-coverage-test", db, None)

    assert coverage.reported_pair_count == 1
    assert coverage.pending_pair_count == 1
    assert coverage.api_acceptance_complete is False
    assert next(pair for pair in coverage.pairs if pair.marketplace == "google_shopping").outcome is None


@pytest.mark.asyncio
async def test_scan_sweep_rejects_unplanned_outcome(db):
    await register_scan_sweep(manifest(), db, None)

    with pytest.raises(HTTPException) as error:
        await submit_scan_sweep_outcomes(
            "sweep-coverage-test",
            ScanSweepOutcomeBatchIn(outcomes=[pair_outcome(marketplace="amazon")]),
            db,
            None,
        )

    assert error.value.status_code == 422


@pytest.mark.asyncio
async def test_scan_run_history_stores_pair_outcome_with_history_row(db):
    from app.api.gem_radar import record_scan_run_history
    from app.gem_radar.schemas import ScanRunHistorySubmitRequest

    await register_scan_sweep(manifest(), db, None)
    payload = ScanRunHistorySubmitRequest.model_validate({
        "searchTerm": "CPU",
        "totalListingsFound": 2,
        "vendors": ["ebay"],
        "runBy": "Manual",
        "durationSeconds": 4.2,
        "occurredAt": datetime.now(timezone.utc).isoformat(),
        "sweepId": "sweep-coverage-test",
        "pairOutcome": pair_outcome().model_dump(mode="json", by_alias=True),
    })

    result = await record_scan_run_history(payload, db, None)
    coverage = await get_scan_sweep_coverage("sweep-coverage-test", db, None)

    assert result.total_listings_found == 2
    assert coverage.successful_pair_count == 1
    assert coverage.pending_pair_count == 1


@pytest.mark.asyncio
async def test_blocked_task_is_reported_but_never_counted_as_success(db):
    await register_scan_sweep(manifest(), db, None)
    await submit_scan_sweep_outcomes(
        "sweep-coverage-test",
        ScanSweepOutcomeBatchIn(outcomes=[
            pair_outcome(
                outcome="BLOCKED",
                listingCount=0,
                apiAcceptedCount=0,
                apiSubmissionStatus="not_required",
                errorMessage="consent gate",
            ),
            pair_outcome(
                searchRunId="dev-run-used",
                marketplace="google_shopping",
                condition="new",
                listingCount=0,
                apiAcceptedCount=0,
                apiSubmissionStatus="not_required",
            ),
        ]),
        db,
        None,
    )

    coverage = await get_scan_sweep_coverage("sweep-coverage-test", db, None)

    assert coverage.blocked_pair_count == 1
    assert coverage.successful_pair_count == 1
    assert coverage.api_acceptance_complete is False
