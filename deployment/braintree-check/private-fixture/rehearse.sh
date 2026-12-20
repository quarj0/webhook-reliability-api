#!/bin/sh
set -eu
umask 077
test "$(id -u)" -ne 0
set -- /sys/class/net/*
test "$#" -eq 1
test "${1##*/}" = lo
python3 -c 'from importlib.metadata import version; assert version("braintree") == "4.48.0"'
postgres --version | grep -q 'PostgreSQL) 17\.12'
tmp=$(mktemp -d /tmp/braintree-fixture.XXXXXX)
cleanup() {
    pg_ctl -D "$tmp/database" -m fast -w -t 5 stop >/dev/null 2>&1 || :
}
trap cleanup EXIT
trap 'exit 124' TERM INT
mkdir "$tmp/sockets"
initdb -D "$tmp/database" --auth=trust --no-locale --encoding=UTF8 >/dev/null
pg_ctl -D "$tmp/database" -l "$tmp/postgres.log" -w -t 20 \
    -o "-h 127.0.0.1 -p 45432 -k $tmp/sockets" start >/dev/null
createdb -h 127.0.0.1 -p 45432 hookstride_data_plane_test
export HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:45432/hookstride_data_plane_test?sslmode=disable
export HOOKSTRIDE_BRAINTREE_OFFLINE_FIXTURE_SCRIPT=/fixture/dataplane/testdata/braintree_offline_sdk_fixture.py
timeout 75 /fixture/fixture.test -test.v -test.timeout=65s \
    -test.run='^TestBraintreeCapture(RehearsalWithPinnedSDK|SyntheticUnixHops)$' > "$tmp/run.log"
for name in TestBraintreeCaptureRehearsalWithPinnedSDK TestBraintreeCaptureSyntheticUnixHops; do
    grep -q "^--- PASS: $name " "$tmp/run.log"
done
if grep -q '^--- SKIP:' "$tmp/run.log"; then exit 1; fi
pg_ctl -D "$tmp/database" -m fast -w -t 5 stop >/dev/null
trap - EXIT
echo 'Braintree synthetic fixture passed: private Unix hops and separate durable PostgreSQL/signed HTTPS proof.'
