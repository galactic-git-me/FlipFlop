from app.services.playbook_selection import (
    _demand_tie_key, bestseller_candidate_allowed, segment_topics, tier_order,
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


def test_budget_uses_lowest_verified_landed_price_and_skips_stale_cheapest():
    rows=[candidate(1,100,fresh=False),candidate(2,125),candidate(3,140)]
    chosen=tier_order(rows,'cpu','Budget','AMD Ryzen 5 9600X','gaming',None)
    assert chosen[0]['variant_id']==2
    assert chosen[0]['_selection_trace']['rule'].startswith('lowest verified landed cost')
    assert chosen[0]['_selection_trace']['eligible_candidate_count']==2


def test_mid_range_selects_the_median_verified_price():
    rows=[candidate(1,100),candidate(2,200),candidate(3,900)]
    chosen=tier_order(rows,'cpu','Mid-range','AMD Ryzen 5 9600X','gaming',None)
    assert chosen[0]['variant_id']==2
    assert chosen[0]['_selection_trace']['eligible_price_median_gbp']=='200.00'


def test_high_end_requires_same_source_performance_evidence():
    rows=[candidate(1,300,score=100),candidate(2,500,score=150),
        candidate(3,700,score=999,source='different-source')]
    chosen=tier_order(rows,'cpu','High-end','AMD Ryzen 5 9600X','gaming',
        {'metric':'overall_score','benchmark_source':'benchmark-a'})
    assert [row['variant_id'] for row in chosen]==[2,1]
    assert chosen[0]['_selection_trace']['performance_metric']=='overall_score'


def test_high_end_returns_no_choice_when_benchmark_source_is_missing():
    assert tier_order([candidate(1,300,score=100)],'gpu','High-end','RTX 5060 Ti 16GB','gaming',{})==[]


def test_demand_tie_key_keeps_missing_distinct_from_measured_zero():
    measured=candidate(1,100,sold=0)
    missing=candidate(2,100,sold=None)
    assert _demand_tie_key(measured)<_demand_tie_key(missing)


def test_segment_topics_reflect_authored_workload_without_sku_claims():
    assert 'market_tier' in segment_topics({'segment':'Gaming','use':'1440p esports'})
    assert 'ai_builds' in segment_topics({'segment':'AI Workstation','use':'local LLM inference'})


def test_bestseller_admission_requires_exact_asin_and_current_top_twenty_rank():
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
