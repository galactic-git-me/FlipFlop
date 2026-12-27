"""Case selection should respect the cell price tier while retaining compatibility."""
import unittest

from app.services.playbook_service import assemble_components


class PlaybookCaseTierOrderTests(unittest.TestCase):
    def test_budget_case_prefers_low_price_compatible_case(self):
        def candidate(variant, price, case_id):
            return {'role': 'case', 'variant_id': variant, 'case_catalogue_id': case_id,
                'listing_id': variant, 'title': f'ATX mid tower case {variant}',
                'source_url': f'https://supplier.example/{variant}',
                'source_price_verified': True, 'listing_price_gbp': price,
                'supplier_postage_assumption': 'owner-approved-zero-fallback',
                'source_observation': {'fresh': True, 'active_listing': True,
                    'stock_status': 'available', 'condition': 'new'}}
        cases = [candidate(1, '350.00', 1), candidate(2, '45.00', 2),
            candidate(3, '70.00', 3)]
        definition = {'id': 'budget-gaming', 'tier': 'Budget', 'segment': 'Gaming',
            'use': 'Gaming', 'components': {'cpu': 'Ryzen 5', 'case': 'ATX case'}}

        selected, _ = assemble_components(definition, cases, tier='Budget')

        self.assertEqual(selected['case']['variant_id'], 2)


if __name__ == '__main__':
    unittest.main()
