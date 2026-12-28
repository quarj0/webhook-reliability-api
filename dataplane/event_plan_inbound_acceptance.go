package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

// Only constructed by the isolated review fixture. Ordinary managed ingress
// does not select this adapter until the exact publisher/runtime commission.
type eventPlanInboundStore struct {
	db *pgxpool.Pool
}

func newEventPlanManagedInbound(db *pgxpool.Pool, encodedKey string) (*managedInboundSources, error) {
	managed, err := newCommissionedManagedInbound(db, encodedKey)
	if err != nil {
		return nil, err
	}
	managed.versionedSnapshot = func(ctx context.Context, source, project string) (string, string, []byte, error) {
		var expectedProject any
		if project != "" {
			expectedProject = project
		}
		var scopedProject, activation string
		var encrypted []byte
		err := db.QueryRow(ctx, `
		    SELECT project_id,activation_id,config
		    FROM hookstride_data.event_plan_inbound_snapshot($1::uuid,$2::uuid)`,
			source, expectedProject).Scan(&scopedProject, &activation, &encrypted)
		if err == nil && (!uuidPattern.MatchString(scopedProject) || !uuidPattern.MatchString(activation)) {
			return "", "", nil, errors.New("versioned source authority unavailable")
		}
		return scopedProject, activation, encrypted, err
	}
	return managed, nil
}

func (s eventPlanInboundStore) acceptInbound(ctx context.Context, source inboundSource, msg inboundMessage) (inboundResult, error) {
	// The commissioned shapes are fully body-bound managed JSON with
	// basic rule routing only. Do not silently bill partial/form/multipart
	// receipts or reference/advanced/transformed routes.
	if !versionedManagedProvider(source.Provider) || source.ReferenceRouting || len(source.Transforms) != 0 ||
		len(msg.Transformed) != 0 || !uuidPattern.MatchString(source.ID) ||
		!uuidPattern.MatchString(source.Project) || !uuidPattern.MatchString(source.activation) ||
		len(source.snapshot) == 0 || len(msg.Destinations) > maxFanout {
		return inboundResult{}, errors.New("versioned inbound authority unavailable")
	}
	for _, route := range source.Routes {
		if route.Reference != "" || len(route.Conditions) != 0 || route.TypedConditions != nil {
			return inboundResult{}, errors.New("versioned inbound route unavailable")
		}
	}
	_, eligible := msg.rawPayloadSize.proposedPayloadUnits()
	if !eligible || msg.rawPayloadSize.origin != rawInboundJSON ||
		msg.rawPayloadSize.bytes != len(msg.Body) || msg.Fingerprint != sha256.Sum256(msg.Body) {
		return inboundResult{}, errors.New("versioned inbound body evidence unavailable")
	}
	snapshotDigest := sha256.Sum256(source.snapshot)
	destinations := append([]string{}, msg.Destinations...)
	var data []byte
	err := s.db.QueryRow(ctx, `
	    SELECT result FROM hookstride_data.event_plan_accept_inbound(
	        $1::uuid,$2::uuid,$3::uuid,$4::bytea,$5::text,$6::text,$7::text,$8::text[])`,
		source.ID, source.Project, source.activation, snapshotDigest[:],
		string(msg.Body), msg.Key, msg.Type, destinations).Scan(&data)
	if err != nil {
		var pgErr *pgconn.PgError
		if errors.As(err, &pgErr) {
			switch pgErr.Code {
			case "HS409":
				return inboundResult{}, errConflict
			case "HS429":
				return inboundResult{}, errQuota
			case "HS430":
				return inboundResult{}, errCreditHoldFull
			}
		}
		return inboundResult{}, err
	}
	var result inboundResult
	if err := json.Unmarshal(data, &result); err != nil {
		return inboundResult{}, err
	}
	switch result.Status {
	case "", heldCreditStatus, "released", "expired_for_credits":
	default:
		return inboundResult{}, errors.New("invalid versioned inbound receipt status")
	}
	if !uuidPattern.MatchString(result.ID) || result.Type != msg.Type ||
		result.Routed < 0 || result.Routed > maxFanout ||
		(!result.Duplicate && (result.Routed != len(destinations) ||
			(result.Status != "" && result.Status != heldCreditStatus))) ||
		(result.Status != "" && (result.CreditHoldExpiresAt == nil || result.CreditHoldExpiresAt.IsZero())) {
		return inboundResult{}, errors.New("invalid versioned inbound receipt")
	}
	return result, nil
}

// Billing follows the actual verified registry and raw body provenance.
// SQL independently validates the same eligible single JSON roster.
// Other schemes have no silent paid or legacy fallback.
func versionedManagedProvider(provider string) bool {
	spec, ok := defaultSourceReg.Get(provider)
	return ok && spec.Slug == provider && spec.Verified && !isInboundBatchProvider(provider) &&
		inboundRawPayloadOrigin(provider, "application/json", false) == rawInboundJSON
}

var _ inboundAcceptor = eventPlanInboundStore{}
