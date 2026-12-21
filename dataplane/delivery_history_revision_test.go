package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"testing"
)

func TestDeliveryHistoryRevisionScopeAndChanges(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 20)
	foreign := seedTenant(t, ctx, pool, 20)
	token := "whdr_" + strings.Repeat("a", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)`, owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	mux := api{reads: store, publicProjectAPI: true, publicV2API: true}.routes()
	path := "/api/v1/delivery-history-revision/"
	request := func(key, project, route string, expected int) string {
		t.Helper()
		req := httptest.NewRequest(http.MethodGet, route, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, req)
		if w.Code != expected {
			t.Fatalf("got %d want %d: %s", w.Code, expected, w.Body.String())
		}
		if expected != 200 {
			return ""
		}
		var result deliveryHistoryRevision
		var fields map[string]any
		if json.Unmarshal(w.Body.Bytes(), &result) != nil || json.Unmarshal(w.Body.Bytes(), &fields) != nil || len(fields) != 2 || result.Project != project || !regexp.MustCompile(`^[a-f0-9]{64}$`).MatchString(result.Revision) || !strings.Contains(w.Header().Get("Cache-Control"), "no-store") {
			t.Fatalf("invalid opaque scoped revision %s", w.Body.String())
		}
		return result.Revision
	}
	before := request(token, owner.project, path, 200)
	seedDelivery(t, ctx, store, foreign)
	if got := request(token, owner.project, path, 200); got != before {
		t.Fatal("foreign event affected revision")
	}
	id := seedDelivery(t, ctx, store, owner)
	inserted := request(token, owner.project, path, 200)
	if inserted == before {
		t.Fatal("new event did not invalidate history")
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET status='delivered' WHERE id=$1::uuid`, id); err != nil {
		t.Fatal(err)
	}
	updated := request(token, owner.project, path, 200)
	if updated == inserted || request(token, owner.project, path, 200) != updated {
		t.Fatal("delivery update did not change/stabilize revision")
	}
	// Deleting old retained rows must also invalidate, even while newer rows remain.
	var transient string
	if err := pool.QueryRow(ctx, `INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload)
		VALUES($1::uuid,$2::uuid,'fixture.retention','{}'::jsonb) RETURNING id::text`, owner.project, owner.endpoints[0]).Scan(&transient); err != nil {
		t.Fatal(err)
	}
	beforeDelete := request(token, owner.project, path, 200)
	if _, err := pool.Exec(ctx, `DELETE FROM hookstride_data.events WHERE id=$1::uuid`, transient); err != nil {
		t.Fatal(err)
	}
	if request(token, owner.project, path, 200) == beforeDelete {
		t.Fatal("retention did not invalidate history")
	}
	request(token, foreign.project, path, 401)
	request(owner.key, owner.project, path, 401)
	request(token, owner.project, path+"?cursor=1", 400)
	request(token, owner.project, "/go"+path, 404)
	request(token, owner.project, "/api/v2/delivery-history-revision/", 404)
	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, `ALTER TABLE hookstride_data.projects DROP CONSTRAINT go_project_environment_production_only`); err != nil {
		t.Fatal(err)
	}
	if _, err := tx.Exec(ctx, `UPDATE hookstride_data.projects SET environment='testing' WHERE id=$1::uuid`, owner.project); err != nil {
		t.Fatal(err)
	}
	if _, err := readDeliveryHistoryRevision(ctx, tx, digest, owner.project); !errors.Is(err, errAuthorization) {
		t.Fatalf("Testing revision must be denied: %v", err)
	}
	if err := tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `DELETE FROM hookstride_data.dashboard_read_keys WHERE project_id=$1::uuid`, owner.project); err != nil {
		t.Fatal(err)
	}
	request(token, owner.project, path, 401)
}
