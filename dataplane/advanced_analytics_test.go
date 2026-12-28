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
	if strings.Contains(response.Body.String(), foreignSource) || strings.Contains(response.Body.String(), "private-secret-text") {
		t.Fatal("foreign or raw failure evidence leaked")
	}
	sources := data["sources"].([]any)
	if len(sources) != 1 || sources[0].(map[string]any)["id"] != source {
		t.Fatal("scoped source attribution missing")
	}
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
