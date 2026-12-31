package main

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestManagedRoutingPreviewUsesPublishedScopedRoutesWithoutWrites(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 8)
	other := seedTenant(t, ctx, pool, 8)
	managed, err := newCommissionedManagedInbound(pool, base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{9}, 32)))
	if err != nil {
		t.Fatal(err)
	}
	conditions := `{"event_pattern":"order.*","destination":"` + tenant.endpoints[0] + `","conditions":{"mode":"any","rules":[{"path":"trade.paid","op":"eq","value":true},{"path":"override","op":"exists"}]}}`
	var conditional inboundRoute
	if err := json.Unmarshal([]byte(conditions), &conditional); err != nil {
		t.Fatal(err)
	}
	source := inboundSource{
		ID: tenant.endpoints[0], Project: tenant.project, Provider: "custom", Secret: "fixture-only-source-secret",
		Routes: []inboundRoute{conditional, {Pattern: "order.*", Destination: tenant.endpoints[1]}, conditional},
	}
	plain, err := json.Marshal(source)
	if err != nil {
		t.Fatal(err)
	}
	nonce := make([]byte, managed.cipher.NonceSize())
	if _, err := rand.Read(nonce); err != nil {
		t.Fatal(err)
	}
	snapshot := managed.cipher.Seal(nonce, nonce, plain, []byte("hookstride:go-inbound:v1:"+source.Project+":"+source.ID))
	exec := func(query string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, query, args...); err != nil {
			t.Fatal(err)
		}
	}
	for _, project := range []string{tenant.project, other.project} {
		exec("UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '5 min' WHERE id=$1", project)
		exec("INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) VALUES($1,clock_timestamp()+interval '5 min')", project)
		key := "whdr_" + strings.Repeat("a", 64)
		digest := sha256.Sum256([]byte(key + "\x00" + project))
		exec("INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1,$2)", project, digest[:])
	}
	exec("INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at) VALUES($1,$2,$3,clock_timestamp()+interval '5 min')", source.ID, source.Project, snapshot)
	handler := (api{managedSources: managed, previewAuthorization: (postgresStore{pool}).authorizeDeliveryPreview}).routes()
	suffix := "/inbound-sources/" + source.ID + "/routing-preview/"
	path := "/internal/v2" + suffix
	token := "whdr_" + strings.Repeat("a", 64)
	send := func(path, project, token, raw string, want int, destinations int) {
		t.Helper()
		req := httptest.NewRequest("POST", path, strings.NewReader(raw))
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("X-Hookstride-Project", project)
		res := httptest.NewRecorder()
		handler.ServeHTTP(res, req)
		if res.Code != want {
			t.Fatalf("status %d != %d: %s", res.Code, want, res.Body.String())
		}
		marker := res.Header().Get("X-Hookstride-Private-Routing-Preview-V2")
		if (path == "/internal/v2"+suffix) != (marker == "1") {
			t.Fatalf("unexpected canonical marker %q for %s", marker, path)
		}
		if want != 200 {
			return
		}
		var value struct {
			IDs     []string `json:"destination_ids"`
			Basis   string   `json:"basis"`
			Preview bool     `json:"preview_only"`
		}
		if json.Unmarshal(res.Body.Bytes(), &value) != nil || len(value.IDs) != destinations || !value.Preview || value.Basis != "published" {
			t.Fatalf("unexpected sample result: %s", res.Body.String())
		}
		if strings.Contains(res.Body.String(), source.Secret) {
			t.Fatal("secret disclosed")
		}
	}
	matching := `{"event_type":"order.paid","payload":{"trade":{"paid":true}}}`
	send(path, tenant.project, token, matching, 200, 2)
	send(path, tenant.project, token, `{"event_type":"order.paid","payload":{"expanded":`+numericExpansionFixture(9)+`}}`, 400, 0)
	send(path, tenant.project, token, `{"event_type":"order.paid","payload":{"trade":{"paid":1}}}`, 200, 1)
	send(path, tenant.project, token, `{"event_type":"other","payload":{}}`, 200, 0)
	send(path, other.project, token, matching, 404, 0)
	send(path, tenant.project, tenant.key, matching, 401, 0)
	send("/api/v1"+suffix, tenant.project, token, matching, 404, 0)
	send("/api/v2"+suffix, tenant.project, token, matching, 404, 0)
	send("/go/api/v2"+suffix, tenant.project, token, matching, 404, 0)
	send("/go/internal/v2"+suffix, tenant.project, token, matching, 404, 0)
	send(path, tenant.project, token, `{"event_type":"order.paid","payload":null}`, 400, 0)
	exec("UPDATE hookstride_data.managed_inbound_authority SET expires_at=clock_timestamp()-interval '1 second' WHERE project_id=$1", tenant.project)
	send(path, tenant.project, token, matching, 404, 0)
	for _, table := range []string{"events", "inbound_receipts", "monthly_usage"} {
		var count int
		if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data."+table+" WHERE project_id=$1", tenant.project).Scan(&count); err != nil || count != 0 {
			t.Fatalf("preview modified %s: %d %v", table, count, err)
		}
	}
}
func numericExpansionFixture(count int) string {
	parts := make([]string, count)
	for i := range parts {
		parts[i] = "1e131071"
	}
	return "[" + strings.Join(parts, ",") + "]"
}
