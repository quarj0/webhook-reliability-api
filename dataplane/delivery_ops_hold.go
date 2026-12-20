package main

import (
	"context"
	"errors"
)

func deliveryOpsHoldRequired(value string, commissioned, finalPermit bool) (bool, error) {
	switch value {
	case "", "0":
		return false, nil
	case "1":
		if commissioned && finalPermit {
			return true, nil
		}
		return false, errors.New("Ops hold worker requires pinned delivery authority and final dispatch permits")
	default:
		return false, errors.New("invalid Ops hold worker requirement")
	}
}

const opsHoldWorkerPreflightSQL = `
	SELECT
		current_user = session_user
		AND current_setting('hookstride.delivery_epoch', true) ~ '^[1-9][0-9]*$'
		AND current_setting('transaction_isolation') = 'read committed'
		AND current_setting('session_replication_role') = 'origin'
		AND to_regclass('hookstride_data.ops_delivery_hold_projection') IS NOT NULL
		AND to_regclass('hookstride_data.ops_destination_hold_projection') IS NOT NULL
		AND COALESCE(has_function_privilege(session_user,
			to_regprocedure('hookstride_data.destination_ops_pause_allows_candidate(uuid,uuid)'), 'EXECUTE'), false)
		AND NOT EXISTS (
			SELECT FROM (VALUES
				('hookstride_data.delivery_outbox'::regclass, 'ops_hold_destination_outbox', 19,
				 ARRAY['lease_token', 'scope_destination', 'scope_project']::text[]),
				('hookstride_data.destination_permits'::regclass, 'ops_hold_destination_permit', 23,
				 ARRAY['lease_token']::text[])
			) AS expected(relation, name, flags, columns)
			WHERE NOT EXISTS (
				SELECT FROM pg_trigger t
				JOIN pg_proc f ON f.oid = t.tgfoid
				WHERE t.tgrelid = expected.relation AND t.tgname = expected.name
				  AND t.tgtype = expected.flags AND t.tgenabled IN ('O','A')
				  AND (SELECT array_agg(a.attname::text ORDER BY a.attname::text)
				       FROM pg_attribute a WHERE a.attrelid = t.tgrelid
				         AND a.attnum = ANY(t.tgattr::smallint[]) AND NOT a.attisdropped) = expected.columns
				  AND f.oid = to_regprocedure('hookstride_data.guard_ops_destination_hold_acquisition()')
				  AND f.prosecdef
			)
		)
		AND NOT EXISTS (
			SELECT FROM (VALUES
				('hookstride_data.delivery_outbox'::regclass, 'ops_hold_outbox_acquisition', 19),
				('hookstride_data.destination_permits'::regclass, 'ops_hold_permit_acquisition', 23)
			) AS expected(relation, name, flags)
			WHERE NOT EXISTS (
				SELECT FROM pg_trigger t
				JOIN pg_attribute a ON a.attrelid = t.tgrelid AND a.attname = 'lease_token' AND NOT a.attisdropped
				JOIN pg_proc f ON f.oid = t.tgfoid
				WHERE t.tgrelid = expected.relation AND t.tgname = expected.name
				  AND t.tgtype = expected.flags AND t.tgenabled IN ('O','A')
				  AND t.tgattr::text = a.attnum::text
				  AND f.oid = to_regprocedure('hookstride_data.guard_ops_hold_delivery_acquisition()')
				  AND f.prosecdef
			)
		)`

// Startup-only evidence for this process, never a fleet acknowledgement.
// This is deliberately additional to the existing authority preflight.
func (s postgresStore) requireOpsHoldWorkerSchema(ctx context.Context) error {
	var ready bool
	if err := s.db.QueryRow(ctx, opsHoldWorkerPreflightSQL).Scan(&ready); err != nil || !ready {
		return errors.New("Ops hold acquisition guards or pinned worker session unavailable")
	}
	return nil
}
