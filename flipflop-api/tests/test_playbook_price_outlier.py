"""A supplier offer far above the same product's other captured prices is not a supplier."""
from datetime import datetime, timedelta, timezone

from app.services.playbook_selection import _has_current_supplier, _landed_cost


def _offer(source, item, stock='available', **extra):
    return {'source': source, 'url': f'https://www.{source}.example/5600x', 'item_gbp': item,
            'delivery_gbp': '4.99', 'postage_verified': True, 'condition': 'new',
            'listing_type': 'buy_it_now', 'stock_status': stock,
            'stock_evidence': 'In stock' if stock == 'available' else None,
            'commercial_capture_verified': True, 'match_basis': 'exact_cpk_and_product',
            'observed_at': datetime.now(timezone.utc).isoformat(), **extra}


def _candidate(chosen, *others, role='cpu'):
    return {'role': role, 'source_url': chosen['url'], 'listing_id': 14883,
            'source_price_verified': True, 'listing_price_gbp': chosen['item_gbp'],
            'suggested_supplier_offer': chosen, 'supplier_offers': [chosen, *others],
            'source_observation': {**chosen, 'fresh': True, 'active_listing': True}}


def test_offer_over_twice_the_same_products_price_is_not_a_current_supplier():
    row = _candidate(_offer('ebuyer', '399.99'), _offer('amazon', '135.99', stock='unknown'))

    assert not _has_current_supplier(row)
    assert _landed_cost(row) is None


def test_ordinary_price_spread_keeps_the_in_stock_offer():
    row = _candidate(_offer('ebuyer', '179.99'), _offer('amazon', '135.99', stock='unknown'))

    assert _has_current_supplier(row)


def test_stale_or_sold_out_cheap_price_does_not_hide_the_current_offer():
    old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    row = _candidate(_offer('ebuyer', '399.99'),
                     _offer('amazon', '135.99', stock='unknown', observed_at=old),
                     _offer('scan', '129.99', stock='unavailable'))

    assert _has_current_supplier(row)


def test_licence_price_spread_is_left_to_the_licence_rules():
    row = _candidate(_offer('ebuyer', '119.99'), _offer('amazon', '4.86'), role='os')

    assert _has_current_supplier(row)
