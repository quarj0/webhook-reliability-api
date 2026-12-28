CREATE OR REPLACE FUNCTION hookstride_data.accept_single_event(bytea, text, text, bytea, text, jsonb)
RETURNS TABLE (accepted_project text, destination_active boolean, accepted_event text, accepted_at timestamptz)
LANGUAGE plpgsql SET search_path TO pg_catalog
AS $function$
DECLARE
    tenant uuid;
    destination uuid;
    selected_transport text;
    event_id uuid;
    allowance bigint;
    polling_epoch uuid;
BEGIN
    accepted_at := transaction_timestamp();
    SELECT p.id, p.monthly_limit,
           CASE WHEN p.environment='production' THEN p.polling_admission_epoch END INTO tenant, allowance,polling_epoch
    FROM hookstride_data.projects p JOIN hookstride_data.api_keys k ON k.project_id = p.id
    WHERE k.digest = $1 AND p.active AND k.revoked_at IS NULL
      AND hookstride_data.key_scope_allowed(k.scopes, 'events:write')
      AND (p.config_expires_at IS NULL OR p.config_expires_at > accepted_at)
      AND (k.expires_at IS NULL OR k.expires_at > accepted_at)
    FOR SHARE OF p, k;

    accepted_project := tenant::text;
    destination_active := false;
    IF tenant IS NOT NULL THEN
        SELECT d.id,d.transport INTO destination,selected_transport FROM hookstride_data.destinations d
        WHERE d.project_id = tenant AND d.id = $2::uuid AND d.active FOR SHARE;
        destination_active := FOUND AND (selected_transport='http' OR (selected_transport='polling' AND polling_epoch IS NOT NULL));
    END IF;
    IF NOT destination_active THEN
        RETURN NEXT;
        RETURN;
    END IF;

    event_id := gen_random_uuid();
    IF $3 <> '' THEN
        INSERT INTO hookstride_data.acceptance_receipts
            (project_id, scope, idempotency_key, fingerprint, result)
        VALUES (tenant, $2, $3, $4, jsonb_build_array(jsonb_build_object(
            'id', event_id, 'endpoint', destination, 'event_type', $5, 'status', 'pending'
        ))) ON CONFLICT DO NOTHING;
        IF NOT FOUND THEN
            RETURN NEXT;
            RETURN;
        END IF;
    END IF;

    INSERT INTO hookstride_data.events (id, project_id, destination_id, event_type, payload, idempotency_key)
    VALUES (event_id, tenant, destination, $5, $6, NULLIF($3, ''));
    IF selected_transport = 'http' THEN
        INSERT INTO hookstride_data.delivery_outbox (event_id, scope_project, scope_destination)
        VALUES (event_id, tenant, destination);
    ELSIF selected_transport = 'polling' THEN
        PERFORM hookstride_data.publish_polling_item(tenant, destination, event_id);
    ELSE
        RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'unsupported destination transport';
    END IF;

    INSERT INTO hookstride_data.monthly_usage (project_id, month, accepted)
    SELECT tenant, date_trunc('month', accepted_at AT TIME ZONE 'UTC')::date, 1
    WHERE allowance IS NULL OR allowance > 0
    ON CONFLICT (project_id, month) DO UPDATE SET accepted = monthly_usage.accepted + 1
    WHERE allowance IS NULL OR monthly_usage.accepted < allowance;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HS429', MESSAGE = 'monthly quota exceeded';
    END IF;
    accepted_event := event_id::text;
    RETURN NEXT;
END;
$function$;
