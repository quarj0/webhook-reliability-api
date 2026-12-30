-- Appended to exact setup + dormant SQL in a dedicated disposable PG service.
-- The setup opened the transaction and proved empty fixture database/session.
DO $$ BEGIN
    IF current_database()<>'hookstride_production_fixture' OR session_user<>'ci' OR current_user<>'ci' THEN
        RAISE EXCEPTION 'Timing adapter requires exact disposable fixture';
    END IF;
END $$;
GRANT EXECUTE ON FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[]),
    hookstride_data.api_event_list_v2(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text)
    TO hookstride_prod_go_api;
ALTER ROLE hookstride_prod_go_api PASSWORD 'disposable-timing-adapter-fixture';
INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload,created_at)
SELECT ('55000000-0000-4000-8000-'||lpad(n::text,12,'0'))::uuid,
    '11000000-0000-4000-8000-000000000001',
    '22000000-0000-4000-8000-000000000001','fixture.adapter',
    jsonb_build_object('fixture',n),now()+make_interval(secs=>n)
FROM generate_series(1,17) n;
INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload,created_at)
VALUES ('55000000-0000-4000-8000-000000000018','11000000-0000-4000-8000-000000000002',
    '22000000-0000-4000-8000-000000000001','fixture.adapter','{"foreign":true}',now()+interval '1 day');
INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload,created_at)
SELECT ('66000000-0000-4000-8000-'||lpad(n::text,12,'0'))::uuid,
    '11000000-0000-4000-8000-000000000001',
    '22000000-0000-4000-8000-000000000001','fixture.large',
    jsonb_build_object('fixture',repeat('<',16000)),now()+make_interval(secs=>n)
FROM generate_series(1,40) n;
COMMIT;
