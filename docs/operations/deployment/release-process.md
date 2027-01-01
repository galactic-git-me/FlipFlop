# FlipFlop release process

FlipFlop has two runtime environments, not three:

- DEV runs on `prometheus-ts` with hot reload and isolated local data.
- PROD runs on `andromeda-ts` as Docker services.
- Both Gem Radar browser extensions remain on `prometheus-ts` because scanning requires an open browser.

## Workflow

1. Create a task branch from the latest `origin/main` and open a pull request
   into `main`. Wait for the required `checks` status, then merge.
2. The merge starts `Validate development`. It runs API checks and the admin
   build, then the repository-scoped Windows runner deploys that exact commit
   to the DEV host using a reusable detached runtime worktree; the primary
   developer checkout is left untouched. It requires a clean/current storefront
   `origin/dev` checkout (the separate `FlipFlop.shop` repository), starts the
   DEV API/admin/storefront, then verifies API/admin source SHA, storefront
   source SHA, policy content and public product/media readiness. Set
   `FLIPFLOP_DEV_STOREFRONT_REPO` to a separate clean storefront checkout when
   preserving local changes in the default sibling checkout. Manual workflow
   dispatch validates without deploying.
3. To release, run **Actions > Release to LIVE** from `main` and type
   `RELEASE-LIVE`. It requires a successful `DEV deployment` check on that exact
   commit, creates the next `vMAJOR.MINOR.PATCH` tag, and starts release checks
   and the LIVE deployment.
4. LIVE deployment verifies that the tag is on `main`, was deployed to DEV and
   came from a merged pull request with passing checks. It builds the admin
   bundle, deploys to Andromeda, verifies the running API source SHA and
   dependent service health, and labels the merged PR `deployed-live`.
   Manual **Actions > Deploy production** remains available for recovery of an
   existing tag and still requires typing `DEPLOY-PRODUCTION`.

Merging to `main` never creates a LIVE release tag. The DEV runtime check
happens before a release; CI build success alone is not evidence that the live
DEV journey was exercised.

## Secrets

GitHub Secrets contain deployment-only values such as the restricted Andromeda
SSH key. Application runtime secrets remain in environment-specific secret
files on the target machines and are never committed. Local `.env` files are
ignored; `.env.example` files document names without values.

Scanning uses production eBay API credentials in both environments. Listing
credentials remain sandbox-only in DEV and production-only in PROD. Stripe
test and live credentials are separate modes. Delivery-insurance and Post2Go
credentials remain marked as DEV credentials until production credentials are
created.

## Required GitHub configuration

The repository administrator must configure these Actions secrets:

- `ANDROMEDA_HOST`
- `ANDROMEDA_USER`
- `ANDROMEDA_PORT` (optional; defaults to `22`)
- `ANDROMEDA_SSH_KEY`
- `ANDROMEDA_HOST_KEY`
- `FLIPFLOP_EXTENSION_DISPATCH_TOKEN`

The `production` environment should be enabled even on plans where required
reviewers are unavailable. The explicit workflow confirmation remains the
final deployment gate.

The Andromeda checkout must contain `FlipFlop.shop` beside the main checkout
or at `$REPO_DIR/FlipFlop.shop`; the production compose build uses that sibling
repository as the storefront build context. Install the Caddy site blocks from
`deploy/andromeda.Caddyfile.example` before the first full-stack deployment.
