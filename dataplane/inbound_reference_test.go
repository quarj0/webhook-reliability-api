package main

import (
	"net/url"
	"os"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestTrustedReferenceAutomaticUnlessExplicitlyDisabled(t *testing.T) {
	for _, value := range []string{"", "  ", "1", "true", " YES ", "ON"} {
		if !trustedReferenceAutoEnabled(value) {
			t.Errorf("expected automatic trusted reference readiness for %q", value)
		}
	}
	for _, value := range []string{"0", "false", "No", "off", "unsupported"} {
		if trustedReferenceAutoEnabled(value) {
			t.Errorf("expected trusted reference rollback for %q", value)
		}
	}
}

func TestManagedReferenceSignedExtraction(t *testing.T) {
	const foreign = "aa111111-1111-4111-8111-111111111111"
	source := inboundSource{Provider: "custom", ReferenceRouting: true, ReferencePath: "data.order_ref"}
	if !source.validReferenceMode(true) || source.validReferenceMode(false) {
		t.Fatal("reference-only arbitration requires commissioned Custom HMAC")
	}
	body := `{"type":"payment.complete","id":"evt-ref-1","destination":"` + foreign + `","reference":"WRONG","data":{"reference":"ALSO-WRONG","order_ref":"ORDER-KNOWN"}}`
	msg, err := parseInbound(source, []byte(body))
	if err != nil || msg.Reference != "ORDER-KNOWN" || len(msg.Destinations) != 0 {
		t.Fatalf("explicit signed path is a lookup key, not a destination: %+v, %v", msg, err)
	}
	source.ReferencePath = "data.unknown"
	msg, err = parseInbound(source, []byte(body))
	if err != nil || msg.Reference != "" {
		t.Fatalf("an explicit missing path must not fall back: %+v, %v", msg, err)
	}
	source.ReferencePath = ""
	msg, err = parseInbound(source, []byte(body))
	if err != nil || msg.Reference != "ALSO-WRONG" || len(msg.Destinations) != 0 {
		t.Fatalf("fallback order changed or treated metadata as ownership: %+v, %v", msg, err)
	}

	for _, path := range []string{"data..reference", "data.reference[0]", strings.Repeat("a", 161)} {
		source.ReferencePath = path
		if source.validReferenceMode(true) {
			t.Fatal("an invalid field path serialized as an eligible source")
		}
	}
	source.ReferencePath = ""
	source.Routes = []inboundRoute{{Pattern: "*", Destination: foreign}}
	if source.validReferenceMode(true) {
		t.Fatal("trusted reference source accepted a broadcast fallback")
	}
	source.Routes = nil
	source.Provider = "shopify"
	if source.validReferenceMode(true) {
		t.Fatal("a provider without dedicated signed reference fixtures became available")
	}
}

func TestTrustedReferenceStoreScopedDelivery(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 20)
	other := seedTenant(t, ctx, pool, 20)
	exec := func(query string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, query, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec(`UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '10 minutes' WHERE id=$1`, tenant.project)
	snapshot := []byte("reference-fixture-snapshot")
	var sourceID, activation, bindingID string
	if err := pool.QueryRow(ctx, `
		INSERT INTO hookstride_data.inbound_source_configs
		    (id,project_id,config,expires_at,trusted_reference_mode)
		VALUES(gen_random_uuid(),$1,$2,clock_timestamp()+interval '10 minutes',true)
		RETURNING id::text`, tenant.project, snapshot).Scan(&sourceID); err != nil {
		t.Fatal(err)
	}
	if err := pool.QueryRow(ctx, `
		INSERT INTO hookstride_data.managed_inbound_authority
		    (project_id,expires_at) VALUES($1,clock_timestamp()+interval '10 minutes')
		RETURNING activation_id::text`, tenant.project).Scan(&activation); err != nil {
		t.Fatal(err)
	}
	exec(`UPDATE hookstride_data.inbound_source_configs
	    SET trusted_reference_published_epoch=$1 WHERE id=$2`, activation, sourceID)
	const insert = `
	    INSERT INTO hookstride_data.inbound_reference_bindings
		    (project_id,source_id,reference,destination_id,activation_id,binding_id)
		VALUES($1,$2,$3,$4,$5,gen_random_uuid()) RETURNING binding_id::text`
	if err := pool.QueryRow(ctx, insert, tenant.project, sourceID, "KNOWN",
		tenant.endpoints[0], activation).Scan(&bindingID); err != nil {
		t.Fatal(err)
	}
	if err := pool.QueryRow(ctx, insert, other.project, sourceID, "FOREIGN",
		other.endpoints[0], activation).Scan(&bindingID); err == nil {
		t.Fatal("exact source and workspace boundaries were not enforced by the schema")
	}
	if err := pool.QueryRow(ctx, insert, tenant.project, sourceID, "FOREIGN",
		other.endpoints[0], activation).Scan(&bindingID); err == nil {
		t.Fatal("exact destination and workspace boundaries were not enforced by the schema")
	}
	source := inboundSource{
		ID: sourceID, Project: tenant.project, Provider: "custom", snapshot: snapshot,
		ReferenceRouting: true, ReferencePath: "data.reference", activation: activation,
	}
	store := postgresStore{pool}
	accept := func(body string, routed int, duplicate bool) inboundResult {
		t.Helper()
		msg, err := parseInbound(source, []byte(body))
		if err != nil {
			t.Fatal(err)
		}
		result, err := store.acceptInbound(ctx, source, msg)
		if err != nil || result.Routed != routed || result.Duplicate != duplicate {
			t.Fatalf("acceptance: %+v %v", result, err)
		}
		return result
	}
	const matched = `{"id":"known","type":"app.event","data":{"reference":"KNOWN"}}`
	first := accept(matched, 1, false)
	if retry := accept(matched, 1, true); retry.ID != first.ID {
		t.Fatal("the same signed notification got another receipt")
	}
	accept(`{"id":"unknown","type":"app.event","data":{"reference":"UNKNOWN"},"reference":"KNOWN"}`, 0, false)
	accept(`{"id":"case","type":"app.event","data":{"reference":"known"}}`, 0, false)
	exec(`UPDATE hookstride_data.destinations SET active=false WHERE project_id=$1 AND id=$2`, tenant.project, tenant.endpoints[0])
	accept(`{"id":"paused","type":"app.event","data":{"reference":"KNOWN"}}`, 0, false)
	var delivered int
	if err := pool.QueryRow(ctx, `
		SELECT count(*) FROM hookstride_data.events WHERE project_id=$1 AND destination_id=$2`,
		tenant.project, tenant.endpoints[0]).Scan(&delivered); err != nil || delivered != 1 {
		t.Fatalf("wanted one accepted delivery out of five submissions, got %d: %v", delivered, err)
	}
}

func TestTrustedReferencePublisherExecuteOnly(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 20)
	other := seedTenant(t, ctx, pool, 20)
	exec := func(query string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, query, args...); err != nil {
			t.Fatal(err)
		}
	}
	var target, workspace, source, binding string
	if err := pool.QueryRow(ctx, `
		SELECT id::text,gen_random_uuid()::text,
		       gen_random_uuid()::text,gen_random_uuid()::text
		FROM hookstride_data.workspace_escrow_authority WHERE singleton
	`).Scan(&target, &workspace, &source, &binding); err != nil {
		t.Fatal(err)
	}
	exec(`UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '10 minutes' WHERE id=$1`, tenant.project)
	exec(`INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1,$2)`, tenant.project, workspace)
	exec(`INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) VALUES($1,clock_timestamp()+interval '10 minutes')`, tenant.project)
	exec(`INSERT INTO hookstride_data.inbound_source_configs
			(id,project_id,config,expires_at,trusted_reference_mode,trusted_reference_published_epoch)
		SELECT $1,$2,'fixture'::bytea,clock_timestamp()+interval '10 minutes',true,activation_id
		FROM hookstride_data.managed_inbound_authority WHERE project_id=$2`, source, tenant.project)

	login := "reference_fixture_" + strings.ReplaceAll(source[:8], "-", "")
	quoted := pgx.Identifier{login}.Sanitize()
	const password = "reference-fixture-login-only"
	exec("CREATE ROLE " + quoted + " LOGIN PASSWORD '" + password +
		"' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
	t.Cleanup(func() {
		exec("DROP OWNED BY " + quoted)
		exec("DROP ROLE " + quoted)
	})
	exec("GRANT USAGE ON SCHEMA hookstride_data TO " + quoted)
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.publish_trusted_reference_binding(uuid,uuid,uuid,uuid,uuid,uuid,text) TO " + quoted)
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.retire_trusted_reference_binding(uuid,uuid,uuid,uuid,uuid,uuid,text) TO " + quoted)
	dsn, err := url.Parse(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	dsn.User = url.UserPassword(login, password)
	conn, err := pgx.Connect(ctx, dsn.String())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = conn.Close(ctx) })
	const publication = "SELECT hookstride_data.publish_trusted_reference_binding($1,$2,$3,$4,$5,$6,$7)"
	var result bool
	if err := pool.QueryRow(ctx, publication, target, workspace, tenant.project, source, tenant.endpoints[0],
		binding, "EXACT").Scan(&result); err == nil {
		t.Fatal("schema-owner session was accepted as the scoped publisher")
	}
	check := func(w, endpoint, id string, want bool) {
		t.Helper()
		var got bool
		err := conn.QueryRow(ctx, publication, target, w, tenant.project, source, endpoint, id, "EXACT").Scan(&got)
		if err != nil || got != want {
			t.Fatalf("publication wanted %v, got %v: %v", want, got, err)
		}
	}
	check(workspace, other.endpoints[0], binding, false)
	check(other.project, tenant.endpoints[0], binding, false)
	check(workspace, tenant.endpoints[0], binding, true)
	check(workspace, tenant.endpoints[0], binding, true)
	check(workspace, tenant.endpoints[0], other.project, false)
	const retirement = "SELECT hookstride_data.retire_trusted_reference_binding($1,$2,$3,$4,$5,$6,$7)"
	retire := func(destination, id, reference string, want bool) {
		t.Helper()
		var got bool
		err := conn.QueryRow(ctx, retirement, target, workspace, tenant.project, source,
			destination, id, reference).Scan(&got)
		if err != nil || got != want {
			t.Fatalf("retirement wanted %v, got %v: %v", want, got, err)
		}
	}
	retire(other.endpoints[0], binding, "EXACT", false)
	retire(tenant.endpoints[0], binding, "UNRELATED", false)
	retire(tenant.endpoints[0], binding, "EXACT", true)
	retire(tenant.endpoints[0], binding, "EXACT", true)
	check(workspace, tenant.endpoints[0], binding, false)
	check(workspace, tenant.endpoints[0], other.project, true)
	retire(tenant.endpoints[0], binding, "EXACT", true)
	check(workspace, tenant.endpoints[0], other.project, true)
	if _, err := conn.Exec(ctx, "SELECT reference FROM hookstride_data.inbound_reference_bindings"); err == nil {
		t.Fatal("reference publisher could list stored references")
	}
	exec(`UPDATE hookstride_data.inbound_source_configs SET trusted_reference_mode=false WHERE id=$1`, source)
	check(workspace, tenant.endpoints[0], binding, false)

	// Test the actual startup check. An execute-only publisher is not an
	// ingress reader; schema/column privileges must match the separate role.
	reader, err := pgxpool.New(ctx, dsn.String())
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	if trustedReferenceReaderReady(ctx, reader) || !trustedReferenceReaderReady(ctx, pool) {
		t.Fatal("trusted reference reader did not enforce exact schema SELECT privileges")
	}
	exec("GRANT SELECT ON hookstride_data.inbound_reference_bindings TO " + quoted)
	if trustedReferenceReaderReady(ctx, reader) {
		t.Fatal("reader without both reference columns was advertised ready")
	}
	exec("GRANT SELECT(trusted_reference_mode,trusted_reference_published_epoch)" +
		" ON hookstride_data.inbound_source_configs TO " + quoted)
	if !trustedReferenceReaderReady(ctx, reader) {
		t.Fatal("reader with exact reference projections was not advertised ready")
	}
}
