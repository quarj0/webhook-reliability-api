#!/bin/sh
set -eu

marker=/tmp/hookstride-go-project-synced
rm -f "$marker"
trap 'exit 0' INT TERM

while :; do
    if python manage.py sync_go_project --project "$HOOKSTRIDE_GO_DELIVERY_PROJECT_ID" --enable-delivery; then
        touch "$marker"
    else
        rm -f "$marker"
    fi
    sleep 60 &
    wait "$!"
done
