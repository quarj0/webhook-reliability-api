package main

import (
	_ "embed"
	"testing"

	"github.com/jackc/pgx/v5"
)

//go:embed testing_retention.sql
var testingRetentionDraft string

//go:embed testing_retention_fixture_test.sql
var testingRetentionFixture string

func TestTestingReceiptRetentionIsScopedAndBounded(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)

	// Deliberately no commit: installation, positive Testing fixture and
	// local removal of the project fence must only be seen by this test.
	if _, err := tx.Exec(ctx, testingRetentionDraft, pgx.QueryExecModeSimpleProtocol); err != nil {
		t.Fatal(err)
	}
	if _, err := tx.Exec(ctx, testingRetentionFixture, pgx.QueryExecModeSimpleProtocol); err != nil {
		t.Fatal(err)
	}
}
