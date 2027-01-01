"""Refresh exact-page stock and price for Playbook candidate listings (DEV only).

A candidate only counts as a current supplier when its exact product page was
captured as available within the last 24 hours. Chart captures carry no stock
and age out daily, so cells silently lose parts between rebuilds. This script
re-captures the stale candidates for the roles that most often drop out.

It never publishes or approves anything and only writes the listing's
``playbook_product_capture`` evidence through the existing capture service.

Usage (from flipflop-api/, project venv):
    python scripts/refresh_playbook_stock.py                  # dry run: list targets
    python scripts/refresh_playbook_stock.py --apply          # capture them
    python scripts/refresh_playbook_stock.py --apply --limit 300 --roles case ram --case-rank-limit 0
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_ROLES = ("case", "ram")
LEGACY_RAM = ("ddr3", "ddr4")
DEFAULT_CASE_RANK_LIMIT = 100  # 0 means every eligible case


def wanted(candidate: dict, roles: set[str], case_rank_limit: int = DEFAULT_CASE_RANK_LIMIT) -> bool:
    """A stale or unobserved candidate worth re-capturing."""
    from app.services.playbook_selection import _has_current_supplier

    role = candidate.get("role")
    if role not in roles or not candidate.get("source_url") or not candidate.get("listing_id"):
        return False
    title = str(candidate.get("title") or "").casefold()
    if role == "ram" and any(token in title for token in LEGACY_RAM):
        return False
    if role == "case":
        rank = candidate.get("rank")
        if case_rank_limit and (not rank or int(rank) > case_rank_limit):
            return False
    return not _has_current_supplier(candidate)


async def collect_targets(db, roles: set[str], case_rank_limit: int = DEFAULT_CASE_RANK_LIMIT) -> list[dict]:
    from sqlalchemy import select
    from app.models.playbook import Playbook
    from app.services import playbook_service as ps

    parents = (await db.execute(select(Playbook))).scalars().all()
    by_id: dict[int, dict] = {}
    for segment in sorted({row["segment"] for row in ps.definitions()["builds"]}):
        parent = next((p for p in parents if p.name == segment), None)
        if parent is None:
            continue
        for candidate in await ps._catalogue_candidates(db, parent.id, "curated", {}):
            if wanted(candidate, roles, case_rank_limit):
                by_id.setdefault(int(candidate["listing_id"]), candidate)
    return sorted(by_id.values(), key=lambda c: (c["role"], int(c.get("rank") or 10_000)))


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="capture the listed pages")
    parser.add_argument("--limit", type=int, default=60, help="maximum pages to capture")
    parser.add_argument("--roles", nargs="+", default=list(DEFAULT_ROLES))
    parser.add_argument("--case-rank-limit", type=int, default=DEFAULT_CASE_RANK_LIMIT,
                        help="only cases ranked within this Amazon rank; 0 = every eligible case")
    args = parser.parse_args()

    from app.config import get_settings
    from app.database import AsyncSessionLocal, engine
    from app.services.playbook_product_capture import refresh_selected_product_facts

    assert get_settings().app_env.lower() == "dev", "DEV only"
    async with AsyncSessionLocal() as db:
        targets = (await collect_targets(db, set(args.roles), args.case_rank_limit))[: args.limit]
        print(f"{len(targets)} stale candidate listings", flush=True)
        for c in targets:
            print(f"  {c['role']:<12} #{c['listing_id']:<6} rank={c.get('rank')} {str(c['title'])[:70]}", flush=True)
        if args.apply and targets:
            ids = {int(c["listing_id"]) for c in targets}
            result = await refresh_selected_product_facts(db, listing_ids=ids, limit=len(ids), force=True)
            await db.commit()
            print(json.dumps(result, default=str, indent=2), flush=True)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
