#!/bin/sh
set -eu

# This staging entrypoint never selects a legacy project. Coolify may inject
# retired environment values even when they are absent from Compose.
unset HOOKSTRIDE_GO_DELIVERY_PROJECT_ID HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS \
    HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID HOOKSTRIDE_GO_INBOUND_CONFIG_FILE

refresh() {
    # The pinned database is the ownership binding, not a feature switch.
    # A bound installation commissions automatically and must never fall back
    # to the legacy publisher after a failed preflight or partial handoff.
    if [ -n "${HOOKSTRIDE_GO_FLEET_TARGET_ID:-}" ]; then
        status=0
        python manage.py commission_go_fleet --check \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || status=$?
        if [ "$status" -eq 0 ]; then
            python manage.py prepare_go_fleet --apply \
                --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || status=$?
        fi
        if [ "$status" -eq 0 ]; then
            python manage.py commission_go_fleet --apply \
                --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || status=$?
        fi
        # This is separate from individual workspace commissioning and has
        # its own pinned-target and compatible-schema checks.
        python manage.py sweep_go_credit_holds \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || echo "Credit hold admission unavailable; existing funded delivery is unaffected." >&2
        return "$status"
    fi
    echo "Go fleet is not commissioned; checking idle databases without granting delivery authority." >&2
    # A configured fleet history secret is not a grant in an unbound installation.
    # Scope the unset to this legacy idle check; no history keys are published.
    (
        unset HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS HOOKSTRIDE_GO_DASHBOARD_REPLAY_TOKEN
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
