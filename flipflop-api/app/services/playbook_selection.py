"""Segment-fit Playbook candidate ordering and transparent demand evidence.

Selection consumes only captured local records. This module never calls scrape
providers, marketplace APIs or language models.
"""
from __future__ import annotations
from app.services.evidence_freshness import EVIDENCE_FRESHNESS

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re

from sqlalchemy import func, select


def segment_topics(definition: dict) -> list[str]:
    """Map authored customer workload to the existing Google Trends lanes."""
    from app.services.external_demand import TOPIC_QUERIES

    text = f"{definition.get('segment', '')} {definition.get('use', '')}".casefold()
    selected = set()
    if any(word in text for word in ('gaming', 'esports', '4k', '1440p', 'vr')):
        selected.update(('pc_intent', 'market_tier', 'platform_builds', 'midrange_gpu'))
    if any(word in text for word in ('ai', 'llm', 'ollama', 'inference')):
        selected.update(('ai_builds', 'workstation_cpu', 'pc_intent'))
    if any(word in text for word in ('workstation', 'creation', 'editing', 'rendering', 'development', 'coding')):
        selected.update(('workstation_cpu', 'pc_intent'))
    if any(word in text for word in ('office', 'student', 'study', 'family', 'home', 'bookkeeping')):
        selected.add('pc_intent')
    if not selected:
        selected.add('pc_intent')
    return [topic for topic in TOPIC_QUERIES if topic in selected]


def bestseller_candidate_allowed(*, asin, linked_asin, rank, rank_current, range_reason):
    """Require exact Amazon identity and a current range membership or authored exception."""
    asin=str(asin or '').strip().upper()
    linked_asin=str(linked_asin or '').strip().upper()
    try:
        rank=int(rank) if rank is not None and not isinstance(rank,bool) else None
    except (TypeError,ValueError):
        rank=None
    range_reason=range_reason if isinstance(range_reason,dict) else {}
    current_top_twenty=bool(rank_current and rank is not None and 1<=rank<=20)
    bucket=range_reason.get('bucket')
    try:
        bucket_rank=int(range_reason.get('rank'))
    except (TypeError,ValueError):
        bucket_rank=None
    current_bucket_member=bool(rank_current and rank is not None
        and range_reason.get('kind')=='bestseller'
        and isinstance(bucket,str) and bucket.strip()
        and bucket_rank==rank)
    exception=range_reason.get('kind')=='playbook_requirement'
    return bool(asin and linked_asin==asin
        and (current_top_twenty or current_bucket_member or exception))


def authored_requirement_candidate_allowed(*, slot_role, listing_url, range_pin, requirement_source):
    """Admit only an explicitly linked retailer listing for its pinned BOM role."""
    range_pin=range_pin if isinstance(range_pin,dict) else {}
    requirement_source=requirement_source if isinstance(requirement_source,dict) else {}
    expected_role='storage' if slot_role=='storage_secondary' else slot_role
    try:
        item_price=Decimal(str(requirement_source.get('item_gbp')))
    except (InvalidOperation,TypeError,ValueError):
        return False
    return bool(
        range_pin.get('role')==expected_role
        and isinstance(range_pin.get('reason'),str) and range_pin['reason'].strip()
        and requirement_source.get('listing_id')
        and requirement_source.get('observed_at')
        and requirement_source.get('url')==listing_url
        and item_price.is_finite() and item_price>0
    )


def _demand_evidence_cache_key(candidates, asins, cpks, topics):
    """Keep per-variant evidence mappings isolated between Playbook parents."""
    variant_ids=tuple(sorted(str(row.get('variant_id')) for row in candidates
        if row.get('variant_id') is not None))
    return ('playbook_selection_demand_v2',tuple(sorted(asins)),tuple(sorted(cpks)),
        tuple(topics),variant_ids)


def _money(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() and number >= 0 else None


def _latest_amazon_bestseller_snapshot_query(model, asins, now):
    """Fetch only the newest 30-day observation for each candidate ASIN.

    Demand scoring uses one current bestseller record per product. Loading the
    full observation history made a proposal rebuild transfer every repeated
    scrape for those ASINs, even though all but the newest row were discarded.
    """
    cutoff = (now - timedelta(days=30)).replace(tzinfo=None)
    end = now.replace(tzinfo=None)
    return (
        select(model)
        .where(
            model.asin.in_(asins),
            model.captured_at >= cutoff,
            model.captured_at <= end,
        )
        .distinct(model.asin)
        .order_by(model.asin, model.captured_at.desc(), model.id.desc())
    )


def _json_number(value):
    if value is None or isinstance(value,bool):return None
    try:number=float(value)
    except (TypeError,ValueError,OverflowError):return None
    return number if number==number and abs(number)!=float('inf') else None


def _stored_offer_is_current(offer):
    """Trust only recent, exact, captured new retail offers with stock evidence."""
    if (offer.get('commercial_capture_verified') is not True
            or offer.get('condition') != 'new'
            or offer.get('listing_type') != 'buy_it_now'
            or offer.get('stock_status') not in {'available', 'in_stock'}
            or not offer.get('stock_evidence')
            or not offer.get('url')
            or offer.get('match_basis') not in {
                'exact_cpk_and_product', 'exact_product_identity', 'exact_product'}):
        return False
    observed_at=offer.get('observed_at')
    try:
        observed=(observed_at if isinstance(observed_at,datetime)
            else datetime.fromisoformat(str(observed_at).replace('Z','+00:00')))
        if observed.tzinfo is None:
            return False
        age=datetime.now(timezone.utc)-observed.astimezone(timezone.utc)
    except (TypeError,ValueError,OverflowError):
        return False
    return timedelta(0)<=age<=EVIDENCE_FRESHNESS


def _landed_cost(candidate):
    offer = candidate.get('suggested_supplier_offer') or {}
    source = candidate.get('source_observation') or {}
    if not _has_current_supplier(candidate):
        return None
    item = _money(offer.get('item_gbp') if offer.get('item_gbp') is not None
        else candidate.get('listing_price_gbp'))
    if item is None or not (candidate.get('source_price_verified') is True
            or offer.get('commercial_capture_verified') is True):
        return None
    postage_verified=(offer.get('postage_verified') is True or source.get('postage_verified') is True)
    approved_zero_fallback=candidate.get('supplier_postage_assumption')=='owner-approved-zero-fallback'
    if not postage_verified and not approved_zero_fallback:
        return None
    postage_value=offer.get('delivery_gbp') if offer.get('delivery_gbp') is not None else source.get('delivery_gbp')
    postage=(_money(postage_value) if postage_verified else Decimal(0))
    if postage is None:
        return None
    quantity = _money(candidate.get('quantity') if candidate.get('quantity') is not None else 1)
    if quantity is None or quantity <= 0:
        return None
    return (item + postage) * quantity


def _is_second_hand(candidate):
    """The live offer is explicitly used or refurbished; the build quotes new stock only."""
    offer = candidate.get('suggested_supplier_offer') or {}
    source = candidate.get('source_observation') or {}
    condition = offer.get('condition') or source.get('condition')
    return bool(condition) and str(condition).casefold() != 'new'


# A retail offer this many times the same product's cheapest current new price is
# a marketplace or out-of-range listing, not a supplier for a priced build.
PRICE_OUTLIER_MULTIPLE = Decimal('2')


def _is_price_outlier(candidate):
    """Hardware only: licence keys legitimately differ many times over by seller."""
    if str(candidate.get('role') or '').startswith('os'):
        return False
    chosen = _money((candidate.get('suggested_supplier_offer') or {}).get('item_gbp'))
    if chosen is None:
        return False
    # Stock need not be captured for a price to count as a comparison; a
    # sold-out, used or stale price does not count.
    prices = []
    for offer in candidate.get('supplier_offers') or []:
        price = _money(offer.get('item_gbp'))
        if (price is None or price <= 0 or offer.get('commercial_capture_verified') is not True
                or offer.get('condition') != 'new' or offer.get('listing_type') != 'buy_it_now'
                or offer.get('stock_status') == 'unavailable'):
            continue
        try:
            observed = datetime.fromisoformat(str(offer.get('observed_at')).replace('Z', '+00:00'))
            if observed.tzinfo is None:
                observed = observed.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        if timedelta(0) <= datetime.now(timezone.utc) - observed <= EVIDENCE_FRESHNESS:
            prices.append(price)
    return bool(prices) and chosen > min(prices) * PRICE_OUTLIER_MULTIPLE


def _has_current_supplier(candidate):
    offer = candidate.get('suggested_supplier_offer') or {}
    source = candidate.get('source_observation') or {}
    # A used/refurbished offer is not a supplier for a build quoted as new, so
    # it cannot keep an authored pin in place over a current new alternative.
    if _is_second_hand(candidate):
        return False
    if _is_price_outlier(candidate):
        return False
    return bool(candidate.get('source_url') and candidate.get('listing_id')
        and ((offer.get('fresh') and offer.get('active_listing')
             and offer.get('stock_status') in {'available', 'in_stock'})
            or _stored_offer_is_current(offer)
            or (source.get('fresh') and source.get('active_listing')
                and source.get('stock_status') in {'available', 'in_stock'})))


def _availability_key(candidate):
    offer=candidate.get('suggested_supplier_offer') or {}
    source=candidate.get('source_observation') or {}
    stock=offer.get('stock_status') or source.get('stock_status')
    condition=offer.get('condition') or source.get('condition')
    current=bool(candidate.get('source_url') and candidate.get('listing_id') and
        ((offer.get('fresh') and offer.get('active_listing') and stock in {'available','in_stock'}) or
         _stored_offer_is_current(offer) or
         (source.get('fresh') and source.get('active_listing') and stock in {'available','in_stock'})))
    return (not current or _is_price_outlier(candidate),condition!='new')


def _demand_tie_key(candidate):
    evidence = candidate.get('demand_evidence') or {}
    ebay = evidence.get('ebay_sold_observations') or {}
    amazon = evidence.get('amazon_bestseller') or {}
    sold = ebay.get('sample_count_90d') if ebay.get('status') == 'matched' else None
    rank = amazon.get('rank') if amazon.get('rank_current') and amazon.get('status') == 'matched' else None
    reviews = amazon.get('review_count') if amazon.get('status') == 'matched' else None
    steam=evidence.get('steam_hardware_match') or {}
    steam_share=steam.get('percentage') if steam.get('status')=='exact_model_match' else None
    # This is only a tie-break. Missing samples sort after measured values;
    # zeros remain measured zeros, never placeholders for absent data.
    return (
        sold is None, -(int(sold) if isinstance(sold,int) and not isinstance(sold,bool) else 0),
        rank is None, int(rank) if isinstance(rank,int) and not isinstance(rank,bool) else 100000,
        reviews is None, -(int(reviews) if isinstance(reviews,int) and not isinstance(reviews,bool) else 0),
        steam_share is None, -(float(steam_share) if isinstance(steam_share,(int,float)) else 0.0),
    )


def _capability_key(candidate, role, workload='', metric=None):
    """High-tier ordering from evidence that is labelled and comparable."""
    title = str(candidate.get('title') or '')
    specs = {**(candidate.get('engineering') or {}), **(candidate.get('manufacturer_facts') or {})}
    evidence = candidate.get('performance_evidence') or {}
    gaming = any(word in str(workload).casefold() for word in ('gaming', 'esports', '4k', '1440p', 'vr'))
    metric_order=('gaming_score','overall_score','workstation_score') if gaming else (
        'workstation_score','overall_score','gaming_score')
    if role in {'cpu', 'gpu'}:
        metric=metric if metric and isinstance(evidence.get(metric),(int,float)) else next(
            (name for name in metric_order if isinstance(evidence.get(name),(int,float))),None)
        return (1 if metric else 0,float(evidence[metric]) if metric else -1)
    quantities=[int(value) for value in re.findall(r'(?<!\d)(\d{2,5})\s*(?:GB|TB)',title,re.I)]
    capacity=max(quantities,default=-1)
    if capacity>=2 and re.search(r'\bTB\b',title,re.I):capacity*=1024
    if role=='ram':
        speed=max((int(value) for value in re.findall(r'\b(\d{4,5})\s*(?:MT/s|MHz)\b',title,re.I)),default=-1)
        return (capacity,speed)
    if role in {'storage','storage_secondary'}:
        read=_money(specs.get('sequential_read_mbps')) or Decimal(-1)
        write=_money(specs.get('sequential_write_mbps')) or Decimal(-1)
        return (float(read),float(write),int('nvme' in title.casefold()),capacity)
    if role=='motherboard':
        return (int(specs.get('m2_slots') or -1),int(specs.get('pcie_x16_slots') or -1),
            int(specs.get('max_memory_gb') or -1))
    if role=='psu':
        watts=int(specs.get('wattage') or 0)
        match=re.search(r'\b(\d{3,4})\s*w\b',title,re.I)
        watts=watts or (int(match.group(1)) if match else 0)
        efficiency=next((rank for name,rank in (('titanium',4),('platinum',3),('gold',2),('silver',1))
            if re.search(r'\b'+name+r'\b',title,re.I)),0)
        return (efficiency,-watts if watts else -10000)
    if role=='cooling':
        return (int(specs.get('tdp_w') or -1),int(specs.get('radiator_support_mm') or -1))
    if role=='case':
        return (int((candidate.get('manufacturer_facts') or {}).get('reviewed') is True),)
    return (int(bool((candidate.get('engineering') or {}).get('reviewed'))),)


def _dedupe_products(values):
    """Prevent duplicate ASIN/CPK-linked catalogue rows biasing a segment median."""
    ordered=sorted(values,key=lambda row:(*_availability_key(row),_landed_cost(row) is None,
        _landed_cost(row) if _landed_cost(row) is not None else Decimal('Infinity'),
        row.get('rank') or 100000,row.get('variant_id') or 0))
    seen=set();result=[]
    for row in ordered:
        cpk=str(row.get('cpk') or '')
        asin=str(row.get('asin') or '').upper()
        identity=('cpk',cpk) if cpk and not cpk.startswith('asin:') else (
            'asin',asin) if asin else ('variant',row.get('variant_id'))
        if identity in seen:continue
        seen.add(identity);result.append(row)
    return result


def _nearest_rank_percentile(values, percentile):
    ordered=sorted(values)
    if not ordered:return None
    index=max(0,min(len(ordered)-1,(len(ordered)*percentile+99)//100-1))
    return ordered[index]


def tier_order(values, role, tier, preferred='', workload='', performance_baseline=None):
    """Choose a near-rank price percentile after segment/compatibility filters."""
    rows=list(values)
    if not rows:return rows
    if tier not in {'Budget','Mid-range','High-end'}:return rows
    if role=='case':return rows
    hardware_roles={'cpu','motherboard','ram','gpu','storage','storage_secondary','psu','cooling'}
    if role not in hardware_roles:
        return [{**row,'_selection_trace':{'status':'not_tiered','tier':tier,'role':role,
            'rule':'non-price-tiered requirement; hardware price-tier sorting not applied',
            'eligible_candidate_count':len(rows),'tier_order_position':position}}
            for position,row in enumerate(rows,1)]
    available=[row for row in rows if _has_current_supplier(row)]
    if available:rows=available
    rows=_dedupe_products(rows)
    baseline=performance_baseline or {}
    metric=baseline.get('metric')
    benchmark_source=baseline.get('benchmark_source')
    benchmark_floor=None
    if role in {'cpu','gpu'} and metric and benchmark_source:
        benchmark_floor=_money(baseline.get(metric))
    if tier=='High-end' and role in {'cpu','gpu'} and benchmark_floor is None:return []
    if role in {'cpu','gpu'} and metric and benchmark_source and benchmark_floor is not None:
        rows=[row for row in rows if
                (row.get('performance_evidence') or {}).get('benchmark_source')==benchmark_source
                and (_money((row.get('performance_evidence') or {}).get('confidence_score')) or Decimal(0))>=Decimal('0.8')
                and _money((row.get('performance_evidence') or {}).get(metric)) is not None
                and _money((row.get('performance_evidence') or {}).get(metric))>=benchmark_floor]
    priced=[row for row in rows if _landed_cost(row) is not None]
    if not priced:return []
    rows=priced
    costs=[_landed_cost(row) for row in rows]
    median=_nearest_rank_percentile(costs,50)
    percentile={'Budget':10,'Mid-range':50,'High-end':90}[tier]
    target=_nearest_rank_percentile(costs,percentile)
    ranked_costs=sorted(costs)
    rule=f'{percentile}th percentile of verified landed prices among distinct segment-fit products; demand evidence breaks equal-price ties'
    ordered=sorted(rows,key=lambda row:(
        *_availability_key(row),abs(_landed_cost(row)-target),
        _demand_tie_key(row),row.get('rank') or 100000,row.get('variant_id') or 0))
    annotated=[]
    for position,row in enumerate(ordered,1):
        perf=row.get('performance_evidence') or {}
        perf_metric=metric if role in {'cpu','gpu'} and tier=='High-end' else None
        if not perf_metric or not isinstance(perf.get(perf_metric),(int,float)):
            perf_metric=next((key for key in ('gaming_score','workstation_score','overall_score')
                if isinstance(perf.get(key),(int,float))),None)
        evidence=row.get('demand_evidence') or {}
        price=_landed_cost(row)
        annotated.append({**row,'_selection_trace':{
            'status':'ranked','tier':tier,'rule':rule,'role':role,
            'eligible_candidate_count':len(ordered),'tier_order_position':position,
            'selected_landed_cost_gbp':str(price),
            'target_price_percentile':percentile,'target_price_gbp':str(target),
            'selected_price_rank_percentile':round(100*ranked_costs.index(price)/max(len(ranked_costs)-1,1),1),
            'eligible_price_median_gbp':str(median) if median is not None else None,
            'authored_segment_specification':preferred or None,
            'workload':workload or None,
            'performance_metric':perf_metric,
            'performance_used_as_segment_floor':benchmark_floor is not None and role in {'cpu','gpu'},
            'performance_used_for_selection':False,
            'capability_key':list(_capability_key(row,role,workload,metric)),
            'performance_value':perf.get(perf_metric) if perf_metric else None,
            'performance_source':perf.get('benchmark_source') if perf_metric else None,
            'demand_tie_break':'eBay sampled CPK-matched sold count, Amazon rank/reviews and exact CPU/GPU Steam share; Google Trends remains segment context',
            'demand_evidence':evidence,
        }})
    return annotated


async def load_demand_evidence(db, candidates, definition, *, now=None):
    """Read captured local evidence; keep unmatched or stale sources explicit."""
    from app.models.amazon_bestseller_observation import AmazonBestsellerObservation
    from app.models.demand_rich import SteamHardwareStat
    from app.models.external_demand_signal import ExternalDemandSignal
    from app.models.gem_radar_sold_observation import GemRadarSoldObservation
    from app.services.benchmark_normaliser import normalise_cpu,normalise_gpu

    now=now or datetime.now(timezone.utc)
    asins={str(row.get('asin')).upper() for row in candidates if row.get('asin')}
    cpks={str(row.get('cpk')) for row in candidates if row.get('cpk') and not str(row.get('cpk')).startswith('asin:')}
    topics=segment_topics(definition)
    cache_key=_demand_evidence_cache_key(candidates,asins,cpks,topics)
    session_info=getattr(db,'info',None)
    if not isinstance(session_info,dict):
        return {'status':'demand_snapshot_unavailable','evidence_by_variant':{},
            'google_trends_topics':topics,'steam_status':'not_read'}
    cached=session_info.get(cache_key)
    if cached is not None:return cached
    amazon_by_asin={}
    if asins:
        rows=(await db.execute(_latest_amazon_bestseller_snapshot_query(
            AmazonBestsellerObservation, asins, now
        ))).scalars().all()
        for row in rows:amazon_by_asin.setdefault(str(row.asin).upper(),row)
    ebay_by_cpk={}
    if cpks:
        rows=(await db.execute(select(GemRadarSoldObservation.cpk,GemRadarSoldObservation.condition,
            func.count(GemRadarSoldObservation.id)).where(
                GemRadarSoldObservation.cpk.in_(cpks),
                GemRadarSoldObservation.observed_at>=(now-timedelta(days=90)).replace(tzinfo=None),
                GemRadarSoldObservation.observed_at<=now.replace(tzinfo=None))
            .group_by(GemRadarSoldObservation.cpk,GemRadarSoldObservation.condition))).all()
        for cpk,condition,count in rows:
            record=ebay_by_cpk.setdefault(cpk,{'status':'matched','sample_count_90d':0,
                'new_sample_count_90d':0,'used_sample_count_90d':0})
            record['sample_count_90d']+=int(count)
            if condition=='new':record['new_sample_count_90d']+=int(count)
            elif condition=='used':record['used_sample_count_90d']+=int(count)
    trend_cutoff=(now-timedelta(days=14)).replace(tzinfo=None)
    trends=(await db.execute(select(ExternalDemandSignal).where(
        ExternalDemandSignal.source=='google_trends',ExternalDemandSignal.topic.in_(topics),
        ExternalDemandSignal.signal_time>=trend_cutoff,
        ExternalDemandSignal.signal_time<=now.replace(tzinfo=None)
    ).order_by(ExternalDemandSignal.signal_time.desc()))).scalars().all()
    trends_by_topic={}
    for row in trends:
        bucket=trends_by_topic.setdefault(row.topic,[])
        if len(bucket)<12:
            bucket.append({'query':row.query,'score':_json_number(row.score),'confidence':_json_number(row.confidence),
                'sample_size':row.sample_size,'signal_time':row.signal_time.isoformat() if row.signal_time else None})
    latest_steam=(await db.execute(select(func.max(SteamHardwareStat.collected_at)))).scalar_one_or_none()
    steam_age=(now.replace(tzinfo=None)-latest_steam) if latest_steam else None
    steam_is_fresh=bool(steam_age is not None and timedelta(0)<=steam_age<=timedelta(days=45))
    steam_rows=[]
    if steam_is_fresh:
        steam_rows=(await db.execute(select(SteamHardwareStat).where(
            SteamHardwareStat.collected_at==latest_steam
        ).order_by(SteamHardwareStat.category,SteamHardwareStat.percentage.desc()))).scalars().all()
    steam_by_model={}
    for row in steam_rows:
        if not row.category or not re.search(r'video|graphics|gpu|processor|cpu',row.category,re.I):continue
        normalise=normalise_gpu if re.search(r'video|graphics|gpu',row.category,re.I) else normalise_cpu
        model=normalise(row.item_name)
        if model:
            steam_by_model.setdefault((normalise.__name__,model),{'category':row.category,
                'item_name':row.item_name,'percentage':_json_number(row.percentage),
                'change_pct':_json_number(row.change_pct),
                'collected_at':row.collected_at.isoformat() if row.collected_at else None,
                'source_url':row.source_url})
    evidence_by_variant={}
    for candidate in candidates:
        asin=str(candidate.get('asin') or '').upper()
        observation=amazon_by_asin.get(asin)
        amazon_current=bool(observation is not None and candidate.get('rank_current') is True)
        rank_current=amazon_current
        rank=observation.rank if amazon_current else None
        review_count=observation.review_count if amazon_current else None
        rating=observation.rating if amazon_current else None
        asin_status='matched' if asin and amazon_current else (
            'stale_or_missing_capture' if asin else 'missing_asin_link')
        cpk=str(candidate.get('cpk') or '')
        ebay=ebay_by_cpk.get(cpk)
        if ebay is None:
            ebay={'status':'no_recent_cpk_matched_sample' if cpk and not cpk.startswith('asin:') else 'no_verified_cpk',
                'sample_count_90d':None,'new_sample_count_90d':None,'used_sample_count_90d':None}
        role=candidate.get('role')
        normalise=normalise_gpu if role=='gpu' else normalise_cpu if role=='cpu' else None
        model_key=(normalise.__name__,normalise(str(candidate.get('title') or ''))) if normalise else None
        steam=steam_by_model.get(model_key) if model_key else None
        if steam:steam={**steam,'status':'exact_model_match'}
        evidence_by_variant[str(candidate.get('variant_id'))]={
            'amazon_bestseller':{'status':asin_status,'asin':asin or None,'rank':rank,
                'rank_current':rank_current,'review_count':review_count,'rating':_json_number(rating),
                'sales_velocity':_json_number(observation.sales_velocity) if amazon_current else None,
                'captured_at':observation.captured_at.isoformat() if amazon_current else None,
                'listing_url':candidate.get('amazon_listing_url')},
            'ebay_sold_observations':{'window_days':90,**ebay,
                'interpretation':'sampled exact-CPK matched completed listings; not marketplace-wide unit sales'},
            'google_trends':{'topics':topics,
                'signal_counts_by_topic':{topic:len(rows) for topic,rows in trends_by_topic.items()},
                'status':'segment_context_not_product_sales' if trends_by_topic else 'no_fresh_relevant_capture'},
            'steam_hardware':{'latest_batch_at':latest_steam.isoformat() if latest_steam else None,
                'status':'latest_survey_context_only' if steam_is_fresh else 'stale_or_missing_survey_capture'},
            'steam_hardware_match':steam or {'status':'no_exact_model_match'},
        }
    result={'status':'captured_local_evidence','generated_at':now.isoformat(),
        'evidence_by_variant':evidence_by_variant,
        'amazon_window_days':30,'ebay_window_days':90,'google_trends_window_days':14,
        'steam_freshness_window_days':45,'google_trends_topics':topics,
        'google_trends_status':'fresh_relevant_capture' if trends_by_topic else 'no_fresh_relevant_capture',
        'google_trends_signals':trends_by_topic,
        'steam_latest_batch_at':latest_steam.isoformat() if latest_steam else None,
        'steam_status':'fresh_capture' if steam_is_fresh else 'stale_or_missing_capture'}
    db.info[cache_key]=result
    return result
