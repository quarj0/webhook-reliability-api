package main

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestDashboardDeliveryThroughputWindowsAndScope(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 20)
	other := seedTenant(t, ctx, pool, 20)
	token := "whdr_" + strings.Repeat("b", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + tenant.project))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)", tenant.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	now := time.Now().UTC()
	for _, fixture := range []struct {
		status string
		age    time.Duration
		retry  bool
	}{
		{"delivered", 10 * time.Minute, false}, {"pending", 10 * time.Minute, true},
		{"pending", 10 * time.Minute, false}, {"failed", 10 * time.Minute, false},
		{"delivered", 2 * time.Hour, false}, {"failed", 48 * time.Hour, false},
		{"delivered", 15 * 24 * time.Hour, false},
	} {
		id := seedDelivery(t, ctx, store, tenant)
		if _, err := pool.Exec(ctx, "UPDATE hookstride_data.events SET status=$2,created_at=$3 WHERE id=$1::uuid", id, fixture.status, now.Add(-fixture.age)); err != nil {
			t.Fatal(err)
		}
		if fixture.retry {
			if _, err := pool.Exec(ctx, `
				INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us)
				VALUES($1::uuid,1,'retry',1,1)`, id); err != nil {
				t.Fatal(err)
			}
		}
	}
	seedDelivery(t, ctx, store, other)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.events SET status='failed' WHERE project_id=$1::uuid", other.project); err != nil {
		t.Fatal(err)
	}
	handler := api{throughputReader: store, publicProjectAPI: true}.routes()
	request := func(key, project, path string, expected int) throughputSnapshot {
		t.Helper()
		req := httptest.NewRequest(http.MethodGet, path, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if w.Code != expected {
			t.Fatalf("HTTP %d want %d: %s", w.Code, expected, w.Body.String())
		}
		var result throughputSnapshot
		if expected == 200 {
			if err := json.Unmarshal(w.Body.Bytes(), &result); err != nil {
				t.Fatal(err)
			}
		}
		return result
	}
	path := "/api/v1/delivery-throughput/"
	for _, fixture := range []struct {
		window string
		counts [3]int64
	}{
		{"1h", [3]int64{1, 1, 1}}, {"24h", [3]int64{2, 1, 1}},
		{"7d", [3]int64{2, 1, 2}}, {"30d", [3]int64{3, 1, 2}},
	} {
		got := request(token, tenant.project, path+"?window="+fixture.window, 200)
		if got.Project != tenant.project || got.Window != fixture.window || len(got.Buckets) != throughputWindows[fixture.window].buckets || !got.ObservedAt.Equal(got.End) || got.ServedAt.Before(got.ObservedAt) || got.ObservationAgeMS == nil {
			t.Fatalf("wrong chart %+v", got)
		}
		var totals [3]int64
		for _, bucket := range got.Buckets {
			totals[0] += bucket.Delivered
			totals[1] += bucket.Retried
			totals[2] += bucket.Failed
		}
		if totals != fixture.counts {
			t.Fatalf("%s got %v want %v", fixture.window, totals, fixture.counts)
		}
	}
	request(token, other.project, path, 401)
	request(tenant.key, tenant.project, path, 401)
	request(token, tenant.project, path+"?window=1h&window=30d", 400)
	request(token, tenant.project, path+"?notwindow=1", 400)
	request(token, tenant.project, "/go"+path, 404)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.destinations SET active=false WHERE project_id=$1::uuid", tenant.project); err != nil {
		t.Fatal(err)
	}
	got := request(token, tenant.project, path, 200)
	for _, bucket := range got.Buckets {
		if bucket.Delivered+bucket.Retried+bucket.Failed != 0 {
			t.Fatal("paused destination included")
		}
	}
}
