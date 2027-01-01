import json
from datetime import datetime, timezone
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from app.services.playbook_book import compact_book_page, paginate_cells


class PlaybookBookPaginationTests(TestCase):
    def make_cells(self, count=24):
        cells = []
        for index in range(count):
            cells.append({
                'cell_id': f'FF-TEST-{index:02d}',
                'playbook_id': 1,
                'segment_id': index + 1,
                'customer_type': 'Gaming',
                'budget_tier': 'Budget',
                'name': f'Gaming {index}',
                'definition': {'components': {role: role for role in ('cpu', 'motherboard', 'ram', 'gpu', 'storage', 'psu', 'cooling', 'case', 'os')}},
                'offer_basis': 'pending_proposal',
                'proposal_status': 'pending',
                'proposal_observed_at': '2026-12-29T00:03:00+00:00',
                'is_live': False,
                'checkout_enabled': False,
                'availability_status': 'out_of_stock',
                'history': [{'before': {'large': 'x' * 12000}}],
                'pricing_guidance': {'large': 'x' * 12000},
                'offer': {
                    'proposal_id': 100 + index,
                    'revision_sha256': f'{index:064x}',
                    'source_available': True,
                    'purchasable': False,
                    'complete_hardware': False,
                    'required_hardware_count': 8,
                    'blockers': ['case'],
                    'recommended_selling_price_gbp': '999.00',
                    'components': [{
                        'role': role,
                        'variant_id': index * 10 + part,
                        'listing_id': index * 100 + part,
                        'title': f'Component {role} with a representative title',
                        'source_url': f'https://example.invalid/{index}/{role}',
                        'listing_price_gbp': '123.45',
                        'price_observed_at': '2026-12-29T00:03:00+00:00',
                        'source_observation': {'observed_at': '2026-12-29T00:03:00+00:00'},
                    } for part, role in enumerate(('cpu', 'motherboard', 'ram', 'gpu', 'storage', 'psu', 'cooling', 'os'))],
                },
                'approved_offer': None,
            })
        return cells

    def test_five_cell_pages_cover_all_cells_and_keep_component_provenance(self):
        cells = self.make_cells()
        full_page = compact_book_page(
            cells,
            total=len(cells),
            offset=0,
            limit=len(cells),
            observed_at=datetime(2026, 12, 29, tzinfo=timezone.utc),
        )
        full_page_bytes = len(json.dumps(full_page, default=str).encode('utf-8'))
        self.assertEqual(len(full_page['cells']), 24)
        self.assertLessEqual(full_page_bytes, 128_000)
        page_ids = []
        largest_page_bytes = 0
        for offset in range(0, len(cells), 5):
            selected, pagination = paginate_cells(cells, limit=5, offset=offset)
            page = compact_book_page(
                selected,
                total=len(cells),
                offset=offset,
                limit=pagination['limit'],
                observed_at=datetime(2026, 12, 29, tzinfo=timezone.utc),
            )
            page_ids.extend(cell['cell_id'] for cell in page['cells'])
            cell = page['cells'][0]
            component = cell['offer']['components'][0]
            self.assertIn('case', cell['expected_roles'])
            self.assertEqual(cell['missing_roles'], ['case'])
            self.assertEqual(cell['proposal_observed_at'], '2026-12-29T00:03:00+00:00')
            expected_index = int(cell['cell_id'].rsplit('-', 1)[1])
            self.assertEqual(component['listing_id'], expected_index * 100)
            self.assertEqual(component['variant_id'], expected_index * 10)
            self.assertEqual(component['listing_price_gbp'], '123.45')
            self.assertEqual(component['price_observed_at'], '2026-12-29T00:03:00+00:00')
            self.assertEqual(component['source_url'], f'https://example.invalid/{expected_index}/cpu')
            self.assertNotIn('history', cell)
            self.assertNotIn('pricing_guidance', cell)
            largest_page_bytes = max(largest_page_bytes, len(json.dumps(page, default=str).encode('utf-8')))
        self.assertEqual(page_ids, [cell['cell_id'] for cell in cells])
        self.assertLessEqual(largest_page_bytes, 128_000)

    def test_pagination_reports_total_and_next_offset(self):
        cells = self.make_cells()
        selected, pagination = paginate_cells(cells, limit=5, offset=10)
        self.assertEqual([cell['cell_id'] for cell in selected], [f'FF-TEST-{i:02d}' for i in range(10, 15)])
        self.assertEqual(pagination, {'offset': 10, 'limit': 5, 'total': 24, 'next_offset': 15})


class PlaybookBookRoutePaginationTests(IsolatedAsyncioTestCase):
    async def test_book_route_forwards_requested_history_limit_and_page(self):
        from app.api.playbook_service import book

        session = object()
        response = {'cells': [], 'pagination': {'offset': 5, 'limit': 5, 'total': 24, 'next_offset': 10}}
        with patch('app.services.playbook_book.operational_book', AsyncMock(return_value=response)) as read:
            actual = await book(history_limit=1, limit=5, offset=5, db=session)

        self.assertIs(actual, response)
        read.assert_awaited_once_with(session, history_limit=1, limit=5, offset=5)

    async def test_offset_without_limit_is_rejected(self):
        from fastapi import HTTPException
        from app.api.playbook_service import book

        with self.assertRaises(HTTPException) as raised:
            await book(history_limit=3, limit=None, offset=5, db=object())
        self.assertEqual(raised.exception.status_code, 422)


class PlaybookBookExpectedRolesTests(TestCase):
    def _page(self, definition, offer_roles):
        cell = {
            'cell_id': 'FF-TEST-ROLES', 'playbook_id': 1, 'segment_id': 1,
            'definition': definition,
            'offer': {'components': [{'role': role} for role in offer_roles]},
        }
        return compact_book_page([cell], total=1, offset=0, limit=10, observed_at='2026-12-29T00:00:00+00:00')['cells'][0]

    def test_integrated_graphics_does_not_expect_discrete_gpu(self):
        definition = {'components': {'cpu': 'Ryzen 7 8700G', 'motherboard': 'B650', 'ram': '32GB', 'gpu': 'Integrated Radeon 780M',
                                     'storage': '1TB NVMe', 'psu': '650W', 'cooling': 'Air', 'case': 'ARGB', 'os': 'Windows 11 Pro'}}
        cell = self._page(definition, ['cpu', 'motherboard', 'ram', 'storage', 'psu', 'cooling', 'case', 'os'])
        self.assertNotIn('gpu', cell['expected_roles'])
        self.assertEqual(cell['missing_roles'], [])

    def test_discrete_gpu_missing_is_reported(self):
        definition = {'components': {'cpu': 'x', 'motherboard': 'x', 'ram': 'x', 'gpu': 'RTX 4060', 'storage': 'x', 'psu': 'x',
                                     'cooling': 'x', 'case': 'x', 'os': 'Windows 11 Pro'}}
        cell = self._page(definition, ['cpu', 'motherboard', 'ram', 'storage', 'psu', 'cooling', 'case', 'os'])
        self.assertIn('gpu', cell['expected_roles'])
        self.assertEqual(cell['missing_roles'], ['gpu'])

    def test_secondary_storage_missing_is_reported(self):
        definition = {'components': {'cpu': 'x', 'motherboard': 'x', 'ram': 'x', 'gpu': 'x', 'storage': '1TB NVMe + 2TB HDD',
                                     'psu': 'x', 'cooling': 'x', 'case': 'x', 'os': 'Windows 11 Pro'}}
        cell = self._page(definition, ['cpu', 'motherboard', 'ram', 'gpu', 'storage', 'psu', 'cooling', 'case', 'os'])
        self.assertIn('storage_secondary', cell['expected_roles'])
        self.assertEqual(cell['missing_roles'], ['storage_secondary'])

    def test_dual_os_missing_secondary_is_reported(self):
        definition = {'components': {'cpu': 'x', 'motherboard': 'x', 'ram': 'x', 'gpu': 'x', 'storage': 'x', 'psu': 'x',
                                     'cooling': 'x', 'case': 'x', 'os': 'Ubuntu 24.04 LTS + Windows 11 Pro'}}
        cell = self._page(definition, ['cpu', 'motherboard', 'ram', 'gpu', 'storage', 'psu', 'cooling', 'case', 'os'])
        self.assertIn('os_secondary', cell['expected_roles'])
        self.assertEqual(cell['missing_roles'], ['os_secondary'])

    def test_cell_without_definition_expects_no_roles(self):
        cell = self._page(None, [])
        self.assertEqual(cell['expected_roles'], [])
        self.assertEqual(cell['missing_roles'], [])
