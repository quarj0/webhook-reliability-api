package main

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestActionableDeadLettersExcludeOnlyRecoveredAncestors(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 50)
	peer := seedTenant(t, ctx, pool, 50)
	add := func(tenant testTenant, endpoint, status, parent string) string {
		t.Helper()
		tenant.endpoints = []string{endpoint}
		id := seedDelivery(t, ctx, store, tenant)
		if _, err := pool.Exec(ctx, `
			DELETE FROM hookstride_data.delivery_outbox WHERE event_id=$1::uuid`, id); err != nil {
			t.Fatal(err)
		}
		if _, err := pool.Exec(ctx, `
			UPDATE hookstride_data.events SET status=$2,
			    replayed_from=nullif($3,'')::uuid WHERE id=$1::uuid`,
			id, status, parent); err != nil {
			t.Fatal(err)
		}
		return id
	}
	ep := owner.endpoints[0]
	root := add(owner, ep, "failed", "")
	failedChild := add(owner, ep, "failed", root)
	sibling := add(owner, ep, "failed", root)
	add(owner, ep, "delivered", failedChild)
	direct := add(owner, ep, "failed", "")
	add(owner, ep, "delivered", direct)
	pendingRoot := add(owner, ep, "failed", "")
	add(owner, ep, "pending", pendingRoot)
	failedRoot := add(owner, ep, "failed", "")
	unresolvedChild := add(owner, ep, "failed", failedRoot)
	foreignRoot := add(owner, ep, "failed", "")
	add(peer, peer.endpoints[0], "delivered", foreignRoot)
	destinationRoot := add(owner, ep, "failed", "")
	add(owner, owner.endpoints[1], "delivered", destinationRoot)
	wanted := map[string]bool{sibling:true, pendingRoot:true, failedRoot:true,
		unresolvedChild:true, foreignRoot:true, destinationRoot:true}
	token := "whdr_" + strings.Repeat("a", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)`, owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	handler := api{reads: store, metrics: newCachedDeliveryMetrics(store), publicProjectAPI: true, publicV2API: true}.routes()
	read := func(path, key, project string, status int) *httptest.ResponseRecorder {
		t.Helper()
		req := httptest.NewRequest(http.MethodGet, path, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("X-Hookstride-Project", project)
		response := httptest.NewRecorder()
		handler.ServeHTTP(response, req)
		if response.Code != status {
			t.Fatalf("read %s returned %d: %s", path, response.Code, response.Body)
		}
		return response
	}
	for _, path := range []string{"/api/v2/events/dead-letter/", privateHistoryV2Base+"events/dead-letter/"} {
		key := owner.key
		if strings.HasPrefix(path, privateHistoryV2Base) {
			key = token
		}
		got := map[string]bool{}
		for _, offset := range []string{"0","2","4"} {
			response := read(path+"?limit=2&offset="+offset, key, owner.project, 200)
			var page eventListPage
			if err := json.Unmarshal(response.Body.Bytes(), &page); err != nil || page.Count != int64(len(wanted)) {
				t.Fatalf("actionable count: %s", response.Body)
			}
			var items []struct{ ID string }
			if err := json.Unmarshal(page.Results, &items); err != nil {
				t.Fatal(err)
			}
			for _, item := range items {
				if !wanted[item.ID] || got[item.ID] {
					t.Fatalf("unexpected queue event %s", item.ID)
				}
				got[item.ID] = true
			}
		}
		if len(got) != len(wanted) {
			t.Fatal("pagination omitted unresolved events")
		}
	}
	read(privateHistoryV2Base+"events/dead-letter/", owner.key, owner.project, 401)
	read(privateHistoryV2Base+"events/dead-letter/", token, peer.project, 401)
	response := read("/api/v2/events/?status=failed", owner.key, owner.project, 200)
	var history eventListPage
	if err := json.Unmarshal(response.Body.Bytes(), &history); err != nil || history.Count != 9 ||
		!strings.Contains(string(history.Results), root) || !strings.Contains(string(history.Results), direct) {
		t.Fatalf("historical failures changed: %s", response.Body)
	}
	response = read("/api/v2/delivery-metrics/?days=1", owner.key, owner.project, 200)
	var snapshot deliveryMetricsSnapshot
	if err := json.Unmarshal(response.Body.Bytes(), &snapshot); err != nil ||
		snapshot.Queue.Failed != 6 || snapshot.Events.Failed != 9 || snapshot.Events.Delivered != 3 {
		t.Fatalf("queue/cohort mismatch: %s", response.Body)
	}
	var retainedFailed int
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid AND status='failed'`, owner.project).Scan(&retainedFailed); err != nil || retainedFailed != 9 {
		t.Fatalf("historical status mutated: %d %v", retainedFailed, err)
	}
}
