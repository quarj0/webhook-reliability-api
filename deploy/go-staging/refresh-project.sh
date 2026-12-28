#!/bin/sh
set -eu

# This staging entrypoint never selects a legacy project. Coolify may inject
# retired environment values even when they are absent from Compose.
unset HOOKSTRIDE_GO_DELIVERY_PROJECT_ID HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS \
    HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID HOOKSTRIDE_GO_INBOUND_CONFIG_FILE

# Publish the core configuration result immediately. Credit-hold lifecycle
# has its own independent authority lease and may take longer than a config
# cycle. It cannot authorize stale/failed configuration or block initial
# funded worker startup after the actual core checks succeed.
marker=/tmp/hookstride-go-project-synced
record_status() {
    if [ "${1:-}" != record ]; then
        return 0
    fi
    if [ "$2" -eq 0 ]; then
        if touch "$marker"; then
            echo "Go core configuration readiness recorded."
            return 0
        fi
        rm -f "$marker" || exit 1
        return 1
    fi
    rm -f "$marker" || exit 1
}

child=
run_child() {
    child_timeout=$1
    shift
    # A zero duration disables the deadline, not timeout's process-group
    # signal forwarding. Every command, including an ordinary core refresh,
    # belongs to one reaped group rather than leaving descendants on stop.
    timeout --kill-after=2s "$child_timeout" "$@" &
    child=$!
    child_status=0
    wait "$child" || child_status=$?
    child=
    return "$child_status"
}

stop_refresh() {
    # A TERM during sleep or a bounded sweep is handled by the waiting
    # shell immediately. GNU timeout forwards TERM to its own process
    # group; wait for the current child before exiting the sole lane.
    rm -f "$marker" || :
    if [ -n "$child" ]; then
        kill -TERM "$child" 2>/dev/null || :
        wait "$child" || :
    fi
    exit 0
}

refresh_core() {
    # The pinned database is the ownership binding, not a feature switch.
    # A bound installation commissions automatically and must never fall back
    # to the legacy publisher after a failed preflight or partial handoff.
    if [ -n "${HOOKSTRIDE_GO_FLEET_TARGET_ID:-}" ]; then
        status=0
        run_child 0s python manage.py commission_go_fleet --check \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || status=$?
        if [ "$status" -eq 0 ]; then
            run_child 0s python manage.py prepare_go_fleet --apply \
                --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || status=$?
        fi
        if [ "$status" -eq 0 ]; then
            run_child 0s python manage.py commission_go_fleet --apply \
                --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" || status=$?
        fi
        return "$status"
    fi
    echo "Go fleet is not commissioned; checking idle databases without granting delivery authority." >&2
    # A configured fleet history secret is not a grant in an unbound installation.
    # Scope the unset to this legacy idle check; no history keys are published.
    status=0
    run_child 0s env -u HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN -u HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS \
        python manage.py sync_go_project --enable-delivery --allow-idle || status=$?
    return "$status"
}

# The scoped target key expiry is 120 seconds. Start cycles on a monotonic
# 60-second cadence, not 60 seconds after expensive commissioning/sweep work.
# Keep one owner/publisher lane; a hold sweep cannot overlap the next core
# publication or indefinitely delay key renewal. No credential TTL is changed.
clock_seconds() {
    IFS=' ' read -r uptime _ < /proc/uptime
    seconds=${uptime%%.*}
    case "$seconds" in ''|*[!0-9]*) return 1;; esac
    printf '%s\n' "$seconds"
}

sweep() {
    if [ -z "${HOOKSTRIDE_GO_FLEET_TARGET_ID:-}" ]; then
        return 0
    fi
    if [ "$#" -gt 0 ]; then
        # TERM then KILL the subprocess group; the caller waits for timeout
        # to reap it before touching any other grant. Each hold transaction
        # is already atomic and independently retryable.
        run_child "${1}s" python manage.py sweep_go_credit_holds \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" ||
            echo "Credit hold admission unavailable; existing funded delivery is unaffected." >&2
    else
        run_child 0s python manage.py sweep_go_credit_holds \
            --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID" ||
            echo "Credit hold admission unavailable; existing funded delivery is unaffected." >&2
    fi
}

if [ "${1:-}" = --once ]; then
    status=0
    refresh_core || status=$?
    sweep
    exit "$status"
fi

rm -f "$marker"
trap stop_refresh INT TERM

while :; do
    started=$(clock_seconds)
    deadline=$((started + 60))
    status=0
    refresh_core || status=$?
    finished=$(clock_seconds)
    elapsed=$((finished - started))
    # An entire core cycle lasting a lease lifetime cannot prove that its
    # early publications are still current. Never advertise readiness for it.
    if [ "$elapsed" -ge 120 ]; then
        echo "Go core configuration exceeded its scoped credential lease window; readiness unavailable." >&2
        status=1
    fi
    record_status record "$status" || status=1

    remaining=$((deadline - finished))
    if [ "$remaining" -gt 2 ]; then
        budget=$((remaining - 2))
        [ "$budget" -le 10 ] || budget=10
        sweep "$budget"
    elif [ -n "${HOOKSTRIDE_GO_FLEET_TARGET_ID:-}" ]; then
        # Repeated deferral cannot renew the independent 180-second hold
        # lease. New holds fail closed; previously funded delivery continues.
        echo "Credit hold sweep deferred to protect core configuration freshness." >&2
    fi
    remaining=$((deadline - $(clock_seconds)))
    if [ "$remaining" -gt 0 ]; then
        run_child 0s sleep "$remaining"
    else
        echo "Go core refresh deadline exceeded (core wall time ${elapsed}s); retrying without an added sleep." >&2
    fi
done
