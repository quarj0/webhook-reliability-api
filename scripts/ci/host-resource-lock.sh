#!/usr/bin/env bash
# Cooperating CI workloads only; this does not provide a security boundary.
set -euo pipefail
exec python3 "$(dirname "$0")/host_resource_lock.py" "$@"
