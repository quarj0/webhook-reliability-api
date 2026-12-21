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

//go:embed workspace_budget.sql
var workspaceBudgetSchema string

//go:embed polling_schema.sql
var pollingSchema string

//go:embed polling_transport.sql
var pollingTransportSchema string

//go:embed polling_lease_schema.sql
var pollingLeaseSchema string

//go:embed testing_budget.sql
var testingBudgetSchema string

//go:embed testing_receipt.sql
var testingReceiptSchema string

func initializeSchema(ctx context.Context, db *pgxpool.Pool) error {
	_, err := db.Exec(ctx, intakeSchema+"\n"+deliverySchema+"\n"+singleCommitSQL+"\n"+workspaceBudgetSchema+"\n"+pollingSchema+"\n"+pollingTransportSchema+"\n"+pollingLeaseSchema+"\n"+testingBudgetSchema+"\n"+testingReceiptSchema+"\n"+inboundMTLSBoundSchema+"\n"+inboundMTLSPublishSchema+"\n"+deliveryMTLSAuthoritySchema, pgx.QueryExecModeSimpleProtocol)
	return err
}
