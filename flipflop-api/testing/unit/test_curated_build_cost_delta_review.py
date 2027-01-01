"""Read-only curated-build API cost-delta review checks."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.api import curated_builds


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return self.rows


class _ReadOnlyDatabase:
    def __init__(self, segment, playbook, proposal):
        self.segment = segment
        self.playbook = playbook
        self.proposal = proposal
        self.calls = 0

    async def execute(self, statement):
        self.calls += 1
        if self.calls == 1:
            return _Result([self.segment])
        if self.calls == 2:
            return _Result([self.playbook])
        if statement.column_descriptions[0]['entity'] is curated_builds.PlaybookProposal:
            return _Result([self.proposal])
        return _Result([])

    async def get(self, _model, _segment_id):
        return self.segment

    async def commit(self):
        raise AssertionError("The curated-build GET route must not commit price changes")


class CuratedBuildCostDeltaReviewChecks(unittest.IsolatedAsyncioTestCase):
    async def get_segment_row(self, proposed_selling_price, components=None, last_seen_at=None, *,
                              current_cpu_landed='120.00', quantity=2, has_approved_snapshot=True,
                              component_cost_snapshot=110.0):
        last_seen_at = last_seen_at or datetime.now(timezone.utc).isoformat()
        segment = SimpleNamespace(
            customer_type="Gaming",
            budget_min=500,
            budget_level="Mid",
            components=components or {"cpu": 1, "gpu": 2},
            software_profile={},
            component_cost_snapshot=component_cost_snapshot,
            selling_price=500.0,
            proposed_selling_price=proposed_selling_price,
            is_live=False,
        )
        source = {"fresh": True, "active_listing": True, "observed_at": last_seen_at}
        cpu = {"role": "cpu", "variant_id": 1, "quantity": 2, "landed_gbp": "80.00",
               "source_observation": source}
        gpu = {"role": "gpu", "variant_id": 2, "quantity": 1, "landed_gbp": "30.00",
               "source_observation": source}
        approved = {"revision_sha256": "approved", "approved_revision_sha256": "approved",
                    "components": [cpu, gpu]} if has_approved_snapshot else {}
        playbook = SimpleNamespace(id=7, name="Gaming",
                                   pricing_model={"managed_offers": {"gaming-mid": approved}})
        proposal = SimpleNamespace(playbook_id=7, proposed_data={
            "cell_id": "gaming-mid",
            "components": [{**cpu, "landed_gbp": current_cpu_landed, "quantity": quantity}, gpu],
        })
        db = _ReadOnlyDatabase(segment, playbook, proposal)

        def segment_json(value):
            return {
                "selling_price": value.selling_price,
                "proposed_selling_price": value.proposed_selling_price,
                "is_live": value.is_live,
            }

        async def component_context(_db, ids):
            if not ids:
                return {}
            return {
                1: {"price": 40.0, "status": "active", "last_seen_at": last_seen_at},
                2: {"price": 60.0, "status": "active", "last_seen_at": last_seen_at},
            }

        with patch.object(curated_builds, "_segment_json", side_effect=segment_json), patch.object(
            curated_builds, "_component_context", side_effect=component_context
        ), patch.object(curated_builds, "definition_for_segment", return_value={"id": "gaming-mid"}):
            response = await curated_builds.get_curated_builds(db)

        return segment, response["segments"][0], db

    async def test_cost_delta_is_visible_when_stored_proposal_equals_selling_price(self):
        segment, row, _db = await self.get_segment_row(500.0)

        self.assertEqual(row["component_cost"], 100.0)
        self.assertEqual(row["component_cost_delta_gbp"], 40.0)
        self.assertEqual(row["component_cost_adjusted_price_target_gbp"], 540.0)
        self.assertTrue(row["cost_delta_requires_review"])
        self.assertTrue(row["net_margin_floor_recheck_required"])
        self.assertEqual(row["selling_price"], 500.0)
        self.assertEqual(row["proposed_selling_price"], 500.0)
        self.assertEqual(segment.selling_price, 500.0)
        self.assertEqual(segment.proposed_selling_price, 500.0)

    async def test_unchanged_landed_cost_does_not_report_a_raw_listing_price_drop(self):
        _, row, _ = await self.get_segment_row(500.0, current_cpu_landed="80.00")
        self.assertEqual(row["component_cost"], 100.0)
        self.assertEqual(row["component_cost_delta_gbp"], 0.0)
        self.assertEqual(row["component_cost_adjusted_price_target_gbp"], 500.0)
        self.assertFalse(row["cost_delta_requires_review"])

    async def test_landed_delta_is_reported_when_listing_snapshot_differs_from_approved_landed_total(self):
        # The stored snapshot is a listing-price basis (100); the approved landed total is 110.
        _, row, _ = await self.get_segment_row(500.0, component_cost_snapshot=100.0)
        self.assertEqual(row["component_cost_delta_gbp"], 40.0)
        self.assertEqual(row["component_cost_adjusted_price_target_gbp"], 540.0)
        self.assertTrue(row["cost_delta_requires_review"])

    async def test_quantity_change_does_not_compare_different_component_scopes(self):
        _, row, _ = await self.get_segment_row(500.0, quantity=1)
        self.assertIsNone(row["component_cost_delta_gbp"])

    async def test_snapshot_without_matching_approved_evidence_does_not_make_a_target(self):
        _, row, _ = await self.get_segment_row(500.0, has_approved_snapshot=False)
        self.assertIsNone(row["component_cost_adjusted_price_target_gbp"])

    async def test_incomplete_component_cost_evidence_does_not_make_a_target(self):
        _, row, _db = await self.get_segment_row(None, {"cpu": 1, "gpu": 2, "ram": 3})

        self.assertIsNone(row["component_cost_delta_gbp"])
        self.assertIsNone(row["component_cost_adjusted_price_target_gbp"])
        self.assertIsNone(row["cost_delta_requires_review"])
        self.assertIsNone(row["net_margin_floor_recheck_required"])

    async def test_stale_component_price_evidence_does_not_make_a_target(self):
        stale_last_seen = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
        _, row, _db = await self.get_segment_row(None, last_seen_at=stale_last_seen)

        self.assertIsNone(row["component_cost_delta_gbp"])
        self.assertIsNone(row["component_cost_adjusted_price_target_gbp"])
        self.assertIsNone(row["cost_delta_requires_review"])
        self.assertIsNone(row["net_margin_floor_recheck_required"])

    async def test_review_target_does_not_populate_or_mutate_missing_proposal(self):
        segment, row, db = await self.get_segment_row(None)

        self.assertEqual(row["component_cost_delta_gbp"], 40.0)
        self.assertEqual(row["component_cost_adjusted_price_target_gbp"], 540.0)
        self.assertIsNone(row["proposed_selling_price"])
        self.assertEqual(segment.selling_price, 500.0)
        self.assertIsNone(segment.proposed_selling_price)
        with self.assertRaises(HTTPException) as error:
            await curated_builds.apply_proposed_price(1, db, SimpleNamespace(id=1))
        self.assertEqual(error.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
