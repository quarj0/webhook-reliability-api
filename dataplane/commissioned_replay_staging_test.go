package main

import (
	"context"
	"testing"
)

func TestCommissionedReplayRequiresExplicitRestrictedStagingRuntime(t *testing.T) {
	ctx := context.Background()
	for _, flag := range []string{"", "0"} {
		enabled, err := commissionedReplayMode(ctx, nil, flag, true)
		if enabled || err != nil {
			t.Fatalf("unexpected default mode %q: %v %v", flag, enabled, err)
		}
	}
	for _, flag := range []string{"1", "yes", "production"} {
		enabled, err := commissionedReplayMode(ctx, nil, flag, false)
		if enabled || err == nil {
			t.Fatalf("unsupported mode %q should fail closed", flag)
		}
	}
	ctx, admin := deliveryTestDatabase(t)
	if enabled, err := commissionedReplayMode(ctx, admin, "1", true); enabled || err == nil {
		t.Fatal("explicit flag must not authorize a non-staging owner connection")
	}
}
