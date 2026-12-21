-- Must run only inside a rollback-only disposable test transaction.
ALTER TABLE hookstride_data.projects DROP CONSTRAINT go_project_environment_production_only;
DO $fixture$
DECLARE
    w uuid := gen_random_uuid();
    other_w uuid := gen_random_uuid();
    p uuid := gen_random_uuid();
    other_p uuid := gen_random_uuid();
    prod uuid := gen_random_uuid();
    s uuid := gen_random_uuid();
    other_s uuid := gen_random_uuid();
    activation uuid := gen_random_uuid();
    other_activation uuid := gen_random_uuid();
    fresh uuid := gen_random_uuid();
    edge_live uuid := gen_random_uuid();
    edge_expired uuid := gen_random_uuid();
    old uuid := gen_random_uuid();
    other_old uuid := gen_random_uuid();
    t constant timestamptz := statement_timestamp();
    month_start constant date := date_trunc('month', t AT TIME ZONE 'UTC')::date;
    visible uuid[];
    cursor_at timestamptz;
    removed integer;
BEGIN
    INSERT INTO hookstride_data.projects(id,environment)
    VALUES (p, 'testing'), (other_p, 'testing'), (prod, 'production');
    INSERT INTO hookstride_data.testing_intake_projects(project_id, workspace_id)
    VALUES (p,w), (other_p,other_w);
    INSERT INTO hookstride_data.testing_callback_sources(source_id,project_id,activation_id,expires_at)
    VALUES (s,p,activation,t + interval '1 hour'), (other_s,other_p,other_activation,t + interval '1 hour');
    INSERT INTO hookstride_data.testing_intake_grants(workspace_id,month,allocated,consumed,expires_at)
    VALUES (w,month_start,10,4,t + interval '1 hour');
    INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,consumed,expires_at)
    VALUES (w,month_start,10,2,t + interval '1 hour');
    INSERT INTO hookstride_data.testing_callback_receipts
      (id,source_id,project_id,source_activation,event_identity,received_at)
    VALUES (fresh,s,p,activation,decode(repeat('01',32),'hex'),t - interval '1 hour'),
           (edge_live,s,p,activation,decode(repeat('02',32),'hex'),t - interval '48 hours' + interval '1 microsecond'),
           (edge_expired,s,p,activation,decode(repeat('03',32),'hex'),t - interval '48 hours'),
           (old,s,p,activation,decode(repeat('04',32),'hex'),t - interval '49 hours'),
           (other_old,other_s,other_p,other_activation,decode(repeat('05',32),'hex'),t - interval '49 hours');

    SELECT array_agg(h.receipt_id ORDER BY h.received_at DESC) INTO visible
    FROM hookstride_data.list_testing_callback_receipts(w,p,100) AS h;
    IF visible IS DISTINCT FROM ARRAY[fresh,edge_live] THEN
        RAISE EXCEPTION '48h read boundary incorrect: %', visible;
    END IF;
    SELECT h.received_at INTO STRICT cursor_at
    FROM hookstride_data.list_testing_callback_receipts(w,p,1) AS h
    WHERE h.receipt_id = fresh;
    IF (SELECT h.receipt_id
        FROM hookstride_data.list_testing_callback_receipts(w,p,1,cursor_at,fresh) AS h)
        IS DISTINCT FROM edge_live THEN
        RAISE EXCEPTION 'Testing history cursor is incorrect';
    END IF;
    BEGIN
        PERFORM hookstride_data.list_testing_callback_receipts(other_w,p,100);
        RAISE EXCEPTION 'foreign workspace read accepted';
    EXCEPTION WHEN SQLSTATE 'HSB02' THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.list_testing_callback_receipts(w,prod,100);
        RAISE EXCEPTION 'Production history read accepted';
    EXCEPTION WHEN SQLSTATE 'HSB02' THEN NULL;
    END;
    -- The same persisted IDs survive reads and a refusal in another scope.
    SELECT array_agg(h.receipt_id ORDER BY h.received_at DESC) INTO visible
    FROM hookstride_data.list_testing_callback_receipts(w,p,100) AS h;
    IF visible IS DISTINCT FROM ARRAY[fresh,edge_live] THEN
        RAISE EXCEPTION 'history changed across reads';
    END IF;
    BEGIN
        PERFORM hookstride_data.prune_testing_callback_receipts(other_w,p,1);
        RAISE EXCEPTION 'foreign workspace sweep accepted';
    EXCEPTION WHEN SQLSTATE 'HSB02' THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.prune_testing_callback_receipts(w,p,251);
        RAISE EXCEPTION 'oversized batch accepted';
    EXCEPTION WHEN SQLSTATE '22023' THEN NULL;
    END;
    removed := hookstride_data.prune_testing_callback_receipts(w,p,1);
    IF removed <> 1
        OR EXISTS (SELECT 1 FROM hookstride_data.testing_callback_receipts WHERE id=old)
        OR NOT EXISTS (SELECT 1 FROM hookstride_data.testing_callback_receipts WHERE id=edge_expired) THEN
        RAISE EXCEPTION 'retention did not delete exactly the oldest expired row';
    END IF;
    UPDATE hookstride_data.projects SET active=false WHERE id=p;
    removed := hookstride_data.prune_testing_callback_receipts(w,p,1);
    IF removed <> 1
        OR EXISTS (SELECT 1 FROM hookstride_data.testing_callback_receipts WHERE id=edge_expired) THEN
        RAISE EXCEPTION '48h pruning must apply to inactive Testing projects';
    END IF;
    removed := hookstride_data.prune_testing_callback_receipts(w,p,1);
    IF removed <> 0
        OR (SELECT count(*) FROM hookstride_data.testing_callback_receipts WHERE project_id=p) <> 2
        OR NOT EXISTS (SELECT 1 FROM hookstride_data.testing_callback_receipts WHERE id=other_old)
        OR (SELECT consumed FROM hookstride_data.testing_intake_grants WHERE workspace_id=w) <> 4
        OR (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=w) <> 2
        OR EXISTS (SELECT 1 FROM hookstride_data.events WHERE project_id=p) THEN
        RAISE EXCEPTION 'retention crossed the receipt/tenant or budget boundary';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_proc fn JOIN pg_namespace ns ON ns.oid=fn.pronamespace
        CROSS JOIN LATERAL aclexplode(coalesce(fn.proacl,acldefault('f',fn.proowner))) acl
        WHERE ns.nspname='hookstride_data' AND fn.proname IN
            ('list_testing_callback_receipts','prune_testing_callback_receipts')
            AND acl.grantee=0 AND acl.privilege_type='EXECUTE'
    ) THEN
        RAISE EXCEPTION 'retention function would be executable by PUBLIC';
    END IF;
END;
$fixture$;
