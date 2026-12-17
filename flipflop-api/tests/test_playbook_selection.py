from datetime import datetime, timedelta, timezone

from app.services.playbook_selection import (
    _demand_evidence_cache_key, _demand_tie_key, _has_current_supplier,
    _latest_amazon_bestseller_snapshot_query, authored_requirement_candidate_allowed,
    bestseller_candidate_allowed,
    segment_topics, tier_order,
)


def candidate(variant_id, price, *, role='cpu', score=None, sold=None, rank=None,
        source='benchmark-a', fresh=True):
    row={
        'variant_id':variant_id,'role':role,'title':f'Candidate CPU {variant_id}',
        'listing_id':variant_id,'source_url':f'https://supplier.example/{variant_id}',
        'source_price_verified':True,
        'listing_price_gbp':str(price),
        'suggested_supplier_offer':{
            'fresh':fresh,'active_listing':fresh,'stock_status':'available' if fresh else 'unavailable',
            'condition':'new','item_gbp':str(price),'delivery_gbp':'0.00',
            'postage_verified':True,'commercial_capture_verified':True,
        },
        'source_observation':{'fresh':fresh,'active_listing':fresh,
            'stock_status':'available' if fresh else 'unavailable','condition':'new'},
        'demand_evidence':{
            'ebay_sold_observations':{'status':'matched','sample_count_90d':sold} if sold is not None else {'status':'no_verified_cpk'},
            'amazon_bestseller':{'status':'matched','rank':rank,'rank_current':rank is not None,
                'review_count':500} if rank is not None else {'status':'stale_or_missing_capture'},
            'steam_hardware_match':{'status':'no_exact_model_match'},
        },
    }
    if score is not None:
        row['performance_evidence']={'overall_score':score,'benchmark_source':source,'confidence_score':0.9}
    return row


def test_budget_uses_nearest_rank_10th_percentile_after_stale_candidates_are_removed():
    rows=[candidate(1,100,fresh=False),candidate(2,125),candidate(3,140)]
    chosen=tier_order(rows,'cpu','Budget','AMD Ryzen 5 9600X','gaming',None)
    assert chosen[0]['variant_id']==2
    assert chosen[0]['_selection_trace']['rule'].startswith('10th percentile')
    assert chosen[0]['_selection_trace']['eligible_candidate_count']==2


def test_budget_10th_percentile_selects_the_second_rank_of_twenty():
    rows=[candidate(index,100+index*10) for index in range(1,21)]
    chosen=tier_order(rows,'cpu','Budget','AMD Ryzen 5 9600X','gaming',None)
    assert chosen[0]['variant_id']==2
    assert chosen[0]['_selection_trace']['target_price_percentile']==10
    assert chosen[0]['_selection_trace']['target_price_gbp']=='120.00'


def test_mid_range_selects_the_median_verified_price():
    rows=[candidate(1,100),candidate(2,200),candidate(3,900)]
    chosen=tier_order(rows,'cpu','Mid-range','AMD Ryzen 5 9600X','gaming',None)
    assert chosen[0]['variant_id']==2
    assert chosen[0]['_selection_trace']['eligible_price_median_gbp']=='200.00'


def test_high_end_requires_same_source_performance_evidence():
    rows=[candidate(1,300,score=100),candidate(2,500,score=150),
        candidate(3,700,score=999,source='different-source')]
    chosen=tier_order(rows,'cpu','High-end','AMD Ryzen 5 9600X','gaming',
        {'metric':'overall_score','benchmark_source':'benchmark-a','overall_score':100})
    assert [row['variant_id'] for row in chosen]==[2,1]
    assert chosen[0]['_selection_trace']['performance_metric']=='overall_score'


def test_high_end_uses_nearest_rank_90th_price_after_benchmark_floor():
    rows=[candidate(index,100+index*10,score=100+index)
        for index in range(1,21)]
    chosen=tier_order(rows,'cpu','High-end','AMD Ryzen 5 9600X','gaming',
        {'metric':'overall_score','benchmark_source':'benchmark-a','overall_score':100})
    assert chosen[0]['variant_id']==18
    assert chosen[0]['_selection_trace']['target_price_percentile']==90
    assert chosen[0]['_selection_trace']['performance_used_as_segment_floor'] is True
    assert chosen[0]['_selection_trace']['performance_used_for_selection'] is False


def test_high_end_returns_no_choice_when_benchmark_source_is_missing():
    assert tier_order([candidate(1,300,score=100)],'gpu','High-end','RTX 5060 Ti 16GB','gaming',{})==[]
    assert tier_order([candidate(1,300,score=100)],'gpu','High-end','RTX 5060 Ti 16GB','gaming',
        {'metric':'overall_score','benchmark_source':'benchmark-a'})==[]


def test_demand_tie_key_keeps_missing_distinct_from_measured_zero():
    measured=candidate(1,100,sold=0)
    missing=candidate(2,100,sold=None)
    assert _demand_tie_key(measured)<_demand_tie_key(missing)


def test_segment_topics_reflect_authored_workload_without_sku_claims():
    assert 'market_tier' in segment_topics({'segment':'Gaming','use':'1440p esports'})
    assert 'ai_builds' in segment_topics({'segment':'AI Workstation','use':'local LLM inference'})


def test_bestseller_admission_requires_exact_asin_and_current_range_membership():
    assert bestseller_candidate_allowed(asin='B000000001',linked_asin='b000000001',
        rank=20,rank_current=True,range_reason={'kind':'bestseller','bucket':'cpu','rank':20})
    assert not bestseller_candidate_allowed(asin='B000000001',linked_asin='B000000002',
        rank=1,rank_current=True,range_reason={'kind':'bestseller'})
    assert bestseller_candidate_allowed(asin='B000000001',linked_asin='B000000001',
        rank=21,rank_current=True,range_reason={'kind':'bestseller','bucket':'storage_sata','rank':21})
    assert not bestseller_candidate_allowed(asin='B000000001',linked_asin='B000000001',
        rank=21,rank_current=False,range_reason={'kind':'bestseller','bucket':'storage_sata','rank':21})
    assert not bestseller_candidate_allowed(asin='B000000001',linked_asin='B000000001',
        rank=21,rank_current=True,range_reason={'kind':'bestseller','bucket':'storage_sata','rank':20})


def test_authored_out_of_range_exception_still_requires_exact_asin_link():
    reason={'kind':'playbook_requirement','cell':'AI High-end'}
    assert bestseller_candidate_allowed(asin='B000000003',linked_asin='B000000003',
        rank=87,rank_current=True,range_reason=reason)
    assert not bestseller_candidate_allowed(asin='B000000003',linked_asin=None,
        rank=87,rank_current=True,range_reason=reason)


def test_authored_retailer_listing_admission_requires_matching_role_and_captured_listing():
    pin={'role':'motherboard','reason':'Gaming: required MSI B850 board; retailer capture'}
    source={'listing_id':'retailer-listing-1','observed_at':'2026-12-05T08:00:00Z',
        'url':'https://retailer.example/msi-b850','item_gbp':'159.99'}
    assert authored_requirement_candidate_allowed(slot_role='motherboard',
        listing_url=source['url'],range_pin=pin,requirement_source=source)
    assert not authored_requirement_candidate_allowed(slot_role='gpu',listing_url=source['url'],
        range_pin=pin,requirement_source=source)
    assert not authored_requirement_candidate_allowed(slot_role='motherboard',
        listing_url='https://retailer.example/other-product',range_pin=pin,requirement_source=source)
    assert not authored_requirement_candidate_allowed(slot_role='motherboard',
        listing_url=source['url'],range_pin=pin,requirement_source={**source,'item_gbp':'0'})


def test_demand_evidence_cache_key_distinguishes_parent_variant_ids():
    product={'asin':'B000000001','cpk':'CPK-1'}
    common=({'B000000001'},{'CPK-1'},('gaming',))
    first=_demand_evidence_cache_key([{**product,'variant_id':11}],*common)
    second=_demand_evidence_cache_key([{**product,'variant_id':22}],*common)
    assert first!=second


def test_demand_snapshot_query_reads_only_latest_observation_per_asin():
    from sqlalchemy.dialects import postgresql
    from app.models.amazon_bestseller_observation import AmazonBestsellerObservation

    now = datetime(2026, 12, 4, 4, 0, tzinfo=timezone.utc)
    statement = _latest_amazon_bestseller_snapshot_query(
        AmazonBestsellerObservation, {'B000000001', 'B000000002'}, now
    )
    sql = str(statement.compile(dialect=postgresql.dialect()))

    assert 'DISTINCT ON (amazon_bestseller_observations.asin)' in sql
    assert 'amazon_bestseller_observations.captured_at DESC' in sql
    assert 'amazon_bestseller_observations.id DESC' in sql
    assert 'amazon_bestseller_observations.captured_at >=' in sql
    assert 'amazon_bestseller_observations.captured_at <=' in sql


def test_midrange_price_pool_counts_distinct_cpk_products_once():
    first=candidate(1,100);duplicate=candidate(2,100);middle=candidate(3,200);high=candidate(4,1000)
    first.update(cpk='CPK-1',asin='B000000001')
    duplicate.update(cpk='CPK-1',asin='B000000002')
    middle.update(cpk='CPK-2',asin='B000000003')
    high.update(cpk='CPK-3',asin='B000000004')
    chosen=tier_order([first,duplicate,middle,high],'cpu','Mid-range','Ryzen 5','gaming',None)
    assert chosen[0]['variant_id']==3
    assert chosen[0]['_selection_trace']['eligible_candidate_count']==3
    assert chosen[0]['_selection_trace']['eligible_price_median_gbp']=='200.00'


def test_mid_range_accepts_fresh_exact_stored_offer_when_catalogue_snapshot_is_stale():
    row=candidate(32261,143.99,role='motherboard',fresh=False)
    row.update(source_price_verified=False,listing_price_gbp='143.99')
    row['source_observation']={
        'fresh':False,'active_listing':True,'stock_status':'available',
        'condition':'used','item_gbp':'143.99','commercial_capture_verified':True,
    }
    row['suggested_supplier_offer']={
        'url':'https://www.overclockers.co.uk/msi-b850-gaming-plus-wifi6e.html',
        'observed_at':datetime.now(timezone.utc).isoformat(),
        'match_basis':'exact_cpk_and_product','commercial_capture_verified':True,
        'condition':'new','listing_type':'buy_it_now','stock_status':'available',
        'stock_evidence':'https://schema.org/InStock','item_gbp':'160.00',
        'delivery_gbp':'7.99','postage_verified':True,
    }

    chosen=tier_order([row],'motherboard','Mid-range','MSI B850 Gaming Plus','gaming',None)

    assert chosen
    assert chosen[0]['variant_id']==32261


def test_stored_offer_freshness_requires_current_timestamp_and_stock_evidence():
    now=datetime.now(timezone.utc)
    row=candidate(32261,143.99,role='motherboard',fresh=False)
    row['source_observation']={'fresh':False,'active_listing':False,'condition':'used'}
    offer={
        'url':'https://www.overclockers.co.uk/msi-b850-gaming-plus-wifi6e.html',
        'observed_at':now.isoformat(),'match_basis':'exact_cpk_and_product',
        'commercial_capture_verified':True,'condition':'new','listing_type':'buy_it_now',
        'stock_status':'available','stock_evidence':'https://schema.org/InStock',
        'item_gbp':'160.00','delivery_gbp':'7.99','postage_verified':True,
    }
    row['suggested_supplier_offer']=offer

    assert _has_current_supplier(row)
    row['suggested_supplier_offer']={**offer,'match_basis':'exact_product_identity'}
    assert _has_current_supplier(row)

    for update in (
        {'observed_at':(now-timedelta(hours=25)).isoformat()},
        {'observed_at':now.replace(tzinfo=None).isoformat()},
        {'stock_evidence':None},
        {'match_basis':'title_similarity'},
        {'condition':'used'},
        {'commercial_capture_verified':False},
    ):
        row['suggested_supplier_offer']={**offer,**update}
        assert not _has_current_supplier(row), update
