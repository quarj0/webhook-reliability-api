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

//go:embed delivery_history_revision.sql
var deliveryHistoryRevisionSchema string

//go:embed delivery_security_posture.sql
var deliverySecurityPostureSchema string

//go:embed credit_hold.sql
var creditHoldSchema string

//go:embed inbound_reference_bindings.sql
var inboundReferenceBindingSchema string

//go:embed delivery_fair_schedule.sql
var deliveryFairScheduleSchema string

func initializeSchema(ctx context.Context, db *pgxpool.Pool) error {
	_, err := db.Exec(ctx, intakeSchema+"\n"+deliverySchema+"\n"+singleCommitSQL+"\n"+workspaceBudgetSchema+"\n"+pollingSchema+"\n"+pollingTransportSchema+"\n"+pollingLeaseSchema+"\n"+testingBudgetSchema+"\n"+testingReceiptSchema+"\n"+inboundMTLSBoundSchema+"\n"+inboundMTLSPublishSchema+"\n"+deliveryMTLSAuthoritySchema+"\n"+deliveryHistoryRevisionSchema+"\n"+deliverySecurityPostureSchema+"\n"+creditHoldSchema+"\n"+inboundReferenceBindingSchema+"\n"+deliveryFairScheduleSchema, pgx.QueryExecModeSimpleProtocol)
	return err
}
