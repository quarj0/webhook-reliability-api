package main

import (
	"context"
	"errors"
)

// Detect the exact schema/permission contract automatically at worker startup.
// No tenant setting or feature deployment flag can authorize a paid dispatch.
func (s postgresStore) customDispatchCapability(ctx context.Context) (bool, error) {
	var fundedTable, fundedView, gate, permitted, retention, guards, mixed bool
	err := s.db.QueryRow(ctx, `
		SELECT to_regclass('hookstride_data.custom_funded_events') IS NOT NULL,
		       to_regclass('hookstride_data.custom_funded_delivery_terms') IS NOT NULL,
		       to_regprocedure('hookstride_data.custom_dispatch_authorize(uuid,uuid,uuid,uuid)') IS NOT NULL,
		       CASE WHEN to_regprocedure('hookstride_data.custom_dispatch_authorize(uuid,uuid,uuid,uuid)') IS NULL
		            THEN false ELSE has_function_privilege(
		            to_regprocedure('hookstride_data.custom_dispatch_authorize(uuid,uuid,uuid,uuid)'), 'EXECUTE') END,
		       to_regprocedure('hookstride_data.custom_delivery_prune_contract()') IS NOT NULL,
		       (EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('hookstride_data.custom_dispatch_marks')
		        AND attname='prior_delivery_event_id' AND NOT attisdropped)),
		       (SELECT count(*)=2 FROM pg_trigger t WHERE t.tgenabled IN('O','A') AND
		         ((t.tgrelid=to_regclass('hookstride_data.events') AND t.tgname='custom_event_retention_guard') OR
		          (t.tgrelid=to_regclass('hookstride_data.delivery_attempts') AND t.tgname='custom_attempt_retention_guard')))
	`).Scan(&fundedTable, &fundedView, &gate, &permitted, &retention, &mixed, &guards)
	if err != nil {
		return false, err
	}
	if fundedTable != fundedView || fundedTable != gate || fundedTable != retention || fundedTable != guards || fundedTable != mixed || (fundedTable && !permitted) {
		return false, errors.New("incomplete Custom dispatch authority")
	}
	return fundedTable, nil
}

func (s postgresStore) authorizeCustomDispatch(ctx context.Context, project string, job deliveryJob) (bool, error) {
	var status string
	err := s.db.QueryRow(ctx, `
		SELECT hookstride_data.custom_dispatch_authorize($1::uuid,$2::uuid,$3::uuid,$4::uuid)
	`, project, job.destination, job.id, job.lease).Scan(&status)
	if err != nil {
		return false, err
	}
	switch status {
	case "legacy", "permitted":
		return true, nil
	case "rate_limited", "already_reserved":
		return false, nil
	default:
		return false, errors.New("unknown Custom dispatch authority receipt")
	}
}
