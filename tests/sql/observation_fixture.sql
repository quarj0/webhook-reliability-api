\set ON_ERROR_STOP 1
BEGIN;
CREATE SCHEMA hookstride_data;
SET search_path=hookstride_data;
CREATE TABLE projects(id uuid PRIMARY KEY,active boolean,environment text,config_expires_at timestamptz,log_retention_days int);
CREATE TABLE dashboard_read_keys(project_id uuid,digest bytea);
CREATE VIEW scoped_history_keys AS SELECT * FROM dashboard_read_keys;
CREATE TABLE destinations(id uuid,project_id uuid,active boolean,transport text);
CREATE TABLE events(id uuid,project_id uuid,destination_id uuid,status text,created_at timestamptz);
CREATE TABLE delivery_attempts(event_id uuid,outcome text,receiver_response_us bigint);
CREATE TABLE destination_circuits(project_id uuid,destination_id uuid,failures int,open_until timestamptz,probe_until timestamptz);
CREATE TABLE destination_dispatch_limits(project_id uuid,destination_id uuid,concurrency int);
CREATE TABLE delivery_outbox(event_id uuid,scope_project uuid,scope_destination uuid,available_at timestamptz);
\i scope.sql
CREATE FUNCTION dashboard_analytics_authority_v3(bytea,uuid) RETURNS TABLE(retention_days int,authority jsonb) LANGUAGE sql AS $$ SELECT 7,'[]'::jsonb WHERE false $$;
\i dashboard_revision_counters_draft.sql
\i dashboard_observability_v3_draft.sql
DO $$
DECLARE p uuid:=gen_random_uuid(); d uuid:=gen_random_uuid(); other uuid:=gen_random_uuid();
 k bytea:=sha256('fixture'); e uuid:=gen_random_uuid(); v jsonb; prior jsonb;
BEGIN
INSERT INTO projects VALUES(p,true,'production',now()+interval '2 min',7),(other,true,'production',now()+interval '2 min',7);
INSERT INTO dashboard_read_keys VALUES(p,k);
INSERT INTO destinations VALUES(d,p,true,'http'),(other,other,true,'http');
INSERT INTO events VALUES(e,p,d,'delivered',now()-interval '5 minutes'),(gen_random_uuid(),other,other,'delivered',now()-interval '5 minutes');
INSERT INTO delivery_attempts VALUES(e,'delivered',12345);
SELECT body INTO STRICT v FROM api_observation_v3(k,p,'delivery-throughput',ARRAY['24h'],false);
ASSERT jsonb_array_length(v->'buckets')=6 AND v#>>'{buckets,5,delivered}'='1';
SELECT body INTO STRICT v FROM api_observation_v3(k,p,'destinations/observability',ARRAY[d::text,other::text],false);
ASSERT jsonb_array_length(v->'results')=1 AND v#>>'{results,0,mean_receiver_response_ms}'='12.35';
ASSERT NOT EXISTS(SELECT FROM api_observation_v3(k,p,'destinations/observability',ARRAY[d::text],true));
ASSERT NOT EXISTS(SELECT FROM api_observation_v3(k,other,'delivery-history-revision',NULL,false));
ASSERT NOT EXISTS(SELECT FROM api_observation_v3(k,p,'delivery-throughput',ARRAY['30d'],false));
SELECT body INTO STRICT prior FROM api_observation_v3(k,p,'delivery-history-revision',NULL,false);
UPDATE events SET status='failed' WHERE id=e;
SELECT body INTO STRICT v FROM api_observation_v3(k,p,'delivery-history-revision',NULL,false);
ASSERT prior<>v AND length(v->>'revision')=64;
DELETE FROM dashboard_read_keys;
ASSERT NOT EXISTS(SELECT FROM api_observation_v3(k,p,'delivery-history-revision',NULL,false));
END $$;
ROLLBACK;
