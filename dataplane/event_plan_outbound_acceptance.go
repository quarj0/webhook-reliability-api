package main

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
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
	if _, bound := boundMTLSFromContext(ctx); bound {
		return nil, false, errors.New("versioned outbound scope unavailable")
	}
	return s.acceptRestricted(ctx, key, input, nil)
}

func (s eventPlanOutboundStore) acceptRestricted(ctx context.Context, key [32]byte, input acceptance, bound *boundMTLSIdentity) ([]event, bool, error) {
	if input.BulkReplay || input.DashboardReplay != nil || input.DestinationTest ||
		input.SourceID != "" || (bound != nil && input.ReplayedFrom != "") {
		return nil, false, errors.New("versioned outbound scope unavailable")
	}
	var canonical, raw, replay any
	if input.ReplayedFrom != "" {
		if len(input.Deliveries) != 0 || input.Scope != "replay:"+input.ReplayedFrom ||
			!uuidPattern.MatchString(input.ReplayedFrom) {
			return nil, false, errNotFound
		}
		replay = input.ReplayedFrom
	} else {
		if len(input.Deliveries) == 0 || len(input.Deliveries) > maxFanout ||
			len(input.rawWirePayloads) != len(input.Deliveries) ||
			len(input.rawPayloadSizes) != len(input.Deliveries) {
			return nil, false, errors.New("versioned raw evidence unavailable")
		}
		for _, item := range input.Deliveries {
			original, found := input.rawWirePayloads[item.Endpoint]
			measurement, measured := input.rawPayloadSizes[item.Endpoint]
			_, eligible := measurement.proposedPayloadUnits()
			if !found || !measured || measurement.origin != rawOutboundJSON ||
				!eligible || measurement.bytes != len(original) {
				if found && len(original) > maxPayload {
					return nil, false, &pgconn.PgError{Code: "22023", Message: "invalid measured event payload"}
				}
				return nil, false, errors.New("versioned raw evidence unavailable")
			}
		}
		normalized, err := json.Marshal(input.Deliveries)
		if err != nil {
			return nil, false, err
		}
		wire, err := json.Marshal(input.rawWirePayloads)
		if err != nil {
			return nil, false, err
		}
		canonical, raw = string(normalized), wire
	}
	var result []byte
	var duplicate bool
	var replayBody []byte
	var acceptedAt time.Time
	// Exactly one restricted server statement; an uncertain transport failure
	// is not retried. The existing stable receipt reconciles subsequent sends.
	var row pgx.Row
	if bound != nil {
		row = s.db.QueryRow(ctx, `
			SELECT result,duplicate,accepted_at,replay_payload FROM hookstride_data.versioned_mtls_accept_outbound(
			    $1::bytea,$2::bytea,$3::bytea,$4::bytea,$5::uuid,$6::uuid,$7::text,$8::uuid,
			    $9::text,$10::text,$11::text,$12::jsonb,$13::boolean)`,
			bound.proof[:], bound.external[:], bound.certificate[:], bound.internal[:],
			bound.workspace, bound.project, bound.environment, bound.generation,
			input.Scope, input.Key, canonical, raw, input.AllowCreditHold)
	} else {
		row = s.db.QueryRow(ctx, `
			SELECT result,duplicate,accepted_at,replay_payload FROM hookstride_data.event_plan_accept_outbound(
			    $1::bytea,$2::text,$3::text,$4::text,$5::jsonb,$6::uuid,$7::boolean)`,
			key[:], input.Scope, input.Key, canonical, raw, replay, input.AllowCreditHold)
	}
	err := row.Scan(&result, &duplicate, &acceptedAt, &replayBody)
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
			case "HS404":
				return nil, false, errNotFound
			case "HSR09":
				return nil, false, errNotReplayable
			case "HS429":
				return nil, false, errQuota
			case "HS430":
				return nil, false, errCreditHoldFull
			}
		}
		return nil, false, err
	}
	var accepted []event
	if err := json.Unmarshal(result, &accepted); err != nil {
		return nil, false, err
	}
	expected := len(input.Deliveries)
	if replay != nil {
		expected = 1
	}
	if len(accepted) != expected {
		return nil, false, errors.New("unexpected versioned receipt count")
	}
	for i := range accepted {
		if !uuidPattern.MatchString(accepted[i].ID) || !uuidPattern.MatchString(accepted[i].Endpoint) {
			return nil, false, errors.New("invalid versioned acceptance receipt")
		}
		if replay != nil {
			if accepted[i].ReplayedFrom == nil || *accepted[i].ReplayedFrom != input.ReplayedFrom {
				return nil, false, errors.New("invalid replay lineage")
			}
		} else if accepted[i].Endpoint != input.Deliveries[i].Endpoint ||
			accepted[i].Type != input.Deliveries[i].Type {
			return nil, false, errors.New("invalid versioned acceptance receipt")
		}
		if !duplicate {
			if acceptedAt.IsZero() || (accepted[i].Status != "pending" &&
				(accepted[i].Status != heldCreditStatus || !input.AllowCreditHold || replay != nil ||
					accepted[i].CreditHoldExpiresAt == nil || !accepted[i].CreditHoldExpiresAt.After(acceptedAt) ||
					accepted[i].CreditHoldExpiresAt.Sub(acceptedAt) != 24*time.Hour)) {
				return nil, false, errors.New("invalid fresh versioned receipt")
			}
			accepted[i].createdAt = acceptedAt
			if replay != nil {
				accepted[i].payload = json.RawMessage(replayBody)
			} else {
				accepted[i].payload = input.Deliveries[i].Payload
			}
		} else if accepted[i].Status == heldCreditStatus &&
			accepted[i].CreditHoldExpiresAt != nil &&
			!accepted[i].CreditHoldExpiresAt.After(acceptedAt) {
			accepted[i].Status = "expired_for_credits"
		}
	}
	return accepted, duplicate, nil
}
