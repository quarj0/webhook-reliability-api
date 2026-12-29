package main

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// Dormant restricted read adapter. No production route or startup grant is
// bound to these methods until the exact complete role inventory is approved.
const dashboardV3MaxBytes = 2 * 1024 * 1024

var errDashboardV3Capacity = errors.New("dashboard window exceeds bounded exact aggregation")

type dashboardV3Query func(context.Context, pgx.Tx) (json.RawMessage, int, json.RawMessage, error)

func (s postgresStore) dashboardV3Read(ctx context.Context, digest [32]byte, project string,
	timeout time.Duration, query dashboardV3Query) (json.RawMessage, error) {
	if !uuidPattern.MatchString(project) {
		return nil, errAuthorization
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{AccessMode: pgx.ReadOnly})
	if err != nil {
		return nil, err
	}
	defer func() {
		cleanup, stop := context.WithTimeout(context.Background(), time.Second)
		defer stop()
		_ = tx.Rollback(cleanup)
	}()
	// A separate statement in READ COMMITTED rechecks the original digest,
	// project and authority after the read. No underlying table privilege.
	data, retention, authority, err := query(ctx, tx)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, errAuthorization
	}
	if err != nil {
		return nil, err
	}
	if len(data) == 0 || len(data) > dashboardV3MaxBytes || !json.Valid(data) {
		return nil, errors.New("invalid bounded dashboard response")
	}
	var current bool
	var entitlement any
	if len(authority) > 0 {
		if !json.Valid(authority) || len(authority) > 2048 {
			return nil, errors.New("invalid dashboard authority receipt")
		}
		entitlement = authority
	}
	if err := tx.QueryRow(ctx,
		"SELECT hookstride_data.api_dashboard_read_receipt_v3($1,$2::uuid,$3,$4::jsonb)",
		digest[:], project, retention, entitlement,
	).Scan(&current); err != nil {
		return nil, err
	}
	if !current {
		return nil, errAuthorization
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return data, nil
}

func (s postgresStore) dashboardDLQV3(ctx context.Context, digest [32]byte, project string,
	limit int, offset int64) (eventListPage, error) {
	if limit < 1 || limit > 100 || offset < 0 || offset > 1000000 {
		return eventListPage{}, errAuthorization
	}
	var page eventListPage
	raw, err := s.dashboardV3Read(ctx, digest, project, 2*time.Second,
		func(ctx context.Context, tx pgx.Tx) (json.RawMessage, int, json.RawMessage, error) {
			var total int64
			var items json.RawMessage
			err := tx.QueryRow(ctx, `
SELECT total,results FROM hookstride_data.api_actionable_dead_letters_v3($1,$2::uuid,$3,$4)`,
				digest[:], project, limit, offset).Scan(&total, &items)
			if err != nil {
				return nil, 0, nil, err
			}
			data, err := json.Marshal(eventListPage{Count: total, Results: items})
			return data, 0, nil, err
		})
	if err != nil {
		return page, err
	}
	if err := json.Unmarshal(raw, &page); err != nil {
		return eventListPage{}, err
	}
	return page, nil
}

func (s postgresStore) dashboardMetricsV3(ctx context.Context, digest [32]byte, project string,
	days int) (json.RawMessage, error) {
	if days != 1 && days != 7 && days != 30 {
		return nil, errAuthorization
	}
	return s.dashboardV3Read(ctx, digest, project, 2*time.Second,
		func(ctx context.Context, tx pgx.Tx) (json.RawMessage, int, json.RawMessage, error) {
			var data json.RawMessage
			err := tx.QueryRow(ctx, `
SELECT to_jsonb(s) FROM hookstride_data.api_dashboard_metrics_v3($1,$2::uuid,$3) s`,
				digest[:], project, days).Scan(&data)
			return data, 0, nil, err
		})
}

func (s postgresStore) dashboardAnalyticsV3(ctx context.Context, digest [32]byte, project, window string) (json.RawMessage, error) {
	return s.dashboardV3Read(ctx, digest, project, 18*time.Second,
		func(ctx context.Context, tx pgx.Tx) (json.RawMessage, int, json.RawMessage, error) {
			for _, statement := range []string{
				"SET LOCAL statement_timeout='15000ms'", "SET LOCAL TimeZone='UTC'", "SET LOCAL work_mem='16MB'",
			} {
				if _, err := tx.Exec(ctx, statement); err != nil {
					return nil, 0, nil, err
				}
			}
			var data, authority json.RawMessage
			var invalid bool
			if err := tx.QueryRow(ctx, `
SELECT snapshot,invalid_state,authority FROM hookstride_data.api_advanced_analytics_v3($1,$2::uuid,$3)`,
				digest[:], project, window).Scan(&data, &invalid, &authority); err != nil {
				return nil, 0, nil, err
			}
			if invalid {
				return nil, 0, nil, errors.New("unrecognized retained event state")
			}
			if data == nil {
				return nil, 0, nil, errDashboardV3Capacity
			}
			var receipt struct {
				Project     string `json:"project"`
				Environment string `json:"environment"`
				Window      string `json:"window"`
				Coverage    struct {
					RetentionDays int `json:"retention_days"`
				} `json:"coverage"`
			}
			if len(data) > dashboardV3MaxBytes || json.Unmarshal(data, &receipt) != nil ||
				receipt.Project != project || receipt.Environment != "production" ||
				receipt.Window != window || receipt.Coverage.RetentionDays < 1 || receipt.Coverage.RetentionDays > 366 {
				return nil, 0, nil, errors.New("invalid restricted analytics receipt")
			}
			return data, receipt.Coverage.RetentionDays, authority, nil
		})
}
