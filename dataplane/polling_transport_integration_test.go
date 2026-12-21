package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

func verifyPollingMixedTransportAdmissionAndRetention(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 5)
	foreign := seedTenant(t, ctx, pool, 5)
	store := postgresStore{pool}
	// Only the disposable fixture relaxes the existing HTTP-only constraint.
	if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_http_transport_only"); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		for _, stmt := range []string{
			"DELETE FROM hookstride_data.polling_credentials WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_items WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_consumers WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_streams WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.events WHERE project_id=$1::uuid AND destination_id IN (SELECT id FROM hookstride_data.destinations WHERE project_id=$1::uuid AND transport='polling')",
			"DELETE FROM hookstride_data.destinations WHERE project_id=$1::uuid AND transport='polling'",
		} {
			if _, err := pool.Exec(ctx, stmt, tenant.project); err != nil {
				t.Errorf("cleanup: %v", err)
			}
		}
		if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations ADD CONSTRAINT go_destination_http_transport_only CHECK (transport='http')"); err != nil {
			t.Errorf("restore fence: %v", err)
		}
	})
	var pull string
	if err := pool.QueryRow(ctx, `INSERT INTO hookstride_data.destinations(project_id,id,transport)
        VALUES($1::uuid,gen_random_uuid(),'polling') RETURNING id::text`, tenant.project).Scan(&pull); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.polling_streams(project_id,destination_id,consumer_group_limit)
        VALUES($1,$2,1)`, tenant.project, pull); err != nil {
		t.Fatal(err)
	}
	consumer, err := store.createPollingConsumer(ctx, tenant.project, pull, "worker")
	if err != nil {
		t.Fatal(err)
	}
	grant, err := store.issuePollingCredential(ctx, issuePollingCredentialParams{
		ProjectID: tenant.project, DestinationID: pull, ConsumerID: consumer, AllowRead: true, AllowAck: true, ExpiresAt: time.Now().Add(time.Hour),
	})
	if err != nil {
		t.Fatal(err)
	}
	pollTarget := pollingTarget{tenant.project, pull, consumer}

	// The real project API uses the optimized single-event DB entry point and
	// mixed fanout uses the existing accepted-event/outbox transaction.
	handler := (api{writes: store, reads: store, publicV2API: true}).routes()
	send := func(path, key, idem, body string, want int) []byte {
		t.Helper()
		req := httptest.NewRequest(http.MethodPost, path, strings.NewReader(body))
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("Idempotency-Key", idem)
		req.Header.Set("Content-Type", "application/json")
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != want {
			t.Fatalf("POST %s status=%d want=%d: %s", path, rec.Code, want, rec.Body.String())
		}
		return rec.Body.Bytes()
	}
	singleBody := `{"endpoint":"` + pull + `","event_type":"poll.fixture","payload":{"seq":1}}`
	send("/api/v2/events/", foreign.key, "other", singleBody, http.StatusBadRequest)
	send("/api/v2/events/", tenant.key, "uncommissioned", singleBody, http.StatusBadRequest)
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET polling_admission_epoch=gen_random_uuid() WHERE id=$1`, tenant.project); err != nil {
		t.Fatal(err)
	}
	send("/api/v2/events/", tenant.key, "single", singleBody, http.StatusCreated)
	send("/api/v2/events/", tenant.key, "single", singleBody, http.StatusOK)
	fanoutBody := `{"deliveries":[{"endpoint":"` + pull + `","event_type":"poll.fixture","payload":{"seq":2}},{"endpoint":"` + tenant.endpoints[0] + `","event_type":"poll.fixture","payload":{"seq":2}}]}`
	send("/api/v2/events/fanout/", tenant.key, "fanout", fanoutBody, http.StatusCreated)
	send("/api/v2/events/fanout/", tenant.key, "fanout", fanoutBody, http.StatusOK)
	erp := "erp"
	source := inboundSource{ID: tenant.endpoints[1], Project: tenant.project, Provider: "custom", Routes: []inboundRoute{
		{Pattern: "poll.*", Destination: pull, Conditions: []routeCondition{{Path: []string{"group"}, Operator: "equals", Value: &erp}}},
		{Pattern: "poll.*", Destination: tenant.endpoints[0]},
	}, Transforms: map[string][]payloadField{pull: {{From: "seq", To: "seq"}, {From: "group", To: "target"}}}}
	body := []byte(`{"type":"poll.fixture","id":"inbound","seq":3,"group":"erp","private":"omit"}`)
	msg, err := parseInbound(source, body)
	if err != nil || len(msg.Destinations) != 2 {
		t.Fatalf("mixed conditional route: %+v %v", msg, err)
	}
	denied, err := parseInbound(source, []byte(`{"type":"poll.fixture","id":"other","seq":3,"group":"different"}`))
	if err != nil || len(denied.Destinations) != 1 || denied.Destinations[0] != tenant.endpoints[0] {
		t.Fatalf("conditional polling route bypassed: %+v %v", denied, err)
	}
	accepted, err := store.acceptInbound(ctx, source, msg)
	if err != nil || accepted.Routed != 2 {
		t.Fatalf("inbound mixed route: %+v %v", accepted, err)
	}
	source.Transforms[pull] = []payloadField{{From: "private", To: "changed"}}
	msg, err = parseInbound(source, body)
	if err != nil {
		t.Fatal(err)
	}
	if duplicate, err := store.acceptInbound(ctx, source, msg); err != nil || !duplicate.Duplicate {
		t.Fatalf("inbound duplicate: %+v %v", duplicate, err)
	}
	// Individual polling request is valid; the grouped HTTP optimization
	// refuses it so the existing fallback can adjudicate separately.
	digest := sha256.Sum256([]byte(tenant.key))
	fp := sha256.Sum256([]byte("group"))
	if _, err := store.bulkIntake(ctx, outboundBulkStatement, 1, digest[:], pull, []string{"group"}, [][]byte{fp[:]}, []string{"poll.fixture"}, []string{`{"seq":4}`}); !errors.Is(err, errRetrySeparately) {
		t.Fatalf("grouped fallback: %v", err)
	}
	send("/api/v2/events/", tenant.key, "group", `{"endpoint":"`+pull+`","event_type":"poll.fixture","payload":{"seq":4}}`, http.StatusCreated)
	send("/api/v2/events/", tenant.key, "quota", singleBody, http.StatusTooManyRequests)
	var used, events, pullItems, httpJobs int
	if err := pool.QueryRow(ctx, `SELECT
      (SELECT accepted FROM hookstride_data.monthly_usage WHERE project_id=$1),
      (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1),
      (SELECT count(*) FROM hookstride_data.polling_items WHERE project_id=$1),
      (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1 AND scope_destination=$2)`, tenant.project, tenant.endpoints[0]).Scan(&used, &events, &pullItems, &httpJobs); err != nil || used != 5 || events != 6 || pullItems != 4 || httpJobs != 2 {
		t.Fatalf("atomic mixed accounting: used=%d events=%d pull=%d http=%d err=%v", used, events, pullItems, httpJobs, err)
	}
	// Poll/ack do not consume quota even once acceptance is exhausted.
	received, err := store.poll(ctx, grant.Digest, pollTarget, 10)
	if err != nil || len(received) != 4 || received[0].Position != 1 || received[3].Position != 4 {
		t.Fatalf("poll ordered positions: %+v %v", received, err)
	}
	for i, event := range received {
		var data map[string]any
		if json.Unmarshal(event.Payload, &data) != nil || data["seq"] != float64(i+1) {
			t.Fatalf("unexpected payload %s", event.Payload)
		}
		if i == 2 && (len(data) != 2 || data["target"] != "erp") {
			t.Fatalf("transformed polling payload not isolated/stable: %s", event.Payload)
		}
	}
	var original json.RawMessage
	if err := pool.QueryRow(ctx, `SELECT e.payload FROM hookstride_data.events e
        WHERE e.project_id=$1 AND e.destination_id=$2 AND e.source_id=$3`,
		tenant.project, tenant.endpoints[0], source.ID).Scan(&original); err != nil || !strings.Contains(string(original), `"private": "omit"`) {
		t.Fatalf("HTTP route's original payload lost: %s %v", original, err)
	}
	var pgErr *pgconn.PgError
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination) VALUES($1,$2,$3)`, received[0].ID, tenant.project, pull); !errors.As(err, &pgErr) || pgErr.Code != "23514" {
		t.Fatalf("old HTTP outbox path accepted polling event: %v", err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.destination_delivery(project_id,destination_id,config,expires_at) VALUES($1,$2,$3,clock_timestamp()+interval '5 minutes')`, tenant.project, pull, []byte("not-a-receiver")); !errors.As(err, &pgErr) || pgErr.Code != "23514" {
		t.Fatalf("old publisher attached HTTP config: %v", err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.destinations SET transport='http' WHERE project_id=$1 AND id=$2`, tenant.project, pull); !errors.As(err, &pgErr) || pgErr.Code != "23514" {
		t.Fatalf("polling destination downgraded: %v", err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET created_at=clock_timestamp()-interval '10 days' WHERE id=ANY($1::uuid[])`, []string{received[0].ID, received[2].ID}); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.acceptance_receipts SET expires_at=clock_timestamp() WHERE project_id=$1 AND idempotency_key='single'`, tenant.project); err != nil {
		t.Fatal(err)
	}
	var pruned int
	if err := pool.QueryRow(ctx, `SELECT hookstride_data.prune_polling_stream($1,$2,250)`, foreign.project, pull).Scan(&pruned); !errors.As(err, &pgErr) || pgErr.Code != "P0002" {
		t.Fatalf("foreign retention: %v", err)
	}
	if err := pool.QueryRow(ctx, `SELECT hookstride_data.prune_polling_stream($1,$2,250)`, tenant.project, pull).Scan(&pruned); err != nil || pruned != 1 {
		t.Fatalf("contiguous retention: %d %v", pruned, err)
	}
	var floor, retained int
	if err := pool.QueryRow(ctx, `SELECT retained_from,(SELECT count(*) FROM hookstride_data.polling_items WHERE project_id=$1 AND destination_id=$2) FROM hookstride_data.polling_streams WHERE project_id=$1 AND destination_id=$2`, tenant.project, pull).Scan(&floor, &retained); err != nil || floor != 2 || retained != 3 {
		t.Fatalf("retention frontier: %d %d %v", floor, retained, err)
	}
	if _, err := store.poll(ctx, grant.Digest, pollTarget, 10); !errors.As(err, &pgErr) || pgErr.Code != "HSP01" {
		t.Fatalf("retention gap hidden: %v", err)
	}
	// An explicit acknowledgement of a previously delivered position can
	// recover this group. No unseen positions may be acknowledged.
	if ack, err := store.acknowledgePoll(ctx, grant.Digest, pollTarget, 1); err != nil || ack != 1 {
		t.Fatalf("explicit ack: %d %v", ack, err)
	}
	if _, err := store.acknowledgePoll(ctx, grant.Digest, pollTarget, 5); !errors.As(err, &pgErr) || pgErr.Code != "HSP02" {
		t.Fatalf("unseen ack accepted: %v", err)
	}
	var expires time.Time
	if err := pool.QueryRow(ctx, `SELECT expires_at FROM hookstride_data.acceptance_receipts WHERE project_id=$1 AND idempotency_key='single'`, tenant.project).Scan(&expires); err != nil || !expires.After(time.Now().Add(364*24*time.Hour)) {
		t.Fatalf("receipt retention: %v %v", expires, err)
	}
	if err := pool.QueryRow(ctx, `SELECT accepted FROM hookstride_data.monthly_usage WHERE project_id=$1`, tenant.project).Scan(&used); err != nil || used != 5 {
		t.Fatalf("poll/ack/retention charged: %d %v", used, err)
	}
	// Reverse destination order in concurrent fanout requests. Transactions
	// serialize stream locks by destination identity and must never overtake
	// an earlier uncommitted publication in either stream.
	var secondPull string
	if err := pool.QueryRow(ctx, `INSERT INTO hookstride_data.destinations(project_id,id,transport)
       VALUES($1,gen_random_uuid(),'polling') RETURNING id::text`, tenant.project).Scan(&secondPull); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.polling_streams(project_id,destination_id) VALUES($1,$2)`, tenant.project, secondPull); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET monthly_limit=9 WHERE id=$1`, tenant.project); err != nil {
		t.Fatal(err)
	}
	results := make(chan error, 2)
	for i := 0; i < 2; i++ {
		go func(i int) {
			endpoints := []string{pull, secondPull}
			if i == 1 {
				endpoints[0], endpoints[1] = endpoints[1], endpoints[0]
			}
			payload := json.RawMessage([]byte(`{"seq":` + string(rune('5'+i)) + `}`))
			_, _, err := store.accept(ctx, digest, acceptance{Deliveries: []delivery{
				{Endpoint: endpoints[0], Type: "poll.concurrent", Payload: payload},
				{Endpoint: endpoints[1], Type: "poll.concurrent", Payload: payload},
			}})
			results <- err
		}(i)
	}
	for i := 0; i < 2; i++ {
		if err := <-results; err != nil {
			t.Fatalf("concurrent mixed fanout: %v", err)
		}
	}
	var left, right []string
	for i, target := range []string{pull, secondPull} {
		dest := &left
		if i == 1 {
			dest = &right
		}
		if err := pool.QueryRow(ctx, `SELECT array_agg(e.payload->>'seq' ORDER BY i.position)
            FROM hookstride_data.polling_items i JOIN hookstride_data.events e ON e.id=i.event_id
            AND e.project_id=i.project_id AND e.destination_id=i.destination_id
            WHERE i.project_id=$1 AND i.destination_id=$2 AND e.event_type='poll.concurrent'`, tenant.project, target).Scan(dest); err != nil {
			t.Fatal(err)
		}
	}
	if len(left) != 2 || len(right) != 2 || left[0] != right[0] || left[1] != right[1] {
		t.Fatalf("publication order overtook commits: %v %v", left, right)
	}

}
