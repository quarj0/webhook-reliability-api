package main

import (
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestGeneratePollingTokenMatchesHTTPParser(t *testing.T) {
	issued, err := generatePollingToken()
	if err != nil {
		t.Fatalf("generatePollingToken() error = %v", err)
	}
	if !strings.HasPrefix(issued.Token, "whpc_") {
		t.Fatalf("expected whpc_ prefix, got %q", issued.Token)
	}
	if len(issued.Token) != 69 {
		t.Fatalf("expected length 69, got %d", len(issued.Token))
	}
	if issued.Token != strings.ToLower(issued.Token) {
		t.Fatalf("expected lowercase hex token")
	}
	if strings.Contains(issued.Prefix, issued.Token) {
		t.Fatalf("prefix must not expose full token")
	}

	req := httptest.NewRequest(http.MethodPost, "/", nil)
	req.Header.Set("Authorization", "Bearer "+issued.Token)
	parsed, ok := pollingKeyDigest(req)
	if !ok {
		t.Fatalf("pollingKeyDigest rejected generated token")
	}
	if parsed != issued.Digest {
		t.Fatalf("digest mismatch between generator and HTTP parser")
	}
}

func TestParsePollingTokenDigestRejectsMalformed(t *testing.T) {
	cases := []string{
		"",
		"hsk_live_" + strings.Repeat("a", 64),
		"whpc_" + strings.Repeat("A", 64),
		"whpc_" + strings.Repeat("a", 63),
		"whpc_" + strings.Repeat("g", 64),
	}
	for _, tc := range cases {
		if _, ok := parsePollingTokenDigest(tc); ok {
			t.Errorf("expected malformed token %q to be rejected", tc)
		}
	}
}

func TestValidatePollingConsumerName(t *testing.T) {
	if err := validatePollingConsumerName("billing-worker"); err != nil {
		t.Fatalf("unexpected error for valid name: %v", err)
	}
	invalid := []string{"", "  leading", "trailing  ", "bad\nname", strings.Repeat("x", 121)}
	for _, name := range invalid {
		if err := validatePollingConsumerName(name); !errors.Is(err, errInvalidPollingConsumerName) {
			t.Errorf("expected errInvalidPollingConsumerName for %q, got %v", name, err)
		}
	}
}

func TestValidatePollingGrant(t *testing.T) {
	now := time.Date(2026, 12, 17, 12, 0, 0, 0, time.UTC)
	valid := issuePollingCredentialParams{
		AllowRead: true,
		AllowAck:  false,
		ExpiresAt: now.Add(time.Hour),
	}
	if _, err := validatePollingGrant(valid, now); err != nil {
		t.Fatalf("unexpected error for valid grant: %v", err)
	}

	noScope := valid
	noScope.AllowRead = false
	if _, err := validatePollingGrant(noScope, now); !errors.Is(err, errInvalidPollingGrant) {
		t.Fatalf("expected errInvalidPollingGrant when both scopes false, got %v", err)
	}

	expired := valid
	expired.ExpiresAt = now
	if _, err := validatePollingGrant(expired, now); !errors.Is(err, errInvalidPollingGrant) {
		t.Fatalf("expected errInvalidPollingGrant for non-future expiry, got %v", err)
	}
}

func TestPollingBatchByteBudget(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 10)
	store := postgresStore{db: pool}

	if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_http_transport_only"); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		steps := []string{
			"DELETE FROM hookstride_data.polling_credentials WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_items WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_consumers WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_streams WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.events WHERE project_id=$1::uuid AND destination_id IN (SELECT id FROM hookstride_data.destinations WHERE project_id=$1::uuid AND transport='polling')",
			"DELETE FROM hookstride_data.destinations WHERE project_id=$1::uuid AND transport='polling'",
		}
		for _, stmt := range steps {
			if _, err := pool.Exec(ctx, stmt, tenant.project); err != nil {
				t.Errorf("cleanup %q failed: %v", stmt, err)
			}
		}
		if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations ADD CONSTRAINT go_destination_http_transport_only CHECK (transport = 'http')"); err != nil {
			t.Errorf("restore go_destination_http_transport_only failed: %v", err)
		}
	})
	var destination string
	if err := pool.QueryRow(ctx, `
		INSERT INTO hookstride_data.destinations(project_id,id,transport)
		VALUES($1::uuid,gen_random_uuid(),'polling') RETURNING id::text
	`, tenant.project).Scan(&destination); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `
		INSERT INTO hookstride_data.polling_streams(project_id,destination_id,consumer_group_limit)
		VALUES($1::uuid,$2::uuid,1)
	`, tenant.project, destination); err != nil {
		t.Fatal(err)
	}

	// Both payloads fit with the old flat allowance, but their escaped types
	// push the serialized pair over 512 KiB.
	eventType := strings.Repeat(`"\`, 80)
	for i := 0; i < 2; i++ {
		var eventID string
		if err := pool.QueryRow(ctx, `
			INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload)
			VALUES($1::uuid,$2::uuid,$3,jsonb_build_object('pad', repeat('x', 261860)))
			RETURNING id::text
		`, tenant.project, destination, eventType).Scan(&eventID); err != nil {
			t.Fatal(err)
		}
		if _, err := pool.Exec(ctx, `
			SELECT hookstride_data.publish_polling_item($1::uuid,$2::uuid,$3::uuid)
		`, tenant.project, destination, eventID); err != nil {
			t.Fatal(err)
		}
	}

	consumer, err := store.createPollingConsumer(ctx, tenant.project, destination, "byte-cap")
	if err != nil {
		t.Fatal(err)
	}
	issued, err := store.issuePollingCredential(ctx, issuePollingCredentialParams{
		ProjectID:     tenant.project,
		DestinationID: destination,
		ConsumerID:    consumer,
		AllowRead:     true,
		AllowAck:      true,
		ExpiresAt:     time.Now().UTC().Add(time.Hour),
	})
	if err != nil {
		t.Fatal(err)
	}

	req := httptest.NewRequest(http.MethodPost, "/api/v2/polling/"+tenant.project+"/"+destination+"/"+consumer+"/poll/", strings.NewReader(`{"limit":10}`))
	req.Header.Set("Authorization", "Bearer "+issued.Token)
	rec := httptest.NewRecorder()
	pollingRoutes(store).ServeHTTP(rec, req)
	if rec.Code != http.StatusOK || rec.Body.Len() > defaultMaxPollBatchBytes {
		t.Fatalf("poll status=%d bytes=%d", rec.Code, rec.Body.Len())
	}
	var response struct {
		Events []pollingEvent `json:"events"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &response); err != nil {
		t.Fatal(err)
	}
	if len(response.Events) != 1 || response.Events[0].Position != 1 || response.Events[0].Type != eventType {
		t.Fatal("expected only position 1 with the original event type")
	}

	// Acking position 2 must fail with HSP02 because delivered_position stopped at 1.
	target := pollingTarget{project: tenant.project, destination: destination, consumer: consumer}
	var pgErr *pgconn.PgError
	if _, err := store.acknowledgePoll(ctx, issued.Digest, target, 2); !errors.As(err, &pgErr) || pgErr.Code != "HSP02" {
		t.Fatalf("expected HSP02 for unreturned position 2, got %v", err)
	}
}
