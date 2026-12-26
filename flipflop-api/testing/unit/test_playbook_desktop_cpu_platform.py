"""A desktop cell must not select workstation processors to fill a price tier."""
import re
import unittest
from pathlib import Path

from app.services.compatibility_engine import _infer_cpu_socket
from app.services.playbook_service import assemble_components


def _cpu(variant, title, price):
    return {'role': 'cpu', 'variant_id': variant, 'listing_id': variant, 'title': title,
        'source_url': f'https://supplier.example/{variant}', 'source_price_verified': True,
        'listing_price_gbp': price, 'supplier_postage_assumption': 'owner-approved-zero-fallback',
        'source_observation': {'fresh': True, 'active_listing': True,
            'stock_status': 'available', 'condition': 'new'},
        'performance_evidence': {'benchmark_source': 'bench', 'confidence_score': 0.9,
            'score': 100 if variant == 1 else 300}}


class PlaybookDesktopCpuPlatformTests(unittest.TestCase):
    def test_every_authored_cpu_resolves_a_platform(self):
        path = Path(__file__).parents[2] / 'data' / 'curated_build_definitions.json'
        names = set(re.findall(r'"cpu": *"([^"]+)"', path.read_text(encoding='utf-8')))

        self.assertTrue(names)
        self.assertEqual([name for name in sorted(names) if not _infer_cpu_socket(name)], [])

    def test_high_end_desktop_cell_excludes_threadripper(self):
        definition = {'id': 'high-creator', 'tier': 'High-end', 'segment': 'Content Creation',
            'use': 'Content Creation', 'components': {'cpu': 'AMD Ryzensets 9 9950X Processor'}}
        candidates = [_cpu(1, 'AMD Ryzensets 9 9950X Processor', '500.00'),
            _cpu(2, 'Ryzensets Threadripper Pro 7975WX', '3505.98')]
        baselines = {'cpu': {'metric': 'score', 'score': 100, 'benchmark_source': 'bench'}}

        selected, _ = assemble_components(definition, candidates, tier='High-end',
            performance_baselines=baselines)

        self.assertEqual(selected['cpu']['variant_id'], 1)


if __name__ == '__main__':
    unittest.main()
