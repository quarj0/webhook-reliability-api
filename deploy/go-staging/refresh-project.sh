#!/bin/sh
set -eu

marker=/tmp/hookstride-go-project-synced
rm -f "$marker"
trap 'exit 0' INT TERM

while :; do
    if [ -n "${HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS:-}" ]; then
        set -- --projects "$HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS"
    elif [ -n "${HOOKSTRIDE_GO_DELIVERY_PROJECT_ID:-}" ]; then
        set -- --project "$HOOKSTRIDE_GO_DELIVERY_PROJECT_ID"
    else
        set --
    fi
    if python manage.py sync_go_project "$@" --enable-delivery --allow-idle; then
        touch "$marker"
    else
        rm -f "$marker"
    fi
    sleep 60 &
    wait "$!"
done
