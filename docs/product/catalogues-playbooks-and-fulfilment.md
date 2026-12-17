# Playbooks, catalogues and fulfilment

**Status:** Current product rules  
**Last reviewed:** 2026-11-27
**Customer-safe:** No; use the support knowledge base for customer answers

## Owner instruction — Playbook publication audit, 27 November 2026

This instruction supersedes older Playbook workflow steps that conflict with it.

- Component availability is established by at least one underlying supplier
  listing linked to each required component. Do not require a separate human
  availability approval; use the captured price and source data in the existing
  price calculations.
- Compatibility review must ask the local LLM about the selected build. Check
  CPU and motherboard socket fit; for an AM4 system, require an AM4 CPU and
  DDR4 memory; check that the motherboard fits the case and the GPU fits inside
  the case. Use the saved source facts and leave missing facts unresolved.
- Software-key review is limited to whether a supplier listing exists for a key
  included in the build. Legal and licensing decisions belong to the owner and
  are outside the Playbook publication workflow.
- Workshop planning is not a required Playbook publication step. Remove it from
  the Playbook end-to-end process and do not make workshop planning evidence a
  publication prerequisite.
- The Playbook includes an **AUDIT** tab for each segment. It reports linked
  listings/availability, approved photos, approved 3D models, local-LLM
  compatibility, price checks, delivery-pace products and key listings. A green
  tick means the check succeeded, a red cross means it failed, and a blank means
  it has not run or does not apply. The audit reports evidence state; it does
  not itself publish a segment.

## Automated workshop compatibility review

The Playbook scheduler reviews complete saved build proposals in the background.
The workshop scorecard includes BIOS, memory, clearances, cooling, power, storage
lane sharing, headers and combined fit. It stores a verdict and cited evidence
per check. Missing evidence is unverified. Changes to the selected hardware or
workshop configuration invalidate the saved review.

The worker uses the local model service and the engineering and manufacturer
facts captured for each part. It retains URLs already attached to those facts.
Missing source evidence is marked unverified. The workshop scorecard appears
in the proposal's compatibility view and runs separately from Playbook fit checks.

## DEV publishable Playbook target — 14 December 2026

The DEV publication target is at least **100 distinct active, eligible PC case variants selectable** in the shared Curated catalogue. Count unique active compatible case products, not historical/hidden/unavailable products or duplicate supplier listings. This target supplements the existing all-eligible-cases catalogue policy; it is not met merely by having 100 case ranks in a captured source. Do not substitute generic case models for exact product availability or claim the target is met without a current catalogue audit.

Retain the current eight customer segments and their 24 authored cells; do not inflate the segment count to satisfy the case target. Each segment must have a complete proposed build with component-level cost proposals and complete-build selling-price proposals for Fast Track, Standard and Flexible. A pace may remain unavailable with explicit evidence-backed blockers; it must not be enabled or priced as sale-ready when its required source/ETA/cost evidence is missing. Every selected physical component requires an owner-approved photo and approved 3D model before that segment is publishable; software/licence components remain exempt from physical media requirements.

**Proposal identity across delivery paces — owner clarification, 14 December 2026:** the 8 customer types × 3 budget tiers × 3 delivery paces define up to 72 assessment cells, not necessarily 72 distinct build proposals. Reuse one proposal identity where the customer type, budget tier and component BOM are the same across paces. Represent pace-specific source eligibility, landed cost, delivery evidence, price and blockers against that proposal. Create a distinct build proposal only when the evidence-backed solution requires a different BOM or other materially different build; a retailer/ETA difference alone changes the pace assessment, not the build identity. Deduplicate by the actual normalized component configuration and preserve each pace's retailer/ETA evidence and eligibility independently. Never claim a pace is available without current listing-specific evidence meeting its delivery commitment.

The Playbook manager is an always-on DEV responsibility: scheduled source/proposal reconciliation, changed-fact rebuilds and a fail-closed live-availability watchdog must remain registered and observable. It must keep component-level cost proposals current and compare cumulative exact landed BOM cost to the frozen last-owner-approved repricing baseline. A cumulative movement of **5.00% or more** requires an owner-reviewable complete-build price proposal for each affected delivery pace, with before/after landed totals, movement, component deltas and the corresponding pound-for-pound proposed selling-price change. It must not silently reset the baseline or bypass existing compatibility, freshness, margin, budget, market, price-anchor, exact-revision approval, or immutable paid-order gates. DEV automation must not enable production/LIVE writes.

Baseline evidence is dated and must be refreshed before work is considered complete. The 13 December 2026 recheck reported 24 proposals, zero ready for approval, zero complete three-pace prices, zero compatibility-verified proposals and zero proposal-linked photo appearances. A live DEV recheck on 14 December 2026 returned 1,078 case catalogue records (875 active, 203 hidden), with 111 distinct cases selectable from the public case endpoint. That is still not evidence for 100 fully eligible offers: the sample selectable records can lack an exact supplier offer and physical dimensions. The same live proposal response contains 24 cells, all blocked; 0/24 have verified compatibility, and the inspected cell had no case or RAM supplier product, so Fast Track, Standard and Flexible were all unavailable. Its 134 physical component appearances had approved photos, while only 3 had approved 3D models (131 were still `DRAFT_CREATED`). Refresh this evidence after each DEV rebuild; raw active counts and proposal-linked media are separate measures.
## Playbook model

**Customer delivery choice, owner instruction 27 October 2026:** the customer selects Fast Track, Standard or Flexible pace. The Playbook retains a sourcing option for every required component under each pace and prices the complete compatible build from those choices. Standard sources require current listing-specific supplier ETAs of no more than five working days; Fast Track sources require current listing-specific next-day/one-working-day evidence. A retailer-wide default or unverified Prime claim is not delivery evidence. Fast Track and Standard still require supplier arrival plus workshop and courier time to meet their full promises. Flexible has no delivery deadline, ETA ceiling or promised delivery date; arrival estimates are internal sourcing evidence. Missing or unverifiable ETAs disqualify that source from the affected capped pace only. Missing eligible component sources make that pace unavailable with the exact gap shown. This supersedes the Standard-only MVP restriction and any fixed Flexible delivery ceiling. Hardware requirements, compatibility, source freshness, condition and profit rules apply to every pace.

Standard remains the catalogue's base offer. An unavailable Fast Track or Flexible source option keeps its reason visible without blocking an otherwise verified Standard offer. Publication enables only the reviewed available paces, and checkout rejects disabled paces. The existing whole-proposal budget gates below still apply.

**Owner-approved product direction, 22 October 2026:** the target matrix is customer use case ×
capability tier. Essential, Enhanced and Advanced are common column levels; each cell explains its
benefit using a use-case-specific name and measurable workload criteria. Customer budget is a filter,
not a definition of capability. Prices follow validated configuration, landed cost, channel economics
and comparable-market evidence. See [product strategy](./product-strategy.md) and the
[draft capability matrix](../playbook/specifications/2026-10-22/matrix.md).

For the operational budget cells, a missing `budget_max` keeps the cell paused; a delivery pace above that cell's configured `budget_max` is unavailable and blocks the proposal from approval. The system must not lower the authored BOM or margin to force a price under the ceiling; a revised BOM must be proposed and rechecked separately.

The operational budget matrix, upgrade price rules and declared budget-tier software mapping below
describe the current implementation. They remain in force until an explicit migration. Legacy labels
are compatibility mappings, not the new customer proposition. No cell ID, order snapshot, profit floor,
budget ceiling, publication authority or current offer is changed by this product decision.

The admin operational home is one customer-type × budget matrix. Each cell shows its base build, Standard price, estimated contribution, delivery estimate and status. Photos and finished-model approvals open on that build. Previous operational pages are retained under Advanced diagnostics rather than being the everyday workflow.

**MVP reset approved 20 October 2026, with later owner clarifications:** each cell has one base component configuration. A customer may choose among current cases that pass the selected motherboard form-factor and full saved compatibility checks; the service assigns a stable pseudo-random compatible default per cell, while retaining the alternatives as selectable options. Case alternatives are not forced into the CPU/GPU tier percentile. The 27 October customer-pace instruction supersedes the original Standard-only scope: all three paces are assessed, with per-component source coverage and explicit eligibility. Upgrades retain their existing review rules. The owner approves product photos in one shared catalogue grid; approval is reused across Curated, the from-scratch builder and every segment. Local Qwen does not select or approve photos. Automatic model preparation uses the owner-approved single photo. Existing model references and GLBs are preserved when photo approvals change. Finished models retain their recorded quality, scale and rights checks. **Owner instruction 27 November 2026:** each segment's publication audit requires approved photos and an approved 3D model for its selected physical components.

Routine collection, source-backed specification validation, supplier-cost reconciliation, local-LLM compatibility checks and bounded publication are automated after one-time operating-rule setup. The 27 November audit asks the local LLM to check CPU/motherboard socket fit, AM4 CPU and DDR4 requirements for AM4 builds, motherboard-to-case fit, and GPU-to-case fit. Missing or contradictory source facts remain unresolved. Proposals are saved before model calls run; review results are tied to the physical evidence and discarded if that evidence changes. Price, postage and software-only changes reuse unchanged physical evidence. Rules record per-cell budget ceilings, tier profit floors, a fixed published-price anchor and allowed movement. One linked underlying supplier listing per component is the Playbook availability evidence; its captured price is used in the existing calculations. Key checks establish listing presence only; legal and licensing decisions belong to the owner. Workshop planning is outside the Playbook publication process. The AUDIT tab summarizes each segment's listing, media, compatibility, pricing, pace-product and key-listing state with success, failure or not-yet-run markers.

The customer Build Studio uses a separate deterministic compatibility service. Verified CPU/board socket, RAM generation, board/case form factor, GPU/cooler clearance, cooler socket and required PSU connector mismatches are hard failures. PSU wattage headroom, BIOS support, M.2/SATA slot counts and RAM/cooler clearance are warnings. Missing engineering facts remain unknown. Product inspection shows recent captured vendor offers and per-vendor price history; it does not imply live price polling. Manufacturer manuals are cached only from approved manufacturer domains and matched to exact component identifiers.

The detailed MVP implementation and verification limits are recorded in [implementation status](./implementation-status.md).

Admin pricing guidance (25 October 2026): a missing sale-ready Standard price can display an **Estimated minimum price** using selected supplier item costs, known postage and the existing Standard operating-cost, fee/reserve and margin policy. Unknown inbound supplier postage is costed at the owner-approved **£0 fallback** and must be labelled as an assumption; it is not verified free delivery. Missing components or missing item prices produce only a **Partial parts cost**, never a complete-PC selling price. The details list gaps and assumptions. These projections do not change offers, approved selling prices, budgets or checkout eligibility. For a High-end Standard draft, use reviewed complete-PC sold P75 evidence as a market cap when the required sample exists; when it does not, use the approved full-cost margin fallback and label the missing market evidence for owner review. If an available reviewed P75 is below the full-cost price, keep that proposal blocked for repricing.

When fresh, reviewed complete-PC comparisons match the selected BOM, the app automatically queues local-only LLM market-position advice in the background. It receives actual comparison titles, URLs and prices and chooses from deterministically computed price options at or above the provisional cost floor; unsupported prices and comparison IDs are rejected. Advice is cached by its specification, costs and evidence for 24 hours; failures back off for 15 minutes. Missing or stale comparisons remain visible as evidence gaps. The advice never publishes a build or supplies missing supplier facts. No cloud-model fallback is allowed for this task.


Each Playbook cell is one customer/use-case row crossed with one budget tier: Budget, Mid-range, or High-end. A recommendation matches when its components meet the cell's hard requirements and its CPU/GPU capability is in an equal-or-better benchmark tier. Exact model matching is not required.

The same equal-or-better rule applies to:

- Curated-for-you candidate builds;
- Ready-to-Ship matching;
- potential flips proposed as complete builds;
- flip-derived components where those components are permitted;
- AI review of manually entered or uploaded Ready-to-Ship builds.

Curated builds offer automatic component upgrades from the active curated catalogue. An upgrade is eligible only when its current market median is higher than the Playbook component it replaces, the listing and catalogue variant are active, the complete selected system passes compatibility checks, and the priced build total (including case, assembly and overhead) stays within 120% of that cell's `budget_max`. The server repeats these checks when evaluating and pricing a selection; client-supplied IDs or prices do not bypass them. Missing market median, stock, compatibility or segment budget evidence means the option is not offered. Saved admin-reviewed offers may still provide customer guidance, but they are not a prerequisite for an eligible upgrade.

Stored CPU/GPU benchmark evidence can help explain an upgrade's likely benefit when available. It is advisory and is not an eligibility gate for automatic upgrades; do not claim performance gains without matching benchmark evidence.

Made-by-you customers declare Budget, Mid-range, or High-end in the custom studio. That choice identifies the software Playbook cell used for their recommended installation list; it is not inferred from the final component total. The declared tier travels with shared/exported builds, cart, payment metadata and order snapshot so normal payment confirmation and Stripe webhook recovery resolve the same reviewed software profile. If a cell has no separately reviewed software profile, use that customer type's reviewed default and retain the declared tier in the order record.

## One component catalogue

**Owner instruction, 27 October 2026:** Windows keys remain with the original Gamers Outlet supplier and its existing Home/Pro product links. Rebuilds and source reviews must preserve that choice. Fix missing capture and commercial integration against those offers; do not substitute another Windows vendor. A vendor change requires a new explicit owner instruction. **The 27 November 2026 instruction limits the Playbook key step to checking listing availability; the owner handles legal and licensing decisions.**

An exact captured Windows key listing supplies its captured cost and listing-availability evidence. The Playbook does not decide activation eligibility or resale rights; those legal decisions belong to the owner.

Windows remains an OS choice on a Playbook build. Distribution-rights review is recorded for the exact supplier offer, but it is not a prerequisite for publishing the hardware build; publication and customer purchase readiness continue to use their other source, compatibility, cost, delivery, and media checks.

**Approved simplification, 21 October 2026:** Curated is the only component catalogue. Curated-for-you starts with a Playbook recommendation; Made-by-you starts with an empty 3D build and chooses from the same products. There is no separate Custom catalogue, independent component membership or Custom price list. Legacy API paths/columns remain only for compatibility and historical records.

The physical range contains every eligible product captured from the current Amazon UK Best Sellers lists for CPU, motherboard, GPU, desktop RAM, NVMe SSD, SATA SSD, PSU and CPU cooler, plus eligible actual PC cases from the captured Computer Cases list. There is no per-category or rank-based product quota. RAM candidates must be desktop DIMM memory with DDR4 or DDR5; laptop SO-DIMMs, server/registered memory, Optane and DDR-T products are excluded. Accessories, spare parts and category mismatches remain excluded. NVMe and SATA have independent roles; an ambiguous M.2 description does not establish its interface. Software/licences retain their separate approved sourcing rules and do not require physical-product photo approval.

An authored Playbook requirement may add an exact matching historical hardware identity when it is absent from the current captured range. Record the cell, requirement, role and source rank as the exception reason; this may include a specialist AI component. A historical price/rank is never current availability evidence. Inclusion does not prove compatibility or authorize sales. Compound storage requirements are evaluated separately for both drives.

The Playbook selector applies the cell's authored workload, exact product identity, capacity/platform constraints and CPU/GPU benchmark floor before tier ordering. For each non-case hardware role, Budget selects the nearest observed price to the nearest-rank 10th percentile, Mid-range the 50th percentile, and High-end the 90th percentile of distinct segment-fit products with current verified landed cost. High-end CPU/GPU candidates still need comparable same-source, high-confidence benchmark evidence and the authored performance floor; benchmark score does not replace the price percentile. Cases are selected from the verified compatible set, not this percentile rule. Demand evidence remains a tie-break only. Proposals record each role's source links, ASIN/CPK, eligible count, target percentile/price, selected cost, performance floor and demand tie-break evidence. Demand evidence comes only from captured records: exact-CPK eBay sold samples over 90 days; exact-ASIN Amazon rank/reviews over 30 days; exact CPU/GPU Steam survey matches from a batch no older than 45 days; and workload-relevant Google Trends signals over 14 days. eBay samples, Amazon rank/reviews and exact Steam share are secondary tie-breaks; Trends is broad segment context, not SKU sales. Bestseller rank is ordinal popularity, not units sold. Missing or stale sources remain explicit gaps, never zero-filled or described as influencing a choice. Budget and Mid-range do not choose an item with unknown landed cost; High-end CPU/GPU selection requires comparable benchmark evidence.

For automatic procurement price maintenance, compare each pace's fresh exact landed BOM cost cumulatively with the frozen snapshot from the last owner-approved full-build repricing, using decimal arithmetic; small automatic updates must not reset that baseline. Below 5.00% cumulative movement, pass the net BOM-cost difference through £-for-£ to the proposed complete-build price and recalculate the quote through the existing margin, budget, market, fixed-anchor, audit and approval gates. At 5.00% or more, pause automatic publication and require an owner-reviewed proposal showing before/after landed BOM cost, cumulative percentage and the same-pound proposed selling-price change for each affected pace. The owner approval advances the frozen baseline and price anchor; no active offer changes before exact-revision approval. If the £-for-£ amount fails a margin or market gate, keep the build blocked rather than bypassing that gate. Product identity, specification or condition changes remain source-review events rather than routine price changes. Accepted order snapshots are immutable.

Refresh reconciles membership rather than accumulating it. When a product falls outside the range it leaves the current catalogue unless it has a recorded requirement exception. Retain its listing, photo approval and cached model so it can return without duplicate generation, and preserve existing paid order snapshots. Deleted products remain excluded. If a source category cannot be refreshed, preserve its last known range and require current supplier evidence before sale.

Successful scheduled Amazon captures reconcile this range and enqueue a Playbook rebuild. The existing bounded maintenance loop re-evaluates compatibility, source availability, pricing, margin, approved media and publication rules. It may update eligible enabled cells; a ranking change never waives a blocker or changes a paid order. Missing photos remain owner work in the shared approval grid.

Fresh out-of-stock evidence also queues that rebuild. Candidate selection prioritises fresh, in-stock supplier evidence and excludes non-active catalogue variants. If a build component is out of stock or no longer active in the shared catalogue, and a different active product is selected, the proposal records the old part, replacement and source evidence, then rechecks complete-build compatibility, source freshness, price, margin, media and publication limits. The live cell is paused while its own current evidence is unsafe; a replacement is published only through the existing enabled bounded policy, otherwise it remains a reviewable proposal. Paid order snapshots are not rewritten.

Extension `curated`, `custom`, `top10bestsellers` and `allbestsellers` tags may remain historical/source metadata; they no longer independently assign catalogue membership. Ready-to-Ship sourcing remains a separate complete-PC/inventory workflow, not another component selection range.

## Product and sourcing rules

| Product | Customer choice | Catalogue | Flip components | Auctions, eBay and Vinted |
|---|---|---|---|---|
| Ready-to-Ship | Sold as built | Complete | Allowed | Allowed when approved and commercially viable |
| Curated-for-you | Playbook recommendation plus eligible automatic component upgrades | Curated | Flexible delivery only | Flexible delivery only |
| Made-by-you | Empty build with compatible choices from the shared range | Curated | Flexible delivery only | Flexible delivery only |

Vinted, eBay marketplace listings, and eBay auctions are excluded from rapid/standard made-to-order sourcing. They default to the slowest supplier group and may be used only for Flexible delivery after condition, seller, payment protection, and expected-arrival checks.

## Delivery evidence and defaults

Supplier delivery logic uses this precedence:

1. A listing-specific estimated delivery date or range captured for the selected service by the scraper.
2. A marketplace/carrier estimate derived from structured listing evidence.
3. An administrator override for the listing or vendor.
4. Vendor default.

A retailer may offer a faster paid service than its standard estimate. Evaluate that specific service only when the exact listing is in stock, its service/ETA applies to the UK destination and current cut-off, and its delivery cost is captured from the retailer's tariff or order quote. For example, Overclockers UK publishes one-working-day Express/Premium delivery with weekday cut-offs; do not infer product-level eligibility or a free surcharge from the retailer name alone.

Amazon Prime status should be scraped when it is visible and reliable. Prime listings receive the rapid default; non-Prime Amazon listings use Amazon's configured default. Any approved retail supplier can qualify for Fast Track when a current listing-specific estimate confirms supplier arrival within two working days; otherwise ordinary vendors default to the three-day supplier group. Vinted, eBay marketplace, and auctions default to seven days and remain Flexible-only. Defaults are assumptions and must remain distinguishable from scraped evidence.

Supplier arrival groups do not equal the customer delivery promise. The latter also includes procurement, workshop capacity, build, QA, packing, and courier time.

## Customer delivery modes

Delivery modes are separately costed offers for the same selected build, with Playbook-owned segment policies. Flexible must show a real saving against the contemporaneous Standard quote before it is promoted as the bargain choice. A longer estimate alone is not a saving. Fast Track requires both profitable pricing and evidenced end-to-end feasibility. Component condition, warranty and specification cannot silently change between modes. See [commercial engine requirements](./playbook-commercial-engine.md) for pricing, autonomous maintenance and acceptance criteria.

| Mode | Intended customer target | Sourcing rule |
|---|---|---|
| Ready-to-Ship | Next-working-day dispatch when eligible | Completed stock only |
| Fast Track | About 3 working days for eligible made-to-order builds | Rapid supplier group plus workshop priority |
| Standard | About 5 working days for eligible made-to-order builds | Approved retail suppliers |
| Flexible | No promised delivery date | Broad approved sources, including permitted marketplace/auction sources |

For Fast Track and Standard, display a date/range based on current evidence. Flexible has no promised delivery date. Never silently turn a vendor default into a guaranteed customer delivery date. Changes in evidence update the order estimate and generate a customer-visible explanation.

The storefront must present Fast Track, Standard, and Flexible as meaningful choices for the same eligible Playbook build: pay more for a faster, capacity-prioritised build, or select Flexible with no promised delivery date and any verified saving. Explain the price difference, any applicable target range, and sourcing/priority trade-off together before checkout. Do not imply that paying for Fast Track can bypass unavailable stock, supplier evidence, compatibility, or workshop capacity. Hide or disable a mode when its eligibility cannot be established, and explain why. Ready-to-Ship remains a separate completed-stock offer.

## Playbook commercial ownership and market learning

The Playbook is the commercial source of truth for each customer-type × budget-tier cell. It owns the approved core build, selectable upsells, their prices, and the price/eligibility rules for Fast Track, Standard, and Flexible. The same build may have different delivery-mode prices because supplier selection, procurement risk, workshop priority, and delivery cost differ. A price is publishable only when its current cost evidence covers parts, labour, packaging, payment fees, outbound delivery, insurance where offered, returns allowance, warranty reserve, expected failures, and overhead, and meets the approved margin floor for that segment and mode. Storefronts and checkout consume a versioned Playbook offer; they do not independently invent prices or eligibility.

Promotions are evaluated against the same complete cost and margin model for the affected segment and delivery mode. The system should recommend which cells, modes, or upsells can support a promotion and its maximum safe discount; it must withhold or flag promotions that breach the floor. A recommendation is not a published promotion until it passes the configured commercial rules and the required review gate. Price, promotion, or supplier changes must retain an auditable before/after record and update affected customer-facing offers consistently.

Keep the Playbook current through a scheduled, evidence-backed review loop. Candidate signals include FlipFlop storefront searches and conversion, orders and returns, observed supplier prices/availability and sales rank, Amazon Best Sellers data where collection and use are permitted, and Google search-interest data where an approved source is available. Treat supplier sold listings as a noisy demand proxy, not confirmed market-wide demand. Normalize sources by product identity, geography, time window, freshness, and confidence; do not combine incomparable observations as if they were equivalent. Detect emerging trends as candidates for review, then map them to customer use cases and capability needs rather than adding products solely because a ranking moved.

Automated analysis may propose Playbook content, component substitutions, upsells, segment price changes, delivery-mode price changes, and promotion opportunities. Deterministic checks own compatibility, active supply, full-cost calculation, margin floors, and publication eligibility. Preserve source evidence, confidence, and rationale with each recommendation. Stale or conflicting evidence must lead to a hold or review request, not an invented current price or stock claim. Keep an audit trail of accepted and rejected recommendations so outcomes can improve future ranking; historical outcomes can inform suggestions but cannot waive commercial or customer-safety rules. Changes that alter a live offer, customer promise, or price require the configured approval before publication.

## Recommendation behaviour

For Ready-to-Ship and Curated-for-you, explain the Playbook cell and workload, and where the build budget is concentrated when that evidence exists. Ready-to-Ship listings may state their saved cell assignment, but must not claim a verified performance match unless the reviewed match evidence is available; point customers to the exact specification and measured results. Curated-for-you may explain the authored use case, pre-approved core and explicitly offered customizations. For Made-by-you, continuously review the customer's choices. A dedicated GPU is optional only when the selected Playbook explicitly says it is not required; such GPUs start unselected, can be added deliberately, and remain subject to physical fit and power checks. If an Office customer adds a GPU that does not materially improve their stated use, explain the limited benefit and suggest reallocating money to RAM, CPU, storage, or savings as appropriate without changing the build. Recommendations may appear in the build flow and in Hermes, but messages must be based on persisted Playbook and build evidence.

AI may explain and rank evidence. Deterministic services own compatibility, benchmark comparisons, catalogue eligibility, price arithmetic, stock, delivery eligibility, and order state.

## Product selection and product guides

Curated and custom builds should show a large case chooser with form-factor filters, similar-case browsing, and an auto-advancing gallery that uses an approved 3D model when available and supplier photos otherwise. Case and component names open a product guide modal; the guide presents cached, source-grounded benefits and technical details, with upgrade copy tied to the selected build's actual baseline.

Generate guides for active Curated catalogue products, cases, and approved curated upgrade offers in resumable batches. On-demand generation fills missing or stale guides. Both paths may use configured local models and explicitly free model tiers only; never fall through to a paid provider. Treat scraped vendor text as untrusted source material and omit unsupported claims.

Product guides retain source-backed facts and an explicit baseline-to-target Playbook upgrade relationship. Without recorded evidence of an improvement, copy describes an alternative and makes no performance or compatibility claim. Only public catalogue identities are accepted by the public guide endpoint.

Every two minutes, maintenance creates/refreshes source-fact guides and enriches up to four guides through local/free LLM tiers. Cached hover reads do not wait for enrichment. Failures retain usable source guides, are recorded for retry, and are moved behind unattempted work. Newly encountered baseline comparisons receive an immediate source-based guide and are cached. Copy never grants supplier, compatibility, pricing or publication approval.


### Shared hardware media (21 October 2026)

Only PC cases have individualized approval images and 3D models. Other components use one representative photo/model per established family: AMD Ryzen or Intel CPUs; NVIDIA, AMD Radeon or Intel Arc GPUs; RAM manufacturer (shared across DDR generations); NVMe/SATA storage; motherboard manufacturer; cooler type/radiator size; standard ATX PSU. Family visuals do not claim exact SKU geometry or establish compatibility. Names, specifications, sourcing and fit checks remain product-specific.

The Photos & 3D models grid shows a card for each case and each hardware family, with the number of products sharing it. Approvals propagate across family members; newly ranked members inherit the approved family photo. Generation and uploads use the same family identity, durable job state and model cache. Existing files are retained and eligible published legacy models can be reused as representative family models. Photo approval does not start paid generation or waive finished-model quality/provenance/rights gates.

Profit floor: every commercial mode must target at least 10% contribution margin on net sales after supplier landed costs, operating costs, payment fees and warranty/returns reserves. Existing stricter tier targets (12% Mid-range, 15% High-end) remain. The deterministic engine also enforces this floor for legacy policy objects; policy validation rejects lower margins. Market advice is rechecked at the model-selected price using sale-dependent costs. The matrix displays the margin and separates supplier costs from operating allowances; an estimate cannot assert fully verified actual profitability while actual operating expenditure is unverified.

ASIN-based planning reconciliation (22 October 2026): Curated hardware identities remain eligible for draft selection when their linked variant is hidden or the supplier price is not yet captured. Rejected/deleted products remain excluded. Photo/model readiness no longer removes a product from the matching pool; media remains a separate publication check. OS roles bypass physical-media checks. A fresh exact-product offer is preferred as a complete observation over ranking/search-card estimates, even if their prices differ; known newer unavailability still blocks availability. Unknown costs, stock, delivery, fit or insufficient performance evidence remain explicit blockers and cannot authorize checkout.

The requirement exception pass now preserves GPU memory minima (8GB and 16GB versions do not cover the same requirement) and distinct storage identities for separately procured drives. Socket-labelled product properties and normalized socket spelling are usable for planning, while full engineering verification still gates publication. Scheduled source refresh also performs bounded exact Amazon searches for uncovered authored requirements, retaining actual ASIN/URL provenance as a pinned range exception; it does not invent bestseller rank or supplier evidence. Search attempts back off for six hours. Search matches stay pending and require separate exact-offer cost/stock/postage captures. Sold-market collection retries unavailable direct eBay collection through the existing authenticated-browser adapter; an active listing never counts as a completed sale.

Draft ordering prefers complete exact-offer evidence over token similarity once role requirements have been applied. PSU planning enforces the authored minimum labelled wattage. Source discovery rejects CPU/motherboard bundles, bulk-unit CPUs and generic fit-for motherboard products. A title explicitly stating integrated graphics may retain a draft CPU candidate without declaring its engineering reviewed; publication compatibility checks remain mandatory.

Exact-source engineering validation runs during draft rebuilds even when automatic publication is disabled. This does not enable publication or import commercial prices: those imports retain their existing enabled live-maintenance policy. Unknown or conflicting specifications still require further source evidence.


## Publication compatibility scope - owner instruction, 27 November 2026

The local LLM must check CPU/motherboard socket fit; on AM4, an AM4 CPU and DDR4
memory; motherboard fit in the case; and GPU fit in the case. It should use
captured source facts and leave missing measurements unresolved. A failed or
inconclusive check is recorded in the segment's AUDIT tab. Workshop planning is
not a required Playbook step. The separate Made-by-you/custom deterministic fit
service retains its own product rules.
