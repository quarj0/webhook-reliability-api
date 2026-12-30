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

func assertAnalyticsHistogram(t *testing.T, metrics map[string]any, stage string, expected []int) {
	t.Helper()
	dist := metrics["latency"].(map[string]any)[stage].(map[string]any)
	hist := dist["histogram"].([]any)
	bounds := []float64{0, 10, 25, 50, 100, 250, 500, 1000, 5000, 30000}
	if len(hist) != len(bounds) || len(hist) != len(expected) {
		t.Fatalf("incorrect %s histogram length", stage)
	}
	total := 0
	for i, raw := range hist {
		bin := raw.(map[string]any)
		var upper any
		if i+1 < len(bounds) {
			upper = bounds[i+1]
		}
		if len(bin) != 3 || bin["lower_ms"] != bounds[i] ||
			bin["upper_ms"] != upper || bin["count"] != float64(expected[i]) {
			t.Fatalf("incorrect %s bin %d: %v", stage, i, bin)
		}
		total += expected[i]
	}
	if dist["samples"] != float64(total) {
		t.Fatalf("incorrect %s sample count", stage)
	}
}

func TestAdvancedAnalyticsRetainedExactPrivateScope(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 20)
	peer := seedTenant(t, ctx, pool, 20)
	token := "whdr_" + strings.Repeat("a", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + tenant.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)`, tenant.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET config_expires_at=now()+interval '1 day',log_retention_days=90 WHERE id=$1::uuid`, tenant.project); err != nil {
		t.Fatal(err)
	}
	var source, foreignSource string
	for _, item := range []struct {
		project string
		target  *string
	}{{tenant.project, &source}, {peer.project, &foreignSource}} {
		if err := pool.QueryRow(ctx, `INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at) VALUES(gen_random_uuid(),$1::uuid,'fixture',now()+interval '1 day') RETURNING id::text`, item.project).Scan(item.target); err != nil {
			t.Fatal(err)
		}
	}
	now := time.Now().UTC()
	for i, latency := range []int{20, 100, 900} {
		id := seedDelivery(t, ctx, store, tenant)
		stamp := now.Add(-time.Duration(i+1) * time.Hour)
		src := source
		if i == 2 {
			src = foreignSource
		} // corrupt source relation must never expose foreign identity
		if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET status='delivered',created_at=$2,source_id=$3::uuid WHERE id=$1::uuid`, id, stamp, src); err != nil {
			t.Fatal(err)
		}
		if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,receiver_response_us,dispatch_duration_us,finished_at) VALUES($1::uuid,1,200,'delivered',$2::bigint,100,$2::bigint*1000,$2::bigint*1000,$3)`, id, latency, stamp.Add(time.Duration(latency)*time.Millisecond)); err != nil {
			t.Fatal(err)
		}
	}
	failed := seedDelivery(t, ctx, store, tenant)
	stamp := now.Add(-time.Hour)
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET status='failed',created_at=$2 WHERE id=$1::uuid`, failed, stamp); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,receiver_response_us,dispatch_duration_us,finished_at,failure_type) VALUES($1::uuid,1,503,'retry',10,100,NULL,50000,$2,'receiver_http'),($1::uuid,2,NULL,'failed',10,100,NULL,60000,$2,'private-secret-text')`, failed, stamp.Add(time.Second)); err != nil {
		t.Fatal(err)
	}
	previous := seedDelivery(t, ctx, store, tenant)
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET created_at=$2 WHERE id=$1::uuid`, previous, now.Add(-30*time.Hour)); err != nil {
		t.Fatal(err)
	}
	seedDelivery(t, ctx, store, peer)
	handler := api{analyticsReader: store, publicProjectAPI: true, publicV2API: true}.routes()
	request := func(key, project, path string, status int) *httptest.ResponseRecorder {
		t.Helper()
		r := httptest.NewRequest(http.MethodGet, path, nil)
		r.Header.Set("Authorization", "Bearer "+key)
		r.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != status {
			t.Fatalf("analytics expected %d got %d: %s", status, w.Code, w.Body.String())
		}
		return w
	}
	path := privateHistoryV2Base + "advanced-analytics/"
	request(tenant.key, tenant.project, path, 401)
	request(token, peer.project, path, 401)
	request(token, tenant.project, "/api/v2/advanced-analytics/", 404)
	request(token, tenant.project, path+"?window=1h&window=24h", 400)
	response := request(token, tenant.project, path+"?window=24h", 200)
	if response.Header().Get(privateHistoryV2Marker) != "1" {
		t.Fatal("missing private marker")
	}
	var data map[string]any
	if err := json.Unmarshal(response.Body.Bytes(), &data); err != nil {
		t.Fatal(err)
	}
	current := data["current"].(map[string]any)
	events := current["events"].(map[string]any)
	end := current["latency"].(map[string]any)["end_to_end_ms"].(map[string]any)
	attempts := current["attempts"].(map[string]any)
	if events["accepted"] != float64(4) || events["delivered"] != float64(3) || end["samples"] != float64(3) || end["p50"] != float64(100) || end["p95"] != float64(900) || end["p99"] != float64(900) || attempts["retried"] != float64(1) {
		t.Fatalf("incorrect analytics cohort: %s", response.Body.String())
	}
	assertAnalyticsHistogram(t, current, "end_to_end_ms", []int{0, 1, 0, 0, 1, 0, 1, 0, 0, 0})
	assertAnalyticsHistogram(t, current, "dispatch_ms", []int{0, 1, 0, 2, 1, 0, 1, 0, 0, 0})
	assertAnalyticsHistogram(t, current, "receiver_ms", []int{0, 1, 0, 0, 1, 0, 1, 0, 0, 0})
	assertAnalyticsHistogram(t, data["previous"].(map[string]any), "receiver_ms", make([]int, 10))
	if strings.Contains(response.Body.String(), foreignSource) || strings.Contains(response.Body.String(), "private-secret-text") {
		t.Fatal("foreign or raw failure evidence leaked")
	}
	sources := data["sources"].([]any)
	if len(sources) != 1 || sources[0].(map[string]any)["id"] != source {
		t.Fatal("scoped source attribution missing")
	}
	assertAnalyticsHistogram(t, sources[0].(map[string]any), "end_to_end_ms", []int{0, 1, 0, 0, 1, 0, 0, 0, 0, 0})
	assertAnalyticsHistogram(t, data["destinations"].([]any)[0].(map[string]any), "dispatch_ms", []int{0, 1, 0, 2, 1, 0, 1, 0, 0, 0})
	if data["coverage"].(map[string]any)["source_unattributed_events"] != float64(2) {
		t.Fatal("unattributed source count incorrect")
	}
	// Execute the actual capacity branch with a deliberately tiny synthetic
	// threshold instead of filling the hosted test database with 550k rows.
	tiny := strings.ReplaceAll(advancedAnalyticsGo+advancedAnalyticsCore, "550001", "4")
	tiny = strings.ReplaceAll(tiny, "550000", "3")
	var capped []byte
	var invalidState bool
	if err := pool.QueryRow(ctx, tiny, digest[:], tenant.project, "24h", 86400, 14400).Scan(&capped, &invalidState); err != nil || capped != nil || invalidState {
		t.Fatalf("oversized cohort returned incomplete statistics: %v", err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET status='unknown-fixture' WHERE id=$1::uuid`, failed); err != nil {
		t.Fatal(err)
	}
	request(token, tenant.project, path+"?window=24h", 503)
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET status='failed' WHERE id=$1::uuid`, failed); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.api_keys(digest,project_id) VALUES($1,$2::uuid)`, digest[:], tenant.project); err != nil {
		t.Fatal(err)
	}
	request(token, tenant.project, path, 401)
	if _, err := pool.Exec(ctx, `DELETE FROM hookstride_data.api_keys WHERE digest=$1`, digest[:]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET log_retention_days=1 WHERE id=$1::uuid`, tenant.project); err != nil {
		t.Fatal(err)
	}
	response = request(token, tenant.project, path+"?window=7d", 200)
	if err := json.Unmarshal(response.Body.Bytes(), &data); err != nil {
		t.Fatal(err)
	}
	if data["previous"] != nil || data["coverage"].(map[string]any)["current_complete_by_retention"] != false {
		t.Fatal("truncated retention was not reported")
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET config_expires_at=now()-interval '1 minute' WHERE id=$1::uuid`, tenant.project); err != nil {
		t.Fatal(err)
	}
	request(token, tenant.project, path, 401)
}

func TestAdvancedAnalyticsHistogramExactBoundaries(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 64)
	digest := sha256.Sum256([]byte("whdr_"+strings.Repeat("b", 64)+"\x00"+tenant.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest)
		VALUES($1::uuid,$2)`, tenant.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects
		SET config_expires_at=now()+interval '1 day',log_retention_days=90 WHERE id=$1::uuid`, tenant.project); err != nil {
		t.Fatal(err)
	}
	// Actual microsecond values exercise both sides of every boundary.
	values := []int64{0,9999,10000,24999,25000,49999,50000,99999,100000,249999,
		250000,499999,500000,999999,1000000,4999999,5000000,29999999,30000000,60000000}
	stamp := time.Now().UTC().Add(-2*time.Hour).Truncate(time.Microsecond)
	for i, us := range values {
		id := seedDelivery(t, ctx, store, tenant)
		if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events
			SET status='delivered',created_at=$2 WHERE id=$1::uuid`, id, stamp); err != nil {
			t.Fatal(err)
		}
		var receiver *int64
		if i%2 == 0 {
			receiver = &us
		}
		if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.delivery_attempts
			(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,
			  receiver_response_us,dispatch_duration_us,finished_at)
			VALUES($1::uuid,1,200,'delivered',$2,0,$3,$4,$5)`, id, us/1000, receiver, us,
			stamp.Add(time.Duration(us)*time.Microsecond)); err != nil {
			t.Fatal(err)
		}
	}
	raw, err := store.advancedAnalytics(ctx, digest, tenant.project, "24h")
	if err != nil {
		t.Fatal(err)
	}
	var data map[string]any
	if err := json.Unmarshal(raw, &data); err != nil {
		t.Fatal(err)
	}
	for _, metrics := range []map[string]any{data["current"].(map[string]any), data["destinations"].([]any)[0].(map[string]any)} {
		assertAnalyticsHistogram(t, metrics, "end_to_end_ms", []int{2,2,2,2,2,2,2,2,2,2})
		assertAnalyticsHistogram(t, metrics, "dispatch_ms", []int{2,2,2,2,2,2,2,2,2,2})
		assertAnalyticsHistogram(t, metrics, "receiver_ms", []int{1,1,1,1,1,1,1,1,1,1})
	}
}

type analyticsDeadlineReader struct {
	entered chan time.Duration
	release chan struct{}
}

func (s analyticsDeadlineReader) advancedAnalytics(ctx context.Context, _ [32]byte, _, _ string) (json.RawMessage, error) {
	deadline, _ := ctx.Deadline()
	s.entered <- time.Until(deadline)
	select {
	case <-s.release:
		return json.RawMessage(`{}`), nil
	case <-ctx.Done():
		return nil, ctx.Err()
	}
}

func TestAdvancedAnalyticsPrivateRouteBudget(t *testing.T) {
	reader := analyticsDeadlineReader{make(chan time.Duration, 1), make(chan struct{})}
	handler := api{analyticsReader: reader}.routes()
	request := func() *httptest.ResponseRecorder {
		r := httptest.NewRequest(http.MethodGet, privateHistoryV2Base+"advanced-analytics/?window=30d", nil)
		r.Header.Set("Authorization", "Bearer whdr_"+strings.Repeat("a", 64))
		r.Header.Set("X-Hookstride-Project", "00000000-0000-0000-0000-000000000001")
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		return w
	}
	done := make(chan *httptest.ResponseRecorder, 1)
	go func() { done <- request() }()
	defer close(reader.release)
	select {
	case budget := <-reader.entered:
		if budget < 17*time.Second || budget > 18*time.Second {
			t.Fatalf("incorrect advanced context budget %s", budget)
		}
	case <-time.After(time.Second):
		t.Fatal("private route did not enter reader")
	}
	if w := request(); w.Code != 503 || w.Header().Get("Retry-After") != "1" {
		t.Fatalf("wrong concurrent response: %d %s", w.Code, w.Body.String())
	}
}

func TestAdvancedAnalyticsLargeRetainedCohort(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 20)
	digest := sha256.Sum256([]byte(tenant.project))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)", tenant.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET config_expires_at=now()+interval '1 day',log_retention_days=90 WHERE id=$1::uuid", tenant.project); err != nil {
		t.Fatal(err)
	}
	// A quiet last hour followed by a dense retained cohort. Exercise the
	// same aggregate and joins as the dashboard without sending webhooks.
	_, err := pool.Exec(ctx, `WITH seeded AS (
		INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload,status,created_at)
		SELECT $1::uuid,$2::uuid,'test','{}','delivered',now()-interval '4 hours'
		FROM generate_series(1,15331) RETURNING id,created_at
	)
	INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,receiver_response_us,dispatch_duration_us,finished_at)
	SELECT id,1,200,'delivered',300,100,200000,250000,created_at+interval '300 milliseconds' FROM seeded`, tenant.project, tenant.endpoints[0])
	if err != nil {
		t.Fatal(err)
	}
	store := postgresStore{pool}
	for _, window := range []string{"1h", "7d"} {
		raw, err := store.advancedAnalytics(ctx, digest, tenant.project, window)
		if err != nil {
			t.Fatal(err)
		}
		var report struct {
			Current struct {
				Events   struct{ Accepted, Delivered int }
				Attempts struct{ Total int }
			}
		}
		if err := json.Unmarshal(raw, &report); err != nil {
			t.Fatal(err)
		}
		want := 15331
		if window == "1h" {
			want = 0
		}
		if report.Current.Events.Accepted != want || report.Current.Events.Delivered != want || report.Current.Attempts.Total != want {
			t.Fatalf("%s: %+v", window, report.Current)
		}
	}
}
