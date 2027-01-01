"""Customer pace contracts: per-component coverage and no Flexible deadline."""
import unittest
from unittest.mock import AsyncMock
from datetime import datetime, timezone
from types import SimpleNamespace
from app.schemas.commercial_quote import CellCommercialPolicy
from app.services.playbook_pace_sources import component_pace_sources
from app.services.commercial_checkout import accepted_delivery, commercial_promised_date
from tests.test_playbook_commercial_quote import policy_data


class CustomerPaceTests(unittest.IsolatedAsyncioTestCase):
    def db(self):
        result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
        return SimpleNamespace(execute=AsyncMock(return_value=result))

    def part(self, days=1):
        url = 'https://www.overclockers.co.uk/test-cpu/PRO-AMD-02677.html'
        source = dict(url=url, source='overclockers', item_gbp='100', delivery_gbp='0',
            observed_at=datetime.now(timezone.utc).isoformat(), fresh=True,
            active_listing=True, stock_status='available', stock_evidence='In stock',
            commercial_capture_verified=True, condition='new', listing_type='buy_it_now',
            postage_verified=False, postage_assumption='owner-approved-zero-fallback',
            delivery_working_days=days, delivery_estimate_source='listing_estimate', observation_id=1)
        return dict(role='cpu', variant_id=1, listing_id=1, title='AMD Ryzen 5 9600X',
                    source_url=url, source_observation=source)

    async def test_each_component_has_three_pace_entries(self):
        result = await component_pace_sources({'cpu': self.part()}, CellCommercialPolicy.model_validate(policy_data()), self.db())
        self.assertEqual(set(result), {'fast_track', 'standard', 'flexible'})
        self.assertTrue(all(rows[0]['available'] for rows in result.values()))
        self.assertFalse(result['flexible'][0]['delivery_promised'])

    async def test_long_arrival_only_flexible(self):
        result = await component_pace_sources({'cpu': self.part(45)}, CellCommercialPolicy.model_validate(policy_data()), self.db())
        self.assertFalse(result['fast_track'][0]['available'])
        self.assertFalse(result['standard'][0]['available'])
        self.assertTrue(result['flexible'][0]['available'])

    async def test_standard_accepts_five_days_but_not_six(self):
        policy = CellCommercialPolicy.model_validate(policy_data())
        at_limit = await component_pace_sources({'cpu': self.part(5)}, policy, self.db())
        over_limit = await component_pace_sources({'cpu': self.part(6)}, policy, self.db())
        self.assertTrue(at_limit['standard'][0]['available'])
        self.assertFalse(over_limit['standard'][0]['available'])

    async def test_fast_track_requires_two_days_or_less(self):
        policy = CellCommercialPolicy.model_validate(policy_data())
        at_limit = await component_pace_sources({'cpu': self.part(2)}, policy, self.db())
        over_limit = await component_pace_sources({'cpu': self.part(3)}, policy, self.db())
        self.assertTrue(at_limit['fast_track'][0]['available'])
        self.assertFalse(over_limit['fast_track'][0]['available'])

    async def test_next_day_fallbacks_qualify_for_fast_track_but_plain_vendor_default_only_standard(self):
        policy = CellCommercialPolicy.model_validate(policy_data())
        for label in ('prime_default', 'next_day_retailer_default'):
            part = self.part(1)
            part['source_observation']['delivery_estimate_source'] = label
            result = await component_pace_sources({'cpu': part}, policy, self.db())
            self.assertTrue(result['fast_track'][0]['available'], label)
            self.assertTrue(result['standard'][0]['available'], label)
        part = self.part(3)
        part['source_observation']['delivery_estimate_source'] = 'vendor_default'
        result = await component_pace_sources({'cpu': part}, policy, self.db())
        self.assertFalse(result['fast_track'][0]['available'])
        self.assertTrue(result['standard'][0]['available'])
        self.assertTrue(result['flexible'][0]['available'])

    def test_overclockers_scan_ebuyer_and_ccl_default_to_next_day(self):
        from app.services.commerce_pricing import estimate_delivery_working_days
        for vendor in ('overclockers', 'Scan', 'ebuyer', 'ccl'):
            self.assertEqual(estimate_delivery_working_days(vendor, None), (1, 'next_day_retailer_default'))
        self.assertEqual(estimate_delivery_working_days('newegg_uk', None), (3, 'vendor_default'))
        self.assertEqual(estimate_delivery_working_days('overclockers', 2), (2, 'listing_estimate'))

    async def test_captured_retailer_eta_labels_are_accepted(self):
        policy = CellCommercialPolicy.model_validate(policy_data())
        for label in ('retailer_page_displayed_estimate','retailer_page_estimate',
                'structured_product_offer_calendar_days','structured_offer_calendar'):
            part=self.part(1)
            part['source_observation']['delivery_estimate_source']=label
            result=await component_pace_sources({'cpu':part},policy,self.db())
            self.assertTrue(result['fast_track'][0]['available'],label)

    async def test_unknown_stock_is_never_an_available_option(self):
        part = self.part()
        part['source_observation']['stock_status'] = 'unknown'
        result = await component_pace_sources({'cpu': part}, CellCommercialPolicy.model_validate(policy_data()), self.db())
        self.assertTrue(all(not rows[0]['available'] for rows in result.values()))

    async def test_missing_policy_does_not_crash_incomplete_build(self):
        result = await component_pace_sources({'cpu': self.part()}, None, self.db())
        self.assertTrue(all(not rows[0]['available'] for rows in result.values()))

    def test_accepted_flexible_never_inherits_legacy_date(self):
        accepted = SimpleNamespace(decision_json={'mode':'flexible', 'quote':{
            'delivery_working_days':10}}, evidence_json={'build_config':{'curated_build_id':'FF-STU-02'}})
        delivery = accepted_delivery(accepted)
        self.assertIsNone(delivery['delivery_days'])
        self.assertIn('no promised delivery date', delivery['promise'])
        self.assertIsNone(commercial_promised_date({**delivery, 'delivery_days':10}))

if __name__ == '__main__':
    unittest.main()
