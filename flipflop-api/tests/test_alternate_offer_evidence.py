from datetime import datetime, timedelta, timezone

from app.services.catalogue_price_import import (MAX_ALTERNATES_PER_PART, alternate_offers, resolved_arrival,
    source_from_offer)

OC = 'https://www.overclockers.co.uk/some-psu/PSU-COR-01234.html'


def _offer(url, condition='new', listing_type='buy_it_now', db_id=None, **extra):
    return {'url': url, 'condition': condition, 'listing_type': listing_type, 'listing_db_id': db_id, **extra}


def test_only_new_fixed_price_offers_on_supported_pages_are_recorded():
    part = {'source_url': 'https://www.amazon.co.uk/dp/AAAAAAAAAA', 'supplier_offers': [
        _offer(OC, db_id=5),
        _offer('https://www.scan.co.uk/products/y'),
        _offer('https://www.ebuyer.com/used', condition='used'),
        _offer('https://www.ebuyer.com/auction', listing_type='auction'),
        _offer('https://www.ebay.co.uk/itm/1'),
        _offer('https://www.amazon.co.uk/dp/AAAAAAAAAA'),
    ]}
    assert [offer['url'] for offer in alternate_offers(part)] == [OC, 'https://www.scan.co.uk/products/y']


def test_alternates_are_capped_per_part():
    part = {'supplier_offers': [_offer(f'https://www.scan.co.uk/products/{i}') for i in range(10)]}
    assert len(alternate_offers(part)) == MAX_ALTERNATES_PER_PART


def test_an_offer_without_a_listing_row_becomes_a_fresh_evidence_source():
    now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
    fresh = source_from_offer(_offer(OC, stock_status='available', observation_id=7, item_gbp='59.95',
        observed_at=(now - timedelta(hours=3)).isoformat(), commercial_capture_verified=True), now)
    assert fresh['fresh'] and fresh['active_listing'] and len(fresh['fingerprint']) == 64
    stale = source_from_offer(_offer(OC, stock_status='available', observation_id=7, item_gbp='59.95',
        observed_at=(now - timedelta(hours=30)).isoformat()), now)
    assert not stale['fresh']
    unavailable = source_from_offer(_offer(OC, stock_status='unavailable', observation_id=7, item_gbp='1',
        observed_at=now.isoformat()), now)
    assert not unavailable['active_listing']
    assert source_from_offer(_offer(OC), now) is None


def test_a_next_day_retailer_without_an_estimate_gets_the_agreed_default():
    assert resolved_arrival('overclockers', {'delivery_working_days': None}) == (1, 'next_day_retailer_default')
    assert resolved_arrival('overclockers', {'delivery_working_days': 2, 'delivery_estimate_source': 'scraped'})[0] == 2
    assert resolved_arrival('amazon', {'prime_eligible': True})[0] == 1
    assert resolved_arrival('alibaba', {})[0] is None
