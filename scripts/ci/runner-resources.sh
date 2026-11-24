#!/usr/bin/env bash
# Read the current runner service's counters without requiring host privileges.
set -euo pipefail

cgroup="$(awk -F: '$1 == "0" && $2 == "" { print $3 }' /proc/self/cgroup)"
if [[ "$cgroup" != /* || ! -r "/sys/fs/cgroup${cgroup%/}/cpu.stat" ]]; then
  echo "Runner cgroup v2 CPU metrics are unavailable."
  exit 0
fi

directory="/sys/fs/cgroup${cgroup%/}"
for metric in cpu.max cpu.stat memory.high memory.max memory.peak memory.events; do
  if [[ -r "$directory/$metric" ]]; then
    echo "$metric"
    cat "$directory/$metric"
  fi
done
