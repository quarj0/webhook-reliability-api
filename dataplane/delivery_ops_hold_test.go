package main

import "testing"

func TestDeliveryOpsHoldRequirement(t *testing.T) {
	for _, tc := range []struct {
		name, env                     string
		pinned, permit, want, wantErr bool
	}{
		{name: "unset preserves legacy", env: ""},
		{name: "explicitly off", env: "0", pinned: true, permit: true},
		{name: "enabled on pinned final permit worker", env: "1", pinned: true, permit: true, want: true},
		{name: "unpinned rejected", env: "1", permit: true, wantErr: true},
		{name: "permit bypass rejected", env: "1", pinned: true, wantErr: true},
		{name: "invalid setting rejected", env: "true", pinned: true, permit: true, wantErr: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got, err := deliveryOpsHoldRequired(tc.env, tc.pinned, tc.permit)
			if got != tc.want || (err != nil) != tc.wantErr {
				t.Fatalf("deliveryOpsHoldRequired() = %t, %v; want %t, error=%t", got, err, tc.want, tc.wantErr)
			}
		})
	}
}
