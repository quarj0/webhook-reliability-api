package main

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestIntakeLatencyUnderTenantLoad(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_INTAKE_LOAD") != "1" {
		t.Skip("set HOOKSTRIDE_INTAKE_LOAD=1 to run the opt-in latency gate")
	}
	_, pool := deliveryTestDatabase(t)
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Minute)
	t.Cleanup(cancel)
	dsn := os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
	writerLimit := int64(12)
	if raw := os.Getenv("HOOKSTRIDE_INTAKE_WRITER_POOL"); raw != "" {
		var err error
		writerLimit, err = strconv.ParseInt(raw, 10, 32)
		if err != nil || writerLimit < 1 || writerLimit > 48 {
			t.Fatal("writer pool must be between 1 and 48")
		}
	}
	writer, reader := openPool(ctx, dsn, int32(writerLimit)), openPool(ctx, dsn, 4)
	t.Cleanup(writer.Close)
	t.Cleanup(reader.Close)
	const submissions, concurrency = 100_000, 48
	tenants := []testTenant{seedTenant(t, ctx, pool, submissions/2), seedTenant(t, ctx, pool, submissions/2)}
	server := httptest.NewServer(api{publicV2API: true, writes: newGroupedIntake(postgresStore{writer}), reads: postgresStore{reader}}.routes())
	t.Cleanup(server.Close)
	client := server.Client()
	client.Timeout = 5 * time.Second
	client.Transport = &http.Transport{MaxIdleConns: 50, MaxIdleConnsPerHost: 50}
	t.Cleanup(client.CloseIdleConnections)

	serverMS, clientMS := make([]float64, submissions), make([]float64, submissions)
	start := time.Now()
	var workers sync.WaitGroup
	stopHistory := make(chan struct{})
	var history sync.WaitGroup
	history.Go(func() {
		ticker := time.NewTicker(50 * time.Millisecond)
		defer ticker.Stop()
		for {
			select {
			case <-stopHistory:
				return
			case <-ticker.C:
				status, _, err := call(client, server.URL, "GET", "/api/v2/events/?status=pending&limit=25", tenants[0].key, "", nil)
				if err != nil || status != http.StatusOK {
					t.Errorf("history read: status %d, error %v", status, err)
					return
				}
			}
		}
	})
	for worker := range concurrency {
		workers.Go(func() {
			for i := worker; i < submissions; i += concurrency {
				tenant := tenants[i%len(tenants)]
				body := fmt.Appendf(nil, `{"endpoint":%q,"event_type":"benchmark.outbound","payload":{"n":%d}}`, tenant.endpoints[0], i)
				req, err := http.NewRequest("POST", server.URL+"/api/v2/events/", bytes.NewReader(body))
				if err != nil {
					t.Error(err)
					return
				}
				req.Header.Set("Authorization", "Bearer "+tenant.key)
				req.Header.Set("Content-Type", "application/json")
				req.Header.Set("Idempotency-Key", "fixture-load-"+strconv.Itoa(i))
				began := time.Now()
				response, err := client.Do(req)
				if err != nil {
					t.Error(err)
					return
				}
				_, err = io.Copy(io.Discard, response.Body)
				response.Body.Close()
				clientMS[i] = float64(time.Since(began)) / float64(time.Millisecond)
				_, value, found := strings.Cut(response.Header.Get("Server-Timing"), "hookstride_intake;dur=")
				elapsed, timingErr := strconv.ParseFloat(value, 64)
				if response.StatusCode != http.StatusCreated || err != nil || !found || timingErr != nil {
					t.Errorf("submission %d: status %d, error %v, timing %q", i, response.StatusCode, err, value)
					return
				}
				serverMS[i] = elapsed
			}
		})
	}
	workers.Wait()
	elapsed := time.Since(start)
	close(stopHistory)
	history.Wait()
	if t.Failed() {
		t.FailNow()
	}
	for _, tenant := range tenants {
		var accepted, events, outbox, receipts int
		err := pool.QueryRow(ctx, `
SELECT (SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
       (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid)
`, tenant.project).Scan(&accepted, &events, &outbox, &receipts)
		if err != nil || accepted != submissions/2 || events != accepted || outbox != accepted || receipts != accepted {
			t.Fatalf("tenant reconciliation: accepted %d, events %d, queued %d, receipts %d, error %v", accepted, events, outbox, receipts, err)
		}
	}
	slices.Sort(serverMS)
	slices.Sort(clientMS)
	t.Logf("%d reconciled events, %.1f accepted/sec with %d clients and %d writer connections", submissions, submissions/elapsed.Seconds(), concurrency, writerLimit)
	for _, samples := range []struct {
		label string
		ms    []float64
	}{{"server ingestion", serverMS}, {"HTTP round trip", clientMS}} {
		t.Logf("%s p50 %.2f ms, p95 %.2f ms, p99 %.2f ms", samples.label,
			loadPercentile(samples.ms, .5), loadPercentile(samples.ms, .95), loadPercentile(samples.ms, .99))
		if p99 := loadPercentile(samples.ms, .99); p99 >= 50 {
			t.Errorf("%s p99 %.2f ms, target <50 ms", samples.label, p99)
		}
	}
}

func loadPercentile(sorted []float64, percentile float64) float64 {
	return sorted[int(math.Ceil(float64(len(sorted))*percentile))-1]
}
