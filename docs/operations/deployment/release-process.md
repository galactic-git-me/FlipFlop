# FlipFlop release process

FlipFlop has two runtime environments and one long-lived source branch:

- DEV runs on `prometheus-ts` with hot reload and isolated local data.
- PROD runs on `andromeda-ts` as Docker services.
- Both Gem Radar browser extensions remain on `prometheus-ts` because scanning requires an open browser.
- `main` is the single code branch. DEV and PROD are environments, not branches.

## Workflow

1. Create a short-lived feature or fix branch from the latest `origin/main`
   for one reviewable objective. Open a PR into `main`; required checks must
   pass before merge.
2. The `Deploy main to DEV` workflow runs API checks and the admin build. On
   success for a push to `main`, the repository-scoped Windows runner deploys
   that exact commit to the DEV host using a reusable detached runtime
   worktree; the primary developer checkout is left untouched. It requires a
   clean/current storefront `origin/main` checkout, starts the DEV API/admin/storefront, then
   verifies API/admin source SHA, storefront source SHA, policy content and
   public product/media readiness. Set `FLIPFLOP_DEV_STOREFRONT_REPO` to a
   separate clean storefront checkout when preserving local changes in the
   default sibling checkout. Manual workflow dispatch validates without
   deploying.
   Feature work still requires an isolated preview environment.
3. Only when the user requests a LIVE deployment, start **Create LIVE release
   tag** from current `main` and enter `RELEASE-LIVE`. It requires successful
   `checks` and exact-SHA `DEV deployment` checks, then creates the next
   `vMAJOR.MINOR.PATCH` tag. The tag runs release checks and LIVE deployment.
   Configure required reviewers on the `production` environment for approval.
4. LIVE deployment verifies the tagged source and schema record, reruns release checks, builds
   the admin bundle, deploys to Andromeda and verifies the running API source
   SHA and dependent service health. It labels the merged PR `deployed-live`.

Production is never deployed merely because code was pushed to `main`; a tag
created only after explicit user request and exact-SHA DEV verification is
required. Configure GitHub branch protection on `main` to require PRs and the
`checks` status check, including for administrators.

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

Create `dev` and `production` environments. Require an authorized reviewer on
`production`; the manual release-tag request is a separate user intent check.

The Andromeda checkout must contain `FlipFlop.shop` beside the main checkout
or at `$REPO_DIR/FlipFlop.shop`; the production compose build uses that sibling
repository as the storefront build context. Install the Caddy site blocks from
`deploy/andromeda.Caddyfile.example` before the first full-stack deployment.
