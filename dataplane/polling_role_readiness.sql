-- Dormant readiness for two separate execute-only polling authorities.
-- The deployment operator must install the preceding owner functions and this
-- file, grant exact wrappers to distinct existing logins, and run readiness
-- using those actual logins before enabling any route. No roles/grants here.
CREATE OR REPLACE FUNCTION hookstride_data.assert_polling_role_functions(expected_signatures text[])
RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    login_oid oid;
    owner_oid oid;
    signatures oid[];
BEGIN
    PERFORM hookstride_data.assert_polling_runtime_login();
    SELECT oid INTO login_oid FROM pg_roles WHERE rolname=session_user;
    SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
    SELECT array_agg(to_regprocedure(signature)::oid) INTO signatures
    FROM unnest(expected_signatures) AS declared(signature);
    IF login_oid IS NULL OR owner_oid IS NULL OR signatures IS NULL
        OR cardinality(signatures) <> cardinality(expected_signatures)
        OR array_position(signatures,NULL) IS NOT NULL
        OR NOT has_schema_privilege(login_oid,'hookstride_data','USAGE')
        OR has_schema_privilege(login_oid,'hookstride_data','USAGE WITH GRANT OPTION')
        OR EXISTS (
            SELECT 1 FROM unnest(signatures) AS expected(fn)
            JOIN pg_proc p ON p.oid=expected.fn
            WHERE NOT p.prosecdef OR p.proowner<>owner_oid
              OR NOT COALESCE(p.proconfig @> ARRAY['search_path=pg_catalog'],false)
              OR NOT has_function_privilege(login_oid,p.oid,'EXECUTE')
              OR has_function_privilege(login_oid,p.oid,'EXECUTE WITH GRANT OPTION')
              OR EXISTS(SELECT 1 FROM aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a
                        WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
        )
        OR EXISTS (
            SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname='hookstride_data' AND p.prosecdef
                AND has_function_privilege(login_oid,p.oid,'EXECUTE')
                AND NOT(p.oid=ANY(signatures))
        )
    THEN
        RAISE insufficient_privilege USING MESSAGE='Polling database authority unavailable';
    END IF;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.assert_polling_role_functions(text[]) FROM PUBLIC;

-- Written only by the reviewed transport/retention installer. A heartbeat
-- or a renamed constraint alone cannot establish a production transport receipt.
CREATE TABLE IF NOT EXISTS hookstride_data.polling_transport_install_receipt(
    target_id uuid PRIMARY KEY,
    protocol text NOT NULL CHECK(protocol='lease_v1'),
    retention_digest bytea NOT NULL CHECK(octet_length(retention_digest)=32),
    installed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON TABLE hookstride_data.polling_transport_install_receipt FROM PUBLIC;

-- The physical queue/transport split must exist before any production
-- polling operation is considered live. A prepared runtime can attest
-- before this owner-reviewed constraint transition without serving traffic.
CREATE OR REPLACE FUNCTION hookstride_data.polling_transport_schema_ready()
RETURNS boolean LANGUAGE sql STABLE SET search_path TO pg_catalog AS $function$
    SELECT (current_database()<>'hookstride' OR EXISTS (
        SELECT FROM hookstride_data.polling_transport_install_receipt r
        JOIN hookstride_data.workspace_escrow_authority w ON w.singleton AND w.id=r.target_id
        WHERE r.protocol='lease_v1'
          AND r.retention_digest=sha256(convert_to(pg_get_functiondef(to_regprocedure(
              'hookstride_data.prune_commissioned_history(uuid)'
          )), 'UTF8'))))
      AND NOT EXISTS(SELECT FROM pg_constraint
           WHERE conrelid=to_regclass('hookstride_data.destinations')
             AND conname='go_destination_http_transport_only')
      AND EXISTS(SELECT FROM pg_constraint
           WHERE conrelid=to_regclass('hookstride_data.destinations')
             AND conname='go_destination_transport_valid' AND convalidated AND contype='c')
      AND NOT EXISTS (
          SELECT FROM (VALUES
              ('destinations','destination_transport_identity_guard','guard_destination_transport_identity()'),
              ('polling_items','polling_item_owner_guard','guard_polling_item_owner()'),
              ('polling_group_leases','polling_group_lease_identity_guard','guard_polling_group_lease_identity()'),
              ('delivery_outbox','http_outbox_transport_guard','guard_http_outbox_transport()'),
              ('destination_delivery','http_delivery_config_transport_guard','guard_http_delivery_config_transport()')
          ) AS required(relation, trigger_name, function_name)
          WHERE NOT EXISTS(SELECT FROM pg_trigger t
              WHERE t.tgrelid=to_regclass('hookstride_data.'||required.relation)
                AND t.tgname=required.trigger_name AND t.tgenabled IN ('O','A')
                AND t.tgfoid=to_regprocedure('hookstride_data.'||required.function_name)
                AND (required.relation<>'polling_items' OR (
                    SELECT attnum FROM pg_attribute
                    WHERE attrelid=t.tgrelid AND attname='position' AND NOT attisdropped
                )=ANY(t.tgattr::smallint[])))
      )
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_transport_schema_ready() FROM PUBLIC;

-- Stable fresh receipt is written only by the actual validated runtime login.
CREATE TABLE IF NOT EXISTS hookstride_data.polling_runtime_receipts(
    target_id uuid NOT NULL,
    login_oid oid NOT NULL,
    expires_at timestamptz NOT NULL CHECK(isfinite(expires_at)),
    protocol text NOT NULL DEFAULT 'cursor_v1' CHECK(protocol IN ('cursor_v1','lease_v1')),
    PRIMARY KEY(target_id,login_oid)
);
ALTER TABLE hookstride_data.polling_runtime_receipts ADD COLUMN IF NOT EXISTS
    protocol text NOT NULL DEFAULT 'cursor_v1' CHECK(protocol IN ('cursor_v1','lease_v1'));
REVOKE ALL ON TABLE hookstride_data.polling_runtime_receipts FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.polling_runtime_ready(expected_target uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM hookstride_data.assert_polling_role_functions(ARRAY[
        'hookstride_data.polling_runtime_ready(uuid)',
        'hookstride_data.poll_runtime_batch(bytea,uuid,uuid,uuid,integer,integer)',
        'hookstride_data.poll_runtime_ack(bytea,uuid,uuid,uuid,bigint)'
    ]);
    IF expected_target IS NULL OR NOT EXISTS (
        SELECT FROM hookstride_data.workspace_escrow_authority WHERE singleton AND id=expected_target
    ) THEN
        RETURN false;
    END IF;
    INSERT INTO hookstride_data.polling_runtime_receipts(target_id,login_oid,expires_at,protocol)
    VALUES(expected_target,session_user::regrole::oid,clock_timestamp()+interval '90 seconds','cursor_v1')
    ON CONFLICT(target_id,login_oid) DO UPDATE SET expires_at=EXCLUDED.expires_at,protocol=EXCLUDED.protocol;
    RETURN true;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_runtime_ready(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.polling_control_ready(expected_target uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    IF current_database()='hookstride' AND session_user<>'hookstride_go_polling_control' THEN
        RETURN false;
    END IF;
    PERFORM hookstride_data.assert_polling_role_functions(ARRAY[
        'hookstride_data.polling_control_ready(uuid)',
        'hookstride_data.polling_project_capability(uuid,uuid,uuid,uuid)',
        'hookstride_data.polling_control_inventory(uuid,uuid)',
        'hookstride_data.polling_control_create_group(uuid,uuid,text,integer)',
        'hookstride_data.polling_control_delete_group(uuid,uuid,uuid,text)',
        'hookstride_data.polling_control_list_credentials(uuid,uuid,uuid,uuid,integer)',
        'hookstride_data.polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz)',
        'hookstride_data.polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz)',
        'hookstride_data.polling_control_revoke(uuid,uuid,uuid,uuid)'
    ]);
    RETURN expected_target IS NOT NULL AND EXISTS (
        SELECT 1 FROM hookstride_data.workspace_escrow_authority
        WHERE singleton AND id=expected_target
    );
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_control_ready(uuid) FROM PUBLIC;
