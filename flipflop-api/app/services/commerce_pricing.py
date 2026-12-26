"""Deterministic vNext offerability rules. Monetary inputs use GBP Decimal.

Only evidenced supplier and market data should be passed to these functions.
This module makes no stock, delivery or finance eligibility claims.
"""
from app.services.evidence_freshness import EVIDENCE_FRESHNESS
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum


MONEY = Decimal("0.01")


class Condition(str, Enum):
    NEW = "new"
    REFURBISHED = "refurbished"
    USED = "used"


class ConditionPolicy(str, Enum):
    NEW_ONLY = "NEW_ONLY"
    NEW_OR_REFURBISHED = "NEW_OR_REFURBISHED"
    USED_ALLOWED = "USED_ALLOWED"


class FulfilmentMode(str, Enum):
    PRIORITY = "priority"
    STANDARD = "standard"
    FLEXIBLE = "flexible"
    READY_TO_SHIP = "ready_to_ship"


# Playbook uses its versioned total customer delivery commitment, including
# supplier ETA, workshop time and courier. This bound is only a sanity ceiling;
# the customer promise remains the stricter authority.
PLAYBOOK_SUPPLIER_ARRIVAL_LIMITS = {
    FulfilmentMode.PRIORITY: 30,
    FulfilmentMode.STANDARD: 30,
}


@dataclass(frozen=True)
class SupplierOffer:
    supplier: str
    channel: str  # retail or marketplace
    condition: Condition
    item_gbp: Decimal
    delivery_gbp: Decimal
    fees_gbp: Decimal
    risk_gbp: Decimal
    observed_at: str
    stock_confirmed: bool
    approved: bool
    delivery_working_days: int | None = None
    supplier_confidence: Decimal = Decimal("1")
    prime_eligible: bool | None = None

    @property
    def landed_gbp(self) -> Decimal:
        return self.item_gbp + self.delivery_gbp + self.fees_gbp


@dataclass(frozen=True)
class CostStack:
    landed_parts: Decimal
    build_labour: Decimal
    packaging: Decimal
    outbound_delivery: Decimal
    payment_cost: Decimal
    warranty_reserve: Decimal
    returns_reserve: Decimal
    expected_failure_cost: Decimal
    allocated_overhead: Decimal
    other_variable_costs: Decimal = Decimal("0")

    @property
    def true_cost(self) -> Decimal:
        return sum((getattr(self, field) for field in self.__dataclass_fields__), Decimal("0"))


@dataclass(frozen=True)
class MarketEvidence:
    condition: Condition
    sold_median_gbp: Decimal | None
    sold_sample_size: int
    observed_at: str | None
    active_median_gbp: Decimal | None = None


@dataclass(frozen=True)
class PriceDecision:
    offerable: bool
    price_gbp: Decimal | None
    required_base_gbp: Decimal
    reason: str


def condition_allowed(policy: ConditionPolicy, condition: Condition, consent: bool) -> bool:
    if condition == Condition.NEW:
        return True
    if not consent:
        return False
    if policy == ConditionPolicy.NEW_OR_REFURBISHED:
        return condition == Condition.REFURBISHED
    return policy == ConditionPolicy.USED_ALLOWED


def supplier_allowed(mode: FulfilmentMode, offer: SupplierOffer) -> bool:
    if not offer.approved or offer.supplier_confidence < Decimal("0.8"):
        return False
    if offer.channel == "software":
        supplier=offer.supplier.strip().casefold()
        if supplier == "ubuntu":
            # An official Ubuntu download is a zero-cost, non-physical
            # Playbook component. Never let a positive-cost offer use this route.
            return offer.item_gbp == offer.delivery_gbp == offer.fees_gbp == offer.risk_gbp == Decimal("0")
        if supplier in {"gamers_outlet", "gamers outlet"}:
            # Reviewed digital products enter this evidence channel only
            # after the exact licence offer was source-reviewed. A digital key
            # has no postage and must be available without supplier delay so
            # it cannot undermine Fast Track's physical-build commitment.
            return (offer.item_gbp > Decimal("0") and offer.delivery_gbp == Decimal("0")
                and offer.fees_gbp == Decimal("0") and offer.delivery_working_days == 0)
        return False
    if mode == FulfilmentMode.PRIORITY:
        # Fast Track is limited to approved retailer channels; current stock,
        # condition, confidence, total delivery commitment and capacity remain
        # enforced by the quote and checkout policy.
        return offer.channel == "retail"
    if mode == FulfilmentMode.STANDARD:
        vendor = offer.supplier.strip().lower()
        flexible_only = (vendor.startswith("ebay") or vendor.startswith("vinted")
            or vendor.startswith("alibaba"))
        return offer.channel == "retail" and not flexible_only
    return True


# Retailers that sell a next-working-day delivery option on in-stock parts. When
# a listing carries no estimate of its own, they qualify for Fast Track on that
# assumption. Owner rule, 16 Dec 2026; add a retailer here once it is confirmed.
NEXT_DAY_RETAILERS = ("overclockers", "scan", "ebuyer", "ccl", "awd_it")
NEXT_DAY_DEFAULT_SOURCE = "next_day_retailer_default"


def estimate_delivery_working_days(
    supplier: str, observed_days: int | None, prime_eligible: bool | None = None,
) -> tuple[int, str]:
    """Prefer listing-specific evidence, otherwise apply the agreed vendor defaults.

    Without a product page estimate, Amazon Prime defaults to one working day and
    other Amazon listings to five, the slow end of the agreed 3-5 days. This is
    an estimate for internal eligibility, not a customer delivery promise.
    """
    if observed_days is not None:
        return observed_days, "listing_estimate"
    vendor = supplier.strip().lower()
    if vendor.startswith("alibaba"):
        return None, "supplier_delivery_estimate_required"
    if vendor.startswith("amazon"):
        return (1, "prime_default") if prime_eligible is True else (5, "vendor_default")
    if vendor.startswith("ebay") or vendor.startswith("vinted"):
        return 7, "vendor_default"
    if vendor.startswith(NEXT_DAY_RETAILERS):
        return 1, NEXT_DAY_DEFAULT_SOURCE
    return 3, "vendor_default"


def eligible_offers(
    offers: list[SupplierOffer], mode: FulfilmentMode, policy: ConditionPolicy, consent: bool,
    *, priority_capacity: bool = False, now: datetime | None = None,
    supplier_arrival_limits: dict[FulfilmentMode, int] | None = None,
) -> list[SupplierOffer]:
    if mode == FulfilmentMode.PRIORITY and not priority_capacity:
        return []
    if mode == FulfilmentMode.READY_TO_SHIP:
        return []
    now = now or datetime.now(timezone.utc)
    # Legacy callers retain historical caps. Playbook quote callers supply
    # explicit supplier-arrival bounds and separately enforce total customer
    # delivery time, including workshop and courier.
    if supplier_arrival_limits is None:
        supplier_arrival_limits = {
            FulfilmentMode.PRIORITY: 1,
            FulfilmentMode.STANDARD: 3,
        }
    arrival_limit = supplier_arrival_limits.get(mode)
    filtered = [
        offer for offer in offers
        if offer.stock_confirmed
        and _recent(offer.observed_at, now, EVIDENCE_FRESHNESS)
        and supplier_allowed(mode, offer)
        and condition_allowed(policy, offer.condition, consent)
        and (arrival_limit is None or (offer.delivery_working_days is not None
            and 0 <= offer.delivery_working_days <= arrival_limit))
    ]
    return sorted(filtered, key=lambda offer: offer.landed_gbp + offer.risk_gbp)


def _recent(value: str | None, now: datetime, maximum_age: timedelta) -> bool:
    if not value:
        return False
    try:
        observed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    return timedelta(0) <= now - observed <= maximum_age


def evaluate_price(
    costs: CostStack,
    market: MarketEvidence,
    condition: Condition,
    minimum_contribution_gbp: Decimal,
    minimum_margin_fraction: Decimal,
    *, premium_gbp: Decimal = Decimal("0"),
    market_tolerance_fraction: Decimal = Decimal("0.10"),
    now: datetime | None = None,
) -> PriceDecision:
    values = [*(getattr(costs, field) for field in costs.__dataclass_fields__), minimum_contribution_gbp, premium_gbp]
    if any(value < 0 for value in values) or not 0 <= minimum_margin_fraction < 1 or market_tolerance_fraction < 0:
        raise ValueError("Costs, contribution, premium and market tolerance must be nonnegative; margin must be below 1")
    true_cost = costs.true_cost
    base = max(true_cost + minimum_contribution_gbp, true_cost / (1 - minimum_margin_fraction))
    base = base.quantize(MONEY, rounding=ROUND_HALF_UP)
    required = (base + premium_gbp).quantize(MONEY, rounding=ROUND_HALF_UP)
    if condition != market.condition:
        return PriceDecision(False, None, base, "Market evidence condition does not match the build")
    if market.sold_median_gbp is None or market.sold_sample_size < 3 or not _recent(market.observed_at, now or datetime.now(timezone.utc), timedelta(days=30)):
        return PriceDecision(False, None, base, "Insufficient sold-market evidence")
    if required > market.sold_median_gbp * (1 + market_tolerance_fraction):
        return PriceDecision(False, None, base, "Required price is not commercially credible against sold evidence")
    return PriceDecision(True, required, base, "True cost, contribution and sold-market gates passed")
