# Full-PC market research

The operator route `/playbooks/commercial/market-research` is separate from
component and Playbook pricing. It records a normalized full-build
specification and SHA-256 identity in the existing `PriceQuoteSnapshot` store
with `research_only` status. It does not change a Playbook price, publish an
offer, initiate a purchase, or enable automatic repricing.

The operator opens the generated searches and records evidence manually. The
workflow keeps eBay confirmed sold transactions, active asking prices, complete
retailer builds, individual components, PC Atlas estimates, and builder
estimates in separate evidence groups. It records source URLs, outcome reason,
condition, availability, match assessment, GBP item price, postage, capture
time, and price basis. Sources not visited remain explicitly pending; blocked,
consent, sign-in, empty, and unsupported states can be recorded without
pretending that collection succeeded.

Only three distinct exact-match eBay sold listings with a visible sold marker,
known postage, no accepted-offer ambiguity, and a consistent condition can
produce a suggested price estimate. This remains an estimate from operator
assessments, not a prediction or confirmed future sale. Other evidence is
displayed as context and does not contribute to that estimate.

PC Atlas is an external third-party estimate. The operator must enter the same
build in the permitted PC Atlas browser form and record its returned estimate
and source page. No sign-in, consent or access challenge is automated or
bypassed. Browser-collection blockers are recorded per source. Camoufox was not
integrated: its installed global wrapper cannot import because `rich` is
missing, the API virtual environment has no Camoufox or Playwright package, and
the standalone binary probe did not launch a headless page. The existing Chrome
extension remains the collection path for its supported marketplace searches.
