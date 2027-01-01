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
        observed_at=(now - timedelta(hours=50)).isoformat()), now)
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


def test_the_product_page_estimate_beats_the_amazon_default():
    slow = {'delivery_working_days': 8, 'delivery_estimate_source': 'amazon_displayed_default_destination'}
    assert resolved_arrival('amazon', {**slow, 'prime_eligible': True})[0] == 8
    assert resolved_arrival('amazon', slow)[0] == 8
    assert resolved_arrival('amazon', {'prime_eligible': False}) == (5, 'vendor_default')
    assert resolved_arrival('amazon', {}) == (5, 'vendor_default')
    assert resolved_arrival('amazon', {**slow, 'prime_eligible': None})[0] == 8
    assert resolved_arrival('overclockers', {**slow, 'prime_eligible': True})[0] == 8


def test_only_national_prime_offers_at_the_captured_price_set_the_prime_flag():
    from app.services.amazon_catalog_search import prime_eligibility_from_summary
    offers = lambda *rows: {'body': {'lowestPricedOffers': [{'offers': [
        {'listingPrice': {'amount': price, 'currencyCode': 'GBP'}, 'primeDetails': {'eligibility': tier}}
        for price, tier in rows]}]}}
    assert prime_eligibility_from_summary(offers((231.99, 'NATIONAL')), 231.99) is True
    assert prime_eligibility_from_summary(offers((231.99, 'REGIONAL')), 231.99) is None
    assert prime_eligibility_from_summary(offers((231.99, 'NONE')), 231.99) is None
    assert prime_eligibility_from_summary(offers((199.00, 'NATIONAL')), 231.99) is None
    assert prime_eligibility_from_summary({}, 231.99) is None


def test_the_amazon_capture_takes_prime_from_the_seller_api_and_keeps_the_page_estimate(monkeypatch):
    import asyncio
    from app.services import amazon_sp_api, playbook_product_capture as capture

    class FakeApi:
        configured = True
        tier = 'NATIONAL'
        async def get_competitive_summaries(self, asins):
            return {'responses': [{'body': {'lowestPricedOffers': [{'offers': [
                {'listingPrice': {'amount': 231.99, 'currencyCode': 'GBP'}, 'primeDetails': {'eligibility': self.tier}}]}]}}]}

    monkeypatch.setattr(amazon_sp_api, 'AmazonSPAPI', FakeApi)
    page = {'status': 'captured', 'item_gbp': '231.99', 'delivery_working_days': 8,
            'delivery_estimate_source': 'amazon_displayed_default_destination', 'prime_eligible': None}
    url = 'https://www.amazon.co.uk/dp/B0CTD76W9C'
    result = asyncio.run(capture._overlay_amazon_api_offer(dict(page), url))
    assert result['prime_eligible'] is True
    assert (result['delivery_working_days'], result['delivery_estimate_source']) == (8, 'amazon_displayed_default_destination')
    silent = {**page, 'delivery_working_days': None, 'delivery_estimate_source': None}
    fallback = asyncio.run(capture._overlay_amazon_api_offer(silent, url))
    assert (fallback['delivery_working_days'], fallback['delivery_estimate_source']) == (1, 'prime_default')
    FakeApi.tier = 'NONE'
    assert asyncio.run(capture._overlay_amazon_api_offer(dict(page), url)) == page
    assert asyncio.run(capture._overlay_amazon_api_offer(dict(page), 'https://www.overclockers.co.uk/x')) == page


def test_awd_it_counts_as_a_next_day_retailer():
    assert resolved_arrival('awd_it', {'delivery_working_days': None}) == (1, 'next_day_retailer_default')


def test_a_live_prime_offer_supplies_stock_when_the_page_shows_none(monkeypatch):
    import asyncio
    from app.services import amazon_sp_api, playbook_product_capture as capture

    class FakeApi:
        configured = True
        async def get_competitive_summaries(self, asins):
            return {'responses': [{'body': {'lowestPricedOffers': [{'offers': [
                {'listingPrice': {'amount': 479.99, 'currencyCode': 'GBP'}, 'sellerId': 'SELLER1',
                 'primeDetails': {'eligibility': 'NATIONAL'}}]}]}}]}

    monkeypatch.setattr(amazon_sp_api, 'AmazonSPAPI', FakeApi)
    url = 'https://www.amazon.co.uk/dp/B0TESTASIN1'
    page = {'status': 'captured', 'item_gbp': '479.99', 'stock_status': 'unknown', 'stock_evidence': None}
    result = asyncio.run(capture._overlay_amazon_api_offer(dict(page), url))
    assert (result['stock_status'], result['merchant_name']) == ('available', 'SELLER1')
    in_stock = {**page, 'stock_status': 'available', 'stock_evidence': 'page'}
    assert asyncio.run(capture._overlay_amazon_api_offer(dict(in_stock), url))['stock_evidence'] == 'page'
