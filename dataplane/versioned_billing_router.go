package main

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

const (
	billingModeLegacy    = "legacy"
	billingModeVersioned = "versioned"
)

type billingRouteClassifier interface {
	key(context.Context, [32]byte) (string, error)
	project(context.Context, string) (string, error)
	source(context.Context, string, string) (string, error)
}

type postgresBillingRouteClassifier struct {
	db *pgxpool.Pool
}

func (s postgresBillingRouteClassifier) key(ctx context.Context, digest [32]byte) (string, error) {
	var mode string
	err := s.db.QueryRow(ctx, "SELECT hookstride_data.versioned_billing_route_key($1)", digest[:]).Scan(&mode)
	var pgErr *pgconn.PgError
	if errors.As(err, &pgErr) && pgErr.Code == "HS401" {
		return "", errAuthorization
	}
	return mode, err
}

func (s postgresBillingRouteClassifier) project(ctx context.Context, project string) (string, error) {
	var mode string
	err := s.db.QueryRow(ctx, "SELECT hookstride_data.versioned_billing_route_project($1::uuid)", project).Scan(&mode)
	return mode, err
}

func (s postgresBillingRouteClassifier) source(ctx context.Context, source, project string) (string, error) {
	var mode *string
	var expected any
	if project != "" {
		expected = project
	}
	err := s.db.QueryRow(ctx, "SELECT hookstride_data.versioned_billing_route_source($1::uuid,$2::uuid)", source, expected).Scan(&mode)
	if err != nil {
		return "", err
	}
	if mode == nil {
		return "", pgx.ErrNoRows
	}
	return *mode, nil
}

// Reads remain bound to their existing independent history role. Only actual
// intake writes are selected, exactly once, from a fresh financial lineage
// decision. Never retry via the legacy route on error or versioned exhaustion.
type mixedBillingIntake struct {
	ingressStore
	legacyInbound    inboundAcceptor
	versioned        ingressStore
	versionedInbound inboundAcceptor
	router           billingRouteClassifier
}

func (mixedBillingIntake) requiresVersionedRawEvidence() {}

func (s mixedBillingIntake) accept(ctx context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	var mode string
	var err error
	if identity, bound := boundMTLSFromContext(ctx); bound {
		mode, err = s.router.project(ctx, identity.project)
	} else if input.DashboardReplay != nil {
		mode, err = s.router.project(ctx, input.DashboardReplay.project)
	} else {
		mode, err = s.router.key(ctx, key)
	}
	if err != nil {
		return nil, false, err
	}
	switch mode {
	case billingModeLegacy:
		return s.ingressStore.accept(ctx, key, input)
	case billingModeVersioned:
		return s.versioned.accept(ctx, key, input)
	default:
		return nil, false, errors.New("billing route unavailable")
	}
}

func (s mixedBillingIntake) inboundMode(ctx context.Context, source inboundSource) (string, error) {
	mode, err := s.router.source(ctx, source.ID, source.Project)
	if err != nil {
		return "", err
	}
	// If source financial lineage changed between authenticated config lookup
	// and acceptance, never reuse a snapshot from a different authority.
	if mode != source.billingRouteMode || (mode != billingModeLegacy && mode != billingModeVersioned) {
		return "", errors.New("billing source route changed")
	}
	return mode, nil
}

func (s mixedBillingIntake) acceptInbound(ctx context.Context, source inboundSource, msg inboundMessage) (inboundResult, error) {
	mode, err := s.inboundMode(ctx, source)
	if err != nil {
		return inboundResult{}, err
	}
	switch mode {
	case billingModeLegacy:
		return s.legacyInbound.acceptInbound(ctx, source, msg)
	case billingModeVersioned:
		return s.versionedInbound.acceptInbound(ctx, source, msg)
	default:
		return inboundResult{}, errors.New("billing source route unavailable")
	}
}

func (s mixedBillingIntake) acceptInboundBatch(ctx context.Context, source inboundSource, messages []inboundMessage) ([]inboundResult, error) {
	mode, err := s.inboundMode(ctx, source)
	if err != nil {
		return nil, err
	}
	var selected inboundAcceptor
	switch mode {
	case billingModeLegacy:
		selected = s.legacyInbound
	case billingModeVersioned:
		selected = s.versionedInbound
	}
	if batch, ok := selected.(inboundBatchAcceptor); ok {
		return batch.acceptInboundBatch(ctx, source, messages)
	}
	// A batch/notification shape without a reviewed atomic meter cannot be
	// silently decomposed into separate commits or handled by the old meter.
	return nil, errors.New("billing batch authority unavailable")
}

func configureMixedBillingManagedSource(managed *managedInboundSources, versioned *pgxpool.Pool, router billingRouteClassifier) error {
	if managed == nil || !managed.commissioned || versioned == nil || router == nil {
		return errors.New("billing managed source authority unavailable")
	}
	managed.billingRoute = router.source
	managed.versionedSnapshot = func(ctx context.Context, source, project string) (string, string, []byte, error) {
		var scopedProject, activation string
		var snapshot []byte
		var expected any
		if project != "" {
			expected = project
		}
		err := versioned.QueryRow(ctx, `
			SELECT project_id,activation_id,config
			FROM hookstride_data.event_plan_inbound_snapshot($1::uuid,$2::uuid)`,
			source, expected).Scan(&scopedProject, &activation, &snapshot)
		if err == nil && (!uuidPattern.MatchString(scopedProject) || !uuidPattern.MatchString(activation)) {
			return "", "", nil, errors.New("billing source authority unavailable")
		}
		return scopedProject, activation, snapshot, err
	}
	return nil
}
