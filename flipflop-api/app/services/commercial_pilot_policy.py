"""Owner-approved pilot rules; observed business costs stay unknown."""
from copy import deepcopy
from decimal import Decimal

MINIMUM_PROFIT_MARGIN = Decimal("0.15")

APPROVED_TIER_FLOORS = {
    'Budget': ('60.00','0.15'),
    'Mid-range': ('100.00','0.15'),
    # Canonical catalogue name for the premium tier in the decision pack.
    'High-end': ('175.00','0.15'),
}
# Customer promise (Settings > Delivery): total delivery = supplier arrival +
# build + UK delivery. These are the upper ends of the published ranges:
# Fast Track 4 working days, Standard 8. Build is 1 day; UK delivery is 1 day
# for Fast Track and up to 2 for Standard and Flex.
DELIVERY_CEILINGS = {'fast_track':4,'standard':8,'flexible':None}
BUILD_WORKING_DAYS = 1
COURIER_WORKING_DAYS = {'fast_track':1,'standard':2,'flexible':2}
# Supplier arrival left once build and courier are taken from each ceiling.
SUPPLIER_ARRIVAL_WINDOW = {'fast_track':2,'standard':5}


def apply_pilot_rules(draft, tier):
    result = deepcopy(draft)
    floor = APPROVED_TIER_FLOORS.get(tier)
    result['warranty_rate'] = '0.05'
    result['returns_rate'] = '0.02'
    # Owner-confirmed 14 October 2026. Editable in each versioned cell policy.
    result['vat_rate'] = '0.00'  # Not VAT registered, not a zero-rated sale.
    # Published international GBP card rate used as a cautious pilot allowance;
    # custom account pricing, FX and non-card methods require separate review.
    result['payment_rate'] = '0.0315'
    for name,mode in result['modes'].items():
        if floor:
            mode['minimum_contribution_gbp'],mode['minimum_margin_fraction'] = floor
        mode['maximum_delivery_working_days'] = DELIVERY_CEILINGS[name]
        mode['workshop_working_days'] = BUILD_WORKING_DAYS
        mode['courier_working_days'] = COURIER_WORKING_DAYS[name]
        mode['costs'].update(build_labour='0.00', packaging='10.00',
                             insurance='15.00', payment_fixed='0.20')
        # Fast premium depends on an assessed Standard total; no invented total.
        if name != 'fast_track':
            mode['premium_gbp'] = '0.00'
    result['checkout_enabled'] = False
    return result
