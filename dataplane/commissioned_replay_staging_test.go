package main

import (
	"context"
	"testing"
)

func TestCommissionedReplayRequiresRestrictedStagingRuntime(t *testing.T) {
	ctx := context.Background()
	for _, fleet := range []bool{false, true} {
		if enabled, err := commissionedReplayMode(ctx, nil, fleet); enabled || err == nil {
			t.Fatal("missing worker authority should fail closed")
		}
	}
	ctx, admin := deliveryTestDatabase(t)
	if enabled, err := commissionedReplayMode(ctx, admin, true); enabled || err == nil {
		t.Fatal("must not authorize a non-staging owner connection")
	}
}
