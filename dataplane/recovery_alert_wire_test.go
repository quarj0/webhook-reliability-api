package main

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
)

func TestRecoveryAlertWireFixture(t *testing.T) {
	file := os.Getenv("HOOKSTRIDE_RECOVERY_WIRE_FIXTURE")
	if file == "" {
		t.Skip("paired recovery fixture not requested")
	}
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 20)
	store := postgresStore{pool}
	scope := destinationScope{tenant.project, tenant.endpoints[0]}
	eventID := seedDelivery(t, ctx, store, tenant)
	var calls atomic.Int32
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyReceiverSignature(t, r, "fixture-secret", eventID, scope.destination)
		if calls.Add(1) <= circuitFailureThreshold {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: store, target: deliveryTarget{
		scope: scope, url: receiver.URL, secret: []byte("fixture-secret"),
	}, client: receiver.Client(), circuit: true}
	for i := 1; i <= circuitFailureThreshold; i++ {
		runClaim(t, ctx, worker, true)
		checkAttempt(t, ctx, pool, eventID, i, http.StatusServiceUnavailable, "retry", "pending")
		makeDue(t, ctx, pool, eventID)
	}
	runClaim(t, ctx, worker, false)
	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.destination_circuits SET open_until=clock_timestamp()-interval '1 second'
		WHERE project_id=$1::uuid AND destination_id=$2::uuid`, tenant.project, scope.destination); err != nil {
		t.Fatal(err)
	}
	makeDue(t, ctx, pool, eventID)
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, eventID, circuitFailureThreshold+1, http.StatusNoContent, "delivered", "delivered")
	runClaim(t, ctx, worker, false)
	if calls.Load() != circuitFailureThreshold+1 {
		t.Fatalf("unexpected receiver count: %d", calls.Load())
	}

	token := "whdr_" + strings.Repeat("b", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + tenant.project))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)", tenant.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	handler := api{reads: store, writes: store, recoveryNoticeReader: store, publicProjectAPI: true}.routes()
	req := httptest.NewRequest(http.MethodGet, privateHistoryV2Base+"recovery-notices/?after=0", nil)
	req.Header.Set("Authorization", "Bearer "+token)
	req.Header.Set("X-Hookstride-Project", tenant.project)
	resp := httptest.NewRecorder()
	handler.ServeHTTP(resp, req)
	if resp.Code != 200 || resp.Header().Get("X-Hookstride-Data-Plane") != "go" || resp.Header().Get(privateHistoryV2Marker) != "1" {
		t.Fatalf("private recovery feed status: %d", resp.Code)
	}
	var feed recoveryNoticePage
	if err := json.Unmarshal(resp.Body.Bytes(), &feed); err != nil {
		t.Fatal(err)
	}
	if feed.Project != tenant.project || feed.HighWater != 2 || len(feed.Results) != 2 ||
		feed.Results[0].Kind != "circuit_opened" || feed.Results[1].Kind != "delivery_recovered" ||
		feed.Results[1].Destination != scope.destination {
		t.Fatalf("unexpected real recovery feed: %+v", feed)
	}
	if err := os.WriteFile(file, resp.Body.Bytes(), 0o600); err != nil {
		t.Fatal(err)
	}
}
