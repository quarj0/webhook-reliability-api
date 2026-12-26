package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// A small open-loop, multi-tenant, end-to-end rehearsal. Every request is
// offered on its scheduled clock, successful acknowledgement is reconciled
// with durable receipts, and real TLS receivers verify Hookstride signatures.
// No live service, deployment, or shortened retry deadlines are involved.
// The optional benchmark uses a candidate admission profile, not a deployed
// SLO; use its separate distributions to locate bottlenecks.
func TestV2MixedAcceptanceDelivery(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_MIXED_LOAD") != "1" {
		t.Skip("requires explicit disposable mixed-load opt-in")
	}
	const perProject = 200
	const workers = 24
	const projectCount = 3
	const interval = 100 * time.Millisecond
	const burst = 5
	_, admin := deliveryTestDatabase(t)
	ctx, cancel := context.WithTimeout(t.Context(), 100*time.Second)
	defer cancel()
	dsn := os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
	writer, reader, dispatch := openPool(ctx, dsn, 12), openPool(ctx, dsn, 4), openPool(ctx, dsn, 12)
	defer writer.Close()
	defer reader.Close()
	defer dispatch.Close()
	names := []string{"healthy", "slow", "retry"}
	tenants := make([]testTenant, projectCount)
	for i := range tenants {
		tenants[i] = seedTenant(t, ctx, admin, perProject)
	}
	var retryOffered atomic.Bool
	var receiverMu sync.Mutex
	type receipt struct{ cohort, attempts int }
	received := map[string]receipt{}
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		index := slices.Index(names, strings.TrimPrefix(r.URL.Path, "/"))
		if index < 0 {
			t.Error("unexpected receiver path")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		id := r.Header.Get("X-Webhook-Id")
		verifyReceiverSignature(t, r, names[index]+"-fixture-secret", id, tenants[index].endpoints[0])
		receiverMu.Lock()
		old, exists := received[id]
		if id == "" || exists && old.cohort != index {
			t.Error("invalid or cross-tenant receipt identity")
		}
		received[id] = receipt{index, old.attempts + 1}
		receiverMu.Unlock()
		if index == 1 {
			time.Sleep(40 * time.Millisecond)
		}
		if index == 2 && retryOffered.CompareAndSwap(false, true) {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	projectIDs := []string{tenants[0].project, tenants[1].project, tenants[2].project}
	// Sample throughout admission and drain, not just after the producer stops.
	// Count includes queued and currently leased events; no precise maximum
	// is asserted between samples.
	var peakQueue atomic.Int64
	queueCtx, stopQueue := context.WithCancel(ctx)
	var queueGroup sync.WaitGroup
	queueGroup.Go(func() {
		ticker := time.NewTicker(200 * time.Millisecond)
		defer ticker.Stop()
		for {
			var pending int64
			err := admin.QueryRow(queueCtx, `SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=ANY($1::uuid[])`, projectIDs).Scan(&pending)
			if err != nil && queueCtx.Err() == nil {
				t.Errorf("queue sample failed: %v", err)
				return
			}
			for old := peakQueue.Load(); pending > old; old = peakQueue.Load() {
				if peakQueue.CompareAndSwap(old, pending) {
					break
				}
			}
			select {
			case <-queueCtx.Done():
				return
			case <-ticker.C:
			}
		}
	})
	defer func() { stopQueue(); queueGroup.Wait() }()
	var dispatchGroup sync.WaitGroup
	dispatchCtx, stopDispatch := context.WithCancel(ctx)
	defer func() { stopDispatch(); dispatchGroup.Wait() }()
	for index := range tenants {
		w := deliveryWorker{
			store: postgresStore{dispatch},
			target: deliveryTarget{scope: destinationScope{tenants[index].project, tenants[index].endpoints[0]},
				url: receiver.URL + "/" + names[index], secret: []byte(names[index] + "-fixture-secret")},
			client: receiver.Client(), notify: true, circuit: true, adaptiveDestination: true,
		}
		dispatchGroup.Go(func() { w.run(dispatchCtx, 4) })
	}
	store := &openLoopStore{ingressStore: newGroupedIntake(postgresStore{writer})}
	admission := newProjectAdmission(32, 96, (postgresStore{reader}).resolveAdmissionProject)
	admission.auth = make(chan struct{}, 64)
	admission.authPerKey = 16
	admission.fair = &fairWriter{capacity: 64, maxWaiting: 32}
	admission.writerWait = 2 * time.Second
	admission.rateRetryAfter = "1"
	admission.rate = newGroupedProjectRate(postgresStore{writer}, 10*time.Millisecond, 100).take
	store.observe(admission)
	defer store.report(t, reader, writer)
	server := httptest.NewServer(api{publicV2API: true, writes: store, reads: postgresStore{reader}, admission: admission}.routes())
	defer server.Close()
	client := server.Client()
	client.Timeout = 6 * time.Second
	client.Transport = &http.Transport{MaxIdleConns: workers, MaxIdleConnsPerHost: workers}
	defer client.CloseIdleConnections()
	jobs := make(chan offeredRequest, 128)
	results := make(chan offeredResult, projectCount*perProject)
	var requests sync.WaitGroup
	for range workers {
		requests.Go(func() {
			for job := range jobs {
				tenant := tenants[job.tenant]
				dequeued := time.Now()
				result := offeredResult{tenant: job.tenant, number: job.number}
				body := fmt.Appendf(nil, `{"endpoint":%q,"event_type":"booking.confirmed","payload":{"sequence":1}}`, tenant.endpoints[0])
				req, err := http.NewRequestWithContext(ctx, http.MethodPost, server.URL+"/api/v2/events/", bytes.NewReader(body))
				if err != nil {
					t.Error(err)
					continue
				}
				req.Header.Set("Authorization", "Bearer "+tenant.key)
				req.Header.Set("Content-Type", "application/json")
				req.Header.Set("Idempotency-Key", fmt.Sprintf("mixed-v2-%d", job.number))
				resp, err := client.Do(req)
				if err != nil {
					result.code = openLoopFailureKind(err)
				} else {
					result.status = resp.StatusCode
					raw, err := io.ReadAll(io.LimitReader(resp.Body, 4096))
					resp.Body.Close()
					var accepted event
					if result.status != http.StatusCreated || err != nil || json.Unmarshal(raw, &accepted) != nil || accepted.ID == "" {
						result.code = "not_acknowledged"
					} else {
						result.eventID = accepted.ID
					}
				}
				result.ms = float64(time.Since(job.due).Microseconds()) / 1000
				result.queueMS = float64(dequeued.Sub(job.due).Microseconds()) / 1000
				result.requestMS = float64(time.Since(dequeued).Microseconds()) / 1000
				results <- result
			}
		})
	}
	start := time.Now().Add(100 * time.Millisecond)
	for tick := 0; tick < perProject/burst; tick++ {
		due := start.Add(time.Duration(tick) * interval)
		time.Sleep(max(0, time.Until(due)))
		for index := range tenants {
			for offset := range burst {
				job := offeredRequest{tenant: index, number: tick*burst + offset, due: due}
				select {
				case jobs <- job:
				default:
					results <- offeredResult{tenant: job.tenant, number: job.number, code: "generator_saturated"}
				}
			}
		}
	}
	close(jobs)
	requests.Wait()
	close(results)
	acceptanceElapsed := time.Since(start)
	type cohortStats struct {
		latencies, requestLatencies, queueLatencies, due, firstAge, setup, receiver, completion, retryDue []float64
		ids                                                                                               map[string]string
	}
	stats := make([]cohortStats, projectCount)
	for i := range stats {
		stats[i].ids = map[string]string{}
	}
	for r := range results {
		if r.code != "" || r.status != http.StatusCreated {
			t.Errorf("project=%s request=%d HTTP=%d error=%s", names[r.tenant], r.number, r.status, r.code)
			continue
		}
		s := &stats[r.tenant]
		if _, exists := s.ids[r.eventID]; exists {
			t.Error("duplicate acknowledgement identity")
		}
		s.ids[r.eventID] = fmt.Sprintf("mixed-v2-%d", r.number)
		s.latencies = append(s.latencies, r.ms)
		s.requestLatencies = append(s.requestLatencies, r.requestMS)
		s.queueLatencies = append(s.queueLatencies, r.queueMS)
	}
	if t.Failed() {
		t.FailNow()
	}
	for {
		var pending, delivered int
		err := admin.QueryRow(ctx, `SELECT
			(SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=ANY($1::uuid[])),
			(SELECT count(*) FROM hookstride_data.events WHERE project_id=ANY($1::uuid[]) AND status='delivered')`, projectIDs).Scan(&pending, &delivered)
		if err != nil {
			t.Fatal(err)
		}
		if pending == 0 && delivered == perProject*projectCount {
			break
		}
		select {
		case <-ctx.Done():
			t.Fatalf("delivery did not reconcile: pending=%d delivered=%d", pending, delivered)
		case <-time.After(100 * time.Millisecond):
		}
	}
	stopDispatch()
	dispatchGroup.Wait()
	stopQueue()
	queueGroup.Wait()
	report := func(cohort, metric string, samples []float64) {
		t.Helper()
		if len(samples) == 0 {
			t.Errorf("%s %s: empty distribution", cohort, metric)
			return
		}
		slices.Sort(samples)
		if len(samples) == 1 {
			t.Logf("cohort=%s %s n=1 single_sample=%.2fms", cohort, metric, samples[0])
			return
		}
		t.Logf("cohort=%s %s n=%d p50=%.2fms p95=%.2fms p99=%.2fms max=%.2fms", cohort, metric, len(samples), loadPercentile(samples, .5), loadPercentile(samples, .95), loadPercentile(samples, .99), samples[len(samples)-1])
	}
	for index, tenant := range tenants {
		s := &stats[index]
		var used, events, receipts, queued, permits int
		err := admin.QueryRow(ctx, `SELECT
			(SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
			(SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid AND status='delivered'),
			(SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid),
			(SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
			(SELECT count(*) FROM hookstride_data.destination_permits WHERE project_id=$1::uuid)`, tenant.project).Scan(&used, &events, &receipts, &queued, &permits)
		if err != nil || used != perProject || events != perProject || receipts != perProject || queued != 0 || permits != 0 || len(s.ids) != perProject {
			t.Fatalf("%s count mismatch: usage=%d events=%d receipts=%d queue=%d permits=%d ids=%d err=%v", names[index], used, events, receipts, queued, permits, len(s.ids), err)
		}
		rows, err := admin.Query(ctx, `SELECT a.event_id::text,a.attempt_number,a.http_status,a.due_wait_ms,
			a.event_age_ms,a.internal_pre_dispatch_us,a.receiver_response_us,
			EXTRACT(EPOCH FROM (a.finished_at-e.created_at))*1000::double precision,
			r.idempotency_key
			FROM hookstride_data.delivery_attempts a
			JOIN hookstride_data.events e ON e.id=a.event_id
			JOIN hookstride_data.acceptance_receipts r ON r.project_id=e.project_id AND r.result->0->>'id'=e.id::text
			WHERE e.project_id=$1::uuid ORDER BY a.event_id,a.attempt_number`, tenant.project)
		if err != nil {
			t.Fatal(err)
		}
		// Retry distribution is intentionally separate from first-attempt and
		// receiver latency; event completion includes the real retry delay.
		retries := 0
		firstFinished := make(map[string]float64)
		for rows.Next() {
			var id, key string
			var attempt, status int
			var due, age, setup, receiverUS int64
			var completion float64
			if err := rows.Scan(&id, &attempt, &status, &due, &age, &setup, &receiverUS, &completion, &key); err != nil {
				rows.Close()
				t.Fatal(err)
			}
			if s.ids[id] != key || received[id].cohort != index || due < 0 || age < 0 || setup < 0 || receiverUS < 0 {
				rows.Close()
				t.Fatal("unreconciled identity or invalid measured timing")
			}
			if attempt == 1 {
				firstFinished[id] = completion
				s.due = append(s.due, float64(due))
				s.firstAge = append(s.firstAge, float64(age))
				s.setup = append(s.setup, float64(setup)/1000)
				s.receiver = append(s.receiver, float64(receiverUS)/1000)
			} else {
				if first, ok := firstFinished[id]; !ok || completion-first < 29000 {
					rows.Close()
					t.Fatal("retry occurred before the unmodified first retry deadline")
				}
				retries++
				s.retryDue = append(s.retryDue, float64(due))
			}
			if status == http.StatusNoContent {
				s.completion = append(s.completion, completion)
				if received[id].attempts != attempt {
					rows.Close()
					t.Fatal("duplicate or missing receiver attempt")
				}
			} else if index != 2 || attempt != 1 || status != 503 {
				rows.Close()
				t.Fatal("unexpected receiver failure")
			}
		}
		if err := rows.Err(); err != nil {
			rows.Close()
			t.Fatal(err)
		}
		rows.Close()
		wantRetries := 0
		if index == 2 {
			wantRetries = 1
		}
		if len(s.completion) != perProject || len(s.due) != perProject || retries != wantRetries {
			t.Fatalf("attempt reconciliation %s: first=%d complete=%d retries=%d", names[index], len(s.due), len(s.completion), retries)
		}
		report(names[index], "scheduled-to-ack", s.latencies)
		report(names[index], "request-execution", s.requestLatencies)
		report(names[index], "generator-delay", s.queueLatencies)
		report(names[index], "due-to-claim-first-attempt", s.due)
		report(names[index], "event-age-at-first-claim", s.firstAge)
		report(names[index], "internal-pre-dispatch-first-attempt", s.setup)
		report(names[index], "receiver-round-trip-first-attempt", s.receiver)
		report(names[index], "event-age-at-final-attempt", s.completion)
		if retries > 0 {
			report(names[index], "retry-scheduled-due-to-claim", s.retryDue)
		}
	}
	if len(received) != projectCount*perProject {
		t.Fatal("receiver saw unexpected or missing identities")
	}
	t.Logf("accepted=%d elapsed=%s accepted/s=%.2f delivery drain=%s 200ms sampled peak outstanding=%d", projectCount*perProject, acceptanceElapsed, float64(projectCount*perProject)/acceptanceElapsed.Seconds(), time.Since(start), peakQueue.Load())
}
