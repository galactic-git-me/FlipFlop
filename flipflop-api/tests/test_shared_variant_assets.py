from types import SimpleNamespace
import ast
from pathlib import Path

import pytest

from app.models.component_3d_asset import AssetSubjectType
from app.services.shared_variant_assets import final_assets_by_variant


def test_playbook_book_checks_final_assets_for_pending_proposals():
    source = Path(__file__).parents[1] / "app" / "services" / "playbook_book.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree)
             if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Name)
             and node.func.id == "final_assets_by_variant"]

    assert any(any(keyword.arg == "allow_pending_review"
                   and isinstance(keyword.value, ast.Constant)
                   and keyword.value.value is True
                   for keyword in call.keywords)
               for call in calls)


@pytest.mark.asyncio
async def test_pending_playbook_variant_can_resolve_approved_model_without_public_visibility():
    asset = SimpleNamespace(
        id=77,
        subject_type=AssetSubjectType.CATEGORY_GENERIC,
        category="cpu",
        family_key="cpu_amd",
        source_image_refs=[],
    )
    aliases = [
        (1, 11, "AMD Ryzen 5 9600X", "cpu", False, None),
        (2, 12, "AMD Ryzen 9 9950X", "cpu", False, None),
    ]

    class Database:
        def __init__(self):
            self.calls = 0

        async def execute(self, _query):
            self.calls += 1
            if self.calls % 2 == 1:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [asset]))
            return SimpleNamespace(all=lambda: aliases)

    active = SimpleNamespace(id=1, status="active", asset_media_review={})
    pending = SimpleNamespace(id=2, status="pending_review", asset_media_review={})

    public_models = await final_assets_by_variant(Database(), [active, pending])
    assert set(public_models) == {active.id}

    proposal_models = await final_assets_by_variant(
        Database(), [active, pending], allow_pending_review=True
    )
    assert set(proposal_models) == {active.id, pending.id}
    assert proposal_models[pending.id] is asset


def _case_asset(asset_id, subject_id):
    return SimpleNamespace(
        id=asset_id,
        subject_type=AssetSubjectType.VARIANT,
        subject_id=subject_id,
        category="case",
        family_key=None,
        source_image_refs=["https://example.test/a.jpg"],
    )


class _SharedCaseDatabase:
    def __init__(self, assets, aliases):
        self.assets, self.aliases, self.calls = assets, aliases, 0

    async def execute(self, _query):
        self.calls += 1
        if self.calls % 2 == 1:
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self.assets))
        return SimpleNamespace(all=lambda: self.aliases)


@pytest.mark.asyncio
async def test_listings_of_one_case_product_share_a_single_model():
    asset = _case_asset(90, subject_id=1)
    aliases = [
        (1, 11, "Fractal Design Pop Air Black", "case", False, 993),
        (2, 12, "Fractal Design Pop Air Black Tempered Glass", "case", False, 993),
    ]
    first = SimpleNamespace(id=1, status="active", asset_media_review={})
    sibling = SimpleNamespace(id=2, status="active", asset_media_review={})

    models = await final_assets_by_variant(_SharedCaseDatabase([asset], aliases), [first, sibling])

    assert models == {1: asset, 2: asset}


@pytest.mark.asyncio
async def test_unlinked_case_keeps_exact_photo_matching():
    asset = _case_asset(91, subject_id=1)
    aliases = [(1, 11, "Some Case", "case", False, None), (2, 12, "Some Case", "case", False, None)]
    own = SimpleNamespace(id=1, status="active", asset_media_review={
        "status": "approved", "model_image_urls": ["https://example.test/a.jpg"]})
    other = SimpleNamespace(id=2, status="active", asset_media_review={})

    models = await final_assets_by_variant(_SharedCaseDatabase([asset], aliases), [own, other])

    assert models == {1: asset}


@pytest.mark.asyncio
async def test_admin_view_can_show_a_hidden_variants_existing_model_but_public_cannot():
    asset = _case_asset(92, subject_id=1)
    aliases = [(1, 11, "Some Case", "case", False, 993)]
    hidden = SimpleNamespace(id=1, status="hidden", asset_media_review={})

    public = await final_assets_by_variant(_SharedCaseDatabase([asset], aliases), [hidden], allow_pending_review=True)
    admin = await final_assets_by_variant(
        _SharedCaseDatabase([asset], aliases), [hidden], allow_pending_review=True, include_hidden=True)

    assert public == {}
    assert admin == {1: asset}
