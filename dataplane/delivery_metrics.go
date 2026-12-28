package main

import (
	"context"
	_ "embed"
	"errors"
	"math"
	"net/http"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"
)

//go:embed delivery_metrics.sql
var deliveryMetricsQuery string

type deliveryMetricsStore interface {
	deliveryMetrics(context.Context, [32]byte, int) (deliveryMetricsSnapshot, error)
}

type deliveryMetricsSnapshot struct {
	Project  string                 `json:"project"`
	Window   deliveryMetricsWindow  `json:"window"`
	Events   deliveryMetricsEvents  `json:"events"`
	Attempts deliveryAttemptMetrics `json:"attempts"`
	Queue    deliveryQueueMetrics   `json:"queue"`
	Notes    map[string]string      `json:"notes"`
	Trend    deliveryMetricsTrend   `json:"trend"`
}

type deliveryMetricsTrend struct {
	Interval string                  `json:"interval"`
	Buckets  []deliveryMetricsBucket `json:"buckets"`
}

type deliveryMetricsBucket struct {
	Start     time.Time `json:"start"`
	Total     int64     `json:"total"`
	Delivered int64     `json:"delivered"`
	Failed    int64     `json:"failed"`
	Pending   int64     `json:"pending"`
}

type deliveryMetricsWindow struct {
	Days     int       `json:"days"`
	Start    time.Time `json:"start"`
	End      time.Time `json:"end"`
	Timezone string    `json:"timezone"`
}

type deliveryMetricsEvents struct {
	Total               int64    `json:"total"`
	Delivered           int64    `json:"delivered"`
	Failed              int64    `json:"failed"`
	Pending             int64    `json:"pending"`
	RecoveredAfterRetry int64    `json:"recovered_after_retry"`
	TerminalSuccessRate *float64 `json:"terminal_success_rate"`
	EndToEndP95MS       *float64 `json:"end_to_end_p95_ms"`
}

type deliveryAttemptMetrics struct {
	Total                     int64    `json:"total"`
	Succeeded                 int64    `json:"succeeded"`
	NotSucceeded              int64    `json:"not_succeeded"`
	WithDuration              int64    `json:"with_duration"`
	MeanDurationMS            *float64 `json:"mean_duration_ms"`
	WithReceiverResponse      int64    `json:"with_receiver_response"`
	MeanInternalPreDispatchMS *float64 `json:"mean_internal_pre_dispatch_ms"`
	MeanReceiverResponseMS    *float64 `json:"mean_receiver_response_ms"`
	WithDueWait               int64    `json:"with_due_wait"`
	MeanDueWaitMS             *float64 `json:"mean_due_wait_ms"`
}

type deliveryQueueMetrics struct {
	Retrying                  int64    `json:"retrying"`
	Failed                    int64    `json:"failed"`
	Pending                   int64    `json:"pending"`
	DuePending                int64    `json:"due_pending"`
	ScheduledPending          int64    `json:"scheduled_pending"`
	Delivering                int64    `json:"delivering"`
	ActiveLeases              int64    `json:"active_leases"`
	ExpiredLeases             int64    `json:"expired_leases"`
	OldestPendingAgeSeconds   *float64 `json:"oldest_pending_age_seconds"`
	OldestDueWaitSeconds      *float64 `json:"oldest_due_wait_seconds"`
	OldestExpiredLeaseSeconds *float64 `json:"oldest_expired_lease_age_seconds"`
}

func (a api) deliveryMetrics(w http.ResponseWriter, r *http.Request) {
	digest, authorized := historyKeyDigest(r)
	if !authorized {
		writeStoreError(w, errAuthorization)
		return
	}
	rawDays := "7"
	if days := r.URL.Query()["days"]; len(days) > 0 {
		rawDays = days[len(days)-1]
	}
	switch rawDays {
	case "1", "7", "30":
	default:
		writeJSON(w, http.StatusBadRequest, map[string][]string{
			"days": {"Choose a window of 1, 7, or 30 days."},
		})
		return
	}
	days, _ := strconv.Atoi(rawDays)
	ctx, cancel := context.WithTimeout(r.Context(), deliveryMetricsLoadTimeout)
	defer cancel()
	snapshot, err := a.metrics.deliveryMetrics(ctx, digest, days)
	if errors.Is(err, errMetricsBusy) {
		w.Header().Set("Retry-After", "1")
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"code": "SERVICE_BUSY", "detail": "delivery metrics are temporarily busy"})
		return
	}
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, snapshot)
}

func (s postgresStore) authorizeMetrics(ctx context.Context, digest [32]byte) (string, error) {
	var project string
	err := s.db.QueryRow(ctx, `
		SELECT p.id::text
		FROM hookstride_data.scoped_history_keys k
		JOIN hookstride_data.projects p ON p.id = k.project_id
		WHERE k.digest=$1 AND p.active AND k.revoked_at IS NULL
		  AND hookstride_data.key_scope_allowed(k.scopes, 'metrics:read')
		  AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())
		  AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())`,
		digest[:],
	).Scan(&project)
	if errors.Is(err, pgx.ErrNoRows) {
		return "", errAuthorization
	}
	return project, err
}

func (s postgresStore) projectDeliveryMetrics(ctx context.Context, project string, days int) (deliveryMetricsSnapshot, error) {
	return s.readDeliveryMetrics(ctx, days, deliveryMetricsQuery, project, days)
}

// The restricted runtime must pass the credential into the aggregate query
// itself; it never loads a caller-selected project through the owner query.
func (s postgresStore) deliveryMetrics(ctx context.Context, digest [32]byte, days int) (deliveryMetricsSnapshot, error) {
	if days != 1 && days != 7 && days != 30 {
		return deliveryMetricsSnapshot{}, errors.New("invalid metrics window")
	}
	return s.readDeliveryMetrics(ctx, days, `SELECT * FROM hookstride_data.api_delivery_metrics($1,$2)`, digest[:], days)
}

func (s postgresStore) readDeliveryMetrics(ctx context.Context, days int, query string, args ...any) (deliveryMetricsSnapshot, error) {
	snapshot := deliveryMetricsSnapshot{
		Window: deliveryMetricsWindow{Days: days, Timezone: "UTC"},
	}
	events := &snapshot.Events
	attempts := &snapshot.Attempts
	queue := &snapshot.Queue
	var oldestPending, oldestDue, oldestExpired *time.Time

	// One read-only statement gives queue and cohort counts the same MVCC snapshot.
	err := s.db.QueryRow(ctx, query, args...).Scan(
		&snapshot.Project, &snapshot.Window.Start, &snapshot.Window.End,
		&events.Total, &events.Delivered, &events.Failed, &events.Pending, &events.RecoveredAfterRetry,
		&attempts.Total, &attempts.Succeeded, &attempts.WithReceiverResponse, &attempts.WithDueWait, &attempts.WithDuration, &attempts.MeanDurationMS,
		&attempts.MeanInternalPreDispatchMS, &attempts.MeanReceiverResponseMS, &attempts.MeanDueWaitMS, &events.EndToEndP95MS,
		&queue.Pending, &queue.DuePending, &queue.Delivering, &queue.ExpiredLeases,
		&oldestPending, &oldestDue, &oldestExpired, &queue.Retrying, &queue.Failed, &snapshot.Trend.Buckets,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		return deliveryMetricsSnapshot{}, errAuthorization
	}
	if err != nil {
		return deliveryMetricsSnapshot{}, err
	}

	snapshot.Trend.Interval = "day"
	if days == 1 {
		snapshot.Trend.Interval = "hour"
	}
	snapshot.Window.Start = snapshot.Window.Start.UTC()
	snapshot.Window.End = snapshot.Window.End.UTC()
	if terminal := events.Delivered + events.Failed; terminal > 0 {
		rate := math.RoundToEven(10000*float64(events.Delivered)/float64(terminal)) / 100
		events.TerminalSuccessRate = &rate
	}
	attempts.NotSucceeded = attempts.Total - attempts.Succeeded
	queue.ScheduledPending = queue.Pending - queue.DuePending
	queue.ActiveLeases = queue.Delivering - queue.ExpiredLeases
	queue.OldestPendingAgeSeconds = queueAge(snapshot.Window.End, oldestPending)
	queue.OldestDueWaitSeconds = queueAge(snapshot.Window.End, oldestDue)
	queue.OldestExpiredLeaseSeconds = queueAge(snapshot.Window.End, oldestExpired)
	snapshot.Notes = map[string]string{
		"event_cohort":          "HTTP push events accepted during the rolling UTC window; polling progress is separate.",
		"attempt_scope":         "Persisted attempts for the selected event cohort, including retries.",
		"terminal_success_rate": "Delivered / (delivered + terminally failed).",
		"billing":               "Read-only measurements. Billing uses accepted-event counters.",
		"queue_scope":           "Current HTTP pending and delivering events, including work older than the window.",
		"duration":              "The Go worker records pre-dispatch, receiver response and due wait separately.",
	}
	return snapshot, nil
}

func queueAge(now time.Time, oldest *time.Time) *float64 {
	if oldest == nil {
		return nil
	}
	age := math.RoundToEven(max(0, now.Sub(*oldest).Seconds())*100) / 100
	return &age
}
