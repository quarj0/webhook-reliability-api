package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"sort"
	"strings"
	"sync"
	"testing"
	"time"
)

type pressureSample struct {
	code           int
	elapsed        time.Duration
	id, body, path string
	tenant         testTenant
	units          int
	reason         string
}

func pressureRun(h http.Handler, start time.Time, length, rate int, tenants []testTenant, name string, mixed bool) []pressureSample {
	results := make([]pressureSample, length)
	var jobs sync.WaitGroup
	for i := range length {
		tenant := tenants[i%len(tenants)]
		payload := strings.Repeat("x", 1024)
		if mixed && i%13 == 0 {
			payload = strings.Repeat("x", 8192)
		}
		id := fmt.Sprintf("%s:%d", name, i)
		path, body, units := "/api/v2/events/", fmt.Sprintf("{%q:%q,%q:%q,%q:{%q:%q}}", "endpoint", tenant.endpoints[0], "event_type", "fixture.contention", "payload", "data", payload), 1
		if mixed && i%10 == 0 {
			var other map[string]any
			_ = json.Unmarshal([]byte(body), &other)
			other["endpoint"] = tenant.endpoints[1]
			two, _ := json.Marshal(other)
			path, body, units = "/api/v2/events/fanout/", "{\"deliveries\":["+body+","+string(two)+"]}", 2
		}
		due := start.Add(time.Duration(i) * time.Second / time.Duration(rate))
		jobs.Go(func() {
			time.Sleep(time.Until(due))
			rec := creditRequest(h, "POST", path, tenant.key, id, body)
			var activeErr struct {
				Code string `json:"code"`
			}
			if rec.Code >= 400 {
				_ = json.Unmarshal(rec.Body.Bytes(), &activeErr)
			}
			results[i] = pressureSample{rec.Code, time.Since(due), id, body, path, tenant, units, activeErr.Code}
			if rec.Code == 429 && rec.Header().Get("Retry-After") == "" {
				results[i].code = -429
			}
		})
	}
	jobs.Wait()
	return results
}
func pressureSummary(t *testing.T, label string, results []pressureSample, from, to int) (map[int]int, time.Duration) {
	t.Helper()
	minimum, maximum := min(from, to), max(from, to)
	codes := map[int]int{}
	reasons := map[string]int{}
	lat := make([]time.Duration, 0, len(results))
	confirmed := make([]time.Duration, 0, len(results))
	for _, v := range results {
		if v.code != minimum && v.code != maximum && v.code != 503 && v.code != 429 {
			t.Fatalf("%s unexpected HTTP %d", label, v.code)
		}
		codes[v.code]++
		if v.reason != "" {
			reasons[v.reason]++
		}
		lat = append(lat, v.elapsed)
		if v.code < 300 {
			confirmed = append(confirmed, v.elapsed)
		}
	}
	sort.Slice(lat, func(i, j int) bool { return lat[i] < lat[j] })
	sort.Slice(confirmed, func(i, j int) bool { return confirmed[i] < confirmed[j] })
	percentile := func(values []time.Duration, rank int) time.Duration {
		if len(values) == 0 {
			return 0
		}
		return values[(len(values)*rank+99)/100-1]
	}
	p95 := percentile(lat, 95)
	t.Logf("%s requests=%d codes=%v reasons=%v all-p50=%s all-p95=%s all-p99=%s accepted=%d accepted-p50=%s accepted-p95=%s accepted-p99=%s",
		label, len(results), codes, reasons, percentile(lat, 50), p95, percentile(lat, 99),
		len(confirmed), percentile(confirmed, 50), percentile(confirmed, 95), percentile(confirmed, 99))
	return codes, p95
}

// Opt-in sustained pressure experiment. Never points at a deployed service.
func TestCreditHoldFundedIsolationLoad(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_RUN_CREDIT_HOLD_PRESSURE") != "1" {
		t.Skip("set HOOKSTRIDE_RUN_CREDIT_HOLD_PRESSURE=1 and use a fresh disposable database")
	}
	_, pool := deliveryTestDatabase(t)
	ctx, cancel := context.WithTimeout(t.Context(), 2*time.Minute)
	defer cancel()
	var existing int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.projects").Scan(&existing); err != nil || existing != 0 {
		t.Fatalf("a fresh, isolated fixture database is required: projects=%d err=%v", existing, err)
	}
	scenario := os.Getenv("HOLD_PRESSURE_SCENARIO")
	var exhausted []testTenant
	workCredits := 0
	if scenario == "all-funded" {
		workCredits = 5000
	}
	for range 24 {
		tenant := seedTenant(t, ctx, pool, 0)
		seedCreditHoldWorkspace(t, ctx, pool, workCredits, 1000, tenant)
		exhausted = append(exhausted, tenant)
	}
	workset := exhausted
	if os.Getenv("HOLD_PRESSURE_SKEW") == "1" {
		workset = nil
		for _, tenant := range exhausted[1:] {
			workset = append(workset, exhausted[0], exhausted[0], exhausted[0], tenant)
		}
	}
	var fundedTenants []testTenant
	for range 4 {
		tenant := seedTenant(t, ctx, pool, 0)
		seedCreditHoldWorkspace(t, ctx, pool, 1000, 1000, tenant)
		fundedTenants = append(fundedTenants, tenant)
	}
	writer := openPool(ctx, os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"), 12)
	defer writer.Close()
	reader := openPool(ctx, os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"), 4)
	defer reader.Close()
	var gate *projectAdmission
	profile := os.Getenv("HOLD_PRESSURE_ADMISSION")
	if profile == "" {
		profile = "default"
	}
	if profile != "unprotected" {
		gate = newDefaultRuntimeAdmission(postgresStore{reader})
		if profile == "shared" {
			gate.fair = &fairWriter{capacity: 12, maxWaiting: 32}
			gate.enableBoundedLocalWait()
			gate.rateRetryAfter = "1"
			gate.rate = newGroupedProjectRate(postgresStore{writer}, 100*time.Millisecond, 60).take
		}
	}
	t.Logf("admission profile=%q", profile)
	h := (api{publicV2API: true, writes: newGroupedIntake(postgresStore{writer}), reads: postgresStore{reader}, admission: gate}).routes()
	if scenario == "disabled" {
		if _, e := pool.Exec(ctx, "UPDATE hookstride_data.credit_hold_runtime SET admission_contract_version=0,worker_until=NULL WHERE singleton"); e != nil {
			t.Fatal(e)
		}
	}
	targetStatus := 202
	if scenario == "all-funded" {
		targetStatus = 201
	}
	if scenario == "disabled" {
		targetStatus = 429
	}
	t.Logf("scenario=%s target-work-status=%d", scenario, targetStatus)
	const fundedRequests = 96
	baseline, _ := pressureSummary(t, "funded-only fixed 48/s", pressureRun(h, time.Now().Add(100*time.Millisecond), fundedRequests, 48, fundedTenants, "baseline", false), 201, 201)
	fundedConfirmed := baseline[201]
	totalAcceptedUnits := 0
	sawBusy := false
	for _, rate := range []int{80, 160, 320, 460} {
		start := time.Now().Add(150 * time.Millisecond)
		wait := make(chan []pressureSample, 1)
		go func() {
			wait <- pressureRun(h, start, fundedRequests, 48, fundedTenants, fmt.Sprintf("funded-%d", rate), false)
		}()
		samples := pressureRun(h, start, rate*2, rate, workset, fmt.Sprintf("exhausted-%d", rate), true)
		c, _ := pressureSummary(t, fmt.Sprintf("hold fixed %d/s", rate), samples, targetStatus, 429)
		funded, _ := pressureSummary(t, fmt.Sprintf("funded mixed with hold %d/s", rate), <-wait, 201, 201)
		fundedConfirmed += funded[201]
		confirmedByWorkspace := map[string]int{}
		for _, tenant := range exhausted {
			confirmedByWorkspace[tenant.project] = 0
		}
		for _, sample := range samples {
			if sample.code == targetStatus {
				confirmedByWorkspace[sample.tenant.project]++
			}
		}
		low, high, zero := len(samples), 0, 0
		for _, count := range confirmedByWorkspace {
			low = min(low, count)
			high = max(high, count)
			if count == 0 {
				zero++
			}
		}
		t.Logf("fairness %d/s workspaces=%d min=%d max=%d zero=%d", rate, len(confirmedByWorkspace), low, high, zero)
		for _, sample := range samples {
			if sample.code == 202 {
				totalAcceptedUnits += sample.units
			}
			if sample.code == 201 {
				fundedConfirmed += sample.units
			}
		}
		if c[429] > 0 && targetStatus == 202 {
			sawBusy = true
			var absent pressureSample
			for _, sample := range samples {
				if sample.code == 429 && sample.reason == "CREDIT_HOLD_BUSY" {
					absent = sample
					break
				}
			}
			if absent.id == "" {
				t.Log("no transient credit hold busy response to retry")
				continue
			}
			var exists bool
			if e := pool.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM hookstride_data.acceptance_receipts WHERE project_id=$1 AND idempotency_key=$2)", absent.tenant.project, absent.id).Scan(&exists); e != nil || exists {
				t.Fatalf("unaccepted receipt persisted %t %v", exists, e)
			}
			rec := creditRequest(h, "POST", absent.path, absent.tenant.key, absent.id, absent.body)
			// In the unprotected comparison a noisy tenant can fill its
			// real buffer before this retry. A capacity denial is correct
			// only if there is still no durable receipt for that key.
			if profile == "unprotected" && rec.Code == 429 {
				var denial struct {
					Code string `json:"code"`
				}
				if json.Unmarshal(rec.Body.Bytes(), &denial) == nil && denial.Code == "CREDIT_HOLD_BUFFER_FULL" {
					if e := pool.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM hookstride_data.acceptance_receipts WHERE project_id=$1 AND idempotency_key=$2)", absent.tenant.project, absent.id).Scan(&exists); e != nil || exists {
						t.Fatalf("full buffer accepted a denied retry: %t %v", exists, e)
					}
					t.Log("unprotected comparison legitimately reached its workspace capacity; retry remains unaccepted")
					continue
				}
			}
			if rec.Code != 202 {
				t.Fatalf("same-key retry after pressure returned %d: %s", rec.Code, rec.Body.String())
			}
			repeat := creditRequest(h, "POST", absent.path, absent.tenant.key, absent.id, absent.body)
			if repeat.Code != 200 {
				t.Fatalf("repeat returned %d: %s", repeat.Code, repeat.Body.String())
			}
			type proof struct {
				ID      string    `json:"id"`
				Status  string    `json:"status"`
				Expires time.Time `json:"credit_hold_expires_at"`
				Events  []proof   `json:"events"`
			}
			var one, two proof
			if json.Unmarshal(rec.Body.Bytes(), &one) != nil || json.Unmarshal(repeat.Body.Bytes(), &two) != nil {
				t.Fatal("invalid retry receipts")
			}
			compare := func(a, b proof) bool {
				return uuidPattern.MatchString(a.ID) && a.ID == b.ID && a.Status == heldCreditStatus && a.Status == b.Status && !a.Expires.IsZero() && a.Expires.Equal(b.Expires)
			}
			if absent.units == 1 {
				if !compare(one, two) {
					t.Fatal("single retry changed stable held identity")
				}
			} else {
				if len(one.Events) != absent.units || len(two.Events) != absent.units {
					t.Fatal("fanout receipt incomplete")
				}
				for i, v := range one.Events {
					if !compare(v, two.Events[i]) {
						t.Fatal("fanout retry changed stable held identity")
					}
				}
			}
			totalAcceptedUnits += absent.units
		}
	}
	if os.Getenv("DRAIN_MODE") == "candidate" && targetStatus == 202 && !sawBusy && profile == "unprotected" {
		t.Fatal("candidate did not exercise pressure")
	}
	if os.Getenv("HOLD_PRESSURE_RECOVERY") == "1" && targetStatus == 202 {
		recovery := pressureRun(h, time.Now().Add(100*time.Millisecond), len(exhausted), 40, exhausted, "empty-lane-recovery", false)
		recovered, _ := pressureSummary(t, "same-writer dynamic recovery after surge; 1 per workspace", recovery, 202, 429)
		capped := 0
		for _, sample := range recovery {
			if sample.code == 202 {
				totalAcceptedUnits += sample.units
			} else if profile == "unprotected" && sample.code == 429 && sample.reason == "CREDIT_HOLD_BUFFER_FULL" {
				var exists bool
				if e := pool.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM hookstride_data.acceptance_receipts WHERE project_id=$1 AND idempotency_key=$2)", sample.tenant.project, sample.id).Scan(&exists); e != nil || exists {
					t.Fatalf("full buffer accepted a denied recovery: %t %v", exists, e)
				}
				capped++
			}
		}
		if recovered[202]+capped != len(exhausted) {
			t.Fatalf("not all workspaces with capacity recovered after pressure: %v", recovered)
		}
	}
	var active, consumed, fundedJobs, holdsQueued int
	q := "SELECT active_items FROM hookstride_data.credit_hold_runtime"
	if e := pool.QueryRow(ctx, q).Scan(&active); e != nil || active != totalAcceptedUnits {
		t.Fatalf("fleet units got %d expected %d %v", active, totalAcceptedUnits, e)
	}
	q = "SELECT (SELECT sum(consumed) FROM hookstride_data.workspace_intake_grants),(SELECT count(*) FROM hookstride_data.delivery_outbox),(SELECT count(*) FROM hookstride_data.delivery_outbox o JOIN hookstride_data.events e ON o.event_id=e.id WHERE e.credit_hold_id IS NOT NULL)"
	if e := pool.QueryRow(ctx, q).Scan(&consumed, &fundedJobs, &holdsQueued); e != nil || consumed != fundedConfirmed || fundedJobs != consumed || holdsQueued != 0 {
		t.Fatalf("charge/job ledger %d %d %d %v", consumed, fundedJobs, holdsQueued, e)
	}
}
