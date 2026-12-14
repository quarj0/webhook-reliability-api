#!/bin/sh
set -eu

marker=/tmp/hookstride-go-project-synced
rm -f "$marker"
trap 'exit 0' INT TERM

refresh() {
    # Discover every active tenant in bounded batches. A pinned database UUID
    # authorizes preparation only, not delivery, quota or ownership activation.
    if [ -n "${HOOKSTRIDE_GO_FLEET_TARGET_ID:-}" ]; then
        python manage.py prepare_go_fleet --apply \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || return 1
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

while :; do
    if refresh; then
        touch "$marker"
    else
        rm -f "$marker"
    fi
    sleep 60 &
    wait "$!"
done
