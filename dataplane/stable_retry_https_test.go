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
	"strconv"
	"sync"
	"testing"
	"time"
)

type retryOffer struct {
	tenant, number int
	due            time.Time
}
type retryObservation struct {
	offer      retryOffer
	id         string
	status     int
	kind       string
	retryDelay time.Duration
	elapsed    time.Duration
}
type retryResult struct {
	first    retryObservation
	final    retryObservation
	attempts int
}

// Fixed offered first-pass load with an independently bounded, stable-key
// retry pipeline. Disposable PostgreSQL and verified HTTP/2/TLS only.
func TestV2DefaultAdmissionStableRetryHTTPS(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_STABLE_RETRY_HTTPS") != "1" {
		t.Skip("requires explicit disposable stable-retry HTTPS load opt-in")
	}
	_, admin := deliveryTestDatabase(t)
	ctx, cancel := context.WithTimeout(context.Background(), 150*time.Second)
	defer cancel()
	const seconds = 30
	const offerRate = 520
	const count = seconds * offerRate
	dsn := os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
	writer := openPool(ctx, dsn, 12)
	defer writer.Close()
	reader := openPool(ctx, dsn, 4)
	defer reader.Close()
	tenants := make([]testTenant, 7)
	for i := range tenants {
		tenants[i] = seedTenant(t, ctx, admin, seconds*100+1200)
	}
	gate := newDefaultRuntimeAdmission(postgresStore{reader})
	store := &openLoopStore{ingressStore: newGroupedIntake(postgresStore{writer})}
	defer store.report(t, reader, writer)
	server := httptest.NewUnstartedServer(api{publicV2API: true, writes: store, reads: postgresStore{reader}, admission: gate}.routes())
	server.EnableHTTP2 = true
	server.StartTLS()
	defer server.Close()
	client := server.Client()
	transport := client.Transport.(*http.Transport).Clone()
	transport.ForceAttemptHTTP2 = true
	transport.MaxIdleConns = 128
	transport.MaxIdleConnsPerHost = 128
	client.Transport = transport
	client.Timeout = 6 * time.Second
	defer client.CloseIdleConnections()
	send := func(o retryOffer) retryObservation {
		result := retryObservation{offer: o}
		tenant := tenants[o.tenant]
		body := fmt.Appendf(nil, `{"endpoint":%q,"event_type":"fixture.stable_retry","payload":{"n":%d}}`, tenant.endpoints[0], o.number)
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, server.URL+"/api/v2/events/", bytes.NewReader(body))
		if err != nil {
			result.kind = "request_error"
			return result
		}
		req.Header.Set("Authorization", "Bearer "+tenant.key)
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Idempotency-Key", fmt.Sprintf("stable-retry-%d", o.number))
		resp, err := client.Do(req)
		result.elapsed = time.Since(o.due)
		if err != nil {
			result.kind = "transport_error:" + openLoopFailureKind(err)
			return result
		}
		result.status = resp.StatusCode
		raw, err := io.ReadAll(io.LimitReader(resp.Body, 4096))
		resp.Body.Close()
		result.elapsed = time.Since(o.due)
		if err != nil || resp.TLS == nil || resp.ProtoMajor != 2 || len(resp.TLS.VerifiedChains) == 0 {
			result.kind = "invalid_tls_or_read"
			return result
		}
		if resp.StatusCode == 201 || resp.StatusCode == 200 {
			var ev event
			if json.Unmarshal(raw, &ev) != nil || ev.ID == "" {
				result.kind = "invalid_receipt"
				return result
			}
			result.id = ev.ID
			return result
		}
		var problem struct {
			Code string `json:"code"`
		}
		if json.Unmarshal(raw, &problem) != nil {
			result.kind = "invalid_error"
			return result
		}
		if !(resp.StatusCode == 503 && problem.Code == "SERVICE_BUSY" || resp.StatusCode == 429 && (problem.Code == "PROJECT_CONCURRENCY_LIMIT" || problem.Code == "PROJECT_RATE_LIMIT")) {
			result.kind = fmt.Sprintf("unexpected_%d_%s", resp.StatusCode, problem.Code)
			return result
		}
		val := resp.Header.Get("Retry-After")
		if seconds, err := strconv.Atoi(val); err == nil && seconds >= 0 {
			result.retryDelay = time.Duration(seconds) * time.Second
		} else if deadline, err := http.ParseTime(val); err == nil {
			result.retryDelay = max(0, time.Until(deadline))
		} else {
			result.kind = "invalid_retry_after"
			return result
		}
		result.kind = "retryable"
		return result
	}
	firstQueue := make(chan retryOffer, 1024)
	retryQueue := make(chan retryObservation, count)
	results := make(chan retryResult, count)
	var firstWorkers, retryWorkers sync.WaitGroup
	for range 128 {
		firstWorkers.Go(func() {
			for o := range firstQueue {
				r := send(o)
				if r.kind == "retryable" {
					retryQueue <- r
				} else {
					results <- retryResult{first: r, final: r, attempts: 1}
				}
			}
		})
	}
	for range 16 {
		retryWorkers.Go(func() {
			for initial := range retryQueue {
				current := initial
				attempts := 1
				// Preserve the server's Retry-After and add deterministic bounded
				// exponential backoff/jitter. Never retry a non-transient response.
				for current.kind == "retryable" && attempts < 5 {
					backoff := max(current.retryDelay, time.Duration(1<<(attempts-1))*150*time.Millisecond)
					jitter := time.Duration((initial.offer.number+initial.offer.tenant*17)%101) * time.Millisecond
					timer := time.NewTimer(backoff + jitter)
					select {
					case <-ctx.Done():
						timer.Stop()
						current.kind = "retry_budget_exhausted"
					case <-timer.C:
						current = send(initial.offer)
						attempts++
					}
				}
				if current.kind == "retryable" {
					current.kind = "retry_budget_exhausted"
				}
				results <- retryResult{first: initial, final: current, attempts: attempts}
			}
		})
	}
	start := time.Now().Add(100 * time.Millisecond)
	for tick := 0; tick < seconds*100; tick++ {
		due := start.Add(time.Duration(tick) * 10 * time.Millisecond)
		time.Sleep(max(0, time.Until(due)))
		for project := 0; project < 7; project++ {
			if project >= 5 && tick%10 != 0 {
				continue
			}
			o := retryOffer{project, tick, due}
			select {
			case firstQueue <- o:
			default:
				r := retryObservation{offer: o, kind: "generator_saturated"}
				results <- retryResult{first: r, final: r}
			}
		}
	}
	close(firstQueue)
	firstWorkers.Wait()
	close(retryQueue)
	retryWorkers.Wait()
	close(results)
	type stats struct {
		first, retry, eventual, exhausted, errors, extra int
		initialLat, finalLat, retryLat                   []float64
		ids                                              map[string]string
		recovered                                        []retryOffer
	}
	totals := make([]stats, 7)
	for i := range totals {
		totals[i].ids = map[string]string{}
	}
	observations := 0
	for r := range results {
		observations++
		s := &totals[r.first.offer.tenant]
		s.initialLat = append(s.initialLat, float64(r.first.elapsed.Microseconds())/1000)
		if r.first.id != "" && r.first.status == 201 {
			s.first++
		} else if r.first.kind == "retryable" {
			s.retry++
		} else {
			s.errors++
			t.Errorf("unexpected first-pass project=%d offer=%d status=%d kind=%s", r.first.offer.tenant, r.first.offer.number, r.first.status, r.first.kind)
		}
		if r.final.id != "" && r.final.kind == "" {
			s.eventual++
			s.finalLat = append(s.finalLat, float64(r.final.elapsed.Microseconds())/1000)
			key := fmt.Sprintf("stable-retry-%d", r.first.offer.number)
			if _, exists := s.ids[key]; exists {
				t.Fatal("duplicate original offer")
			}
			s.ids[key] = r.final.id
			if r.first.kind == "retryable" {
				s.recovered = append(s.recovered, r.first.offer)
				s.retryLat = append(s.retryLat, float64(r.final.elapsed.Microseconds())/1000)
			}
		} else if r.final.kind == "retry_budget_exhausted" {
			s.exhausted++
		} else if r.first.kind == "retryable" {
			s.errors++
			t.Errorf("retry failure kind=%s", r.final.kind)
		}
		s.extra += max(0, r.attempts-1)
	}
	if observations != count {
		t.Fatalf("observed %d original offers, want %d", observations, count)
	}
	totalFirst, totalEventual, totalExtra, totalExhausted := 0, 0, 0, 0
	percentile := func(v []float64, q float64) float64 {
		if len(v) == 0 {
			return -1
		}
		return loadPercentile(v, q)
	}
	for i, s := range totals {
		want := seconds * 100
		if i >= 5 {
			want = seconds * 10
		}
		totalFirst += s.first
		totalEventual += s.eventual
		totalExtra += s.extra
		totalExhausted += s.exhausted
		slices.Sort(s.initialLat)
		slices.Sort(s.finalLat)
		slices.Sort(s.retryLat)
		t.Logf("project=%d offered=%d first=%d retryable=%d eventual=%d exhausted=%d errors=%d extra_attempts=%d first_all_p99=%.2fms eventual_p50/p95/p99=%.2f/%.2f/%.2fms", i, want, s.first, s.retry, s.eventual, s.exhausted, s.errors, s.extra, percentile(s.initialLat, .99), percentile(s.finalLat, .5), percentile(s.finalLat, .95), percentile(s.finalLat, .99))
		if len(s.retryLat) > 0 {
			t.Logf("project=%d recovered=%d recovered_p50/p95/p99=%.2f/%.2f/%.2fms", i, len(s.retryLat), percentile(s.retryLat, .5), percentile(s.retryLat, .95), percentile(s.retryLat, .99))
		}
		if s.first+s.retry+s.errors != want || s.eventual != want || s.exhausted != 0 || s.errors != 0 {
			t.Errorf("eventual acceptance gate failed for project %d", i)
		}
		// A repeated recovered request must confirm the exact stable ID, not
		// create another paid event. Repeat any recovered keys at low rate.
		for _, o := range s.recovered {
			r := send(o)
			if r.status != 200 || r.kind != "" || r.id != s.ids[fmt.Sprintf("stable-retry-%d", o.number)] {
				t.Errorf("duplicate confirmation changed receipt project=%d", i)
			}
		}
		var usage, events, queued, receipts int
		if err := admin.QueryRow(ctx, `SELECT
   (SELECT COALESCE(sum(accepted),0) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
   (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
   (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
   (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid)`, tenants[i].project).Scan(&usage, &events, &queued, &receipts); err != nil || usage != s.eventual || events != usage || queued != usage || receipts != usage {
			t.Errorf("ledger mismatch project=%d %d/%d/%d/%d: %v", i, usage, events, queued, receipts, err)
		}
		rows, err := admin.Query(ctx, `SELECT idempotency_key,result->0->>'id' FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid`, tenants[i].project)
		if err != nil {
			t.Fatal(err)
		}
		seen := map[string]bool{}
		for rows.Next() {
			var key, id string
			if err := rows.Scan(&key, &id); err != nil {
				t.Fatal(err)
			}
			if s.ids[key] != id || id == "" || seen[id] {
				t.Errorf("missing or duplicate canonical receipt project=%d", i)
			}
			seen[id] = true
		}
		if err := rows.Err(); err != nil {
			t.Fatal(err)
		}
		rows.Close()
		if len(seen) != s.eventual {
			t.Errorf("receipt reconciliation mismatch project=%d", i)
		}
	}
	t.Logf("offered=%d first_pass=%d eventual=%d extra_attempts=%d exhausted=%d total_elapsed=%s", count, totalFirst, totalEventual, totalExtra, totalExhausted, time.Since(start))
}
