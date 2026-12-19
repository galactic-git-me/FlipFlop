# Environments and deployment approach

Written for: engineers deploying or changing FlipFlop, who need to know where each piece runs and how it is configured.

This is the source of truth for ports, hosts, databases, and env files. If another doc disagrees, this one wins and the other should be corrected.

## 1. Environments

| Component | Dev (this PC, `localhost`) | Production (`andromeda`) |
|---|---|---|
| Main API | 4311 (`scripts/start-all-servers.ps1`) | 4311, loopback only, Docker container `flipflop-production-api` |
| Admin | 4312 (`FLIPFLOP_DEV_ADMIN_PORT`) | 3021, loopback, Docker container, fronted by Caddy at `admin.theflipflop.shop` |
| Storefront | 4313 (`FLIPFLOP_DEV_STOREFRONT_PORT`) | Next.js on `localhost:3020` from `/home/mac/CODING/flipflop-shop`, fronted by Caddy at `theflipflop.shop` |
| GemRadar API | 18000 | Worker container `flipflop-production-gemradar-worker` (no public port) |
| Database | Local Postgres (Docker, dev compose) | `pcflipper` in container `flipflop-production-postgres` |
| Browser extension | Sibling repo `CODING\FlipFlopXtension`, dev build | Live build of the same repo, see section 3 |

Ports in use on this PC that are **not** part of the table and must stay stopped: `4315` (the `FlipFlopDevAdmin` service) and `4316` (an admin the scheduled task starts). Production's `flipflop-shop` on `3020` is separate from the production compose stack and is not managed by `deploy-andromeda.sh`.

## 2. Hosts and access

- Production host SSH alias: `andromeda`. It logs in as `mac` with key auth and no password.
- `andromeda-ts` is **not** a working alias. Do not use it.
- Caddy config: `/etc/caddy/Caddyfile` on andromeda.

## 3. Browser extension (`FlipFlopXtension`)

The build produces two extensions that Chrome loads side by side:

- `dist/` is the **live** build, loaded as one unpacked extension.
- `dist/dev/` is the **dev** build, loaded as a second unpacked extension.

The live build reads live eBay listings for the scraping feature, so it uses **production** eBay keys. Keep those keys only in the extension's local env file. The dev API uses sandbox keys.

**Secrets must never be shipped in a build.** Vite inlines `VITE_*` variables into the bundle. The eBay client secret was removed from the build in PR #29. Enter it in Settings if a feature needs it. Do not add new `VITE_*` secrets.

## 4. Env files

Variable names only. Values are never written in docs or committed.

- **Dev API:** `flipflop-api/.env.local` (local, gitignored). Holds sandbox eBay credentials, Amazon SP-API, IMAP, OpenRouter, Serper, and local Postgres admin settings.
- **Production API:** `.env.local` at the root of the production checkout on andromeda, not in git. It holds `DATABASE_URL`, `SYNC_DATABASE_URL`, JWT and secret keys, SMTP, OAuth, Google Merchant, and LLM provider settings.
- **Extension:** `CODING\FlipFlopXtension\.env.local` (gitignored). Holds `VITE_API_URL` and `VITE_EBAY_APP_ID`, plus the production eBay credentials needed for the live feed.

Only 30 variable names are shared between the dev and production API files. The rule: a value for one environment is never copied to the other.

## 5. Deploy paths

- **Dev:** GitHub Actions job `deploy-dev` on this PC. It starts the services through `start-all-servers.ps1` and verifies:
  - `http://127.0.0.1:4311/health`
  - `http://127.0.0.1:4312/build-info`
  - `http://127.0.0.1:4313/build-info`
- **Production:** GitHub Actions job `Deploy production to Andromeda`, which runs `deploy/deploy-andromeda.sh` on andromeda and then Docker Compose. It needs manual approval.

Both paths must verify the commit they are serving. A deploy is not complete until the verification passes.

## 6. Guardrails to add

- Dev refuses to start if its database URL is not on `localhost`.
- Production refuses to start if its database URL is not on its own host.
- The DEV deploy verifies the ports in the table above, not whatever the scheduled task was registered with.
- No env file is copied between environments.

## 7. Known issues

- The scheduled task `FlipFlop Development Servers` was registered with `-AdminPort 4316 -StorefrontPort 4315`, which does not match this document. Re-register it, or remove it, so the dev deploy matches section 1.
- `install-prod-admin-service.ps1` is installed on this PC and crash-loops (`'next' is not recognized`, no dependencies). Production admin runs on andromeda, so this service should be removed from the dev machine.
- `install-dev-admin-service.ps1` runs the dev admin on 4315, which conflicts with section 1. Move it to 4312 once the production admin is removed from this PC.
- The `main` validation for `v1.0.42` failed at the DEV storefront readiness check (timeout). The storefront on 4313 was not running.
- `/etc/caddy/Caddyfile` on andromeda contains plain-text basic-auth credentials for the Fleet proxy. Move them to an environment file or a secret store.
- The eBay client secret that was previously embedded in extension builds should be rotated, because it was readable from every built copy.
