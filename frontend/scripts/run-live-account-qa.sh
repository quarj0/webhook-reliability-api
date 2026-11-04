#!/usr/bin/env bash
# Run authenticated dev QA without putting a management token in shell history.
set -euo pipefail
if ! command -v node >/dev/null; then
  echo "Node.js 22 or later is required." >&2
  exit 1
fi

printf 'Hookstride development authenticated QA (read-only)\n'
printf 'Generate the temporary token at /dashboard/control-token after MFA.\n'
read -r -s -p 'MFA-verified management token (hidden): ' QA_TOKEN
printf '\n'
read -r -p 'QA project UUID: ' QA_PROJECT
read -r -p 'Account email to verify: ' QA_EMAIL

HOOKSTRIDE_QA_CONTROL_TOKEN="$QA_TOKEN" \
HOOKSTRIDE_QA_PROJECT_ID="$QA_PROJECT" \
HOOKSTRIDE_QA_EMAIL="$QA_EMAIL" \
node "$(dirname "$0")/live-account-qa.mjs"
unset QA_TOKEN
