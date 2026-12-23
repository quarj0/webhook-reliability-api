package main

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"
)

var errHistoricalReceiptMissing = errors.New("no matching historical receipt")

type historicalOutboundReceiptReader interface {
	readHistoricalOutboundReceipt(context.Context, [32]byte, acceptance) ([]event, error)
}
type historicalInboundReceiptReader interface {
	readHistoricalInboundReceipts(context.Context, inboundSource, []inboundMessage) ([]inboundResult, error)
}

func (s postgresStore) readHistoricalOutboundReceipt(ctx context.Context, key [32]byte, input acceptance) ([]event, error) {
	if input.Key == "" || input.ReplayedFrom != "" || input.DestinationTest {
		return nil, errHistoricalReceiptMissing
	}
	tx, err := s.db.Begin(ctx)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	// Same binding and operation checks as accepted mutation; locking a
	// read does not acquire a receipt or create a delivery.
	if err := verifyBoundMTLSMutation(ctx, tx, key); err != nil {
		return nil, err
	}
	var project string
	var canRead bool
	err = tx.QueryRow(ctx,
		"SELECT p.id::text, hookstride_data.key_scope_allowed(k.scopes,'events:read') "+
			"FROM hookstride_data.api_keys k JOIN hookstride_data.projects p ON p.id=k.project_id "+
			"WHERE k.digest=$1 AND p.active AND k.revoked_at IS NULL "+
			"AND hookstride_data.key_scope_allowed(k.scopes,'events:write') "+
			"AND (p.config_expires_at IS NULL OR p.config_expires_at>transaction_timestamp()) "+
			"AND (k.expires_at IS NULL OR k.expires_at>transaction_timestamp()) FOR SHARE OF p,k",
		key[:]).Scan(&project, &canRead)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, errAuthorization
	}
	if err != nil {
		return nil, err
	}
	receipt, err := readReceipt(ctx, tx, project, input)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, errHistoricalReceiptMissing
	}
	if err != nil {
		return nil, err
	}
	if _, bound := boundMTLSFromContext(ctx); bound {
		canRead = false
	}
	if canRead && input.WithDetail {
		receipt[0].detail, err = queryEventDetail(ctx, tx, key, receipt[0].ID)
		if err != nil && !errors.Is(err, errNotFound) {
			return nil, err
		}
	}
	return receipt, tx.Commit(ctx)
}

// Only an identified signed batch of previously committed receipts can
// succeed on the budget-denied path. One missing or conflicting item rejects
// the entire callback without any fresh quota, receipt or outbox writes.
func (s postgresStore) readHistoricalInboundReceipts(ctx context.Context, source inboundSource, messages []inboundMessage) ([]inboundResult, error) {
	if len(messages) == 0 || len(messages) > inboundBatchLimit(source.Provider) {
		return nil, errHistoricalReceiptMissing
	}
	tx, err := s.db.Begin(ctx)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	if _, _, err := lockInboundScope(ctx, tx, source); err != nil {
		return nil, err
	}
	if source.ReferenceRouting {
		if !source.validReferenceMode(true) || source.activation == "" || source.snapshot == nil || len(messages) != 1 {
			return nil, errDestination
		}
		var current bool
		err := tx.QueryRow(ctx, "SELECT true FROM hookstride_data.inbound_source_configs "+
			"WHERE project_id=$1 AND id=$2 AND trusted_reference_mode AND trusted_reference_published_epoch=$3",
			source.Project, source.ID, source.activation).Scan(&current)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil, errDestination
		}
		if err != nil {
			return nil, err
		}
	}
	results := make([]inboundResult, len(messages))
	for i, msg := range messages {
		if msg.Key == "" {
			return nil, errHistoricalReceiptMissing
		}
		results[i], err = readInboundItem(ctx, tx, source, msg)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil, errHistoricalReceiptMissing
		}
		if err != nil {
			return nil, err
		}
	}
	return results, tx.Commit(ctx)
}
