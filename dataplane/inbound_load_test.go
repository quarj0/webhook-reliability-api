package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strconv"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestManagedInboundStagingBenchmark(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_INTAKE_LOAD") != "1" {
		t.Skip("set HOOKSTRIDE_INTAKE_LOAD=1 to run the opt-in latency gate")
	}
	const sampleCount, concurrency = 100_000, 8
	_, pool := deliveryTestDatabase(t)
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Minute)
	t.Cleanup(cancel)
	tenant := seedTenant(t, ctx, pool, sampleCount)
	managed := seedManagedLoadSources(t, ctx, pool, tenant)
	providers := []string{"custom", "shopify"}
	server := httptest.NewServer(api{managedSources: managed, publicManagedIngress: true, publicV2API: true, inbound: newGroupedIntake(postgresStore{pool})}.routes())
	t.Cleanup(server.Close)
	client := server.Client()
	client.Timeout = 5 * time.Second
	client.Transport = &http.Transport{MaxIdleConnsPerHost: concurrency}
	t.Cleanup(client.CloseIdleConnections)
	ms := make([]float64, sampleCount)
	start := time.Now()
	var group sync.WaitGroup
	var completed, failures atomic.Int64
	var first sync.Once
	fail := func(err error) {
		failures.Add(1)
		first.Do(func() { t.Error(err); cancel() })
	}
	progress := func() {
		n := completed.Load()
		t.Logf("managed inbound progress: completed=%d/%d errors=%d elapsed=%s accepted/s=%.1f", n, sampleCount, failures.Load(), time.Since(start).Round(time.Millisecond), float64(n)/time.Since(start).Seconds())
	}
	stopProgress := make(chan struct{})
	var reporter sync.WaitGroup
	reporter.Go(func() {
		tick := time.NewTicker(15 * time.Second)
		defer tick.Stop()
		for {
			select {
			case <-stopProgress:
				return
			case <-ctx.Done():
				return
			case <-tick.C:
				progress()
			}
		}
	})
	for worker := range concurrency {
		group.Go(func() {
			for i := worker; i < sampleCount; i += concurrency {
				source := i % len(providers)
				if ctx.Err() != nil {
					return
				}
				req, err := signedLoadRequestAt(ctx, server.URL, "/ingest/v2/", tenant.endpoints[source], providers[source], i)
				if err != nil {
					fail(err)
					return
				}
				began := time.Now()
				response, err := client.Do(req)
				if err != nil {
					fail(err)
					return
				}
				var result inboundResult
				err = json.NewDecoder(response.Body).Decode(&result)
				response.Body.Close()
				ms[i] = float64(time.Since(began)) / float64(time.Millisecond)
				if response.StatusCode != 200 || response.Header.Get("X-Hookstride-Managed-Ingress") != "1" || err != nil ||
					result.Routed != 1 || result.Duplicate || result.ID == "" {
					fail(fmt.Errorf("submission %d: HTTP %d, result %+v, error %v", i, response.StatusCode, result, err))
					return
				}
				completed.Add(1)
			}
		})
	}
	group.Wait()
	close(stopProgress)
	reporter.Wait()
	progress()
	if ctx.Err() != nil {
		t.Fatalf("managed inbound stopped: %v", ctx.Err())
	}
	took := time.Since(start)
	if t.Failed() {
		t.FailNow()
	}
	var charged, events, outbox, custom, shopify int
	err := pool.QueryRow(ctx, `
SELECT (SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1),
       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1),
       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1),
       (SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1 AND source_id=$2),
       (SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1 AND source_id=$3)
`, tenant.project, tenant.endpoints[0], tenant.endpoints[1]).Scan(&charged, &events, &outbox, &custom, &shopify)
	if err != nil || charged != sampleCount || events != sampleCount || outbox != sampleCount || custom != sampleCount/2 || shopify != sampleCount/2 {
		t.Fatalf("reconciliation failed: charged=%d events=%d outbox=%d custom=%d shopify=%d error=%v", charged, events, outbox, custom, shopify, err)
	}
	slices.Sort(ms)
	t.Logf("%d signed managed inbound events (%d Custom, %d Shopify), %d billable units, %d queued, %.1f accepted/sec", events, custom, shopify, charged, outbox, sampleCount/took.Seconds())
	t.Logf("inbound HTTP round trip p50 %.2f ms, p95 %.2f ms, p99 %.2f ms", loadPercentile(ms, .50), loadPercentile(ms, .95), loadPercentile(ms, .99))
	if p99 := loadPercentile(ms, .99); p99 >= 50 {
		t.Errorf("inbound p99 %.2f ms, target <50 ms", p99)
	}
}

func seedManagedLoadSources(t *testing.T, ctx context.Context, pool *pgxpool.Pool, tenant testTenant) *managedInboundSources {
	t.Helper()
	key := make([]byte, 32)
	if _, err := rand.Read(key); err != nil {
		t.Fatal(err)
	}
	managed, err := configureManagedInbound(pool, tenant.project, base64.StdEncoding.EncodeToString(key))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET config_expires_at = statement_timestamp() + interval '10 minutes' WHERE id = $1", tenant.project); err != nil {
		t.Fatal(err)
	}
	providers := []string{"custom", "shopify"}
	for index, provider := range providers {
		source := inboundSource{
			ID: tenant.endpoints[index], Project: tenant.project, Provider: provider,
			Secret: "disposable-managed-source-signing-secret",
			Routes: []inboundRoute{{Pattern: "*", Destination: tenant.endpoints[0]}},
		}
		plain, err := json.Marshal(source)
		if err != nil {
			t.Fatal(err)
		}
		aad := []byte("hookstride:go-inbound:v1:" + tenant.project + ":" + source.ID)
		nonce := make([]byte, managed.cipher.NonceSize())
		if _, err := rand.Read(nonce); err != nil {
			t.Fatal(err)
		}
		snapshot := managed.cipher.Seal(nonce, nonce, plain, aad)
		if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.inbound_source_configs (id, project_id, config, expires_at) VALUES ($1, $2, $3, statement_timestamp() + interval '10 minutes')", source.ID, tenant.project, snapshot); err != nil {
			t.Fatal(err)
		}
	}
	return managed
}

func signedLoadRequest(ctx context.Context, base, source, provider string, i int) (*http.Request, error) {
	return signedLoadRequestAt(ctx, base, "/go/ingest/v1/", source, provider, i)
}

func signedLoadRequestAt(ctx context.Context, base, prefix, source, provider string, i int) (*http.Request, error) {
	body := fmt.Appendf(nil, `{"id":%q,"type":"benchmark.custom","sequence":%d}`, strconv.Itoa(i), i)
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, base+prefix+source+"/", bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	mac := hmac.New(sha256.New, []byte("disposable-managed-source-signing-secret"))
	if provider == "custom" {
		stamp := strconv.FormatInt(time.Now().Unix(), 10)
		mac.Write([]byte(stamp + "."))
		mac.Write(body)
		req.Header.Set("X-Webhook-Timestamp", stamp)
		req.Header.Set("X-Webhook-Signature", "sha256="+hex.EncodeToString(mac.Sum(nil)))
	} else {
		mac.Write(body)
		req.Header.Set("X-Shopify-Hmac-Sha256", base64.StdEncoding.EncodeToString(mac.Sum(nil)))
	}
	return req, nil
}
