package main

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"
)

const maxCommissionedDiscoveryPage = 500

// discoverCommissionedDeliveryProjects is a read-only, bounded keyset scan of
// projects assigned to this worker login and its pinned deployment epoch.
// It does not claim jobs or grant authority. Callers must still use the
// transactional claim fence; a project can be revoked after this read.
// Deliberately not wired into startup until fleet commissioning is ready.
func (s postgresStore) discoverCommissionedDeliveryProjects(ctx context.Context, after string, limit int) ([]string, error) {
	if limit < 1 || limit > maxCommissionedDiscoveryPage || (after != "" && !uuidPattern.MatchString(after)) {
		return nil, errors.New("invalid commissioned delivery discovery page")
	}
	rows, err := s.db.Query(ctx, `
		SELECT p.id::text
		FROM hookstride_data.projects p
		WHERE (NULLIF($1, '')::uuid IS NULL OR p.id > NULLIF($1, '')::uuid)
		  AND p.active AND p.config_expires_at > statement_timestamp()
		  AND p.delivery_publisher_login IS NOT NULL
		  AND p.delivery_authority_epoch > 0
		  AND p.delivery_authority_epoch::text = current_setting('hookstride.delivery_epoch', true)
		  AND p.delivery_authority_login = session_user::regrole::oid
		  AND current_user = session_user
		ORDER BY p.id LIMIT $2`, after, limit)
	if err != nil {
		return nil, err
	}
	projects, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return nil, err
	}
	if len(projects) > 0 {
		if err := s.requireDeliveryAuthority(ctx, projects); err != nil {
			return nil, err
		}
	}
	return projects, nil
}
