#!/bin/sh
# Disposable PG16+ only. No database URL, network socket or existing cluster.
set -eu
root=$(cd "$(dirname "$0")/../.." && pwd)
temp=$(mktemp -d)
trap 'if [ -f "$temp/db/postmaster.pid" ]; then pg_ctl -D "$temp/db" -m fast stop >/dev/null; fi; rm -rf -- "$temp"' EXIT
cd "$temp"
unset PGHOSTADDR PGSERVICE PGSERVICEFILE PGOPTIONS
initdb -D "$temp/db" -U obs_owner -A trust --no-locale -E UTF8 >/dev/null
pg_ctl -D "$temp/db" -l "$temp/server.log" -o "-k $temp -c listen_addresses=''" start >/dev/null
cp "$root/dataplane/dashboard_revision_counters_draft.sql" "$root/dataplane/dashboard_observability_v3_draft.sql" .
sed -n '/^CREATE FUNCTION hookstride_data.dashboard_read_scope_v3/,/^REVOKE ALL ON FUNCTION hookstride_data.dashboard_read_scope_v3/p' "$root/dataplane/production_dashboard_reads_v3_draft.sql" >scope.sql
python3 "$root/dataplane/render_observation_contract.py" >candidate.sql
test "$(grep -c api_observation_v3 candidate.sql)" = 4
psql -X -q -U obs_owner -h "$temp" -d postgres -f "$root/tests/sql/observation_fixture.sql"
