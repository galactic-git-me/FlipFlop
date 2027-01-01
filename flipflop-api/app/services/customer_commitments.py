"""Deterministic customer wording from saved policies and build commitments."""
from app.services.storefront_policies import read_policies


def return_window_days(build=None) -> int:
    # A saved longer promise is retained; zero cannot remove statutory rights.
    return max(14, int(getattr(build, 'return_days', 14) or 14))


def returns_summary(build=None) -> str:
    import re
    days = return_window_days(build)
    text = read_policies()['policies']['returns']['content']
    if days > 14:
        text, replacements = re.subn(
            r'within\s+\d+\s+days?\s+(?:after|of)\s+delivery',
            f'within {days} days after delivery',
            text,
            flags=re.I,
        )
        if not replacements:
            text = (
                f'This specific build has an extended cancellation notice period '
                f'of {days} days after delivery. If the general policy below states '
                f'a shorter period, this longer period applies to this build.\n\n'
                + text
            )
    return text


def refresh_listing_policy(description: str, build) -> str:
    import re
    from html import escape
    without_old = re.sub(r'<section data-flipflop-customer-policy="true".*?</section>', '', description, flags=re.S)
    warranty = read_policies()['policies']['warranty']['content']
    return (without_old + '<section data-flipflop-customer-policy="true" style="margin-top:24px;padding:20px;border:1px solid #d7dce2;border-radius:12px;background:#f7f9fb;color:#17202a;"><h2>Delivery, returns &amp; support</h2><p>'
        + escape(returns_summary(build)) + '</p><p>' + escape(warranty)
        + '</p><p>Delivery options, estimates and any premium are confirmed before payment. Contact mac@theflipflop.shop for setup and after-sales support. Statutory rights are unaffected.</p></section>')


def product_customer_policies(product, build=None) -> dict:
    policies = read_policies()['policies']
    return {
        'returns': returns_summary(build),
        'warranty': policies['warranty']['content'],
        'delivery': (
            f'Handling: {product.handling_min_days}–{product.handling_max_days} working days; '
            f'estimated tracked delivery after dispatch: {product.delivery_min_days}–{product.delivery_max_days} working days. '
            'The options available for your destination and any premium are confirmed before payment.'
        ),
        'support': 'Contact mac@theflipflop.shop or use your personalised owner portal for setup and after-sales support.',
    }
