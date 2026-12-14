#!/bin/sh
set -eu

refresh() {
    case "${HOOKSTRIDE_GO_DELIVERY_FLEET_MODE:-0}" in
        0) ;;
        1)
            # Fleet discovery cannot silently fall back to a pilot or an idle
            # sync against an unverified target database.
            if [ -z "${HOOKSTRIDE_GO_FLEET_TARGET_ID:-}" ] ||
                [ -n "${HOOKSTRIDE_GO_DELIVERY_PROJECT_ID:-}${HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS:-}${HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID:-}" ]; then
                echo "Fleet sync requires a pinned database identity and no explicit projects." >&2
                return 1
            fi
            ;;
        *) echo "Invalid fleet mode." >&2; return 1 ;;
    esac
    # Discover every active tenant in bounded batches. A pinned database UUID
    # authorizes preparation only, not delivery, quota or ownership activation.
    if [ -n "${HOOKSTRIDE_GO_FLEET_TARGET_ID:-}" ]; then
        python manage.py prepare_go_fleet --apply \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || return 1
    fi
    case "${HOOKSTRIDE_GO_FLEET_COMMISSION_ENABLED:-0}" in
        0) ;;
        1)
            if [ "${HOOKSTRIDE_GO_DELIVERY_FLEET_MODE:-0}" != 1 ]; then
                echo "Fleet commissioning requires fleet mode." >&2
                return 1
            fi
            python manage.py commission_go_fleet --apply \
                --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID"
            return $?
            ;;
        *) echo "Invalid fleet commissioning mode." >&2; return 1 ;;
    esac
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
