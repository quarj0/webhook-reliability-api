package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestCommissionedVersionedHoldRuntimeActualHTTPS(t *testing.T) {
	baseDSN := os.Getenv("HOOKSTRIDE_NORMAL_HOLD_BASE_DSN")
	if baseDSN == "" {
		t.Skip("requires exact disposable TLS role fixture")
	}
	holdDSN := os.Getenv("HOOKSTRIDE_NORMAL_HOLD_WORKER_DSN")
	outboundDSN := os.Getenv("HOOKSTRIDE_NORMAL_HOLD_OUTBOUND_DSN")
	target := os.Getenv("HOOKSTRIDE_NORMAL_HOLD_TARGET")
	destination := os.Getenv("HOOKSTRIDE_NORMAL_HOLD_DESTINATION")
	mode := os.Getenv("HOOKSTRIDE_NORMAL_HOLD_MODE")
	manifest := strings.Repeat("b", 64)
	for value, user := range map[string]string{
		baseDSN: "billing_hold_base_fixture",
		holdDSN: "event_plan_normal_hold_fixture",
		outboundDSN: "event_plan_outbound_fixture",
	} {
		cfg, err := pgxpool.ParseConfig(value)
		if err != nil || cfg.ConnConfig.Host != "127.0.0.1" ||
			cfg.ConnConfig.User != user || cfg.ConnConfig.Database != "test_hookstride_ci" ||
			!strictBillingTLS(cfg.ConnConfig) {
			t.Fatal("requires exact isolated TLS identities")
		}
	}
	if os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" ||
		!uuidPattern.MatchString(target) || !uuidPattern.MatchString(destination) {
		t.Fatal("requires disposable normal hold authority")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	base, err := pgxpool.New(ctx, baseDSN)
	if err != nil {
		t.Fatal("isolated base role unavailable")
	}
	defer base.Close()
	runtime, err := openCommissionedVersionedHoldRuntime(ctx, base, holdDSN, target, manifest)
	if err != nil {
		t.Fatal("normal hold worker unavailable")
	}
	if _, err := runtime.db.Exec(ctx, "SELECT count(*) FROM hookstride_data.event_plan_holds"); err == nil {
		t.Fatal("hold role has direct table read")
	}
	runtime.db.Close()
	if _, err := openCommissionedVersionedHoldRuntime(ctx, base, baseDSN, target, manifest); err == nil {
		t.Fatal("base role accepted as hold worker")
	}
	if _, err := openCommissionedVersionedHoldRuntime(ctx, base, holdDSN, target, strings.Repeat("c",64)); err == nil {
		t.Fatal("wrong manifest accepted")
	}
	outbound, err := pgxpool.New(ctx, outboundDSN)
	if err != nil {
		t.Fatal("isolated normal outbound role unavailable")
	}
	defer outbound.Close()
	var until time.Time
	if err := outbound.QueryRow(ctx,
		"SELECT hookstride_data.versioned_billing_role_heartbeat('outbound',$1::uuid,$2)",
		target, manifest).Scan(&until); err != nil || !until.After(time.Now()) {
		t.Fatal("outbound lease unavailable")
	}
	server := httptest.NewTLSServer((api{
		writes: eventPlanOutboundStore{postgresStore{db: outbound}}, publicV2API: true,
	}).routes())
	defer server.Close()
	send := func(expected int, expectedStatus string) event {
		t.Helper()
		payload := `{"n":` + strings.Repeat(" ", 65537-7) + "1}"
		body := fmt.Sprintf(`{"endpoint":%q,"event_type":"fixture.normal-hold","payload":%s}`, destination, payload)
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, server.URL+"/api/v2/events/", strings.NewReader(body))
		if err != nil { t.Fatal("fixture request unavailable") }
		req.Header.Set("Authorization", "Bearer whrk_synthetic_normal_hold")
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Idempotency-Key","actual-normal-hold")
		req.Header.Set("X-Hookstride-Accept-Held-Events","1")
		resp, err := server.Client().Do(req)
		if err != nil { t.Fatal("fixture HTTPS unavailable") }
		defer resp.Body.Close()
		var receipt event
		if resp.StatusCode != expected || json.NewDecoder(resp.Body).Decode(&receipt) != nil ||
			!uuidPattern.MatchString(receipt.ID) || receipt.Status != expectedStatus {
			t.Fatalf("unexpected normal hold receipt status %d",resp.StatusCode)
		}
		return receipt
	}
	run := func() {
		t.Helper()
		cycle, stop := context.WithTimeout(ctx, 2*time.Second)
		defer stop()
		runCommissionedVersionedHolds(cycle,base,holdDSN,target,manifest)
	}
	switch mode {
	case "accept":
		first := send(202, heldCreditStatus)
		second := send(200, heldCreditStatus)
		if first.ID != second.ID || first.CreditHoldExpiresAt == nil || second.CreditHoldExpiresAt == nil {
			t.Fatal("hold receipt was not exact/idempotent")
		}
		run()
	case "release":
		run()
		got := send(200,"pending")
		if got.ID != os.Getenv("HOOKSTRIDE_NORMAL_HOLD_EVENT_ID") {
			t.Fatal("normal worker release changed receipt identity")
		}
	default:
		t.Fatal("unknown fixture mode")
	}
}
