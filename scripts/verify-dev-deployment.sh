#!/usr/bin/env bash
# Fail closed unless the most recent DEV deployment of an exact commit succeeded.
# Needs GH_TOKEN with checks:read and GITHUB_REPOSITORY (owner/name).
set -Eeuo pipefail

if [[ "$#" -ne 1 || ! "$1" =~ ^[0-9a-f]{40}$ ]]; then
  echo "Usage: $0 <full-commit-sha>" >&2
  exit 2
fi
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"

sha="$1"
# A re-run adds another check run, so the newest one decides.
conclusion="$(
  gh api "repos/$GITHUB_REPOSITORY/commits/$sha/check-runs?check_name=DEV%20deployment&filter=all&per_page=100" |
    jq -r '[.check_runs[] | select(.name == "DEV deployment" and .app.slug == "github-actions")]
           | max_by(.id) // {} | if .status == "completed" then .conclusion else (.status // "missing") end'
)"
if [[ "$conclusion" != "success" ]]; then
  echo "Commit $sha has no successful DEV deployment (latest: $conclusion). LIVE release blocked." >&2
  exit 1
fi
echo "DEV deployment verified for $sha."
