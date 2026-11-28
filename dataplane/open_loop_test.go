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
	"sync"
	"testing"
	"time"
)

type offeredRequest struct {
	tenant int
	number int
	due time.Time
}

type offeredResult struct {
	tenant int
	status int
	code string
	rejection string
	ms float64
}

// Fixed offered rate, independent of completion time. A full load-generator
// queue is counted as a missed offer, not silently shifted to a later time.
func TestOpenLoopProjectIsolation(t *testing.T) {
	runOpenLoopProjects(t,false)
}

func TestOpenLoopSevenProjectCapacity(t *testing.T) {
	runOpenLoopProjects(t,true)
}

func runOpenLoopProjects(t *testing.T, capacityTest bool) {
	t.Helper()
	if os.Getenv("HOOKSTRIDE_OPEN_LOOP") != "1" {
		t.Skip("requires the isolated open-loop validation harness")
	}
	_, pool := deliveryTestDatabase(t)
	ctx, cancel := context.WithTimeout(t.Context(), 45*time.Second)
	defer cancel()
	dsn := os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
	writer := openPool(ctx, dsn, 12)
	defer writer.Close()
	reader := openPool(ctx, dsn, 4)
	defer reader.Close()
	projectCount, highCount := 3,1
	if capacityTest {projectCount,highCount=7,5}
	tenants:=make([]testTenant,projectCount)
	for i:=range tenants {tenants[i]=seedTenant(t,ctx,pool,2000)}
	admission := newProjectAdmission(4,32,(postgresStore{reader}).resolveAdmissionProject)
	admission.fair = &fairWriter{capacity:12,maxWaiting:32}
	admission.rateRetryAfter = "1"
	spacing,burst:=100*time.Millisecond,60
	if capacityTest {
		// Candidate in-memory admission profile, not deployed configuration.
		admission=newProjectAdmission(64,224,(postgresStore{reader}).resolveAdmissionProject)
		admission.auth=make(chan struct{},64)
		admission.authPerKey=16
		admission.writerWait=2*time.Second
		// These are request slots, not database connections. Permit enough
		// concurrent requests to form batches while the writer pool stays at 12.
		admission.fair=&fairWriter{capacity:64,maxWaiting:160}
		admission.rateRetryAfter="1"
		spacing,burst=10*time.Millisecond,100
	}
	admission.rate = func(ctx context.Context, project string) (bool,error) {
		return (postgresStore{writer}).takeProjectToken(ctx,project,spacing,burst)
	}
	if capacityTest {
		admission.rate=newGroupedProjectRate(postgresStore{writer},spacing,burst).take
	}
	server := httptest.NewServer(api{writes:newGroupedIntake(postgresStore{writer}),reads:postgresStore{reader},admission:admission}.routes())
	defer server.Close()
	client := server.Client()
	client.Timeout = 6*time.Second
	client.Transport = &http.Transport{MaxIdleConns:64,MaxIdleConnsPerHost:64}
	defer client.CloseIdleConnections()
	ticks,interval,offered:=80,100*time.Millisecond,960
	generatorWorkers,queueSize:=32,64
	if capacityTest {ticks,interval,offered=800,10*time.Millisecond,4160;generatorWorkers,queueSize=128,1024}
	queue := make(chan offeredRequest,queueSize)
	results := make(chan offeredResult,offered)
	var group sync.WaitGroup
	for range generatorWorkers {
		group.Go(func(){
			for item := range queue {
				tenant := tenants[item.tenant]
				body := fmt.Appendf(nil,`{"endpoint":%q,"event_type":"fixture.open_loop","payload":{"n":%d}}`,tenant.endpoints[0],item.number)
				req,err := http.NewRequestWithContext(ctx,http.MethodPost,server.URL+"/api/v1/events/",bytes.NewReader(body))
				if err != nil {t.Error(err);continue}
				req.Header.Set("Authorization","Bearer "+tenant.key)
				req.Header.Set("Content-Type","application/json")
				req.Header.Set("Idempotency-Key",fmt.Sprintf("open-loop-%d",item.number))
				resp,err := client.Do(req)
				result := offeredResult{tenant:item.tenant,ms:float64(time.Since(item.due).Microseconds())/1000}
				if err != nil {
					result.code="transport_error"
				} else {
					result.status=resp.StatusCode
					raw,readErr:=io.ReadAll(io.LimitReader(resp.Body,4096))
					resp.Body.Close()
					result.ms=float64(time.Since(item.due).Microseconds())/1000
					if readErr != nil { result.code="transport_error" } else if resp.StatusCode==429 || resp.StatusCode==503 {
						if resp.Header.Get("Retry-After")=="" {t.Error("overload response missing Retry-After")}
						var problem struct { Code string `json:"code"` }
						if json.Unmarshal(raw,&problem)!=nil {
							result.code="invalid_error_response"
						} else if resp.StatusCode==429 && problem.Code!="PROJECT_CONCURRENCY_LIMIT" && problem.Code!="PROJECT_RATE_LIMIT" {
							result.code="unexpected_throttle"
						} else if resp.StatusCode==503 && problem.Code!="SERVICE_BUSY" {
							result.code="unexpected_service_failure"
						} else {
							result.rejection=problem.Code
						}
					}
				}
				results <- result
			}
		})
	}
	// 100 requests/sec for noisy project; 10/sec each for two quiet
	// projects. A 100ms schedule is fixed regardless of server throughput.
	start := time.Now().Add(100*time.Millisecond)
	for tick:=0;tick<ticks;tick++ {
		due:=start.Add(time.Duration(tick)*interval)
		if delay:=time.Until(due);delay>0 {time.Sleep(delay)}
		var scheduled []int
		if capacityTest {
			for project:=0;project<highCount;project++ {scheduled=append(scheduled,project)}
			if tick%10==0 {scheduled=append(scheduled,5,6)}
		} else {
			scheduled=[]int{0,0,0,0,0,0,0,0,0,0,1,2}
		}
		for offset,tenant:=range scheduled {
			item:=offeredRequest{tenant:tenant,number:tick*12+offset,due:due}
			select {
			case queue<-item:
			default: results<-offeredResult{tenant:tenant,code:"generator_saturated"}
			}
		}
	}
	close(queue)
	group.Wait()
	t.Logf("offered schedule duration=%s, completion elapsed=%s (includes generator queue delay)",time.Duration(ticks)*interval,time.Since(start))
	close(results)
	type stats struct { accepted, throttled, rateLimited, concurrencyLimited, busy, missed, errors int; latencies []float64 }
	totals:=make([]stats,len(tenants))
	for r:=range results {
		s:=&totals[r.tenant]
		switch {
		case r.code=="generator_saturated":s.missed++
		case r.code!="":s.errors++
		case r.status==201:s.accepted++;s.latencies=append(s.latencies,r.ms)
		case r.status==429:
			s.throttled++
			if r.rejection=="PROJECT_RATE_LIMIT" {s.rateLimited++} else if r.rejection=="PROJECT_CONCURRENCY_LIMIT" {s.concurrencyLimited++}
		case r.status==503:s.busy++
		default:s.errors++
		}
	}
	for i,s:=range totals {
		want:=80
		if i<highCount {want=800}
		if s.accepted+s.throttled+s.busy+s.missed+s.errors!=want {t.Fatalf("offered accounting mismatch: project %d",i)}
		var used,events,queued,receipts int
		err:=pool.QueryRow(ctx,`
			SELECT COALESCE((SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),0),
			       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
			       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
			       (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid)`,tenants[i].project).Scan(&used,&events,&queued,&receipts)
		if err!=nil || used!=s.accepted || events!=used || queued!=used || receipts!=used {t.Fatalf("project %d reconciliation accepted=%d usage=%d events=%d queued=%d receipts=%d err=%v",i,s.accepted,used,events,queued,receipts,err)}
		if s.errors!=0 || s.missed!=0 || s.accepted==0 {t.Errorf("project %d invalid or saturated generator: accepted=%d throttled=%d busy=%d missed=%d errors=%d",i,s.accepted,s.throttled,s.busy,s.missed,s.errors)}
		if capacityTest || i>=highCount {
			if s.accepted!=want {t.Errorf("eligible project %d admitted %d/%d; require 100%%",i,s.accepted,want)}
		} else if s.throttled+s.busy==0 {t.Error("noisy project never encountered backpressure")}
		if len(s.latencies)>0 {
			slices.Sort(s.latencies)
			t.Logf("project=%d offered=%d accepted=%d throttled=%d (rate=%d concurrency=%d) busy=%d missed=%d errors=%d scheduled-to-response p50=%.2fms p95=%.2fms p99=%.2fms",i,want,s.accepted,s.throttled,s.rateLimited,s.concurrencyLimited,s.busy,s.missed,s.errors,loadPercentile(s.latencies,.5),loadPercentile(s.latencies,.95),loadPercentile(s.latencies,.99))
		}
	}
}
