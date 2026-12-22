package main

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestDestinationObservabilityBatchScopeAndRecovery(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 20)
	peer := seedTenant(t, ctx, pool, 20)
	token := "whdr_" + strings.Repeat("d", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + tenant.project))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1,$2)", tenant.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	id := seedDelivery(t, ctx, store, tenant)
	if _, err := pool.Exec(ctx, `
	    UPDATE hookstride_data.events SET status='delivered' WHERE id=$1;
	`, id); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "DELETE FROM hookstride_data.delivery_outbox WHERE event_id=$1", id); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `
	    INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us,receiver_response_us)
	    VALUES($1,1,'delivered',100,2000,40000)`, id); err != nil {
		t.Fatal(err)
	}
	seedDelivery(t, ctx, store, tenant)
	seedDelivery(t, ctx, store, peer)
	if _, err := pool.Exec(ctx, `
	    INSERT INTO hookstride_data.destination_circuits(project_id,destination_id,failures,open_until)
	    VALUES($1,$2,5,clock_timestamp()+interval '1 hour')`, tenant.project, tenant.endpoints[0]); err != nil {
		t.Fatal(err)
	}
	handler := api{destinationObservabilityReader: store, publicProjectAPI: true}.routes()
	request := func(key, project, query string, expected int) destinationObservabilitySnapshot {
		t.Helper()
		req := httptest.NewRequest(http.MethodGet, "/api/v1/destinations/observability/?"+query, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if w.Code != expected {
			t.Fatalf("HTTP %d want %d: %s", w.Code, expected, w.Body.String())
		}
		var result destinationObservabilitySnapshot
		if expected == 200 {
			if err := json.Unmarshal(w.Body.Bytes(), &result); err != nil {
				t.Fatal(err)
			}
		}
		return result
	}
	query := "destination=" + tenant.endpoints[0] + "&destination=" + peer.endpoints[0] + "&recovery="
	got := request(token, tenant.project, query+"1", 200)
	if got.Project != tenant.project || len(got.Results) != 1 || got.ObservationAgeMS == nil || got.ServedAt.Before(got.ObservedAt) {
		t.Fatalf("scope leak %+v", got)
	}
	row := got.Results[0]
	if row.Total != 2 || row.Delivered != 1 || row.MeanResponseMS == nil || *row.MeanResponseMS != 40 ||
		row.QueueCount == nil || *row.QueueCount != 1 || row.OldestAge == nil || row.CircuitState == nil || *row.CircuitState != "open" {
		t.Fatalf("wrong observed metrics %+v", row)
	}
	got = request(token, tenant.project, query+"0", 200)
	if got.Results[0].QueueCount != nil || got.Results[0].CircuitState != nil || got.Results[0].Concurrency != nil {
		t.Fatal("recovery information not requested")
	}
	request(token, peer.project, query+"1", 401)
	request(tenant.key, tenant.project, query+"1", 401)
	request(token, tenant.project, "destination="+tenant.endpoints[0]+"&destination="+tenant.endpoints[0]+"&recovery=1", 400)
}
