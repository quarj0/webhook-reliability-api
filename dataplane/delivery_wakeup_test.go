package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

func TestDeliveryWakeupAfterCommit(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	conn, err := pgx.ConnectConfig(ctx, pool.Config().ConnConfig.Copy())
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close(context.Background())
	if _, err := conn.Exec(ctx, "LISTEN hookstride_delivery_ready"); err != nil {
		t.Fatal(err)
	}
	tenant := seedTenant(t, ctx, pool, 5)
	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, "SET LOCAL hookstride.delivery_wakeup = 'on'"); err != nil {
		t.Fatal(err)
	}
	if _, err := writeOutbox(ctx, tx, tenant.project, []delivery{
		{tenant.endpoints[0], "fixture.wakeup", json.RawMessage(`{}`)},
	}, acceptance{}); err != nil {
		t.Fatal(err)
	}
	before, cancel := context.WithTimeout(ctx, 50*time.Millisecond)
	_, err = conn.WaitForNotification(before)
	cancel()
	if err == nil {
		t.Fatal("notification arrived before the durable commit")
	}
	if _, err := conn.Exec(ctx, "SELECT 1"); err != nil {
		// A cancelled wait may close the socket. Reestablish LISTEN before commit.
		_ = conn.Close(context.Background())
		conn, err = pgx.ConnectConfig(ctx, pool.Config().ConnConfig.Copy())
		if err != nil {
			t.Fatal(err)
		}
		defer conn.Close(context.Background())
		if _, err := conn.Exec(ctx, "LISTEN hookstride_delivery_ready"); err != nil {
			t.Fatal(err)
		}
	}
	if err := tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	after, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	n, err := conn.WaitForNotification(after)
	if err != nil || n.Channel != "hookstride_delivery_ready" || n.Payload != "" {
		t.Fatalf("expected a payload-free committed wakeup: %v", err)
	}
}

func TestDeliveryParallelismConfiguration(t *testing.T) {
	for _, tc := range []struct {
		raw string
		want int
		ok bool
	}{{"", 4, true}, {"8", 8, true}, {"32", 32, true}, {"0", 0, false}, {"33", 0, false}, {"bad", 0, false}} {
		t.Setenv("HOOKSTRIDE_GO_DELIVERY_PARALLELISM", tc.raw)
		n, err := configuredDeliveryParallelism()
		if n != tc.want || (err == nil) != tc.ok {
			t.Fatalf("parallelism %q: %d, %v", tc.raw, n, err)
		}
	}
}

func TestDeliveryWakeupBroadcast(t *testing.T) {
	wake := newDeliveryWakeups()
	a, b := wake.next(), wake.next()
	wake.signal()
	for _, ch := range []<-chan struct{}{a, b} {
		select {
		case <-ch:
		default:
			t.Fatal("sleeping slot was not notified")
		}
	}
	select {
	case <-wake.next():
		t.Fatal("future wait should not be signaled")
	default:
	}
}

func TestDeliveryLatencyUnderConcurrentIntake(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_DELIVERY_LOAD") != "1" {
		t.Skip("set HOOKSTRIDE_DELIVERY_LOAD=1 for isolated delivery benchmarks")
	}
	for _, tc := range []struct {
		name string
		notify bool
		parallel int
		fail bool
		sparse bool
	}{
		{"poll-idle", false, 4, false, true},
		{"notify-idle", true, 4, false, true},
		{"poll-healthy", false, 4, false, false},
		{"notify-healthy", true, 4, false, false},
		{"notify-8-healthy", true, 8, false, false},
		{"notify-8-mixed", true, 8, true, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, pool := deliveryTestDatabase(t)
			ctx, cancel := context.WithTimeout(t.Context(), 90*time.Second)
			defer cancel()
			flag := "0"
			if tc.notify {
				flag = "1"
			}
			t.Setenv("HOOKSTRIDE_GO_DELIVERY_WAKEUP", flag)
			dsn := os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
			writer := openPool(ctx, dsn, 8)
			defer writer.Close()
			workerPool := openPool(ctx, dsn, int32(tc.parallel))
			defer workerPool.Close()
			submissions, concurrency := 400, 8
			if tc.sparse {
				submissions, concurrency = 20, 1
			}
			tenant := seedTenant(t, ctx, pool, submissions)
			var mu sync.Mutex
			receipts := map[string]int{}
			var claimMS, commitMS []float64
			receiver := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				var envelope struct {
					ID string `json:"id"`
					Data struct { N int `json:"n"` } `json:"data"`
				}
				if json.NewDecoder(r.Body).Decode(&envelope) != nil || envelope.ID == "" || r.Header.Get("X-Webhook-Id") != envelope.ID {
					t.Error("invalid delivery envelope")
					w.WriteHeader(400)
					return
				}
				mu.Lock()
				receipts[envelope.ID]++
				attempt := receipts[envelope.ID]
				mu.Unlock()
				if tc.fail && envelope.Data.N%5 == 0 && attempt == 1 {
					w.WriteHeader(500)
					return
				}
				w.WriteHeader(204)
			}))
			defer receiver.Close()
			client := deliveryReceiverClient(nil, tc.parallel)
			defer client.CloseIdleConnections()
			worker := deliveryWorker{store: postgresStore{workerPool}, target: deliveryTarget{
				scope: destinationScope{tenant.project, tenant.endpoints[0]}, url: receiver.URL, secret: []byte("fixture-secret"),
			}, client: client, notify: tc.notify, observe: func(o deliveryObservation) {
				if o.attempt == 1 {
					mu.Lock()
					claimMS = append(claimMS, float64(o.claim.Microseconds())/1000)
					commitMS = append(commitMS, float64(o.commit.Microseconds())/1000)
					mu.Unlock()
				}
			}}
			runCtx, stop := context.WithCancel(ctx)
			done := make(chan struct{})
			go func() {
				defer close(done)
				worker.run(runCtx, tc.parallel)
			}()
			defer func() { stop(); <-done }()
			time.Sleep(250*time.Millisecond)
			store := newGroupedIntake(postgresStore{writer})
			key := sha256.Sum256([]byte(tenant.key))
			acceptedIDs := make([]string, submissions)
			ingestMS := make([]float64, submissions)
			started := time.Now()
			var submitters sync.WaitGroup
			for slot := range concurrency {
				submitters.Go(func() {
					for n := slot; n < submissions; n += concurrency {
						body := json.RawMessage(fmt.Sprintf(`{"n":%d}`, n))
						begin := time.Now()
						events, _, err := store.accept(ctx, key, acceptance{Deliveries: []delivery{
							{tenant.endpoints[0], "fixture.delivery", body},
						}, Key: fmt.Sprintf("delivery-%d", n), Scope: "fixture", Fingerprint: sha256.Sum256(body), WithDetail: true})
						if err != nil || len(events) != 1 {
							t.Errorf("intake failed: %v", err)
							return
						}
						ingestMS[n] = float64(time.Since(begin).Microseconds())/1000
						acceptedIDs[n] = events[0].ID
						if tc.sparse {
							time.Sleep(250*time.Millisecond)
						}
					}
				})
			}
			submitters.Wait()
			ingestElapsed := time.Since(started)
			if t.Failed() {
				t.FailNow()
			}
			for {
				var delivered int
				if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid AND status='delivered'", tenant.project).Scan(&delivered); err != nil {
					t.Fatal(err)
				}
				if delivered == submissions {
					break
				}
				select {
				case <-ctx.Done():
					t.Fatalf("delivered %d of %d before deadline", delivered, submissions)
				case <-time.After(100*time.Millisecond):
				}
			}
			stop()
			<-done
			var queueMS, preMS, ageMS, receiverMS []float64
			rows, err := pool.Query(ctx, `SELECT a.due_wait_ms::double precision,
				a.internal_pre_dispatch_us/1000.0, a.event_age_ms+a.internal_pre_dispatch_us/1000.0,
				a.receiver_response_us/1000.0 FROM hookstride_data.delivery_attempts a
				JOIN hookstride_data.events e ON e.id=a.event_id WHERE e.project_id=$1::uuid AND a.attempt_number=1`, tenant.project)
			if err != nil {
				t.Fatal(err)
			}
			for rows.Next() {
				var q, p, a, r float64
				if err := rows.Scan(&q, &p, &a, &r); err != nil {
					rows.Close()
					t.Fatal(err)
				}
				queueMS, preMS, ageMS, receiverMS = append(queueMS,q), append(preMS,p), append(ageMS,a), append(receiverMS,r)
			}
			if err := rows.Err(); err != nil {
				t.Fatal(err)
			}
			rows.Close()
			var used, pending, attempts, retries, badRetries int
			err = pool.QueryRow(ctx, `SELECT
				(SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
				(SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
				(SELECT count(*) FROM hookstride_data.delivery_attempts a JOIN hookstride_data.events e ON e.id=a.event_id WHERE e.project_id=$1::uuid),
				(SELECT count(*) FROM hookstride_data.delivery_attempts a JOIN hookstride_data.events e ON e.id=a.event_id WHERE e.project_id=$1::uuid AND a.outcome='retry'),
				(SELECT count(*) FROM hookstride_data.delivery_attempts a JOIN hookstride_data.delivery_attempts b ON b.event_id=a.event_id AND b.attempt_number=2 JOIN hookstride_data.events e ON e.id=a.event_id WHERE e.project_id=$1::uuid AND a.attempt_number=1 AND (a.http_status<>500 OR b.outcome<>'delivered' OR b.finished_at-a.finished_at<interval '29 seconds'))`, tenant.project).Scan(&used,&pending,&attempts,&retries,&badRetries)
			wantRetries := 0
			if tc.fail {
				wantRetries = submissions/5
			}
			if err != nil || used != submissions || pending != 0 || attempts != submissions+wantRetries || retries != wantRetries || badRetries != 0 {
				t.Fatalf("reconciliation: usage=%d pending=%d attempts=%d retries=%d bad=%d err=%v",used,pending,attempts,retries,badRetries,err)
			}
			for n, id := range acceptedIDs {
				want := 1
				if tc.fail && n%5 == 0 {
					want = 2
				}
				if receipts[id] != want {
					t.Fatalf("event %d got %d deliveries; want %d", n, receipts[id], want)
				}
			}
			t.Logf("accepted=%d intake/sec=%.1f retries=%d total drain=%s", submissions,float64(submissions)/ingestElapsed.Seconds(),retries,time.Since(started))
			for _, sample := range []struct{ name string; values []float64 }{
				{"intake",ingestMS},{"due queue wait",queueMS},{"creation to dispatch (estimate)",ageMS},{"pre-dispatch",preMS},{"receiver headers",receiverMS},{"DB claim",claimMS},{"DB result transaction",commitMS},
			} {
				if len(sample.values)!=submissions {
					t.Fatalf("%s: %d samples; want %d",sample.name,len(sample.values),submissions)
				}
				slices.Sort(sample.values)
				t.Logf("%s p50=%.2fms p95=%.2fms p99=%.2fms",sample.name,loadPercentile(sample.values,.5),loadPercentile(sample.values,.95),loadPercentile(sample.values,.99))
			}
		})
	}
}
