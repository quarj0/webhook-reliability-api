package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// Fixed UTC minute, one row per project. Every authenticated request costs
// one admission unit, independently of durable event allowance accounting.
func (s postgresStore) takeProjectRequest(ctx context.Context, project string, limit int) (bool, error) {
	var accepted int
	err := s.db.QueryRow(ctx, `
		INSERT INTO hookstride_data.project_request_windows(project_id, window_start, requests)
		VALUES ($1::uuid, date_trunc('minute', statement_timestamp()), 1)
		ON CONFLICT (project_id) DO UPDATE SET
		  window_start = GREATEST(project_request_windows.window_start, excluded.window_start),
		  requests = CASE WHEN excluded.window_start > project_request_windows.window_start
		                  THEN 1 ELSE project_request_windows.requests+1 END
		WHERE excluded.window_start > project_request_windows.window_start
		   OR project_request_windows.requests < $2
		RETURNING requests`, project, limit).Scan(&accepted)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	return err == nil, err
}

// takeProjectToken implements GCRA (a token-bucket equivalent) using an
// authoritative database timestamp and one bounded row per project.
// A late statement cannot move the virtual clock backwards.
func (s postgresStore) takeProjectToken(ctx context.Context, project string, spacing time.Duration, burst int) (bool, error) {
	if spacing <= 0 || burst < 1 || burst > 10000 {
		return false, errors.New("invalid project rate configuration")
	}
	var next time.Time
	err := s.db.QueryRow(ctx, `
		INSERT INTO hookstride_data.project_request_buckets(project_id, next_at)
		VALUES ($1::uuid, statement_timestamp()+$2::interval)
		ON CONFLICT (project_id) DO UPDATE SET
		    next_at = GREATEST(project_request_buckets.next_at, excluded.next_at-$2::interval)+$2::interval
		WHERE project_request_buckets.next_at <= excluded.next_at-$2::interval+($3::integer-1)*$2::interval
		RETURNING next_at`, project, spacing, burst).Scan(&next)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	return err == nil, err
}
