#!/bin/sh
set -eu

refresh() {
    # The pinned database is the ownership binding, not a feature switch.
    # A bound installation commissions automatically and must never fall back
    # to the legacy publisher after a failed preflight or partial handoff.
    if [ -n "${HOOKSTRIDE_GO_FLEET_TARGET_ID:-}" ]; then
        # Reject stale externally injected pilot settings, even though Compose no longer supplies them.
        if [ -n "${HOOKSTRIDE_GO_DELIVERY_PROJECT_ID:-}${HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS:-}${HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID:-}" ]; then
            echo "Fleet authority cannot be combined with explicit projects." >&2
            return 1
        fi
        python manage.py commission_go_fleet --check \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || return 1
        python manage.py prepare_go_fleet --apply \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || return 1
        python manage.py commission_go_fleet --apply \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID"
        return $?
    fi
    echo "Go fleet is not commissioned; checking idle databases without granting delivery authority." >&2
    # A configured fleet history secret is not a grant in an unbound installation.
    # Scope the unset to this legacy idle check; no history keys are published.
    (
        unset HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS
        python manage.py sync_go_project --enable-delivery --allow-idle
    )
}

if [ "${1:-}" = --once ]; then
    refresh
    exit
fi

marker=/tmp/hookstride-go-project-synced
rm -f "$marker"
trap 'exit 0' INT TERM

while :; do
    if refresh; then
        touch "$marker"
    else
        rm -f "$marker"
    fi
    sleep 60 &
    wait "$!"
done
