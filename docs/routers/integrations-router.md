# Integrations router

- `flipflop-api/app/services/` and `flipflop-api/app/routes/` — external-service adapters and API entry points.
- `../integrations/ebay_listing_improvements.md`, `../integrations/oauth_setup.md`, and `../integrations/cross_listing_implementation_prompt.md` — marketplace and listing workflows.
- `../integrations/apify_temu_setup.md` and `../guides/cases_3d_sourcing_guide.md` — sourcing and scraper integrations.
- `../integrations/full-pc-market-research.md` — operator full-build valuation evidence, source limits, and isolation from Playbook pricing.
- `../integrations/reselling_center_workflow.md` and `../integrations/listing_template_guide.md` — selling and listing operations.
- `deploy/` and `docker-compose*.yml` — integration-specific runtime wiring and environment boundaries.

## Google Merchant Center / Shopping

The Cross-listing page submits only a live FlipFlop.shop build with its saved
asking price, listing text, and public HTTPS photos. Product inputs use the
stable `FF-BUILD-{build_id}` offer ID; repeated submissions replace the same
input. Google review is asynchronous, so an API-accepted item is not necessarily
approved or visible yet. The API worker reconciles price, content, images, and
reservation stock every two minutes, and deletes the input after a confirmed
sale or withdrawal. Failed withdrawals remain queued for retry.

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

Andromeda production supplies account `5845592785`, data source `10788861723`,
and enables live product writes. The production GitHub environment must contain
`GOOGLE_MERCHANT_SERVICE_ACCOUNT_JSON`; deployment copies it to
`/home/mac/.secrets/flipflop/google-merchant-service-account.json` with
owner-only access and mounts it read-only into the API container. Deployment
also verifies the Merchant API connection and write gate. It does not
bulk-publish products: an operator selects builds on Cross-listing, and the
two-minute reconciler then keeps each submitted product aligned with inventory.
