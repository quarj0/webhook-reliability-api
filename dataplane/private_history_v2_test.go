package main

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestPrivateHistoryV2ExactDashboardScope(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 10)
	peer := seedTenant(t, ctx, pool, 10)
	own := seedDelivery(t, ctx, store, owner)
	foreign := seedDelivery(t, ctx, store, peer)
	token := "whdr_" + strings.Repeat("a", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)`, owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	handler := api{reads: store, metrics: newCachedDeliveryMetrics(store), publicProjectAPI: true, publicV2API: true}.routes()
	request := func(key, project, path string, status int, marker bool) *httptest.ResponseRecorder {
		t.Helper()
		r := httptest.NewRequest(http.MethodGet, path, nil)
		r.Header.Set("Authorization", "Bearer "+key)
		r.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != status || (w.Header().Get(privateHistoryV2Marker) == "1") != marker {
			t.Fatalf("wrong response %d marker=%q body=%s", w.Code, w.Header().Get(privateHistoryV2Marker), w.Body.String())
		}
		return w
	}
	path := privateHistoryV2Base + "events/"
	for _, k := range []string{owner.key, peer.key, "whpc_" + strings.Repeat("a", 64)} {
		request(k, owner.project, path, 401, true)
	}
	request(token, peer.project, path, 401, true)
	list := request(token, owner.project, path+"?preview=1", 200, true)
	var page eventListPage
	if err := json.Unmarshal(list.Body.Bytes(), &page); err != nil || page.Count != 1 ||
		!strings.Contains(string(page.Results), own) || strings.Contains(string(page.Results), foreign) ||
		!strings.Contains(string(page.Results), "payload_preview") {
		t.Fatalf("private list scope wrong: %s", list.Body.String())
	}
	request(token, owner.project, privateHistoryV2Base+"events/"+own+"/", 200, true)
	request(token, owner.project, privateHistoryV2Base+"events/"+foreign+"/", 404, true)
	request(token, owner.project, privateHistoryV2Base+"delivery-metrics/?days=1", 200, true)
	request(owner.key, owner.project, privateHistoryV2Base+"delivery-metrics/?days=1", 401, true)
	request(token, owner.project, "/go"+path, 404, false)
	request(owner.key, owner.project, "/api/v2/events/?preview=1", 401, false)
	// Old binaries/consumers can coexist during the safe read-only rollout.
	request(token, owner.project, "/api/v1/events/?preview=1", 200, false)
}
