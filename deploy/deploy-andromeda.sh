#!/usr/bin/env bash
set -Eeuo pipefail

REPO_DIR="${FLIPFLOP_REPO_DIR:-/home/mac/CODING/FlipFlop-production}"
COMPOSE_FILE="$REPO_DIR/deploy/andromeda-api.compose.yml"
ADMIN_AUTH_ENV="$REPO_DIR/runtime/admin-auth.env"
# Production is deliberately pinned to the promotion branch. A deployment
# may never follow the development branch implicitly.
BRANCH="${FLIPFLOP_DEPLOY_BRANCH:-main}"
TARGET_SHA="${1:-}"
LOCK_FILE="${FLIPFLOP_DEPLOY_LOCK:-/tmp/flipflop-production-deploy.lock}"

timestamp_output() {
  while IFS= read -r line || [[ -n "$line" ]]; do
    printf '[%s] %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$line"
  done
}
exec > >(timestamp_output) 2>&1

log() {
  printf '[flipflop-deploy] %s\n' "$*"
}

exec 9>"$LOCK_FILE"
flock -n 9 || { log "Another production deployment is running."; exit 1; }

cd "$REPO_DIR"

if [[ ! -s "$ADMIN_AUTH_ENV" ]] || ! grep -Eq '^ADMIN_JWT_SECRET=.{32,}$' "$ADMIN_AUTH_ENV"; then
  log "Missing runtime/admin-auth.env with a stable ADMIN_JWT_SECRET of at least 32 characters."
  exit 1
fi

log "Fetching origin/$BRANCH"
# A previous interrupted fetch can leave the remote-tracking ref undeletable.
# Remove only this branch's local tracking ref, then recreate it from origin.
git update-ref -d "refs/remotes/origin/$BRANCH" 2>/dev/null || true
git fetch --prune origin "$BRANCH:refs/remotes/origin/$BRANCH"
# The preceding fetch prunes refs outside its explicit main-branch refspec,
# including origin/dev. Refresh the attestation ref without pruning it away.
git fetch origin dev:refs/remotes/origin/dev

if [[ -z "$TARGET_SHA" ]]; then
  TARGET_SHA="$(git rev-parse "origin/$BRANCH")"
fi

git cat-file -e "$TARGET_SHA^{commit}"
if ! git merge-base --is-ancestor "$TARGET_SHA" "origin/$BRANCH"; then
  log "Refusing SHA $TARGET_SHA because it is not on origin/$BRANCH."
  exit 1
fi
export FLIPFLOP_SOURCE_COMMIT="$(git rev-parse "$TARGET_SHA^{commit}")"
export FLIPFLOP_SOURCE_BRANCH="$BRANCH"
export FLIPFLOP_SOURCE_DIRTY=false
log "LIVE deployment received main source commit $FLIPFLOP_SOURCE_COMMIT; starting guarded release deployment."

CURRENT_SHA="$(git rev-parse HEAD)"
MERGE_BASE="$(git merge-base "$CURRENT_SHA" "$TARGET_SHA" || true)"
if [[ -z "$MERGE_BASE" ]]; then
  log "Refusing release $TARGET_SHA because it has no history in common with production HEAD $CURRENT_SHA."
  exit 1
fi

# A bootstrap deployment may already have installed these reviewed release
# scripts directly. Accept only bytes that exactly match the tagged commit.
for deploy_path in deploy/github-deploy-command.sh deploy/deploy-andromeda.sh; do
  target_blob="$(git rev-parse "$TARGET_SHA:$deploy_path")"
  worktree_blob="$(git hash-object "$deploy_path")"
  index_blob="$(git rev-parse ":$deploy_path")"
  head_blob="$(git rev-parse "HEAD:$deploy_path")"
  git update-index --no-skip-worktree -- "$deploy_path" 2>/dev/null || true
  if [[ "$worktree_blob" != "$index_blob" || "$index_blob" != "$head_blob" ]]; then
    if [[ "$worktree_blob" != "$target_blob" ]]; then
      log "Refusing an uncommitted deployment script that differs from release $TARGET_SHA ($deploy_path)."
      exit 1
    fi
    # Bootstrap copies are safe only when their bytes match the exact release.
    git add -- "$deploy_path"
  fi
done

# Git merge refuses to overwrite staged bootstrap copies even when their
# content is identical to the incoming commit. Record only those exact tagged
# scripts as a local preparation commit, then merge the tagged release.
if ! git diff --cached --quiet -- deploy/github-deploy-command.sh deploy/deploy-andromeda.sh; then
  git -c core.hooksPath=/dev/null \
      -c user.name="FlipFlop Production Deploy" \
      -c user.email="deploy@theflipflop.shop" \
      commit -m "chore: prepare verified deployment scripts ${TARGET_SHA:0:12}"
fi

CURRENT_SHA="$(git rev-parse HEAD)"
MERGE_BASE="$(git merge-base "$CURRENT_SHA" "$TARGET_SHA" || true)"
if [[ -z "$MERGE_BASE" ]]; then
  log "Refusing release $TARGET_SHA because it has no history in common with production HEAD $CURRENT_SHA."
  exit 1
fi

if ! git merge-base --is-ancestor "$CURRENT_SHA" "$TARGET_SHA"; then
  local_history_changes="$(git diff --name-only "$MERGE_BASE" "$CURRENT_SHA" | awk '
    $0 !~ /^runtime\// && $0 != "deploy/deploy-andromeda.sh" && $0 != "deploy/github-deploy-command.sh" { print }
  ')"
  if [[ -n "$local_history_changes" ]]; then
    log "Refusing divergent production history that includes changes outside runtime data and deployment scripts."
    exit 1
  fi
fi

# Runtime files that the release stops tracking (v1.0.41 moved them out of git).
# With skip-worktree set, git refuses to merge over them even though the release
# deletes them. Preserve a verified copy of each one, drop it from the index, and
# move it out of the checkout so the merge can delete it. It is restored from the
# backup right after the merge, before any container is restarted.
RUNTIME_BACKUP_DIR="${RUNTIME_BACKUP_ROOT:-$HOME/runtime-release-backups}/$(date -u +%Y%m%dT%H%M%SZ)-${TARGET_SHA:0:12}"
removed_runtime=()
while IFS= read -r -d '' removed_path; do
  removed_runtime+=("$removed_path")
done < <(git diff --name-only -z --diff-filter=D "$CURRENT_SHA" "$TARGET_SHA" -- runtime)
if (( ${#removed_runtime[@]} > 0 )); then
  log "Release $TARGET_SHA stops tracking ${#removed_runtime[@]} runtime file(s); preserving them in $RUNTIME_BACKUP_DIR"
  for removed_path in "${removed_runtime[@]}"; do
    backup_path="$RUNTIME_BACKUP_DIR/$removed_path"
    mkdir -p "$(dirname "$backup_path")"
    cp -a -- "$removed_path" "$backup_path"
    if ! cmp -s -- "$removed_path" "$backup_path"; then
      log "Backup of $removed_path did not verify; aborting before any change."
      exit 1
    fi
    git update-index --no-skip-worktree -- "$removed_path"
    git rm --cached -q -- "$removed_path"
    rm -f -- "$removed_path"
  done
fi

# Production writes mutable data under runtime/ while source updates arrive on
# the promotion branch. Keep every tracked runtime file in the worktree across
# release merges, including seller-pack media and stable authentication data.
while IFS= read -r -d '' runtime_path; do
  git update-index --skip-worktree -- "$runtime_path"
done < <(git ls-files -z -- runtime)

unexpected_changes=""
while IFS= read -r -d '' status_entry; do
  status_code="${status_entry:0:2}"
  status_path="${status_entry:3}"
  if [[ "$status_path" != runtime/* ]]; then
    unexpected_changes+="${status_path}"$'\n'
  fi
  # Porcelain -z emits a second NUL-delimited path for renames/copies.
  if [[ "$status_code" == *R* || "$status_code" == *C* ]]; then
    IFS= read -r -d '' status_original || true
    if [[ -n "$status_original" && "$status_original" != runtime/* ]]; then
      unexpected_changes+="${status_original}"$'\n'
    fi
  fi
done < <(git status --porcelain=v1 -z --untracked-files=all)
if [[ -n "$unexpected_changes" ]]; then
  log "Refusing to deploy over uncommitted changes outside production runtime state in $REPO_DIR."
  exit 1
fi

if git merge-base --is-ancestor "$TARGET_SHA" "$CURRENT_SHA"; then
  log "Release $TARGET_SHA is already merged; continuing with deployment"
elif git merge-base --is-ancestor "$CURRENT_SHA" "$TARGET_SHA"; then
  log "Fast-forwarding to $TARGET_SHA"
  git merge --ff-only "$TARGET_SHA"
else
  log "Merging release $TARGET_SHA while preserving production runtime history"
  git merge --no-ff --no-commit -X ours "$TARGET_SHA"
  git checkout "$TARGET_SHA" -- deploy/github-deploy-command.sh deploy/deploy-andromeda.sh
  git add -- deploy/github-deploy-command.sh deploy/deploy-andromeda.sh
  git -c core.hooksPath=/dev/null \
      -c user.name="FlipFlop Production Deploy" \
      -c user.email="deploy@theflipflop.shop" \
      commit -m "chore: merge tagged production release ${TARGET_SHA:0:12}"
fi

git update-index --no-skip-worktree -- deploy/github-deploy-command.sh deploy/deploy-andromeda.sh

# Put back every preserved runtime file from its verified backup. These files are
# no longer tracked, so the restored copy stays on disk as untracked runtime data.
for removed_path in "${removed_runtime[@]+"${removed_runtime[@]}"}"; do
  if [[ ! -e "$removed_path" ]]; then
    mkdir -p "$(dirname "$removed_path")"
    cp -a -- "$RUNTIME_BACKUP_DIR/$removed_path" "$removed_path"
    log "Restored $removed_path from $RUNTIME_BACKUP_DIR"
  fi
done

log "Verifying the production schema has a successful local DEV validation record"
python3 scripts/verify-dev-schema-attestation.py \
  --release-ref "$TARGET_SHA" \
  --dev-ref origin/dev \
  --require-dev-ancestor

OLD_IMAGE="$(docker inspect flipflop-production-api --format '{{.Image}}' 2>/dev/null || true)"
if [[ -n "$OLD_IMAGE" ]]; then
  docker image tag "$OLD_IMAGE" flipflop-api:rollback
fi

log "Building production API, Gem Radar, and admin"
# The customer site is deployed from its own repository by flipflop-shop.service.
# Starting the legacy compose storefront would contend for its live port 3020.
docker compose -f "$COMPOSE_FILE" build api gemradar-worker admin

STACK_QUIESCED=0
restore_quiesced_services() {
  local deploy_status=$?
  trap - EXIT
  if [[ "$STACK_QUIESCED" == "1" ]]; then
    log "Deployment exited before replacing the production stack; restarting the existing API and Gem Radar worker containers."
    if ! docker compose -f "$COMPOSE_FILE" start api gemradar-worker; then
      log "Could not restart the existing API and Gem Radar worker containers."
      [[ "$deploy_status" -ne 0 ]] || deploy_status=1
    fi
  fi
  exit "$deploy_status"
}
trap restore_quiesced_services EXIT

log "Stopping production database clients so in-flight jobs release transactions before migration"
STACK_QUIESCED=1
docker compose -f "$COMPOSE_FILE" stop api gemradar-worker

open_transactions="$(docker compose -f "$COMPOSE_FILE" exec -T postgres psql -U flipper -d pcflipper -At -c \
  'SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() AND xact_start IS NOT NULL;')"
if [[ ! "$open_transactions" =~ ^0$ ]]; then
  log "Refusing migration because $open_transactions production database transaction(s) remain open after stopping the application clients."
  exit 1
fi

log "Applying database migrations"
docker compose -f "$COMPOSE_FILE" run --rm api alembic -x reconcile_existing=true upgrade head

log "Starting production stack"
docker compose -f "$COMPOSE_FILE" up -d api gemradar-worker admin
STACK_QUIESCED=0

healthy=0
running_sha=""
for _ in $(seq 1 30); do
  health_payload="$(curl --fail --silent --show-error http://127.0.0.1:4311/health || true)"
  running_sha="$(python3 -c 'import json,sys; print(json.loads(sys.stdin.read()).get("source_commit", ""))' <<<"$health_payload" 2>/dev/null || true)"
  if [[ "$running_sha" == "$FLIPFLOP_SOURCE_COMMIT" ]] \
    && curl --fail --silent --show-error http://127.0.0.1:3020/ >/dev/null \
    && curl --fail --silent --show-error http://127.0.0.1:3021/health >/dev/null; then
    healthy=1
    break
  fi
  sleep 2
done

if [[ "$healthy" -ne 1 ]]; then
  log "Health or release-SHA check failed (API reports ${running_sha:-unknown}, expected $FLIPFLOP_SOURCE_COMMIT). Restoring the previous API image."
  if docker image inspect flipflop-api:rollback >/dev/null 2>&1; then
    docker image tag flipflop-api:rollback deploy-api:latest
    docker compose -f "$COMPOSE_FILE" up -d --no-deps --force-recreate api
  fi
  exit 1
fi

log "Verifying browser worker authentication and Merchant API connectivity with writes disabled"
docker compose -f "$COMPOSE_FILE" exec -T api python -c 'import asyncio, os; from app.services.google_merchant_api import GoogleMerchantAPI; assert len(os.getenv("CROSS_LISTING_WORKER_KEY", "")) >= 48, "Chrome worker key is not configured"; status = asyncio.run(GoogleMerchantAPI().verify_connection()); assert status.get("connected"), "Merchant API is not connected"; assert not status.get("writes_enabled"), "Merchant API writes must remain disabled pending owner confirmation"; print("Browser worker and Merchant API connectivity verified; Merchant writes are disabled")'

callback_status="$(curl --silent --output /dev/null --write-out '%{http_code}' \
  https://www.theflipflop.shop/api/ebay/oauth/callback)"
if [[ "$callback_status" != "307" && "$callback_status" != "302" ]]; then
  log "Public eBay callback check failed with HTTP $callback_status."
  exit 1
fi

for public_url in https://www.theflipflop.shop/ https://admin.theflipflop.shop/; do
  public_status="$(curl --silent --output /dev/null --write-out '%{http_code}' "$public_url")"
  if [[ "$public_status" -lt 200 || "$public_status" -ge 500 ]]; then
    log "Public endpoint check failed for $public_url with HTTP $public_status."
    exit 1
  fi
done

google_merchant_status="$(docker compose -f "$COMPOSE_FILE" exec -T api python -c 'import asyncio, json; from app.services.google_merchant_api import GoogleMerchantAPI; print(json.dumps(asyncio.run(GoogleMerchantAPI().verify_connection())))')"
log "Google Merchant connection: $google_merchant_status"
python3 -c 'import json,sys; result=json.loads(sys.argv[1]); sys.exit(0 if result.get("connected") and not result.get("writes_enabled") else 1)' "$google_merchant_status" || {
  log "Google Merchant connectivity or disabled-write verification failed."
  exit 1
}

log "Deployment completed at $(git rev-parse --short HEAD)."
