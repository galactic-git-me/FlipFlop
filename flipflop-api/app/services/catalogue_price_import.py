"""Capture catalogue listing costs automatically, without inventing availability."""
from app.services.evidence_freshness import EVIDENCE_FRESHNESS
from sqlalchemy import select
from app.models.commerce_evidence import SupplierOfferEvidence


async def import_current_catalogue_prices(db, parts, admin_id):
    import hashlib
    import json
    from app.api.commercial_readiness import store_reviewed_sources
    from app.models.commerce_evidence import PriceQuoteSnapshot
    from types import SimpleNamespace
    from datetime import datetime, timezone
    from decimal import Decimal
    from urllib.parse import urlsplit
    from app.services.commercial_quote_evidence import supplier_identity, supplier_capture_product_key
    from app.services.commercial_source_validation import delivery_estimate_source_label, bounded_evidence_reference
    pending, blocked = [], []
    for part in parts:
        source, key = part.get('source'), part.get('part_key')
        if not source or not key:
            blocked.append(f"{part['role']}: an exact linked supplier capture is needed; buying postage defaults to £0.00")
            continue
        if not source.get('fresh') or not source.get('commercial_capture_verified'):
            blocked.append(f"{part['role']}: refresh the listing to collect a current item price and stock; unknown buying postage defaults to £0.00")
            continue
        evidence_ref=bounded_evidence_reference(str(source.get('url') or ''))
        old = (await db.execute(select(SupplierOfferEvidence).where(
            SupplierOfferEvidence.part_key == key, SupplierOfferEvidence.evidence_ref == evidence_ref,
        ).order_by(SupplierOfferEvidence.id.desc()).limit(1))).scalar_one_or_none()
        marketplace = supplier_identity(source.get('source'), source['url']) in {'ebay', 'vinted'}
        if not old and (marketplace or source.get('condition') != 'new'):
            blocked.append(f"{part['role']}: marketplace fees, risk and condition need a supplier review")
            continue
        # New retail listings have no separate marketplace buyer-fee allowance.
        # Existing explicit procurement allowances always take precedence.
        confirmed = bool(source.get('active_listing') and source.get('stock_status') == 'available')
        if source.get('condition') not in {'new', 'used', 'refurbished'}:
            blocked.append(f"{part['role']}: collector condition needs review")
            continue
        url = urlsplit(str(source.get('url') or ''))
        if url.scheme != 'https' or not url.hostname or url.username or url.password:
            blocked.append(f"{part['role']}: exact HTTPS supplier listing URL is missing or invalid")
            continue
        try:
            observed = datetime.fromisoformat(source['observed_at'].replace('Z', '+00:00'))
            item = Decimal(str(source['item_gbp']))
            delivery_value = source.get('delivery_gbp') if source.get('postage_verified') is True else '0.00'
            delivery = Decimal(str(delivery_value))
        except (KeyError, ValueError, TypeError, ArithmeticError):
            blocked.append(f"{part['role']}: captured item price or observation timestamp is invalid; unknown buying postage defaults to £0.00")
            continue
        if (observed.tzinfo is None or observed > datetime.now(timezone.utc)
                or not item.is_finite() or item < 0 or not delivery.is_finite() or delivery < 0
                or item != item.quantize(Decimal('0.01')) or delivery != delivery.quantize(Decimal('0.01'))):
            blocked.append(f"{part['role']}: captured item price or observation timestamp is invalid; unknown buying postage defaults to £0.00")
            continue
        identity = supplier_identity(source.get('source'), source['url'])
        software = source.get('evidence_kind') == 'official_free_software'
        free_official_download = (
            software and identity == 'ubuntu'
            and source.get('identity_source') == 'official_free_software'
            and source.get('source') == 'Ubuntu'
            and source.get('stock_status') == 'available'
            and source.get('delivery_working_days') == 0
            and item == 0 and delivery == 0
        )
        if item == 0 and not free_official_download:
            blocked.append(f"{part['role']}: zero-cost items require verified official Ubuntu download evidence")
            continue
        supplier = 'Ubuntu' if software else identity
        entry = SimpleNamespace(part_key=key, fees_gbp=old.fees_gbp if old else Decimal('0.00'),
            risk_gbp=old.risk_gbp if old else Decimal('0.00'),
            supplier_confidence=old.supplier_confidence if old else Decimal('1.0000'),
            stock_confirmed=confirmed)
        if not entry.stock_confirmed and source.get('lifecycle_updated_at'):
            lifecycle_time = datetime.fromisoformat(source['lifecycle_updated_at'].replace('Z', '+00:00'))
            observed = max(observed, lifecycle_time)
        arrival_days,delivery_source=resolved_arrival(supplier,source)
        pending.append({'part_key': key, 'supplier': supplier,
            'channel': 'software' if software or identity == 'gamers_outlet' else 'marketplace' if identity in {'ebay', 'vinted'} else 'retail',
            'condition': source['condition'], 'item_gbp': item, 'delivery_gbp': delivery,
            'fees_gbp': entry.fees_gbp, 'risk_gbp': entry.risk_gbp,
            'supplier_confidence': entry.supplier_confidence, 'stock_confirmed': entry.stock_confirmed,
            'observed_at': observed, 'delivery_working_days': arrival_days,
            'delivery_estimate_source': delivery_source,
            'prime_eligible': source.get('prime_eligible'), 'evidence_ref': evidence_ref,
            'evidence_source': f"catalogue_import:{source['observation_id']}:{source['fingerprint'][:16]}"})
        if not confirmed:
            blocked.append(f"{part['role']}: the current listing does not confirm available stock")
    imported, reused = await store_reviewed_sources(db, pending, admin_id)
    # The quote table intentionally keeps normalized money/stock facts only.
    # Retain the exact captured product identity and the evidence needed to
    # validate a different retailer URL when that same component is offered
    # under another delivery pace.
    for part in parts:
        source, part_key = part.get('source'), part.get('part_key')
        if not source or not part_key or not source.get('fresh') or not source.get('commercial_capture_verified'):
            continue
        evidence_ref=bounded_evidence_reference(str(source.get('url') or ''))
        observed_at=str(source.get('observed_at') or '')
        if not evidence_ref or not observed_at:
            continue
        product_key=supplier_capture_product_key(part_key,evidence_ref,observed_at)
        existing=(await db.execute(select(PriceQuoteSnapshot).where(
            PriceQuoteSnapshot.product_key==product_key,
            PriceQuoteSnapshot.status=='supplier_offer_capture'
        ).limit(1))).scalar_one_or_none()
        if existing:
            continue
        capture={key:source.get(key) for key in (
            'title','mpn','cpk','cpk_data','condition','condition_evidence','listing_type','stock_status',
            'stock_evidence','item_gbp','delivery_gbp','postage_verified',
            'delivery_working_days','delivery_estimate_source','observed_at','url')}
        capture.update({'part_key':part_key,'evidence_ref':evidence_ref,
            'commercial_capture_verified':True,'active_listing':bool(source.get('active_listing'))})
        digest=hashlib.sha256(json.dumps(capture,sort_keys=True,default=str).encode()).hexdigest()
        db.add(PriceQuoteSnapshot(product_key=product_key,status='supplier_offer_capture',
            evidence_json=capture,decision_json={'capture_verified':True,
                'source_fingerprint':source.get('fingerprint') or digest,
                'price_published':False},created_by_admin_id=admin_id))
        await db.flush()
    return {'imported': len(imported), 'reused': len(reused), 'blocked': blocked}


def resolved_arrival(supplier, source):
    """Captured arrival days, else the agreed vendor default (next-day retailers, Prime).

    The evidence gate needs a stored estimate; without one a fresh, verified
    next-day retailer page could never qualify for any delivery pace.
    """
    from app.services.commerce_pricing import estimate_delivery_working_days
    from app.services.commercial_source_validation import delivery_estimate_source_label
    days = source.get('delivery_working_days')
    if (str(supplier or '').strip().lower().startswith('amazon') and source.get('prime_eligible') is True
            and (not isinstance(days, int) or isinstance(days, bool) or days > 1)):
        # The owner is a Prime member. A captured estimate is what an anonymous
        # visitor sees, so a Prime-flagged offer takes the Prime default instead.
        return 1, delivery_estimate_source_label('prime_default')
    if isinstance(days, int) and not isinstance(days, bool) and days >= 0:
        return days, delivery_estimate_source_label(source.get('delivery_estimate_source'))
    estimated, label = estimate_delivery_working_days(str(supplier or ''), None, source.get('prime_eligible'))
    return estimated, delivery_estimate_source_label(label)


MAX_ALTERNATES_PER_PART = 3
_OFFER_SOURCE_KEYS = ('source', 'url', 'item_gbp', 'delivery_gbp', 'postage_verified', 'condition', 'listing_type',
    'stock_status', 'stock_evidence', 'commercial_capture_verified', 'delivery_working_days',
    'delivery_estimate_source', 'prime_eligible', 'observed_at', 'observation_id')


def alternate_offers(part):
    """Other retailers' new fixed-price offers on a part, on supported exact pages.

    Each retailer's exact page is its own piece of evidence for the same part, so
    the cheapest few are recorded alongside the part's primary listing.
    """
    from app.services.playbook_product_capture import supported_product_url
    offers = []
    for offer in part.get('supplier_offers') or []:
        url = str(offer.get('url') or '') if isinstance(offer, dict) else ''
        if (url and str(offer.get('condition') or 'new').casefold() == 'new'
                and str(offer.get('listing_type') or 'buy_it_now').casefold() == 'buy_it_now'
                and supported_product_url(url) and url != part.get('source_url')):
            offers.append(offer)
        if len(offers) >= MAX_ALTERNATES_PER_PART:
            break
    return offers


def source_from_offer(offer, now=None):
    """Evidence source for an offer that has no catalogue listing row behind it.

    The offer already carries the exact page capture the planner relied on, so it
    is held to the same checks: verified capture, 24-hour freshness, stated stock.
    """
    import hashlib
    import json
    from datetime import datetime, timedelta, timezone
    try:
        observed = datetime.fromisoformat(str(offer['observed_at']).replace('Z', '+00:00'))
    except (KeyError, ValueError):
        return None
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    digest = hashlib.sha256(json.dumps({key: str(offer.get(key)) for key in (
        'url', 'observation_id', 'item_gbp', 'observed_at')}, sort_keys=True).encode()).hexdigest()
    available = offer.get('stock_status') in {'available', 'in_stock'}
    return {**{key: offer.get(key) for key in _OFFER_SOURCE_KEYS},
            'fresh': timedelta(0) <= now - observed <= EVIDENCE_FRESHNESS,
            'active_listing': available, 'fingerprint': offer.get('fingerprint') or digest}


async def import_alternate_offer_prices(db, part, part_key, admin_id):
    """Record evidence rows for a part's alternate retailers from their exact-page captures."""
    from app.models.listing import Listing
    from app.services.commercial_readiness import source_preview
    imported = {'imported': 0, 'reused': 0, 'blocked': []}
    for offer in alternate_offers(part):
        db_id = offer.get('listing_db_id')
        query = select(Listing).where(Listing.status == 'active')
        query = query.where(Listing.id == db_id) if isinstance(db_id, int) else query.where(Listing.url == str(offer['url']))
        listing = (await db.execute(query.order_by(Listing.last_seen_at.desc(), Listing.id.desc()).limit(1))).scalar_one_or_none()
        source = await source_preview(db, listing) if listing is not None else source_from_offer(offer)
        if not source:
            continue
        result = await import_current_catalogue_prices(
            db, [{'role': part.get('role'), 'part_key': part_key, 'source': source}], admin_id)
        for key in ('imported', 'reused'):
            imported[key] += result[key]
        imported['blocked'].extend(result['blocked'])
    return imported
