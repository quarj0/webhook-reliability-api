package main

import (
	"crypto/sha256"
	"encoding/json"
	"strings"
	"testing"
)

func TestCandidatePayloadCreditUnits(t *testing.T) {
	for _, tc := range []struct{ n, want int }{
		{0, 1}, {1, 1}, {65535, 1}, {65536, 1}, {65537, 2},
		{131072, 2}, {131073, 3}, {196608, 3}, {196609, 4}, {262144, 4},
	} {
		got, err := candidatePayloadCreditUnits(sizedPayloadUnitPolicy, tc.n)
		if err != nil || got != tc.want {
			t.Fatalf("size=%d, units=%d err=%v, want %d", tc.n, got, err, tc.want)
		}
		got, err = candidatePayloadCreditUnits(legacyPayloadUnitPolicy, tc.n)
		if err != nil || got != 1 {
			t.Fatalf("legacy changed, size=%d units=%d err=%v", tc.n, got, err)
		}
	}
	for _, n := range []int{-1, 262145, int(^uint(0) >> 1)} {
		if _, err := candidatePayloadCreditUnits(sizedPayloadUnitPolicy, n); err == nil {
			t.Fatalf("invalid size %d accepted", n)
		}
	}
	if _, err := candidatePayloadCreditUnits("unknown", 1); err == nil {
		t.Fatal("unknown policy accepted")
	}
}

// Exercise real intake and JSONB reads on native compression. The HMAC
// renderer never sees physical bytes; exact logical JSON equality survives.
func TestPayloadTOASTCompressionPreservesAcceptedJSON(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	var lz4 bool
	if err := pool.QueryRow(ctx, `
	SELECT 'lz4'=ANY(enumvals) FROM pg_catalog.pg_settings WHERE name='default_toast_compression'
	`).Scan(&lz4); err != nil {
		t.Fatal(err)
	}
	var encoding string
	if err := pool.QueryRow(ctx, `
	SELECT attcompression::text FROM pg_catalog.pg_attribute
	WHERE attrelid='hookstride_data.events'::regclass AND attname='payload'
	`).Scan(&encoding); err != nil {
		t.Fatal(err)
	}
	if lz4 && encoding != "l" {
		t.Fatalf("expected native lz4, got %q", encoding)
	}
	if !lz4 {
		if encoding == "l" {
			t.Fatal("unsupported LZ4 was configured")
		}
		t.Log("server has no LZ4; default native TOAST retained")
		return
	}
	tenant := seedTenant(t, ctx, pool, 3)
	value := strings.Repeat("invoice-reference-", 10_000)
	raw := `{"message":"` + value + `"}`
	// Simulate a retained pre-migration PGLZ row. Its physical encoding
	// and MVCC identity must outlive the new owner-only metadata setting.
	if _, err := pool.Exec(ctx, `ALTER TABLE hookstride_data.events ALTER COLUMN payload SET COMPRESSION pglz`); err != nil {
		t.Fatal(err)
	}
	var oldID, oldXmin string
	if err := pool.QueryRow(ctx, `
	INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload)
	VALUES($1::uuid,$2::uuid,'legacy-fixture',$3::jsonb) RETURNING id::text,xmin::text
	`, tenant.project, tenant.endpoints[0], raw).Scan(&oldID, &oldXmin); err != nil {
		t.Fatal(err)
	}
	if err := initializeSchema(ctx, pool); err != nil {
		t.Fatal(err)
	}
	var oldUnchanged bool
	if err := pool.QueryRow(ctx, `SELECT payload=$2::jsonb AND xmin::text=$3 AND pg_column_compression(payload)='pglz' FROM hookstride_data.events WHERE id=$1::uuid AND project_id=$4::uuid`, oldID, raw, oldXmin, tenant.project).Scan(&oldUnchanged); err != nil || !oldUnchanged {
		t.Fatalf("legacy row changed: %v %v", oldUnchanged, err)
	}
	// Exercise the real acceptance path without changing the old unit debit.
	store := postgresStore{pool}
	digest := sha256.Sum256([]byte(tenant.key))
	accepted, duplicate, err := store.accept(ctx, digest, acceptance{Deliveries: []delivery{{tenant.endpoints[0], "payload-fixture", json.RawMessage(raw)}}})
	if err != nil || duplicate || len(accepted) != 1 {
		t.Fatalf("acceptance failed: %v", err)
	}
	id := accepted[0].ID
	var stored, logical int
	var exact bool
	var compressor string
	if err := pool.QueryRow(ctx, `
	SELECT pg_column_size(payload),octet_length(payload::text),payload=$2::jsonb,
	COALESCE(pg_column_compression(payload),'') FROM hookstride_data.events
	WHERE project_id=$1::uuid AND id=$3::uuid
	`, tenant.project, raw, id).Scan(&stored, &logical, &exact, &compressor); err != nil {
		t.Fatal(err)
	}
	if !exact || compressor != "lz4" || stored >= logical/4 {
		t.Fatalf("logical loss or ineffective synthetic compression: exact=%v codec=%q stored=%d logical=%d", exact, compressor, stored, logical)
	}
	// Re-running the owner-only schema initializer must not rewrite old tuples.
	if err := initializeSchema(ctx, pool); err != nil {
		t.Fatal(err)
	}
	if err := pool.QueryRow(ctx, `SELECT payload=$1::jsonb FROM hookstride_data.events WHERE id=$2::uuid`, raw, id).Scan(&exact); err != nil || !exact {
		t.Fatalf("schema reinit changed retained payload: %v %v", exact, err)
	}
}
