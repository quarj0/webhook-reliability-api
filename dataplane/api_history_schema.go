package main

import _ "embed"

// Keep the same credential-derived predicates in ordinary deployments and the
// production restricted login. The SQL bodies are static and fully qualified;
// no caller-supplied project, role, SQL identifier or search path is trusted.
// All three routines are read-only, and PUBLIC never receives EXECUTE.
//
//go:embed event_stats.sql
var eventStatsSQL string

func apiHistorySchema() string {
	return `
CREATE OR REPLACE FUNCTION hookstride_data.api_event_details(bytea, uuid[])
RETURNS TABLE(authorized boolean, record jsonb, created_at timestamptz, event_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $function$
` + restrictedDetailSQL + `
SELECT EXISTS (SELECT 1 FROM authorized), d.record, d.created_at, d.id
FROM (SELECT 1) AS singleton LEFT JOIN detail d ON true;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.api_event_details(bytea, uuid[]) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.api_event_list(
    bytea, text, text, text, text, text, text, integer, timestamptz, timestamptz,
    bigint, bigint, boolean, text, text)
RETURNS TABLE(total bigint, results jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $function$
` + restrictedListSQL + `
$function$;
REVOKE ALL ON FUNCTION hookstride_data.api_event_list(
    bytea, text, text, text, text, text, text, integer, timestamptz, timestamptz,
    bigint, bigint, boolean, text, text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.api_event_stats(bytea)
RETURNS TABLE(project text, total bigint, delivered bigint, failed bigint, pending bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $function$
` + eventStatsSQL + `
$function$;
REVOKE ALL ON FUNCTION hookstride_data.api_event_stats(bytea) FROM PUBLIC;
`
}

//go:embed restricted_event_detail.sql
var restrictedDetailSQL string

//go:embed restricted_event_list.sql
var restrictedListSQL string
