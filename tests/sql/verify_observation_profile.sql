-- Feed inside the disposable real V3 fixture's rollback-only transaction.
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $verify$
DECLARE
    own uuid := '11000000-0000-4000-8000-000000000001';
    other uuid := '11000000-0000-4000-8000-000000000002';
    credential bytea := decode(repeat('11',32),'hex');
    result jsonb;
BEGIN
    IF current_database() <> 'hookstride_production_fixture'
       OR hookstride_data.api_contract_ready_v3() IS NOT TRUE
       OR hookstride_data.api_contract_ready() IS NOT TRUE THEN
        RAISE EXCEPTION 'Incomplete observation role inventory';
    END IF;
    SELECT body INTO STRICT result FROM hookstride_data.api_observation_v3(
        credential,own,'delivery-throughput',ARRAY['1h'],false);
    IF result->>'project' IS DISTINCT FROM own::text
       OR jsonb_typeof(result->'buckets') IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Missing project throughput';
    END IF;
    SELECT body INTO STRICT result FROM hookstride_data.api_observation_v3(
        credential,own,'delivery-history-revision',NULL,false);
    IF length(result->>'revision') IS DISTINCT FROM 64 OR EXISTS (
        SELECT FROM hookstride_data.api_observation_v3(
            credential,other,'delivery-history-revision',NULL,false)
    ) THEN
        RAISE EXCEPTION 'Invalid or unscoped history revision';
    END IF;
END
$verify$;
RESET SESSION AUTHORIZATION;
ROLLBACK;
