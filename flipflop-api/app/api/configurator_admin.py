"""
Admin API for configurator management.

Endpoints:
  GET  /configurator/playbooks/{playbook_id}/slots-with-variants
  GET  /configurator/visibility/{playbook_id}
  POST /configurator/visibility
  PATCH /configurator/visibility/{visibility_id}
  POST /configurator/research-market-price
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict, field_validator
from datetime import datetime, timezone
import hashlib
import json
from sqlalchemy import select, func, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.catalogue import PlaybookSlot, CatalogueVariant
from app.models.listing import Listing
from app.models.configurator import ConfiguratorCatalogueVisibility
from app.models.gem_radar_scored_listing import GemRadarScoredListing
from app.models.commerce_evidence import PriceQuoteSnapshot
from app.routes.admin_auth import get_current_admin

router = APIRouter(prefix="/configurator", tags=["configurator-admin"], dependencies=[Depends(get_current_admin)])


class VisibilityCreate(BaseModel):
    playbook_slot_id: int
    catalogue_variant_id: int
    is_publicly_visible: bool
    display_order: int = 0


class VisibilityOut(BaseModel):
    id: int
    playbook_slot_id: int
    catalogue_variant_id: int
    is_publicly_visible: bool
    display_order: int

    class Config:
        from_attributes = True


class FullPcMarketCapture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=64)
    evidence_type: str = Field(min_length=1, max_length=48)
    title: str = Field(min_length=1, max_length=500)
    url: str = Field(min_length=12, max_length=2000)
    item_price: float = Field(gt=0, le=100000, allow_inf_nan=False)
    postage: float | None = Field(default=None, ge=0, le=10000, allow_inf_nan=False)
    currency: str = Field(default="GBP", min_length=3, max_length=3)
    condition: str = Field(default="unknown", max_length=40)
    availability: str = Field(default="unknown", max_length=40)
    specification_match: str = Field(default="unreviewed", max_length=40)
    confirmed_sold: bool = False
    best_offer_accepted: bool = False


class FullPcSourceOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=64)
    status: str = Field(min_length=1, max_length=32)
    reason: str = Field(default="", max_length=400)


class ResearchMarketPriceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cpu: str = Field(min_length=2, max_length=160)
    gpu: str = Field(min_length=2, max_length=160)
    ram: str = Field(min_length=2, max_length=120)
    storage: str = Field(min_length=2, max_length=160)
    motherboard: str | None = Field(default=None, max_length=160)
    psu: str | None = Field(default=None, max_length=160)
    case: str | None = Field(default=None, max_length=160)
    cooler: str | None = Field(default=None, max_length=160)
    search_terms: list[str] | None = Field(default=None, max_length=12)
    captures: list[FullPcMarketCapture] = Field(default_factory=list, max_length=200)
    source_outcomes: list[FullPcSourceOutcome] = Field(default_factory=list, max_length=30)

    @field_validator("cpu", "gpu", "ram", "storage", mode="before")
    @classmethod
    def normalize_required_specification(cls, value):
        if isinstance(value, str):
            value = " ".join(value.split())
            if len(value) < 2:
                raise ValueError("Specification must contain at least two non-whitespace characters")
        return value

    @field_validator("motherboard", "psu", "case", "cooler", mode="before")
    @classmethod
    def normalize_optional_specification(cls, value):
        if isinstance(value, str):
            return " ".join(value.split()) or None
        return value


class ResearchMarketPriceResponse(BaseModel):
    specification: dict[str, str]
    specification_hash: str
    captured_at: str
    search_terms: list[str]
    sources: list[dict]
    estimated_selling_price: float | None = None
    suggested_selling_price_estimate: float | None = None
    estimate_basis: str


def _normalize_full_pc_spec(body: ResearchMarketPriceRequest) -> dict[str, str]:
    return {key: " ".join(value.split()) for key, value in body.model_dump(
        exclude={"search_terms", "captures", "source_outcomes"}
    ).items() if value and value.strip()}


def _full_pc_specification_hash(spec: dict[str, str]) -> str:
    identity = json.dumps({key: value.casefold() for key, value in sorted(spec.items())},
        separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _default_full_pc_search_terms(spec: dict[str, str]) -> list[str]:
    complete = " ".join(spec.get(key, "") for key in ("cpu", "gpu", "ram", "storage", "motherboard", "psu", "case", "cooler") if spec.get(key, "")).strip()
    core = " ".join(spec.get(key, "") for key in ("cpu", "gpu", "ram", "storage") if spec.get(key, "")).strip()
    terms = [complete]
    if core and core.casefold() != complete.casefold():
        terms.append(core)
    return terms


def _estimate_full_pc_selling_price(sources: list[dict]) -> tuple[float | None, str]:
    """Only exact, distinct confirmed sales with known postage can support this estimate."""
    sold_rows = [item for source in sources if source["source"] == "eBay sold/completed" for item in source["items"]
        if item["confirmed_sold"] and not item["best_offer_accepted"] and item["availability"] == "sold"
        and item["specification_match"] == "exact" and item["condition"] in {"new", "used"} and item["postage"] is not None]
    sold_rows = list({item["url"]: item for item in sold_rows}.values())
    for condition in ("used", "new"):
        rows = [item for item in sold_rows if item["condition"] == condition]
        if len(rows) >= 3:
            totals = sorted(item["item_price"] + item["postage"] for item in rows)
            middle = len(totals) // 2
            median = totals[middle] if len(totals) % 2 else (totals[middle - 1] + totals[middle]) / 2
            return round(median, 2), f"Estimate from {len(rows)} distinct exact-spec eBay {condition} sold transactions, median item plus postage. Manual match assessments remain unverified."
    return None, "No price estimate: fewer than three distinct exact-spec, confirmed sold transactions with known postage and consistent condition."


@router.get("/playbooks/{playbook_id}/slots-with-variants")
async def get_slots_with_variants(playbook_id: int, db: AsyncSession = Depends(get_db)):
    """Get all slots and their available variants for a playbook.

    Queries gem_radar_scored_listings (GEM/SUPER_GEM only) instead of
    the legacy listings table, to show all actively-scored gems from the
    extension rather than just CatalogueVariant rows.
    """
    # Get slots
    slots_result = await db.execute(
        select(PlaybookSlot).where(PlaybookSlot.playbook_id == playbook_id)
    )
    slots = slots_result.scalars().all()

    if not slots:
        raise HTTPException(status_code=404, detail="Playbook has no slots")

    # Map slot_type -> gem_radar categories (plural because gem_radar uses detailed categories)
    slot_to_categories = {
        "cpu": ("cpu",),
        "gpu": ("gpu",),
        "ram": ("ram",),
        "storage": ("ssd", "hdd"),
    }

    result = []
    for slot in slots:
        categories = slot_to_categories.get(slot.slot_type, ())
        if not categories:
            # Slot type not mappable to gem_radar categories, skip it
            result.append({
                "id": slot.id,
                "slot_type": slot.slot_type,
                "tier_names": slot.tier_names,
                "variants": [],
            })
            continue

        # Get GEM/SUPER_GEM listings from gem_radar for this category, ranked by deal score
        variants_result = await db.execute(
            select(GemRadarScoredListing)
            .where(
                GemRadarScoredListing.category.in_(categories),
                GemRadarScoredListing.classification.in_(("GEM", "SUPER_GEM")),
            )
            .order_by(desc(GemRadarScoredListing.deal_score))
        )
        scored_listings = variants_result.scalars().all()

        # Tier the gems by deal_score: SUPER_GEM=high, GEM with high score=mid, GEM=budget
        variants = []
        for gem in scored_listings:
            # Use classification as tier proxy
            if gem.classification == "SUPER_GEM":
                tier = "high"
            elif gem.classification == "GEM" and gem.deal_score >= 8.5:
                tier = "mid"
            else:
                tier = "budget"

            variants.append({
                "id": gem.listing_id,  # Use listing_id as the unique identifier
                "listing_id": gem.listing_id,
                "title": gem.title,
                "display_price": gem.delivered_price,
                "tier": tier,
                "status": "active",
                "source": gem.source,
                "deal_score": gem.deal_score,
                "classification": gem.classification,
            })

        slot_data = {
            "id": slot.id,
            "slot_type": slot.slot_type,
            "tier_names": slot.tier_names,
            "variants": variants,
        }
        result.append(slot_data)

    return result


@router.get("/visibility/{playbook_id}")
async def get_visibility(playbook_id: int, db: AsyncSession = Depends(get_db)):
    """Get visibility settings for all variants in a playbook."""
    # Get all slots for this playbook
    slots_result = await db.execute(
        select(PlaybookSlot.id).where(PlaybookSlot.playbook_id == playbook_id)
    )
    slot_ids = [row[0] for row in slots_result.all()]

    if not slot_ids:
        raise HTTPException(status_code=404, detail="Playbook not found")

    # Get visibility records for these slots
    vis_result = await db.execute(
        select(ConfiguratorCatalogueVisibility).where(
            ConfiguratorCatalogueVisibility.playbook_slot_id.in_(slot_ids)
        )
    )
    records = vis_result.scalars().all()

    return [
        {
            "id": r.id,
            "catalogue_variant_id": r.catalogue_variant_id,
            "playbook_slot_id": r.playbook_slot_id,
            "is_publicly_visible": r.is_publicly_visible,
            "display_order": r.display_order,
        }
        for r in records
    ]


@router.post("/visibility")
async def create_or_update_visibility(
    body: VisibilityCreate, db: AsyncSession = Depends(get_db)
):
    """Create or update visibility for a variant in a slot."""
    # Check if record exists
    existing_result = await db.execute(
        select(ConfiguratorCatalogueVisibility).where(
            ConfiguratorCatalogueVisibility.playbook_slot_id == body.playbook_slot_id,
            ConfiguratorCatalogueVisibility.catalogue_variant_id == body.catalogue_variant_id,
        )
    )
    existing = existing_result.scalar_one_or_none()

    if existing:
        # Update
        existing.is_publicly_visible = body.is_publicly_visible
        existing.display_order = body.display_order
        db.add(existing)
    else:
        # Create
        new_vis = ConfiguratorCatalogueVisibility(
            playbook_slot_id=body.playbook_slot_id,
            catalogue_variant_id=body.catalogue_variant_id,
            is_publicly_visible=body.is_publicly_visible,
            display_order=body.display_order,
        )
        db.add(new_vis)

    await db.commit()
    return {"ok": True, "visibility": body.model_dump()}


@router.patch("/visibility/{visibility_id}")
async def update_visibility(
    visibility_id: int, body: VisibilityCreate, db: AsyncSession = Depends(get_db)
):
    """Update visibility settings."""
    result = await db.execute(
        select(ConfiguratorCatalogueVisibility).where(
            ConfiguratorCatalogueVisibility.id == visibility_id
        )
    )
    vis = result.scalar_one_or_none()

    if not vis:
        raise HTTPException(status_code=404, detail="Visibility record not found")

    vis.is_publicly_visible = body.is_publicly_visible
    vis.display_order = body.display_order
    db.add(vis)
    await db.commit()

    return {
        "id": vis.id,
        "is_publicly_visible": vis.is_publicly_visible,
        "display_order": vis.display_order,
    }


@router.post("/research-market-price", response_model=ResearchMarketPriceResponse)
async def research_market_price(
    body: ResearchMarketPriceRequest, db: AsyncSession = Depends(get_db)
):
    """Create a traceable full-build research session; never updates commercial pricing."""
    spec = _normalize_full_pc_spec(body)
    digest = _full_pc_specification_hash(spec)
    terms = list(dict.fromkeys(" ".join(term.split())[:300] for term in (body.search_terms or _default_full_pc_search_terms(spec)) if term.strip()))
    if not terms:
        raise HTTPException(status_code=422, detail="At least one non-empty search term is required")
    now = datetime.now(timezone.utc)
    source_specs = [
            ("eBay sold/completed", "confirmed_sold", "Requires an authenticated operator capture; no sold transaction was collected."),
            ("eBay active", "active_asking", "No active full-build capture was performed."),
            ("PC Atlas", "third_party_estimate", "Browser form/result workflow not yet collected."),
            ("Google Shopping", "retailer_complete_build", "Browser collection not yet performed."),
            ("PCPartsUK", "builder_estimate", "Builder workflow not yet collected."),
            ("AWD-IT, Newegg UK, Bargain Hardware, Scan, Overclockers, eBuyer, Amazon UK, Computer Orbit", "retailer_complete_build", "Full-PC retailer collection not yet performed."),
            ("Component retailers", "component_price", "Component prices are intentionally separate and were not collected."),
        ]
    sources = [{"source": name, "evidence_type": kind, "status": "not_accessed", "reason": reason, "items": []}
        for name, kind, reason in source_specs]
    sources[2]["source_url"] = "https://pcatlas.co.uk/pc-value"
    from urllib.parse import quote_plus
    search = quote_plus(" ".join(terms[0].split()))
    sources[0]["source_url"] = f"https://www.ebay.co.uk/sch/i.html?_nkw={search}&LH_Sold=1&LH_Complete=1"
    sources[1]["source_url"] = f"https://www.ebay.co.uk/sch/i.html?_nkw={search}&LH_BIN=1"
    sources[3]["source_url"] = f"https://www.google.com/search?tbm=shop&q={search}"
    sources[4]["source_url"] = "https://www.pcpartsuk.com/"
    retailer_search = search
    complete_pc_hosts = ("awd-it.co.uk", "newegg.com", "bargainhardware.co.uk", "scan.co.uk",
        "overclockers.co.uk", "ebuyer.com", "amazon.co.uk", "computerorbit.com")
    for host in complete_pc_hosts:
        sources[5]["retailer_links"] = sources[5].get("retailer_links", []) + [
            {"host": host, "url": f"https://www.google.com/search?q=site%3A{host}+{retailer_search}"}
        ]
    component_terms = [spec[key] for key in ("cpu", "gpu", "ram", "storage", "motherboard", "psu", "case", "cooler") if spec.get(key)]
    component_query = quote_plus(" OR ".join(f'"{value}"' for value in component_terms))
    for host in (*complete_pc_hosts, "pcpartsuk.com"):
        sources[6]["retailer_links"] = sources[6].get("retailer_links", []) + [
            {"host": f"components · {host}", "url": f"https://www.google.com/search?q=site%3A{host}+{component_query}"}
        ]
    valid_outcomes = {"not_accessed", "no_results", "access_challenge", "sign_in_required", "consent_required", "unsupported_page", "extraction_failed", "source_failed"}
    for outcome in body.source_outcomes:
        if outcome.source not in {row[0] for row in source_specs} or outcome.status not in valid_outcomes:
            raise HTTPException(status_code=422, detail="Unknown source outcome")
        target = next(row for row in sources if row["source"] == outcome.source)
        target["status"] = outcome.status
        target["reason"] = outcome.reason.strip() or outcome.status.replace("_", " ").capitalize()
    expected_types = {name: kind for name, kind, _ in source_specs}
    allowed_hosts = {
        "eBay sold/completed": ("ebay.co.uk",), "eBay active": ("ebay.co.uk",),
        "PC Atlas": ("pcatlas.co.uk",), "Google Shopping": ("google.com", "google.co.uk"),
        "PCPartsUK": ("pcpartsuk.com", "pcparts.co.uk"),
        "AWD-IT, Newegg UK, Bargain Hardware, Scan, Overclockers, eBuyer, Amazon UK, Computer Orbit":
            ("awd-it.co.uk", "newegg.com", "bargainhardware.co.uk", "scan.co.uk", "overclockers.co.uk", "ebuyer.com", "amazon.co.uk", "computerorbit.com"),
        "Component retailers": ("awd-it.co.uk", "newegg.com", "bargainhardware.co.uk", "scan.co.uk", "overclockers.co.uk", "ebuyer.com", "amazon.co.uk", "computerorbit.com", "pcpartsuk.com"),
    }
    for capture in body.captures:
        if capture.source not in {row[0] for row in source_specs}:
            raise HTTPException(status_code=422, detail=f"Unknown research source: {capture.source}")
        if capture.currency.upper() != "GBP":
            raise HTTPException(status_code=422, detail="Only GBP evidence can be captured in this UK research session")
        if capture.evidence_type != expected_types[capture.source]:
            raise HTTPException(status_code=422, detail="Evidence type does not match the selected source category")
        if capture.evidence_type == "confirmed_sold":
            if capture.source != "eBay sold/completed" or not capture.confirmed_sold or capture.best_offer_accepted or capture.availability != "sold":
                raise HTTPException(status_code=422, detail="Confirmed sold evidence requires an eBay sold marker and cannot use an unknown accepted offer")
        from urllib.parse import urlsplit
        parsed = urlsplit(capture.url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise HTTPException(status_code=422, detail="Evidence URL must be public HTTPS without credentials")
        host = parsed.hostname.casefold()
        if not any(host == allowed or host.endswith("." + allowed) for allowed in allowed_hosts[capture.source]):
            raise HTTPException(status_code=422, detail="Evidence URL host does not match the selected source")
        if capture.source == "eBay sold/completed" and "/itm/" not in parsed.path:
            raise HTTPException(status_code=422, detail="Sold capture must link to the specific eBay listing, not a search page")
        if capture.specification_match not in {"unreviewed", "exact", "close", "weak", "component_only"}:
            raise HTTPException(status_code=422, detail="Unknown specification-match classification")
        if capture.condition not in {"unknown", "new", "used", "refurbished"}:
            raise HTTPException(status_code=422, detail="Unknown condition classification")
        if capture.availability not in {"unknown", "available", "sold", "out_of_stock"}:
            raise HTTPException(status_code=422, detail="Unknown availability classification")
        evidence = capture.model_dump()
        evidence["captured_at"] = now.isoformat()
        evidence["price_basis"] = "item_plus_postage" if capture.postage is not None else "item_price_postage_unknown"
        target = next(row for row in sources if row["source"] == capture.source)
        if target["status"] in valid_outcomes - {"not_accessed"}:
            raise HTTPException(status_code=422, detail="A source marked blocked or failed cannot also contain captures")
        target["items"].append(evidence)
        target["status"] = "captured_pending_review"
        target["reason"] = "Operator-captured evidence; specification match and completeness still require review."
    suggested_estimate, estimate_basis = _estimate_full_pc_selling_price(sources)
    evidence = {"specification": spec, "specification_hash": digest, "captured_at": now.isoformat(), "search_terms": terms, "sources": sources,
        "suggested_selling_price_estimate": suggested_estimate, "estimate_basis": estimate_basis}
    db.add(PriceQuoteSnapshot(product_key=f"pc-research:{digest}", status="research_only", evidence_json=evidence,
        decision_json={"estimate": suggested_estimate, "basis": estimate_basis, "approved": False}))
    await db.commit()
    return {**evidence, "estimated_selling_price": suggested_estimate, "estimate_basis": estimate_basis}


class CalculatePricingRequest(BaseModel):
    playbook_id: int
    slot_selections: dict[int, int]  # slot_id -> variant_id
    market_price: float | None = None
    min_margin: float = 150.0


class ComponentPricing(BaseModel):
    variant_id: int
    base_price: float
    margin_share: float
    display_price: float


class CalculatePricingResponse(BaseModel):
    market_price: float
    total_base_cost: float
    total_margin: float
    total_price: float
    components: list[ComponentPricing]


@router.post("/calculate-pricing", response_model=CalculatePricingResponse)
async def calculate_pricing(
    body: CalculatePricingRequest, db: AsyncSession = Depends(get_db)
):
    """
    Calculate component prices with proportional margin distribution.

    If market_price is not provided, uses medial comp price.
    Ensures minimum margin, distributes proportionally.
    """
    # Get selected variants
    variant_ids = list(body.slot_selections.values())
    if not variant_ids:
        raise HTTPException(status_code=400, detail="No components selected")

    result = await db.execute(
        select(CatalogueVariant, Listing)
        .join(Listing, CatalogueVariant.listing_id == Listing.id)
        .where(CatalogueVariant.id.in_(variant_ids))
    )
    rows = result.all()

    if not rows:
        raise HTTPException(status_code=404, detail="Variants not found")

    # Sum base costs
    base_cost = sum(l.price for _, l in rows)

    # Use provided market price or estimate from components
    if body.market_price is None:
        body.market_price = base_cost * 1.5  # Default: 1.5x cost

    # Calculate total margin needed
    total_margin = max(body.min_margin, body.market_price - base_cost)
    total_price = base_cost + total_margin

    # Distribute margin proportionally by base cost
    components = []
    for variant, listing in rows:
        base_price = listing.price
        proportion = base_price / base_cost if base_cost > 0 else 1 / len(rows)
        margin_share = total_margin * proportion
        display_price = base_price + margin_share

        components.append(
            ComponentPricing(
                variant_id=variant.id,
                base_price=base_price,
                margin_share=margin_share,
                display_price=display_price,
            )
        )

    return CalculatePricingResponse(
        market_price=body.market_price,
        total_base_cost=base_cost,
        total_margin=total_margin,
        total_price=total_price,
        components=components,
    )
