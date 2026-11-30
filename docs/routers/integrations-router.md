# Integrations router

- `flipflop-api/app/services/` and `flipflop-api/app/routes/` — external-service adapters and API entry points.
- `../integrations/ebay_listing_improvements.md`, `../integrations/oauth_setup.md`, and `../integrations/cross_listing_implementation_prompt.md` — marketplace and listing workflows.
- `../integrations/apify_temu_setup.md` and `../guides/cases_3d_sourcing_guide.md` — sourcing and scraper integrations.
- `../integrations/reselling_center_workflow.md` and `../integrations/listing_template_guide.md` — selling and listing operations.
- `deploy/` and `docker-compose*.yml` — integration-specific runtime wiring and environment boundaries.

## Google Merchant Center / Shopping

Google Shopping auto-submits purchasable Ready-to-Ship products and made-to-order
curated Playbook cells without a per-item Cross-listing approval. Ready-to-Ship
products use the stable `FF-BUILD-{build_id}` offer ID, canonical
`/ready-to-ship/{product_id}` page, and current storefront price, title,
description, and public HTTPS photos. Curated cells are sourced from the public
curated-build projection (the same publication and price gate used by the
storefront), use `FF-CURATED-{cell_id}`, and link to `/curated/{cell_id}`. A live
cell is a saleable made-to-order offer even before a physical ManualBuild exists;
the purchase triggers fulfillment. Unpublished, unavailable, invalidly priced,
or otherwise non-orderable offers are excluded and previously submitted inputs
are withdrawn. The worker reconciles automatically every two minutes. Google
eligibility review remains asynchronous, so an API-accepted item is not
necessarily approved or visible yet.

Before enabling writes, verify the shop domain and account policies, enable
Merchant API in the dedicated Google Cloud project, create a service account,
and add that identity to the Merchant Center account. The one-time
`POST /cross-listing/google/register-project` operator endpoint links the
authenticating GCP project to the production Merchant Center account; Google
requires the service account to have Merchant Center Admin access for this
call. Then assign that service account the API Developer access right and
reduce its account access type to Standard if available. The endpoint does not
accept a developer email, avoiding an implicit contact change. Store the
account ID, data source ID, and service-account key in
the API runtime secret environment (`GOOGLE_MERCHANT_ACCOUNT_ID`,
`GOOGLE_MERCHANT_DATA_SOURCE_ID`, and either
`GOOGLE_MERCHANT_SERVICE_ACCOUNT_JSON` or
`GOOGLE_MERCHANT_SERVICE_ACCOUNT_FILE`). Then set
`GOOGLE_MERCHANT_WRITES_ENABLED=true` only in the live API environment. Do not
commit service-account keys. The first API primary product data source can be
created with the operator-only `/cross-listing/google/data-source` endpoint;
save its returned ID in the live API environment before enabling product
writes. `GOOGLE_MERCHANT_FEED_LABEL=GB` and
`GOOGLE_MERCHANT_CONTENT_LANGUAGE=en` match the UK product inputs.

Andromeda production supplies account `5845592785`, data source `10788861723`.
Live product writes must be enabled in the guarded production release. The
production GitHub environment must contain
`GOOGLE_MERCHANT_SERVICE_ACCOUNT_JSON`; deployment copies it to
`/home/mac/.secrets/flipflop/google-merchant-service-account.json` with
owner-only access and mounts it read-only into the API container. Deployment
also verifies the Merchant API connection and write gate. It does not require an
operator to individually select products; the two-minute reconciler discovers
eligible prebuilt and curated offers automatically.

