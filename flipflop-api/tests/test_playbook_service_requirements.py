from app.services.playbook_service import (assemble_components, required_parts,
    unmodelled_required_components, withhold_incomplete_bom_prices,
    _candidate_source_prices, _plausible_role_candidate)


def _candidate_title(role):
    return {'cpu':'AMD Ryzen 5 5600G Processor', 'motherboard':'MSI B550M motherboard AM4',
        'ram':'DDR4 32GB RAM memory kit', 'gpu':'NVIDIA GeForce RTX 4060 Graphics Card',
        'storage':'1TB NVMe SSD', 'psu':'650W ATX PC power supply',
        'cooling':'CPU air cooler', 'case':'ATX mid-tower PC case'}.get(role,role)


def test_non_compute_upsells_require_a_measured_improvement_and_preserve_memory_contract():
    from app.services.playbook_service import _upgrade_quality_verified,_distinct_storage_devices
    base={'title':'64GB DDR5 ECC RDIMM RAM','engineering':{'reviewed':True,'ram_type':'ddr5'}}
    assert not _upgrade_quality_verified('ram',base,{**base,'title':'32GB DDR5 ECC RDIMM RAM'})
    assert not _upgrade_quality_verified('ram',base,{**base,'title':'128GB DDR5 non-ECC UDIMM RAM'})
    assert not _upgrade_quality_verified('ram',base,{**base,'title':'128GB DDR4 ECC RDIMM RAM',
        'engineering':{'reviewed':True,'ram_type':'ddr4'}})
    assert _upgrade_quality_verified('ram',base,{**base,'title':'128GB DDR5 ECC RDIMM RAM'})
    storage={'title':'2TB NVMe SSD','engineering':{'reviewed':True,'storage_interface':'nvme'}}
    assert not _upgrade_quality_verified('storage',storage,{**storage,'title':'1TB NVMe SSD'})
    assert _upgrade_quality_verified('storage',storage,{**storage,'title':'4TB NVMe SSD'})
    assert not _upgrade_quality_verified('storage',storage,{'title':'4TB SATA SSD',
        'engineering':{'reviewed':True,'storage_interface':'sata'}})
    assert not _upgrade_quality_verified('psu',{'engineering':{'reviewed':True,'wattage':850}},
        {'engineering':{'reviewed':True,'wattage':750}})
    assert _upgrade_quality_verified('psu',{'engineering':{'reviewed':True,'wattage':750}},
        {'engineering':{'reviewed':True,'wattage':850}})
    assert not _upgrade_quality_verified('cooling',{'engineering':{'reviewed':True}},
        {'engineering':{'reviewed':True}})
    assert not _distinct_storage_devices({'storage':{'listing_id':1},'storage_secondary':{'listing_id':1}})
    assert _distinct_storage_devices({'storage':{'listing_id':1},'storage_secondary':{'listing_id':2}})


def test_publication_rechecks_benefit_instead_of_trusting_a_quality_flag(monkeypatch):
    from app.services import playbook_service as service
    monkeypatch.setattr(service,'_supplier_fact_is_approvable',lambda *_:True)
    base={'role':'ram','title':'64GB DDR5 RAM','listing_price_gbp':'100',
        'engineering':{'reviewed':True,'ram_type':'ddr5'}}
    target={**base,'title':'32GB DDR5 RAM','listing_price_gbp':'200','catalogue_approved':True,
        'slot_id':1,'variant_id':2,'listing_id':3}
    upgrade={'role':'ram','component':target,'quality_verified':True,'compatibility_verified':True}
    offer={'components':[base],'upsells':[upgrade]}
    assert service._publication_upgrade_rows(offer)==[]
    target['title']='128GB DDR5 RAM'
    assert len(service._publication_upgrade_rows(offer))==1


def test_authored_cpu_listing_titles_allow_trademarks_and_processor_word_without_allowing_accessories():
    assert _plausible_role_candidate('cpu','AMD RYZEN™ 7 9850X3D')
    assert _plausible_role_candidate('cpu','AMD Ryzen® Threadripper PRO 7975WX Processor')
    assert _plausible_role_candidate('cpu','Intel Core Ultra 5 Processor 250K Plus, LGA1851 Socket')
    assert not _plausible_role_candidate('cpu','AMD RYZEN™ 7 9850X3D clamshell packaging holder')
    assert not _plausible_role_candidate('cpu','Intel Core Ultra 5 Processor 250K Plus socket protector')


def test_benchmark_substitution_cannot_remove_required_integrated_graphics():
    definition={'components':{'cpu':'AMD Ryzen 5 5600G','gpu':'Radeon Vega integrated'}}
    baseline={'cpu':{'metric':'overall_score','overall_score':100,'benchmark_source':'test'}}
    candidate={'role':'cpu','title':'Intel Core i7-11700F Desktop Processor','variant_id':1,'listing_id':1,
        'listing_price_gbp':'100','performance_evidence':{'benchmark_source':'test','confidence_score':1,'overall_score':200}}
    selected,_=assemble_components(definition,[candidate],performance_baselines=baseline)
    assert 'cpu' not in selected
    candidate={**candidate,'title':'Intel Core i7-11700 Desktop Processor',
        'engineering':{'reviewed':True,'integrated_graphics':True}}
    selected,_=assemble_components(definition,[candidate],performance_baselines=baseline)
    # Integrated graphics does not make a different socket compatible with
    # the authored Ryzen 5 5600G platform.
    assert 'cpu' not in selected


def test_proart_z890_creator_facts_verify_core_fit_and_builtin_wireless():
    from app.services.playbook_component_facts import manufacturer_facts, resolve_primary_engineering
    from app.services.playbook_planning_checks import wireless_extra_required
    title='ASUS ProArt Z890-CREATOR WIFI LGA1851 ATX Motherboard'
    facts=manufacturer_facts('motherboard',title)
    verified=resolve_primary_engineering({'role':'motherboard','title':title,'engineering':{}})
    assert verified['socket']=='lga1851'
    assert verified['ram_type']=='ddr5'
    assert verified['form_factor']=='atx'
    assert facts['wifi'] is True and facts['bluetooth'] is True
    assert wireless_extra_required({'title':title,'planning_engineering':facts})==[]


def test_tuf_z890_plus_facts_correct_bad_two_slot_capture_and_builtin_wireless():
    from app.services.playbook_component_facts import manufacturer_facts, resolve_primary_engineering
    from app.services.playbook_planning_checks import wireless_extra_required
    title='ASUS TUF GAMING Z890-PLUS WIFI Intel ATX motherboard'
    facts=manufacturer_facts('motherboard',title)
    verified=resolve_primary_engineering({'role':'motherboard','title':title,
        'engineering':{'reviewed':True,'ram_slots':2,'source_url':'captured-retailer-title',
                       'reviewed_by':'automation:exact-source-rule'}})
    assert verified['ram_slots']==4
    assert facts['wifi'] is True and facts['bluetooth'] is True
    assert wireless_extra_required({'title':title,'planning_engineering':facts})==[]


def test_rog_crosshair_x870e_hero_fact_avoids_unneeded_wireless_extra():
    from app.services.playbook_component_facts import manufacturer_facts, resolve_primary_engineering
    from app.services.playbook_planning_checks import wireless_extra_required
    title='ASUS ROG Crosshair X870E Hero AMD ATX motherboard'
    facts=manufacturer_facts('motherboard',title)
    verified=resolve_primary_engineering({'role':'motherboard','title':title,'engineering':{}})
    assert (verified['socket'],verified['ram_type'],verified['ram_slots'],verified['form_factor'])==('am5','ddr5',4,'atx')
    assert wireless_extra_required({'title':title,'planning_engineering':facts})==[]


def test_gpu_case_clearance_does_not_veto_playbook_while_gpu_identity_stays_source_backed():
    from app.services.playbook_component_facts import manufacturer_facts, resolve_primary_engineering
    from app.services.compatibility_llm_review import compatibility_review_input, _deterministic_pair_verdict
    cases=[
        ('ASUS Prime GeForce RTX 5060 Ti 16GB GDDR7 OC Edition Graphics Card (PCIe 5.0)',304,
         'https://www.asus.com/motherboards-components/graphics-cards/prime/prime-rtx5060ti-o16g/techspec/'),
        ('MSI GeForce RTX 5050 8G SHADOW 2X OC Graphics Card',197,
         'https://storage-asset.msi.com/datasheet/vga/uk/GeForce-RTX-5050-8G-SHADOW-2X-OC.pdf'),
        ('Gigabyte Radeon RX 9070 XT GAMING OC 16G Graphics Card',288,
         'https://www.gigabyte.com/Graphics-Card/GV-R9070XTGAMING-OC-16GD/sp'),
        ('PowerColor Radeon AI PRO R9700 32GB GDDR6 Graphics Card',266.7,
         'https://www.powercolor.com/product-detail258.htm'),
        ('XFX Swift AMD Radeon RX 9070 16GB OC Triple Fan Gaming Graphics Card White',325,
         'https://www.xfxforce.com/shop/xfx-swift-amd-radeon-rx-9070-oc-white-triple-fan-gaming-edition'),
        ('Sapphire PULSE AMD Radeon RX 9060 XT Gaming OC 16GB Graphics Card',240,
         'https://www.sapphiretech.com/en/consumer/pulse-radeon-rx-9060-xt-16g-gddr6'),
    ]
    for title,length,source in cases:
        facts=manufacturer_facts('gpu',title)
        verified=resolve_primary_engineering({'role':'gpu','title':title,'engineering':{}})
        assert facts['source_url']==source
        assert verified['length_mm']==length
        case_title='Fractal Design Define 7 XL Black TG'
        case_facts=manufacturer_facts('case',case_title)
        assert case_facts['max_gpu_length_mm']==340
        if title.startswith('XFX'):
            assert facts['length_mm_is_estimate'] is True
            assert case_facts['max_gpu_length_mm']-verified['length_mm']==15
        offer={'components':[{'role':'gpu','title':title,'engineering':verified,
                    'planning_engineering':verified,'manufacturer_facts':facts},
                {'role':'case','title':case_title,'engineering':{},'planning_engineering':{},
                    'manufacturer_facts':case_facts}]}
        # Dimensions remain available for workshop/customer fit guidance, but
        # Playbook publication does not hard-reject this GPU based on case size.
        pairs={row['pair']:row['evidence'] for row in compatibility_review_input(offer)['required_pair_evidence']}
        assert 'gpu_case' not in pairs
        if title.startswith('XFX'):
            assert verified['length_mm']==325
            # Even an exact 320 mm case limit is guidance, not a Playbook veto.
            offer['components'][1]['manufacturer_facts']['max_gpu_length_mm']=320
            assert 'gpu_case' not in {row['pair'] for row in
                compatibility_review_input(offer)['required_pair_evidence']}
    assert manufacturer_facts('gpu','ASUS Prime GeForce RTX 5060 Ti 8GB GDDR7 OC Edition')=={}
    assert manufacturer_facts('gpu','Gigabyte GeForce RTX 5060 Ti WINDFORCE OC 16GB Graphics Card')=={}
    assert manufacturer_facts('gpu','Gigabyte GeForce RTX 5060 Ti WINDFORCE MAX OC 8GB Graphics Card')=={}
    assert manufacturer_facts('gpu','ASUS Dual GeForce RTX 5060 Ti 8GB Graphics Card')=={}
    assert manufacturer_facts('gpu','Gigabyte GeForce RTX 5060 WINDFORCE OC 8GB Graphics Card')['vram_gb']==8
    assert manufacturer_facts('gpu','ASUS Dual GeForce RTX 5060 8GB Graphics Card')['vram_gb']==8
    assert resolve_primary_engineering({'role':'gpu','title':cases[0][0],'engineering':{}})['gpu_power_connectors']=={'8pin':1}
    # Actual GPU-to-motherboard interface compatibility remains a publication check.
    assert _deterministic_pair_verdict('gpu_motherboard',{
        'gpu.gpu_interface':'PCIe 5.0','motherboard.gpu_interfaces':['PCIe']})=='compatible'
    corsair_title='CORSAIR 9000D RGB AIRFLOW Super Full-Tower PC Case CC-9011273-WW'
    corsair=manufacturer_facts('case',corsair_title)
    assert corsair['max_gpu_length_mm']==580
    assert corsair['supported_form_factors']==['itx','matx','atx','e-atx','ssi-eeb']
    offer={'components':[{'role':'gpu','title':cases[3][0],
                'manufacturer_facts':manufacturer_facts('gpu',cases[3][0])},
            {'role':'case','title':corsair_title,'manufacturer_facts':corsair}]}
    assert 'gpu_case' not in {row['pair'] for row in compatibility_review_input(offer)['required_pair_evidence']}


def test_cached_gpu_size_conflict_no_longer_blocks_playbook_publication():
    from app.services.compatibility_llm_review import validate_compatibility_review

    offer={'components':[
        {'role':'gpu','title':'Example PCIe GPU','planning_engineering':{
            'reviewed':True,'gpu_interface':'PCIe 5.0','length_mm':350}},
        {'role':'motherboard','title':'Example ATX motherboard','planning_engineering':{
            'reviewed':True,'socket':'am5','form_factor':'atx','gpu_interfaces':['pcie']}},
        {'role':'case','title':'Example compact case','planning_engineering':{
            'reviewed':True,'supported_form_factors':['atx'],'max_gpu_length_mm':250}},
    ]}
    stale_review={'status':'incompatible','checks':[
        {'pair':'gpu_case','verdict':'incompatible','evidence':['gpu.length_mm','case.max_gpu_length_mm']},
        {'pair':'gpu_motherboard','verdict':'compatible','evidence':[]},
        {'pair':'motherboard_case','verdict':'compatible','evidence':[]},
    ]}
    reviewed=validate_compatibility_review(offer,stale_review)
    assert reviewed['status']=='compatible'
    assert {row['pair'] for row in reviewed['checks']}=={'gpu_motherboard','motherboard_case'}


def test_ram_assembly_prefers_smallest_authored_capacity_before_stock_priority():
    from app.services.playbook_service import assemble_components
    from datetime import datetime, timezone
    observed=datetime.now(timezone.utc).isoformat()
    candidates=[
        {'role':'ram','variant_id':1,'title':'Kingston DDR5 32GB (2x16GB) Desktop Memory Kit',
         'listing_price_gbp':'100','source_observation':{'stock_status':'unknown','observed_at':observed}},
        {'role':'ram','variant_id':2,'title':'Kingston DDR5 128GB (4x32GB) Desktop Memory Kit',
         'listing_price_gbp':'1000','source_observation':{'stock_status':'available','observed_at':observed}},
    ]
    definition={'components':{'ram':'32GB DDR5','cpu':'','motherboard':'','gpu':'integrated',
        'storage':'1TB NVMe SSD','psu':'650W','cooling':'CPU air cooler','case':'ATX PC case','os':''}}
    selected,_=assemble_components(definition,candidates)
    assert selected['ram']['title']=='Kingston DDR5 32GB (2x16GB) Desktop Memory Kit'


def test_playbook_benchmark_uses_labelled_overall_score_when_workload_metric_is_missing():
    from types import SimpleNamespace
    from app.services.playbook_service import _performance_context
    definition={'segment':'AI workstation','use':'Local AI','components':{
        'cpu':'AMD Ryzen 9 9950X','gpu':'NVIDIA GeForce RTX 5090 32GB'}}
    rows={
        ('cpu','amd_ryzen_9_9950x'):SimpleNamespace(model='AMD Ryzen 9 9950X',overall_score=65000,
            gaming_score=None,workstation_score=None,benchmark_source='passmark',confidence_score=.9,source_url='https://example.test/cpu'),
        ('gpu','nvidia_geforce_rtx_5090'):SimpleNamespace(model='NVIDIA GeForce RTX 5090',overall_score=28000,
            gaming_score=None,workstation_score=None,benchmark_source='passmark',confidence_score=.9,source_url='https://example.test/gpu'),
    }
    context=_performance_context(definition,rows)
    assert context['cpu']['metric']=='overall_score'
    assert context['cpu']['requested_metric']=='workstation_score'
    assert context['cpu']['workload_specific_metric_available'] is False
    assert context['gpu']['metric']=='overall_score'
    assert context['gpu']['requested_metric']=='workstation_score'
    assert context['gpu']['workload_specific_metric_available'] is False
    selected,_=assemble_components(definition,[{'role':'gpu','title':'NVIDIA GeForce RTX 6000 Ada 48GB Graphics Card',
        'variant_id':7,'listing_id':7,'listing_price_gbp':'1000','performance_evidence':{
            'benchmark_source':'passmark','confidence_score':.9,'overall_score':29000}}],
        performance_baselines=context)
    assert selected['gpu']['variant_id']==7


def test_draft_delivery_exposes_proposed_workshop_allowance_and_failed_fast_deadline():
    from types import SimpleNamespace
    from app.services.playbook_service import estimate_delivery_products
    roles=('cpu','motherboard','ram','storage','psu','cooling','case')
    parts={role:{'role':role,'slot_id':index,'variant_id':index,'case_catalogue_id':20 if role=='case' else None,
        'listing_price_gbp':'100.00','supplier_postage_gbp':'0.00','landed_gbp':'100.00',
        'source_observation':{'fresh':True,'active_listing':True,'stock_status':'available','delivery_working_days':7}}
        for index,role in enumerate(roles,1)}
    settings=SimpleNamespace(opportunity_delivery_fallback_gbp=10,speedy_curated_custom_days=7,
        standard_curated_custom_days=14,flexible_curated_custom_days=28,speedy_delivery_price_gbp=40)
    modes=estimate_delivery_products(parts,{'id':'TEST','tier':'Budget','components':{'gpu':'Integrated'}},
        SimpleNamespace(profit_strategy={}, pricing_model={}),settings)
    assert modes['fast_track']['recommended_price_gbp'] is None
    assert modes['fast_track']['expected_delivery_working_days']==9
    assert modes['fast_track']['maximum_delivery_working_days']==7
    standard=modes['standard']
    assert standard['supplier_arrival_working_days']==7
    assert standard['workshop_working_days']==1
    assert standard['courier_working_days']==2
    assert standard['expected_delivery_working_days']==10
    assert standard['maximum_delivery_working_days']==14
    assert standard['workshop_wait_working_days'] is None
    assert standard['timing_basis']=='proposed_from_delivery_target'


def test_high_end_uses_cost_fallback_without_p75_and_blocks_when_p75_is_below_floor():
    from types import SimpleNamespace
    from decimal import Decimal
    from unittest.mock import patch
    from app.services.playbook_service import estimate_delivery_products
    roles=('cpu','motherboard','ram','storage','gpu','psu','cooling','case')
    parts={role:{'role':role,'slot_id':index,'variant_id':index,'case_catalogue_id':20 if role=='case' else None,
        'listing_price_gbp':'100.00','supplier_postage_gbp':'0.00','landed_gbp':'100.00',
        'source_observation':{'fresh':True,'active_listing':True,'stock_status':'available','delivery_working_days':0}}
        for index,role in enumerate(roles,1)}
    settings=SimpleNamespace(opportunity_delivery_fallback_gbp=10,speedy_curated_custom_days=7,
        standard_curated_custom_days=14,flexible_curated_custom_days=28,speedy_delivery_price_gbp=40)
    parent=SimpleNamespace(profit_strategy={},pricing_model={})
    definition={'id':'HIGH','tier':'High-end','components':{role:role for role in roles}}
    from app.schemas.commercial_quote import CellCommercialPolicy
    from tests.test_playbook_commercial_quote import policy_data
    raw=policy_data()
    for mode in raw['modes'].values():
        mode['costs']={key:'0' for key in mode['costs']}
        mode['minimum_contribution_gbp']='60'
        mode['minimum_margin_fraction']='0.10'
    for mode in raw['modes'].values():
        mode['maximum_delivery_working_days']=30
    raw['market'].update(sold_p75_gbp=None,minimum_sold_sample_size=None,cap_method=None,sold_sample_size=3)
    no_p75=CellCommercialPolicy.model_validate(raw)
    with patch('app.services.playbook_service.automatic_policy',return_value=no_p75), \
         patch('app.services.playbook_service.component_delivery_eligibility',return_value={key:True for key in no_p75.modes}):
        affordable_fallback=estimate_delivery_products(parts,definition,parent,settings)
    assert Decimal(affordable_fallback['standard']['recommended_price_gbp']) > 0
    assert affordable_fallback['standard']['pricing_basis']=='full_cost_plus_approved_margin_fallback'
    assert 'No reviewed eight-sale complete-PC P75' in affordable_fallback['standard']['market_evidence_note']

    raw['market'].update(sold_p75_gbp='2000',minimum_sold_sample_size=8,
        cap_method='sold_p75_linear_interpolation',sold_sample_size=8)
    policy=CellCommercialPolicy.model_validate(raw)
    with patch('app.services.playbook_service.automatic_policy',return_value=policy), \
         patch('app.services.playbook_service.component_delivery_eligibility',return_value={key:True for key in policy.modes}):
        affordable=estimate_delivery_products(parts,definition,parent,settings)
    assert Decimal(affordable['standard']['recommended_price_gbp']) <= Decimal('2000')
    raw['market']['sold_p75_gbp']='100'
    too_low=CellCommercialPolicy.model_validate(raw)
    with patch('app.services.playbook_service.automatic_policy',return_value=too_low), \
         patch('app.services.playbook_service.component_delivery_eligibility',return_value={key:True for key in too_low.modes}):
        blocked=estimate_delivery_products(parts,definition,parent,settings)
    assert blocked['standard']['recommended_price_gbp'] is None
    assert 'revise the build or leave unpublished' in blocked['standard']['reason']


def test_compatible_assembly_backtracks_from_incompatible_first_board_and_respects_review():
    definition={'components':{'gpu':'Integrated'}}
    candidates=[{'role':role,'title':_candidate_title(role),'variant_id':index,'listing_id':100+index,
        'listing_price_gbp':'10.00','engineering':{'reviewed':True}}
        for index,role in enumerate(('cpu','motherboard','ram','storage','psu','cooling','case'),1)]
    candidates[1]['engineering']['ram_slots']=1
    candidates[2]['engineering']['ram_modules']=2
    alternative={**candidates[1],'variant_id':90,'listing_id':190,
        'listing_price_gbp':'11.00','engineering':{'reviewed':True,'ram_slots':4}}
    def fit(parts,complete):
        if 'ram' not in parts or 'motherboard' not in parts:return True
        return parts['ram']['engineering']['ram_modules']<=parts['motherboard']['engineering']['ram_slots']
    greedy,_=assemble_components(definition,[*candidates,alternative])
    assert greedy['motherboard']['variant_id']==2
    chosen,blockers=assemble_components(definition,[*candidates,alternative],fit_check=fit)
    assert not blockers
    assert chosen['motherboard']['variant_id']==90
    unreviewed={**alternative,'engineering':{'reviewed':False,'ram_slots':4}}
    chosen,blockers=assemble_components(definition,[*candidates,unreviewed],fit_check=fit)
    assert chosen['motherboard']['variant_id']==2
    assert any('No fully verified compatible' in item for item in blockers)
    _,blockers=assemble_components(definition,[*candidates,alternative],fit_check=fit,search_limit=1)
    assert any('bounded search limit' in item for item in blockers)


def test_assembly_prefers_exact_supplier_offer_with_fresh_stock_postage_and_short_eta():
    from datetime import datetime, timezone
    definition={'components':{'cpu':'AMD Ryzen 5 5600G','gpu':'Integrated'}}
    captured_at=datetime.now(timezone.utc).isoformat()
    candidates=[]
    for role in ('motherboard','ram','storage','psu','cooling','case'):
        candidates.append({'role':role,'title':_candidate_title(role),'variant_id':len(candidates)+1,
            'listing_id':len(candidates)+100,'listing_price_gbp':'10.00'})
    exact='AMD Ryzen 5 5600G Processor'
    candidates.extend([
        {'role':'cpu','title':exact,'variant_id':80,'listing_id':180,'listing_price_gbp':'89.00',
         'source_price_verified':True,'rank':1,'source_observation':{'fresh':True,'commercial_capture_verified':True,
            'active_listing':True,'stock_status':'unknown','delivery_working_days':7,'postage_verified':False,
            'condition':'new','observed_at':captured_at},'price_observed_at':captured_at},
        {'role':'cpu','title':exact,'variant_id':81,'listing_id':181,'listing_price_gbp':'94.00',
         'source_price_verified':True,'rank':8,'source_observation':{'fresh':True,'commercial_capture_verified':True,
            'active_listing':True,'stock_status':'available','stock_evidence':'In stock','delivery_working_days':1,
            'postage_verified':True,'condition':'new','observed_at':captured_at},'price_observed_at':captured_at},
    ])

    parts,blockers=assemble_components(definition,candidates)

    assert not blockers
    assert parts['cpu']['variant_id']==81


def test_multi_device_storage_requires_a_distinct_catalogue_variant_per_drive():
    definition={'components':{'storage':'4TB PCIe 4.0 NVMe SSD + 4TB project SSD'}}

    assert 'storage_secondary' in required_parts(definition)
    parts,blockers=assemble_components(definition,[])
    assert any('storage_secondary' in blocker and 'exact-ASIN current Amazon bestseller' in blocker for blocker in blockers)
    assert parts=={}


def test_multi_device_assembly_never_uses_one_listing_for_both_drives():
    definition={'components':{'storage':'4TB PCIe NVMe SSD + 4TB project SSD'}}
    candidates=[]
    for role in ('cpu','motherboard','ram','gpu','psu','cooling','case'):
        candidates.append({'role':role,'title':_candidate_title(role),'variant_id':len(candidates)+1,
            'listing_id':len(candidates)+100,'listing_price_gbp':'10.00'})
    candidates.extend([
        {'role':'storage','title':'4TB PCIe NVMe SSD','variant_id':20,'listing_id':120,'listing_price_gbp':'10.00'},
        {'role':'storage_secondary','title':'4TB SATA SSD','variant_id':21,'listing_id':120,'listing_price_gbp':'10.00'},
        {'role':'storage_secondary','title':'4TB SATA SSD','variant_id':22,'listing_id':122,'listing_price_gbp':'11.00'},
    ])

    parts,blockers=assemble_components(definition,candidates)

    assert not [blocker for blocker in blockers if 'storage' in blocker]
    assert parts['storage']['listing_id'] != parts['storage_secondary']['listing_id']
    assert parts['storage_secondary']['variant_id']==22


def test_pending_catalogue_candidates_are_admitted_only_for_the_exact_authored_requirement():
    from app.services.playbook_service import _pending_requirement_candidate_matches

    definition={'components':{'cpu':'Intel Core Ultra 7 270K Plus'}}
    exact={'role':'cpu','title':'Intel Core Ultra 7 270K Plus Desktop Processor',
        'draft_requirement_candidate':True,'catalogue_approved':False}
    wrong_model={**exact,'title':'AMD Ryzen Threadripper PRO 7975WX'}
    wrong_role={**exact,'role':'gpu'}
    unpinned={**exact,'draft_requirement_candidate':False}

    assert _pending_requirement_candidate_matches(exact,definition)
    assert not _pending_requirement_candidate_matches(wrong_model,definition)
    assert not _pending_requirement_candidate_matches(wrong_role,definition)
    assert not _pending_requirement_candidate_matches(unpinned,definition)


def test_led_strip_dc_adapter_cannot_be_selected_as_a_pc_power_supply():
    definition={'components':{'gpu':'Integrated'}}
    roles=('cpu','motherboard','ram','storage','psu','cooling','case')
    candidates=[{'role':role,'title':_candidate_title(role),'variant_id':index,'listing_id':100+index,
        'listing_price_gbp':'10.00'} for index,role in enumerate(roles,1)]
    bad_title=('12V 10A Power Supply, 120W DC Universal Regulated Switching Adapter '
        'Transformers for LED Strip Light, Probe Signal Lamp')
    candidates=[{**item,'title':bad_title} if item['role']=='psu' else item for item in candidates]

    parts,blockers=assemble_components(definition,candidates)

    assert 'psu' not in parts
    assert any('psu' in blocker and 'exact-ASIN current Amazon bestseller' in blocker for blocker in blockers)

    valid={'role':'psu','title':'850W ATX PC power supply','variant_id':20,'listing_id':120,
        'listing_price_gbp':'80.00'}
    parts,blockers=assemble_components(definition,[*candidates,valid])
    assert not blockers
    assert parts['psu']['variant_id']==20


def test_catalogue_role_links_must_contain_a_real_component_identity():
    invalid={
        'cpu':'15PCS Computer CPU Case Tray Packaging Clamshell Holder Protector',
        'gpu':'Gigabyte replacement fan bracket for graphics card',
        'motherboard':'B550M AM4 socket protector tray',
        'ram':'DDR4 RGB RAM heat spreader cover only',
        'storage':'NVMe M.2 heatsink cover only',
        'psu':'12V 10A DC adapter for LED strip light',
        'cooling':'Laptop cooling pad with four fans',
        'case':'Phone case protective cover',
    }
    valid={
        'cpu':'AMD Ryzensets 5 9600X Processor',
        'gpu':'ASRock AMD Radeon AI PRO R9700 Creator 32GB',
        'motherboard':'MSI B550M PRO-VDH WIFI Motherboard M-ATX AM4',
        'ram':'CORSAIR VENGEANCE DDR4 RAM 32GB (2x16GB) kit',
        'storage':'Crucial P310 2TB SSD M.2 NVMe',
        'psu':'CORSAIR RM850e Fully Modular ATX Power Supply',
        'cooling':'Thermalright Peerless Assassin 120 SE CPU Air Cooler',
        'case':'NZXT H5 Flow ATX Mid-Tower PC Case',
    }

    assert all(not _plausible_role_candidate(role,title) for role,title in invalid.items())
    assert all(_plausible_role_candidate(role,title) for role,title in valid.items())


def test_equal_or_better_gpu_performance_does_not_drop_authored_vram_requirement():
    definition={'components':{'gpu':'NVIDIA GeForce RTX 5090 32GB'}}
    candidate={'role':'gpu','title':'NVIDIA GeForce RTX 5090 24GB Graphics Card','variant_id':1,
        'listing_id':11,'listing_price_gbp':'1000','performance_evidence':{
            'benchmark_source':'passmark','confidence_score':0.9,'overall_score':50000}}

    parts,blockers=assemble_components(definition,[candidate],performance_baselines={'gpu':{
        'metric':'overall_score','benchmark_source':'passmark','confidence_score':0.9,
        'overall_score':40000}})

    assert 'gpu' not in parts
    assert any('gpu' in blocker for blocker in blockers)


def test_dual_boot_requires_both_catalogue_software_items():
    definition={'components':{'os':'Ubuntu 24.04 LTS + Windows 11 Pro dual-boot'}}

    assert required_parts(definition)[-2:]==('os','os_secondary')
    _,blockers=assemble_components(definition,[])
    assert any('os_secondary' in blocker and 'exact-ASIN current Amazon bestseller' in blocker for blocker in blockers)
    assert unmodelled_required_components(definition)==[]


def test_zero_cost_official_linux_download_completes_the_secondary_os_catalogue_slot():
    definition={'components':{'os':'Ubuntu 24.04 LTS + Windows 11 Pro dual-boot'}}
    candidates=[{'role':role,'title':_candidate_title(role),'variant_id':index,'listing_id':100+index,
        'listing_price_gbp':'10.00'} for index,role in enumerate(
            ('cpu','motherboard','ram','gpu','storage','case','psu','cooling'),1)]
    candidates.extend([
        {'role':'os','title':'Windows 11 Pro OEM','variant_id':10,'listing_id':20,
         'listing_price_gbp':'70.00','source_url':'https://gamers-outlet.net/windows-11-pro'},
        {'role':'os_secondary','title':'Ubuntu 24.04 LTS Desktop (official free download)',
         'variant_id':11,'listing_id':21,'listing_price_gbp':'0.00'},
    ])

    parts,blockers=assemble_components(definition,candidates)

    assert not blockers
    assert parts['os_secondary']['listing_price_gbp']=='0.00'
    assert parts['os_secondary']['listing_id']!=parts['os']['listing_id']


def test_only_verified_official_free_software_can_use_a_zero_cost_candidate_price():
    source={'fresh':True,'commercial_capture_verified':True,'item_gbp':'0.00',
        'delivery_gbp':'0.00','postage_verified':True,'evidence_kind':'official_free_software'}

    assert _candidate_source_prices(0,source)==(0,0,True)
    assert _candidate_source_prices(0,{**source,'evidence_kind':'supplier_listing'})==(None,None,False)


def test_linked_listing_price_is_estimate_only_until_a_fresh_supplier_capture_exists():
    from decimal import Decimal
    stale={'fresh':False,'commercial_capture_verified':False,'item_gbp':'89.99',
        'delivery_gbp':'0.00','postage_verified':False}
    previous_capture={'fresh':False,'commercial_capture_verified':True,'item_gbp':'139.99',
        'delivery_gbp':'0.00','postage_verified':False}
    current={'fresh':True,'commercial_capture_verified':True,'item_gbp':'91.49',
        'delivery_gbp':'0.00','postage_verified':False}

    assert _candidate_source_prices(74.99,None)==(Decimal('74.99'),None,False)
    assert _candidate_source_prices(74.99,stale)==(Decimal('74.99'),None,False)
    assert _candidate_source_prices(12999,previous_capture)==(Decimal('139.99'),None,False)
    assert _candidate_source_prices(74.99,current)==(Decimal('91.49'),None,True)


def test_fallback_price_uses_fifteen_percent_profit_on_total_cost():
    from decimal import Decimal
    from app.services.playbook_pricing_guidance import cost_plus_fifteen, economics

    price=cost_plus_fifteen(Decimal('100.00'))
    _,_,cost,profit=economics(Decimal('100.00'),price)
    _,_,previous_cost,previous_profit=economics(Decimal('100.00'),price-Decimal('0.01'))

    assert profit>=cost*Decimal('0.15')
    assert previous_profit<previous_cost*Decimal('0.15')


def test_official_free_software_preview_has_download_availability_not_supplier_stock():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from app.services.commercial_readiness import official_free_software_preview
    from app.services.commerce_pricing import Condition, FulfilmentMode, SupplierOffer, supplier_allowed

    listing=SimpleNamespace(id=7,external_id='playbook-free-software:ubuntu-24.04',
        price=0,status='active',url='https://releases.ubuntu.com/24.04/ubuntu-24.04.5.1-desktop-amd64.iso')
    source={'kind':'official_free_os_download','distribution':'Ubuntu','authored_release':'24.04',
        'download_url':listing.url,'available':True,'observed_at':datetime.now(timezone.utc).isoformat()}
    preview=official_free_software_preview(listing,source)

    assert preview['evidence_kind']=='official_free_software'
    assert preview['stock_status']=='available'
    assert 'no physical stock' in preview['stock_evidence'].lower()
    offer=SupplierOffer(supplier='Ubuntu',channel='software',condition=Condition.NEW,
        item_gbp=0,delivery_gbp=0,fees_gbp=0,risk_gbp=0,observed_at=preview['observed_at'],
        stock_confirmed=True,approved=True,delivery_working_days=0)
    assert all(supplier_allowed(mode,offer) for mode in FulfilmentMode)
    assert not supplier_allowed(FulfilmentMode.STANDARD,SupplierOffer(**{
        **offer.__dict__,'item_gbp':1}))
    assert official_free_software_preview(listing,{**source,'download_url':'https://evil.example/os.iso'}) is None


def test_official_ubuntu_offer_import_is_typed_as_software_not_retail_stock():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from app.services.commercial_readiness import official_free_software_preview
    from app.services.commercial_source_validation import ImportEntry, source_values

    index='https://releases.ubuntu.com/24.04/'
    download=index+'ubuntu-24.04.5.1-desktop-amd64.iso'
    listing=SimpleNamespace(id=7,external_id='playbook-free-software:ubuntu-24.04',
        price=0,status='active',url=index)
    preview=official_free_software_preview(listing,{'kind':'official_free_os_download',
        'distribution':'Ubuntu','authored_release':'24.04','index_url':index,
        'download_url':download,'available':True,'observed_at':datetime.now(timezone.utc).isoformat()})
    entry=ImportEntry(part_key='variant:11',observation_id=7,source_fingerprint=preview['fingerprint'],
        fees_gbp='0',risk_gbp='0',supplier_confidence='1',stock_confirmed=True)

    values=source_values(preview,entry)

    assert values['supplier']=='Ubuntu'
    assert values['channel']=='software'
    assert values['item_gbp']==0
    assert values['delivery_gbp']==0
    assert values['evidence_ref']==index


def test_curated_slots_resolve_dual_boot_to_exact_windows_edition_and_free_ubuntu():
    from app.services.curated_build_policy import curated_slots
    slots=[
        {'slot_id':1,'slot_type':'os','variants_by_tier':{'mid':[
            {'id':101,'title':'Windows 11 Home OEM','display_price':20},
            {'id':102,'title':'Windows 11 Pro OEM','display_price':30}]},'tier_names':{}},
        {'slot_id':2,'slot_type':'os_secondary','variants_by_tier':{'mid':[
            {'id':103,'title':'Ubuntu 24.04 LTS Desktop (official free download)','display_price':0}]},'tier_names':{}},
    ]
    definition={'components':{'os':'Ubuntu 24.04 LTS + Windows 11 Pro dual-boot'}}

    result=curated_slots(slots,definition)

    assert [slot['default_variant_id'] for slot in result]==[102,103]
    single_os=curated_slots(slots,{'components':{'os':'Windows 11 Home'}})
    assert [slot['default_variant_id'] for slot in single_os]==[101,None]


def test_optional_virtualized_software_does_not_count_as_a_physical_catalogue_item():
    definitions=[
        {'components':{'os':'Windows 11 Pro + WSL2'}},
        {'components':{'os':'Windows 11 Pro + Ubuntu VM'}},
        {'components':{'os':'Windows 11 Pro + Ubuntu option'}},
    ]

    assert all(unmodelled_required_components(definition)==[] for definition in definitions)


def test_incomplete_multi_part_bom_cannot_keep_single_part_prices_or_upsells():
    delivery={mode:{'available':True,'recommended_price_gbp':'100.00',
        'estimated_profit_gbp':'20.00','difference_from_standard_gbp':'0.00'}
        for mode in ('fast_track','standard','flexible')}
    missing=unmodelled_required_components({'components':{
        'storage':'4TB NVMe SSD + 4TB project SSD + 2TB cache SSD'}})

    result=withhold_incomplete_bom_prices(delivery,missing)

    assert all(not offer['available'] for offer in result.values())
    assert all(offer['recommended_price_gbp'] is None for offer in result.values())
    assert all(offer['estimated_profit_gbp'] is None for offer in result.values())
    assert all(offer['recommended_component_variant_ids']==[] for offer in result.values())

def test_case_default_is_stably_randomized_from_compatible_cases_and_preserves_saved_choice():
    definition={'id':'CASE-TEST','tier':'Budget','components':{
        'cpu':'AMD Ryzen 5 5600G','motherboard':'MSI B550 ATX AM4 DDR4 motherboard',
        'ram':'32GB DDR4 memory kit','gpu':'Integrated graphics','storage':'1TB NVMe SSD',
        'psu':'650W ATX power supply','cooling':'CPU air cooler','case':'customer-selected case'}}
    def sourced(variant,role,title,price,**extra):
        row={'role':role,'title':title,'variant_id':variant,'listing_id':1000+variant,
            'source_url':f'https://supplier.example/{variant}','listing_price_gbp':str(price),
            'source_price_verified':True,'catalogue_approved':True,
            'suggested_supplier_offer':{'fresh':True,'active_listing':True,'stock_status':'available',
                'condition':'new','item_gbp':str(price),'delivery_gbp':'0.00','postage_verified':True,
                'commercial_capture_verified':True},
            'source_observation':{'fresh':True,'active_listing':True,'stock_status':'available',
                'condition':'new','postage_verified':True,'delivery_gbp':'0.00'},**extra}
        return row
    rows=[
        sourced(1,'cpu','AMD Ryzen 5 5600G Processor',100,engineering={'reviewed':True,'socket':'am4','integrated_graphics':True}),
        sourced(2,'motherboard','MSI B550 ATX AM4 DDR4 motherboard',90,engineering={'reviewed':True,'socket':'am4','form_factor':'atx','ram_type':'ddr4'}),
        sourced(3,'ram','32GB DDR4 memory kit',40,engineering={'reviewed':True,'ram_type':'ddr4'}),
        sourced(4,'storage','1TB NVMe SSD',40),
        sourced(5,'psu','650W ATX power supply',55),
        sourced(6,'cooling','CPU air cooler',20),
        sourced(7,'case','Micro-ATX only case',35,case_catalogue_id=70,engineering={'supported_form_factors':['micro_atx']}),
        sourced(8,'case','ATX mid-tower case',50,case_catalogue_id=80,engineering={'supported_form_factors':['atx','micro_atx','mini_itx']}),
        sourced(9,'case','Second ATX mid-tower case',60,case_catalogue_id=90,engineering={'supported_form_factors':['atx','micro_atx','mini_itx']}),
    ]
    fit_case=lambda selected,case: selected['motherboard']['engineering']['form_factor'] in case['engineering']['supported_form_factors']
    first,_=assemble_components(definition,rows,fit_check=lambda *_:True,case_fit_check=fit_case)
    second,_=assemble_components(definition,rows,fit_check=lambda *_:True,case_fit_check=fit_case)
    assert first['case']['variant_id']==second['case']['variant_id']
    assert first['case']['variant_id'] in {8,9}
    assert first['case']['_selection_trace']['status']=='randomized_compatible_case'
    saved,_=assemble_components(definition,rows,fit_check=lambda *_:True,case_fit_check=fit_case,
        preferred_case_variant_id=9)
    assert saved['case']['variant_id']==9


def test_ram_plausibility_keeps_rdimm_workstation_kits_and_rejects_laptop_modules():
    from app.services.playbook_service import _plausible_role_candidate
    assert _plausible_role_candidate("ram", "256GB (8x32GB) DDR5 ECC RDIMM")
    assert _plausible_role_candidate("ram", "32GB DDR4 memory kit")
    assert not _plausible_role_candidate("ram", "16GB DDR5 SO-DIMM laptop memory")
    assert not _plausible_role_candidate("ram", "Intel Optane persistent memory 128GB")


def test_authored_pin_selects_the_exact_listing_over_a_cheaper_better_matching_candidate():
    from app.services.playbook_service import assemble_components
    from datetime import datetime, timezone
    observed=datetime.now(timezone.utc).isoformat()
    def ram(variant_id,listing_id,title,price):
        return {'role':'ram','variant_id':variant_id,'listing_id':listing_id,'title':title,'listing_price_gbp':price,
            'source_url':f'https://example.test/{listing_id}','source_price_verified':True,
            'suggested_supplier_offer':{'fresh':True,'active_listing':True,'stock_status':'available',
                'item_gbp':price,'delivery_gbp':'0','postage_verified':True,'observed_at':observed},
            'source_observation':{'stock_status':'available','observed_at':observed}}
    candidates=[ram(1,10,'Kingston DDR5 32GB (2x16GB) Desktop Memory Kit','100'),
                ram(2,20,'Lexar DDR5 32GB (2x16GB) Desktop Memory Kit','300')]
    definition={'components':{'ram':'32GB DDR5','cpu':'','motherboard':'','gpu':'integrated',
        'storage':'1TB NVMe SSD','psu':'650W','cooling':'CPU air cooler','case':'ATX PC case','os':''}}
    assert assemble_components(definition,candidates)[0]['ram']['listing_id']==10
    pinned=assemble_components({**definition,'pins':{'ram':20}},candidates)[0]['ram']
    assert pinned['listing_id']==20
    assert pinned['_selection_trace']['status']=='authored_pin'
    # A pin to a listing that is not an eligible candidate falls back to ranking.
    assert assemble_components({**definition,'pins':{'ram':999}},candidates)[0]['ram']['listing_id']==10
    # A pin is not honoured once the listing has no current supplier evidence.
    stale=[candidates[0],{**candidates[1],'suggested_supplier_offer':{'fresh':False,'stock_status':'unavailable'}}]
    assert assemble_components({**definition,'pins':{'ram':20}},stale)[0]['ram']['listing_id']==10


def test_authored_pin_with_only_a_used_offer_falls_back_to_a_new_alternative():
    from datetime import datetime, timezone
    from app.services.playbook_selection import _has_current_supplier
    from app.services.playbook_service import assemble_components
    observed=datetime.now(timezone.utc).isoformat()
    def psu(variant_id,listing_id,title,price,condition):
        return {'role':'psu','variant_id':variant_id,'listing_id':listing_id,'title':title,'listing_price_gbp':price,
            'source_url':f'https://example.test/{listing_id}','source_price_verified':True,
            'suggested_supplier_offer':{},
            'source_observation':{'fresh':True,'active_listing':True,'stock_status':'available',
                'condition':condition,'observed_at':observed}}
    pinned_used=psu(1,10,'Gigabyte UD750GM 750W 80 Plus Gold Fully Modular PSU','65','used')
    alternative=psu(2,20,'Corsair RM750e 750W 80 Plus Gold Fully Modular PSU','95','new')
    assert not _has_current_supplier(pinned_used)
    assert _has_current_supplier(alternative)
    definition={'components':{'psu':'Gigabyte UD750GM 750W','ram':'','cpu':'','motherboard':'','gpu':'integrated',
        'storage':'1TB NVMe SSD','cooling':'CPU air cooler','case':'ATX PC case','os':''},'pins':{'psu':10}}
    chosen=assemble_components(definition,[pinned_used,alternative])[0]['psu']
    assert chosen['listing_id']==20
    # A new-condition pin keeps its owner-selected place.
    pinned_new={**pinned_used,'source_observation':{**pinned_used['source_observation'],'condition':'new'}}
    assert assemble_components(definition,[pinned_new,alternative])[0]['psu']['listing_id']==10


def test_pinned_motherboard_never_overrides_the_selected_cpu_socket():
    from datetime import datetime, timezone
    from app.services.playbook_service import assemble_components
    observed=datetime.now(timezone.utc).isoformat()
    def part(role,variant_id,listing_id,title,price):
        return {'role':role,'variant_id':variant_id,'listing_id':listing_id,'title':title,'listing_price_gbp':price,
            'source_url':f'https://example.test/{listing_id}','source_price_verified':True,'suggested_supplier_offer':{},
            'source_observation':{'fresh':True,'active_listing':True,'stock_status':'available',
                'condition':'new','observed_at':observed}}
    cpu=part('cpu',1,1,'AMD Ryzen 7 9800X3D AM5 Processor','400')
    intel_board=part('motherboard',2,2,'ASUS TUF Z890-PLUS WIFI LGA1851 ATX Motherboard','250')
    am5_board=part('motherboard',3,3,'ASUS TUF GAMING B650-PLUS AM5 ATX Motherboard','180')
    definition={'components':{'cpu':'AMD Ryzen 7 9800X3D','motherboard':'ASUS TUF Z890-PLUS WIFI','ram':'','gpu':'',
        'storage':'1TB NVMe SSD','cooling':'','psu':'','case':'','os':''},'pins':{'motherboard':2}}
    chosen=assemble_components(definition,[cpu,intel_board,am5_board])[0]
    assert chosen['cpu']['listing_id']==1
    assert chosen['motherboard']['listing_id']==3


def test_board_socket_is_read_from_the_chipset_when_the_title_names_none():
    from app.services.playbook_service import _planning_socket
    def board(title):
        return {'role':'motherboard','title':title}
    assert _planning_socket(board('ASUS ProArt Z890-CREATOR WIFI, Intel ATX Motherboard'))=='lga1851'
    assert _planning_socket(board('MSI PRO B760-P WIFI DDR5 ATX Motherboard'))=='lga1700'
    assert _planning_socket(board('GIGABYTE B650 AORUS ELITE AX ATX Motherboard'))=='am5'
    assert _planning_socket(board('ASUS TUF GAMING X870-PLUS WIFI'))=='am5'


def test_ram_generation_falls_back_to_board_facts_when_pinned_ram_is_unavailable():
    from datetime import datetime, timezone
    from app.services.playbook_service import assemble_components
    observed=datetime.now(timezone.utc).isoformat()
    def part(role, variant, listing, title, price, **facts):
        return {'role':role,'variant_id':variant,'listing_id':listing,'title':title,
            'listing_price_gbp':price,'source_url':f'https://example.test/{listing}',
            'source_price_verified':True,'catalogue_approved':True,**facts,
            'suggested_supplier_offer':{'fresh':True,'active_listing':True,
                'stock_status':'available','condition':'new','item_gbp':price,
                'delivery_gbp':'0','postage_verified':True,'observed_at':observed},
            'source_observation':{'fresh':True,'active_listing':True,
                'stock_status':'available','condition':'new','observed_at':observed}}
    definition={'tier':'Budget','components':{'cpu':'AMD Ryzen 5 5600G',
        'motherboard':'','ram':'32GB DDR4-3200','gpu':'integrated','storage':'1TB NVMe SSD',
        'psu':'650W','cooling':'CPU air cooler','case':'ATX case','os':''},
        'pins':{'ram':999}}
    cpu=part('cpu',1,1,'AMD Ryzen 5 5600G Processor','100',
        engineering={'reviewed':True,'socket':'am4','integrated_graphics':True})
    board=part('motherboard',2,2,'MSI B550M PRO-VDH WIFI AM4 Motherboard','90',
        engineering={'reviewed':True,'socket':'am4','ram_type':'DDR4'})
    ram4=part('ram',3,3,'32GB (2x16GB) DDR4-3200MHz Desktop Memory Kit','40',
        engineering={'reviewed':True,'ram_type':'ddr4'})
    ram5=part('ram',4,4,'32GB (2x16GB) DDR5-6400MHz Desktop Memory Kit','40',
        engineering={'reviewed':True,'ram_type':'ddr5'})
    selected,_=assemble_components(definition,[cpu,board,ram4,ram5])
    assert selected['ram']['listing_id']==3
    assert selected['ram']['_selection_trace']['status']=='ranked'

    definition={'tier':'Budget','components':{**definition['components'],
        'motherboard':'','ram':'64GB DDR5-6400'},'pins':{'ram':999}}
    board=part('motherboard',5,5,'MSI PRO Z890-A WIFI Intel Motherboard','200',
        engineering={'reviewed':True,'socket':'lga1851','ram_type':'DDR5'})
    ram5=part('ram',6,6,'64GB (2x32GB) DDR5-6400MHz Desktop Memory Kit','100',
        engineering={'reviewed':True,'ram_type':'ddr5'})
    ram4=part('ram',7,7,'64GB (2x32GB) DDR4-3200MHz Desktop Memory Kit','100',
        engineering={'reviewed':True,'ram_type':'ddr4'})
    cpu=part('cpu',8,8,'Intel Core Ultra 5 250K Plus LGA1851 Processor','200',
        engineering={'reviewed':True,'socket':'lga1851'})
    selected,_=assemble_components(definition,[cpu,board,ram4,ram5])
    assert selected['ram']['listing_id']==6


def test_unavailable_cpu_and_board_pins_fall_back_with_authored_socket_and_ddr_generation():
    from datetime import datetime, timezone
    from app.services.playbook_service import assemble_components
    observed=datetime.now(timezone.utc).isoformat()
    def part(role, listing, title, price, **facts):
        return {'role':role,'variant_id':listing,'listing_id':listing,'title':title,
            'listing_price_gbp':price,'source_url':f'https://example.test/{listing}',
            'source_price_verified':True,'catalogue_approved':True,**facts,
            'suggested_supplier_offer':{'fresh':True,'active_listing':True,
                'stock_status':'available','condition':'new','item_gbp':price,
                'delivery_gbp':'0','postage_verified':True,'observed_at':observed},
            'source_observation':{'fresh':True,'active_listing':True,
                'stock_status':'available','condition':'new','observed_at':observed}}
    for generation, speed, socket, cpu_model, chipset in (
        ('DDR4','3200','am4','Ryzen 5 5600G','B550'),
        ('DDR5','6400','lga1851','Core Ultra 5 250K Plus','Z890'),
    ):
        definition={'tier':'Budget','components':{'cpu':cpu_model,'motherboard':'',
            'ram':f'32GB {generation}-{speed}','gpu':'integrated' if socket=='am4' else '',
            'storage':'1TB NVMe SSD','psu':'650W','cooling':'CPU air cooler','case':'ATX case','os':''},
            'pins':{'cpu':999,'motherboard':998,'ram':997}}
        definition['constraints']={'cpu':{'socket':socket},'memory':{'generation':generation}}
        wrong_cpu=part('cpu',1,'AMD Ryzen 7 9700X AM5 Processor','150',
            engineering={'reviewed':True,'socket':'am5'}) if socket=='am4' else part(
            'cpu',1,'Intel Core i7-14700K LGA1700 Processor','150',engineering={'reviewed':True,'socket':'lga1700'})
        right_cpu=part('cpu',2,f'{cpu_model} {socket.upper()} Processor','150',
            engineering={'reviewed':True,'socket':socket,'integrated_graphics':socket=='am4'})
        wrong_board=part('motherboard',3,'ASUS TUF Z890 LGA1851 DDR5 Motherboard','120',
            engineering={'reviewed':True,'socket':'lga1851','ram_type':'DDR5'}) if socket=='am4' else part(
            'motherboard',3,'MSI B760 LGA1700 DDR5 Motherboard','120',
            engineering={'reviewed':True,'socket':'lga1700','ram_type':'DDR5'})
        right_board=part('motherboard',4,f'MSI {chipset} {socket.upper()} {generation} Motherboard','120',
            engineering={'reviewed':True,'socket':socket,'ram_type':generation})
        wrong_ram=part('ram',5,f'32GB (2x16GB) {"DDR5" if generation=="DDR4" else "DDR4"}-{"6400" if generation=="DDR4" else "3200"} Desktop Memory Kit','40',
            engineering={'reviewed':True})
        right_ram=part('ram',6,f'32GB (2x16GB) {generation}-{speed}MHz Desktop Memory Kit','40',
            engineering={'reviewed':True,'ram_type':generation.casefold()})
        selected,_=assemble_components(definition,[wrong_cpu,right_cpu,wrong_board,right_board,wrong_ram,right_ram])
        assert selected['cpu']['listing_id']==2
        assert selected['motherboard']['listing_id']==4
        assert selected['ram']['listing_id']==6


def test_pins_follow_the_selected_board_and_case_fit():
    from datetime import datetime, timezone
    from app.services.playbook_service import _planning_socket, assemble_components, only_small_atx
    assert only_small_atx('CiT Level 5 Gaming PC Case, Micro ATX PC Case with 3 ARGB Fans')
    assert not only_small_atx('Fractal Design Pop Air ATX High Airflow Mid Tower PC Gaming Case')
    assert _planning_socket({'role':'cpu','title':'AMD Ryzen 9 9950X3D2 Dual Edition'})=='am5'
    assert _planning_socket({'role':'cpu','title':'AMD Ryzen 5 5600X Processor'})=='am4'
    observed=datetime.now(timezone.utc).isoformat()
    def part(role,vid,lid,title,price):
        return {'role':role,'variant_id':vid,'listing_id':lid,'title':title,'listing_price_gbp':price,
            'source_url':f'https://example.test/{lid}','source_price_verified':True,'suggested_supplier_offer':{},
            'source_observation':{'fresh':True,'active_listing':True,'stock_status':'available',
                'condition':'new','observed_at':observed}}
    cpu=part('cpu',1,1,'Intel Core i7-14700K LGA1700 Processor','330')
    board=part('motherboard',2,2,'ASUS Prime H610M-A WIFI D4 Intel H610 (LGA 1700) ATX Motherboard','80')
    ddr5=part('ram',3,3,'32GB (2x16GB) DDR5 6000MHz Kit','200')
    ddr4=part('ram',4,4,'32GB (2x16GB) DDR4 3200MHz Kit','120')
    compact_case = part('case', 5, 5, 'Compact Gaming Case', '45')
    compact_case['engineering'] = {'form_factor': 'micro_atx'}
    atx_case = part('case', 6, 6, 'ATX Mid Tower Gaming Case', '60')
    definition={'components':{'cpu':'Intel Core i7-14700K','motherboard':'','ram':'32GB DDR5','gpu':'','storage':'1TB NVMe SSD',
        'cooling':'','psu':'','case':'','os':''},'pins':{'ram':3,'case':5}}
    chosen=assemble_components(definition,[cpu,board,ddr5,ddr4,compact_case,atx_case])[0]
    assert (chosen.get('ram') or {}).get('listing_id')!=3
    assert chosen['case']['listing_id'] == 6

    chosen, _ = assemble_components(
        definition, [cpu, board, ddr5, ddr4, compact_case, atx_case],
        case_fit_check=lambda _, case: case['listing_id'] != 5,
    )
    assert chosen['case']['listing_id'] == 6


def test_every_authored_pin_names_a_known_role():
    from app.services.curated_build_policy import definitions
    roles={'cpu','motherboard','ram','gpu','storage','storage_secondary','cooling','psu','case'}
    for build in definitions()['builds']:
        assert set(build.get('pins',{}))<=roles, build['id']


def test_fast_track_eligibility_accepts_a_two_day_explicit_arrival_estimate():
    from types import SimpleNamespace
    from app.services.playbook_service import component_delivery_eligibility
    part = {'source_observation': {'fresh': True, 'active_listing': True, 'stock_status': 'available',
        'delivery_working_days': 2, 'delivery_estimate_source': 'retailer_page_displayed_estimate'}}
    policy = SimpleNamespace(modes={'fast_track': None, 'standard': None, 'flexible': None})
    result = component_delivery_eligibility(part, policy)
    assert result['fast_track'] and result['standard'] and result['flexible']


def test_amazon_product_page_estimate_counts_at_any_length():
    from app.services.playbook_pace_sources import has_explicit_arrival
    amazon = 'amazon_displayed_default_destination'
    assert has_explicit_arrival({'delivery_working_days': 1, 'delivery_estimate_source': amazon})
    assert has_explicit_arrival({'delivery_working_days': 0, 'delivery_estimate_source': amazon})
    assert has_explicit_arrival({'delivery_working_days': 2, 'delivery_estimate_source': amazon})
    assert has_explicit_arrival({'delivery_working_days': 5, 'delivery_estimate_source': amazon})
    assert has_explicit_arrival({'delivery_working_days': 5, 'delivery_estimate_source': 'amazon_default_destination'})
    assert not has_explicit_arrival({'delivery_working_days': None, 'delivery_estimate_source': amazon})
    assert has_explicit_arrival({'delivery_working_days': 4, 'delivery_estimate_source': 'retailer_page_displayed_estimate'})


def test_missing_evidence_reason_names_the_actual_gap():
    from app.services.playbook_service import _missing_evidence_reason as why
    base = {'active_listing': True, 'stock_status': 'available', 'fresh': True, 'condition': 'new',
            'delivery_working_days': 2, 'delivery_estimate_source': 'amazon_displayed_default_destination'}
    assert 'no supplier offer' in why({}, {}, 'standard')
    assert 'not in stock' in why({}, {**base, 'stock_status': 'out_of_stock'}, 'standard')
    assert 'older than 24 hours' in why({}, {**base, 'fresh': False}, 'standard')
    assert 'used offer' in why({}, {**base, 'condition': 'used'}, 'standard')
    assert 'no delivery estimate' in why({}, {**base, 'delivery_working_days': None}, 'standard')
    assert 'not trusted for fast track' in why({}, base, 'fast_track')


def test_asus_wifi_boards_carry_manufacturer_verified_bluetooth_but_others_do_not():
    from app.services.playbook_component_facts import manufacturer_facts
    for title in ('ASUS TUF Gaming B550-PLUS (WI-FI), AMD B550 (Ryzen AM4) ATX',
                  'ASUS PRIME X870-P WIFI AMD ATX motherboard',
                  'ASUS Prime H610M-A WIFI D4 Intel H610 (LGA 1700) mic-ATX'):
        facts = manufacturer_facts('motherboard', title)
        assert facts['wifi'] is True and facts['bluetooth'] is True
        assert facts['source_url'].startswith('https://www.asus.com/')
    assert 'bluetooth' not in (manufacturer_facts('motherboard', 'ASUS PRIME X870-P AMD ATX motherboard') or {})
    assert 'bluetooth' not in (manufacturer_facts('motherboard', 'GIGABYTE X870E AORUS ELITE WIFI7') or {})


def test_ugreen_pcie_card_is_registered_as_wifi_and_bluetooth_adapter():
    from app.services.playbook_component_facts import manufacturer_facts
    facts = manufacturer_facts('wireless_adapter', 'UGREEN PCIe WiFi Card for PC, AX1800 Wi-Fi 6 with Bluetooth 5.4')
    assert facts['wifi'] is True and facts['bluetooth'] is True
    assert manufacturer_facts('wireless_adapter', 'Generic USB WiFi dongle Bluetooth 5.0') == {}
