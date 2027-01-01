from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.curated_build_policy import definitions
from app.services.playbook_pricing_guidance import cost_plus_fifteen, estimate, cached_advice
from app.services.playbook_service import required_parts


@pytest.mark.asyncio
async def test_partial_component_market_advice_includes_linked_hardware_and_software_costs():
    definition = definitions()['builds'][0]
    roles = [role for role in required_parts(definition) if not role.startswith('os')]
    components = [
        {'role': role, 'cpk': f'{role}-1', 'listing_id': index + 1,
         'listing_price_gbp': '100.00', 'quantity': 1}
        for index, role in enumerate(roles)
    ]
    components.append({'role': 'os', 'listing_id': len(components) + 1,
                       'listing_price_gbp': None, 'quantity': 1})
    cpu = next(part for part in components if part['role'] == 'cpu')
    gpu = next(part for part in components if part['role'] == 'gpu')
    os_part = next(part for part in components if part['role'] == 'os')
    gpu['listing_price_gbp'] = None
    linked_prices = {gpu['listing_id']: '500.00', os_part['listing_id']: '50.00'}
    offer = {'components': components}
    parent = SimpleNamespace(id=7, pricing_model={})
    settings = SimpleNamespace(opportunity_delivery_fallback_gbp=15)
    guidance = estimate(offer, definition, parent, settings, linked_prices)
    assert guidance['estimated_price_gbp'] is not None, guidance['gaps']

    class EmptyBatchResult:
        def scalars(self):
            return self

        def all(self):
            return []

    db = SimpleNamespace(execute=AsyncMock(return_value=EmptyBatchResult()))
    sold_index = {
        ('cpu-1', 'new'): {
            'median': Decimal('200.00'), 'condition': 'new', 'sample_count': 3,
            'source_url': 'https://example.test/cpu-sale',
        }
    }
    with patch('app.services.playbook_pricing_guidance._sold_index',
               new=AsyncMock(return_value=sold_index)):
        result = await cached_advice(db, parent, definition, offer, guidance, linked_prices)

    operating_costs = (Decimal(guidance['fixed_cost_gbp']) -
                       Decimal(guidance['known_parts_subtotal_gbp']))
    other_component_costs = sum(
        (Decimal('500.00') if part['role'] == 'gpu' else Decimal('100.00')
         for part in components if part['role'] not in ('cpu', 'os')),
        Decimal('0.00'),
    )
    expected = cost_plus_fifteen(
        Decimal('200.00') + other_component_costs + Decimal('50.00') + operating_costs
    )

    assert result['market_advice']['price_option_gbp'] == str(expected)
    assert result['market_advice']['position'] == 'component_sold_prices_with_cost_fallback'
