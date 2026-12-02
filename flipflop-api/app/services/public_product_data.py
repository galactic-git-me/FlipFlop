"""Public hardware description, independent of internal procurement snapshots."""
PRIVATE_COMPONENT_FIELDS = {
    'price_paid', 'purchase_price', 'cost_price', 'purchased', 'source',
    'listing_url', 'market_price', 'market_status', 'part_id',
}


def public_build_spec(value):
    if isinstance(value, dict):
        return {key: public_build_spec(item) for key, item in value.items() if key not in PRIVATE_COMPONENT_FIELDS}
    if isinstance(value, list):
        return [public_build_spec(item) for item in value]
    return value
