package main

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestPrivateIncidentObservationCompleteScopeAndBounds(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	owner := seedTenant(t, ctx, pool, 100)
	foreign := seedTenant(t, ctx, pool, 100)
	store := postgresStore{pool}
	token := "whdr_" + strings.Repeat("c", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)", owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '1 hour' WHERE id=$1::uuid", owner.project); err != nil {
		t.Fatal(err)
	}
	end := time.Now().UTC().Add(-31 * time.Second).Truncate(time.Minute)
	start := end.Add(-time.Minute)
	id := seedDelivery(t, ctx, store, owner)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.events SET created_at=$2 WHERE id=$1::uuid", id, start.Add(-time.Hour)); err != nil {
		t.Fatal(err)
	}
	add := func(number int, finished time.Time, status *int, outcome string, response *int64, failure *string) {
		t.Helper()
		if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.delivery_attempts
			(event_id,attempt_number,finished_at,http_status,outcome,event_age_ms,internal_pre_dispatch_us,receiver_response_us,failure_type)
			VALUES($1::uuid,$2,$3,$4,$5,0,0,$6,$7)`, id, number, finished, status, outcome, response, failure); err != nil {
			t.Fatal(err)
		}
	}
	http200, http503, http429, http404 := 200, 503, 429, 404
	latency100, latency250, latency500, latency999 := int64(100000), int64(250000), int64(500000), int64(999000)
	receiverFailure, transportFailure := "receiver_http", "transport_or_unknown"
	add(1, start.Add(time.Second), &http200, "delivered", &latency100, nil)
	add(2, start.Add(2*time.Second), &http503, "retry", &latency250, &receiverFailure)
	add(3, start.Add(3*time.Second), &http429, "failed", &latency500, &receiverFailure)
	add(4, start.Add(4*time.Second), nil, "failed", nil, &transportFailure)
	add(5, start.Add(-time.Second), &http404, "failed", &latency999, &receiverFailure)
	add(6, end, &http404, "failed", &latency999, &receiverFailure)
	handler := api{reads: store, writes: store, incidentObservationReader: store, publicV2API: true}.routes()
	path := privateHistoryV2Base + "destinations/" + owner.endpoints[0] + "/incident-observation/"
	query := "?end=" + strconv.FormatInt(end.Unix(), 10) + "&window_seconds=60"
	request := func(key, project, path string, status int) incidentObservationSnapshot {
		t.Helper()
		req := httptest.NewRequest(http.MethodGet, path, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("X-Hookstride-Project", project)
		resp := httptest.NewRecorder()
		handler.ServeHTTP(resp, req)
		if resp.Code != status {
			t.Fatalf("%s: got %d want %d: %s", path, resp.Code, status, resp.Body.String())
		}
		var result incidentObservationSnapshot
		if resp.Code == 200 {
			if resp.Header().Get(privateHistoryV2Marker) != "1" || resp.Header().Get("Cache-Control") != "private, no-store" {
				t.Fatal("missing private receipt")
			}
			if err := json.Unmarshal(resp.Body.Bytes(), &result); err != nil {
				t.Fatal(err)
			}
		}
		return result
	}
	result := request(token, owner.project, path+query, 200)
	if !result.Complete || result.Project != owner.project || result.Destination != owner.endpoints[0] || !result.WindowStart.Equal(start) || !result.WindowEnd.Equal(end) ||
		result.HTTPResponses == nil || *result.HTTPResponses != 3 || result.NonSuccessResponses == nil || *result.NonSuccessResponses != 2 ||
		result.ReceiverTimingSamples == nil || *result.ReceiverTimingSamples != 3 || result.ReceiverP95US == nil || *result.ReceiverP95US != 500000 ||
		result.ObservedAt.Before(end.Add(30*time.Second)) || result.ServedAt.Before(result.ObservedAt) || result.ObservationAgeMS == nil {
		t.Fatalf("wrong complete response observation: %+v", result)
	}
	request(owner.key, owner.project, path+query, 401)
	request(token, foreign.project, path+query, 401)
	request(token, owner.project, privateHistoryV2Base+"destinations/"+foreign.endpoints[0]+"/incident-observation/"+query, 404)
	request(token, owner.project, strings.Replace(path, privateHistoryV2Base, "/api/v2/", 1)+query, 404)
	request(token, owner.project, strings.Replace(path, privateHistoryV2Base, "/api/v1/", 1)+query, 404)
	request(token, owner.project, path+query+"&end=1", 400)
	request(token, owner.project, path+"?end="+strconv.FormatInt(end.Unix()+1, 10)+"&window_seconds=60", 400)
	stale := request(token, owner.project, path+"?end="+strconv.FormatInt(end.Add(-10*time.Minute).Unix(), 10)+"&window_seconds=60", 200)
	if stale.Complete || stale.Reason != "window_unavailable" || stale.HTTPResponses != nil {
		t.Fatalf("stale window claimed: %+v", stale)
	}
	add(7, start.Add(5*time.Second), &http200, "delivered", nil, nil)
	partial := request(token, owner.project, path+query, 200)
	if !partial.Complete || *partial.HTTPResponses != 4 || *partial.ReceiverTimingSamples != 3 || partial.ReceiverP95US != nil {
		t.Fatalf("partial duration claimed: %+v", partial)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.delivery_attempts
		(event_id,attempt_number,finished_at,outcome,event_age_ms,internal_pre_dispatch_us)
		SELECT $1::uuid,n,$2,'failed',0,0 FROM generate_series(8,$3::int) n`,
		id, start.Add(6*time.Second), incidentMaxAttemptsPerEvent+1); err != nil {
		t.Fatal(err)
	}
	attemptLimit := request(token, owner.project, path+query, 200)
	if attemptLimit.Complete || attemptLimit.Reason != "attempt_limit" || attemptLimit.HTTPResponses != nil {
		t.Fatalf("truncated attempts claimed: %+v", attemptLimit)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload,status,created_at)
		SELECT $1::uuid,$2::uuid,'fixture','{}'::jsonb,'failed',$3 FROM generate_series(1,$4::int)`,
		owner.project, owner.endpoints[0], start.Add(-time.Hour), incidentMaxEvents); err != nil {
		t.Fatal(err)
	}
	eventLimit := request(token, owner.project, path+query, 200)
	if eventLimit.Complete || eventLimit.Reason != "candidate_limit" || eventLimit.HTTPResponses != nil {
		t.Fatalf("truncated event cohort claimed: %+v", eventLimit)
	}
}
