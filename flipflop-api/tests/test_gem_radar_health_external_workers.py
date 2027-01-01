import asyncio
from types import SimpleNamespace

import httpx

from app.api import gem_radar


def _settings(external):
    return SimpleNamespace(external_gem_radar_worker_enabled=external,
        gem_radar_standalone_url='http://127.0.0.1:18000/')


def _patch_settings(monkeypatch, external):
    monkeypatch.setattr('app.config.get_settings', lambda: _settings(external))


def test_health_uses_local_workers_when_not_external(monkeypatch):
    _patch_settings(monkeypatch, False)
    monkeypatch.setattr('app.services.runtime_heartbeats.worker_heartbeat_status',
        lambda service: {'ok': True, 'state': 'online', 'online_workers': 4, 'expected_workers': 4})

    result = asyncio.run(gem_radar.health())

    assert result['state'] == 'online' and 'source' not in result


def test_health_reports_the_standalone_workers_in_external_mode(monkeypatch):
    _patch_settings(monkeypatch, True)
    monkeypatch.setattr('app.services.runtime_heartbeats.worker_heartbeat_status',
        lambda service: {'ok': False, 'state': 'degraded', 'online_workers': 0, 'expected_workers': 0})
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={'ok': True, 'state': 'online', 'online_workers': 4, 'expected_workers': 4})

    real = httpx.AsyncClient
    monkeypatch.setattr(gem_radar.httpx, 'AsyncClient',
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))

    result = asyncio.run(gem_radar.health())

    assert seen == ['http://127.0.0.1:18000/api/gem-radar/health']
    assert result['ok'] is True and result['online_workers'] == 4 and result['source'] == 'standalone'


def test_health_is_degraded_when_the_standalone_is_unreachable(monkeypatch):
    _patch_settings(monkeypatch, True)
    monkeypatch.setattr('app.services.runtime_heartbeats.worker_heartbeat_status',
        lambda service: {'ok': False, 'state': 'degraded', 'online_workers': 0, 'expected_workers': 0})

    def handler(request):
        raise httpx.ConnectError('refused')

    real = httpx.AsyncClient
    monkeypatch.setattr(gem_radar.httpx, 'AsyncClient',
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))

    result = asyncio.run(gem_radar.health())

    assert result['ok'] is False and result['state'] == 'degraded'
    assert result['source'] == 'standalone_unreachable'
