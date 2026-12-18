# Playbook commercial engine

**Status:** Required product behaviour; implementation incomplete  
**Date:** 13 October 2026  
**Customer-safe:** No; proposed copy requires verified offers before publication

## Owner redesign — 3 December 2026

This direction supersedes conflicting candidate-selection and source-pace rules below but does not waive the established quote, margin, evidence, compatibility, review, release or publication gates. Keep one compatible technical BOM for each customer-type × tier cell and retain three distinct source/quote choices for Standard, Fast Track and Flexible. Use all eligible products in the captured Amazon UK Best Sellers lists by physical component role (NVMe/SATA separately; cases included), with exact ASIN/CPK identity and at least one current linked supplier offer. RAM is limited to desktop DDR4/DDR5 DIMMs, excluding laptop SO-DIMMs and server/registered/persistent memory. Filter by authored customer workload first; then Budget selects the lowest verified landed-cost fit, Mid-range the median-priced fit, and High-end the best evidenced performance/fitness. Preserve tie-break and source rationale; never treat Amazon rank as unit sales or missing demand evidence as zero.

Standard requires every component's current exact supplier ETA to be at most five working days. Fast Track requires current next-day/one-working-day evidence for each component. Flexible has no ETA cap and makes no arrival promise. A default retailer estimate or unverified Prime flag cannot establish a capped pace. Deterministic source-backed fit is required and the existing local-only compatibility review must run for every proposed full build; unknowns stay unresolved. After a complete, committed scrape batch, use an idempotent durable Playbook refresh; never refresh on partial item ingestion. A landed component cost change of at most 5.00% can update a complete quote only through existing commercial gates; a change greater than 5.00% requires an owner-reviewed proposal showing the affected complete prices in all three paces. Preserve immutable paid-order snapshots.

Implementation status for this owner redesign is tracked separately. The requirements above are not a claim that every service path has shipped or passed runtime verification.

## MVP rollout override — 20 October 2026

The owner approved a simpler matrix with minimal routine involvement. The enabled MVP policy initially offers Standard delivery and fixed base configurations, deferring automatic upsells and the other delivery modes. Existing three-mode policies remain compatible; explicit enabled-mode checks enforce the MVP scope at quote time. Product photos and finished models remain owner decisions. Approved photos can support publication while an exact 3D model is pending; unapproved or mismatched models remain private.

An owner-enabled policy may deterministically validate complete, current, nonconflicting labelled specifications from exact approved retailer sources and import verified new-retail supplier costs. It may not manufacture missing measurements, replace contradictory reviewed facts, approve uncertain licence terms or infer stock. Automatic publication reuses the full source/fit/economics/storefront gate, with per-cell budget ceilings and fixed price-movement anchors. Invalid published offers are paused with audit records; paid order snapshots are untouched. This supersedes the older mandatory operator-click wording below only for explicitly enabled MVP policies. The richer three-mode commercial engine remains the later product scope.

## Customer proposition

“Choose your pace. Choose your price.” Explain that more sourcing time can produce a lower price for the same selected PC, while eligible Fast Track builds cost more for priority sourcing and workshop handling. Standard provides the comparison baseline. Do not claim uniqueness against competitors without research.

Display Fast Track, Standard and Flexible together at relevant storefront entry points, curated build detail, configuration and checkout. Each available mode shows the full payable total, estimated delivery date/range, price difference against Standard and a short explanation. The selected mode and total travel through cart, payment, confirmation and portal. Ready-to-Ship remains completed stock with its own fulfilment options.

Suggested wording, only when backed by a valid quote:

| Mode | Explanation |
|---|---|
| Fast Track | Need it sooner? Pay more for priority sourcing and building. |
| Standard | Our usual build and delivery timetable. |
| Flexible | Happy to wait? Give us more time to source your parts and save £X on this build. |

Do not invent £X, fixed delivery promises or a discount percentage. If Flexible cannot beat Standard while meeting profit and evidence gates, it must not be presented as a saving. Show it as unavailable as a savings offer, with a reason. Any equivalent substitution requires a separately disclosed and accepted configuration; used/refurbished parts require explicit condition consent. Waiting must not silently buy a different specification, condition or warranty.

## Playbook ownership and economics

Each customer-type × budget cell owns a versioned commercial policy linked to the existing canonical cell identity. Reconcile the current Playbook, curated segment and authored definition representations before adding another source of truth.

The policy references its core BOM and compatibility/capability constraints, eligible component upgrades, cases, software and paid services. It defines mode eligibility, minimum contribution and margin, allowable premiums and savings, promotion bounds, evidence freshness, and review thresholds. Store observations and immutable quotes in linked records rather than continually overwriting the authored Playbook or paid orders.

Calculate each mode from eligible supplier offers for the same specification. Include landed parts, supplier postage, labour, workshop priority cost, packaging, outbound courier, insurance, payment/channel fees, warranty and returns reserves, expected failures, overhead, and applicable tax treatment. Evaluate final contribution and margin after every promotion and upsell combination. Percentage-of-sale fees/reserves must be solved against the final selling price, not estimated from parts cost alone. Use Decimal money arithmetic and explicit rounding.

Compatibility facts must attach to the exact curated/custom catalogue listing selected by the Playbook. Capture explicitly labelled retailer properties with the listing URL and capture time, then present supported fields as review-only suggestions. Preserve technical properties from an exact identified product page even when its selected seller offer, price or stock is unavailable; keep those facts separate from last-good commercial evidence so they cannot make an offer purchasable. An operator must inspect the exact source before those fields enter `raw_specs.configurator` as reviewed evidence. Ignore ambiguous package dimensions, generated/AI measurements, and unlabeled values; missing facts remain unknown and keep the build or upsell blocked. A changed capture invalidates its review fingerprint. Case clearance facts use the same listing evidence and remain separate from supplier stock/price approval.

For exact Amazon bestseller ASINs, refresh technical attributes through Catalog Items API v2022-04-01 in batches of at most 20 when the Amazon SP-API Product Listing role is enabled. A denied API response is an external access gate: preserve last-good facts, throttle retries, expose the reason in DEV, and continue using exact retailer-page/title facts. Do not treat generic item/package dimensions as component fit measurements.

Flexible savings may share genuine procurement savings while preserving the segment's profit floors. Fast Track premiums must cover incremental costs and the configured contribution target. A global surcharge cannot establish viability for every segment. A market-supported price below the profitable floor means an unavailable offer or a reviewed build revision, never an automatic loss-making sale.

## Continuous commercial maintenance

Background processes refresh supplier price, stock, condition and delivery evidence; invalidate affected quotes; and reassess the core build and every upsell per mode. A failed upsell must not hide an otherwise viable core build. A failed Fast Track route must not hide a viable Standard or Flexible route. Missing, stale or contradictory mandatory evidence prevents purchase of the affected offer.

Use event-driven invalidation when observations change plus scheduled reconciliation. Jobs need durable run records, input/output versions, idempotency, bounded retries/timeouts, concurrency control, last-success/freshness indicators and alerts. Existing paid orders keep their accepted commercial snapshot; changed procurement evidence triggers a separate exception workflow.

Automatically refresh observations, expire unsafe quotes and withdraw offers that fail approved rules. Automatically publish reprices only within an explicitly enabled, bounded policy. Larger price movements, changed specifications/conditions, new paid services, segment retirement and broader promotion experiments produce reviewable proposals with evidence and rollback. Do not assign build slots; use evidenced workshop readiness/capacity and the existing delivery-priority model.

## Demand, promotions and learning

Combine exact-product Amazon bestseller rank history, sampled vendor completed/sold evidence, Google/search interest, and FlipFlop's own searches, configuration choices, quotes, abandoned checkouts, purchases and returns. Preserve source, observation period, geography, sample size, entity/cell mapping, freshness and confidence. A bestseller rank is not sales volume; sampled completed listings are not total market sales; search interest is not purchase intent.

Detect sustained changes against comparable historical windows, seasonality and adequate samples. Produce emerging-demand watchlists and proposals to add, reshape or retire builds and upsells. Upcoming trends are uncertain hypotheses supported by leading signals; do not describe them as known future demand. Missing sources lower confidence and cannot become zero demand.

Recommend promotion focus by segment and mode using expected incremental contribution, conversion evidence, delivery feasibility and risk. High demand alone does not justify a discount; low demand alone does not establish that a discount will help. Record the proposed audience, duration, budget, control/comparison, minimum margin, expiry and stop rules. Honour active accepted quotes according to their expiry and revalidate changed configurations before payment.

Learn from predicted versus realised procurement cost, delivery time, conversion, contribution, returns and warranty cost. Begin with observable rules and calibrated parameters; introduce more complex models only when data supports measurable improvement. Backtest/time-split evaluation and bounded experiments must beat the existing policy before promotion. LLMs may explain evidence and draft proposals; deterministic services own money, eligibility, compatibility and state changes.

## Source audit on 13 October 2026

This is a source inspection, not live operational verification.

- `app/services/storefront_delivery.py`: global Fast Track fee defaults to £49; Standard and Flexible both return zero delivery fee. This service alone does not establish a cheaper Flexible build total. Supplier estimates do not demonstrate a complete workshop-plus-courier promise.
- `app/services/playbook_pricing.py`: existing catalogue-backed pricing validates selections and uses labour/overhead constants. Complete commercial ownership must be reconciled with the separate assessment service.
- `app/services/commerce_pricing.py` and `app/api/commerce_intelligence.py`: deterministic true-cost, margin, sold-market and evidence/quote foundations exist; the API explicitly describes assessments as not creating customer offers.
- `app/workers/scheduler.py`: external demand and Playbook evolution are registered hourly. Registration is not proof of successful recent ingestion.
- `app/services/playbook_evolution.py`: refreshes scores and creates pending proposals using fixed Google-interest rules and sold-flip evidence, including fixed profit-target multipliers. This does not establish outcome-calibrated autonomous commercial learning.
- `app/services/sold_market_demand.py`: explicitly treats collected completed listings as a bounded sample.
- `app/services/amazon_bestsellers.py`: bestseller ingestion/matching exists; complete coverage and use in every cell's commercial decisions remain unverified.
- Sibling `FlipFlop.shop/app/order/payment/page.tsx`: delivery choices exist; Flexible is labelled “included”. `app/delivery/page.tsx` also exists. Source inspection does not establish homepage prominence, rendered behaviour or a real Flexible saving.

## Delivery sequence and acceptance

The first admin-assessment implementation is recorded in [commercial quote implementation](../plans/2026-10-13-playbook-commercial-quotes.md). The [checkout integration](../plans/2026-10-13-commercial-checkout-integration.md) now connects explicitly enabled core policies to curated/customer comparisons, authenticated payment preparation and order recovery, with disposable PostgreSQL and simulated browser validation. Live commercial policy population, provider verification and broader autonomous behaviour remain outstanding; this does not complete the whole sequence below.

1. Trace existing storefront totals through quote/payment/order and reconcile canonical cell ownership. Add a single server-owned per-cell, per-mode quote contract using the existing economics/evidence foundations. Validate with disposable data: identical specification, complete costs, percentage fees/reserves, profit floors, stale/missing evidence and impossible delivery. Do not apply schema changes to production.
2. Expose those quotes in admin Playbook commercial review and storefront mode comparison. Verify a customer can see a genuine Flexible saving before checkout, choose a mode, and pay exactly the accepted server total. Verify upgrades, promos, expiry, tampered requests, confirmation and portal snapshots.
3. Wire supplier updates to quote invalidation and safe offer withdrawal. Verify a removed listing disables only affected modes/options, an expired job cannot overwrite newer evidence, and a paid order is never silently repriced.
4. Connect source-labelled demand histories to cell-level proposals, promotion recommendations and emerging-trend watchlists. Show why each recommendation exists and where evidence is insufficient. Verify source outages, sparse samples, seasonality and duplicate observations.
5. Close the learning loop with realised outcomes and evaluation reports. Enable bounded autonomous repricing only after shadow runs show correct economics and offerability. Production publication remains a separate release approval.

Completion requires API, admin and sibling storefront evidence, migrations against a disposable `_test` PostgreSQL database, rendered customer journeys and background-job run/freshness evidence. Documentation or source inspection alone does not complete this engine.

## DEV verification on 14 October 2026

The generated review route is available at `/playbooks/commercial`. It shows the source-linked product, captured condition, stock statement, item price, postage and supplier arrival for each cell. Missing inbound postage is costed as £0.00 and labelled as a costing assumption, never as proof of free delivery. Supplier arrival uses captured delivery timing or the central vendor default. A cross-cell review table deduplicates exact listing pages and offers one explicit batch approval, while retaining per-cell review. Review requests are bound to the exact supplier-capture fingerprints, so unrelated proposal recalculations do not invalidate review. A batch can save unchanged captures while leaving changed or unavailable captures pending; proposals that are no longer pending are skipped rather than cancelling the batch. The admin can review the newly displayed evidence later, without scraping or publishing. Saving source evidence does not enable customer prices or publication. Generating or refreshing a proposal is read-only with respect to reviewed supplier evidence; only an explicit admin review action may import those facts. Amazon exact-product table fields are preserved for review as retailer specifications; they remain explicitly unapproved and do not satisfy compatibility until recorded in the reviewed engineering contract.

Focused API/service tests, admin page tests and TypeScript checks pass. Thirty-five disposable PostgreSQL commercial automation, core checkout, configuration review and exact-upgrade checkout tests pass against `flipflop_readiness_test`. The current DEV audit reports 0/24 public or approved selling prices, no published upsells, no supplier-cost approvals, and no workshop-capacity evidence. The latest Amazon OS-list refresh returned 75 products without scraper errors. Windows 11 Home still has no exact-page price. Windows 11 Pro has an exact £402.25 product-page price, but current stock is unknown and arrival is estimated at 10 working days. Neither is currently a complete source-backed licence offer for all required cells.

Historical snapshot: the admin review queue had 37 distinct exact supplier listings across 130 proposal uses and 11 motherboard suggestions awaiting review. The authored-BOM check now models extra storage and dual-boot software as distinct required roles. The 15 October continuation refresh resolved the prior three missing-second-drive and three missing-dual-boot-product blockers across all 24 proposals. Current DEV evidence is in [the continuation readiness report](../../FlipFlop.shop/output/dev-readiness-2026-10-15-continuation/README.md): 37 distinct supplier listings across 130 proposal uses, 14 motherboard suggestions awaiting review, 13 complete hardware BOMs, 0 compatibility-verified proposals, 0 proposals with all three delivery prices and 0 ready for approval. Twelve cells still lack a matching catalogue OS product. Supplier and motherboard review, fresh stock/postage/arrival evidence, exact compatibility, workshop-capacity evidence and all three mode prices remain prerequisites. No evidence was approved and no cell was published. Gated checkout tests do not prove the current catalogue can satisfy these purchase gates.

## DEV source-capture follow-up on 15 October 2026

Amazon exact-product capture now falls back to the existing serialized Playwright browser when plain HTTP does not expose the selected offer. A live check of the exact Windows 11 Pro ASIN captured £402.25 from seller `coseon-de`, an Amazon availability statement (“Usually dispatched within 3 to 4 days”), and the conservative end of the displayed delivery window (10 working days). Amazon did not expose a verified postage amount, so this is still not an approvable landed supplier offer. Windows 11 Home remains unpriced. The refresh reprocessed 23 of 24 selected product records; the audit still reports 0/24 ready, 0 approved public prices, 0 published upsells, 0 compatibility-verified proposals, 0 complete three-mode quotes, 0 supplier evidence approvals and 0 workshop-capacity evidence. Twelve OS proposals remain unmatched, three builds still require a second storage device, three need dual-boot software represented, and 12 motherboard suggestions await operator review. Focused capture/OS/BOM regressions pass (9 tests). Current evidence is in [the 15 October readiness report](../../FlipFlop.shop/output/dev-readiness-2026-10-15-loop/README.md); this capture change does not approve supplier facts or publish a cell.
The live Pro page capture is not a complete offer: the exact listing has shown a £402.25 price, seller `coseon-de`, a dispatch statement and a 10-working-day maximum arrival, but no verified postage. Home and Pro offer capture is unresolved on the latest run; neither counts as approved OS cost or stock. This earlier 15 October snapshot reported three missing second drives and three missing dual-boot products; the continuation audit supersedes it and records those requirements as represented. The current blockers and precise counts are in [the continuation readiness report](../../FlipFlop.shop/output/dev-readiness-2026-10-15-continuation/README.md). The capture path does not approve supplier facts or publish a cell.

## Multi-item storefront support — 15 October 2026

The storefront asset resolver treats secondary storage as storage media and requests no physical 3D asset for operating-system licenses. The curated page keeps all required roles visible for choice and pricing. Storefront regression tests pass (83 tests), TypeScript passes, and the production build compiles. Exact physical placement of a second drive still requires an approved case asset with a reviewed second storage anchor; a generic preview position must not be treated as compatibility evidence.

## Scheduled refresh observability — 15 October 2026

The hourly catalogue-owned Playbook refresh uses the durable `playbook_refresh_runs` lifecycle and captures current sources before recalculating proposals. The admin automation status endpoint reports whether the API setting is enabled, whether the scheduler registered the job, its next run, and the latest scheduled, changed-fact rebuild and manual run records. Separate hourly demand and sales evolution jobs update the legacy `Playbook` demand proposals, while commercial reconciliation refreshes previously reviewed supplier evidence. When that reconciliation imports changed price or availability evidence, it automatically queues one coalesced, durable proposal rebuild; a one-minute worker runs it after other Playbook jobs clear. Approving reviewed supplier, licence or engineering facts also triggers proposal recalculation. Curated proposal assembly now ranks otherwise-equivalent eligible components using exact paid variant choices over the previous 90 days, first within the same cell and then across curated cells. Compatibility and current source price, stock and postage evidence take precedence; Amazon bestseller rank remains another demand input. The component's paid-order counts and window are included in the proposal for review. Paid orders by cell and delivery mode are also reported for current and prior 30-day periods. Consented pseudonymous sessions that viewed, configured, added a build to cart or started checkout remain visible as separate funnel signals and are deleted after 90 days; they are not used as sales counts because analytics opt-in visitors are a biased sample. Automated signals only shape pending proposals. Automation never approves new supplier evidence, final selling prices or publication. Routine source refresh and rebuild buttons have been removed from the operator page; the remaining screen is for monitoring status and reviewing decisions that require a person.

## OS catalogue follow-up — 15 October 2026

Exact-page capture confirmed that the current Amazon Windows 11 Home bestseller (ASIN B09XJ8VSRB) and Ubuntu 24.04 bestseller (ASIN B0C6DZGKYP) are currently unavailable, so neither has a current seller offer or price to approve. The exact Windows 11 Pro bestseller (ASIN B09XJ8PM2X) is captured at £402.25 from seller `coseon-de`, with stock evidence, but arrival is estimated at 10 working days and postage is unconfirmed; it is therefore ineligible for the current Fast Track, Standard and Flexible commitments. A separate Pro listing remains unpriced. The capture path now prioritizes the authored Windows 11 editions and Ubuntu 24.04, records explicit unavailable evidence, and carries valid exact-page prices into catalogue listings. The audit counts the newest source row once per ASIN. Current evidence is in [the 15 October OS source report](../../FlipFlop.shop/output/dev-readiness-2026-10-15-os-source-fix/README.md). Supplier/board review and sourcing remain open; no prices or cells were approved or published. Backend focused tests: 82 passed; commercial workflow and exact-checkout tests: 73 passed with nine passing subtests on `flipflop_readiness_test`.

## Latest live DEV audit — 15 October 2026



## Playbook continuation — 15 October 2026

The Playbook now falls back to a same-source overall PassMark score when a workload-specific gaming/workstation score is unavailable. The evidence labels the requested metric and whether the available score is workload-specific; it never invents a gaming or workstation score. This enabled the DEV rebuild to assemble 18/24 hardware drafts (up from 16), with no change to review, fit, supplier-stock, delivery-price or publication gates. The exact-fact queue now includes upsell alternatives as well as base components. A 64-product DEV pass captured 41, retained one last-good capture and left 22 unresolved; Amazon's catalogue-attribute API returned unavailable responses for the current account role. The latest read-only audit still reports 0 compatibility-verified, 0 complete three-mode prices and 0 ready proposals. It identifies six remaining incomplete BOMs: missing supplier-matched CPUs in four cells, an unpriced AI PRO GPU, and CPU/RAM/second-drive catalogue gaps in the high-end AI workstation. No source facts were approved and no cell was published.

## Latest scheduled DEV refresh and approval queue — 15 October 2026


### Playbook catalogue sync and alternative-capture follow-up — 15 October 2026


The refresh pipeline now syncs captured offers into the catalogue after exact capture, and the captured-facts rebuild performs the same local sync before proposal recalculation. Both paths avoid repeating the remote Ubuntu availability check and keep new catalogue variants pending review. Missing CPU/GPU roles also prioritize exact-page capture of alternatives only when a same-source PassMark overall score meets the missing target; CPU alternatives must match the known socket and explicitly identify integrated graphics when the authored cell has no discrete GPU. GPU alternatives must meet the authored VRAM floor. This collects review evidence only; assembly still needs reviewed fit facts and a current, approved supplier offer.

The Amazon Top-20-per-role catalogue contains Ryzen 5 5600GT and Ryzen 7 8700G alternatives relevant to missing integrated-graphics CPU roles. Their exact pages were attempted in DEV, but Amazon exposed no selected GBP price for either. No catalogue price or stock was inferred, and neither can fill a saleable BOM. The refreshed [15 October follow-up audit](../../FlipFlop.shop/output/dev-readiness-2026-10-15-capture-refresh-followup/README.md) reflects the post-refresh state. A durable captured-facts rebuild succeeded but created no new variants and did not change the 19/24 complete count.

The three focused suites for Playbook refresh/approval boundaries, bestseller catalogue sync and exact product capture pass (29 tests). No supplier, engineering, capacity, selling-price or publication approval occurred, and no production deployment was performed. The authenticated admin review screen remains `http://localhost:4312/playbooks/commercial`; it is the operator gate for current source facts and engineering suggestions.

### Operating allowances updated 22 October 2026

Owner-approved defaults: outbound delivery fallback £20, separate insurance £15, labour £0, and packaging £6 per build. These are pricing allowances; missing supplier item prices, delivery evidence and market evidence remain explicit blockers. Existing approved policy snapshots retain their recorded costs.

Proposal-only recalculation is available through `refresh_playbooks(..., maintain_live_offers=False)`. It updates pending proposals and their audit events while skipping automatic publication and withdrawal. Normal scheduled refresh behaviour is unchanged.

Investigation on 22 October: all 24 proposals were recalculated using the updated allowances, with 21 complete hardware selections and none ready for approval. Exact-page retries for three GPUs captured two offers; Galileo's RTX 5050 page still exposed no selected GBP price. The other two selected offers still lacked verified supplier postage. Titan and Odyssey require 1200W PSUs, but the eligible curated candidate pool inspected contained supplies up to 1000W. Other blockers include compatibility evidence, product media, delivery timing and reviewed complete-PC market comparisons. An outbound courier allowance does not establish supplier postage, stock or delivery evidence.

Refresh regression fixed: equal-ranked catalogue products can have mixed known and missing prices. Candidate sorting now orders missing prices after numeric prices rather than comparing `None` with a number. Regression coverage exercises the catalogue loader with tied ranks and mixed missing, zero and positive prices. Database-backed loading across all eight segments and the 24-cell operational book succeeded after the fix.
