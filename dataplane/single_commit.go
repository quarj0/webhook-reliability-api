package main

import (
	"context"
	_ "embed"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

//go:embed single_commit.sql
var singleCommitSQL string

const singleStatement = `SELECT * FROM hookstride_data.accept_single_event($1,$2,$3,$4,$5,$6)`

type intakeRow struct {
	project     *string
	destination bool
	eventID     *string
	createdAt   time.Time
}

func singleArgs(key [32]byte, input acceptance) []any {
	item := input.Deliveries[0]
	return []any{key[:], item.Endpoint, input.Key, input.Fingerprint[:], item.Type, item.Payload}
}

func (r *intakeRow) scan(row pgx.Row) error {
	return row.Scan(&r.project, &r.destination, &r.eventID, &r.createdAt)
}

func quotaFailure(err error) bool {
	var pgErr *pgconn.PgError
	return errors.As(err, &pgErr) && pgErr.Code == "HS429"
}

func (s postgresStore) acceptOne(ctx context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	var r intakeRow
	err := r.scan(s.db.QueryRow(ctx, singleStatement, singleArgs(key, input)...))
	if quotaFailure(err) {
		return nil, false, errQuota
	}
	if err != nil {
		return nil, false, err
	}
	return s.singleResult(ctx, key, input, r)
}

func (s postgresStore) singleResult(ctx context.Context, key [32]byte, input acceptance, r intakeRow) ([]event, bool, error) {
	item := input.Deliveries[0]
	if r.project == nil {
		return nil, false, errAuthorization
	}
	if r.eventID == nil {
		if input.Key == "" {
			return nil, false, errDestination
		}
		prior, err := readReceipt(ctx, s.db, *r.project, input)
		if errors.Is(err, pgx.ErrNoRows) && !r.destination {
			return nil, false, errDestination
		}
		if err != nil {
			return nil, false, err
		}
		prior[0].detail, err = queryEventDetail(ctx, s.db, key, prior[0].ID)
		if err != nil && !errors.Is(err, errNotFound) {
			return nil, false, err
		}
		return prior, true, nil
	}
	result := event{ID: *r.eventID, Endpoint: item.Endpoint, Type: item.Type, Status: "pending",
		createdAt: r.createdAt, payload: item.Payload}
	return []event{result}, false, nil
}
