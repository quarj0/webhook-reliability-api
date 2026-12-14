package main

import (
	"context"
	"errors"
	"strconv"
)

// A deployment pins one epoch across its selected projects. Never discover the
// latest epoch on reconnect: an old process could rejoin after a rollback.
func deliveryWorkerEpoch(required, value string) (string, error) {
	if (required == "" || required == "0") && value == "" {
		return "", nil
	}
	n, err := strconv.ParseInt(value, 10, 64)
	if required != "1" || err != nil || n < 1 || strconv.FormatInt(n, 10) != value {
		return "", errors.New("invalid delivery authority setting or missing positive epoch")
	}
	return value, nil
}

// Startup preflight only. PostgreSQL must independently fence every mutation,
// including those made by binaries which predate this check.
func (s postgresStore) requireDeliveryAuthority(ctx context.Context, projects []string) error {
	return s.checkDeliveryAuthority(ctx, projects, false)
}

// Empty fleet startup still verifies the database guards and restricted login.
func (s postgresStore) checkDeliveryAuthority(ctx context.Context, projects []string, allowEmpty bool) error {
	if projects == nil {
		projects = []string{}
	}
	var ready bool
	err := s.db.QueryRow(ctx, `
		SELECT current_user = session_user
		AND current_setting('hookstride.delivery_epoch', true) ~ '^[1-9][0-9]*, 'hookstride_data.prune_commissioned_history(uuid)', 'EXECUTE')
		AND current_setting('session_replication_role') = 'origin'
		AND EXISTS (
			SELECT FROM pg_roles WHERE rolname=session_user
			AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)
		)
		AND (SELECT count(*) FROM hookstride_data.projects
			WHERE id = ANY($1::text[]::uuid[]) AND active
			AND delivery_publisher_login IS NOT NULL AND delivery_authority_epoch > 0
			AND delivery_authority_epoch::text = current_setting('hookstride.delivery_epoch', true)
			AND config_expires_at > statement_timestamp()
			AND delivery_authority_login = session_user::regrole::oid) = cardinality($1::text[])
		AND NOT EXISTS (
			SELECT FROM (VALUES
				('hookstride_data.recovery_notice_sequences'::regclass, 'recovery_notice_sequences_delivery_login', 23),
				('hookstride_data.recovery_notices'::regclass, 'recovery_notices_delivery_login', 7),
				('hookstride_data.destination_circuits'::regclass, 'circuits_delivery_login', 31),
				('hookstride_data.destination_dispatch_limits'::regclass, 'dispatch_limits_delivery_login', 31),
				('hookstride_data.destination_permits'::regclass, 'permits_delivery_login', 31),
				('hookstride_data.destination_delivery'::regclass, 'destination_publisher_login', 31),
				('hookstride_data.delivery_outbox'::regclass, 'outbox_delivery_claim_login', 31),
				('hookstride_data.events'::regclass, 'event_delivery_login', 27),
				('hookstride_data.delivery_attempts'::regclass, 'attempt_delivery_login', 7),
				('hookstride_data.projects'::regclass, 'projects_delivery_authority_guard', 19)
			) AS guard(rel, name, flags)
			WHERE NOT EXISTS (
				SELECT FROM pg_trigger t WHERE t.tgrelid=guard.rel AND t.tgname=guard.name
				AND t.tgtype=guard.flags AND t.tgenabled IN ('O','A')
				AND t.tgfoid = CASE WHEN guard.rel='hookstride_data.projects'::regclass
					THEN 'hookstride_data.check_delivery_authority_change()'::regprocedure
					ELSE 'hookstride_data.check_delivery_claim_login()'::regprocedure END
			)
		)`, projects).Scan(&ready)
	if err != nil || !ready || (!allowEmpty && len(projects) == 0) {
		return errors.New("delivery authority unavailable for selected projects")
	}
	return nil
}

		AND has_function_privilege(session_user, 'hookstride_data.prune_commissioned_history(uuid)', 'EXECUTE')
		AND current_setting('session_replication_role') = 'origin'
		AND EXISTS (
			SELECT FROM pg_roles WHERE rolname=session_user
			AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)
		)
		AND (SELECT count(*) FROM hookstride_data.projects
			WHERE id = ANY($1::text[]::uuid[]) AND active
			AND delivery_publisher_login IS NOT NULL AND delivery_authority_epoch > 0
			AND delivery_authority_epoch::text = current_setting('hookstride.delivery_epoch', true)
			AND config_expires_at > statement_timestamp()
			AND delivery_authority_login = session_user::regrole::oid) = cardinality($1::text[])
		AND NOT EXISTS (
			SELECT FROM (VALUES
				('hookstride_data.recovery_notice_sequences'::regclass, 'recovery_notice_sequences_delivery_login', 23),
				('hookstride_data.recovery_notices'::regclass, 'recovery_notices_delivery_login', 7),
				('hookstride_data.destination_circuits'::regclass, 'circuits_delivery_login', 31),
				('hookstride_data.destination_dispatch_limits'::regclass, 'dispatch_limits_delivery_login', 31),
				('hookstride_data.destination_permits'::regclass, 'permits_delivery_login', 31),
				('hookstride_data.destination_delivery'::regclass, 'destination_publisher_login', 31),
				('hookstride_data.delivery_outbox'::regclass, 'outbox_delivery_claim_login', 31),
				('hookstride_data.events'::regclass, 'event_delivery_login', 27),
				('hookstride_data.delivery_attempts'::regclass, 'attempt_delivery_login', 7),
				('hookstride_data.projects'::regclass, 'projects_delivery_authority_guard', 19)
			) AS guard(rel, name, flags)
			WHERE NOT EXISTS (
				SELECT FROM pg_trigger t WHERE t.tgrelid=guard.rel AND t.tgname=guard.name
				AND t.tgtype=guard.flags AND t.tgenabled IN ('O','A')
				AND t.tgfoid = CASE WHEN guard.rel='hookstride_data.projects'::regclass
					THEN 'hookstride_data.check_delivery_authority_change()'::regprocedure
					ELSE 'hookstride_data.check_delivery_claim_login()'::regprocedure END
			)
		)`, projects).Scan(&ready)
	if err != nil || !ready || len(projects) == 0 {
		return errors.New("delivery authority unavailable for selected projects")
	}
	return nil
}
