package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
)

func TestManualReplayScopesAndCommitsExactlyOnceWithIdempotencyKey(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 2)
	other := seedTenant(t, ctx, pool, 2)
	source := seedDelivery(t, ctx, store, owner)
	server := httptest.NewServer(api{writes: store, reads: store}.routes())
	defer server.Close()

	path := "/api/v1/events/" + source + "/replay/"
	replay := func(key, idem string) *httptest.ResponseRecorder {
		request := httptest.NewRequest(http.MethodPost, path, nil)
		request.Header.Set("Authorization", "Bearer "+key)
		request.Header.Set("Idempotency-Key", idem)
		recorder := httptest.NewRecorder()
		server.Config.Handler.ServeHTTP(recorder, request)
		return recorder
	}
	if response := replay(other.key, "foreign"); response.Code != 404 {
		t.Fatalf("foreign replay returned %d", response.Code)
	}
	if response := replay(owner.key, "replay"); response.Code != 409 {
		t.Fatalf("pending replay returned %d", response.Code)
	}
	scope := destinationScope{owner.project, owner.endpoints[0]}
	claimed, err := store.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || claimed == nil || claimed.id != source {
		t.Fatalf("could not claim original for delivery: %v", err)
	}
	notFound := 404
	result := deliveryResult{outcome: "failed", status: &notFound, failureType: "receiver_http"}
	if wrote, err := store.finishDelivery(ctx, *claimed, result); !wrote || err != nil {
		t.Fatalf("could not record terminal source: %v", err)
	}

	const calls = 8
	results := make(chan *httptest.ResponseRecorder, calls)
	var wg sync.WaitGroup
	for range calls {
		wg.Go(func() { results <- replay(owner.key, "replay") })
	}
	wg.Wait()
	close(results)
	created := 0
	replayID := ""
	for response := range results {
		switch response.Code {
		case 201:
			created++
		case 200:
		default:
			t.Fatalf("duplicate replay returned %d: %s", response.Code, response.Body)
		}
		var result newEventRecord
		if err := json.Unmarshal(response.Body.Bytes(), &result); err != nil ||
			result.ID == source || result.ReplayedFrom == nil || *result.ReplayedFrom != source ||
			result.CreatedAt.IsZero() || result.IdempotencyKey == nil || *result.IdempotencyKey != "replay" ||
			len(result.Payload) == 0 || result.Attempts == nil {
			t.Fatalf("replay response lost the accepted record or source lineage: %v", err)
		}
		if replayID != "" && result.ID != replayID {
			t.Fatal("idempotent replay returned another event ID")
		}
		replayID = result.ID
	}
	if created != 1 {
		t.Fatalf("expected one new event, got %d", created)
	}
	if response := replay(owner.key, "another-replay"); response.Code != 429 {
		t.Fatalf("replay did not spend monthly quota, got %d", response.Code)
	}
	status, body, err := call(server.Client(), server.URL, http.MethodGet, "/api/v1/events/"+replayID+"/", owner.key, "", nil)
	var lookedUp event
	if err != nil || status != 200 || json.Unmarshal(body, &lookedUp) != nil ||
		lookedUp.ReplayedFrom == nil || *lookedUp.ReplayedFrom != source {
		t.Fatalf("lookup lost lineage: HTTP %d, %v", status, err)
	}

	var detail struct {
		AttemptCount int    `json:"attempt_count"`
		LastError    string `json:"last_error"`
		Attempts     []struct {
			StatusCode       int    `json:"status_code"`
			ReceiverResponse *int   `json:"receiver_response_ms"`
			ResponseBody     string `json:"response_body"`
		} `json:"attempts"`
	}
	sourcePath := "/api/v1/events/" + source + "/"
	status, body, err = call(server.Client(), server.URL, http.MethodGet, sourcePath, owner.key, "", nil)
	if err != nil || status != 200 || json.Unmarshal(body, &detail) != nil ||
		detail.AttemptCount != 1 || detail.LastError != "receiver_http" || len(detail.Attempts) != 1 ||
		detail.Attempts[0].StatusCode != notFound || detail.Attempts[0].ReceiverResponse != nil ||
		detail.Attempts[0].ResponseBody != "" {
		t.Fatalf("lookup lost recorded attempt fields: HTTP %d, %v", status, err)
	}
	if status, _, err := call(server.Client(), server.URL, http.MethodGet, sourcePath, other.key, "", nil); err != nil || status != 404 {
		t.Fatalf("foreign history lookup returned HTTP %d, %v", status, err)
	}
	var queued bool
	var accepted int
	err = pool.QueryRow(ctx, `
		SELECT (SELECT accepted FROM hookstride_data.monthly_usage WHERE project_id = $1::uuid),
		       EXISTS (
		         SELECT 1 FROM hookstride_data.events e
		         JOIN hookstride_data.events src ON src.id = e.replayed_from
		         JOIN hookstride_data.delivery_outbox job ON job.event_id = e.id
		         WHERE e.id = $2::uuid AND e.payload = src.payload AND e.destination_id = src.destination_id
		           AND e.status = 'pending' AND src.status = 'failed'
		       )`, owner.project, replayID).Scan(&accepted, &queued)
	if err != nil || accepted != 2 || !queued {
		t.Fatalf("replay did not commit its quota and copied queue entry together: %v", err)
	}
}
