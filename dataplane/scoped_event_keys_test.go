package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestScopedEventKeyProductionFence(t *testing.T) {
	t.Run("aliases-share-capacity", TestScopedCapabilityAliasesShareCapacity)
	ctx, pool := deliveryTestDatabase(t)
	owner := seedTenant(t, ctx, pool, 20)
	foreign := seedTenant(t, ctx, pool, 20)
	store := postgresStore{pool}
	handler := (api{publicProjectAPI: true, publicV2API: true, writes: store, reads: store,
		admission:                newRuntimeAdmission(store, false),
		scopedKeyCapability:      store.scopedEventKeyCapability,
		scopedProjectCapability:  store.scopedProjectKeyCapability,
		scopedResourceCapability: store.scopedResourceKeyCapability,
		metrics:                  newCachedDeliveryMetrics(store),
	}).routes()
	send := func(method, path, token, project, idem, body string, want int) []byte {
		t.Helper()
		req := httptest.NewRequest(method, path, strings.NewReader(body))
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Idempotency-Key", idem)
		req.Header.Set("X-Hookstride-Project", project)
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != want {
			t.Fatalf("%s %s: %d want %d: %s", method, path, rec.Code, want, rec.Body)
		}
		marker := rec.Header().Get("X-Hookstride-Private-Scoped-Key-V2")
		if strings.HasPrefix(path, "/internal/v2/scoped-key-capabilities/") {
			if marker != "1" || rec.Header().Get("X-Hookstride-Data-Plane") != "go" {
				t.Fatal("private scoped receipt lost canonical marker")
			}
		} else if marker != "" {
			t.Fatal("private receipt marker escaped canonical route")
		}
		return rec.Body.Bytes()
	}
	write := "whrks_" + strings.ReplaceAll(owner.project, "-", "")[:16] + "_" + strings.Repeat("b", 43)
	read := "whrks_" + strings.ReplaceAll(foreign.project, "-", "")[:16] + "_" + strings.Repeat("d", 43)
	rawWrite := sha256.Sum256([]byte(write))
	// Simulate an old publisher that projected the raw digest as legacy NULL.
	// This must not authorize the distinct family even on the new reader.
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.api_keys(digest,project_id)
        VALUES($1,$2::uuid)`, rawWrite[:], owner.project); err != nil {
		t.Fatal(err)
	}
	body := fmt.Sprintf(`{"endpoint":%q,"event_type":"scoped.fixture","payload":{}}`, owner.endpoints[0])
	const path = "/api/v2/events/"
	send("POST", path, write, "", "raw-digest", body, 401)

	insert := func(token string, scopes []string) [32]byte {
		t.Helper()
		raw := sha256.Sum256([]byte(token))
		projected := sha256.Sum256(append([]byte("hookstride:scoped-event-key:v1\x00"), raw[:]...))
		if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.api_keys (digest,project_id,scopes)
            VALUES($1,$2::uuid,$3)`, projected[:], owner.project, scopes); err != nil {
			t.Fatal(err)
		}
		return projected
	}
	writerDigest := insert(write, []string{"events:write"})
	readerDigest := insert(read, []string{"events:read"})
	legacyAlias := strings.Replace(write, "whrks_", "whrk_", 1)
	send("POST", path, legacyAlias, "", "legacy-alias", body, 401)
	send("POST", path, "whrks_malformed", "", "malformed", body, 401)
	aliasDigest := sha256.Sum256([]byte(legacyAlias))
	// Even if the HTTP/authentication tier is bypassed, transaction-level
	// authorization must reject the alias or a real reader doing a write.
	for _, digest := range [][32]byte{aliasDigest, readerDigest} {
		for _, detail := range []bool{true, false} {
			_, _, err := store.accept(ctx, digest, acceptance{
				WithDetail: detail, Key: "transaction-denied",
				Deliveries: []delivery{{owner.endpoints[0], "scope.denied", json.RawMessage(`{}`)}},
			})
			if !errors.Is(err, errAuthorization) {
				t.Fatalf("transaction authorization: %v", err)
			}
		}
	}
	var result struct{ ID string }
	if err := json.Unmarshal(send("POST", path, write, "", "own", body, 201), &result); err != nil || result.ID == "" {
		t.Fatalf("invalid acceptance: %v", err)
	}
	// Observe each lease renewal from a separate request while the
	// publisher transaction is open and again after its atomic commit.
	checkDuplicate := func() {
		t.Helper()
		var duplicate struct{ ID string }
		if err := json.Unmarshal(send("POST", path, write, "", "own", body, 200), &duplicate); err != nil || duplicate.ID != result.ID {
			t.Fatalf("renewal lost idempotency: %v", err)
		}
	}
	for cycle := 0; cycle < 3; cycle++ {
		tx, err := pool.Begin(ctx)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := tx.Exec(ctx, `INSERT INTO hookstride_data.api_keys(digest,project_id,scopes,expires_at)
			VALUES($1,$2::uuid,ARRAY['events:write'],now()+interval '120 seconds')
			ON CONFLICT (digest) DO UPDATE SET expires_at=EXCLUDED.expires_at, revoked_at=NULL
			WHERE api_keys.project_id=EXCLUDED.project_id AND api_keys.scopes IS NOT DISTINCT FROM EXCLUDED.scopes`, writerDigest[:], owner.project); err != nil {
			_ = tx.Rollback(ctx)
			t.Fatal(err)
		}
		committed := make(chan error, 1)
		go func() {
			time.Sleep(20 * time.Millisecond)
			committed <- tx.Commit(ctx)
		}()
		checkDuplicate()
		if err := <-committed; err != nil {
			t.Fatal(err)
		}
		checkDuplicate()
	}

	send("POST", path, write, "", "own", body, 200)
	send("GET", path+result.ID+"/", read, "", "", "", 200)
	send("GET", path+result.ID+"/", write, "", "", "", 404)
	send("POST", path, read, "", "denied", body, 401)
	send("POST", path+result.ID+"/replay/", write, "", "replay-denied", "", 401)
	send("GET", "/api/v2/stats/", read, "", "", "", 401)
	send("GET", "/api/v2/events/export/?export_type=json", read, "", "", "", 401)
	send("POST", path, write, "", "foreign", fmt.Sprintf(`{"endpoint":%q,"event_type":"fixture","payload":{}}`, foreign.endpoints[0]), 400)
	send("GET", path+result.ID+"/", foreign.key, "", "", "", 404)
	// Explicit grants cannot change or broaden, including via bulk SQL.
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.api_keys SET scopes=NULL WHERE digest=$1", writerDigest[:]); err == nil {
		t.Fatal("scoped credential silently downgraded to legacy")
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.api_keys(digest,project_id,scopes)
        VALUES($1,$2::uuid,ARRAY['secrets:rotate'])`, make([]byte, 32), owner.project); err == nil {
		t.Fatal("independent staged grant unexpectedly issuable")
	}

	// Scoped issuance capability is private and only for the exact fresh
	// commissioned publisher generation. No real workspace or user data.
	dashboardToken := "whdr_" + strings.Repeat("f", 64)
	dashboardDigest := sha256.Sum256([]byte(dashboardToken + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest)
        VALUES($1::uuid,$2)`, owner.project, dashboardDigest[:]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at)
        VALUES($1::uuid,now()+interval '1 hour')`, owner.project); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET config_generation=1,
        config_expires_at=now()+interval '5 minutes' WHERE id=$1::uuid`, owner.project); err != nil {
		t.Fatal(err)
	}
	const cap = "/api/v1/scoped-event-key-capability/"
	send("GET", cap, dashboardToken, owner.project, "", "", 401)
	send("GET", "/internal/v2/scoped-key-capabilities/event/", dashboardToken, owner.project, "", "", 401)
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET scoped_event_key_generation=config_generation
        WHERE id=$1::uuid`, owner.project); err != nil {
		t.Fatal(err)
	}
	var available struct{ Available bool }
	if err := json.Unmarshal(send("GET", cap, dashboardToken, owner.project, "", "", 200), &available); err != nil || !available.Available {
		t.Fatalf("exact capability unavailable: %v", err)
	}
	send("GET", cap, dashboardToken, foreign.project, "", "", 401)
	send("GET", cap, read, owner.project, "", "", 401)
	if err := json.Unmarshal(send("GET", "/internal/v2/scoped-key-capabilities/event/", dashboardToken, owner.project, "", "", 200), &available); err != nil || !available.Available {
		t.Fatalf("canonical private event capability unavailable: %v", err)
	}
	send("GET", "/internal/v2/scoped-key-capabilities/event/", dashboardToken, foreign.project, "", "", 401)
	send("GET", "/internal/v2/scoped-key-capabilities/event/", read, owner.project, "", "", 401)
	send("GET", "/go/api/v1/scoped-event-key-capability/", dashboardToken, owner.project, "", "", 404)
	send("GET", "/api/v2/scoped-event-key-capability/", dashboardToken, owner.project, "", "", 404)
	const capV2 = "/api/v1/scoped-project-key-capability/"
	send("GET", capV2, dashboardToken, owner.project, "", "", 401)
	send("GET", "/internal/v2/scoped-key-capabilities/project/", dashboardToken, owner.project, "", "", 401)
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET scoped_project_key_generation=config_generation
        WHERE id=$1::uuid`, owner.project); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(send("GET", capV2, dashboardToken, owner.project, "", "", 200), &available); err != nil || !available.Available {
		t.Fatalf("exact v2 capability unavailable: %v", err)
	}
	send("GET", capV2, dashboardToken, foreign.project, "", "", 401)
	send("GET", capV2, read, owner.project, "", "", 401)
	if err := json.Unmarshal(send("GET", "/internal/v2/scoped-key-capabilities/project/", dashboardToken, owner.project, "", "", 200), &available); err != nil || !available.Available {
		t.Fatalf("canonical private project capability unavailable: %v", err)
	}
	send("GET", "/internal/v2/scoped-key-capabilities/project/", dashboardToken, foreign.project, "", "", 401)
	send("GET", "/internal/v2/scoped-key-capabilities/project/", read, owner.project, "", "", 401)
	send("GET", "/go/api/v1/scoped-project-key-capability/", dashboardToken, owner.project, "", "", 404)
	send("GET", "/api/v2/scoped-project-key-capability/", dashboardToken, owner.project, "", "", 404)
	const capV3 = "/api/v1/scoped-resource-key-capability/"
	send("GET", capV3, dashboardToken, owner.project, "", "", 401)
	send("GET", "/internal/v2/scoped-key-capabilities/resource/", dashboardToken, owner.project, "", "", 401)
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET scoped_resource_key_generation=config_generation
        WHERE id=$1::uuid`, owner.project); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(send("GET", capV3, dashboardToken, owner.project, "", "", 200), &available); err != nil || !available.Available {
		t.Fatalf("exact v3 capability unavailable: %v", err)
	}
	send("GET", capV3, dashboardToken, foreign.project, "", "", 401)
	send("GET", capV3, read, owner.project, "", "", 401)
	if err := json.Unmarshal(send("GET", "/internal/v2/scoped-key-capabilities/resource/", dashboardToken, owner.project, "", "", 200), &available); err != nil || !available.Available {
		t.Fatalf("canonical private resource capability unavailable: %v", err)
	}
	send("GET", "/internal/v2/scoped-key-capabilities/resource/", dashboardToken, foreign.project, "", "", 401)
	send("GET", "/internal/v2/scoped-key-capabilities/resource/", read, owner.project, "", "", 401)
	send("GET", "/go/api/v1/scoped-resource-key-capability/", dashboardToken, owner.project, "", "", 404)
	send("GET", "/api/v2/scoped-resource-key-capability/", dashboardToken, owner.project, "", "", 404)
	management := "whrks_" + strings.ReplaceAll(owner.project, "-", "")[:16] + "_" + strings.Repeat("f", 43)
	insert(management, []string{"alerts:read", "destinations:write", "routes:read", "sources:write", "usage:read"})
	send("POST", path, management, "", "management-cannot-send", body, 401)
	send("GET", path+result.ID+"/", management, "", "", "", 404)
	for _, invalid := range [][]string{{}, {"usage:read", "usage:read"}, {"usage:read", "alerts:read"}, {"*"}} {
		if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.api_keys(digest,project_id,scopes) VALUES($1,$2::uuid,$3)`, make([]byte, 32), owner.project, invalid); err == nil {
			t.Fatal("noncanonical scope set accepted")
		}
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET config_generation=2 WHERE id=$1::uuid`, owner.project); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(send("GET", cap, dashboardToken, owner.project, "", "", 200), &available); err != nil || available.Available {
		t.Fatalf("stale publisher generation incorrectly available: %v", err)
	}
	for _, kind := range []string{"event", "project", "resource"} {
		if err := json.Unmarshal(send("GET", "/internal/v2/scoped-key-capabilities/"+kind+"/", dashboardToken, owner.project, "", "", 200), &available); err != nil || available.Available {
			t.Fatalf("stale canonical %s receipt incorrectly available: %v", kind, err)
		}
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET scoped_event_key_generation=config_generation
        WHERE id=$1::uuid`, owner.project); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(send("GET", capV2, dashboardToken, owner.project, "", "", 200), &available); err != nil || available.Available {
		t.Fatalf("v1 publisher incorrectly attested v2: %v", err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.api_keys SET revoked_at=now()
        WHERE digest=$1`, writerDigest[:]); err != nil {
		t.Fatal(err)
	}
	send("POST", path, write, "", "revoked", body, 401)
	var accepted, foreignEvents int
	if err := pool.QueryRow(ctx, `SELECT
      (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
      (SELECT count(*) FROM hookstride_data.events WHERE project_id=$2::uuid)`,
		owner.project, foreign.project).Scan(&accepted, &foreignEvents); err != nil || accepted != 1 || foreignEvents != 0 {
		t.Fatalf("scope denial affected durable events: %d/%d err=%v", accepted, foreignEvents, err)
	}

	// Verify real v2 grant subsets through the validated schema and public HTTP
	// digest path, not the disposable SQL-fence relaxation used by other tests.
	replay := "whrks_" + strings.ReplaceAll(owner.project, "-", "")[:16] + "_" + strings.Repeat("e", 43)
	metrics := "whrks_" + strings.ReplaceAll(owner.project, "-", "")[:16] + "_" + strings.Repeat("g", 43)
	replayDigest := insert(replay, []string{"events:replay"})
	metricsDigest := insert(metrics, []string{"metrics:read"})
	send("GET", "/api/v2/stats/", metrics, "", "", "", 200)
	send("GET", "/api/v2/delivery-metrics/", metrics, "", "", "", 200)
	send("GET", path, metrics, "", "", "", 401)
	send("GET", path+result.ID+"/", replay, "", "", "", 404)
	send("POST", path, replay, "", "replay-cannot-send", body, 401)
	send("POST", path+result.ID+"/replay/", metrics, "", "metrics-cannot-replay", "", 401)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.events SET status='failed' WHERE id=$1::uuid", result.ID); err != nil {
		t.Fatal(err)
	}
	send("POST", path+result.ID+"/replay/", replay, "", "only-replay", "", 201)
	send("POST", path+result.ID+"/replay/", replay, "", "only-replay", "", 200)
	foreignEvent := seedDelivery(t, ctx, store, foreign)
	send("POST", path+foreignEvent+"/replay/", replay, "", "foreign-replay", "", 404)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.api_keys SET expires_at=now()-interval '1 second' WHERE digest=$1", metricsDigest[:]); err != nil {
		t.Fatal(err)
	}
	send("GET", "/api/v2/stats/", metrics, "", "", "", 401)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.api_keys SET revoked_at=now() WHERE digest=$1", replayDigest[:]); err != nil {
		t.Fatal(err)
	}
	send("POST", path+result.ID+"/replay/", replay, "", "revoked-replay", "", 401)
}

func TestScopedCapabilityAliasesShareCapacity(t *testing.T) {
	entered := make(chan struct{}, 2)
	release := make(chan struct{})
	defer close(release)
	handler := (api{scopedKeyCapability: func(ctx context.Context, _ [32]byte, _ string) (bool, error) {
		entered <- struct{}{}
		select {
		case <-release:
			return true, nil
		case <-ctx.Done():
			return false, ctx.Err()
		}
	}}).routes()
	request := func(path string) *httptest.ResponseRecorder {
		req := httptest.NewRequest("GET", path, nil)
		req.Header.Set("Authorization", "Bearer whdr_"+strings.Repeat("f", 64))
		req.Header.Set("X-Hookstride-Project", "10000000-0000-4000-8000-000000000001")
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		return rec
	}
	for range 2 {
		go request("/api/v1/scoped-event-key-capability/")
		select {
		case <-entered:
		case <-time.After(time.Second):
			t.Fatal("legacy receipt handler did not acquire bounded slot")
		}
	}
	rec := request("/internal/v2/scoped-key-capabilities/event/")
	if rec.Code != 503 || rec.Header().Get("X-Hookstride-Private-Scoped-Key-V2") != "1" {
		t.Fatalf("canonical receipt bypassed shared capacity: %d", rec.Code)
	}
}
