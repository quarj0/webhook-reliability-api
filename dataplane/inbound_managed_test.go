package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestRuntimeFleetIngressSelection(t *testing.T) {
	key := base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{11}, 32))
	managed, err := configureRuntimeManagedInbound(nil, "", key, true, true, true, false)
	if err != nil || managed == nil || !managed.commissioned || managed.project != "" {
		t.Fatalf("fleet receiver was not selected: %v", err)
	}
	for _, tc := range []struct {
		project, key string
		v2, ingress, private bool
	}{
		{"pilot", key, true, true, false},
		{"", key, false, true, false},
		{"", key, true, false, false},
		{"", key, true, true, true},
		{"", "", true, true, false},
	} {
		if _, err := configureRuntimeManagedInbound(nil, tc.project, tc.key, true, tc.v2, tc.ingress, tc.private); err == nil {
			t.Fatal("unsafe fleet ingress configuration accepted")
		}
	}
}

func TestCommissionedManagedInboundIsolation(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	key := base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{11}, 32))
	managed, err := configureRuntimeManagedInbound(pool, "", key, true, true, true, false)
	if err != nil {
		t.Fatal(err)
	}
	exec := func(stmt string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, stmt, args...); err != nil {
			t.Fatal(err)
		}
	}
	seal := func(source inboundSource, project string) []byte {
		t.Helper()
		body, err := json.Marshal(source)
		if err != nil {
			t.Fatal(err)
		}
		nonce := make([]byte, managed.cipher.NonceSize())
		if _, err := rand.Read(nonce); err != nil {
			t.Fatal(err)
		}
		return managed.cipher.Seal(nonce, nonce, body, []byte("hookstride:go-inbound:v1:"+project+":"+source.ID))
	}
	fixture := func(secret string) inboundSource {
		t.Helper()
		tenant := seedTenant(t, ctx, pool, 8)
		s := inboundSource{ID: tenant.endpoints[1], Project: tenant.project, Provider: "shopify", Secret: secret, Routes: []inboundRoute{{Pattern: "*", Destination: tenant.endpoints[0]}}}
		exec("UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '5 min' WHERE id=$1", s.Project)
		exec("INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at) VALUES($1,$2,$3,clock_timestamp()+interval '5 min')", s.ID, s.Project, seal(s, s.Project))
		return s
	}
	a := fixture("fixture-shopify-signing-key-a")
	b := fixture("fixture-shopify-signing-key-b")
	acceptor := newGroupedIntake(postgresStore{pool})
	routes := (api{managedSources: managed, publicManagedIngress: true, publicV2API: true, inbound: acceptor}).routes()
	check := func(source inboundSource, secret string, id, want int) {
		t.Helper()
		body := []byte(fmt.Sprintf(`{"id":%d}`, id))
		mac := hmac.New(sha256.New, []byte(secret))
		mac.Write(body)
		req := httptest.NewRequest(http.MethodPost, "/ingest/v2/"+source.ID+"/", bytes.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Shopify-Hmac-Sha256", base64.StdEncoding.EncodeToString(mac.Sum(nil)))
		rr := httptest.NewRecorder()
		routes.ServeHTTP(rr, req)
		if rr.Code != want {
			t.Fatalf("status=%d want=%d: %s", rr.Code, want, rr.Body.String())
		}
	}
	check(a, a.Secret, 1, http.StatusNotFound)
	legacy, err := configureManagedInbound(pool, a.Project, key)
	if err != nil {
		t.Fatal(err)
	}
	if _, ok, err := legacy.get(ctx, a.ID); !ok || err != nil {
		t.Fatalf("legacy source: %v %v", ok, err)
	}
	if _, ok, err := legacy.get(ctx, b.ID); ok || err != nil {
		t.Fatalf("legacy scope changed: %v %v", ok, err)
	}
	exec("INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at,prepared_allocation_id) VALUES($1,clock_timestamp()+interval '5 min',gen_random_uuid())", a.Project)
	check(a, a.Secret, 1, http.StatusNotFound)
	exec("UPDATE hookstride_data.managed_inbound_authority SET prepared_allocation_id=NULL WHERE project_id=$1", a.Project)
	exec("INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) VALUES($1,clock_timestamp()+interval '5 min')", b.Project)
	check(b, a.Secret, 1, http.StatusUnauthorized)
	for _, s := range []inboundSource{a, b} {
		check(s, s.Secret, 1, http.StatusOK)
		var count int
		if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.events WHERE project_id=$1 AND destination_id=$2", s.Project, s.Routes[0].Destination).Scan(&count); err != nil || count != 1 {
			t.Fatalf("want exactly one isolated delivery: %d %v", count, err)
		}
	}
	exec("UPDATE hookstride_data.inbound_source_configs SET config=$2 WHERE id=$1", b.ID, seal(b, a.Project))
	if _, ok, err := managed.get(ctx, b.ID); ok || err == nil {
		t.Fatal("source registered under other project's AAD decoded")
	}
	exec("UPDATE hookstride_data.inbound_source_configs SET config=$2 WHERE id=$1", b.ID, seal(b, b.Project))
	loaded, ok, err := managed.get(ctx, b.ID)
	if !ok || err != nil {
		t.Fatalf("could not read commissioned source: %v %v", ok, err)
	}
	msg, err := parseInbound(loaded, []byte(`{"id":2}`))
	if err != nil {
		t.Fatal(err)
	}
	exec("UPDATE hookstride_data.managed_inbound_authority SET prepared_allocation_id=gen_random_uuid() WHERE project_id=$1", b.Project)
	if _, err := acceptor.acceptInbound(ctx, loaded, msg); !errors.Is(err, errDestination) {
		t.Fatalf("prepared authority accepted a request: %v", err)
	}
	exec("UPDATE hookstride_data.managed_inbound_authority SET prepared_allocation_id=NULL, activation_id=gen_random_uuid() WHERE project_id=$1", b.Project)
	if _, err := acceptor.acceptInbound(ctx, loaded, msg); !errors.Is(err, errDestination) {
		t.Fatalf("stale authority: %v", err)
	}
	exec("UPDATE hookstride_data.managed_inbound_authority SET expires_at=clock_timestamp()-interval '1 second' WHERE project_id=$1", b.Project)
	check(b, b.Secret, 2, http.StatusNotFound)
}
