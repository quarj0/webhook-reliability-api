#!/usr/bin/env bash
# Manual read-only check on the operator-managed host.
set -euo pipefail
test "$(id -un)" = "gha-hookstride"
test "$(uname -m)" = "x86_64"
if id -nG | tr ' ' '\n' | grep -qx docker; then
  echo "::error::Runner account must not belong to the docker group."
  exit 1
fi
command -v git
command -v docker
docker compose version
echo "Runner: ${RUNNER_NAME:-manual}"
echo "Account: $(id -un)"
echo "Disk:"
df -h /
echo "Hookstride runner smoke test passed. No repository code or deployment secrets accessed."
