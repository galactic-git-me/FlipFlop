# Deployment branches

`main` is the only long-lived branch. Each task uses its own branch and a pull
request into `main`, where GitHub requires the `checks` status before merging.
Merging to `main` deploys that exact commit to DEV. It never deploys to LIVE.

`dev` no longer deploys anywhere. It is kept only so that the previous
production deployment script, which fetches `origin/dev`, can complete the
first release after this change. It can be deleted after that release.

Local DEV deployment runs from the reusable detached `FlipFlop-dev-runtime`
worktree beside the primary checkout. Automated DEV deployment keeps its
source-validation gates and only advances that runtime worktree to the exact
validated `origin/main` commit. The manual `scripts/start-all-servers.ps1`
launcher can also be run from a feature branch or dirty primary checkout; it
reports the current source branch, commit, and dirty state in the running app.
The primary developer checkout is not advanced or required to be clean by
automated DEV deployment. Manual startup also uses the currently checked out
storefront source without requiring a particular branch. The API
`/health` response and admin `/build-info` route refresh source details from
Git during local DEV hot reloads. The admin header compares both services and
flags a mismatch.

The post-merge `Validate development` workflow runs API checks and the admin
build on GitHub-hosted CI. After a successful push to `main`, it uses the
repository-scoped Windows runner labelled `flipflop-coding-cleanup` to run
`scripts/deploy-development.ps1`. The script preserves the primary checkout,
updates only its fixed detached runtime worktree to the exact validated
`origin/main` commit, and requires the selected storefront checkout to be clean
and current. Set the repository Actions variable
`FLIPFLOP_DEV_STOREFRONT_REPO` to a separate clean `FlipFlop.shop` checkout when
the sibling checkout contains local work that must be preserved; when unset,
the sibling checkout remains the default. Deployment validation and the DEV
launcher use the same selected path. The workflow starts DEV through the
user-scoped `FlipFlop Development Servers` Task Scheduler task so services
survive GitHub Actions runner process cleanup, then verifies the API/admin
source SHA and storefront health in the next workflow step. Manual workflow
dispatch validates only and does not deploy. A missing/offline runner, runtime
edits, or source mismatch leaves deployment pending or failed; it never
overwrites local changes.

To release to LIVE, run **Actions > Release to LIVE** from `main` and type
`RELEASE-LIVE`. It refuses unless the latest `DEV deployment` check on that
exact commit succeeded. It then creates the next `vMAJOR.MINOR.PATCH` tag and
starts the release checks and the LIVE deployment, which both repeat the DEV
check. A `v*.*.*` tag pushed by hand also starts a LIVE deployment, through the
same checks. The production GitHub environment remains the place to add
required reviewers.

Production deployment stamps the tagged commit into the API and admin builds.
Deployment succeeds only when the production API health response reports that
exact commit; a mismatch triggers the existing rollback path.

The remote startup and deployment scripts verify that the production checkout
is on `main` and deploy only `origin/main`. If a production checkout is still
on `master`, startup stops with an actionable error instead of deploying the
wrong branch. Development startup uses the hot-reloading Next.js dev server;
production build output is generated during deployment and is not a source of
DEV code.
