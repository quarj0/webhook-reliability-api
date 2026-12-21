package main

import (
	"context"

	"github.com/jackc/pgx/v5"
)

func chargeQuota(ctx context.Context, tx pgx.Tx, project string, limit *int64, quantity int64) error {
	usage, err := tx.Exec(ctx, `
		INSERT INTO hookstride_data.monthly_usage (project_id, month, accepted)
		SELECT $1::uuid, date_trunc('month', transaction_timestamp() AT TIME ZONE 'UTC')::date, $2::bigint
		WHERE $3::bigint IS NULL OR $2 <= $3
		ON CONFLICT (project_id, month) DO UPDATE SET accepted = monthly_usage.accepted + excluded.accepted
		WHERE $3::bigint IS NULL OR monthly_usage.accepted <= $3 - excluded.accepted`,
		project, quantity, limit)
	if quotaFailure(err) {
		return errQuota
	}
	if err != nil {
		return err
	}
	if usage.RowsAffected() == 0 {
		return errQuota
	}
	return nil
}
