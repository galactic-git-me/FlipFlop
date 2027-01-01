#!/usr/bin/env bash
set -Eeuo pipefail
api=/home/mac/CODING/FlipFlop-production
shop=/home/mac/CODING/flipflop-shop
production_branch="${FLIPFLOP_PRODUCTION_BRANCH:-main}"
shop_branch="${FLIPFLOP_SHOP_PRODUCTION_BRANCH:-master}"
# Keep the deployment helper on the same promotion branch as the checkout.
# This prevents a stale remote FLIPFLOP_DEPLOY_BRANCH value from selecting
# master when production is promoted from main.
export FLIPFLOP_DEPLOY_BRANCH="$production_branch"
# Restart-only: this wrapper never advances production source. LIVE promotion
# happens only through the explicit release workflow, so a checkout that is
# behind its remote is reported and left on the deployed release.
verify_checkout() {
  local repo="$1"
  local branch="$2"
  current_branch=$(git -C "$repo" branch --show-current)
  [[ "$current_branch" == "$branch" ]] || { echo "Production checkout $repo is on '$current_branch'; expected '$branch'. Refusing deployment."; exit 1; }
  [[ -z "$(git -C "$repo" status --porcelain)" ]] || { echo "Uncommitted production files: $repo"; exit 1; }
  # Update the exact tracking ref even when the remote checkout has a stale
  # or incomplete fetch refspec.
  git -C "$repo" fetch --quiet origin "$branch:refs/remotes/origin/$branch"
  local current_sha target_sha
  current_sha="$(git -C "$repo" rev-parse HEAD)"
  target_sha="$(git -C "$repo" rev-parse "origin/$branch")"
  if [[ "$current_sha" != "$target_sha" ]]; then
    echo "NOTICE: $repo is on deployed release ${current_sha:0:9}; origin/$branch is ${target_sha:0:9}. Not deploying; use the release workflow to promote."
  fi
  echo "Production checkout verified: $repo ($branch @ ${current_sha:0:9})"
}
# Reconcile the deployed checkouts, not the similarly named development folders.
verify_checkout "$api" "$production_branch"
verify_checkout "$shop" "$shop_branch"
[[ "$(systemctl --user show flipflop-shop.service -p WorkingDirectory --value)" == "$shop" ]] || { echo 'Storefront service directory changed; inspect configuration'; exit 1; }
# Existing released images only: never build local/unreleased source here.
docker compose -f "$api/deploy/andromeda-api.compose.yml" up -d --no-build --wait --wait-timeout 120
systemctl --user start flipflop-shop.service
curl --fail --silent --show-error --retry 10 --retry-connrefused --retry-delay 2 http://127.0.0.1:4311/health >/dev/null
curl --fail --silent --show-error --retry 10 --retry-connrefused --retry-delay 2 http://127.0.0.1:3020/ >/dev/null
echo 'Production API, database, Redis, worker and storefront are running.'
