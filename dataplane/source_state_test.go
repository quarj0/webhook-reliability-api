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

func TestManagedSourceStateRequiresScopedRevisionAndPreservesHistory(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 20)
	peer := seedTenant(t, ctx, pool, 20)
	token := "whdr_" + strings.Repeat("c", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + tenant.project))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1,$2)", tenant.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET config_expires_at=statement_timestamp()+interval '5 minutes' WHERE id=$1", tenant.project); err != nil {
		t.Fatal(err)
	}
	// Use the tenant ID as a deterministic fixture source ID.
	id := tenant.project
	handler := api{sourceStateReader: store, managedSources: &managedInboundSources{project: tenant.project}, publicManagedIngress: true}.routes()
	request := func(key, project, source string, expected int) sourceStateSnapshot {
		t.Helper()
		req := httptest.NewRequest(http.MethodGet, "/api/v1/inbound-sources/"+source+"/state/", nil)
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if w.Code != expected {
			t.Fatalf("HTTP %d want %d: %s", w.Code, expected, w.Body.String())
		}
		var result sourceStateSnapshot
		if expected == 200 {
			if err := json.Unmarshal(w.Body.Bytes(), &result); err != nil {
				t.Fatal(err)
			}
		}
		return result
	}
	empty := request(token, tenant.project, id, 200)
	if empty.Revision != nil || empty.Paused || empty.Published || empty.HasHistory {
		t.Fatalf("false observation %+v", empty)
	}
	revision := time.Now().UTC().Truncate(time.Microsecond)
	if _, err := pool.Exec(ctx, `
	    INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at,control_revision)
	    VALUES($1,$1,$2,statement_timestamp()+interval '1 minute',$3)`, id, []byte("encrypted-fixture"), revision); err != nil {
		t.Fatal(err)
	}
	active := request(token, tenant.project, id, 200)
	if active.Revision == nil || !active.Revision.Equal(revision) || !active.Published || active.Paused {
		t.Fatalf("bad active acknowledgement %+v", active)
	}
	if _, err := pool.Exec(ctx, `
	    UPDATE hookstride_data.inbound_source_configs SET config=''::bytea,expires_at=statement_timestamp(),control_revision=$2
	    WHERE id=$1`, id, revision.Add(time.Second)); err != nil {
		t.Fatal(err)
	}
	// A different tenant's same source UUID must not count as retained history.
	if _, err := pool.Exec(ctx, `
	    INSERT INTO hookstride_data.inbound_receipts(project_id,source_id,external_id,fingerprint,routed)
	    VALUES($1,$2,'other',$3,1)`, peer.project, id, make([]byte, 32)); err != nil {
		t.Fatal(err)
	}
	paused := request(token, tenant.project, id, 200)
	if paused.Revision == nil || !paused.Revision.Equal(revision.Add(time.Second)) || paused.Published || !paused.Paused || paused.HasHistory {
		t.Fatalf("invalid pause result %+v", paused)
	}
	if _, err := pool.Exec(ctx, `
	    INSERT INTO hookstride_data.inbound_receipts(project_id,source_id,external_id,fingerprint,routed)
	    VALUES($1,$1,'own',$2,0)`, id, make([]byte, 32)); err != nil {
		t.Fatal(err)
	}
	if !request(token, tenant.project, id, 200).HasHistory {
		t.Fatal("receipt without delivery must retain source")
	}
	request(token, peer.project, id, 401)
	request(tenant.key, tenant.project, id, 401)
}
