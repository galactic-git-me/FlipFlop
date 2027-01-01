from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.services import catalogue_price_import, playbook_service


@pytest.mark.asyncio
async def test_build_cell_offer_checks_supplier_for_case_choices_without_name_error(monkeypatch):
    monkeypatch.setattr(playbook_service, "required_roles", lambda _definition: ("cpu", "motherboard", "ram", "gpu"))
    monkeypatch.setattr(playbook_service, "required_parts", lambda _definition: ("cpu", "motherboard", "ram", "gpu", "case"))
    monkeypatch.setattr(playbook_service, "_performance_context", lambda *_args: {})
    monkeypatch.setattr(playbook_service, "_candidate_performance", lambda *_args: None)
    monkeypatch.setattr(playbook_service, "_evaluate_playbook_fit", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(playbook_service, "automatic_policy", lambda *_args: None)
    monkeypatch.setattr("app.services.playbook_planning_checks.wireless_extra_required", lambda *_args: [])
    from app.services import playbook_selection
    monkeypatch.setattr(playbook_selection, "_has_current_supplier", lambda *_args: True)
    monkeypatch.setattr(playbook_service, "_stock_replacements", AsyncMock(return_value=[]))
    monkeypatch.setattr("app.services.playbook_service._candidate_key", lambda *_args: (0,))
    monkeypatch.setattr("app.services.playbook_service._store_supplier_arrival_default", lambda _part: None)
    monkeypatch.setattr("app.services.playbook_service._current_suggested_supplier_source", lambda _part: None)
    monkeypatch.setattr("app.services.playbook_service._distinct_storage_devices", lambda _parts: True)
    monkeypatch.setattr("app.services.playbook_service._stock_replacements", AsyncMock(side_effect=lambda _db, offer, _parent, _candidates: offer))

    case = SimpleNamespace(id=2, status="active", form_factor="atx", max_gpu_length_mm=None,
        max_cooler_height_mm=None, radiator_support={})

    def execute(statement):
        sql = str(statement).lower()
        rows = [case] if "case_catalogue" in sql else []
        result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))
        result.scalar_one_or_none = lambda: None
        return result
    db = SimpleNamespace(execute=AsyncMock(side_effect=execute), add=lambda _row: None)
    definition = {"id": "CASE-SELECTION", "segment": "Gaming", "tier": "Budget",
        "name": "Test build", "components": {"cpu": "Ryzen 5 5600", "gpu": "RTX 4060",
            "motherboard": "Test ATX motherboard", "ram": "32GB DDR4", "case": "Test ATX PC case"}}
    candidates = [
        {"role": "cpu", "variant_id": 1, "title": "AMD Ryzen 5 5600 Processor",
            "engineering": {"reviewed": True}, "manufacturer_facts": {"reviewed": True, "socket": "AM4"},
            "catalogue_approved": True},
        {"role": "motherboard", "variant_id": 10, "title": "Test ATX motherboard",
            "engineering": {"reviewed": True, "form_factor": "atx"},
            "manufacturer_facts": {"reviewed": True, "socket": "AM4"}, "catalogue_approved": True},
        {"role": "ram", "variant_id": 11, "title": "32GB DDR4 RAM",
            "engineering": {"reviewed": True}, "catalogue_approved": True},
        {"role": "gpu", "variant_id": 12, "title": "NVIDIA GeForce RTX 4060",
            "engineering": {"reviewed": True}, "catalogue_approved": True},
        {"role": "case", "variant_id": 20, "title": "Test ATX PC case", "case_catalogue_id": 2,
            "source_url": "https://supplier.example/case", "listing_id": 22,
            "source_observation": {"fresh": True, "active_listing": True, "stock_status": "available",
                "postage_verified": True, "delivery_gbp": "0.00"},
            "listing_price_gbp": "50.00", "source_price_verified": True,
            "catalogue_approved": True},
    ]

    offer = await playbook_service.build_cell_offer(db, definition,
        SimpleNamespace(id=7, profit_strategy={}, pricing_model={}), SimpleNamespace(), candidates, benchmark_index={})

    assert not any("No fully verified compatible catalogue combination" in blocker
        for blocker in offer["blockers"])
    assert not any("Compatibility facts still need confirmation" in blocker
        for blocker in offer["blockers"])
    assert len(offer["case_choices"]) == 1
    assert offer["case_choices"][0]["variant_id"] == 20


def _automatic_policy_stub():
    return SimpleNamespace(
        enabled_modes=list(playbook_service.MODES),
        modes={mode: SimpleNamespace(repricing_price_gbp=None) for mode in playbook_service.MODES},
    )


def test_cell_budget_gate_disables_only_paces_over_the_ceiling():
    offer={"tier":"Budget","blockers":[],"delivery_products":{
        "fast_track":{"available":True,"recommended_price_gbp":"1325.00"},
        "standard":{"available":True,"recommended_price_gbp":"1299.99"},
        "flexible":{"available":True,"recommended_price_gbp":"1300.00"},
    }}

    result=playbook_service.apply_cell_budget_gate(offer,1300)

    assert result["delivery_products"]["fast_track"]["available"] is False
    assert result["delivery_products"]["fast_track"]["recommended_price_gbp"]=="1325.00"
    assert "budget ceiling £1300.00" in result["delivery_products"]["fast_track"]["reason"]
    assert result["delivery_products"]["standard"]["available"] is True
    assert result["delivery_products"]["flexible"]["available"] is True
    assert len(result["blockers"])==1 and result["blockers"][0].startswith("fast_track:")


def test_cell_budget_gate_leaves_uncapped_high_end_quotes_unchanged():
    offer={"tier":"High-end","blockers":[],"delivery_products":{
        "standard":{"available":True,"recommended_price_gbp":"12545.77"},
    }}

    assert playbook_service.apply_cell_budget_gate(offer,None) is offer
    assert offer["delivery_products"]["standard"]["available"] is True
    assert offer["blockers"]==[]


def test_software_rights_status_is_reported_without_gating_build_publication():
    source={"fresh":True,"active_listing":True,"licence_review_fingerprint":"a"*64}
    review={"reviewed":True,"licence_review_fingerprint":"a"*64,
        "licence_entitlement_independently_verified":False,"customer_offering_enabled":False}

    assert playbook_service._software_customer_offering_is_enabled("os",source,review) is False
    assert playbook_service._software_customer_offering_is_enabled("gpu",source,review) is True
    assert playbook_service._software_customer_offering_is_enabled("os",{
        **source,"evidence_kind":"official_free_software"}, {}) is True
    authorized={**review,"licence_entitlement_independently_verified":True,
        "customer_offering_enabled":True}
    assert playbook_service._software_customer_offering_is_enabled("os",source,authorized) is True
    assert playbook_service._software_customer_offering_is_enabled("os",source,{
        **authorized,"licence_review_fingerprint":"b"*64}) is False


@pytest.mark.asyncio
async def test_refresh_releases_catalogue_locks_before_browser_collection_and_retains_completed_stages(monkeypatch):
    import app.database as database
    from app.services import amazon_bestsellers,bestseller_catalogue_sync,playbook_product_capture
    events=[]
    class Session:
        async def __aenter__(self):return self
        async def __aexit__(self,*_args):return False
        async def commit(self):events.append('commit')
        async def execute(self,*_args,**_kwargs):
            empty_rows = lambda: SimpleNamespace(all=lambda: [])
            return SimpleNamespace(
                scalar_one_or_none=lambda:None,
                scalars=empty_rows,
                mappings=empty_rows,
            )
    monkeypatch.setattr(database,'AsyncSessionLocal',Session)
    async def ranks(**_kwargs):return {}
    async def sync(_db,*,check_free_software=True):
        events.append('catalogue' if check_free_software else 'catalogue_after_capture');return {}
    async def capture(_db):
        assert events==['commit','catalogue','commit','discovery','commit']
        events.append('capture');return {}
    async def identity_capture(_db,*,limit):
        assert limit==64
        events.append('identity_capture');return {}
    async def cpk_reconciliation(_db):
        events.append('cpk_reconciliation');return {}
    async def discovery(_db):events.append('discovery');return {}
    monkeypatch.setattr('app.services.playbook_requirement_sources.discover_missing_requirement_sources',discovery)
    monkeypatch.setattr(playbook_product_capture,'refresh_bestseller_identity_details',identity_capture)
    monkeypatch.setattr('app.services.catalogue_cpk.reconcile_active_catalogue_cpks',cpk_reconciliation)
    async def failed_build(_db,_actor):
        assert events[-8:]==['capture','commit','identity_capture','commit','cpk_reconciliation',
            'commit','catalogue_after_capture','commit']
        raise RuntimeError('build failed after source capture')
    monkeypatch.setattr(amazon_bestsellers,'scrape_amazon_component_bestsellers',ranks)
    monkeypatch.setattr(bestseller_catalogue_sync,'sync_bestseller_catalogues',sync)
    monkeypatch.setattr(playbook_product_capture,'refresh_selected_product_facts',capture)
    monkeypatch.setattr(playbook_service,'refresh_playbooks',failed_build)
    with pytest.raises(RuntimeError,match='build failed'):
        await playbook_service.run_playbook_refresh(0)
    assert events==['commit','catalogue','commit','discovery','commit','capture','commit',
        'identity_capture','commit','cpk_reconciliation','commit','catalogue_after_capture','commit']


@pytest.mark.asyncio
async def test_build_offer_assesses_approved_evidence_without_importing_supplier_facts(monkeypatch):
    roles = ("cpu", "gpu")
    parts = {
        role: {
            "role": role,
            "variant_id": index,
            "slot_id": index,
            "listing_id": index,
            "source_url": f"https://supplier.example/{role}",
            "title": f"{role.upper()} product {index}",
            "source_observation": {
                "fresh": True,
                "active_listing": True,
                "stock_status": "available",
                "condition": "new",
            },
            "catalogue_approved": True,
            "photo_ready": True,
            "media_ready": True,
            "engineering": {},
        }
        for index, role in enumerate(roles, start=1)
    }

    monkeypatch.setattr(playbook_service, "required_roles", lambda _definition: roles)
    monkeypatch.setattr(playbook_service, "required_parts", lambda _definition: roles)
    monkeypatch.setattr(playbook_service, "assemble_components", lambda *_args, **_kwargs: (parts, []))
    monkeypatch.setattr(playbook_service, "_performance_context", lambda *_args: {})
    monkeypatch.setattr(playbook_service, "_candidate_performance", lambda *_args: None)
    monkeypatch.setattr(playbook_service, "automatic_policy", lambda *_args: _automatic_policy_stub())
    monkeypatch.setattr(
        playbook_service,
        "component_delivery_eligibility",
        lambda *_args: {"fast_track": True, "standard": True, "flexible": True},
    )
    monkeypatch.setattr(playbook_service, "_evaluate_playbook_fit", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("app.services.playbook_planning_checks.wireless_extra_required", lambda *_args: [])
    monkeypatch.setattr(
        playbook_service,
        "estimate_delivery_products",
        lambda *_args, **_kwargs: {
            mode: {
                "recommended_price_gbp": "100.00",
                "estimated_profit_gbp": "20.00",
                "reason": "proposed pending evidence review",
            }
            for mode in playbook_service.MODES
        },
    )

    async def assess(_db, _parent, _definition, _policy, _body, **_kwargs):
        return {
            "modes": {
                mode: {"offerable": False, "reason": "Supplier evidence awaits operator approval"}
                for mode in playbook_service.MODES
            }
        }, {}

    monkeypatch.setattr("app.services.commercial_quote_evidence.assess_stored_cell", assess)
    monkeypatch.setattr("app.services.commercial_checkout.current_capacity_ids", AsyncMock(return_value={}))
    importer = AsyncMock()
    monkeypatch.setattr(catalogue_price_import, "import_current_catalogue_prices", importer, raising=False)

    definition = {
        "id": "TEST-CELL",
        "segment": "Test segment",
        "tier": "Budget",
        "name": "Test build",
        "components": {"cpu": "CPU product", "gpu": "GPU product"},
    }
    parent = SimpleNamespace(id=7, profit_strategy={}, pricing_model={})
    settings = SimpleNamespace()

    empty_db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(
        scalar_one_or_none=lambda: None,
        scalars=lambda: SimpleNamespace(all=lambda: []))))
    offer = await playbook_service.build_cell_offer(
        empty_db, definition, parent, settings, [], benchmark_index={}
    )

    importer.assert_not_awaited()
    assert offer["purchasable"] is False
    assert any("Supplier evidence awaits operator approval" in blocker for blocker in offer["blockers"]), offer["blockers"]


@pytest.mark.asyncio
async def test_compatibility_review_does_not_overwrite_a_newer_proposal_revision(monkeypatch):
    from app.api import playbook_service as api_module
    from fastapi import HTTPException
    from app.services import compatibility_llm_review

    original = SimpleNamespace(
        id=71,
        status="pending",
        demand_signals={"source": "catalogue_playbook_service_v1"},
        proposed_data={"revision_sha256": "a" * 64},
    )
    refreshed = SimpleNamespace(
        id=71,
        status="pending",
        demand_signals={"source": "catalogue_playbook_service_v1"},
        proposed_data={"revision_sha256": "b" * 64},
    )

    class Database:
        def __init__(self):
            self.calls = 0
            self.commits = 0

        async def execute(self, statement):
            self.calls += 1
            if self.calls == 1:
                return SimpleNamespace(scalar_one_or_none=lambda: original)
            assert statement.get_execution_options().get("populate_existing") is True
            return SimpleNamespace(scalar_one_or_none=lambda: refreshed)

        async def commit(self):
            self.commits += 1

    async def review(_offer):
        return {"status": "compatible", "checks": []}

    monkeypatch.setattr(compatibility_llm_review, "review_compatibility_evidence", review)
    db = Database()
    body = api_module.ReviewRevision(revision_sha256="a" * 64)

    with pytest.raises(HTTPException, match="changed during the compatibility check"):
        await api_module.compatibility_second_opinion(71, body, db)

    assert "compatibility_review" not in original.proposed_data
    assert db.commits == 0


@pytest.mark.asyncio
async def test_build_offer_selects_standard_eligible_benchmark_qualified_shared_bom(monkeypatch):
    roles = ("cpu", "gpu")
    monkeypatch.setattr(playbook_service, "required_roles", lambda _definition: roles)
    monkeypatch.setattr(playbook_service, "required_parts", lambda _definition: roles)
    monkeypatch.setattr(playbook_service, "_performance_context", lambda *_args: {
        "cpu": {"metric": "overall_score", "benchmark_source": "passmark",
            "confidence_score": 0.9, "overall_score": 100},
    })
    monkeypatch.setattr(playbook_service, "_candidate_performance", lambda *_args: None)
    monkeypatch.setattr(playbook_service, "_evaluate_playbook_fit", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("app.services.playbook_planning_checks.wireless_extra_required", lambda *_args: [])

    def policy(*_args):
        return _automatic_policy_stub()

    monkeypatch.setattr(playbook_service, "automatic_policy", policy)
    monkeypatch.setattr(playbook_service, "component_delivery_eligibility", lambda part, _policy: {
        mode: part["source_observation"]["delivery_working_days"] <= limit
        for mode, limit in {"fast_track": 3, "standard": 5, "flexible": 14}.items()
    })
    monkeypatch.setattr(playbook_service, "estimate_delivery_products", lambda *_args, **_kwargs: {
        mode: {"recommended_price_gbp": None, "reason": "Awaiting reviewed exact supplier costs"}
        for mode in playbook_service.MODES
    })

    def source(days):
        return {"fresh": True, "commercial_capture_verified": True, "active_listing": True,
            "stock_status": "available", "stock_evidence": "In stock", "condition": "new", "postage_verified": True,
            "delivery_working_days": days, "delivery_gbp": "0.00"}

    candidates = [
        {"role": "cpu", "title": "AMD Ryzen 5 5600 Processor", "variant_id": 10, "listing_id": 110,
            "slot_id": 1, "listing_price_gbp": "100.00", "supplier_postage_gbp": "0.00",
            "source_url": "https://supplier.example/ryzen-5600",
            "landed_gbp": "100.00", "source_price_verified": True,
            "performance_evidence": {"benchmark_source": "passmark", "confidence_score": 0.9,
                "overall_score": 100}, "engineering": {"reviewed": True},
            "source_observation": source(9), "catalogue_approved": True, "photo_ready": True},
        {"role": "cpu", "title": "AMD Ryzen 5 5600X Processor", "variant_id": 11, "listing_id": 111,
            "slot_id": 1, "listing_price_gbp": "120.00", "supplier_postage_gbp": "0.00",
            "source_url": "https://supplier.example/ryzen-5600x",
            "landed_gbp": "120.00", "source_price_verified": True,
            "performance_evidence": {"benchmark_source": "passmark", "confidence_score": 0.9,
                "overall_score": 110}, "engineering": {"reviewed": True},
            "source_observation": source(3), "catalogue_approved": True, "photo_ready": True},
        {"role": "gpu", "title": "NVIDIA GeForce RTX 4060 Graphics Card", "variant_id": 20,
            "listing_id": 120, "slot_id": 2, "listing_price_gbp": "200.00",
            "source_url": "https://supplier.example/rtx-4060",
            "supplier_postage_gbp": "0.00", "landed_gbp": "200.00", "source_price_verified": True,
            "engineering": {"reviewed": True}, "source_observation": source(3),
            "catalogue_approved": True, "photo_ready": True},
    ]

    definition = {"id": "TEST-DELIVERY", "segment": "Gaming", "tier": "Budget", "name": "Test build",
        "components": {"cpu": "AMD Ryzen 5 5600", "gpu": "NVIDIA GeForce RTX 4060"}}
    empty_db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(
        scalar_one_or_none=lambda: None,
        scalars=lambda: SimpleNamespace(all=lambda: []))))
    offer = await playbook_service.build_cell_offer(empty_db, definition,
        SimpleNamespace(id=7, profit_strategy={}, pricing_model={}), SimpleNamespace(), candidates, benchmark_index={})

    selected = {part["role"]: part for part in offer["components"]}
    assert selected["cpu"]["variant_id"] == 11
    assert selected["cpu"]["delivery_eligibility"]["standard"] is True
    assert offer["purchasable"] is False
    assert any("Awaiting reviewed exact supplier costs" in blocker for blocker in offer["blockers"]), offer["blockers"]


@pytest.mark.asyncio
async def test_unverified_windows_remains_an_os_choice_without_blocking_build_publication(monkeypatch):
    roles = ("cpu", "gpu", "os")
    parts = {
        role: {
            "role": role,
            "variant_id": index,
            "slot_id": index,
            "listing_id": index,
            "source_url": f"https://supplier.example/{role}",
            "title": f"{role.upper()} product {index}",
            "source_observation": {"fresh": True, "licence_source_reviewed": True},
            "catalogue_approved": True,
            "photo_ready": True,
            "media_ready": True,
            "engineering": {},
            "software_customer_offering_enabled": role != "os",
        }
        for index, role in enumerate(roles, start=1)
    }

    monkeypatch.setattr(playbook_service, "required_roles", lambda _definition: roles)
    monkeypatch.setattr(playbook_service, "required_parts", lambda _definition: roles)
    monkeypatch.setattr(playbook_service, "assemble_components", lambda *_args, **_kwargs: (parts, []))
    monkeypatch.setattr(playbook_service, "_performance_context", lambda *_args: {})
    monkeypatch.setattr(playbook_service, "_candidate_performance", lambda *_args: None)
    monkeypatch.setattr(playbook_service, "automatic_policy", lambda *_args: _automatic_policy_stub())
    monkeypatch.setattr(playbook_service, "component_delivery_eligibility", lambda *_args: {
        mode: True for mode in playbook_service.MODES
    })
    monkeypatch.setattr(playbook_service, "_evaluate_playbook_fit", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("app.services.playbook_planning_checks.wireless_extra_required", lambda *_args: [])
    monkeypatch.setattr("app.services.playbook_pace_sources.component_pace_sources", AsyncMock(return_value={}))
    monkeypatch.setattr(playbook_service, "estimate_delivery_products", lambda *_args, **_kwargs: {
        mode: {"recommended_price_gbp": "100.00"} for mode in playbook_service.MODES
    })
    async def assess(*_args, **_kwargs):
        return {"modes": {mode: {"offerable": False, "reason": "Awaiting evidence"}
            for mode in playbook_service.MODES}}, {}
    monkeypatch.setattr("app.services.commercial_quote_evidence.assess_stored_cell", assess)

    definition = {
        "id": "TEST-SOFTWARE-LICENCE",
        "segment": "Test segment",
        "tier": "Budget",
        "name": "Test build",
        "components": {"cpu": "CPU product", "gpu": "GPU product", "os": "Windows licence"},
    }
    db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(
        scalar_one_or_none=lambda: None,
        scalars=lambda: SimpleNamespace(all=lambda: []))))
    offer = await playbook_service.build_cell_offer(
        db, definition, SimpleNamespace(id=7, profit_strategy={}, pricing_model={}),
        SimpleNamespace(), [], benchmark_index={})

    assert offer["purchasable"] is False
    os_choice = next(part for part in offer["components"] if part["role"] == "os")
    assert os_choice["software_customer_offering_enabled"] is False
    assert not any("software distribution entitlement" in blocker for blocker in offer["blockers"]), offer["blockers"]


@pytest.mark.asyncio
async def test_gamers_outlet_approval_activates_os_catalogue_candidates_without_publishing(monkeypatch):
    fingerprint='a'*64
    listing=SimpleNamespace(id=91,source_name='Gamers Outlet',title='Windows 11 Home OEM Key',url='https://www.gamers-outlet.net/en/buy-windows-11-home-oem-cd-key',raw_specs={
        'gamers_outlet':{'category':'os','handle':'windows-11-home-oem-cd-key'},
        'playbook_product_capture':{'status':'captured','licence_review_required':True,
            'product_properties':{'License type (supplier listing)':'OEM',
                'Key uniqueness (supplier claim)':'No key-reuse statement captured'}}})
    observation={'fresh':True,'licence_review_fingerprint':fingerprint,'product_properties':{
        'License type (supplier listing)':'OEM','Key uniqueness (supplier claim)':'No key-reuse statement captured'}}
    variant=SimpleNamespace(id=103,status='pending_review',reviewed_at=None,reviewed_by=None,updated_at=None)
    listing_result=SimpleNamespace(scalar_one_or_none=lambda:listing)
    variant_result=SimpleNamespace(all=lambda:[(variant,2)])
    db=SimpleNamespace(execute=AsyncMock(side_effect=[listing_result,variant_result]),add=lambda row:setattr(db,'audit',row),flush=AsyncMock())
    monkeypatch.setattr('app.services.commercial_readiness.source_preview',AsyncMock(return_value=observation))

    outcome=await playbook_service.approve_gamers_outlet_licence_source(db,91,fingerprint,7)

    assert outcome['reviewed'] is True
    assert outcome['prices_published'] is False
    assert outcome['checkout_changed'] is False
    assert outcome['activated_catalogue_links']==1
    assert variant.status=='active'
    assert variant.reviewed_by=='7'
    assert listing.raw_specs['playbook_licence_source_review']['reviewed_by_admin_id']==7
    assert listing.raw_specs['playbook_licence_source_review']['licence_entitlement_independently_verified'] is False
    assert listing.raw_specs['playbook_licence_source_review']['customer_offering_enabled'] is False
    assert db.audit.decision_json['licence_entitlement_independently_verified'] is False
    assert db.audit.decision_json['automatic_resale_authorization_claimed'] is False
    assert db.audit.decision_json['prices_published'] is False


@pytest.mark.asyncio
async def test_gamers_outlet_office_review_does_not_activate_or_publish_a_customer_offer(monkeypatch):
    fingerprint='c'*64
    listing=SimpleNamespace(id=92,source_name='Gamers Outlet',title='Microsoft Office 2024',
        url='https://www.gamers-outlet.net/en/buy-office-2024',raw_specs={
            'gamers_outlet':{'category':'office','handle':'office-2024'},
            'playbook_product_capture':{'status':'captured','licence_review_required':True,
                'product_properties':{'License type (supplier listing)':'Not stated'}}})
    observation={'fresh':True,'licence_review_fingerprint':fingerprint,'product_properties':{}}
    listing_result=SimpleNamespace(scalar_one_or_none=lambda:listing)
    variant_result=SimpleNamespace(all=lambda:[])
    db=SimpleNamespace(execute=AsyncMock(side_effect=[listing_result,variant_result]),
        add=lambda row:setattr(db,'audit',row),flush=AsyncMock())
    monkeypatch.setattr('app.services.commercial_readiness.source_preview',AsyncMock(return_value=observation))

    outcome=await playbook_service.approve_gamers_outlet_licence_source(db,92,fingerprint,7)

    assert outcome['category']=='office'
    assert outcome['activated_catalogue_links']==0
    assert outcome['customer_offering_enabled'] is False
    assert db.audit.decision_json['software_source_review_only'] is True
    assert db.audit.decision_json['prices_published'] is False
    assert db.audit.decision_json['checkout_changed'] is False


def test_playbook_service_api_exposes_admin_reviewed_licence_workflow(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import playbook_service as api_module
    from app.database import get_db
    from app.database import get_db
    from app.routes.admin_auth import get_current_admin

    app=FastAPI();app.include_router(api_module.router)
    db=SimpleNamespace(commit=AsyncMock())
    async def provide_db():
        yield db
    app.dependency_overrides[get_db]=provide_db
    app.dependency_overrides[get_current_admin]=lambda:SimpleNamespace(id=17)
    monkeypatch.setattr(api_module,'gamers_outlet_licence_candidates',AsyncMock(return_value=[{'listing_id':1}]))
    review=AsyncMock(return_value={'listing_id':1,'reviewed':True,'reused':False,'published':False})
    monkeypatch.setattr(api_module,'approve_gamers_outlet_licence_source',review)

    with TestClient(app) as client:
        assert client.get('/playbook-service/supplier-licences').json()=={'items':[{'listing_id':1}]}
        response=client.post('/playbook-service/supplier-licences/1/approve',json={'licence_review_fingerprint':'b'*64})
        assert response.status_code==200
        assert review.await_args.args==(db,1,'b'*64,17)
        assert client.post('/playbook-service/supplier-licences/1/approve',json={'licence_review_fingerprint':'bad'}).status_code==422
    db.commit.assert_awaited_once()


def test_playbook_refresh_is_queued_and_status_is_admin_only(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import playbook_service as api_module
    from app.database import get_db
    from app.routes.admin_auth import get_current_admin

    app=FastAPI();app.include_router(api_module.router)
    app.dependency_overrides[get_current_admin]=lambda:SimpleNamespace(id=17)
    db=SimpleNamespace()
    app.dependency_overrides[get_db]=lambda:db
    job={'job_id':'refresh-test','status':'queued','phase':'Queued source refresh',
        'started_at':'2026-10-15T00:00:00+00:00','completed_at':None,'error':None,'result':None,'started':True}
    monkeypatch.setattr(api_module,'start_playbook_refresh_job',AsyncMock(return_value={**job,'actor_id':17}))
    runner=AsyncMock()
    monkeypatch.setattr(api_module,'run_playbook_refresh_job',runner)
    monkeypatch.setattr(api_module,'playbook_refresh_job_status',AsyncMock(side_effect=lambda _db,job_id:{**job,'job_id':job_id}))

    with TestClient(app) as client:
        response=client.post('/playbook-service/refresh')
        assert response.status_code==200
        assert response.json()['status']=='queued'
        assert 'actor_id' not in response.json()
        assert client.get('/playbook-service/refresh/refresh-test').json()['phase']=='Queued source refresh'
    runner.assert_awaited_once_with('refresh-test',17)


def test_playbook_service_proposals_are_paginated_and_count_only_generated_updates(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import playbook_service as api_module
    from app.database import get_db
    from app.routes.admin_auth import get_current_admin

    db=SimpleNamespace(execute=AsyncMock(side_effect=[SimpleNamespace(scalar_one=lambda: 24)]))
    app=FastAPI();app.include_router(api_module.router)
    app.dependency_overrides[get_current_admin]=lambda:SimpleNamespace(id=17)
    app.dependency_overrides[get_db]=lambda:db
    items=[{'proposal_id':91,'cell_id':'FF-GVG-01'}]
    monkeypatch.setattr(api_module,'current_proposals',AsyncMock(return_value=items))
    monkeypatch.setattr(api_module,'annotate_supplier_cost_reviews',AsyncMock(return_value=items))

    with TestClient(app) as client:
        response=client.get('/playbook-service/proposals?offset=10&limit=5')

    assert response.status_code==200
    assert response.json()=={'items':items,'total':24,'offset':10,'limit':5,'has_more':True}
    api_module.current_proposals.assert_awaited_once_with(db,offset=10,limit=5)
    count_query=db.execute.await_args.args[0]
    assert 'catalogue_playbook_service_v1' in count_query.compile().params.values()


def test_playbook_rebuild_is_queued_as_a_background_job(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import playbook_service as api_module
    from app.database import get_db
    from app.routes.admin_auth import get_current_admin

    app=FastAPI();app.include_router(api_module.router)
    app.dependency_overrides[get_current_admin]=lambda:SimpleNamespace(id=17)
    db=SimpleNamespace()
    app.dependency_overrides[get_db]=lambda:db
    job={'job_id':'rebuild-test','mode':'rebuild','status':'queued','phase':'Queued proposal rebuild',
        'started_at':'2026-10-15T00:00:00+00:00','completed_at':None,'error':None,'result':None,'started':True}
    start=AsyncMock(return_value={**job,'actor_id':17})
    runner=AsyncMock()
    monkeypatch.setattr(api_module,'start_playbook_refresh_job',start)
    monkeypatch.setattr(api_module,'run_playbook_refresh_job',runner)
    monkeypatch.setattr(api_module,'playbook_refresh_job_status',AsyncMock(side_effect=lambda _db,job_id:{**job,'job_id':job_id}))

    with TestClient(app) as client:
        response=client.post('/playbook-service/rebuild')
        assert response.status_code==200
        assert response.json()['status']=='queued'
        assert response.json()['phase']=='Queued proposal rebuild'
        assert 'actor_id' not in response.json()
        assert client.get('/playbook-service/refresh/rebuild-test').json()['mode']=='rebuild'

    start.assert_awaited_once_with(db,17,mode='rebuild')
    runner.assert_awaited_once_with('rebuild-test',17)


@pytest.mark.asyncio
async def test_captured_catalogue_rebuild_commits_only_pending_proposal_metrics(monkeypatch):
    class Result:
        def mappings(self): return self
        def one(self): return {'pending':0,'processing':0}
        def scalars(self): return self
        def all(self): return []
        def mappings(self): return self
        def one(self): return {'pending':0,'processing':0}
    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self,*_args): return None
        async def commit(self): events.append(('commit',None))
        async def execute(self,*_args,**_kwargs): return Result()
    session=Session()
    monkeypatch.setattr('app.database.AsyncSessionLocal',lambda:session)
    events=[]
    async def sync(_db,*,check_free_software=True):
        events.append(('sync',check_free_software))
        return {'created_variants':2}
    monkeypatch.setattr(playbook_service,'sync_bestseller_catalogues',sync)
    monkeypatch.setattr(playbook_service,'definitions',lambda:{'builds':[{'id':'cell-1'}]})
    monkeypatch.setattr(playbook_service,'PLAYBOOK_SCRAPE_QUIET_SECONDS',0)
    from app.services import catalogue_cpk
    monkeypatch.setattr(catalogue_cpk,'reconcile_active_catalogue_cpks',AsyncMock(return_value={}))
    refresh=AsyncMock(return_value={'cells':24,'complete_hardware':13,'ready_for_approval':0,
        'offers':[{'published':False}]})
    refresh.side_effect=lambda *_args,**_kwargs: events.append(('rebuild',None)) or {
        'cells':24,'complete_hardware':13,'ready_for_approval':0,'offers':[{'published':False}]}
    monkeypatch.setattr(playbook_service,'refresh_playbooks',refresh)
    monkeypatch.setattr(playbook_service,'PLAYBOOK_SCRAPE_QUIET_SECONDS',0)

    result=await playbook_service.run_playbook_rebuild(17,progress=lambda _phase:None)

    assert result=={'cells':24,'complete_hardware':13,'ready_for_approval':0,
        'catalogue_sync':{'created_variants':2,'catalogue_cpk':{}},'maintenance':None,
        'replacement_restoration':{'restored':[],'blocked':[]},'published':False}
    assert events[0]==('sync',False)
    assert events.count(('rebuild',None))==1
    assert events.index(('rebuild',None))>events.index(('sync',False))
    assert events.index(('commit',None),events.index(('rebuild',None)))>events.index(('rebuild',None))
    assert refresh.await_args.args==(session,17)
    refresh.assert_awaited_once()
    assert callable(refresh.await_args.kwargs['progress'])
    assert refresh.await_args.kwargs['defer_compatibility'] is True
    assert refresh.await_args.kwargs['cell_ids']==['cell-1']
    assert refresh.await_args.kwargs['reconcile_catalogue_cpks'] is False
    assert events.count(('commit',None))>=2


@pytest.mark.asyncio
async def test_playbook_refresh_job_reports_terminal_success_and_failure(monkeypatch):
    class Result:
        def __init__(self,row):self.row=row
        def scalar_one_or_none(self):return self.row
    class Session:
        def __init__(self):self.row=None
        async def __aenter__(self):return self
        async def __aexit__(self,*_args):return False
        async def execute(self,_statement):return Result(self.row if self.row and self.row.status in {'queued','running'} else None)
        def add(self,row):self.row=row
        async def commit(self):return None
        async def refresh(self,_row):return None
        async def get(self,_model,job_id):return self.row if self.row and self.row.job_id==job_id else None
        async def flush(self):return None
        async def rollback(self):return None
    session=Session()
    monkeypatch.setattr('app.database.AsyncSessionLocal',lambda:session)
    db=session
    queued=await playbook_service.start_playbook_refresh_job(db,17)
    assert queued['status']=='queued'
    assert (await playbook_service.start_playbook_refresh_job(db,18))['started'] is False
    monkeypatch.setattr(playbook_service,'run_playbook_refresh',AsyncMock(return_value={'cells':24}))
    await playbook_service.run_playbook_refresh_job(queued['job_id'],17)
    succeeded=await playbook_service.playbook_refresh_job_status(db,queued['job_id'])
    assert succeeded['status']=='succeeded'
    assert succeeded['result']=={'cells':24}

    failed=await playbook_service.start_playbook_refresh_job(db,17)
    monkeypatch.setattr(playbook_service,'run_playbook_refresh',AsyncMock(side_effect=RuntimeError('source failed')))
    await playbook_service.run_playbook_refresh_job(failed['job_id'],17)
    assert (await playbook_service.playbook_refresh_job_status(db,failed['job_id']))['error']=='RuntimeError: source failed'
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as missing:
        await playbook_service.playbook_refresh_job_status(db,'unknown')
    assert missing.value.status_code==404


@pytest.mark.asyncio
async def test_stale_queued_playbook_job_is_interrupted_and_replaced():
    from datetime import timedelta
    from app.models.playbook_refresh_run import PlaybookRefreshRun

    class Result:
        def __init__(self,row):self.row=row
        def scalar_one_or_none(self):return self.row
    class Session:
        def __init__(self,row):self.row=row
        async def execute(self,_statement):return Result(self.row)
        def add(self,row):self.row=row
        async def commit(self):return None
        async def refresh(self,_row):return None
        async def flush(self):return None
        async def rollback(self):return None

    stale_time=playbook_service._utcnow()-timedelta(minutes=6)
    stale=PlaybookRefreshRun(job_id='stale-job',actor_id=0,mode='refresh',status='queued',
        phase='Queued source refresh',started_at=stale_time,heartbeat_at=stale_time)
    session=Session(stale)

    job=await playbook_service.start_playbook_refresh_job(session,17,mode='rebuild')

    assert job['started'] is True
    assert job['job_id']!='stale-job'
    assert stale.status=='interrupted'
    assert stale.completed_at is not None
    assert 'without a heartbeat' in stale.error
    assert session.row.mode=='rebuild'


@pytest.mark.asyncio
async def test_playbook_refresh_status_marks_stale_progress_without_mutating_job():
    from datetime import timedelta
    from app.models.playbook_refresh_run import PlaybookRefreshRun

    class Session:
        async def get(self,_model,job_id):
            assert job_id=='slow-job'
            return row
        async def commit(self):
            raise AssertionError('A status GET must not write job state')
        async def refresh(self,_row):
            raise AssertionError('A status GET must not refresh mutated state')

    stale_time=playbook_service._utcnow()-timedelta(minutes=6)
    row=PlaybookRefreshRun(job_id='slow-job',actor_id=17,mode='refresh',status='running',
        phase='Capturing exact supplier pages',started_at=stale_time,heartbeat_at=stale_time)

    result=await playbook_service.playbook_refresh_job_status(Session(),'slow-job')

    assert result['status']=='running'
    assert result['progress_stale'] is True
    assert row.status=='running'

@pytest.mark.asyncio
async def test_supplier_cost_review_annotation_requires_the_exact_saved_capture():
    from datetime import datetime, timezone
    from app.services.commercial_source_validation import bounded_evidence_reference
    from app.services.playbook_service import annotate_supplier_cost_reviews

    url='https://www.amazon.co.uk/dp/B000000000'
    fingerprint='a'*64
    reviewed_at=datetime.now(timezone.utc)
    evidence=SimpleNamespace(
        part_key='variant:201',
        evidence_ref=bounded_evidence_reference(url),
        evidence_source=f'catalogue_import:12:{fingerprint[:16]}',
        captured_by_admin_id=7,
        captured_at=reviewed_at,
    )

    class Session:
        async def execute(self, _statement):
            return SimpleNamespace(scalars=lambda:SimpleNamespace(all=lambda:[evidence]))

    proposals=[{'components':[
        {'role':'cpu','variant_id':201,'listing_id':901,'source_observation':{
            'observation_id':12,'fingerprint':fingerprint,'url':url}},
        {'role':'cpu','variant_id':201,'listing_id':902,'source_observation':{
            'observation_id':13,'fingerprint':'b'*64,'url':url}},
    ]}]

    annotated=await annotate_supplier_cost_reviews(Session(),proposals)

    assert annotated[0]['components'][0]['source_observation']['supplier_cost_reviewed'] is True
    assert annotated[0]['components'][0]['source_observation']['supplier_cost_reviewed_at']==reviewed_at.isoformat()
    assert annotated[0]['components'][1]['source_observation']['supplier_cost_reviewed'] is False
    assert 'supplier_cost_reviewed' not in proposals[0]['components'][0]['source_observation']


@pytest.mark.asyncio
async def test_queued_rebuild_does_not_cancel_an_active_supplier_refresh(monkeypatch):
    import asyncio
    from app import database
    from app.models.playbook_refresh_run import PlaybookRefreshRun

    monkeypatch.setattr(playbook_service,'PLAYBOOK_REFRESH_HEARTBEAT_SECONDS',0.001)
    run=SimpleNamespace(job_id='refresh-1',actor_id=0,mode='refresh',status='queued',
        phase='queued',heartbeat_at=None,started_at=playbook_service._utcnow(),
        completed_at=None,error=None,result=None)

    class Session:
        async def __aenter__(self):return self
        async def __aexit__(self,*_args):return False
        async def execute(self,statement):
            if 'pg_advisory_xact_lock' in str(statement):
                return SimpleNamespace(scalar_one_or_none=lambda:None)
            return SimpleNamespace(scalar_one_or_none=lambda:'queued-rebuild')
        async def get(self,model,_job_id):
            return run if model is PlaybookRefreshRun else None
        async def commit(self):return None

    monkeypatch.setattr(database,'AsyncSessionLocal',Session)
    started=asyncio.Event()
    finish=asyncio.Event()

    async def refresh(_actor,progress=None):
        started.set()
        await finish.wait()
        return {'ok':True}

    monkeypatch.setattr(playbook_service,'run_playbook_refresh',refresh)
    task=asyncio.create_task(playbook_service.run_playbook_refresh_job('refresh-1',0))
    await asyncio.wait_for(started.wait(),timeout=1)
    await asyncio.sleep(0.02)
    assert not task.done()
    finish.set()
    await asyncio.wait_for(task,timeout=1)
    assert run.status=='succeeded'



def _price_review_offer(item_gbp, *, url='https://supplier.example/cpu', postage_verified=True):
    pace_options={mode:[{'role':'cpu','variant_id':7,'sources':[{
        'url':url,'item_gbp':str(item_gbp),'delivery_gbp':'0.00',
        'listing_type':'retail','postage_verified':postage_verified,
    }]}] for mode in ('standard','fast_track','flexible')}
    delivery_products={mode:{'recommended_price_gbp':'500.00'}
        for mode in ('standard','fast_track','flexible')}
    return {'component_pace_options':pace_options,'delivery_products':delivery_products}


def test_landed_cost_change_at_five_percent_requires_review_and_passes_pounds_through():
    before=_price_review_offer('100.00')
    current=_price_review_offer('105.00')
    result=playbook_service.component_price_change_review(before,current)
    assert result['required'] is True
    assert {row['new_build_price_gbp'] for row in result['changes']}=={'505.00'}
    assert all(row['change_gbp']=='5.00' for row in result['changes'])


def test_landed_cost_change_over_five_percent_requires_review_for_each_pace():
    before=_price_review_offer('100.00')
    current=_price_review_offer('105.01')
    result=playbook_service.component_price_change_review(before,current)
    assert result['required'] is True
    assert {row['mode'] for row in result['changes']}=={'standard','fast_track','flexible'}
    assert all(row['review_reason']=='cumulative_landed_cost_change_at_or_above_threshold' for row in result['changes'])
    assert all(row['old_build_price_gbp']=='500.00' and row['new_build_price_gbp']=='505.01'
        for row in result['changes'])


def test_same_cost_supplier_listing_change_does_not_require_price_review():
    before=_price_review_offer('100.00',url='https://supplier.example/old')
    current=_price_review_offer('100.00',url='https://supplier.example/new')
    result=playbook_service.component_price_change_review(before,current)
    assert result['required'] is False
    assert result['changes']==[]


def test_same_cost_component_variant_change_does_not_require_price_review():
    before=_price_review_offer('100.00')
    current=_price_review_offer('100.00')
    for options in current['component_pace_options'].values():
        options[0]['variant_id']=8
    result=playbook_service.component_price_change_review(before,current)
    assert result['required'] is False
    assert result['changes']==[]


def test_missing_repricing_baseline_exposes_verified_current_cost_for_owner_review():
    before={'delivery_products':{
        mode:{'recommended_price_gbp':'500.00'}
        for mode in ('standard','fast_track','flexible')}}
    current=_price_review_offer('105.00')

    result=playbook_service.component_price_change_review(before,current)

    assert result['required'] is True
    assert {row['review_reason'] for row in result['changes']}=={'repricing_baseline_missing'}
    assert {row['old_landed_gbp'] for row in result['changes']}=={None}
    assert {row['new_landed_gbp'] for row in result['changes']}=={'105.00'}
    assert all(row['components']==[{
        'role':'cpu','old_landed_gbp':None,'new_landed_gbp':'105.00','change_gbp':None,
    }] for row in result['changes'])


def test_unverified_postage_change_requires_review_even_when_item_move_is_small():
    before=_price_review_offer('100.00',postage_verified=False)
    current=_price_review_offer('101.00',postage_verified=False)
    result=playbook_service.component_price_change_review(before,current)
    assert result['required'] is True
    assert all(row['review_reason']=='landed_cost_evidence_incomplete' for row in result['changes'])
