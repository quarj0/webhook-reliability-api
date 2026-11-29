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

	"github.com/jackc/pgx/v5/pgxpool"
)

type offeredRequest struct {
	tenant int
	number int
	due time.Time
}

type offeredResult struct {
	tenant int
	number int
	eventID string
	status int
	code string
	rejection string
	ms float64
}

// Fixed offered rate, independent of completion time. A full load-generator
// queue is counted as a missed offer, not silently shifted to a later time.
func TestOpenLoopProjectIsolation(t *testing.T) {
	runOpenLoopProjects(t,false,8,1)
}

func TestOpenLoopSevenProjectCapacity(t *testing.T) {
	runOpenLoopProjects(t,true,8,5)
}

// The sustained gate is separate and explicit. Never silently reduce its
// offered rate or count eventual retries as first-pass acceptance.
func TestOpenLoopSustainedCapacity(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_SUSTAINED_LOAD")!="1" {t.Skip("requires explicit isolated sustained-load opt-in")}
	runOpenLoopProjects(t,true,30,5)
}

func TestOpenLoopTwelveProjectCapacity(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_EXPANDED_LOAD")!="1" {t.Skip("requires explicit isolated expanded-load opt-in")}
	runOpenLoopProjects(t,true,8,10)
}

func TestOpenLoopSeventeenProjectCapacity(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_EXPANDED_LOAD")!="1" {t.Skip("requires explicit isolated expanded-load opt-in")}
	runOpenLoopProjects(t,true,8,15)
}

// Mixed-volume profiles deliberately keep quiet tenants active throughout
// heavy traffic. Rates are per project, not aggregate or eventual retries.
// The 200-project fixture is bounded; a separate hosted soak must establish
// million-event-per-project endurance without storing all results in memory.
func mixedProjectRates(heavy, medium, quiet int) []int {
	rates := make([]int, 200)
	for i := range rates {
		switch {
		case i < 100:
			rates[i] = heavy
		case i < 150:
			rates[i] = medium
		default:
			rates[i] = quiet
		}
	}
	return rates
}

func TestOpenLoopMixedTwoHundredProjects(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_MIXED_LOAD") != "1" {
		t.Skip("requires explicit isolated mixed-load opt-in")
	}
	runOpenLoopProfile(t, true, 10, 100, mixedProjectRates(10, 2, 1))
}

func TestOpenLoopMixedTwoHundredProjectsPeak(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_MIXED_PEAK_LOAD") != "1" {
		t.Skip("requires explicit isolated mixed peak-load opt-in")
	}
	runOpenLoopProfile(t, true, 8, 100, mixedProjectRates(100, 10, 1))
}

func logOpenLoopPressure(t *testing.T, phase string) {
	t.Helper()
	for _,path:=range []string{"/proc/pressure/cpu","/proc/pressure/io","/proc/pressure/memory","/sys/fs/cgroup/cpu.stat","/sys/fs/cgroup/memory.events"} {
		if raw,err:=os.ReadFile(path);err==nil {t.Logf("resource %s %s: %s",phase,path,bytes.TrimSpace(raw))}
	}
}

func runOpenLoopProjects(t *testing.T, capacityTest bool, seconds,highCount int) {
	t.Helper()
	runOpenLoopProfile(t, capacityTest, seconds, highCount, nil)
}

func runOpenLoopProfile(t *testing.T, capacityTest bool, seconds, highCount int, rates []int) {
	t.Helper()
	if os.Getenv("HOOKSTRIDE_OPEN_LOOP") != "1" {
		t.Skip("requires the isolated open-loop validation harness")
	}
	_, pool := deliveryTestDatabase(t)
	ctx, cancel := context.WithTimeout(t.Context(), time.Duration(seconds+60)*time.Second)
	defer cancel()
	dsn := os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
	writer, rate := openAdmissionWritePools(ctx, dsn, capacityTest)
	if raw := os.Getenv("HOOKSTRIDE_TEST_WRITER_POOL"); capacityTest && raw != "" {
		connections, err := strconv.Atoi(raw)
		if err != nil || connections <= 0 || connections > 12 {
			t.Fatal("expected a disposable benchmark writer pool of 1 to 12 connections")
		}
		writer.Close()
		writer = openPool(ctx, dsn, int32(connections))
		t.Logf("disposable benchmark writer pool connections=%d", connections)
	}
	defer writer.Close()
	if rate != writer {
		defer rate.Close()
	}
	reader := openPool(ctx, dsn, 4)
	defer reader.Close()
	projectCount:=highCount+2
	if rates != nil {
		projectCount = len(rates)
		for _, rate := range rates {
			if rate <= 0 || rate > 100 || 100%rate != 0 {
				t.Fatal("mixed profile requires positive rates dividing 100 ticks/second")
			}
		}
	}
	tenants:=make([]testTenant,projectCount)
	for i:=range tenants {
		limit := seconds*100+1200
		tenants[i]=seedTenant(t,ctx,pool,limit)
	}
	admission := newProjectAdmission(4,32,(postgresStore{reader}).resolveAdmissionProject)
	admission.fair = &fairWriter{capacity:12,maxWaiting:32}
	admission.enableBoundedLocalWait()
	admission.rateRetryAfter = "1"
	admission.rate = func(ctx context.Context, project string) (bool,error) {
		return (postgresStore{writer}).takeProjectToken(ctx,project,100*time.Millisecond,60)
	}
	if capacityTest {
		admission = newCapacityAdmission(postgresStore{reader}, postgresStore{rate})
	}
	var timingMu sync.Mutex
	timings:=make(map[string][]float64)
	observe:=func(stage string,elapsed time.Duration) {
		timingMu.Lock()
		defer timingMu.Unlock()
		timings[stage]=append(timings[stage],float64(elapsed.Microseconds())/1000)
	}
	admission.observe=observe
	intake:=newGroupedIntake(postgresStore{writer})
	if raw := os.Getenv("HOOKSTRIDE_TEST_WRITER_COLLECT"); capacityTest && raw != "" {
		collect, err := time.ParseDuration(raw)
		if err != nil || collect < 0 || collect > 15*time.Millisecond {
			t.Fatal("expected a disposable benchmark group collection window of 0 to 15ms")
		}
		intake.outbound.collect = collect
		t.Logf("disposable benchmark group collection window=%s", collect)
	}
	intake.atomicOutbound=capacityTest
	intake.observeWait=func(elapsed time.Duration){observe("group intake queue",elapsed)}
	intake.observeCommit=func(elapsed time.Duration,n int){observe("intake database commit",elapsed); timingMu.Lock();timings["database batch size"]=append(timings["database batch size"],float64(n));timingMu.Unlock()}
	server := httptest.NewServer(api{writes:intake,reads:postgresStore{reader},admission:admission}.routes())
	defer server.Close()
	client := server.Client()
	client.Timeout = 6*time.Second
	// Generator pool capacity should not cause avoidable connection churn.
	client.Transport = &http.Transport{MaxIdleConns:224,MaxIdleConnsPerHost:224}
	defer client.CloseIdleConnections()
	ticks,interval,offered:=seconds*10,100*time.Millisecond,seconds*120
	generatorWorkers,queueSize:=32,64
	if capacityTest {ticks,interval,offered=seconds*100,10*time.Millisecond,seconds*(highCount*100+20);generatorWorkers,queueSize=128,1024}
	if highCount>5 {generatorWorkers,queueSize=224,4096}
	if rates != nil {
		offered = 0
		for _, rate := range rates { offered += seconds*rate }
		// Bounded even for the peak fixture. Missed offers are failures, not
		// silently dropped or relabelled as server-side backpressure.
		generatorWorkers, queueSize = 224, 4096
		t.Logf("mixed profile projects=%d offered=%d rate=%d/s", projectCount, offered, offered/seconds)
	}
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
				submitted:=time.Now()
				observe("generator scheduling delay",submitted.Sub(item.due))
				resp,err := client.Do(req)
				result := offeredResult{tenant:item.tenant,number:item.number,ms:float64(time.Since(item.due).Microseconds())/1000}
				if err != nil {
					result.code="transport_error"
				} else {
					result.status=resp.StatusCode
					raw,readErr:=io.ReadAll(io.LimitReader(resp.Body,4096))
					resp.Body.Close()
					result.ms=float64(time.Since(item.due).Microseconds())/1000
					if readErr != nil { result.code="transport_error" } else if resp.StatusCode==201 {
						var accepted event
						if json.Unmarshal(raw,&accepted)!=nil || accepted.ID=="" {result.code="invalid_acknowledgement"} else {result.eventID=accepted.ID}
					} else if resp.StatusCode==429 || resp.StatusCode==503 {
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
				observe("HTTP round trip",time.Since(submitted))
				results <- result
			}
		})
	}
	// 100 requests/sec for noisy project; 10/sec each for two quiet
	// projects. A 100ms schedule is fixed regardless of server throughput.
	logOpenLoopPressure(t,"before")
	start := time.Now().Add(100*time.Millisecond)
	for tick:=0;tick<ticks;tick++ {
		due:=start.Add(time.Duration(tick)*interval)
		if delay:=time.Until(due);delay>0 {time.Sleep(delay)}
		var scheduled []int
		if rates != nil {
			// Rotate the first project to avoid a fixed-order advantage
			// when the bounded generator queue fills. Spread lower-rate
			// projects across ticks rather than synchronizing bursts.
			for offset := range rates {
				project := (tick + offset) % projectCount
				if (tick+project)%(100/rates[project]) == 0 {
					scheduled = append(scheduled, project)
				}
			}
		} else if capacityTest {
			for project:=0;project<highCount;project++ {scheduled=append(scheduled,project)}
			if tick%10==0 {scheduled=append(scheduled,highCount,highCount+1)}
		} else {
			scheduled=[]int{0,0,0,0,0,0,0,0,0,0,1,2}
		}
		for offset,tenant:=range scheduled {
			item:=offeredRequest{tenant:tenant,number:tick*(projectCount+10)+offset,due:due}
			select {
			case queue<-item:
			default: results<-offeredResult{tenant:tenant,number:item.number,code:"generator_saturated"}
			}
		}
	}
	close(queue)
	group.Wait()
	// All completed HTTP calls have returned. Lock because a timed-out
	// request may still be completing its bounded database operation.
	timingMu.Lock()
	for stage,samples:=range timings {
		slices.Sort(samples)
		if len(samples)>0 {unit:="ms";if stage=="database batch size" {unit=" events"};t.Logf("intake stage=%s n=%d p50=%.2f%s p95=%.2f%s p99=%.2f%s",stage,len(samples),loadPercentile(samples,.5),unit,loadPercentile(samples,.95),unit,loadPercentile(samples,.99),unit)}
	}
	timingMu.Unlock()
	pools := map[string]*pgxpool.Pool{"writer": writer, "reader": reader}
	if rate != writer {
		pools["rate"] = rate
	}
	for name, pool := range pools {
		stat := pool.Stat()
		t.Logf("pool=%s acquires=%d empty_acquires=%d acquire_total=%s cancelled_acquires=%d",
			name, stat.AcquireCount(), stat.EmptyAcquireCount(), stat.AcquireDuration(), stat.CanceledAcquireCount())
	}
	logOpenLoopPressure(t,"after")
	t.Logf("offered schedule duration=%s, completion elapsed=%s (includes generator queue delay)",time.Duration(ticks)*interval,time.Since(start))
	close(results)
	type stats struct { accepted, throttled, rateLimited, concurrencyLimited, busy, missed, errors int; latencies []float64 }
	totals:=make([]stats,len(tenants))
	outcomes:=make([]map[string]offeredResult,len(tenants))
	for i:=range outcomes {outcomes[i]=make(map[string]offeredResult)}
	for r:=range results {
		s:=&totals[r.tenant]
		key:=fmt.Sprintf("open-loop-%d",r.number)
		if _,exists:=outcomes[r.tenant][key];exists {t.Errorf("duplicate generator result for %s",key)}
		outcomes[r.tenant][key]=r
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
		want:=seconds*10
		if i<highCount {want=seconds*100}
		if rates != nil {want=seconds*rates[i]}
		if s.accepted+s.throttled+s.busy+s.missed+s.errors!=want {t.Fatalf("offered accounting mismatch: project %d",i)}
		var used,events,queued,receipts int
		err:=pool.QueryRow(ctx,`
			SELECT COALESCE((SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),0),
			       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
			       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
			       (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid)`,tenants[i].project).Scan(&used,&events,&queued,&receipts)
		if err!=nil || events!=used || queued!=used || receipts!=used {t.Errorf("project %d durable accounting accepted=%d usage=%d events=%d queued=%d receipts=%d err=%v",i,s.accepted,used,events,queued,receipts,err)}
		// Reconcile individual durable identities, not only HTTP counts.
		// A transport error or unconfirmed commit can leave a receipt.
		rows,err:=pool.Query(ctx,`SELECT idempotency_key,result->0->>'id' FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid`,tenants[i].project)
		if err!=nil {t.Errorf("project %d receipt query: %v",i,err);continue}
		confirmed,uncertain:=0,0
		seen:=make(map[string]bool)
		for rows.Next() {
			var key,id string
			if err:=rows.Scan(&key,&id);err!=nil {t.Error(err);break}
			r,ok:=outcomes[i][key]
			if !ok || seen[id] || id=="" {t.Errorf("project %d unexpected or duplicate durable identity",i);continue}
			seen[id]=true
			switch {
			case r.status==201 && r.code=="":
				if r.eventID!=id {t.Errorf("project %d acknowledged identity mismatch for %s",i,key)}
				confirmed++
			case r.code=="transport_error" || r.code=="unexpected_service_failure" || r.code=="invalid_acknowledgement":
				uncertain++
			default:
				t.Errorf("project %d rejected/unsubmitted key %s has a durable receipt",i,key)
			}
		}
		if err:=rows.Err();err!=nil {t.Error(err)}
		rows.Close()
		if confirmed!=s.accepted || confirmed+uncertain!=used {t.Errorf("project %d receipt reconciliation: confirmed=%d uncertain=%d accepted=%d usage=%d",i,confirmed,uncertain,s.accepted,used)}
		t.Logf("project=%d durable=%d acknowledged=%d unconfirmed-but-durable=%d",i,used,confirmed,uncertain)
		if s.errors!=0 || s.missed!=0 || s.accepted==0 {t.Errorf("project %d invalid or saturated generator: accepted=%d throttled=%d busy=%d missed=%d errors=%d",i,s.accepted,s.throttled,s.busy,s.missed,s.errors)}
		if capacityTest || i>=highCount {
			if s.accepted!=want {t.Errorf("eligible project %d admitted %d/%d; require 100%%",i,s.accepted,want)}
		} else if s.throttled+s.busy==0 {t.Error("noisy project never encountered backpressure")}
		if len(s.latencies)>0 {
			slices.Sort(s.latencies)
			t.Logf("project=%d offered=%d accepted=%d throttled=%d (rate=%d concurrency=%d) busy=%d missed=%d errors=%d scheduled-to-response p50=%.2fms p95=%.2fms p99=%.2fms p99.9=%.2fms",i,want,s.accepted,s.throttled,s.rateLimited,s.concurrencyLimited,s.busy,s.missed,s.errors,loadPercentile(s.latencies,.5),loadPercentile(s.latencies,.95),loadPercentile(s.latencies,.99),loadPercentile(s.latencies,.999))
		}
	}
}
