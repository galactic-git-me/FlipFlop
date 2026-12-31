"""Keep active catalogue products linked to their cross-vendor CPK identity.

ASIN is the exact Amazon product key. When it has no valid CPK, use an existing
specific identity, deterministic title resolution, then a local-only Qwen
fallback guarded by category, title and variant checks. Unresolved rows remain
unlinked rather than receiving a speculative identity. Catalogue status,
customer price and supplier evidence are not changed.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.gem_radar.cpk_pipeline import _deterministic_identity
from app.gem_radar.identity import resolve_identity
from app.gem_radar.opportunity_scoring import identity_gates
from app.gem_radar.product_identifiers import categories_compatible, extract_asin
from app.gem_radar.cpk_extractor import extract_cpk
from app.config import get_settings
from app.models.amazon_bestseller_observation import AmazonBestsellerObservation


_ROLE_CATEGORIES = {
    "cpu": {"cpu"},
    "gpu": {"gpu"},
    "motherboard": {"motherboard"},
    "ram": {"ram"},
    "storage": {"ssd", "storage"},
    "storage_secondary": {"ssd", "storage"},
    "psu": {"psu"},
    "cooling": {"cooler", "cooling"},
    "case": {"case"},
}
_GENERIC_MODELS = {"", "unknown", "undefined", "component", "chassis", "product", "thermalright"}
_GENERIC_BRANDS = {"", "unknown", "undefined", "mixed-brand", "generic", "unbranded"}
_GENERIC_CASE_MODEL_TOKENS = {
    "atx", "case", "chassis", "computer", "full", "gaming", "itx", "matx", "mid",
    "mini", "pc", "tower", "white", "black", "rgb", "argb", "glass",
}


def _normalise(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").casefold()).strip("-")


def identity_is_usable(title: str, data: dict, roles: set[str]) -> bool:
    from app.gem_radar.product_identifiers import identity_conflicts, identity_has_variant_evidence
    if (data.get("identity_status") == "conflict" or data.get("identity_conflict")
            or not identity_has_variant_evidence(title, data) or identity_conflicts(title, data)):
        return False
    category = str(data.get("category") or "").casefold()
    brand = _normalise(data.get("brand"))
    model = _normalise(data.get("model"))
    if not category or not brand or not model or brand in _GENERIC_BRANDS or model in _GENERIC_MODELS:
        return False
    if not any(categories_compatible(category, role_category)
               for role in roles for role_category in _ROLE_CATEGORIES.get(role, {role})):
        return False
    if "case" in roles:
        # Broad CPKs such as brand=APNX Creator C1 ChromaFlair, model=mid_tower_case
        # otherwise pass because every case title contains "tower" and "case".
        # A case identity must carry an actual model token in the model field.
        case_model_tokens = [token for token in _normalise(data.get("model") or "").split("-")
                             if token not in _GENERIC_CASE_MODEL_TOKENS]
        if not case_model_tokens or not all(token in re.sub(r"[^a-z0-9]", "", title.casefold())
                                             for token in case_model_tokens):
            return False
    # Exact ASIN is a strong product link, but it cannot repair a CPK that is
    # itself a family/accessory/bundle identity. Ignore only incomplete-data
    # warnings here; all substantive identity vetoes remain blocking.
    flags = identity_gates(title, data)
    if any(flag != "identity_incomplete" for flag in flags):
        return False
    if (data.get('extraction_method') in {'search_manufacturer_mpn','search_title_fallback'}
            and any(claim.get('kind') == 'mpn' and claim.get('value') == data.get('model')
                    for claim in data.get('identity_claims', []))):
        # The exact search-card/variant metadata can expose an MPN omitted
        # from the visible product name. The shared variant/brand vetoes above
        # still apply; requiring that code in the title would discard the link.
        return True
    title_key = re.sub(r"[^a-z0-9]", "", title.casefold())
    model_tokens = [token for token in model.split("-") if len(token) >= 3 or any(ch.isdigit() for ch in token)]
    numeric_tokens = [token for token in model_tokens if any(ch.isdigit() for ch in token)]
    # Exact model tokens are required where present; this rejects confidently
    # wrong model extractions while tolerating spacing and punctuation changes.
    if numeric_tokens and not all(token in title_key for token in numeric_tokens):
        return False
    if not numeric_tokens and not any(token in title_key for token in model_tokens):
        return False
    capacity_gb = (data.get("specs") or {}).get("capacity_gb")
    if capacity_gb is not None:
        try:
            expected = int(float(capacity_gb))
        except (ValueError, TypeError):
            return False
        capacities = re.findall(r"\b(\d+(?:\.\d+)?)\s*(tb|gb)\b", title.casefold())
        if capacities:
            title_capacities = {int(float(amount) * (1000 if unit == "tb" else 1)) for amount, unit in capacities}
            if expected not in title_capacities:
                return False
    return True


def _asin_for_listing(external_id: str, url: str | None) -> str | None:
    asin = extract_asin(url) or extract_asin(external_id)
    if asin:
        return asin
    match = re.fullmatch(r"amazon-(?:bestseller|requirement):([A-Z0-9]{10})", external_id, re.I)
    return match.group(1).upper() if match else None


def _captured_identity_fields(raw_specs: dict | None, url: str | None) -> dict[str, str]:
    """Read identifiers only from successful captures of this exact listing URL."""
    raw_specs = raw_specs if isinstance(raw_specs, dict) else {}
    captures = [
        raw_specs.get(key) for key in (
            "playbook_product_capture", "playbook_amazon_catalog_capture")
        if isinstance(raw_specs.get(key), dict)
        and raw_specs[key].get("status") == "captured"
        and raw_specs[key].get("url") == url
    ]
    if not captures:
        return {}

    def plain(value):
        if isinstance(value, list):
            return next((result for item in value if (result := plain(item))), "")
        if isinstance(value, dict):
            for key in ("value", "displayValue", "valueDisplay"):
                if key in value and (result := plain(value[key])):
                    return result
            return ""
        return str(value or "").strip()

    values = {}
    for capture in captures:
        properties = capture.get("product_properties") or capture.get("attributes") or {}
        if not isinstance(properties, dict):
            continue
        for key, value in properties.items():
            normalized = re.sub(r"[^a-z0-9]", "", str(key).casefold())
            values.setdefault(normalized, plain(value))

    def first(*keys):
        return next((values[key] for key in keys if values.get(key)), "")

    def direct(*keys):
        return next((str(capture[key]).strip() for capture in captures
                     for key in keys if capture.get(key)), "")

    result = {
        "brand": direct("product_brand", "brand") or first("brand", "manufacturer"),
        "mpn": direct("mpn") or first(
            "manufacturerpartnumber", "manufacturerspartnumber", "mpn",
            "partnumber", "mfrpartnumber", "manufacturercode"),
        "model_number": direct("model_number") or first(
            "modelnumber", "manufacturermodelnumber", "modelno", "modelcode"),
        "colour": direct("colour", "color") or first(
            "colour", "color", "casecolour", "casecolor", "finish"),
        "gtin": direct("gtin") or first(
            "gtin", "gtin12", "gtin13", "ean", "ean13", "upc", "upc12", "barcode"),
    }
    return {key: value for key, value in result.items() if value}


async def reconcile_active_catalogue_cpks(db: AsyncSession, *, allow_model_extraction: bool = True) -> dict[str, int]:
    """ASIN-first identity enrichment for every selected Curated product.

    Active, pending-review and retained hidden products in the selected range
    are considered, so CPK/vendor matching is ready before a bestseller is
    approved for sale. ASIN CPKs must be unique and
    category-valid. Missing ASIN links fall back to deterministic identity
    resolution and a free-only extractor for specific unresolved products.
    Paid model tiers are never used.
    """
    products = [dict(row) for row in (await db.execute(text("""
        SELECT DISTINCT ON (l.id)
               l.id AS listing_pk, l.external_id, l.url, l.title, l.price,
               MAX(l.raw_specs::text)::json AS raw_specs,
               array_agg(DISTINCT s.slot_type) AS roles,
               current.cpk AS current_cpk, current.cpk_data AS current_data,
               current.cpk_confidence AS current_confidence
        FROM catalogue_variants v
        JOIN playbook_slots s ON s.id = v.slot_id
        JOIN listings l ON l.id = v.listing_id
        LEFT JOIN gem_radar_listing_cpk current ON current.listing_id = l.external_id
        WHERE v.curated_for_builds IS TRUE
          AND v.status IN ('active','pending_review','hidden')
          AND l.status = 'active'
        GROUP BY l.id, l.external_id, l.url, l.title, l.price,
                 current.cpk, current.cpk_data, current.cpk_confidence
        ORDER BY l.id
    """))).mappings().all()]
    # Include current physical bestseller observations even when no curated
    # Playbook variant has selected that product yet.
    from app.services.amazon_bestsellers import bestseller_item_matches_category
    observations = (await db.execute(select(AmazonBestsellerObservation).where(
        AmazonBestsellerObservation.category.in_(
            ("cpu", "gpu", "ram", "storage", "motherboard", "psu", "cooler", "case")),
        AmazonBestsellerObservation.captured_at >= datetime.utcnow() - timedelta(hours=24),
    ).order_by(AmazonBestsellerObservation.category, AmazonBestsellerObservation.asin,
        AmazonBestsellerObservation.captured_at.desc(), AmazonBestsellerObservation.id.desc())
      .distinct(AmazonBestsellerObservation.category, AmazonBestsellerObservation.asin))).scalars().all()
    category_roles = {"cpu": "cpu", "gpu": "gpu", "ram": "ram", "storage": "storage",
                      "motherboard": "motherboard", "psu": "psu", "cooler": "cooling", "case": "case"}
    existing_asin_categories = {
        (_asin_for_listing(row["external_id"], row["url"]), role)
        for row in products for role in (row["roles"] or [])
    }
    bestseller_count = 0
    for observation in observations:
        role = category_roles[observation.category]
        if (not observation.url or not bestseller_item_matches_category(observation.title, observation.category)
                or (observation.asin, role) in existing_asin_categories):
            continue
        products.append({
            "listing_pk": -int(observation.id), "external_id": f"amazon-bestseller:{observation.asin}",
            "url": observation.url, "title": observation.title, "price": observation.price,
            "raw_specs": {"playbook_product_capture": observation.product_capture} if observation.product_capture else {},
            "roles": [role], "current_cpk": observation.cpk,
            "current_data": None, "current_confidence": None,
        })
        existing_asin_categories.add((observation.asin, role))
        bestseller_count += 1
    observation_cpks = {row["current_cpk"] for row in products if row.get("current_cpk")}
    asins = {
        asin for row in products
        if (asin := _asin_for_listing(row["external_id"], row["url"]))
    }
    asin_rows: dict[str, list[dict]] = {}
    bestseller_cpks: dict[str, list[str]] = {}
    if asins:
        rows = (await db.execute(text("""
            SELECT listing_id, cpk, cpk_data, cpk_confidence
            FROM gem_radar_listing_cpk
            WHERE listing_id = ANY(:asins)
        """), {"asins": list(asins)})).mappings().all()
        for row in rows:
            asin_rows.setdefault(row["listing_id"], []).append(dict(row))
        # Also search retailer/listing CPK rows that explicitly carry this
        # Amazon ASIN in their saved identity claims.
        listing_identity_rows = (await db.execute(text("""
            SELECT listing_id, cpk, cpk_data, cpk_confidence
            FROM gem_radar_listing_cpk
            WHERE EXISTS (
                SELECT 1 FROM jsonb_array_elements(
                    COALESCE(cpk_data->'identity_claims', '[]'::jsonb)
                ) claim
                WHERE claim->>'kind' = 'asin'
                  AND claim->>'namespace' = 'amazon.co.uk'
                  AND claim->>'value' = ANY(:asins)
            )
        """), {"asins": list(asins)})).mappings().all()
        for row in listing_identity_rows:
            claims = (row["cpk_data"] or {}).get("identity_claims") or []
            for claim in claims:
                if (isinstance(claim, dict) and claim.get("kind") == "asin"
                        and claim.get("namespace") == "amazon.co.uk"
                        and claim.get("value") in asins):
                    asin_rows.setdefault(claim["value"], []).append(dict(row))
        bestseller_rows = (await db.execute(text("""
            SELECT DISTINCT ON (asin) asin, cpk
            FROM amazon_bestseller_observations
            WHERE asin = ANY(:asins) AND cpk IS NOT NULL
            ORDER BY asin, captured_at DESC, id DESC
        """), {"asins": list(asins)})).mappings().all()
        for row in bestseller_rows:
            bestseller_cpks.setdefault(row["asin"], []).append(row["cpk"])
        # A CPK learned from any retailer may already be registered against
        # the exact Amazon ASIN. Consult that global alias before title/model
        # fallbacks so the bestseller and retailer listing converge on it.
        from app.gem_radar.product_identity_registry import registry_available
        if await registry_available(db):
            identifier_rows = (await db.execute(text("""
                SELECT i.value AS asin, p.identity AS cpk_data, p.cpk
                FROM canonical_component_identifiers i
                JOIN canonical_component_products p ON p.cpk = i.cpk
                WHERE i.kind = 'asin' AND i.namespace = 'amazon.co.uk'
                  AND i.value = ANY(:asins)
            """), {"asins": list(asins)})).mappings().all()
            for row in identifier_rows:
                asin_rows.setdefault(row["asin"], []).append({
                    "listing_id": row["asin"], "cpk": row["cpk"],
                    "cpk_data": row["cpk_data"], "cpk_confidence": 1.0,
                })
    cpk_metadata: dict[str, list[dict]] = {}
    candidate_keys = ({cpk for values in bestseller_cpks.values() for cpk in values}
                      | observation_cpks)
    if candidate_keys:
        rows = (await db.execute(text("""
            SELECT DISTINCT cpk, cpk_data, cpk_confidence
            FROM gem_radar_listing_cpk
            WHERE cpk = ANY(:cpks)
        """), {"cpks": list(candidate_keys)})).mappings().all()
        for row in rows:
            cpk_metadata.setdefault(row["cpk"], []).append(dict(row))
    # ASIN CPK aliases have already been loaded directly in asin_rows above.
    # Avoid rescanning bestseller history for the same exact listing_id rows.

    counts = {"active_products": len(products), "bestseller_observations": bestseller_count, "asin_matched": 0,
              "deterministic_matched": 0, "already_valid": 0,
              "title_product_matched": 0,
              "free_llm_matched": 0, "free_llm_attempted": 0,
              "free_llm_skipped_recent": 0, "unresolved": 0, "updated": 0}
    writes: dict[str, tuple[str, dict, float]] = {}
    free_settings = get_settings()
    free_provider_available = allow_model_extraction and bool(free_settings.ollama_base_url or free_settings.openrouter_api_key)
    retry_after = timedelta(days=7)
    provider_retry_after = timedelta(hours=24)
    now = datetime.now(timezone.utc)
    resolution_markers: dict[int, dict] = {}
    free_extraction_candidates: dict[int, tuple[str, str, set[str], str]] = {}
    for row in products:
        external_id = row["external_id"]
        roles = set(row["roles"] or [])
        title = row["title"] or ""
        asin = _asin_for_listing(external_id, row["url"])

        # Exact, validated ASIN identity wins before global-ID or title
        # aliases. Ambiguous ASIN mappings stay unresolved for review.
        valid_asin = []
        for candidate in asin_rows.get(asin or "", []):
            data = candidate.get("cpk_data") or {}
            if candidate.get("cpk") and identity_is_usable(title, data, roles):
                valid_asin.append(candidate)
        for cpk in bestseller_cpks.get(asin or "", []):
            for candidate in cpk_metadata.get(cpk, []):
                data = candidate.get("cpk_data") or {}
                if identity_is_usable(title, data, roles):
                    valid_asin.append({**candidate, "cpk": cpk})
        asin_cpks = {candidate["cpk"] for candidate in valid_asin}
        if len(asin_cpks) > 1:
            counts["unresolved"] += 1
            continue
        if len(asin_cpks) == 1:
            chosen = next(candidate for candidate in valid_asin if candidate["cpk"] in asin_cpks)
            data = dict(chosen["cpk_data"] or {})
            if (row["current_cpk"] == chosen["cpk"]
                    and identity_is_usable(title, row["current_data"] or {}, roles)):
                counts["asin_matched"] += 1
                counts["already_valid"] += 1
                continue
            data["cpk"] = chosen["cpk"]
            data["catalogue_identity_match"] = "exact_asin"
            writes[external_id] = (chosen["cpk"], data,
                                   float(chosen.get("cpk_confidence") or data.get("confidence") or 0.9))
            counts["asin_matched"] += 1
            continue
        # With no valid exact-ASIN mapping, resolve captured global identifiers
        # first, then the existing conservative manufacturer/model fallbacks.
        from app.gem_radar.product_identity_registry import resolve_identifiers
        raw = row["raw_specs"] or {}
        categories = {category for role in roles for category in _ROLE_CATEGORIES.get(role, set())}
        category = "ssd" if categories and categories <= {"ssd", "storage"} else (
            next(iter(categories)) if len(categories) == 1 else None)
        captured = _captured_identity_fields(raw, row["url"])
        resolved = await resolve_identifiers(db, title=title, category=category,
            brand=captured.get("brand") or raw.get("brand"),
            gtin=captured.get("gtin") or raw.get("gtin"),
            mpn=captured.get("mpn") or raw.get("mpn"),
            model_number=captured.get("model_number") or raw.get("model_number"),
            colour=captured.get("colour") or raw.get("colour") or raw.get("color"),
            source_url=row["url"], persist=False)
        exact_title_identity = None
        if (resolved and resolved.get("status") == "proposed_new"
                and any(claim.get("kind") == "title_product"
                        for claim in resolved.get("claims", []))):
            # Defer creating a new exact title identity until existing CPK
            # aliases have had a chance to resolve this ASIN to a vendor group.
            exact_title_identity = resolved
            resolved = None
        if resolved:
            if resolved.get("status") == "deferred":
                # Identifier alias locks are deliberately non-blocking. A
                # concurrent resolver can defer this row; leave it untouched
                # for the next reconciliation pass instead of treating the
                # lock response as a resolved identity payload.
                counts["deferred"] = counts.get("deferred", 0) + 1
                continue
            if resolved["status"] == "conflict":
                from app.gem_radar.cpk_market import remove_listing_price
                await remove_listing_price(db, external_id)
                if row["current_cpk"]:
                    data = {**(row["current_data"] or {}), "identity_status": "conflict",
                            "identity_conflict": resolved}
                    writes[external_id] = (row["current_cpk"], data, 0.0)
                counts["unresolved"] += 1
                continue
            strong_identifier_claims = {
                claim.get("kind") for claim in resolved.get("claims", [])
                if claim.get("kind") in {"gtin", "mpn", "model_number"}
            }
            if resolved.get("status") in {"new", "proposed_new"} and strong_identifier_claims:
                resolved = await resolve_identifiers(
                    db, title=title, category=category,
                    brand=captured.get("brand") or raw.get("brand"),
                    gtin=captured.get("gtin") or raw.get("gtin"),
                    mpn=captured.get("mpn") or raw.get("mpn"),
                    model_number=captured.get("model_number") or raw.get("model_number"),
                    colour=captured.get("colour") or raw.get("colour") or raw.get("color"),
                    source_url=row["url"], persist=True,
                )
                if resolved and resolved.get("status") == "deferred":
                    counts["deferred"] = counts.get("deferred", 0) + 1
                    continue
                if resolved and resolved.get("status") == "conflict":
                    counts["unresolved"] += 1
                    continue
                if resolved and resolved.get("status") in {"matched", "new"}:
                    data = {**resolved["data"], "identity_claims": resolved["claims"],
                            "catalogue_identity_match": "identifier_registry"}
                    if identity_is_usable(title, data, roles):
                        writes[external_id] = (resolved["cpk"], data, 1.0)
                        counts["identifier_matched"] = counts.get("identifier_matched", 0) + 1
                        continue
                    counts["unresolved"] += 1
                    continue
                if resolved and resolved.get("status") == "conflict":
                    counts["unresolved"] += 1
                    continue
                resolved = None
            elif resolved.get("status") in {"new", "proposed_new"}:
                # An ASIN alone is not enough to create a cross-retailer
                # identity. Exact category-aware title_product aliases were
                # handled above; weaker or ASIN-only identities fall through.
                resolved = None
            elif resolved.get("status") == "matched":
                resolved = await resolve_identifiers(
                    db, title=title, category=category,
                    brand=captured.get("brand") or raw.get("brand"),
                    gtin=captured.get("gtin") or raw.get("gtin"),
                    mpn=captured.get("mpn") or raw.get("mpn"),
                    model_number=captured.get("model_number") or raw.get("model_number"),
                    colour=captured.get("colour") or raw.get("colour") or raw.get("color"),
                    source_url=row["url"], persist=True,
                )
                if resolved and resolved.get("status") == "deferred":
                    counts["deferred"] = counts.get("deferred", 0) + 1
                    continue
                if resolved and resolved.get("status") == "conflict":
                    counts["unresolved"] += 1
                    continue
                if resolved and resolved.get("status") not in {"matched", "new"}:
                    resolved = None
            if resolved:
                data = {**resolved["data"], "identity_claims": resolved["claims"],
                        "catalogue_identity_match": "identifier_registry"}
                if not identity_is_usable(title, data, roles):
                    counts["unresolved"] += 1
                    continue
                writes[external_id] = (resolved["cpk"], data, 1.0)
                counts["identifier_matched"] = counts.get("identifier_matched", 0) + 1
                continue


        current_data = row["current_data"] or {}
        if row["current_cpk"] and identity_is_usable(title, current_data, roles):
            if current_data.get("catalogue_identity_match") == "deterministic_title":
                identity = resolve_identity(title, delivered_price=row["price"])
                deterministic = _deterministic_identity(title, next(iter(roles), None), row["price"])
                if (float(identity.exact_sku_confidence or 0) >= 0.70 and deterministic is not None
                        and deterministic[0] != row["current_cpk"]
                        and identity_is_usable(title, deterministic[1], roles)):
                    data = dict(deterministic[1])
                    data["extraction_method"] = "catalogue_deterministic"
                    data["catalogue_identity_match"] = "deterministic_title"
                    writes[external_id] = (deterministic[0], data, float(data.get("confidence") or 0))
                    counts["deterministic_matched"] += 1
                    continue
            counts["already_valid"] += 1
            continue

        title_key = re.sub(r"[^A-Z0-9]", "", title.upper())
        title_aliases = [title_key[index:index + width]
            for width in range(8, min(32, len(title_key)) + 1)
            for index in range(0, len(title_key) - width + 1)]
        alias_rows = (await db.execute(text("""
            SELECT DISTINCT cpk, cpk_data
            FROM gem_radar_listing_cpk
            WHERE cpk IS NOT NULL AND cpk_data IS NOT NULL
              AND cpk_data->>'category' = ANY(:categories)
              AND (
                regexp_replace(upper(COALESCE(cpk_data->>'model','')), '[^A-Z0-9]', '', 'g') = ANY(:aliases)
                OR regexp_replace(upper(COALESCE(cpk_data->>'brand','') || COALESCE(cpk_data->>'model','')), '[^A-Z0-9]', '', 'g') = ANY(:aliases)
              )
        """), {"categories": sorted(categories), "aliases": title_aliases})).mappings().all()
        alias_matches = [item for item in alias_rows
                         if identity_is_usable(title, item["cpk_data"] or {}, roles)]
        candidate_cpks = {item["cpk"] for item in alias_matches}
        if len(candidate_cpks) == 1:
            candidate = alias_matches[0]
            matched_cpk = candidate["cpk"]
            data = dict(candidate["cpk_data"] or {})
            data["cpk"] = matched_cpk
            data["catalogue_identity_match"] = "unique_model_alias"
            writes[external_id] = (matched_cpk, data, float(data.get("confidence") or 0.9))
            counts["deterministic_matched"] += 1
            continue

        identity = resolve_identity(title, delivered_price=row["price"])
        confidence = float(identity.exact_sku_confidence or 0)
        deterministic = _deterministic_identity(title, next(iter(roles), None), row["price"])
        if (confidence >= 0.70 and deterministic is not None
                and identity_is_usable(title, deterministic[1], roles)):
            cpk, identity_data = deterministic
            identity_data = dict(identity_data)
            identity_data["extraction_method"] = "catalogue_deterministic"
            identity_data["catalogue_identity_match"] = "deterministic_title"
            writes[external_id] = (cpk, identity_data, confidence)
            counts["deterministic_matched"] += 1
        else:
            if exact_title_identity:
                # The category-aware title key is an exact-variant alias
                # (CPU model; complete RAM/SSD variant; case model+finish;
                # or exact GPU part number). Persist it only after ASIN,
                # manufacturer identifiers, and existing CPK aliases miss.
                resolved = await resolve_identifiers(db, title=title, category=category,
                    brand=captured.get("brand") or raw.get("brand"),
                    gtin=captured.get("gtin") or raw.get("gtin"),
                    mpn=captured.get("mpn") or raw.get("mpn"),
                    model_number=captured.get("model_number") or raw.get("model_number"),
                    colour=captured.get("colour") or raw.get("colour") or raw.get("color"),
                    source_url=row["url"], persist=True)
                if resolved and resolved.get("status") == "deferred":
                    counts["deferred"] = counts.get("deferred", 0) + 1
                    continue
                if resolved and resolved.get("status") in {"matched", "new"}:
                    data = {**resolved["data"],
                            "identity_claims": resolved.get("claims") or [],
                            "catalogue_identity_match": "exact_title_product"}
                    if identity_is_usable(title, data, roles):
                        writes[external_id] = (resolved["cpk"], data, 1.0)
                        counts["title_product_matched"] += 1
                        continue
                counts["unresolved"] += 1
                continue
            role_categories = {
                "cpu": "cpu", "gpu": "gpu", "motherboard": "motherboard",
                "ram": "ram", "storage": "ssd", "storage_secondary": "ssd",
                "psu": "psu", "cooling": "cooler", "case": "case",
            }
            allowed_categories = {role_categories[role] for role in roles if role in role_categories}
            marker = (row["raw_specs"] or {}).get("catalogue_cpk_resolution", {})
            attempted_at = marker.get("attempted_at")
            try:
                previous_attempt = datetime.fromisoformat(str(attempted_at).replace("Z", "+00:00"))
                if previous_attempt.tzinfo is None:
                    previous_attempt = previous_attempt.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                previous_attempt = None
            category = next(iter(allowed_categories)) if len(allowed_categories) == 1 else None
            preflight_flags = identity_gates(title, {"category": category}) if category else ["ambiguous_catalogue_role"]
            extraction_allowed = (
                free_provider_available
                and category is not None
                and len(title.strip()) >= 12
                and not any(flag != "identity_incomplete" for flag in preflight_flags)
            )
            marker_retry_after = (
                provider_retry_after if marker.get("status") == "provider_unavailable" else retry_after
            )
            if extraction_allowed and previous_attempt and now - previous_attempt < marker_retry_after:
                counts["free_llm_skipped_recent"] += 1
                counts["unresolved"] += 1
            elif extraction_allowed:
                free_extraction_candidates[row["listing_pk"]] = (
                    external_id, title, roles, category
                )
            else:
                counts["unresolved"] += 1

    if free_extraction_candidates:
        candidates = list(free_extraction_candidates.items())
        for index, (listing_pk, (external_id, title, roles, category)) in enumerate(candidates):
            try:
                extracted = await extract_cpk(
                    title, category=category, condition="new", free_only=True,
                    local_only=True, raise_on_provider_error=True, timeout=90,
                )
            except Exception:
                # A free-provider outage must not fan out into dozens of
                # repeated timeouts/429s on each hourly catalogue refresh.
                for pending_id, _pending in candidates[index:]:
                    resolution_markers[pending_id] = {
                        "attempted_at": now.isoformat(),
                        "status": "provider_unavailable",
                        "provider_policy": "local_or_free_only",
                    }
                    counts["unresolved"] += 1
                counts["free_llm_attempted"] += 1
                counts["free_llm_provider_failed"] = 1
                counts["free_llm_skipped_provider"] = len(candidates) - index - 1
                break
            counts["free_llm_attempted"] += 1
            if extracted and identity_is_usable(title, extracted.to_dict(), roles):
                identity_data = extracted.to_dict()
                identity_data["extraction_method"] = "catalogue_free_llm"
                identity_data["catalogue_identity_match"] = "free_llm_title"
                writes[external_id] = (extracted.cpk, identity_data, extracted.confidence)
                counts["free_llm_matched"] += 1
            else:
                counts["unresolved"] += 1
                resolution_markers[listing_pk] = {
                    "attempted_at": now.isoformat(),
                    "status": "unresolved",
                    "provider_policy": "local_or_free_only",
                }

    for external_id, (cpk, data, confidence) in writes.items():
        await db.execute(text("""
            INSERT INTO gem_radar_listing_cpk
                (listing_id, cpk, cpk_data, cpk_confidence, updated_at)
            VALUES (:listing_id, :cpk, CAST(:cpk_data AS jsonb), :confidence, CURRENT_TIMESTAMP)
            ON CONFLICT (listing_id) DO UPDATE SET
                cpk = EXCLUDED.cpk,
                cpk_data = EXCLUDED.cpk_data,
                cpk_confidence = EXCLUDED.cpk_confidence,
                updated_at = CURRENT_TIMESTAMP
        """), {"listing_id": external_id, "cpk": cpk,
                "cpk_data": json.dumps(data), "confidence": confidence})
    # Registry identity upserts take per-identifier advisory locks. Bound the
    # transaction before ASIN backfill/offer rebuild so a large catalogue
    # reconciliation cannot retain hundreds of locks in one long transaction.
    if writes:
        await db.commit()
    # Carry every validated Amazon listing identity back to its exact ASIN
    # observation. Later catalogue syncs can then link retailer listings by
    # the recovered CPK instead of leaving the bestseller ASIN-only.
    by_asin: dict[str, dict[str, dict]] = {}
    for row in products:
        asin = _asin_for_listing(row["external_id"], row["url"])
        if not asin:
            continue
        roles = set(row["roles"] or [])
        result = writes.get(row["external_id"])
        if result:
            cpk, data, confidence = result
        elif row["current_cpk"] and identity_is_usable(
                row["title"] or "", row["current_data"] or {}, roles):
            cpk, data, confidence = (
                row["current_cpk"], row["current_data"] or {}, row["current_confidence"] or 1.0)
        else:
            continue
        if (not identity_is_usable(row["title"] or "", data, roles)
                or float(confidence or 0) <= 0):
            continue
        data = {**data, "identity_source_title": data.get("identity_source_title") or row["title"]}
        candidate = {"cpk": cpk, "data": data, "confidence": confidence,
                     "capture": _captured_identity_fields(row["raw_specs"], row["url"]),
                     "url": row["url"], "categories": sorted({
                         category for product in products
                         if _asin_for_listing(product["external_id"], product["url"]) == asin
                         for role in (product["roles"] or [])
                         for category in _ROLE_CATEGORIES.get(role, {role})
                     })}
        by_asin.setdefault(asin, {})[str(cpk)] = candidate

    backfilled = 0
    identity_aliases_registered = 0
    identity_alias_conflicts = 0
    identity_aliases_deferred = 0
    for asin, candidates in by_asin.items():
        # Multiple incompatible CPKs for one exact ASIN need review; never
        # choose one by row order or overwrite a conflicting saved identity.
        if len(candidates) != 1:
            continue
        candidate = next(iter(candidates.values()))
        cpk, data = candidate["cpk"], dict(candidate["data"])
        identity_data = {**data, "cpk": cpk}
        capture = candidate["capture"]
        category = next(iter(candidate["categories"]), None)
        from app.gem_radar.product_identity_registry import resolve_identifiers
        alias_result = await resolve_identifiers(
            db, title=str(data.get("identity_source_title") or ""), category=category,
            brand=capture.get("brand"), gtin=capture.get("gtin"),
            mpn=capture.get("mpn"), model_number=capture.get("model_number"),
            colour=capture.get("colour"), source_url=candidate["url"],
            existing_cpk=cpk, existing_data=identity_data, persist=True,
        )
        if alias_result and alias_result.get("status") == "deferred":
            identity_aliases_deferred += 1
        elif alias_result and alias_result.get("status") == "conflict":
            # Preserve the exact ASIN anchor, but never bridge this product to
            # a contradictory manufacturer identifier or product title.
            identity_alias_conflicts += 1
        elif alias_result and alias_result.get("status") in {"matched", "new"}:
            identity_data = {
                **(alias_result.get("data") or identity_data),
                "cpk": cpk, "identity_source_title": data.get("identity_source_title"),
                "identity_claims": alias_result.get("claims") or data.get("identity_claims") or [],
            }
            identity_aliases_registered += 1
        await db.execute(text("""
            INSERT INTO gem_radar_listing_cpk
                (listing_id, cpk, cpk_data, cpk_confidence, updated_at)
            VALUES (:asin, :cpk, CAST(:cpk_data AS jsonb), :confidence, CURRENT_TIMESTAMP)
            ON CONFLICT (listing_id) DO UPDATE SET
                cpk_data = EXCLUDED.cpk_data,
                cpk_confidence = EXCLUDED.cpk_confidence,
                updated_at = CURRENT_TIMESTAMP
            WHERE gem_radar_listing_cpk.cpk = EXCLUDED.cpk
        """), {"asin": asin, "cpk": cpk, "cpk_data": json.dumps(identity_data),
                "confidence": candidate["confidence"]})
        identity_snapshot = None
        if capture:
            observation_capture = await db.execute(text("""
                SELECT product_capture FROM amazon_bestseller_observations
                WHERE asin = :asin AND category = ANY(:categories)
                  AND product_capture IS NOT NULL
                ORDER BY captured_at DESC, id DESC LIMIT 1
            """), {"asin": asin, "categories": candidate["categories"]})
            existing_row = observation_capture.mappings().first()
            existing_capture = (dict(existing_row["product_capture"])
                if existing_row and isinstance(existing_row.get("product_capture"), dict) else {})
            identity_snapshot = json.dumps({
                **existing_capture, "status": "captured",
                "source": "exact_product_page", "url": candidate["url"],
                **capture, "cpk": cpk,
                "identity_claims": data.get("identity_claims") or [],
            })
        categories = candidate["categories"]
        if identity_snapshot:
            result = await db.execute(text("""
                UPDATE amazon_bestseller_observations
                SET cpk = :cpk, product_capture = CAST(:capture AS json)
                WHERE asin = :asin AND category = ANY(:categories)
                  AND (cpk IS NULL OR (
                      cpk = :cpk AND (
                          product_capture IS NULL
                          OR product_capture->>'cpk' IS DISTINCT FROM :cpk
                      )
                  ))
            """), {"asin": asin, "cpk": cpk, "categories": categories,
                    "capture": identity_snapshot})
        else:
            result = await db.execute(text("""
                UPDATE amazon_bestseller_observations SET cpk = :cpk
                WHERE asin = :asin AND category = ANY(:categories) AND cpk IS NULL
            """), {"asin": asin, "cpk": cpk, "categories": categories})
        backfilled += int(result.rowcount or 0)
        if backfilled and backfilled % 25 == 0:
            await db.commit()
    product_by_id = {product["listing_pk"]: product for product in products}
    for listing_pk, marker in resolution_markers.items():
        if listing_pk < 0:
            continue
        row = product_by_id[listing_pk]
        raw_specs = dict(row["raw_specs"] or {})
        raw_specs["catalogue_cpk_resolution"] = marker
        await db.execute(text("""
            UPDATE listings SET raw_specs = CAST(:raw_specs AS json)
            WHERE id = :listing_pk
        """), {"listing_pk": listing_pk, "raw_specs": json.dumps(raw_specs)})
    counts["updated"] = len(writes)
    counts["asin_observations_backfilled"] = backfilled
    counts["identity_aliases_registered"] = identity_aliases_registered
    counts["identity_alias_conflicts"] = identity_alias_conflicts
    counts["identity_aliases_deferred"] = identity_aliases_deferred
    await db.commit()
    return counts
