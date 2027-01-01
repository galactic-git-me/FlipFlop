"""The DEV read token opens the Playbook reads, and nothing else."""

import httpx
import pytest
import pytest_asyncio

from app.config import get_settings
from app.database import get_db
from app.main import app
from app.models.admin_user import AdminUser
from app.models.manual_build import ManualBuild
from app.services.admin_auth_service import create_admin_access_token

READ_TOKEN = "unit-test-read-token-0123456789abcdef"
PLAYBOOK = "/api/commerce-intelligence/playbook-service"
READS = [
    "/api/manual-builds/",
    "/api/curated-builds",
    f"{PLAYBOOK}/proposals",
    f"{PLAYBOOK}/automation",
    f"{PLAYBOOK}/refresh/jobs/active",
]


@pytest_asyncio.fixture
async def client(db, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "dev")
    monkeypatch.setattr(settings, "dev_loopback_admin_auth", False)
    monkeypatch.setattr(settings, "admin_jwt_secret", "unit-test-signing-key-0123456789abcdef")
    monkeypatch.setattr(settings, "admin_read_token", READ_TOKEN)
    db.add(AdminUser(id=7, email="admin@example.com", password_hash="unused", name="Admin", role="owner"))
    await db.commit()

    async def _db():
        yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, _db)
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:4311") as session:
        yield session


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
@pytest.mark.parametrize("path", READS)
async def test_reads_accept_admin_and_read_token_and_refuse_everyone_else(client, path):
    signed_in = await client.get(path, headers=bearer(create_admin_access_token(7)))
    connector = await client.get(path, headers=bearer(READ_TOKEN))
    assert (signed_in.status_code, connector.status_code) == (200, 200)
    if not path.endswith("/automation"):
        assert connector.json() == signed_in.json()
    for headers in ({}, bearer("wrong"), bearer(READ_TOKEN + "x"), bearer(create_admin_access_token(999))):
        assert (await client.get(path, headers=headers)).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/manual-builds/999", f"{PLAYBOOK}/proposals/999", f"{PLAYBOOK}/refresh/missing"])
async def test_detail_reads_pass_authentication(client, path):
    assert (await client.get(path, headers=bearer(READ_TOKEN))).status_code == 404


@pytest.mark.asyncio
async def test_build_detail_hides_the_buyer_from_the_read_token(client, db):
    private = {
        "buyer_name": "Buyer",
        "buyer_address_json": {"line1": "1 Street"},
        "shipping_label_url": "https://labels.example/1.pdf",
        "tracking_number": "TRACK-1",
        "ebay_order_id": "ORDER-1",
        "parcel2go_order_id": "P2G-1",
    }
    db.add(ManualBuild(id=1, name="Shipped build", **private))
    await db.commit()
    signed_in = (await client.get("/api/manual-builds/1", headers=bearer(create_admin_access_token(7)))).json()
    connector = (await client.get("/api/manual-builds/1", headers=bearer(READ_TOKEN))).json()
    assert {key: signed_in[key] for key in private} == private
    assert connector == {**signed_in, **dict.fromkeys(private)}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", f"{PLAYBOOK}/refresh"),
        ("POST", f"{PLAYBOOK}/rebuild"),
        ("POST", f"{PLAYBOOK}/proposals/1/approve"),
        ("POST", "/api/curated-builds/segments"),
        ("DELETE", "/api/manual-builds/1"),
        ("GET", "/api/manual-builds/dispatch-zone"),
        ("GET", "/api/admin/auth/me"),
        ("GET", "/api/growth/approvals"),
    ],
)
async def test_read_token_cannot_write_or_read_other_admin_data(client, method, path):
    response = await client.request(method, path, headers=bearer(READ_TOKEN))
    assert response.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("environment", ["production", "live", "staging", ""])
async def test_read_token_is_refused_outside_development(client, monkeypatch, environment):
    monkeypatch.setattr(get_settings(), "app_env", environment)
    assert (await client.get(READS[1], headers=bearer(READ_TOKEN))).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("configured", ["", "   ", "short-token"])
async def test_unset_or_short_read_token_is_refused(client, monkeypatch, configured):
    monkeypatch.setattr(get_settings(), "admin_read_token", configured)
    for supplied in (configured.strip() or "x", READ_TOKEN):
        assert (await client.get(READS[1], headers=bearer(supplied))).status_code == 401
