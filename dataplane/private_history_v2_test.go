package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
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
		!strings.Contains(string(page.Results), "payload_preview") || page.ObservedAt == nil || page.ServedAt.Before(*page.ObservedAt) || page.ObservationAgeMS == nil {
		t.Fatalf("private list scope wrong: %s", list.Body.String())
	}
	detail := request(token, owner.project, privateHistoryV2Base+"events/"+own+"/", 200, true)
	var item struct {
		ObservedAt time.Time `json:"observed_at"`
	}
	served, err := time.Parse(time.RFC3339Nano, detail.Header().Get("X-Hookstride-Served-At"))
	if json.Unmarshal(detail.Body.Bytes(), &item) != nil || item.ObservedAt.IsZero() || err != nil || served.Before(item.ObservedAt) {
		t.Fatalf("detail did not preserve actual observation/serve evidence: %s %v", detail.Body.String(), err)
	}
	request(token, owner.project, privateHistoryV2Base+"events/"+foreign+"/", 404, true)
	request(token, owner.project, privateHistoryV2Base+"delivery-metrics/?days=1", 200, true)
	request(owner.key, owner.project, privateHistoryV2Base+"delivery-metrics/?days=1", 401, true)
	request(token, owner.project, "/go"+path, 404, false)
	request(owner.key, owner.project, "/api/v2/events/?preview=1", 401, false)
	// Old binaries/consumers can coexist during the safe read-only rollout.
	request(token, owner.project, "/api/v1/events/?preview=1", 200, false)
}

type blockedHistoryStore struct {
	ingressStore
	entered chan struct{}
	release chan struct{}
}

func (s blockedHistoryStore) wait(ctx context.Context) error {
	s.entered <- struct{}{}
	select {
	case <-s.release:
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

func (s blockedHistoryStore) list(ctx context.Context, _ [32]byte, _ eventListOptions) (eventListPage, error) {
	return eventListPage{Results: json.RawMessage("[]")}, s.wait(ctx)
}

func (s blockedHistoryStore) exportEvents(ctx context.Context, _ [32]byte, _ eventListOptions, _ bool) (eventExport, error) {
	return eventExport{Results: []json.RawMessage{}}, s.wait(ctx)
}

func TestPrivateHistoryV2SharesAliasCapacity(t *testing.T) {
	project := "10000000-0000-4000-8000-000000000001"
	dashboard := "whdr_" + strings.Repeat("a", 64)
	public := "whrk_" + strings.Repeat("b", 64)
	type route struct{ path, token string }
	for _, tc := range []struct {
		name           string
		occupy, reject []route
	}{
		{"list", []route{{"/api/v1/events/", dashboard}, {"/api/v2/events/", public}},
			[]route{{privateHistoryV2Base + "events/", dashboard}, {"/go/api/v1/events/", public}}},
		{"canonical occupies list", []route{{privateHistoryV2Base + "events/", dashboard}, {"/go/api/v1/events/", public}},
			[]route{{"/api/v1/events/", dashboard}, {"/api/v2/events/", public}}},
		{"export", []route{{"/api/v2/events/export/?export_type=json", public}},
			[]route{{privateHistoryV2Base + "events/export/?export_type=json", dashboard}, {"/api/v1/events/export/?export_type=json", dashboard}}},
		{"canonical occupies export", []route{{privateHistoryV2Base + "events/export/?export_type=json", dashboard}},
			[]route{{"/api/v2/events/export/?export_type=json", public}, {"/api/v1/events/export/?export_type=json", dashboard}}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			store := blockedHistoryStore{entered: make(chan struct{}, 10), release: make(chan struct{})}
			handler := api{reads: store, publicProjectAPI: true, publicV2API: true}.routes()
			request := func(r route) *httptest.ResponseRecorder {
				req := httptest.NewRequest(http.MethodGet, r.path, nil)
				req.Header.Set("Authorization", "Bearer "+r.token)
				req.Header.Set("X-Hookstride-Project", project)
				w := httptest.NewRecorder()
				handler.ServeHTTP(w, req)
				return w
			}
			defer close(store.release)
			for _, r := range tc.occupy {
				go request(r)
				select {
				case <-store.entered:
				case <-time.After(time.Second):
					t.Fatal("valid occupant did not reach history store")
				}
			}
			for _, r := range tc.reject {
				w := request(r)
				if w.Code != 503 || w.Header().Get("Retry-After") != "1" ||
					(strings.HasPrefix(r.path, privateHistoryV2Base) && w.Header().Get(privateHistoryV2Marker) != "1") {
					t.Fatalf("%s expected shared capacity denial; got %d %s", r.path, w.Code, w.Body.String())
				}
			}
			select {
			case <-store.entered:
				t.Fatal("an alias unexpectedly entered the occupied store")
			default:
			}
		})
	}
}
