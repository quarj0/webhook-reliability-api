#!/usr/bin/env bash
# Cooperating CI workloads only; this does not provide a security boundary.
set -euo pipefail

mode="$1"
lock_file="$2"
wait_seconds="$3"
shift 3

case "$mode" in
  go-ci-open-loop|go-load|go-diagnostics|go-delivery-load)
    lock_mode=--exclusive ;;
  backend-dev|go-reliability-test|go-ci-reliability|sdk-native-check|organization-ci)
    lock_mode=--shared ;;
  *)
    echo "Unknown host resource lock mode: $mode" >&2
    exit 2 ;;
esac
if (( $# == 0 )); then
  echo "Missing resource-locked command." >&2
  exit 2
fi
umask 077
echo "Waiting for $lock_mode CI resource lock (up to $wait_seconds seconds)." >&2
# flock retains the lock until the command and its EXIT cleanup finish.
# --close prevents Docker daemon descendants from inheriting the descriptor.
# A timeout is a failed job, not a skipped or passing capacity gate.
exec flock "$lock_mode" --timeout "$wait_seconds" --conflict-exit-code 75 --close \
  "$lock_file" "$@"
