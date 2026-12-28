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
    def __init__(self, segment):
        self.segment = segment
        self.calls = 0

    async def execute(self, _statement):
        self.calls += 1
        if self.calls == 1:
            return _Result([self.segment])
        return _Result([])

    async def get(self, _model, _segment_id):
        return self.segment

    async def commit(self):
        raise AssertionError("The curated-build GET route must not commit price changes")


class CuratedBuildCostDeltaReviewChecks(unittest.IsolatedAsyncioTestCase):
    async def get_segment_row(self, proposed_selling_price, components=None, last_seen_at=None):
        last_seen_at = last_seen_at or datetime.now(timezone.utc).isoformat()
        segment = SimpleNamespace(
            customer_type="Gaming",
            budget_min=500,
            budget_level="Mid",
            components=components or {"cpu": 1, "gpu": 2},
            software_profile={},
            component_cost_snapshot=100.0,
            selling_price=500.0,
            proposed_selling_price=proposed_selling_price,
            is_live=False,
        )
        db = _ReadOnlyDatabase(segment)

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
                1: {"price": 80.0, "status": "active", "last_seen_at": last_seen_at},
                2: {"price": 60.0, "status": "active", "last_seen_at": last_seen_at},
            }

        with patch.object(curated_builds, "_segment_json", side_effect=segment_json), patch.object(
            curated_builds, "_component_context", side_effect=component_context
        ):
            response = await curated_builds.get_curated_builds(db)

        return segment, response["segments"][0], db

    async def test_cost_delta_is_visible_when_stored_proposal_equals_selling_price(self):
        segment, row, _db = await self.get_segment_row(500.0)

        self.assertEqual(row["component_cost"], 140.0)
        self.assertEqual(row["component_cost_delta_gbp"], 40.0)
        self.assertEqual(row["component_cost_adjusted_price_target_gbp"], 540.0)
        self.assertTrue(row["cost_delta_requires_review"])
        self.assertTrue(row["net_margin_floor_recheck_required"])
        self.assertEqual(row["selling_price"], 500.0)
        self.assertEqual(row["proposed_selling_price"], 500.0)
        self.assertEqual(segment.selling_price, 500.0)
        self.assertEqual(segment.proposed_selling_price, 500.0)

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
