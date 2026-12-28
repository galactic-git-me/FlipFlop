#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

log() { printf '[flipflop-ci] %s\n' "$*"; }

log "Checking the restricted production deployment command syntax"
bash -n "$ROOT_DIR/deploy/github-deploy-command.sh"

log "Checking environment boundaries"
bash "$ROOT_DIR/scripts/validate-environments.sh"

require_test_database() {
  local variable_name="$1"
  local database_url="${!variable_name:-}"
  local database_name="${database_url##*/}"
  database_name="${database_name%%\?*}"
  if [[ ! "$database_url" =~ ^postgres(ql)?(\+asyncpg)?:// ]] || [[ ! "$database_name" =~ _test$ ]]; then
    log "Refusing database work: $variable_name must be a PostgreSQL URL whose database name ends in _test"
    exit 1
  fi
}

require_test_database DATABASE_URL
require_test_database SYNC_DATABASE_URL
require_test_database TEST_DATABASE_URL

run_api_tests="${FLIPFLOP_CI_RUN_API_TESTS:-1}"
build_admin="${FLIPFLOP_CI_BUILD_ADMIN:-1}"
build_storefront="${FLIPFLOP_CI_BUILD_STOREFRONT:-1}"

log "Checking Codex browser tools"
node --test "$ROOT_DIR/scripts/browser-listing/testing/browser-mcp.test.mjs"

if [[ "$run_api_tests" == "1" ]]; then
  if [[ "${FLIPFLOP_CI_INSTALL_API_DEPENDENCIES:-1}" == "1" ]]; then
    log "Installing API dependencies"
  python -m pip install --disable-pip-version-check -q \
    -r "$ROOT_DIR/flipflop-api/requirements.txt" \
    -r "$ROOT_DIR/flipflop-api/requirements-dev.txt"
  else
    log "Using preinstalled and cached API dependencies"
  fi

  log "Checking Alembic revision graph"
  (
    cd "$ROOT_DIR/flipflop-api"
    heads="$(alembic heads)"
    head_count="$(printf '%s\n' "$heads" | awk 'NF { count += 1 } END { print count + 0 }')"
    if [[ "$head_count" -ne 1 ]]; then
      log "Expected one Alembic head, found $head_count"
      printf '%s\n' "$heads"
      exit 1
    fi
    printf '%s\n' "$heads"
  )

  log "Running API tests"
  (
    cd "$ROOT_DIR/flipflop-api"
    # The isolated runner validates this as a loopback `postgres` maintenance
    # database before it creates a unique disposable *_test database. Never
    # derive the admin target from the application/test URL at runtime.
    export FLIPFLOP_TEST_ADMIN_DATABASE_URL="${FLIPFLOP_TEST_ADMIN_DATABASE_URL:-postgresql://postgres:postgres@127.0.0.1:5432/postgres}"
    if [[ "${FLIPFLOP_CI_FULL_API_TESTS:-0}" == "1" ]]; then
      python scripts/run_isolated_tests.py -- tests testing/unit -q
    else
      python scripts/run_isolated_tests.py -- -q \
        tests/test_browser_listing_jobs.py \
        testing/unit/test_secret_key_rotation.py \
        tests/test_curated_availability_public.py \
        tests/test_curated_build_policy.py \
        tests/test_curated_media_selection.py \
        tests/test_curated_upgrade_benchmarks.py \
        tests/test_playbook_book.py \
        tests/test_playbook_product_capture.py \
        tests/test_playbook_service_requirements.py \
        tests/test_playbook_service_approval_boundary.py \
        tests/test_playbook_release_bundle.py \
        tests/test_playbook_selection.py \
        tests/test_pricing_allowances.py \
        tests/test_public_playbook_fit.py \
        tests/test_public_catalogue_api.py::test_analytics_event_does_not_trust_caller_customer_id \
        tests/test_production_scheduler_runtime.py \
        testing/unit/test_playbook_dated_arrival.py
    fi
  )
else
  log "Skipping API dependency install, migration check, and tests (no API or deployment-script changes)."
fi

if [[ "$build_admin" == "1" ]]; then
  log "Building admin"
  (
    cd "$ROOT_DIR/flipflop-admin"
    npm ci
    npm test -- --run testing/unit/proxy.test.ts
    npm run build
  )
else
  log "Skipping admin build (no admin changes)."
fi

if [[ "$build_storefront" == "1" ]]; then
  log "Building curated storefront"
  (
    cd "$ROOT_DIR/FlipFlop.shop.new"
    npm ci
    npm run build
  )
else
  log "Skipping curated storefront build (no curated storefront changes)."
fi

log "Repository checks passed"
