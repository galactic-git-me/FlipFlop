from types import SimpleNamespace

import pytest
from sqlalchemy.sql.elements import TextClause

from app.services import catalogue_cpk


class Result:
    def __init__(self, *, rows=(), scalars=(), rowcount=0):
        self._rows = list(rows)
        self._scalars = list(scalars)
        self.rowcount = rowcount

    def mappings(self):
        return self

    def scalars(self):
        return self

    def all(self):
        return self._rows if self._rows else self._scalars

    def first(self):
        rows = self.all()
        return rows[0] if rows else None


@pytest.mark.asyncio
async def test_observation_cpk_metadata_comes_from_listing_identity_table(monkeypatch):
    asin = "B0CPU7800X"
    cpk = "cpu-7800x3d"
    identity = {
        "category": "cpu", "brand": "AMD", "model": "7800X3D", "specs": {},
        "extraction_method": "identifier_registry",
    }
    observation = SimpleNamespace(
        id=1, asin=asin, category="cpu", title="AMD Ryzen 7 7800X3D",
        price=289.0, url=f"https://www.amazon.co.uk/dp/{asin}", cpk=cpk,
        product_capture=None,
    )
    statements = []

    class Database:
        info = {}

        async def commit(self):
            return None

        async def execute(self, statement, _params=None):
            if not isinstance(statement, TextClause):
                return Result(scalars=[observation])
            sql = str(statement)
            statements.append(sql)
            if "SELECT DISTINCT ON (l.id)" in sql:
                return Result()
            if "WHERE listing_id = ANY(:asins)" in sql or "WHERE EXISTS (" in sql:
                return Result()
            if "SELECT DISTINCT ON (asin) asin, cpk" in sql:
                return Result(rows=[{"asin": asin, "cpk": cpk}])
            if "SELECT DISTINCT cpk, cpk_data, cpk_confidence" in sql:
                return Result(rows=[{"cpk": cpk, "cpk_data": identity, "cpk_confidence": 1.0}])
            if "SELECT product_capture FROM amazon_bestseller_observations" in sql:
                return Result(rows=[{"product_capture": {
                    "status": "captured", "url": f"https://www.amazon.co.uk/dp/{asin}",
                    "observed_at": "2026-12-10T12:00:00Z", "attempted_at": "2026-12-10T11:59:00Z",
                    "item_gbp": 289.0, "product_properties": {"Manufacturer Part Number": "7800X3D"},
                }}])
            if "FROM amazon_bestseller_observations observation" in sql:
                assert "JOIN gem_radar_listing_cpk identity ON identity.cpk = observation.cpk" in sql
                assert "observation.cpk_data" not in sql
                assert "observation.cpk_confidence" not in sql
                return Result(rows=[{"asin": asin, "cpk": cpk,
                    "cpk_data": identity, "cpk_confidence": 1.0}])
            if "SELECT DISTINCT cpk, cpk_data" in sql:
                return Result()
            if "INSERT INTO gem_radar_listing_cpk" in sql or "UPDATE amazon_bestseller_observations" in sql:
                if "SET cpk = :cpk, product_capture" in sql:
                    saved = __import__("json").loads(_params["capture"])
                    assert saved["observed_at"] == "2026-12-10T12:00:00Z"
                    assert saved["attempted_at"] == "2026-12-10T11:59:00Z"
                    assert saved["mpn"] == "7800X3D"
                    assert "identifiers" not in saved
                return Result(rowcount=1)
            raise AssertionError(f"Unexpected SQL: {sql}")

    monkeypatch.setattr(
        "app.gem_radar.product_identity_registry.registry_available",
        _async_value(False),
    )

    result = await catalogue_cpk.reconcile_active_catalogue_cpks(Database(), allow_model_extraction=False)

    assert result["asin_matched"] == 1
    assert result["updated"] == 1
    assert any("SELECT DISTINCT ON (asin) asin, cpk" in sql for sql in statements)
    assert not any("observation.cpk_data" in sql for sql in statements)


@pytest.mark.asyncio
async def test_proposed_new_strong_identifier_is_persisted_before_matching(monkeypatch):
    product = {
        "listing_pk": 41, "external_id": "supplier:cpu-41", "url": "https://shop.example/cpu-41",
        "title": "AMD Ryzen 7 7800X3D", "price": 289.0, "raw_specs": {},
        "roles": ["cpu"], "current_cpk": None, "current_data": None,
        "current_confidence": None,
    }
    identity = {
        "category": "cpu", "brand": "AMD", "model": "Ryzen 7 7800X3D", "specs": {},
        "extraction_method": "identifier_registry",
    }
    resolver_calls = []

    async def resolve_identifiers(_db, *, persist, **_kwargs):
        resolver_calls.append(persist)
        if not persist:
            return {"status": "proposed_new", "claims": [{"kind": "mpn", "value": "7800X3D"}]}
        return {"status": "new", "cpk": "cpu-7800x3d", "data": identity,
            "claims": [{"kind": "mpn", "value": "7800X3D"}]}

    class Database:
        info = {}

        async def commit(self):
            return None

        async def execute(self, statement, _params=None):
            if not isinstance(statement, TextClause):
                return Result()
            sql = str(statement)
            if "SELECT DISTINCT ON (l.id)" in sql:
                return Result(rows=[product])
            if "SELECT DISTINCT cpk, cpk_data" in sql:
                return Result()
            if "INSERT INTO gem_radar_listing_cpk" in sql:
                return Result(rowcount=1)
            raise AssertionError(f"Unexpected SQL: {sql}")

    monkeypatch.setattr(
        "app.gem_radar.product_identity_registry.resolve_identifiers",
        resolve_identifiers,
    )
    monkeypatch.setattr(catalogue_cpk, "extract_cpk", _unexpected_extraction)

    result = await catalogue_cpk.reconcile_active_catalogue_cpks(Database(), allow_model_extraction=False)

    assert resolver_calls == [False, True]
    assert result["identifier_matched"] == 1
    assert result["updated"] == 1


@pytest.mark.asyncio
async def test_persistent_identifier_deferred_does_not_abort_reconciliation(monkeypatch):
    product = {
        "listing_pk": 42, "external_id": "supplier:cpu-42", "url": "https://shop.example/cpu-42",
        "title": "AMD Ryzen 7 7800X3D", "price": 289.0, "raw_specs": {},
        "roles": ["cpu"], "current_cpk": None, "current_data": None,
        "current_confidence": None,
    }
    calls = []

    async def resolve_identifiers(_db, *, persist, **_kwargs):
        calls.append(persist)
        if not persist:
            return {"status": "matched", "cpk": "cpu-7800x3d", "data": {
                "category": "cpu", "brand": "AMD", "model": "Ryzen 7 7800X3D", "specs": {}},
                "claims": [{"kind": "mpn", "value": "7800X3D"}]}
        return {"status": "deferred", "reason": "identifier_busy"}

    class Database:
        info = {}

        async def commit(self):
            return None

        async def execute(self, statement, _params=None):
            if not isinstance(statement, TextClause):
                return Result()
            sql = str(statement)
            if "SELECT DISTINCT ON (l.id)" in sql:
                return Result(rows=[product])
            if "SELECT DISTINCT cpk, cpk_data" in sql:
                return Result()
            raise AssertionError(f"Unexpected SQL: {sql}")

    monkeypatch.setattr("app.gem_radar.product_identity_registry.resolve_identifiers", resolve_identifiers)
    monkeypatch.setattr(catalogue_cpk, "extract_cpk", _unexpected_extraction)
    result = await catalogue_cpk.reconcile_active_catalogue_cpks(Database(), allow_model_extraction=False)

    assert calls == [False, True]
    assert result["deferred"] == 1
    assert result["updated"] == 0


def _async_value(value):
    async def result(*_args, **_kwargs):
        return value
    return result


async def _unexpected_extraction(*_args, **_kwargs):
    raise AssertionError("The strong identifier should resolve before free extraction")
