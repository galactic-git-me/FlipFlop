"""Dev-only, loopback-only admin login: issues a real admin JWT without a password."""

from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from app.database import get_db
from app.routes import admin_auth
from app.services import admin_auth_service

LOOPBACK = ("127.0.0.1", 50000)
REMOTE = ("203.0.113.7", 50000)
LOCAL_KEY = "synthetic-unit-test-key"
LOCAL_HEADERS = {"X-FlipFlop-Local-Admin": LOCAL_KEY}
LOCAL_API = "http://127.0.0.1:4311"


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value

    def scalars(self):
        return SimpleNamespace(first=lambda: self._value)


class _FakeDb:
    def __init__(self, admin):
        self._admin = admin

    async def execute(self, _stmt):
        return _Result(self._admin)

    def add(self, _obj):
        return None

    async def commit(self):
        return None


ADMIN = SimpleNamespace(id=7, email="admin@example.com", name="Dev Admin", role="admin", is_active=True, last_login=None, updated_at=None)


def _settings(app_env="dev"):
    return SimpleNamespace(
        app_env=app_env,
        dev_loopback_admin_auth=False,
        admin_read_token="",
        admin_jwt_secret="x" * 40,
        secret_key="y" * 40,
        jwt_algorithm="HS256",
    )


@pytest.fixture
def make_client(monkeypatch):
    def _make(settings, admin=ADMIN, client_addr=LOOPBACK, listener=LOCAL_API, key=LOCAL_KEY):
        if key is None:
            monkeypatch.delenv("FLIPFLOP_LOCAL_ADMIN_KEY", raising=False)
        else:
            monkeypatch.setenv("FLIPFLOP_LOCAL_ADMIN_KEY", key)
        monkeypatch.setattr(admin_auth, "get_settings", lambda: settings)
        monkeypatch.setattr(admin_auth_service, "settings", settings)
        app = FastAPI()
        app.include_router(admin_auth.router, prefix="/api")

        async def _db():
            yield _FakeDb(admin)

        app.dependency_overrides[get_db] = _db
        transport = httpx.ASGITransport(app=app, client=client_addr)
        return httpx.AsyncClient(transport=transport, base_url=listener)

    return _make


@pytest.mark.asyncio
async def test_dev_login_issues_token_accepted_by_me_endpoint(make_client):
    async with make_client(_settings()) as client:
        res = await client.post("/api/admin/auth/dev-login", json={"email": "Admin@example.com"}, headers=LOCAL_HEADERS)
        assert res.status_code == 200
        token = res.json()["access_token"]
        assert token.count(".") == 2  # real JWT, not a placeholder

        me = await client.get("/api/admin/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        assert me.json()["email"] == ADMIN.email


@pytest.mark.asyncio
async def test_dev_login_refused_from_non_loopback(make_client):
    async with make_client(_settings(), client_addr=REMOTE) as client:
        res = await client.post("/api/admin/auth/dev-login", json={"email": ADMIN.email}, headers=LOCAL_HEADERS)
        assert res.status_code == 404


@pytest.mark.asyncio
async def test_dev_login_refused_outside_dev_env(make_client):
    async with make_client(_settings(app_env="production")) as client:
        res = await client.post("/api/admin/auth/dev-login", json={"email": ADMIN.email}, headers=LOCAL_HEADERS)
        assert res.status_code == 404


@pytest.mark.asyncio
async def test_dev_login_refused_without_launcher_key(make_client):
    async with make_client(_settings(), key=None) as client:
        res = await client.post("/api/admin/auth/dev-login", json={"email": ADMIN.email}, headers=LOCAL_HEADERS)
        assert res.status_code == 404


@pytest.mark.asyncio
async def test_dev_login_unknown_email_is_401(make_client):
    async with make_client(_settings(), admin=None) as client:
        res = await client.post("/api/admin/auth/dev-login", json={"email": "nobody@example.com"}, headers=LOCAL_HEADERS)
        assert res.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{}, {"X-FlipFlop-Local-Admin": "wrong"}])
async def test_dev_login_refused_without_matching_launcher_key(make_client, headers):
    async with make_client(_settings()) as client:
        res = await client.post("/api/admin/auth/dev-login", json={"email": ADMIN.email}, headers=headers)
        assert res.status_code == 404


@pytest.mark.asyncio
async def test_dev_login_refused_on_other_listener(make_client):
    async with make_client(_settings(), listener="http://127.0.0.1:8000") as client:
        res = await client.post("/api/admin/auth/dev-login", json={"email": ADMIN.email}, headers=LOCAL_HEADERS)
        assert res.status_code == 404
