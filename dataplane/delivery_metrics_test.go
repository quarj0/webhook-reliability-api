package main

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestDeliveryMetricsScopesProjectAndSeparatesQueueFromCohort(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 20)
	peer := seedTenant(t, ctx, pool, 20)

	now := time.Now().UTC()
	setEvent := func(status string, created, due time.Time, leased bool) string {
		t.Helper()
		id := seedDelivery(t, ctx, store, tenant)
		if _, err := pool.Exec(ctx, `
			UPDATE hookstride_data.events SET status=$2, created_at=$3 WHERE id=$1::uuid`,
			id, status, created,
		); err != nil {
			t.Fatal(err)
		}
		if status == "delivered" || status == "failed" {
			if _, err := pool.Exec(ctx, `DELETE FROM hookstride_data.delivery_outbox WHERE event_id=$1::uuid`, id); err != nil {
				t.Fatal(err)
			}
		} else if _, err := pool.Exec(ctx, `
			UPDATE hookstride_data.delivery_outbox
			SET available_at=$2, lease_token=CASE WHEN $3 THEN gen_random_uuid() ELSE NULL END
			WHERE event_id=$1::uuid`, id, due, leased,
		); err != nil {
			t.Fatal(err)
		}
		return id
	}
	oneHourAgo := now.Add(-time.Hour)
	oneHourAhead := now.Add(time.Hour)
	older := now.Add(-40 * 24 * time.Hour)
	setEvent("pending", older, older, false)
	setEvent("pending", oneHourAgo, oneHourAhead, false)
	setEvent("delivering", oneHourAgo, oneHourAhead, true)
	setEvent("delivering", oneHourAgo, now.Add(-time.Minute), true)
	missing := setEvent("delivering", oneHourAgo, oneHourAhead, false)
	delivered := setEvent("delivered", oneHourAgo, now, false)
	failed := setEvent("failed", oneHourAgo, now, false)
	seedDelivery(t, ctx, store, peer)
	if _, err := pool.Exec(ctx, `DELETE FROM hookstride_data.delivery_outbox WHERE event_id=$1::uuid`, missing); err != nil {
		t.Fatal(err)
	}

	// An older attempt can lack a due-wait measurement. A timeout has no receiver response sample.
	if _, err := pool.Exec(ctx, `
		INSERT INTO hookstride_data.delivery_attempts
			(event_id, attempt_number, http_status, outcome, event_age_ms,
			 internal_pre_dispatch_us, receiver_response_us, due_wait_ms)
		VALUES ($1::uuid,1,503,'retry',100,1000,10000,200),
		       ($1::uuid,2,200,'delivered',200,3000,2000,100),
		       ($2::uuid,1,NULL,'failed',100,5000,NULL,NULL)`, delivered, failed); err != nil {
		t.Fatal(err)
	}

	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.delivery_attempts SET finished_at=$2 WHERE event_id=$1::uuid AND outcome='delivered'`, delivered, oneHourAgo.Add(230*time.Millisecond)); err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(api{writes: store, reads: store, metrics: newCachedDeliveryMetrics(store)}.routes())
	defer server.Close()
	const path = "/api/v1/delivery-metrics/"
	request := func(key, params string, expected int) []byte {
		t.Helper()
		status, raw, err := call(server.Client(), server.URL, http.MethodGet, path+params, key, "", nil)
		if err != nil || status != expected {
			t.Fatalf("metrics returned HTTP %d, want %d: %s %v", status, expected, raw, err)
		}
		return raw
	}
	raw := request(tenant.key, "", http.StatusOK)
	var snapshot deliveryMetricsSnapshot
	if err := json.Unmarshal(raw, &snapshot); err != nil {
		t.Fatal(err)
	}
	if !snapshot.ObservedAt.Equal(snapshot.Window.End) || snapshot.ServedAt.Before(snapshot.ObservedAt) ||
		snapshot.ObservationAgeMS == nil {
		t.Fatalf("expected real database observation and response freshness: %s", raw)
	}
	var reused deliveryMetricsSnapshot
	if err := json.Unmarshal(request(tenant.key, "", http.StatusOK), &reused); err != nil {
		t.Fatal(err)
	}
	if !reused.ObservedAt.Equal(snapshot.ObservedAt) || reused.ServedAt.Before(snapshot.ServedAt) ||
		reused.ObservationAgeMS == nil || *reused.ObservationAgeMS < *snapshot.ObservationAgeMS {
		t.Fatalf("cached observation was reset or age fabricated: %+v", reused)
	}
	if snapshot.Project != tenant.project || snapshot.Window.Days != 7 ||
		snapshot.Window.End.Sub(snapshot.Window.Start) != 7*24*time.Hour ||
		snapshot.Window.Timezone != "UTC" || strings.Contains(string(raw), "sequence") {
		t.Fatalf("unexpected snapshot header or payload exposure: %s", raw)
	}
	e := snapshot.Events
	if e.Total != 6 || e.Delivered != 1 || e.Failed != 1 || e.Pending != 4 ||
		e.RecoveredAfterRetry != 1 || e.TerminalSuccessRate == nil || *e.TerminalSuccessRate != 50 {
		t.Fatalf("unexpected event cohort: %+v", e)
	}
	requireMetricValue(t, e.EndToEndP95MS, 230)
	if snapshot.Trend.Interval != "day" || len(snapshot.Trend.Buckets) != 8 {
		t.Fatalf("expected 8 rolling UTC buckets, got %+v", snapshot.Trend)
	}
	var total, deliveredCount, failedCount, pendingCount int64
	for i, bucket := range snapshot.Trend.Buckets {
		if !bucket.Start.Equal(bucket.Start.Truncate(24*time.Hour)) ||
			(i > 0 && bucket.Start.Sub(snapshot.Trend.Buckets[i-1].Start) != 24*time.Hour) {
			t.Fatalf("bucket not aligned to UTC day: %+v", bucket)
		}
		total += bucket.Total
		deliveredCount += bucket.Delivered
		failedCount += bucket.Failed
		pendingCount += bucket.Pending
	}
	if total != e.Total || deliveredCount != e.Delivered || failedCount != e.Failed || pendingCount != e.Pending {
		t.Fatalf("trend does not match the project cohort: %+v", snapshot.Trend)
	}
	a := snapshot.Attempts
	if a.Total != 3 || a.Succeeded != 1 || a.NotSucceeded != 2 || a.WithReceiverResponse != 2 ||
		a.WithDueWait != 2 || a.WithDuration != 0 || a.MeanDurationMS != nil {
		t.Fatalf("unexpected attempts: %+v", a)
	}
	requireMetricValue(t, a.MeanInternalPreDispatchMS, 3)
	requireMetricValue(t, a.MeanReceiverResponseMS, 6)
	requireMetricValue(t, a.MeanDueWaitMS, 150)

	q := snapshot.Queue
	if q.Pending != 2 || q.DuePending != 1 || q.ScheduledPending != 1 || q.Delivering != 3 ||
		q.ActiveLeases != 1 || q.ExpiredLeases != 2 || q.Retrying != 0 || q.Failed != 1 ||
		q.OldestDueWaitSeconds == nil || *q.OldestDueWaitSeconds < (40*24*time.Hour).Seconds() ||
		q.OldestExpiredLeaseSeconds == nil || *q.OldestExpiredLeaseSeconds < (time.Hour).Seconds() {
		t.Fatalf("unexpected queue snapshot: %+v", q)
	}

	// The API key determines scope even if the caller attempts to supply another project's ID.
	raw = request(peer.key, "?days=1&project="+tenant.project, http.StatusOK)
	if err := json.Unmarshal(raw, &snapshot); err != nil {
		t.Fatal(err)
	}
	if snapshot.Project != peer.project || snapshot.Window.Days != 1 || snapshot.Events.Total != 1 ||
		snapshot.Events.TerminalSuccessRate != nil || snapshot.Attempts.Total != 0 ||
		snapshot.Attempts.MeanReceiverResponseMS != nil || snapshot.Queue.ActiveLeases != 0 {
		t.Fatalf("unexpected peer snapshot: %s", raw)
	}

	if snapshot.Trend.Interval != "hour" || len(snapshot.Trend.Buckets) != 25 {
		t.Fatalf("expected 25 rolling UTC buckets for 1 day: %+v", snapshot.Trend)
	}
	request(peer.key, "?days=", http.StatusBadRequest)
	request(peer.key, "?days=31", http.StatusBadRequest)
	request("whrk_invalid", "", http.StatusUnauthorized)
	digest := sha256.Sum256([]byte(peer.key))
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.api_keys SET revoked_at=now() WHERE digest=$1", digest[:]); err != nil {
		t.Fatal(err)
	}
	request(peer.key, "", http.StatusUnauthorized)
}

func requireMetricValue(t *testing.T, got *float64, want float64) {
	t.Helper()
	if got == nil || *got != want {
		t.Fatalf("metric = %v, want %g", got, want)
	}
}
