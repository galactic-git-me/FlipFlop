#!/usr/bin/env bash
set -Eeuo pipefail
api=/home/mac/CODING/FlipFlop-production
shop=/home/mac/CODING/flipflop-shop
production_branch="${FLIPFLOP_PRODUCTION_BRANCH:-main}"
shop_branch="${FLIPFLOP_SHOP_PRODUCTION_BRANCH:-main}"
api_current_branch=$(git -C "$api" branch --show-current)
shop_current_branch=$(git -C "$shop" branch --show-current)
[[ "$api_current_branch" == "$production_branch" ]] || { echo "Production API checkout is on '$api_current_branch'; expected '$production_branch'. Refusing startup."; exit 1; }
[[ "$shop_current_branch" == "$shop_branch" ]] || { echo "Production storefront checkout is on '$shop_current_branch'; expected '$shop_branch'. Refusing startup."; exit 1; }
# Restart only the already-deployed tagged images/source. Reboot/startup must
# never advance either repository to an arbitrary latest main commit.
[[ "$(systemctl --user show flipflop-shop.service -p WorkingDirectory --value)" == "$shop" ]] || { echo 'Storefront service directory changed; inspect configuration'; exit 1; }
# Existing released images only: never build local/unreleased source here.
docker compose -f "$api/deploy/andromeda-api.compose.yml" up -d --no-build --wait --wait-timeout 120
systemctl --user start flipflop-shop.service
curl --fail --silent --show-error --retry 10 --retry-connrefused --retry-delay 2 http://127.0.0.1:4311/health >/dev/null
curl --fail --silent --show-error --retry 10 --retry-connrefused --retry-delay 2 http://127.0.0.1:3020/ >/dev/null
echo 'Production API, database, Redis, worker and storefront are running.'
