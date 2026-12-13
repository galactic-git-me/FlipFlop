# Branch and release workflow

FlipFlop uses one long-lived source branch: `main`. DEV and LIVE are deployment
environments that run identified commits from that branch.

## Day-to-day development

1. Create a short-lived `feat/...`, `fix/...`, or `docs/...` branch from the
   latest `main` for one reviewable objective. Continue that branch while its
   commits serve the same acceptance criteria. Start another when it is merged
   or closed, or the work has an independent purpose, review, release decision,
   or rollback path.
2. Make small recovery-point commits and push deliberately when a remote backup
   or PR is useful. Do not run automatic workspace-wide commit or push jobs.
3. Open a PR into `main`. Required CI checks must pass before merge.
4. A merge to `main` deploys that exact commit to DEV. The deployment records
   and verifies the API, admin, and storefront source SHAs.

## LIVE release

1. Request the **Create LIVE release tag** workflow from the current `main`
   commit and enter `RELEASE-LIVE` to confirm the release request.
2. The workflow requires successful `checks` and `DEV deployment` runs for the
   exact `main` SHA, then creates the next immutable `vMAJOR.MINOR.PATCH` tag.
3. The tag runs release checks and the production deployment workflow. The
   `production` GitHub Environment is the approval gate; configure required
   reviewers in repository settings.
4. LIVE deploys the tagged SHA. The remote deploy script verifies the tag,
   commit, main ancestry, schema validation record, and runtime health. The
   admin build information shows the release tag and short source SHA.

## Environment and repository settings

- Configure GitHub Actions environments named `dev` and `production`; store
  credentials in their respective environments or repository secrets as
  appropriate. Require an authorized reviewer for `production`.
- Protect `main` with PR-only merges, required `checks`, current branches, and
  disabled force-push and deletion. Configure these in GitHub rulesets; workflow
  files cannot enforce repository-level settings by themselves.
- Keep DEV and LIVE URLs, hosts, credentials, and data stores separate. DEV
  must not write to production data or payment systems. Production deployment
  never copies a DEV database.
- The development runner is configured through
  `FLIPFLOP_DEV_STOREFRONT_REPO` and must point at a clean FlipFlop.shop checkout
  on `main`. Existing dirty or broken checkouts must be preserved until a clean
  runtime checkout is configured.

## Migration safety

Before changing a project's default branch, inspect remotes, PRs, tags, dirty
files, worktrees, active deployments, and environment configuration. Preserve
unique work and history. Keep former branch refs until the new `main` default,
protection rules, DEV deployment, and LIVE release path have all been verified.
