package main

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

// This adapter is deliberately not selected by the normal API constructor.
// The restricted SQL function and exact runtime pin must be commissioned
// together with all remaining routes before versioned checkout can open.
type eventPlanOutboundStore struct {
	postgresStore
}

// Only the isolated versioned adapter requests the original transient bytes.
func (eventPlanOutboundStore) requiresVersionedRawEvidence() {}

func (s eventPlanOutboundStore) accept(ctx context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	if _, bound := boundMTLSFromContext(ctx); bound || input.ReplayedFrom != "" ||
		input.BulkReplay || input.DashboardReplay != nil || input.DestinationTest ||
		input.SourceID != "" {
		return nil, false, errors.New("versioned outbound scope unavailable")
	}
	if len(input.Deliveries) == 0 || len(input.Deliveries) > maxFanout ||
		len(input.rawWirePayloads) != len(input.Deliveries) ||
		len(input.rawPayloadSizes) != len(input.Deliveries) {
		return nil, false, errors.New("versioned raw evidence unavailable")
	}
	for _, item := range input.Deliveries {
		raw, found := input.rawWirePayloads[item.Endpoint]
		measurement, measured := input.rawPayloadSizes[item.Endpoint]
		_, eligible := measurement.proposedPayloadUnits()
		if !found || !measured || measurement.origin != rawOutboundJSON ||
			!eligible || measurement.bytes != len(raw) {
			if found && len(raw) > maxPayload {
				return nil, false, &pgconn.PgError{Code: "22023", Message: "invalid measured event payload"}
			}
			return nil, false, errors.New("versioned raw evidence unavailable")
		}
	}
	canonical, err := json.Marshal(input.Deliveries)
	if err != nil {
		return nil, false, err
	}
	raw, err := json.Marshal(input.rawWirePayloads)
	if err != nil {
		return nil, false, err
	}
	var result []byte
	var duplicate bool
	var acceptedAt time.Time
	// Exactly one restricted server statement; an uncertain transport failure
	// is not retried. The existing stable receipt reconciles subsequent sends.
	err = s.db.QueryRow(ctx, `
		SELECT result,duplicate,accepted_at FROM hookstride_data.event_plan_accept_outbound(
		    $1::bytea,$2::text,$3::text,$4::text,$5::jsonb)`,
		key[:], input.Scope, input.Key, string(canonical), raw,
	).Scan(&result, &duplicate, &acceptedAt)
	if err != nil {
		var pgErr *pgconn.PgError
		if errors.As(err, &pgErr) {
			switch pgErr.Code {
			case "HS401":
				return nil, false, errAuthorization
			case "HS400":
				return nil, false, errDestination
			case "HS409":
				return nil, false, errConflict
			case "HS429":
				return nil, false, errQuota
			}
		}
		return nil, false, err
	}
	var accepted []event
	if err := json.Unmarshal(result, &accepted); err != nil {
		return nil, false, err
	}
	if len(accepted) != len(input.Deliveries) {
		return nil, false, errors.New("unexpected versioned receipt count")
	}
	for i := range accepted {
		if !uuidPattern.MatchString(accepted[i].ID) ||
			accepted[i].Endpoint != input.Deliveries[i].Endpoint ||
			accepted[i].Type != input.Deliveries[i].Type {
			return nil, false, errors.New("invalid versioned acceptance receipt")
		}
		if !duplicate {
			if accepted[i].Status != "pending" || acceptedAt.IsZero() {
				return nil, false, errors.New("invalid fresh versioned receipt")
			}
			accepted[i].createdAt = acceptedAt
			accepted[i].payload = input.Deliveries[i].Payload
		} else if accepted[i].Status == heldCreditStatus &&
			accepted[i].CreditHoldExpiresAt != nil &&
			!accepted[i].CreditHoldExpiresAt.After(acceptedAt) {
			accepted[i].Status = "expired_for_credits"
		}
	}
	return accepted, duplicate, nil
}
