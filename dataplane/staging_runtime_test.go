package main

import (
	"os"
	"testing"
)

func TestStagingRuntimeDiscardsOnlyRetiredSelectors(t *testing.T) {
	for _, tc := range []struct{ command, want string }{
		{"staging-serve", "serve"},
		{"staging-serve-public-ingress", "serve-public-ingress"},
		{"staging-deliver-project", "deliver-project"},
		{"serve", "serve"},
		{"deliver-project", "deliver-project"},
	} {
		t.Run(tc.command, func(t *testing.T) {
			names := []string{
				"HOOKSTRIDE_GO_DELIVERY_PROJECT_ID",
				"HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS",
				"HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID",
				"HOOKSTRIDE_GO_INBOUND_CONFIG_FILE",
			}
			for _, name := range names {
				t.Setenv(name, "stale")
			}
			t.Setenv("HOOKSTRIDE_GO_FLEET_TARGET_ID", "11111111-1111-1111-1111-111111111111")
			t.Setenv("HOOKSTRIDE_GO_REQUIRE_DELIVERY_AUTHORITY", "1")
			got, err := stagingRuntimeCommand(tc.command)
			if err != nil || got != tc.want {
				t.Fatalf("command = %q, %v; want %q", got, err, tc.want)
			}
			for _, name := range names {
				value, present := os.LookupEnv(name)
				if tc.command != tc.want && present {
					t.Fatalf("stale selector %s retained", name)
				}
				if tc.command == tc.want && (!present || value != "stale") {
					t.Fatalf("generic command changed %s", name)
				}
			}
			if os.Getenv("HOOKSTRIDE_GO_FLEET_TARGET_ID") != "11111111-1111-1111-1111-111111111111" ||
				os.Getenv("HOOKSTRIDE_GO_REQUIRE_DELIVERY_AUTHORITY") != "1" {
				t.Fatal("staging command changed the fleet authority binding")
			}
		})
	}
}
