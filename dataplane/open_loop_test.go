package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

type offeredRequest struct {
	tenant int
	number int
	due    time.Time
}

type offeredResult struct {
	tenant      int
	number      int
	eventID     string
	status      int
	code        string
	rejection   string
	failureKind string
	ms          float64
	queueMS     float64
	requestMS   float64
	serverMS    float64
}

// Fixed offered rate, independent of completion time. A full load-generator
// queue is counted as a missed offer, not silently shifted to a later time.
func TestOpenLoopProjectIsolation(t *testing.T) {
	runOpenLoopProjects(t, false, 8)
}

// Compare the existing isolation workload using only bounded credential waiting.
// The default isolation and seven-project gates remain unchanged.
func TestOpenLoopBoundedAuthWaitCandidate(t *testing.T) {
	runOpenLoopProjectsWithAuthWait(t, false, 8, true)
}

func TestOpenLoopSevenProjectCapacity(t *testing.T) {
	runOpenLoopProjects(t, true, 8)
}

// The sustained gate is separate and explicit. Never silently reduce its
// offered rate or count eventual retries as first-pass acceptance.
func TestOpenLoopSustainedCapacity(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_SUSTAINED_LOAD") != "1" {
		t.Skip("requires explicit isolated sustained-load opt-in")
	}
	runOpenLoopProjects(t, true, 30)
}

// Log only bounded categories, never request URLs, bodies, keys or raw errors.
func openLoopFailureKind(err error) string {
	if errors.Is(err, context.DeadlineExceeded) {
		return "deadline_exceeded"
	}
	if errors.Is(err, context.Canceled) {
		return "context_cancelled"
	}
	if errors.Is(err, io.ErrUnexpectedEOF) || errors.Is(err, io.EOF) {
		return "unexpected_eof"
	}
	var netErr net.Error
	if errors.As(err, &netErr) && netErr.Timeout() {
		return "network_timeout"
	}
	return "other_transport_error"
}

func TestOpenLoopFailureKind(t *testing.T) {
	for _, tc := range []struct {
		err  error
		want string
	}{
		{context.DeadlineExceeded, "deadline_exceeded"},
		{context.Canceled, "context_cancelled"},
		{io.ErrUnexpectedEOF, "unexpected_eof"},
		{errors.New("synthetic"), "other_transport_error"},
	} {
		if got := openLoopFailureKind(tc.err); got != tc.want {
			t.Fatalf("failure category=%q want=%q", got, tc.want)
		}
	}
}

func logOpenLoopPressure(t *testing.T, phase string) {
	t.Helper()
	t.Logf("resource %s runtime: num_cpu=%d gomaxprocs=%d", phase, runtime.NumCPU(), runtime.GOMAXPROCS(0))
	for _, path := range []string{"/proc/pressure/cpu", "/proc/pressure/io", "/proc/pressure/memory", "/sys/fs/cgroup/cpu.stat", "/sys/fs/cgroup/cpu.max", "/sys/fs/cgroup/cpuset.cpus.effective", "/sys/fs/cgroup/memory.events"} {
		if raw, err := os.ReadFile(path); err == nil {
			t.Logf("resource %s %s: %s", phase, path, bytes.TrimSpace(raw))
		}
	}
}

func runOpenLoopProjects(t *testing.T, capacityTest bool, seconds int) {
	t.Helper()
	runOpenLoopProjectsWithAuthWait(t, capacityTest, seconds, false)
}

func runOpenLoopProjectsWithAuthWait(t *testing.T, capacityTest bool, seconds int, authWait bool) {
	t.Helper()
	if os.Getenv("HOOKSTRIDE_OPEN_LOOP") != "1" {
		t.Skip("requires the isolated open-loop validation harness")
	}
	_, pool := deliveryTestDatabase(t)
	ctx, cancel := context.WithTimeout(t.Context(), time.Duration(seconds+60)*time.Second)
	defer cancel()
	dsn := os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
	writer := openPool(ctx, dsn, 12)
	defer writer.Close()
	reader := openPool(ctx, dsn, 4)
	defer reader.Close()
	projectCount, highCount := 3, 1
	if capacityTest {
		projectCount, highCount = 7, 5
	}
	tenants := make([]testTenant, projectCount)
	for i := range tenants {
		tenants[i] = seedTenant(t, ctx, pool, seconds*100+1200)
	}
	admission := newRuntimeAdmission(postgresStore{reader}, authWait)
	admission.fair = &fairWriter{capacity: 12, maxWaiting: 32}
	admission.enableBoundedLocalWait()
	admission.rateRetryAfter = "1"
	spacing, burst := 100*time.Millisecond, 60
	if capacityTest {
		// Candidate in-memory admission profile, not deployed configuration.
		admission = newProjectAdmission(64, 224, (postgresStore{reader}).resolveAdmissionProject)
		admission.auth = make(chan struct{}, 64)
		admission.authPerKey = 16
		admission.writerWait = 2 * time.Second
		// These are request slots, not database connections. Permit enough
		// concurrent requests to form batches while the writer pool stays at 12.
		admission.fair = &fairWriter{capacity: 64, maxWaiting: 160}
		admission.rateRetryAfter = "1"
		spacing, burst = 10*time.Millisecond, 100
	}
	admission.rate = func(ctx context.Context, project string) (bool, error) {
		return (postgresStore{writer}).takeProjectToken(ctx, project, spacing, burst)
	}
	if capacityTest {
		admission.rate = newGroupedProjectRate(postgresStore{writer}, spacing, burst).take
	}
	var busyMu sync.Mutex
	busyStages := map[string]int{}
	admission.observeBusy = func(stage string) {
		busyMu.Lock()
		defer busyMu.Unlock()
		busyStages[stage]++
	}
	store := &openLoopStore{ingressStore: newGroupedIntake(postgresStore{writer})}
	store.observe(admission)
	defer store.report(t, reader, writer)
	server := httptest.NewServer(api{publicV2API: true, writes: store, reads: postgresStore{reader}, admission: admission}.routes())
	defer server.Close()
	client := server.Client()
	client.Timeout = 6 * time.Second
	client.Transport = &http.Transport{MaxIdleConns: 64, MaxIdleConnsPerHost: 64}
	defer client.CloseIdleConnections()
	ticks, interval, offered := seconds*10, 100*time.Millisecond, seconds*120
	generatorWorkers, queueSize := 32, 64
	if capacityTest {
		ticks, interval, offered = seconds*100, 10*time.Millisecond, seconds*520
		generatorWorkers, queueSize = 128, 1024
	}
	queue := make(chan offeredRequest, queueSize)
	results := make(chan offeredResult, offered)
	var group sync.WaitGroup
	for range generatorWorkers {
		group.Go(func() {
			for item := range queue {
				dequeued := time.Now()
				tenant := tenants[item.tenant]
				body := fmt.Appendf(nil, `{"endpoint":%q,"event_type":"fixture.open_loop","payload":{"n":%d}}`, tenant.endpoints[0], item.number)
				req, err := http.NewRequestWithContext(ctx, http.MethodPost, server.URL+"/api/v2/events/", bytes.NewReader(body))
				if err != nil {
					t.Error(err)
					continue
				}
				req.Header.Set("Authorization", "Bearer "+tenant.key)
				req.Header.Set("Content-Type", "application/json")
				req.Header.Set("Idempotency-Key", fmt.Sprintf("open-loop-%d", item.number))
				resp, err := client.Do(req)
				result := offeredResult{tenant: item.tenant, number: item.number, ms: float64(time.Since(item.due).Microseconds()) / 1000}
				if err != nil {
					result.code = "transport_error"
					result.failureKind = openLoopFailureKind(err)
				} else {
					result.status = resp.StatusCode
					raw, readErr := io.ReadAll(io.LimitReader(resp.Body, 4096))
					resp.Body.Close()
					result.ms = float64(time.Since(item.due).Microseconds()) / 1000
					if readErr != nil {
						result.code = "transport_error"
						result.failureKind = openLoopFailureKind(readErr)
					} else if resp.StatusCode == 201 {
						var accepted event
						_, rawTiming, found := strings.Cut(resp.Header.Get("Server-Timing"), "hookstride_intake;dur=")
						ms, timingErr := strconv.ParseFloat(rawTiming, 64)
						if json.Unmarshal(raw, &accepted) != nil || accepted.ID == "" || !found || timingErr != nil || ms < 0 || math.IsNaN(ms) || math.IsInf(ms, 0) {
							result.code = "invalid_acknowledgement"
						} else {
							result.eventID = accepted.ID
							result.serverMS = ms
						}
					} else if resp.StatusCode == 429 || resp.StatusCode == 503 {
						if resp.Header.Get("Retry-After") == "" {
							t.Error("overload response missing Retry-After")
						}
						var problem struct {
							Code string `json:"code"`
						}
						if json.Unmarshal(raw, &problem) != nil {
							result.code = "invalid_error_response"
						} else if resp.StatusCode == 429 && problem.Code != "PROJECT_CONCURRENCY_LIMIT" && problem.Code != "PROJECT_RATE_LIMIT" {
							result.code = "unexpected_throttle"
						} else if resp.StatusCode == 503 && problem.Code != "SERVICE_BUSY" {
							result.code = "unexpected_service_failure"
						} else {
							result.rejection = problem.Code
						}
					}
				}
				result.queueMS = float64(dequeued.Sub(item.due).Microseconds()) / 1000
				result.requestMS = float64(time.Since(dequeued).Microseconds()) / 1000
				results <- result
			}
		})
	}
	// 100 requests/sec for noisy project; 10/sec each for two quiet
	// projects. A 100ms schedule is fixed regardless of server throughput.
	logOpenLoopPressure(t, "before")
	start := time.Now().Add(100 * time.Millisecond)
	for tick := 0; tick < ticks; tick++ {
		due := start.Add(time.Duration(tick) * interval)
		if delay := time.Until(due); delay > 0 {
			time.Sleep(delay)
		}
		var scheduled []int
		if capacityTest {
			for project := 0; project < highCount; project++ {
				scheduled = append(scheduled, project)
			}
			if tick%10 == 0 {
				scheduled = append(scheduled, 5, 6)
			}
		} else {
			scheduled = []int{0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2}
		}
		for offset, tenant := range scheduled {
			item := offeredRequest{tenant: tenant, number: tick*12 + offset, due: due}
			select {
			case queue <- item:
			default:
				results <- offeredResult{tenant: tenant, number: item.number, code: "generator_saturated"}
			}
		}
	}
	close(queue)
	group.Wait()
	logOpenLoopPressure(t, "after")
	t.Logf("offered schedule duration=%s, completion elapsed=%s (includes generator queue delay)", time.Duration(ticks)*interval, time.Since(start))
	busyMu.Lock()
	t.Logf("intake 503 origin counts: auth_per_key=%d auth_global=%d auth_bounded_wait=%d project_slots=%d writer_queue=%d",
		busyStages["auth_per_key"], busyStages["auth_global"], busyStages["auth_bounded_wait"], busyStages["project_slots"], busyStages["writer_queue"])
	busyMu.Unlock()
	close(results)
	type stats struct {
		accepted, throttled, rateLimited, concurrencyLimited, busy, missed, errors       int
		latencies, queueLatencies, requestLatencies, serverLatencies, rejectionLatencies []float64
	}
	totals := make([]stats, len(tenants))
	outcomes := make([]map[string]offeredResult, len(tenants))
	for i := range outcomes {
		outcomes[i] = make(map[string]offeredResult)
	}
	for r := range results {
		s := &totals[r.tenant]
		key := fmt.Sprintf("open-loop-%d", r.number)
		if _, exists := outcomes[r.tenant][key]; exists {
			t.Errorf("duplicate generator result for %s", key)
		}
		outcomes[r.tenant][key] = r
		if r.code != "generator_saturated" {
			s.queueLatencies = append(s.queueLatencies, r.queueMS)
			s.requestLatencies = append(s.requestLatencies, r.requestMS)
		}
		switch {
		case r.code == "generator_saturated":
			s.missed++
		case r.code != "":
			s.errors++
			t.Logf("open-loop failure project=%d offer=%d status=%d code=%s kind=%s latency_ms=%.2f", r.tenant, r.number, r.status, r.code, r.failureKind, r.ms)
		case r.status == 201:
			s.accepted++
			s.latencies = append(s.latencies, r.ms)
			s.serverLatencies = append(s.serverLatencies, r.serverMS)
		case r.status == 429:
			s.throttled++
			s.rejectionLatencies = append(s.rejectionLatencies, r.ms)
			switch r.rejection {
			case "PROJECT_RATE_LIMIT":
				s.rateLimited++
			case "PROJECT_CONCURRENCY_LIMIT":
				s.concurrencyLimited++
			}
		case r.status == 503:
			s.busy++
			s.rejectionLatencies = append(s.rejectionLatencies, r.ms)
		default:
			s.errors++
			t.Logf("unexpected HTTP outcome project=%d offer=%d status=%d latency_ms=%.2f", r.tenant, r.number, r.status, r.ms)
		}
	}
	for i, s := range totals {
		want := seconds * 10
		if i < highCount {
			want = seconds * 100
		}
		if s.accepted+s.throttled+s.busy+s.missed+s.errors != want {
			t.Fatalf("offered accounting mismatch: project %d", i)
		}
		var used, events, queued, receipts int
		err := pool.QueryRow(ctx, `
			SELECT COALESCE((SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),0),
			       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
			       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
			       (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid)`, tenants[i].project).Scan(&used, &events, &queued, &receipts)
		if err != nil || events != used || queued != used || receipts != used {
			t.Errorf("project %d durable accounting accepted=%d usage=%d events=%d queued=%d receipts=%d err=%v", i, s.accepted, used, events, queued, receipts, err)
		}
		// Reconcile individual durable identities, not only HTTP counts.
		// A transport error or unconfirmed commit can leave a receipt.
		rows, err := pool.Query(ctx, `SELECT idempotency_key,result->0->>'id' FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid`, tenants[i].project)
		if err != nil {
			t.Errorf("project %d receipt query: %v", i, err)
			continue
		}
		confirmed, uncertain := 0, 0
		seen := make(map[string]bool)
		for rows.Next() {
			var key, id string
			if err := rows.Scan(&key, &id); err != nil {
				t.Error(err)
				break
			}
			r, ok := outcomes[i][key]
			if !ok || seen[id] || id == "" {
				t.Errorf("project %d unexpected or duplicate durable identity", i)
				continue
			}
			seen[id] = true
			switch {
			case r.status == 201 && r.code == "":
				if r.eventID != id {
					t.Errorf("project %d acknowledged identity mismatch for %s", i, key)
				}
				confirmed++
			case r.code == "transport_error" || r.code == "unexpected_service_failure" || r.code == "invalid_acknowledgement":
				uncertain++
			default:
				t.Errorf("project %d rejected/unsubmitted key %s has a durable receipt", i, key)
			}
		}
		if err := rows.Err(); err != nil {
			t.Error(err)
		}
		rows.Close()
		if confirmed != s.accepted || confirmed+uncertain != used {
			t.Errorf("project %d receipt reconciliation: confirmed=%d uncertain=%d accepted=%d usage=%d", i, confirmed, uncertain, s.accepted, used)
		}
		t.Logf("project=%d durable=%d acknowledged=%d unconfirmed-but-durable=%d", i, used, confirmed, uncertain)
		if s.errors != 0 || s.missed != 0 || s.accepted == 0 {
			t.Errorf("project %d invalid or saturated generator: accepted=%d throttled=%d busy=%d missed=%d errors=%d", i, s.accepted, s.throttled, s.busy, s.missed, s.errors)
		}
		if capacityTest || i >= highCount {
			if s.accepted != want {
				t.Errorf("eligible project %d admitted %d/%d; require 100%%", i, s.accepted, want)
			}
		} else if s.throttled+s.busy == 0 {
			t.Error("noisy project never encountered backpressure")
		}
		if len(s.queueLatencies) > 0 {
			slices.Sort(s.queueLatencies)
			slices.Sort(s.requestLatencies)
			t.Logf("project=%d submitted=%d generator_queue_ms p50=%.2f p95=%.2f p99=%.2f request_execution_ms p50=%.2f p95=%.2f p99=%.2f", i, len(s.queueLatencies), loadPercentile(s.queueLatencies, .5), loadPercentile(s.queueLatencies, .95), loadPercentile(s.queueLatencies, .99), loadPercentile(s.requestLatencies, .5), loadPercentile(s.requestLatencies, .95), loadPercentile(s.requestLatencies, .99))
		}
		for _, category := range []struct {
			name    string
			samples []float64
		}{{"accepted-server-ingestion", s.serverLatencies}, {"rejected-scheduled-to-response", s.rejectionLatencies}} {
			if len(category.samples) > 0 {
				slices.Sort(category.samples)
				t.Logf("project=%d %s n=%d p50=%.2fms p95=%.2fms p99=%.2fms", i, category.name, len(category.samples), loadPercentile(category.samples, .5), loadPercentile(category.samples, .95), loadPercentile(category.samples, .99))
			}
		}
		if len(s.latencies) > 0 {
			slices.Sort(s.latencies)
			t.Logf("project=%d offered=%d accepted=%d throttled=%d (rate=%d concurrency=%d) busy=%d missed=%d errors=%d scheduled-to-response p50=%.2fms p95=%.2fms p99=%.2fms", i, want, s.accepted, s.throttled, s.rateLimited, s.concurrencyLimited, s.busy, s.missed, s.errors, loadPercentile(s.latencies, .5), loadPercentile(s.latencies, .95), loadPercentile(s.latencies, .99))
		}
	}
}
