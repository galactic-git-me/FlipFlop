"""Link supplier case listings to their case_catalogue product.

Read-only report by default. ``--apply`` writes ``listings.case_catalogue_id`` and
is restricted to the DEV database. Only exact, unambiguous matches are written.
"""
import argparse
import asyncio
import json

from sqlalchemy import select, update

from app.config import get_settings
from app.database import AsyncSessionLocal, engine
from app.models.catalogue import CaseCatalogue, CatalogueVariant, PlaybookSlot
from app.models.listing import Listing
from app.services.case_product_linking import CatalogueRef, ListingRef, group_listings_by_product, plan_links

IN_SCOPE_STATUSES = ("active", "pending_review")


async def main(apply: bool) -> None:
    if apply and get_settings().app_env.lower() != "dev":
        raise SystemExit("--apply is restricted to the DEV database")
    async with AsyncSessionLocal() as db:
        listing_ids = select(CatalogueVariant.listing_id).join(PlaybookSlot, PlaybookSlot.id == CatalogueVariant.slot_id).where(
            PlaybookSlot.slot_type == "case", CatalogueVariant.status.in_(IN_SCOPE_STATUSES)
        )
        listings = (await db.execute(select(Listing).where(Listing.id.in_(listing_ids)))).scalars().all()
        refs = [ListingRef(l.id, l.title or "", l.case_brand, l.case_model, l.case_catalogue_id) for l in listings]
        catalogue = (await db.execute(select(CaseCatalogue))).scalars().all()
        plan = plan_links(refs, [CatalogueRef(c.id, c.name, c.brand) for c in catalogue])
        groups = group_listings_by_product(refs, plan.links)
        titles = {r.listing_id: r.title for r in refs}
        summary = {
            "in_scope_listings": len(refs),
            "already_linked": plan.already_linked,
            "to_link": len(plan.links),
            "via_sibling_listing": plan.via_sibling,
            "via_catalogue_name": plan.via_catalogue_name,
            "ambiguous": len(plan.ambiguous),
            "too_generic": len(plan.generic),
            "unmatched": len(plan.unmatched),
            "products": len(groups),
            "products_shared_by_2plus_listings": sum(1 for ids in groups.values() if len(ids) > 1),
        }
        print(json.dumps(summary, indent=2))
        for label, ids in (("AMBIGUOUS", list(plan.ambiguous)), ("TOO GENERIC", plan.generic), ("UNMATCHED", plan.unmatched)):
            for listing_id in ids[:40]:
                extra = f" -> {plan.ambiguous[listing_id]}" if label == "AMBIGUOUS" else ""
                print(f"{label} {listing_id}: {titles[listing_id][:110]}{extra}")
        if apply and plan.links:
            for listing_id, catalogue_id in plan.links.items():
                await db.execute(update(Listing).where(Listing.id == listing_id, Listing.case_catalogue_id.is_(None)).values(case_catalogue_id=catalogue_id))
            await db.commit()
            print(f"linked {len(plan.links)} listings")
    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    asyncio.run(main(parser.parse_args().apply))
