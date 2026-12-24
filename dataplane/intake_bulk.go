package main

import (
	"context"
	_ "embed"
	"errors"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

// Each statement authenticates and locks one routing configuration, reserves
// receipts, writes the events and outbox, and charges the project once.
// The optimized grouped SQL path admits HTTP only. Polling destinations use
// the separate transactional per-request path and stream publication lock.
// A short result (e.g. quota, duplicate receipt, or inactive configuration)
// rolls back the entire group before the existing per-request path adjudicates it.
//
//go:embed outbound_bulk.sql
var outboundBulkSQL string

//go:embed inbound_bulk.sql
var inboundBulkSQL string

//go:embed intake_bulk_tail.sql
var bulkTailSQL string

var outboundBulkStatement = outboundBulkSQL + bulkTailSQL
var inboundBulkStatement = inboundBulkSQL + bulkTailSQL

var errRetrySeparately = errors.New("intake group needs individual adjudication")

type bulkResult struct {
	id        string
	createdAt time.Time
}

func (s postgresStore) bulkIntake(ctx context.Context, statement string, count int, args ...any) ([]bulkResult, error) {
	tx, err := s.db.Begin(ctx)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	rows, err := tx.Query(ctx, statement, args...)
	if err != nil {
		return nil, err
	}
	result, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (bulkResult, error) {
		var record bulkResult
		err := row.Scan(&record.id, &record.createdAt)
		return record, err
	})
	if err != nil {
		var pgErr *pgconn.PgError
		if quotaFailure(err) || (errors.As(err, &pgErr) &&
			(strings.HasPrefix(pgErr.Code, "22") || pgErr.Code == "HSB11" || pgErr.Code == "HSB12")) {
			return nil, errRetrySeparately
		}
		return nil, err
	}
	if len(result) != count {
		return nil, errRetrySeparately
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return result, nil
}
