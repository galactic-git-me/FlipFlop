from types import SimpleNamespace

import pytest


@pytest.mark.asyncio
async def test_llm_receives_only_reviewed_engineering_as_reviewed_specs(monkeypatch):
    from app.services.compatibility_llm_review import review_compatibility_evidence
    from app.services.model_selection_service import model_selection_service

    captured = {}

    async def complete(**kwargs):
        captured['prompt'] = kwargs['messages'][0]['content']
        return SimpleNamespace(text='{"summary":"Evidence checked.","findings":[]}', model='qwen3.5:4b')

    monkeypatch.setattr(model_selection_service, 'complete', complete)
    offer = {
        'components': [
            {'role': 'cpu', 'title': 'CPU title',
             'engineering': {'reviewed': False, 'socket': 'AM5'},
             'source_observation': {'product_properties': {'CPU socket': 'AM5'}}},
            {'role': 'motherboard', 'title': 'Board title',
             'engineering': {'reviewed': True, 'socket': 'AM5', 'reviewed_by': 'operator@example.test'},
             'source_observation': {}},
        ],
        'case_choices': [],
        'compatibility': {'checks': [{'code': 'CPU_SOCKET', 'severity': 'unknown'}]},
    }

    result = await review_compatibility_evidence(offer)

    prompt = captured['prompt']
    assert 'Pairs and facts:' in prompt
    assert 'cpu_motherboard |' in prompt
    assert 'AM5' in prompt
    assert 'source_properties' not in prompt
    assert 'CPU title' not in prompt
    assert 'operator@example.test' not in prompt
    assert result['authority'] == 'advisory_only'


def test_live_playbook_role_contract_allows_only_the_optional_wireless_adapter():
    from app.services.curated_build_policy import definitions
    from app.services.playbook_mvp import live_cell_component_roles

    definition = definitions()['builds'][0]
    required, allowed = live_cell_component_roles(definition, {})
    assert 'wireless_adapter' not in required
    assert 'wireless_adapter' in allowed

    required, allowed = live_cell_component_roles(definition, {'wireless_adapter': 42})
    assert 'wireless_adapter' in required
    assert 'wireless_adapter' in allowed
    assert 'case' in allowed
    assert 'unrelated_device' not in allowed


@pytest.mark.asyncio
async def test_llm_review_accepts_json_fenced_by_local_model(monkeypatch):
    from app.services.compatibility_llm_review import review_compatibility_evidence
    from app.services.model_selection_service import model_selection_service

    async def complete(**kwargs):
        return SimpleNamespace(text='```json\n{"summary":"Reviewed title evidence.","findings":[]}\n```',
            model='qwen3.5:4b', provider='ollama')

    monkeypatch.setattr(model_selection_service, 'complete', complete)
    result = await review_compatibility_evidence({'components':[{'role':'cpu','title':'Ryzen 5'}],
        'compatibility':{'checks':[]}})
    assert result['summary'] == 'Reviewed title evidence.'
    assert result['provider'] == 'ollama'
