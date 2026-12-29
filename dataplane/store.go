package main

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

var (
	errAuthorization = errors.New("invalid API key")
	errDestination   = errors.New("destination is unavailable")
	errConflict      = errors.New("idempotency key was used with different data")
	errQuota         = errors.New("monthly quota exceeded")
	errNotFound      = errors.New("event not found")
)

type delivery struct {
	Endpoint string          `json:"endpoint"`
	Type     string          `json:"event_type"`
	Payload  json.RawMessage `json:"payload"`
}

type event struct {
	ID                  string     `json:"id"`
	Endpoint            string     `json:"endpoint"`
	Type                string     `json:"event_type"`
	Status              string     `json:"status"`
	ReplayedFrom        *string    `json:"replayed_from,omitempty"`
	CreditHoldExpiresAt *time.Time `json:"credit_hold_expires_at,omitempty"`
	createdAt           time.Time
	payload             json.RawMessage
	detail              json.RawMessage
}

type acceptance struct {
	SourceID        string
	Scope           string
	Key             string
	Fingerprint     [32]byte
	Deliveries      []delivery
	// Internal numeric metadata only; dormant billing never changes acceptance.
	rawPayloadSizes map[string]rawPayloadMeasurement
	ReplayedFrom    string
	BulkReplay      bool
	DestinationTest bool
	WithDetail      bool
	// True only when this outbound client explicitly understands HTTP 202.
	AllowCreditHold bool
	// Non-nil only for the distinct private dashboard route; never decoded
	// from an ordinary public event acceptance request.
	DashboardReplay *dashboardReplayScope
	DashboardStudio *dashboardStudioScope
}

type postgresStore struct {
	db *pgxpool.Pool
}

func (s postgresStore) accept(ctx context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	if input.DestinationTest && (input.WithDetail || input.ReplayedFrom != "" ||
		input.BulkReplay || len(input.Deliveries) != 1) {
		return nil, false, errAuthorization
	}
	_, boundMTLS := boundMTLSFromContext(ctx)
	if input.DashboardReplay != nil && (boundMTLS || input.DestinationTest || input.ReplayedFrom == "" || input.Key == "" || len(input.Deliveries) != 0 || input.WithDetail) {
		return nil, false, errAuthorization
	}
	if input.DashboardStudio != nil && (boundMTLS || input.DashboardReplay != nil || input.DestinationTest ||
		input.ReplayedFrom != "" || input.BulkReplay || input.WithDetail || input.SourceID != "" ||
		len(input.Deliveries) != 1 || input.Deliveries[0].Endpoint != input.DashboardStudio.Destination ||
		input.Scope != input.DashboardStudio.Destination || input.Key == "") {
		return nil, false, errAuthorization
	}
	if !boundMTLS && input.WithDetail && input.ReplayedFrom == "" && len(input.Deliveries) == 1 {
		return s.acceptOne(ctx, key, input)
	}
	return s.acceptTransaction(ctx, key, input)
}

func (s postgresStore) acceptTransaction(ctx context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	_, boundMTLS := boundMTLSFromContext(ctx)
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return nil, false, err
	}
	var releaseHold func()
	defer func() {
		_ = tx.Rollback(ctx)
		if releaseHold != nil {
			releaseHold()
		}
	}()
	if err := verifyBoundMTLSMutation(ctx, tx, key); err != nil {
		return nil, false, err
	}

	var project string
	var limit *int64
	var canRead bool
	requiredScope := "events:write"
	if input.DestinationTest {
		requiredScope = admissionDestinationTestScope
	} else if input.ReplayedFrom != "" {
		requiredScope = "events:replay"
		if input.BulkReplay {
			requiredScope = admissionBulkReplayScope
		}
	}
	if input.DashboardReplay != nil {
		project, limit, err = lockedDashboardReplayScope(ctx, tx, key, *input.DashboardReplay, input.BulkReplay)
	} else if input.DashboardStudio != nil {
		project, limit, err = lockedDashboardStudioScope(ctx, tx, *input.DashboardStudio)
	} else {
		err = tx.QueryRow(ctx, `
		SELECT p.id::text, p.monthly_limit,
		       hookstride_data.key_scope_allowed(k.scopes, 'events:read')
		FROM hookstride_data.projects p JOIN hookstride_data.api_keys k ON k.project_id = p.id
		WHERE k.digest = $1 AND p.active AND k.revoked_at IS NULL
		  AND hookstride_data.key_scope_allowed(k.scopes, $2::text)
		  AND ($2::text <> 'destinations:test' OR k.scopes IS NOT NULL)
		  AND (p.config_expires_at IS NULL OR p.config_expires_at > transaction_timestamp())
		  AND (k.expires_at IS NULL OR k.expires_at > transaction_timestamp())
		FOR SHARE OF p, k`, key[:], requiredScope).Scan(&project, &limit, &canRead)
	}
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, false, errAuthorization
	}
	if err != nil {
		return nil, false, err
	}

	if boundMTLS {
		// A dedicated mTLS credential authorizes event creation only.
		canRead = false
	}
	if input.Key != "" {
		prior, err := reserveReceipt(ctx, tx, project, input)
		if err != nil {
			return nil, false, err
		}
		if prior != nil {
			if input.WithDetail && canRead {
				prior[0].detail, err = queryEventDetail(ctx, tx, key, prior[0].ID)
				if err != nil && !errors.Is(err, errNotFound) {
					return nil, false, err
				}
			}
			return prior, true, tx.Commit(ctx)
		}
	}

	items := input.Deliveries
	if input.ReplayedFrom != "" {
		source, err := readReplaySource(ctx, tx, project, input.ReplayedFrom, input.DashboardReplay != nil && input.BulkReplay)
		if err != nil {
			return nil, false, err
		}
		items = []delivery{source}
		input.rawPayloadSizes = measureOutboundPayloads(items, rawGeneratedReplay)
	}

	endpoints := make([]string, len(items))
	for i, item := range items {
		endpoints[i] = item.Endpoint
	}
	// Hold destination state stable during acceptance, with a deterministic lock order.
	rows, err := tx.Query(ctx, `
		SELECT id::text FROM hookstride_data.destinations
		WHERE project_id = $1::uuid AND id = ANY($2::text[]::uuid[]) AND active
		ORDER BY id FOR SHARE`, project, endpoints)
	if err != nil {
		return nil, false, err
	}
	destinations, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return nil, false, err
	}
	if len(destinations) != len(endpoints) {
		return nil, false, errDestination
	}

	// Replay permission does not authorize reading the original payload.
	if input.ReplayedFrom != "" && !canRead {
		input.WithDetail = false
	}
	// Preserve the existing all-or-nothing funded transaction. A nested
	// transaction makes only quota exhaustion eligible for a durable hold;
	// no event, receipt result, polling item or outbox from the failed funded
	// attempt survives the rollback.
	funded, err := tx.Begin(ctx)
	if err != nil {
		return nil, false, err
	}
	accepted, err := writeOutbox(ctx, funded, project, items, input)
	if err == nil && input.Key != "" {
		err = saveReceipt(ctx, funded, project, input, accepted)
	}
	if err == nil {
		err = chargeQuota(ctx, funded, project, limit, int64(len(items)))
	}
	if err == nil {
		if err = funded.Commit(ctx); err != nil {
			return nil, false, err
		}
		return accepted, false, tx.Commit(ctx)
	}
	if rollbackErr := funded.Rollback(ctx); rollbackErr != nil {
		return nil, false, rollbackErr
	}
	if !errors.Is(err, errQuota) || !input.AllowCreditHold || input.ReplayedFrom != "" || input.DestinationTest || input.DashboardReplay != nil || input.DashboardStudio != nil {
		return nil, false, err
	}
	// Do not queue a hold while retaining a shared writer connection.
	releaseHold = s.tryCreditHoldLane()
	if releaseHold == nil {
		return nil, false, errCreditHoldBusy
	}
	accepted, err = holdOutbound(ctx, tx, project, items, input)
	if err != nil {
		return nil, false, err
	}
	return accepted, false, tx.Commit(ctx)
}
