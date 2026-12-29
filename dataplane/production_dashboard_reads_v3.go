package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strings"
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
	var ready bool
	if err := tx.QueryRow(ctx, "SELECT hookstride_data.api_contract_ready_v3()").Scan(&ready); err != nil || !ready {
		return nil, errAuthorization
	}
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
		"SELECT hookstride_data.api_dashboard_read_receipt_v3($1,$2::uuid,$3,$4::jsonb) AND hookstride_data.api_contract_ready_v3()",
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
			if err != nil {
				return nil, 0, nil, err
			}
			var receipt struct {
				Authority json.RawMessage `json:"authority"`
				Retention int             `json:"entitlement_retention_days"`
			}
			if json.Unmarshal(data, &receipt) != nil {
				return nil, 0, nil, errAuthorization
			}
			if days == 30 {
				if receipt.Retention < 30 || len(receipt.Authority) == 0 || string(receipt.Authority) == "null" {
					return nil, 0, nil, errAuthorization
				}
				return data, receipt.Retention, receipt.Authority, nil
			}
			if receipt.Retention != 0 || string(receipt.Authority) != "null" {
				return nil, 0, nil, errAuthorization
			}
			return data, 0, nil, nil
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

type dashboardAllowanceScopeV3 struct {
	project, workspace, allocation, target, handoff, scopeHash string
	epoch                                                      int64
}

type dashboardAllowanceReceiptV3 struct {
	Project    string    `json:"project"`
	Workspace  string    `json:"workspace"`
	Allocation string    `json:"allocation"`
	Target     string    `json:"target"`
	Handoff    string    `json:"handoff"`
	Epoch      int64     `json:"epoch"`
	Allocated  int64     `json:"allocated"`
	Consumed   int64     `json:"consumed"`
	Month      string    `json:"month"`
	ExpiresAt  time.Time `json:"expires_at"`
	ObservedAt time.Time `json:"observed_at"`
	ScopeHash  string    `json:"scope_hash"`
}

func (s postgresStore) dashboardAllowanceV3(ctx context.Context, digest [32]byte,
	scope dashboardAllowanceScopeV3) (dashboardAllowanceReceiptV3, error) {
	for _, id := range []string{scope.project, scope.workspace, scope.allocation, scope.target, scope.handoff} {
		if !uuidPattern.MatchString(id) {
			return dashboardAllowanceReceiptV3{}, errAuthorization
		}
	}
	if hash, err := hex.DecodeString(scope.scopeHash); err != nil || len(hash) != 32 || scope.epoch <= 0 {
		return dashboardAllowanceReceiptV3{}, errAuthorization
	}
	read := func(ctx context.Context, tx pgx.Tx) (dashboardAllowanceReceiptV3, error) {
		var result dashboardAllowanceReceiptV3
		var ids []string
		err := tx.QueryRow(ctx, `
SELECT project,workspace,allocation,target,handoff,epoch,allocated,consumed,month,expires_at,observed_at,ids
FROM hookstride_data.api_workspace_allowance_v3($1,$2::uuid,$3::uuid,$4::uuid,$5,$6::uuid,$7::uuid)`,
			digest[:], scope.project, scope.workspace, scope.allocation, scope.epoch, scope.target, scope.handoff).
			Scan(&result.Project, &result.Workspace, &result.Allocation, &result.Target, &result.Handoff, &result.Epoch,
				&result.Allocated, &result.Consumed, &result.Month, &result.ExpiresAt, &result.ObservedAt, &ids)
		if err != nil {
			return dashboardAllowanceReceiptV3{}, err
		}
		sum := sha256.Sum256([]byte(strings.Join(ids, "\n")))
		result.ScopeHash = hex.EncodeToString(sum[:])
		if result.ScopeHash != scope.scopeHash || result.Project != scope.project || result.Workspace != scope.workspace ||
			result.Allocation != scope.allocation || result.Target != scope.target || result.Handoff != scope.handoff ||
			result.Epoch != scope.epoch || len(ids) < 1 || len(ids) > 200 ||
			result.Consumed < 0 || result.Consumed > result.Allocated {
			return dashboardAllowanceReceiptV3{}, errAuthorization
		}
		return result, nil
	}
	var receipt dashboardAllowanceReceiptV3
	raw, err := s.dashboardV3Read(ctx, digest, scope.project, 2*time.Second,
		func(ctx context.Context, tx pgx.Tx) (json.RawMessage, int, json.RawMessage, error) {
			first, err := read(ctx, tx)
			if err != nil {
				return nil, 0, nil, err
			}
			current, err := read(ctx, tx)
			if err != nil {
				return nil, 0, nil, err
			}
			if current.Allocated != first.Allocated || current.Month != first.Month ||
				!current.ExpiresAt.Equal(first.ExpiresAt) || current.Consumed < first.Consumed {
				return nil, 0, nil, errAuthorization
			}
			// Return a real transaction snapshot, never synthesize usage.
			data, err := json.Marshal(current)
			return data, 0, nil, err
		})
	if err != nil {
		return receipt, err
	}
	if err = json.Unmarshal(raw, &receipt); err != nil {
		return dashboardAllowanceReceiptV3{}, err
	}
	return receipt, nil
}

type dashboardSecurityPostureV3 struct {
	Project             string     `json:"project"`
	Environment         string     `json:"environment"`
	RuntimeVerification string     `json:"runtime_verification"`
	ObservedAt          *time.Time `json:"observed_at"`
}

func (s postgresStore) dashboardPostureV3(ctx context.Context, digest [32]byte, project, handoff string) (dashboardSecurityPostureV3, error) {
	if !uuidPattern.MatchString(handoff) {
		return dashboardSecurityPostureV3{}, errAuthorization
	}
	read := func(ctx context.Context, tx pgx.Tx) (dashboardSecurityPostureV3, error) {
		var result dashboardSecurityPostureV3
		err := tx.QueryRow(ctx, `SELECT project,environment,runtime_verification,observed_at
FROM hookstride_data.api_dashboard_security_posture_v3($1,$2::uuid,$3::uuid)`, digest[:], project, handoff).
			Scan(&result.Project, &result.Environment, &result.RuntimeVerification, &result.ObservedAt)
		if err != nil {
			return dashboardSecurityPostureV3{}, err
		}
		if result.Project != project || result.Environment != "production" ||
			(result.RuntimeVerification != "not_attested" && result.RuntimeVerification != "recent_worker_observation") ||
			(result.RuntimeVerification == "not_attested") != (result.ObservedAt == nil) {
			return dashboardSecurityPostureV3{}, errAuthorization
		}
		return result, nil
	}
	var result dashboardSecurityPostureV3
	raw, err := s.dashboardV3Read(ctx, digest, project, 2*time.Second,
		func(ctx context.Context, tx pgx.Tx) (json.RawMessage, int, json.RawMessage, error) {
			if _, err := read(ctx, tx); err != nil {
				return nil, 0, nil, err
			}
			current, err := read(ctx, tx)
			if err != nil {
				return nil, 0, nil, err
			}
			data, err := json.Marshal(current)
			return data, 0, nil, err
		})
	if err != nil {
		return result, err
	}
	if err = json.Unmarshal(raw, &result); err != nil {
		return dashboardSecurityPostureV3{}, err
	}
	return result, nil
}
