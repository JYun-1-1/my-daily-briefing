#!/usr/bin/env bash
set -euo pipefail

for delay in 0 5 10 20 30; do
  sleep "$delay"
  if artifacts=$(gh api "/repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/artifacts" \
    -X GET -f "name=$PAGES_ARTIFACT" --jq '.artifacts[] | select(.expired == false) | .name'); then
    if grep -Fxq "$PAGES_ARTIFACT" <<< "$artifacts"; then
      exit 0
    fi
  fi
done
echo "::error::Pages artifact $PAGES_ARTIFACT was uploaded but did not become visible before the polling deadline."
exit 1
