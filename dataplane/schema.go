package main

import (
	"context"
	_ "embed"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

//go:embed schema.sql
var intakeSchema string

//go:embed delivery_schema.sql
var deliverySchema string

func initializeSchema(ctx context.Context, db *pgxpool.Pool) error {
	_, err := db.Exec(ctx, intakeSchema+"\n"+deliverySchema+"\n"+singleCommitSQL+"\n"+outboundBulkFunctionSQL, pgx.QueryExecModeSimpleProtocol)
	return err
}
