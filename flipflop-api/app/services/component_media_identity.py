"""Cases own exact media; other hardware owns one representative family asset."""
import zlib
from sqlalchemy import and_, or_, select, text
from app.models.catalogue import CatalogueVariant, PlaybookSlot
from app.models.listing import Listing
from app.models.component_3d_asset import Component3DAsset, AssetSubjectType
from app.services.component_family_classifier import classify_family, RAM_MANUFACTURERS, MOTHERBOARD_MANUFACTURERS

FAMILY_LABELS = {
    "cpu_amd": "AMD Ryzen CPUs", "cpu_amd_threadripper": "AMD Threadripper CPUs",
    "cpu_intel": "Intel CPUs",
    "gpu_nvidia": "NVIDIA GPUs", "gpu_amd": "AMD Radeon GPUs", "gpu_intel": "Intel Arc GPUs",
    **{f"ram_{key}": f"{label} RAM" for key, (label, _) in RAM_MANUFACTURERS.items()},
    "ram_generic": "Unbranded RAM",
    "storage_nvme_m2": "NVMe SSDs", "storage_sata_2_5": "SATA SSDs",
    **{f"motherboard_{key}": f"{label} motherboards" for key, (label, _) in MOTHERBOARD_MANUFACTURERS.items()},
    "psu_atx_standard": "ATX power supplies",
    "cooling_air_tower": "Air CPU coolers",
}


def media_family(category, title):
    category = "storage" if category == "storage_secondary" else category
    return None if category == "case" or category.startswith("os") else classify_family(category, title)


def media_key(category, title, listing_id, case_catalogue_id=None):
    category = "storage" if category == "storage_secondary" else category
    if category == "case" and case_catalogue_id is not None:
        # Every supplier listing of one case product shares its photos and model
        # through the case_catalogue row, instead of one model per listing.
        return category, f"case_catalogue_{case_catalogue_id}"
    if category in {"case", "wireless_adapter"}:
        # Wireless adapters have meaningfully different shapes (PCIe cards,
        # USB dongles, external antenna bases). Keep their approved media and
        # generated models scoped to the exact product until a safe shared
        # family can be identified.
        return category, f"{category}_product_{listing_id}"
    return (category, media_family(category, title) or f"{category}_unclassified")


def family_label(key):
    return FAMILY_LABELS.get(key, key.replace("_", " ").capitalize())


def _best_asset(assets):
    return next((a for a in assets if a.get("is_active") and a.get("status") == "final" and a.get("model_file_available", True)),
        next((a for a in assets if a.get("model_file_available")),
            next((a for a in assets if a.get("glb_ref")), assets[0] if assets else None)))


def _photo_source(owner, members):
    """The member whose photo the shared row shows: approved and usable first,
    so an owner chosen for its model but lacking photos cannot hide a sibling's."""
    def usable(row):
        return bool(row.get("main_photo_url") or row.get("listing_image_urls"))
    if owner.get("main_photo_approved") and usable(owner):
        return owner
    return next((row for row in members if row.get("main_photo_approved") and usable(row)),
        owner if usable(owner) else next((row for row in members if usable(row)), owner))


def _shared_case_row(key, members):
    """One inventory row for a case product, however many listings supply it."""
    # Newest version first, the order the storefront and Playbook gate serve in,
    # so the row an operator reviews is the model customers actually see.
    newest_first = sorted((row["asset"] for row in members if row.get("asset")),
        key=lambda a: (a.get("version") or 0, a.get("id") or 0), reverse=True)
    asset = _best_asset(newest_first)
    owner = next((row for row in members if asset and row.get("asset") is asset),
        next((row for row in members if row.get("main_photo_approved")), members[0]))
    photos = _photo_source(owner, members)
    galleries = list(dict.fromkeys(url for row in (photos, *members) for url in (row.get("listing_image_urls") or [])))
    return {**owner, "main_photo_url": photos.get("main_photo_url"),
        "main_photo_approved": photos.get("main_photo_approved"), "listing_image_urls": galleries,
        "media_scope": "product", "media_family_key": key,
        "product_count": len({row["listing_id"] for row in members}),
        "variant_ids": list(dict.fromkeys(v for row in members for v in row["variant_ids"])),
        "member_listing_ids": list(dict.fromkeys(row["listing_id"] for row in members)),
        "asset": asset}


def group_media_inventory(rows, family_assets=()):
    groups = {}
    for row in rows:
        if row["category"].startswith("os"):
            continue
        groups.setdefault(media_key(row["category"], row["title"], row["listing_id"], row.get("case_catalogue_id")), []).append(row)
    result = []
    for (category, key), members in groups.items():
        if category == "case":
            if key.startswith("case_catalogue_"):
                result.append(_shared_case_row(key, members))
            else:
                result.extend({**row, "media_scope": "product", "product_count": 1} for row in members)
            continue
        owner = next((row for row in members if (row.get("asset_media_review") or {}).get("media_family_key") == key), members[0])
        assets = [a for a in family_assets if a.get("category") == category and a.get("family_key") == key]
        assets.extend(row["asset"] for row in members if row.get("asset"))
        asset = _best_asset(assets)
        display_title = owner["title"] if key == f"{category}_product_{owner['listing_id']}" else family_label(key)
        owner_review = owner.get("asset_media_review") or {}
        approval_scope_matches = owner_review.get("media_family_key") == key or (
            category == "wireless_adapter"
            and owner_review.get("media_family_key") == "wireless_adapter_unclassified"
        )
        result.append({**owner, "title": display_title, "sample_product_title": owner["title"],
            "media_scope": "family", "media_family_key": key,
            "product_count": len({row["listing_id"] for row in members}),
            "variant_ids": list(dict.fromkeys(v for row in members for v in row["variant_ids"])),
            "member_listing_ids": list(dict.fromkeys(row["listing_id"] for row in members)),
            "main_photo_approved": bool(owner.get("main_photo_approved") and approval_scope_matches),
            "asset": asset})
    return sorted(result, key=lambda row: (row["category"], row["title"]))


async def media_members(db, variant, *, lock=False):
    slot = await db.get(PlaybookSlot, variant.slot_id)
    listing = await db.get(Listing, variant.listing_id)
    category, key = media_key(slot.slot_type, listing.title, listing.id, listing.case_catalogue_id)
    if lock:
        number = zlib.crc32(f"{category}:{key}".encode()) & 0x7fffffff
        await db.execute(text("SELECT pg_advisory_xact_lock(61312, :key)"), {"key": number})
    rows = (await db.execute(select(CatalogueVariant, Listing, PlaybookSlot)
        .join(Listing, Listing.id == CatalogueVariant.listing_id)
        .join(PlaybookSlot, PlaybookSlot.id == CatalogueVariant.slot_id)
        .where(PlaybookSlot.slot_type.in_(("storage", "storage_secondary") if category == "storage" else (category,)))
        .order_by(CatalogueVariant.id))).all()
    members = [v for v, item, s in rows if media_key(s.slot_type, item.title, item.id, item.case_catalogue_id) == (category, key)
        and not (item.raw_specs or {}).get("catalogue_deleted")]
    if lock and members:
        members = list((await db.execute(select(CatalogueVariant).where(CatalogueVariant.id.in_([v.id for v in members]))
            .order_by(CatalogueVariant.id).with_for_update().execution_options(populate_existing=True))).scalars())
    return category, key, members


def media_asset_filter(category, family_key, variant_ids):
    legacy = and_(Component3DAsset.subject_type == AssetSubjectType.VARIANT,
        Component3DAsset.subject_id.in_(variant_ids))
    if category == "case":
        return legacy
    return or_(legacy, and_(Component3DAsset.subject_type == AssetSubjectType.CATEGORY_GENERIC,
        Component3DAsset.category == category, Component3DAsset.family_key == family_key))


async def inherit_family_media_reviews(db):
    rows = (await db.execute(select(CatalogueVariant, Listing, PlaybookSlot)
        .join(Listing, Listing.id == CatalogueVariant.listing_id)
        .join(PlaybookSlot, PlaybookSlot.id == CatalogueVariant.slot_id)
        .where(CatalogueVariant.status.in_(("active", "pending_review")))
        .order_by(CatalogueVariant.id))).all()
    groups = {}
    for variant, listing, slot in rows:
        if slot.slot_type == "case" or slot.slot_type.startswith("os") or (listing.raw_specs or {}).get("catalogue_deleted"):
            continue
        groups.setdefault(media_key(slot.slot_type, listing.title, listing.id), []).append(variant)
    count = 0
    for (_, family), members in groups.items():
        review = next((v.asset_media_review for v in members if (v.asset_media_review or {}).get("media_family_key") == family
            and (v.asset_media_review or {}).get("status") in {"approved", "auto_included"}), None)
        if not review:
            continue
        for variant in members:
            if variant.curated_for_builds and variant.asset_media_review != review:
                variant.asset_media_review = dict(review)
                count += 1
    await db.flush()
    return count
