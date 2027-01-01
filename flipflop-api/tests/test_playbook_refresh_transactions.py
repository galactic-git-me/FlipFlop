"""Playbook refresh transaction and time-budget behaviour (issue #464).

The transaction tests use the disposable PostgreSQL test database, because the
failure comes from PostgreSQL closing a real connection. Rows are synthetic and
prove transaction handling only, never supplier prices or stock.
"""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.database import engine as app_engine
from app.models.listing import Listing
from app.services import playbook_product_capture, playbook_service

IDLE_LIMIT_MS = 300


@pytest_asyncio.fixture
async def impatient_sessions():
    """Sessions whose connections PostgreSQL closes when idle in a transaction."""
    engine = create_async_engine(app_engine.url, poolclass=NullPool, connect_args={
        'server_settings': {'idle_in_transaction_session_timeout': str(IDLE_LIMIT_MS)}})
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest_asyncio.fixture
async def capture_listing(impatient_sessions):
    url = f'https://www.computerorbit.com/transaction-test-{uuid4().hex}'
    async with impatient_sessions() as db:
        row = Listing(external_id='refresh-tx-' + uuid4().hex, source_id=0, source_name='computerorbit',
            title='Transaction test power supply', url=url, price=100, status='active',
            raw_specs={'playbook_requirement_discovery': {'source': 'test'}})
        db.add(row)
        await db.commit()
        listing_id = row.id
    yield SimpleNamespace(id=listing_id, url=url)
    async with impatient_sessions() as db:
        await db.execute(delete(Listing).where(Listing.id == listing_id))
        await db.commit()


def _slow_capture(seconds):
    async def capture(url, browser_runtime=None):
        await asyncio.sleep(seconds)
        now = datetime.now(timezone.utc).isoformat()
        return {'status': 'captured', 'url': url, 'title': 'Transaction test power supply',
            'item_gbp': '110.00', 'observed_at': now}
    return capture


@pytest.mark.asyncio
async def test_captures_slower_than_the_idle_transaction_limit_are_saved(
        monkeypatch, impatient_sessions, capture_listing):
    monkeypatch.setattr(playbook_product_capture, 'collect_product_capture',
        _slow_capture(IDLE_LIMIT_MS * 3 / 1000))

    async with impatient_sessions() as db:
        result = await playbook_product_capture.refresh_selected_product_facts(
            db, listing_ids=[capture_listing.id], force=True)
        await db.commit()

    assert result['captured'] == 1
    async with impatient_sessions() as db:
        assert float((await db.get(Listing, capture_listing.id)).price) == 110


@pytest.mark.asyncio
async def test_lost_connection_while_saving_is_reported_as_itself(
        monkeypatch, impatient_sessions, capture_listing):
    """Counting it as one failed listing hid the cause behind PendingRollbackError."""
    monkeypatch.setattr(playbook_product_capture, 'collect_product_capture', _slow_capture(0))

    async def lose_connection(db, *_args, **_kwargs):
        await db.execute(text('SELECT pg_terminate_backend(pg_backend_pid())'))

    monkeypatch.setattr(playbook_product_capture, 'persist_product_source_capture', lose_connection)

    async with impatient_sessions() as db:
        with pytest.raises(DBAPIError) as raised:
            await playbook_product_capture.refresh_selected_product_facts(
                db, listing_ids=[capture_listing.id], force=True)
    assert raised.value.connection_invalidated


@pytest.fixture
def stubbed_sources(monkeypatch):
    """Replace every remote collection stage; leave the proposal stage real."""
    async def nothing(*_args, **_kwargs):
        return {}
    for target in ('app.services.amazon_bestsellers.scrape_amazon_component_bestsellers',
            'app.services.bestseller_catalogue_sync.sync_bestseller_catalogues',
            'app.services.playbook_product_capture.refresh_selected_product_facts',
            'app.services.playbook_product_capture.refresh_bestseller_identity_details',
            'app.services.playbook_requirement_sources.discover_missing_requirement_sources',
            'app.services.catalogue_cpk.reconcile_active_catalogue_cpks',
            'app.services.playbook_service.research_playbook_motherboard_specs'):
        monkeypatch.setattr(target, nothing)


def _cells_taking(seconds, calls):
    async def refresh(_db, _actor_id=0, progress=None, *, cell_ids=None, **options):
        cells = cell_ids or [row['id'] for row in playbook_service.definitions()['builds']]
        calls.append((cells, options))
        await asyncio.sleep(seconds * len(cells))
        return {'cells': len(cells), 'complete_hardware': len(cells), 'ready_for_approval': 0,
            'offers': [{'cell_id': cell} for cell in cells], 'catalogue_sync': {},
            'maintenance': {'published': [], 'restored': [], 'paused': [],
                'exceptions': [{'cell_id': cell, 'reason': 'test'} for cell in cells]}}
    return refresh


@pytest.mark.asyncio
async def test_refresh_gives_each_cell_its_own_time_budget(monkeypatch, stubbed_sources):
    calls = []
    monkeypatch.setattr(playbook_service, 'refresh_playbooks', _cells_taking(0.05, calls))
    # Ample for one cell, too short for all 24 together.
    monkeypatch.setattr(playbook_service, 'PLAYBOOK_PROPOSAL_REBUILD_TIMEOUT_SECONDS', 0.5)

    result = await playbook_service.run_playbook_refresh(0)

    authored = [row['id'] for row in playbook_service.definitions()['builds']]
    assert [cells for cells, _ in calls] == [[cell] for cell in authored]
    assert result['cells'] == result['complete_hardware'] == len(authored) == 24
    assert [row['cell_id'] for row in result['maintenance']['exceptions']] == authored
    # A refresh still maintains live offers, and does not repeat the identity
    # reconciliation it has just finished.
    assert all(options['maintain_live_offers'] is True for _, options in calls)
    assert all(options['reconcile_catalogue_cpks'] is False for _, options in calls)


@pytest.mark.asyncio
async def test_cell_timeout_names_the_cell(monkeypatch, stubbed_sources):
    monkeypatch.setattr(playbook_service, 'refresh_playbooks', _cells_taking(5, []))
    monkeypatch.setattr(playbook_service, 'PLAYBOOK_PROPOSAL_REBUILD_TIMEOUT_SECONDS', 0.05)
    first = playbook_service.definitions()['builds'][0]['id']

    with pytest.raises(TimeoutError, match=first):
        await playbook_service.run_playbook_refresh(0)
