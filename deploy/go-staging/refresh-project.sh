#!/bin/sh
set -eu

refresh() {
    # The pinned database is the ownership binding, not a feature switch.
    # A bound installation commissions automatically and must never fall back
    # to the legacy publisher after a failed preflight or partial handoff.
    if [ -n "${HOOKSTRIDE_GO_FLEET_TARGET_ID:-}" ]; then
        python manage.py prepare_go_fleet --apply \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || return 1
        python manage.py commission_go_fleet --apply \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID"
        return $?
    fi
    python manage.py sync_go_project --enable-delivery --allow-idle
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
