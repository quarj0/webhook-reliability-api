package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestDeliveryPayloadPreflightIsPrivateAndNotAnActivationSignal(t *testing.T) {
	const project = "11111111-1111-1111-1111-111111111111"
	token := "whdr_" + strings.Repeat("a", 64)
	calls := 0
	handler := (api{publicProjectAPI: true, payloadSchemaEvidence: func(_ context.Context, digest [32]byte, scope string) (bool, error) {
		calls++
		if scope != project || digest != sha256.Sum256([]byte(token+"\x00"+project)) {
			return false, errAuthorization
		}
		return calls > 2, nil
	}}).routes()
	for _, item := range []struct {
		path, token, scope string
		status             int
		schema             bool
	}{
		{"/api/v1/delivery-payload-preflight/", "whrk_fixture", project, 401, false},
		{"/api/v1/delivery-payload-preflight/", token, "22222222-2222-2222-2222-222222222222", 401, false},
		{"/go/api/v1/delivery-payload-preflight/", token, project, 404, false},
		{"/api/v1/delivery-payload-preflight/", token, project, 200, false},
		{"/api/v1/delivery-payload-preflight/", token, project, 200, true},
	} {
		req := httptest.NewRequest(http.MethodGet, item.path, nil)
		req.Header.Set("Authorization", "Bearer "+item.token)
		req.Header.Set("X-Hookstride-Project", item.scope)
		result := httptest.NewRecorder()
		handler.ServeHTTP(result, req)
		if result.Code != item.status {
			t.Fatalf("%s returned %d, expected %d", item.path, result.Code, item.status)
		}
		if result.Code != 200 {
			if strings.Contains(result.Body.String(), "preview_protocol") {
				t.Fatal("unauthorized preflight exposed protocol evidence")
			}
			continue
		}
		var evidence struct {
			Protocol int  `json:"preview_protocol"`
			Schema   bool `json:"snapshot_schema_compatible"`
			Worker   bool `json:"worker_protocol_verified"`
		}
		if err := json.Unmarshal(result.Body.Bytes(), &evidence); err != nil || evidence.Protocol != 2 ||
			evidence.Schema != item.schema || evidence.Worker || result.Header().Get("Cache-Control") != "no-store" {
			t.Fatalf("unexpected preflight evidence: %s, %v", result.Body.String(), err)
		}
	}
	if calls != 3 {
		t.Fatalf("expected only three scoped-store queries, got %d", calls)
	}
}

func TestDeliveryPayloadPreflightReadsActualSchemaForActiveDashboardScope(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	project := seedTenant(t, ctx, pool, 10).project
	key := sha256.Sum256([]byte("fixture-dashboard-digest"))
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects
		SET config_expires_at=statement_timestamp()+interval '2 minutes' WHERE id=$1::uuid`, project); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys
		(project_id,digest) VALUES ($1::uuid,$2)`, project, key[:]); err != nil {
		t.Fatal(err)
	}
	if schema, err := store.payloadContractSchemaEvidence(ctx, key, project); err != nil || !schema {
		t.Fatalf("expected upgraded disposable schema, got %v: %v", schema, err)
	}
	if _, err := store.payloadContractSchemaEvidence(ctx, sha256.Sum256([]byte("unscoped")), project); !errors.Is(err, errAuthorization) {
		t.Fatalf("an unscoped digest received schema evidence: %v", err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects
		SET config_expires_at=statement_timestamp()-interval '1 second' WHERE id=$1::uuid`, project); err != nil {
		t.Fatal(err)
	}
	if _, err := store.payloadContractSchemaEvidence(ctx, key, project); !errors.Is(err, errAuthorization) {
		t.Fatalf("an expired project received schema evidence: %v", err)
	}
}
