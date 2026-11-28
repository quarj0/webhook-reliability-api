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
	"strconv"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type intakeDiagnostic struct {
	Path                                            string
	Clients, Writers, Tenants, Seconds, Rate, Batch int
	History                                         bool
}

// TestIntakeDiagnostics is a fixed-duration experiment. It never qualifies
// the two fixed-count latency gates. Rate>0 schedules arrivals independently
// of completions and includes waiting for a client in the reported latency.
func TestIntakeDiagnostics(t *testing.T) {
	raw := os.Getenv("HOOKSTRIDE_INTAKE_DIAGNOSTIC")
	if raw == "" {
		t.Skip("opt-in intake diagnostic")
	}
	var cfg intakeDiagnostic
	if err := json.Unmarshal([]byte(raw), &cfg); err != nil {
		t.Fatal(err)
	}
	if cfg.Clients < 1 || cfg.Clients > 128 || cfg.Writers < 1 || cfg.Writers > 32 || cfg.Tenants < 1 || cfg.Tenants > 50 || cfg.Seconds < 1 || cfg.Seconds > 120 || cfg.Rate < 0 || cfg.Rate > 10000 {
		t.Fatal("invalid diagnostic parameters")
	}
	_, db := deliveryTestDatabase(t)
	ctx, cancel := context.WithTimeout(t.Context(), time.Duration(cfg.Seconds+60)*time.Second)
	defer cancel()
	tracer := &diagnosticTracer{tx: make(map[*pgx.Conn]time.Time), ms: make(map[string][]float64)}
	pc, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	pc.MaxConns = int32(cfg.Writers)
	pc.ConnConfig.Tracer = tracer
	writer, err := pgxpool.NewWithConfig(ctx, pc)
	if err != nil {
		t.Fatal(err)
	}
	defer writer.Close()
	reader := openPool(ctx, os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"), 4)
	defer reader.Close()
	tenants := make([]testTenant, cfg.Tenants)
	servers := make([]*httptest.Server, cfg.Tenants)
	outbound := newGroupedIntake(postgresStore{writer})
	if cfg.Batch > 0 && cfg.Batch <= 32 {
		outbound.batchLimit = cfg.Batch
	}
	outbound.observeWait = func(wait time.Duration) { tracer.timing("outbound_queue", wait) }
	var syncCommit, fsync, fullPage string
	if err := writer.QueryRow(ctx, `SELECT current_setting('synchronous_commit'), current_setting('fsync'), current_setting('full_page_writes')`).Scan(&syncCommit, &fsync, &fullPage); err != nil {
		t.Fatal(err)
	}
	for i := range tenants {
		tenants[i] = seedTenant(t, ctx, db, 100000000)
		switch cfg.Path {
		case "outbound":
			if i > 0 {
				servers[i] = servers[0]
				continue
			}
			servers[i] = httptest.NewServer(api{writes: outbound, reads: postgresStore{reader}}.routes())
		case "mixed", "custom", "shopify":
			source := seedManagedLoadSources(t, ctx, db, tenants[i])
			source.db = reader
			servers[i] = httptest.NewServer(api{managedSources: source, publicManagedIngress: true, inbound: postgresStore{writer}}.routes())
		default:
			t.Fatal("invalid diagnostic path")
		}
		defer servers[i].Close()
	}
	client := &http.Client{Timeout: 5 * time.Second, Transport: &http.Transport{MaxIdleConnsPerHost: cfg.Clients + 1, MaxIdleConns: cfg.Clients + 1}}
	defer client.CloseIdleConnections()
	profileCtx, stop := context.WithCancel(ctx)
	var monitor sync.WaitGroup
	waits := make(map[string]int)
	monitor.Go(func() { sampleDatabaseWaits(profileCtx, db, waits) })
	var historyErrors atomic.Int64
	if cfg.History {
		if cfg.Path != "outbound" {
			t.Fatal("history comparison uses outbound path")
		}
		monitor.Go(func() {
			timer := time.NewTicker(50 * time.Millisecond)
			defer timer.Stop()
			for {
				select {
				case <-profileCtx.Done():
					return
				case <-timer.C:
					status, _, err := call(client, servers[0].URL, "GET", "/api/v1/events/?status=pending&limit=25", tenants[0].key, "", nil)
					if err != nil || status != 200 {
						historyErrors.Add(1)
					}
				}
			}
		})
	}
	tenantAcks := make([]atomic.Int64, len(tenants))
	var next, success, failures atomic.Int64
	var workers sync.WaitGroup
	start := time.Now()
	window := time.Duration(cfg.Seconds) * time.Second
	for range cfg.Clients {
		workers.Go(func() {
			for {
				i := int(next.Add(1) - 1)
				arrival := time.Now()
				if cfg.Rate > 0 {
					if i >= cfg.Rate*cfg.Seconds {
						return
					}
					arrival = start.Add(time.Duration(i) * time.Second / time.Duration(cfg.Rate))
					if wait := time.Until(arrival); wait > 0 {
						time.Sleep(wait)
					}
				} else if arrival.Sub(start) >= window {
					return
				}
				if ctx.Err() != nil {
					return
				}
				tenant := i % cfg.Tenants
				req, expected, err := diagnosticRequest(ctx, servers[tenant].URL, tenants[tenant], cfg.Path, i)
				if err == nil {
					var resp *http.Response
					resp, err = client.Do(req)
					if err == nil {
						_, err = io.Copy(io.Discard, resp.Body)
						resp.Body.Close()
						if resp.StatusCode != expected {
							err = fmt.Errorf("HTTP %d", resp.StatusCode)
						}
					}
				}
				elapsed := time.Since(arrival)
				tracer.timing("all_requests", elapsed)
				if err != nil {
					failures.Add(1)
					tracer.timing("failed_requests", elapsed)
				} else {
					success.Add(1)
					tenantAcks[tenant].Add(1)
					tracer.timing("durable_ack", elapsed)
				}
			}
		})
	}
	workers.Wait()
	elapsed := time.Since(start)
	stop()
	monitor.Wait()
	var reconciled int64
	for index, tenant := range tenants {
		var events, receipts, queued, charged int64
		err := db.QueryRow(ctx, `SELECT
 (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1),
 (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1)+(SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1),
 (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1),
 COALESCE((SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1),0)`, tenant.project).Scan(&events, &receipts, &queued, &charged)
		if err != nil || events != receipts || events != queued || events != charged || events != tenantAcks[index].Load() {
			t.Fatalf("reconciliation: events=%d receipts=%d queued=%d charged=%d error=%v", events, receipts, queued, charged, err)
		}
		reconciled += events
	}
	tracer.mu.Lock()
	samples := make(map[string]sampleSummary)
	for k, v := range tracer.ms {
		samples[k] = summarizeSamples(v)
	}
	tracer.mu.Unlock()
	result := map[string]any{"case": cfg, "synchronous_commit": syncCommit, "fsync": fsync, "full_page_writes": fullPage, "accepted": success.Load(), "reconciled": reconciled, "errors": failures.Load(), "history_errors": historyErrors.Load(), "elapsed_s": elapsed.Seconds(), "accepted_per_s": float64(success.Load()) / elapsed.Seconds(), "samples": samples, "backend_wait_samples": waits, "pool_empty_acquires": writer.Stat().EmptyAcquireCount()}
	out, err := json.Marshal(result)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("INTAKE_DIAGNOSTIC %s", out)
	if reconciled != success.Load() || historyErrors.Load() != 0 || ctx.Err() != nil || cfg.Rate > 0 && success.Load()+failures.Load() != int64(cfg.Rate*cfg.Seconds) {
		t.Fatal("diagnostic workload incomplete")
	}
}

func diagnosticRequest(ctx context.Context, base string, tenant testTenant, path string, i int) (*http.Request, int, error) {
	if path != "outbound" {
		if path == "mixed" {
			if i%2 == 0 {
				path = "custom"
			} else {
				path = "shopify"
			}
		}
		index := 0
		if path == "shopify" {
			index = 1
		}
		req, err := signedLoadRequest(ctx, base, tenant.endpoints[index], path, i)
		return req, 200, err
	}
	body := fmt.Appendf(nil, `{"endpoint":%q,"event_type":"benchmark.outbound","payload":{"n":%d}}`, tenant.endpoints[0], i)
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, base+"/api/v1/events/", bytes.NewReader(body))
	if err == nil {
		req.Header.Set("Authorization", "Bearer "+tenant.key)
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Idempotency-Key", "fixture-load-"+strconv.Itoa(i))
	}
	return req, 201, err
}

func sampleDatabaseWaits(ctx context.Context, db *pgxpool.Pool, counts map[string]int) {
	tick := time.NewTicker(20 * time.Millisecond)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
			rows, err := db.Query(ctx, `SELECT COALESCE(wait_event,'executing'),count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND state='active' GROUP BY 1`)
			if err != nil {
				return
			}
			for rows.Next() {
				var wait string
				var n int
				if rows.Scan(&wait, &n) == nil {
					counts[wait] += n
				}
			}
			rows.Close()
		}
	}
}
