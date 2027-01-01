# Merchant readiness and DEV/LIVE parity

## Findings

The storefront was running `4e786e0` in both the local checkout and the live
systemd service; its `dev` branch had the same application tree. The API was
different: DEV reported `44b9704`, while the production container was stamped
`b203301`. DEV validation run `46126794648` failed; PR #198 remained open.
The release had therefore not completed the requested cross-repository flow.

The shared DEV launcher incorrectly required the storefront's default branch
(`master`). It now requires `dev`. The admin `/build-info` probe was redirected
to sign-in without a session; its metadata-only GET is now public. The admin
DEV invocation uses Webpack, which supports the shared dependency junction.
Storefront source JSON and product/policy/media probes replace homepage-only
readiness. Source parity does not imply database or asset-record parity.

LIVE's stopped API container records an OOM kill, exit 137, a finish time of
29 November 06:44 UTC, and no-space errors. The production root volume reported
697 GiB used, zero available. Public API routes returned 502. The PostgreSQL
container was also unavailable on the attempted read. No container was started,
no production data was changed, and no storage was deleted in this task.

Production `builds/002/3D Build/` contains both the 7.9 MB model and the 13.7 MB
complete-build model. DEV serves product 1 / manual build 2, whereas the Google
offer is FF-BUILD-5 and the live page previously showed a draft-copy name.
That is a record identity difference, not evidence that assets should be copied
or that a sold original should be relisted. Confirm the live record-to-asset
mapping after service recovery. Product discovery and static serving now share
the same `BUILD_ASSETS_DIR` resolver. Public product GETs no longer generate
specification files, so a read cannot fail while trying to write a full disk.

## Changes

- Merchant input uses `/ready-to-ship/{product_id}`, GBP, FlipFlop brand,
  Desktop Computers, and paid destinations excluded. NEW_OTHER/open-box maps
  to USED; only exact NEW maps to NEW. Unknown values block submission.
- Decorative emoji are removed and descriptions fit Google's UTF-16 limit.
- Public media crawler exceptions retain the generic private API restriction.
- Product page/schema/cart use consistent exact prices, saved return periods,
  same-origin media, canonical URLs and public specification fields.
- Shared return copy is used in product details, manual-build FAQ previews,
  generated listing policy blocks and owner portals. Longer saved commitments
  remain intact; the statutory baseline is not removed by a zero-day setting.
- Partial policy saves cannot erase other sections. Policy pages are server
  rendered, and published legal-policy links remain available on API failure.
- Business identity is stored in DEV's existing shared settings, not hardcoded
  into source or copied to production. The supplied name/address/phone were
  verified in the DEV preview. One saved DEV 28-day banner claim was corrected.

## Validation and release boundaries

Feature work uses isolated ports 4321 (read-only public API preview, no workers)
and 4323 (storefront), preserving shared DEV and unrelated dirty work.
The API preview uses the actual changed public routers with the local DEV
database and existing media. It is not a full scheduler/admin/checkout test.

Ten offline API checks and all 96 storefront tests passed. Storefront TypeScript passed;
admin TypeScript passed. Browser inspection confirmed the 3D model, loaded
product photos, exact price, saved return period, legal identity, policy content
and links. The readiness probe checked one listed product including its GLB.
The Webpack production build passed with existing face-api.js `fs` warnings and
standalone tracing warnings caused by junctioned dependencies. The default
Turbopack build could not resolve Next through that junction; it was not claimed
to pass. A normal clean CI dependency install remains required.

Storefront `deploy/validated-api-source.json` pins the API commit selected for
the paired release. Before production promotion, replace it with the exact
merged-and-DEV-verified API SHA and rerun both-source readiness. Do not substitute
an arbitrary running production SHA. The production storefront script refuses
an unhealthy/mismatched API or less than 2 GiB of free space, and checks models,
images and policy content before reporting deployment success.

The API and storefront PRs must be coordinated. Merge the storefront readiness
support into storefront `dev` and prepare its shared DEV checkout on that branch
before the API launcher change is activated. DEV runtime verification must pass
before updating the release pairing and requesting production approval. These
changes do not fix the full production disk or grant production deployment.

The benchmark report inspected in DEV names a Crucial SSD, Windows Home and
substantial SSD usage, while listing text/specification includes other SSD/OS
claims. Reconcile physical-unit evidence and report provenance before treating
the live draft copy as approved merchant content. No evidence was rewritten.

Automatic DEV-to-LIVE promotion is now opt-in through the repository variable
`FLIPFLOP_AUTO_PROMOTE_LIVE=true`. It is absent at audit time. DEV-only merges
must not implicitly grant production approval. The narrow unchanged-blob
runtime cache exception from PR #198 is retained; other dirty files still block.
