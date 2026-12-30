package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestProductionDashboardV3HTTPRestrictedPG(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_DASHBOARD_V3_TEST_DSN")
	if dsn == "" {
		t.Skip("disposable restricted dashboard fixture not configured")
	}
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil || cfg.ConnConfig.Host != "127.0.0.1" ||
		cfg.ConnConfig.Database != "hookstride_production_fixture" || cfg.ConnConfig.User != productionAPILogin {
		t.Fatal("unexpected restricted dashboard fixture")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	if err := checkProductionDashboardV3Contract(ctx, pool); err != nil {
		t.Fatal(err)
	}
	adminCfg, err := pgxpool.ParseConfig(os.Getenv("DATABASE_URL"))
	if err != nil || adminCfg.ConnConfig.Host != "127.0.0.1" || adminCfg.ConnConfig.Database != "hookstride_production_fixture" || adminCfg.ConnConfig.User != "ci" {
		t.Fatal("unexpected disposable dashboard owner")
	}
	admin, err := pgxpool.NewWithConfig(ctx, adminCfg)
	if err != nil {
		t.Fatal(err)
	}
	defer admin.Close()
	project := "11000000-0000-4000-8000-000000000001"
	foreign := "11000000-0000-4000-8000-000000000007"
	rawToken := "whdr_" + strings.Repeat("ab", 32)
	digest := sha256.Sum256([]byte(rawToken + "\x00" + project))
	if _, err := admin.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)", project, digest[:]); err != nil {
		t.Fatal("fixture did not restore exact dashboard key", err)
	}
	handler := api{dashboardV3: postgresStore{pool}, publicV2API: true}.routes()
	hit := func(path, scope, token string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodGet, path, nil)
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("X-Hookstride-Project", scope)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		return w
	}
	check := func(path string) map[string]json.RawMessage {
		t.Helper()
		resp := hit(path, project, rawToken)
		if resp.Code != 200 || resp.Header().Get("X-Hookstride-Private-History-V2") != "1" ||
			resp.Header().Get("X-Hookstride-Data-Plane") != "go" || resp.Header().Get("Cache-Control") != "no-store" {
			t.Fatal("private dashboard read refused", path, resp.Code, resp.Body.String())
		}
		var body map[string]json.RawMessage
		if json.Unmarshal(resp.Body.Bytes(), &body) != nil {
			t.Fatal("invalid bounded dashboard wire body")
		}
		return body
	}
	queue := "/internal/v2/history/events/dead-letter/?limit=3&offset=0"
	data := check(queue)
	if string(data["queue"]) != `"dead-letter"` || string(data["count"]) != "7" {
		t.Fatal("actionable queue marker/count mismatch")
	}
	metrics := check("/internal/v2/history/delivery-metrics/?days=1")
	var q map[string]json.RawMessage
	if json.Unmarshal(metrics["queue"], &q) != nil || string(q["failed"]) != "7" || len(metrics["events"]) == 0 || len(metrics["trend"]) == 0 {
		t.Fatal("canonical metrics did not preserve actionable queue and historical aggregates")
	}
	paidMetrics := check("/internal/v2/history/delivery-metrics/?days=30")
	if paidMetrics["authority"] != nil || paidMetrics["entitlement_retention_days"] != nil {
		t.Fatal("private authority tuple escaped wire projection")
	}
	analytics := check("/internal/v2/history/advanced-analytics/?window=1h")
	if string(analytics["environment"]) != `"production"` || string(analytics["window"]) != `"1h"` {
		t.Fatal("analytics scope mismatch")
	}
	var target string
	if err := admin.QueryRow(ctx, "SELECT id::text FROM hookstride_data.workspace_escrow_authority WHERE singleton").Scan(&target); err != nil {
		t.Fatal(err)
	}
	scopeHash := sha256.Sum256([]byte(project))
	params := url.Values{
		"workspace":  {"44000000-0000-4000-8000-000000000001"},
		"allocation": {"55000000-0000-4000-8000-000000000001"},
		"target":     {target}, "handoff": {"66000000-0000-4000-8000-000000000001"},
		"epoch": {"1"}, "scope_hash": {hex.EncodeToString(scopeHash[:])},
	}
	allowance := check("/internal/v2/history/workspace-allowance/?" + params.Encode())
	if string(allowance["consumed"]) != "13" || string(allowance["allocated"]) != "1000" {
		t.Fatal("allowance receipt changed committed counters")
	}
	posture := check("/internal/v2/history/delivery-security/?handoff=66000000-0000-4000-8000-000000000001")
	if string(posture["runtime_verification"]) != `"not_attested"` || string(posture["observed_at"]) != "null" {
		t.Fatal("posture fabricated worker observation")
	}
	if resp := hit(queue, foreign, rawToken); resp.Code != 401 {
		t.Fatal("foreign project accepted", resp.Code)
	}
	if resp := hit(queue, project, "whrk_fixture_customer"); resp.Code != 401 {
		t.Fatal("ordinary key reached private route", resp.Code)
	}
	for _, path := range []string{queue + "&limit=4", queue + "&status=failed", "/internal/v2/history/delivery-metrics/?days=2"} {
		if resp := hit(path, project, rawToken); resp.Code != 400 {
			t.Fatal("invalid filters reached private read", resp.Code)
		}
	}
	for _, path := range []string{"/api/v2/advanced-analytics/?window=1h", "/go/api/v1/workspace-allowance/", "/api/v2/events/dead-letter/?limit=3&offset=0"} {
		resp := hit(path, project, rawToken)
		if resp.Code == 200 || resp.Header().Get("X-Hookstride-Private-History-V2") != "" {
			t.Fatal("public alias exposed private V3 route")
		}
	}
}
