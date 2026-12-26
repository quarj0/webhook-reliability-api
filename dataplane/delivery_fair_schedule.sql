-- Advisory scheduler cursors only. A scheduling offer never claims an event,
-- changes billing, or authorizes network traffic.
CREATE TABLE IF NOT EXISTS hookstride_data.delivery_fair_fleet_cursor(
    login_oid oid PRIMARY KEY,
    last_workspace uuid,
    last_unmapped_project uuid,
    prefer_unmapped boolean NOT NULL DEFAULT false
);
-- Also safe on an earlier additive scheduler schema.
ALTER TABLE hookstride_data.delivery_fair_fleet_cursor
    ADD COLUMN IF NOT EXISTS last_unmapped_project uuid,
    ADD COLUMN IF NOT EXISTS prefer_unmapped boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS hookstride_data.delivery_fair_workspace_cursor(
    login_oid oid NOT NULL,
    workspace_id uuid NOT NULL,
    last_project uuid NOT NULL REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    PRIMARY KEY(login_oid,workspace_id)
);
CREATE TABLE IF NOT EXISTS hookstride_data.delivery_fair_project_cursor(
    login_oid oid NOT NULL,
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    last_destination uuid NOT NULL,
    PRIMARY KEY(login_oid,project_id)
);
CREATE TABLE IF NOT EXISTS hookstride_data.delivery_fair_destination_lane(
    login_oid oid NOT NULL,
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    next_lane smallint NOT NULL CHECK(next_lane BETWEEN 0 AND 3),
    PRIMARY KEY(login_oid,project_id,destination_id),
    FOREIGN KEY(project_id,destination_id) REFERENCES hookstride_data.destinations(project_id,id) ON DELETE CASCADE
);
REVOKE ALL ON hookstride_data.delivery_fair_fleet_cursor, hookstride_data.delivery_fair_workspace_cursor,
    hookstride_data.delivery_fair_project_cursor, hookstride_data.delivery_fair_destination_lane FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.fair_delivery_destination(
    target_project uuid, after_destination uuid, avoid_open_circuits boolean
) RETURNS uuid LANGUAGE sql STABLE SET search_path TO pg_catalog AS $function$
    SELECT d.id FROM hookstride_data.destinations d
    JOIN hookstride_data.destination_delivery dm ON (dm.project_id,dm.destination_id)=(d.project_id,d.id)
    WHERE d.project_id=target_project AND (after_destination IS NULL OR d.id>after_destination)
      AND d.active AND d.transport='http' AND dm.expires_at>statement_timestamp()
      AND (NOT avoid_open_circuits OR NOT EXISTS (
          SELECT FROM hookstride_data.destination_circuits c
          WHERE (c.project_id,c.destination_id)=(d.project_id,d.id)
            AND (c.open_until>statement_timestamp() OR c.probe_until>statement_timestamp())
      ))
      AND EXISTS (SELECT FROM hookstride_data.delivery_outbox o
          WHERE (o.scope_project,o.scope_destination)=(d.project_id,d.id)
            AND o.available_at<=statement_timestamp())
    ORDER BY d.id LIMIT 1
$function$;
REVOKE ALL ON FUNCTION hookstride_data.fair_delivery_destination(uuid,uuid,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.fair_delivery_project(
    target_workspace uuid, after_project uuid, worker_login oid, pinned_epoch text, avoid_open_circuits boolean
) RETURNS uuid LANGUAGE plpgsql STABLE SET search_path TO pg_catalog AS $function$
BEGIN
    -- Fleet authority columns may be installed after the additive base schema.
    RETURN (SELECT p.id FROM hookstride_data.workspace_intake_projects w
    JOIN hookstride_data.projects p ON p.id=w.project_id
    WHERE w.workspace_id=target_workspace AND (after_project IS NULL OR p.id>after_project)
      AND p.active AND p.environment='production' AND p.config_expires_at>statement_timestamp()
      AND p.delivery_authority_epoch::text=pinned_epoch
      AND p.delivery_authority_login=worker_login AND p.delivery_publisher_login IS NOT NULL
      AND hookstride_data.fair_delivery_destination(p.id,NULL,avoid_open_circuits) IS NOT NULL
    ORDER BY p.id LIMIT 1);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.fair_delivery_project(uuid,uuid,oid,text,boolean) FROM PUBLIC;

-- A delivery-authorized project can predate workspace intake escrow. Keep it
-- serviceable without fabricating a workspace identity or granting namespace access.
CREATE OR REPLACE FUNCTION hookstride_data.fair_unmapped_delivery_project(
    after_project uuid, worker_login oid, pinned_epoch text, avoid_open_circuits boolean
) RETURNS uuid LANGUAGE plpgsql STABLE SET search_path TO pg_catalog AS $function$
BEGIN
    RETURN (SELECT p.id FROM hookstride_data.projects p
    WHERE (after_project IS NULL OR p.id>after_project)
      AND p.active AND p.environment='production' AND p.config_expires_at>statement_timestamp()
      AND p.delivery_authority_epoch::text=pinned_epoch
      AND p.delivery_authority_login=worker_login AND p.delivery_publisher_login IS NOT NULL
      AND NOT EXISTS (SELECT FROM hookstride_data.workspace_intake_projects w WHERE w.project_id=p.id)
      AND hookstride_data.fair_delivery_destination(p.id,NULL,avoid_open_circuits) IS NOT NULL
    ORDER BY p.id LIMIT 1);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.fair_unmapped_delivery_project(uuid,oid,text,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.next_fair_delivery_scope(
    target_database uuid, avoid_open_circuits boolean
) RETURNS TABLE(project_id uuid,destination_id uuid,prefer_recovery boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE
    worker_login oid;
    pinned_epoch text := current_setting('hookstride.delivery_epoch',true);
    last_workspace uuid;
    last_unmapped_project uuid;
    prefer_unmapped boolean;
    selected_unmapped boolean;
    next_workspace uuid;
    previous_project uuid;
    next_project uuid;
    previous_destination uuid;
    next_destination uuid;
    selected_lane smallint;
BEGIN
    SELECT oid INTO worker_login FROM pg_roles WHERE rolname=session_user AND rolcanlogin
        AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls);
    IF worker_login IS NULL OR COALESCE(pinned_epoch,'') !~ '^[1-9][0-9]*$'
       OR avoid_open_circuits IS NULL OR current_setting('role',true) IS DISTINCT FROM 'none'
       OR pg_has_role(session_user,current_user,'MEMBER')
       OR NOT EXISTS (SELECT FROM hookstride_data.workspace_escrow_authority
           WHERE singleton AND id=target_database) THEN
        RAISE insufficient_privilege USING MESSAGE='Fleet scheduler authority unavailable';
    END IF;

    -- A single short row lock serializes offers across replicas of this login.
    -- It is released before claim, permits, or network operations.
    INSERT INTO hookstride_data.delivery_fair_fleet_cursor(login_oid)
        VALUES(worker_login) ON CONFLICT DO NOTHING;
    SELECT f.last_workspace,f.last_unmapped_project,f.prefer_unmapped
        INTO last_workspace,last_unmapped_project,prefer_unmapped
        FROM hookstride_data.delivery_fair_fleet_cursor f WHERE f.login_oid=worker_login FOR UPDATE;
    -- Alternate between verified workspace rotation and a bounded project-only
    -- compatibility lane while both have due work. Borrow an idle lane. Mapping
    -- additions/deletions take effect on subsequent offers without worker restart.
    FOR lane_pass IN 1..2 LOOP
        selected_unmapped := (lane_pass=1 AND prefer_unmapped) OR (lane_pass=2 AND NOT prefer_unmapped);
        IF selected_unmapped THEN
            next_project := hookstride_data.fair_unmapped_delivery_project(
                last_unmapped_project,worker_login,pinned_epoch,avoid_open_circuits);
            IF next_project IS NULL AND last_unmapped_project IS NOT NULL THEN
                next_project := hookstride_data.fair_unmapped_delivery_project(
                    NULL,worker_login,pinned_epoch,avoid_open_circuits);
            END IF;
        ELSE
            FOR workspace_pass IN 1..2 LOOP
                SELECT w.workspace_id INTO next_workspace
                FROM hookstride_data.workspace_intake_projects w
                JOIN hookstride_data.projects p ON p.id=w.project_id
                WHERE (last_workspace IS NULL OR w.workspace_id>last_workspace)
                  AND p.active AND p.environment='production' AND p.config_expires_at>statement_timestamp()
                  AND p.delivery_authority_epoch::text=pinned_epoch
                  AND p.delivery_authority_login=worker_login AND p.delivery_publisher_login IS NOT NULL
                  AND hookstride_data.fair_delivery_destination(p.id,NULL,avoid_open_circuits) IS NOT NULL
                ORDER BY w.workspace_id,w.project_id LIMIT 1;
                EXIT WHEN next_workspace IS NOT NULL OR last_workspace IS NULL;
                last_workspace := NULL;
            END LOOP;
            IF next_workspace IS NOT NULL THEN
                SELECT c.last_project INTO previous_project FROM hookstride_data.delivery_fair_workspace_cursor c
                    WHERE c.login_oid=worker_login AND c.workspace_id=next_workspace;
                next_project := hookstride_data.fair_delivery_project(
                    next_workspace,previous_project,worker_login,pinned_epoch,avoid_open_circuits);
                IF next_project IS NULL AND previous_project IS NOT NULL THEN
                    next_project := hookstride_data.fair_delivery_project(
                        next_workspace,NULL,worker_login,pinned_epoch,avoid_open_circuits);
                END IF;
            END IF;
        END IF;
        EXIT WHEN next_project IS NOT NULL;
    END LOOP;
    IF next_project IS NULL THEN RETURN; END IF;
    SELECT c.last_destination INTO previous_destination FROM hookstride_data.delivery_fair_project_cursor c
        WHERE c.login_oid=worker_login AND c.project_id=next_project;
    next_destination := hookstride_data.fair_delivery_destination(
        next_project,previous_destination,avoid_open_circuits);
    IF next_destination IS NULL AND previous_destination IS NOT NULL THEN
        next_destination := hookstride_data.fair_delivery_destination(next_project,NULL,avoid_open_circuits);
    END IF;
    IF next_destination IS NULL THEN RETURN; END IF;

    IF selected_unmapped THEN
        UPDATE hookstride_data.delivery_fair_fleet_cursor f
            SET last_unmapped_project=next_project,prefer_unmapped=false WHERE f.login_oid=worker_login;
    ELSE
        UPDATE hookstride_data.delivery_fair_fleet_cursor f
            SET last_workspace=next_workspace,prefer_unmapped=true WHERE f.login_oid=worker_login;
        INSERT INTO hookstride_data.delivery_fair_workspace_cursor(login_oid,workspace_id,last_project)
            VALUES(worker_login,next_workspace,next_project)
            ON CONFLICT ON CONSTRAINT delivery_fair_workspace_cursor_pkey
            DO UPDATE SET last_project=EXCLUDED.last_project;
    END IF;
    INSERT INTO hookstride_data.delivery_fair_project_cursor(login_oid,project_id,last_destination)
        VALUES(worker_login,next_project,next_destination)
        ON CONFLICT ON CONSTRAINT delivery_fair_project_cursor_pkey
        DO UPDATE SET last_destination=EXCLUDED.last_destination;
    INSERT INTO hookstride_data.delivery_fair_destination_lane AS lane(login_oid,project_id,destination_id,next_lane)
        VALUES(worker_login,next_project,next_destination,1)
        ON CONFLICT ON CONSTRAINT delivery_fair_destination_lane_pkey
        DO UPDATE SET next_lane=(lane.next_lane+1)%4
        RETURNING lane.next_lane INTO selected_lane;
    RETURN QUERY SELECT next_project,next_destination,selected_lane=0;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.next_fair_delivery_scope(uuid,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.fair_delivery_scheduler_ready(target_database uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path TO pg_catalog AS $function$
    SELECT EXISTS (SELECT FROM hookstride_data.workspace_escrow_authority WHERE singleton AND id=target_database)
      AND COALESCE(current_setting('hookstride.delivery_epoch',true),'') ~ '^[1-9][0-9]*$'
      AND current_setting('role',true)='none'
      AND NOT pg_has_role(session_user,current_user,'MEMBER')
      AND has_function_privilege(session_user,'hookstride_data.next_fair_delivery_scope(uuid,boolean)','EXECUTE')
      AND (SELECT count(*)=4 FROM pg_index
          WHERE indexrelid IN (
              to_regclass('hookstride_data.workspace_intake_projects_workspace_order_idx'),
              to_regclass('hookstride_data.delivery_fair_authorized_project_idx'),
              to_regclass('hookstride_data.delivery_outbox_fresh_lane_idx'),
              to_regclass('hookstride_data.delivery_outbox_recovery_lane_idx')
          ) AND indisvalid AND indisready)
      AND EXISTS(SELECT FROM pg_roles WHERE rolname=session_user AND rolcanlogin
          AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls))
$function$;
REVOKE ALL ON FUNCTION hookstride_data.fair_delivery_scheduler_ready(uuid) FROM PUBLIC;
