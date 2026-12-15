#!/bin/sh
set -eu

refresh() {
    # The pinned database is the ownership binding, not a feature switch.
    # A bound installation commissions automatically and must never fall back
    # to the legacy publisher after a failed preflight or partial handoff.
    # Hosted services must never silently revert to a single-project pilot.
    # The pin is an infrastructure identity, not a feature opt-in.
    if [ "${HOOKSTRIDE_RUNTIME_ROLE:-}" = hosted-publisher ] &&
       [ -z "${HOOKSTRIDE_GO_FLEET_TARGET_ID:-}" ]; then
        echo "Hosted publisher requires a pinned Go fleet database." >&2
        return 1
    fi
    if [ -n "${HOOKSTRIDE_GO_FLEET_TARGET_ID:-}" ]; then
        if [ -n "${HOOKSTRIDE_GO_DELIVERY_PROJECT_ID:-}${HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS:-}${HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID:-}" ]; then
            echo "Fleet authority cannot be combined with explicit projects." >&2
            return 1
        fi
        python manage.py install_go_fleet_authority --apply \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || return 1
        python manage.py prepare_go_fleet --apply \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || return 1
        python manage.py commission_go_fleet --apply \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID"
        return $?
    fi
    if [ -n "${HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS:-}" ]; then
        set -- --projects "$HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS"
    elif [ -n "${HOOKSTRIDE_GO_DELIVERY_PROJECT_ID:-}" ]; then
        set -- --project "$HOOKSTRIDE_GO_DELIVERY_PROJECT_ID"
    else
        set --
    fi
    python manage.py sync_go_project "$@" --enable-delivery --allow-idle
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
