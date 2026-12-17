import json
from types import SimpleNamespace

import pytest

from app.services.playbook_extension_capture import (
    CAPTURE_METHOD, CaptureRejected, parse_submission, validate_submission)

URL = 'https://www.xinixworld.co.uk/products/amd-ryzen-5-8500g?variant=123'


def _listing(url=URL, status='active'):
    return SimpleNamespace(url=url, status=status)


def _page(variant='123'):
    product = {'@type': 'Product', 'name': 'AMD Ryzen 5 8500G', 'sku': 'X',
               'url': 'https://www.xinixworld.co.uk/products/amd-ryzen-5-8500g',
               'offers': {'@type': 'Offer', 'priceCurrency': 'GBP', 'price': '117.48',
                          'availability': 'http://schema.org/InStock',
                          'itemCondition': 'http://schema.org/NewCondition',
                          'url': f'https://www.xinixworld.co.uk/products/amd-ryzen-5-8500g?variant={variant}'}}
    return '<script type="application/ld+json">' + json.dumps(product) + '</script>'


def test_submission_for_the_stored_listing_is_accepted():
    validate_submission(_listing(), URL, _page())


@pytest.mark.parametrize('listing,url,html', [
    (None, URL, _page()),
    (_listing(status='inactive'), URL, _page()),
    (_listing(), 'https://www.xinixworld.co.uk/products/other?variant=1', _page()),
    (_listing('https://example.com/x'), 'https://example.com/x', _page()),
    (_listing(), URL, ''),
])
def test_submission_that_is_not_the_stored_product_page_is_rejected(listing, url, html):
    with pytest.raises(CaptureRejected):
        validate_submission(listing, url, html)


def test_parsed_submission_is_labelled_as_an_extension_capture():
    attempt = parse_submission(URL, _page())
    assert attempt['status'] == 'captured'
    assert attempt['capture_method'] == CAPTURE_METHOD
    assert attempt['condition'] == 'new' and attempt['stock_status'] == 'available'
    assert attempt['attempted_at'] and attempt['parser_version']


def test_a_different_variant_page_is_not_captured():
    assert parse_submission(URL, _page(variant='999'))['status'] == 'unresolved'


def test_oversized_page_html_is_rejected():
    with pytest.raises(CaptureRejected):
        validate_submission(_listing(), URL, 'x' * 3_000_001)
