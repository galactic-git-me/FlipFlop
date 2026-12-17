from app.services.playbook_requirement_catalogue import best_per_retailer, matches_requirement


def _offer(listing_id, source, title, price, stock='available'):
    return ({'listing_id': listing_id, 'source': source, 'title': title, 'item_price': price},
            f'https://example.test/{listing_id}', {'stock_status': stock})


PSU = '750W 80 Plus Gold'


def test_every_retailer_gets_a_candidate_ranked_only_by_cost():
    offers = [
        _offer(1, 'amazon', 'Corsair RM750e 750W 80 Plus Gold PSU', 99.0),
        _offer(2, 'overclockers', 'Corsair RM750e 750W 80 Plus Gold PSU', 89.0),
        _offer(3, 'scan', 'Seasonic Focus 750W 80 Plus Gold PSU', 95.0),
        _offer(4, 'scan', 'MSI MAG 750W 80 Plus Gold PSU', 70.0),
    ]
    picked = best_per_retailer(offers, 'psu', PSU, per_retailer=1, limit=6)
    assert [value[0]['listing_id'] for value in picked] == [4, 2, 1]


def test_a_current_listing_is_enough_whatever_its_stock_hint():
    offers = [_offer(1, 'amazon', 'Corsair 750W ATX PSU', 50.0, stock='unavailable'),
              _offer(2, 'ebuyer', 'Corsair 750W ATX PSU', 60.0, stock=None)]
    assert [v[0]['listing_id'] for v in best_per_retailer(offers, 'psu', PSU)] == [1, 2]


def test_per_retailer_and_overall_limits_apply():
    offers = [_offer(i, 'scan', f'PSU {i} 750W', 50.0 + i) for i in range(5)]
    offers += [_offer(10 + i, 'amazon', f'PSU {i} 750W', 80.0 + i) for i in range(3)]
    picked = best_per_retailer(offers, 'psu', PSU, per_retailer=2, limit=3)
    assert [value[0]['listing_id'] for value in picked] == [0, 1, 10]


def test_ram_requires_the_authored_capacity_and_layout():
    spec = '96GB (2x48GB) DDR5-5200'
    assert matches_requirement('ram', 'Corsair Vengeance 96GB (2x48GB) DDR5 5200MHz C38 Memory', spec)
    assert not matches_requirement('ram', 'Corsair Vengeance 96GB (4x24GB) DDR5 5200MHz C38 Memory', spec)
    assert not matches_requirement('ram', 'Corsair Vengeance 64GB (2x32GB) DDR5 5200MHz C38 Memory', spec)


def test_psu_must_meet_the_required_wattage():
    assert matches_requirement('psu', 'Corsair RM850e 850W 80 Plus Gold ATX PSU', '750W')
    assert not matches_requirement('psu', 'Corsair CX650 650W 80 Plus Bronze ATX PSU', '750W')
