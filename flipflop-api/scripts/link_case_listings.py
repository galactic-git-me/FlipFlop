"""Link supplier case listings to their case_catalogue product.

Read-only report by default. ``--apply`` writes and is restricted to the DEV
database. It (1) links exact, unambiguous matches, (2) resolves listings that
fit several catalogue rows by their variant details, (3) creates hidden
catalogue rows for real cases that have none, and (4) rejects case variants
that belong to non-case listings. Anything uncertain is only reported.
"""
import argparse
import asyncio
import json
from collections import defaultdict

from sqlalchemy import select, update

from app.config import get_settings
from app.database import AsyncSessionLocal, engine
from app.models.catalogue import CaseCatalogue, CatalogueVariant, PlaybookSlot
from app.models.listing import Listing
from app.services.case_form_factor import UNKNOWN as UNKNOWN_FORM_FACTOR, infer_case_form_factor
from app.services.case_product_key import case_product_key
from app.services.case_product_linking import (
    CatalogueRef,
    ListingRef,
    brand_from_title,
    clean_case_title,
    group_listings_by_product,
    plan_links,
    resolve_by_title,
)

IN_SCOPE_STATUSES = ("active", "pending_review")
REVIEWER = "claude-code-case-linking"


async def main(apply: bool) -> None:
    if apply and get_settings().app_env.lower() != "dev":
        raise SystemExit("--apply is restricted to the DEV database")
    async with AsyncSessionLocal() as db:
        scope = (await db.execute(
            select(CatalogueVariant, PlaybookSlot.slot_type)
            .join(PlaybookSlot, PlaybookSlot.id == CatalogueVariant.slot_id)
            .where(CatalogueVariant.listing_id.in_(
                select(CatalogueVariant.listing_id).join(PlaybookSlot, PlaybookSlot.id == CatalogueVariant.slot_id)
                .where(PlaybookSlot.slot_type == "case", CatalogueVariant.status.in_(IN_SCOPE_STATUSES))
            ))
        )).all()
        slots_by_listing: dict[int, set[str]] = defaultdict(set)
        case_variants: dict[int, list[CatalogueVariant]] = defaultdict(list)
        for variant, slot_type in scope:
            slots_by_listing[variant.listing_id].add(slot_type)
            if slot_type == "case":
                case_variants[variant.listing_id].append(variant)

        listings = {l.id: l for l in (await db.execute(select(Listing).where(Listing.id.in_(list(slots_by_listing))))).scalars()}
        misfiled = sorted(i for i, slots in slots_by_listing.items() if slots - {"case"})
        real = [i for i in listings if i not in set(misfiled)]
        refs = [ListingRef(i, listings[i].title or "", listings[i].case_brand, listings[i].case_model,
                           listings[i].case_catalogue_id) for i in real]
        catalogue = (await db.execute(select(CaseCatalogue))).scalars().all()
        catalogue_names = {c.id: c.name for c in catalogue}
        plan = plan_links(refs, [CatalogueRef(c.id, c.name, c.brand) for c in catalogue])

        resolved: dict[int, tuple[int, dict[int, float]]] = {}
        for listing_id, candidate_ids in plan.ambiguous.items():
            winner, scores = resolve_by_title(listings[listing_id].title or "", {c: catalogue_names[c] for c in candidate_ids})
            if winner is not None:
                resolved[listing_id] = (winner, scores)
        still_ambiguous = [i for i in plan.ambiguous if i not in resolved]

        to_create: dict[str, list[int]] = defaultdict(list)
        for listing_id in plan.unmatched:
            listing = listings[listing_id]
            to_create[case_product_key(listing.title or "", listing.case_brand, listing.case_model)].append(listing_id)

        links = {**plan.links, **{i: w for i, (w, _) in resolved.items()}}
        groups = group_listings_by_product(refs, links)
        print(json.dumps({
            "in_scope_listings": len(listings),
            "already_linked": plan.already_linked,
            "linked_by_exact_match": len(plan.links),
            "linked_by_variant_details": len(resolved),
            "still_ambiguous": len(still_ambiguous),
            "new_catalogue_rows_needed": len(to_create),
            "listings_getting_new_rows": sum(len(v) for v in to_create.values()),
            "misfiled_non_case_listings": len(misfiled),
            "too_generic": len(plan.generic),
            "products_shared_by_2plus_listings_after": sum(1 for ids in groups.values() if len(ids) > 1),
        }, indent=2))
        for listing_id, (winner, scores) in resolved.items():
            print(f"RESOLVED {listing_id} -> {winner} {scores}: {listings[listing_id].title[:100]}")
        for listing_id in still_ambiguous:
            print(f"AMBIGUOUS {listing_id}: {listings[listing_id].title[:120]} -> {plan.ambiguous[listing_id]}")
        for key, ids in to_create.items():
            print(f"NEW ROW for {ids}: {clean_case_title(listings[ids[0]].title)[:110]}")
        for listing_id in misfiled:
            print(f"MISFILED {listing_id} slots={sorted(slots_by_listing[listing_id])}: {listings[listing_id].title[:90]}")
        for listing_id in plan.generic:
            print(f"GENERIC {listing_id}: {listings[listing_id].title[:90]}")
        if not apply:
            await engine.dispose()
            return

        for listing_id, catalogue_id in links.items():
            await db.execute(update(Listing).where(Listing.id == listing_id, Listing.case_catalogue_id.is_(None))
                             .values(case_catalogue_id=catalogue_id))
        for ids in to_create.values():
            first = listings[ids[0]]
            title = clean_case_title(first.title)
            row = CaseCatalogue(
                name=title, brand=brand_from_title(title),
                form_factor=infer_case_form_factor(title) or UNKNOWN_FORM_FACTOR,
                rrp_gbp=float(first.price or 0), status="hidden",
                images=[url for url in (first.image_urls or []) if isinstance(url, str)][:8],
                notes=f"Created from supplier listing {first.id}; product facts await source collection",
            )
            db.add(row)
            await db.flush()
            await db.execute(update(Listing).where(Listing.id.in_(ids), Listing.case_catalogue_id.is_(None))
                             .values(case_catalogue_id=row.id))
        for listing_id in misfiled:
            for variant in case_variants.get(listing_id, []):
                if variant.status != "rejected":
                    variant.status = "rejected"
                    variant.reject_reason = "not_a_case_listing"
                    variant.reviewed_by = REVIEWER
        await db.commit()
        print("applied")
    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    asyncio.run(main(parser.parse_args().apply))
