package main

import (
	"bytes"
	"crypto/sha256"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
)

func TestAutoReplayAfterReceiverRecovery(t *testing.T) {
	for _, scenario := range []struct {
		name string
		status int
		failureAgeHours int
		legacyMarker, expireBeforeDispatch, durableCount bool
		enabled, manual, changed, replayFails, reseal, changedInFlight, legacyWriter, preActivation bool
	}{
		{name: "recover", status: 503, enabled: true},
		{name: "recover after 24 hours", status: 503, enabled: true, failureAgeHours: 36},
		{name: "expired after 48 hours", status: 503, enabled: true, failureAgeHours: 49},
		{name: "expires between reservation and dispatch", status: 503, enabled: true, expireBeforeDispatch: true},
		{name: "durable replay count prevents repeat without legacy marker", status: 503, enabled: true, durableCount: true},
		{name: "legacy replay marker prevents repeat", status: 503, enabled: true, legacyMarker: true},
		{name: "pre-activation backlog stays failed", status: 503, enabled: true, preActivation: true},
		{name: "unchanged configuration resealed in flight", status: 503, enabled: true, reseal: true},
		{name: "policy changes during successful request", status: 503, enabled: true, changedInFlight: true},
		{name: "old writer leaves stale policy while changing ciphertext", status: 503, enabled: true, legacyWriter: true},
		{name: "off by default", status: 503},
		{name: "permanent failure", status: 403, enabled: true},
		{name: "prior manual replay", status: 503, enabled: true, manual: true},
		{name: "changed receiver policy", status: 503, enabled: true, changed: true},
		{name: "failed auto replay does not loop or duplicate a terminal alert", status: 503, enabled: true, replayFails: true},
	} {
		t.Run(scenario.name, func(t *testing.T) {
			ctx, pool := deliveryTestDatabase(t)
			store := postgresStore{pool}
			tenant := seedTenant(t, ctx, pool, 4)
			dest := tenant.endpoints[0]
			config := []byte("fixture only")
			var policy []byte
			if scenario.enabled {
				policy = bytes.Repeat([]byte{1}, 32)
			}
			changedPolicy := bytes.Repeat([]byte{2}, 32)
			if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET
				config_expires_at=clock_timestamp()+interval '5 minutes' WHERE id=$1::uuid`,
				tenant.project); err != nil {
				t.Fatal(err)
			}
			if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.destination_delivery
				(project_id,destination_id,config, auto_replay_policy,
				 auto_replay_config_digest,auto_replay_activated_at,expires_at)
				VALUES ($1::uuid,$2::uuid,$3,$4,sha256($3),clock_timestamp(),
				        clock_timestamp()+interval '5 minutes')`,
				tenant.project, dest, config, policy); err != nil {
				t.Fatal(err)
			}
			source := seedDelivery(t, ctx, store, tenant)
			if scenario.preActivation {
				if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events
					SET created_at=clock_timestamp()-interval '1 minute' WHERE id=$1::uuid`, source); err != nil {
					t.Fatal(err)
				}
			}
			var online atomic.Bool
			var sourceCalls atomic.Int32
			var refreshed atomic.Bool
			r := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				id := r.Header.Get("X-Webhook-Id")
				verifyReceiverSignature(t, r, "test secret", id, dest)
				if id == source {
					sourceCalls.Add(1)
				}
				if !online.Load() || id == source && scenario.replayFails {
					w.WriteHeader(scenario.status)
				} else {
					if (scenario.reseal || scenario.changedInFlight || scenario.legacyWriter) && refreshed.CompareAndSwap(false, true) {
						next := policy
						if scenario.changedInFlight {
							next = changedPolicy
						}
						replacement := []byte("second ciphertext with new nonce")
						update := `UPDATE hookstride_data.destination_delivery
							SET config=$3, auto_replay_policy=$4, auto_replay_config_digest=sha256($3)
							WHERE project_id=$1::uuid AND destination_id=$2::uuid`
						values := []any{tenant.project, dest, replacement, next}
						if scenario.legacyWriter {
							update = `UPDATE hookstride_data.destination_delivery SET config=$3
								WHERE project_id=$1::uuid AND destination_id=$2::uuid`
							values = values[:3]
						}
						if _, err := pool.Exec(ctx, update, values...); err != nil {
							t.Error(err)
						}
					}
					w.WriteHeader(204)
				}
			}))
			defer r.Close()
			w := deliveryWorker{store: store, client: r.Client(), terminalNotices: true}
			w.target.scope.project = tenant.project
			w.resolveTarget = func(deliveryJob) (deliveryTarget, error) {
				return deliveryTarget{scope: destinationScope{tenant.project, dest}, url: r.URL,
					secret: []byte("test secret"), autoReplayPolicy: policy}, nil
			}
			attempts := 1
			if scenario.status == 503 {
				attempts = len(retrySchedule)+1
			}
			for range attempts {
				makeDue(t, ctx, pool, source)
				runClaim(t, ctx, w, true)
			}
			checkAttempt(t, ctx, pool, source, attempts, scenario.status, "failed", "failed")
			runClaim(t, ctx, w, false)
			if scenario.preActivation {
				var eligible bool
				if err := pool.QueryRow(ctx, `SELECT recovery_policy IS NOT NULL
					FROM hookstride_data.events WHERE id=$1::uuid`, source).Scan(&eligible); err != nil || eligible {
					t.Fatalf("pre-activation failure enrolled: %v, %v", eligible, err)
				}
				// Simulate stale metadata written by an older worker before this
				// deployment. The post-recovery check must reject that backlog too.
				if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events
					SET recovery_policy=$2, recovery_failed_at=clock_timestamp(),
					    recovery_due_at=clock_timestamp() WHERE id=$1::uuid`, source, policy); err != nil {
					t.Fatal(err)
				}
			}
			if scenario.failureAgeHours > 0 {
				// Move the activation, original acceptance and qualifying failure back
				// together; do not simulate an event enrolled before policy activation.
				_, err := pool.Exec(ctx, `UPDATE hookstride_data.destination_delivery
					SET auto_replay_activated_at=clock_timestamp()-make_interval(hours => $3)-interval '2 minutes'
					WHERE project_id=$1::uuid AND destination_id=$2::uuid`, tenant.project, dest, scenario.failureAgeHours)
				if err != nil {
					t.Fatal(err)
				}
				_, err = pool.Exec(ctx, `UPDATE hookstride_data.events
					SET created_at=clock_timestamp()-make_interval(hours => $2)-interval '1 minute',
					    recovery_failed_at=clock_timestamp()-make_interval(hours => $2),
					    recovery_due_at=clock_timestamp()
					WHERE id=$1::uuid`, source, scenario.failureAgeHours)
				if err != nil {
					t.Fatal(err)
				}
			}
			if scenario.legacyMarker {
				// A pre-upgrade worker did not write a counter.
				if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events
					SET recovery_replayed_at=clock_timestamp() WHERE id=$1::uuid`, source); err != nil {
					t.Fatal(err)
				}
			}
			if scenario.durableCount {
				if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events
					SET recovery_replay_count=1 WHERE id=$1::uuid`, source); err != nil {
					t.Fatal(err)
				}
			}
			if scenario.changed {
				policy = changedPolicy
				if _, err := pool.Exec(ctx, `UPDATE hookstride_data.destination_delivery
					SET auto_replay_policy=$3 WHERE project_id=$1::uuid AND destination_id=$2::uuid`,
					tenant.project, dest, policy); err != nil {
					t.Fatal(err)
				}
			}
			online.Store(true)
			digest := sha256.Sum256([]byte(tenant.key))
			manual := acceptance{Scope: "replay:"+source, ReplayedFrom: source}
			if scenario.manual {
				if _, _, err := store.accept(ctx, digest, manual); err != nil {
					t.Fatal(err)
				}
				runClaim(t, ctx, w, true)
			}
			seedDelivery(t, ctx, store, tenant)
			runClaim(t, ctx, w, true)
			verify := scenario.enabled && !scenario.manual && !scenario.changed && !scenario.changedInFlight && !scenario.legacyWriter && !scenario.preActivation && !scenario.legacyMarker && !scenario.durableCount && scenario.failureAgeHours < 48 && scenario.status == 503
			if verify {
				waitForStatus(t, ctx, pool, source, "pending")
				if _, _, err := store.accept(ctx, digest, manual); err != errNotReplayable {
					t.Fatalf("overlapping manual replay accepted: %v", err)
				}
				if scenario.expireBeforeDispatch {
					if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events
						SET recovery_failed_at=clock_timestamp()-interval '49 hours'
						WHERE id=$1::uuid`, source); err != nil {
						t.Fatal(err)
					}
				}
				makeDue(t, ctx, pool, source)
				runClaim(t, ctx, w, true)
				if scenario.expireBeforeDispatch {
					var state, failureType string
					var httpStatus *int
					err := pool.QueryRow(ctx, `SELECT e.status,a.failure_type,a.http_status
						FROM hookstride_data.events e JOIN hookstride_data.delivery_attempts a ON a.event_id=e.id
						WHERE e.id=$1::uuid AND a.attempt_number=$2`, source, attempts+1).Scan(&state, &failureType, &httpStatus)
					if err != nil || state != "failed" || failureType != "auto_replay_expired" || httpStatus != nil {
						t.Fatalf("expired replay state=%s failure=%s http=%v err=%v", state, failureType, httpStatus, err)
					}
				} else if scenario.replayFails {
					checkAttempt(t, ctx, pool, source, attempts+1, 503, "failed", "failed")
				} else {
					checkAttempt(t, ctx, pool, source, attempts+1, 204, "delivered", "delivered")
				}
				if !scenario.expireBeforeDispatch {
					attempts++
				}
			}
			seedDelivery(t, ctx, store, tenant)
			runClaim(t, ctx, w, true)
			runClaim(t, ctx, w, false)
			if got := int(sourceCalls.Load()); got != attempts {
				t.Fatalf("original ID dispatched %d times, want %d", got, attempts)
			}
			var usage, alerts, replayCount int
			var audited bool
			err := pool.QueryRow(ctx, `
				SELECT u.accepted, e.recovery_replayed_at IS NOT NULL, e.recovery_replay_count,
				 (SELECT count(*) FROM hookstride_data.recovery_notices n WHERE n.event_id=e.id)
				FROM hookstride_data.events e JOIN hookstride_data.monthly_usage u ON u.project_id=e.project_id
				WHERE e.id=$1::uuid`, source).Scan(&usage, &audited, &replayCount, &alerts)
			wantUsage := 3
			if scenario.manual { wantUsage++ }
			wantCount := 0
			if verify || scenario.durableCount {
				wantCount = 1
			}
			if err != nil || usage != wantUsage || audited != (verify || scenario.legacyMarker) || replayCount != wantCount || alerts != 1 {
				t.Fatalf("usage=%d replay=%v count=%d alerts=%d error=%v", usage, audited, replayCount, alerts, err)
			}
		})
	}
}
