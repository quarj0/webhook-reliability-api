package main

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math"
	"net/http"
	"net/url"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

type productionDashboardV3Reader interface {
	dashboardDLQV3(context.Context, [32]byte, string, int, int64) (eventListPage, error)
	dashboardMetricsV3(context.Context, [32]byte, string, int) (json.RawMessage, error)
	dashboardAnalyticsV3(context.Context, [32]byte, string, string) (json.RawMessage, error)
	dashboardAllowanceV3(context.Context, [32]byte, dashboardAllowanceScopeV3) (dashboardAllowanceReceiptV3, error)
	dashboardPostureV3(context.Context, [32]byte, string, string) (dashboardSecurityPostureV3, error)
}

func checkProductionDashboardV3Contract(ctx context.Context, pool *pgxpool.Pool) error {
	var ready bool
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.api_contract_ready_v3()").Scan(&ready); err != nil || !ready {
		return errors.New("exact Production dashboard read contract unavailable")
	}
	return nil
}

func dashboardV3Identity(r *http.Request) ([32]byte, string, bool) {
	if len(r.Header.Values("Authorization")) != 1 || len(r.Header.Values("X-Hookstride-Project")) != 1 {
		return [32]byte{}, "", false
	}
	project := r.Header.Get("X-Hookstride-Project")
	digest, ok := dashboardHistoryKeyDigest(r)
	return digest, project, ok && uuidPattern.MatchString(project)
}

func dashboardV3Params(r *http.Request, required ...string) (url.Values, bool) {
	p, err := url.ParseQuery(r.URL.RawQuery)
	if err != nil || len(p) != len(required) {
		return nil, false
	}
	for _, key := range required {
		if len(p[key]) != 1 || p.Get(key) == "" {
			return nil, false
		}
	}
	return p, true
}

func privateDashboardV3Route(mux *http.ServeMux, path string, slots int, next http.HandlerFunc) {
	// Never use projectRoute: it creates public customer API aliases.
	limited := bounded(make(chan struct{}, slots), next)
	mux.HandleFunc("GET /internal/v2/history/"+path+"/{$}", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Hookstride-Private-History-V2", "1")
		limited(w, r)
	})
}

func (a api) registerProductionDashboardV3(mux *http.ServeMux) {
	if a.dashboardV3 != nil || a.reads != nil {
		privateDashboardV3Route(mux, "delivery-history-revision", 2, a.observationRoute("delivery-history-revision"))
	}
	if a.dashboardV3 == nil {
		return
	}
	privateDashboardV3Route(mux, "inbound-sources/{id}/state", 2, a.observationRoute("source-state"))
	for _, path := range []string{"delivery-throughput", "destinations/observability"} {
		privateDashboardV3Route(mux, path, 2, a.observationRoute(path))
	}
	privateDashboardV3Route(mux, "events/dead-letter", 2, a.productionDashboardDLQV3)
	privateDashboardV3Route(mux, "delivery-metrics", 2, a.productionDashboardMetricsV3)
	// Advanced aggregate has its own 18s bounded DB context; use a dedicated
	// single slot rather than the legacy generic 5s read wrapper.
	slot := make(chan struct{}, 1)
	mux.HandleFunc("GET /internal/v2/history/advanced-analytics/{$}", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Hookstride-Private-History-V2", "1")
		select {
		case slot <- struct{}{}:
			defer func() { <-slot }()
		default:
			w.Header().Set("Retry-After", "1")
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"code": "SERVICE_BUSY", "detail": "service is busy"})
			return
		}
		if err := http.NewResponseController(w).SetWriteDeadline(time.Now().Add(20 * time.Second)); err != nil && !errors.Is(err, http.ErrNotSupported) {
			writeStoreError(w, err)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 18*time.Second)
		defer cancel()
		a.productionDashboardAnalyticsV3(w, r.WithContext(ctx))
	})
	privateDashboardV3Route(mux, "workspace-allowance", 4, a.productionDashboardAllowanceV3)
	privateDashboardV3Route(mux, "delivery-security", 2, a.productionDashboardPostureV3)
}

func (a api) productionDashboardDLQV3(w http.ResponseWriter, r *http.Request) {
	digest, project, ok := dashboardV3Identity(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	p, ok := dashboardV3Params(r, "limit", "offset")
	if !ok {
		writeError(w, http.StatusBadRequest, "invalid queue page")
		return
	}
	limit, e1 := strconv.Atoi(p.Get("limit"))
	offset, e2 := strconv.ParseInt(p.Get("offset"), 10, 64)
	if e1 != nil || e2 != nil || limit < 1 || limit > 100 || offset < 0 || offset > 1000000 {
		writeError(w, http.StatusBadRequest, "invalid queue page")
		return
	}
	page, err := a.dashboardV3.dashboardDLQV3(r.Context(), digest, project, limit, offset)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	if page.Count < 0 {
		writeStoreError(w, errors.New("invalid queue"))
		return
	}
	if page.Count > offset+int64(limit) {
		page.Next = eventPageLink(r.URL, int64(limit), offset+int64(limit))
	}
	if offset > 0 {
		page.Previous = eventPageLink(r.URL, int64(limit), max(0, offset-int64(limit)))
	}
	writeJSON(w, http.StatusOK, struct {
		eventListPage
		Queue string `json:"queue"`
	}{page, "dead-letter"})
}

type dashboardMetricsRawV3 struct {
	Project          string                  `json:"project"`
	WindowStart      time.Time               `json:"window_start"`
	WindowEnd        time.Time               `json:"window_end"`
	Total            int64                   `json:"total"`
	Delivered        int64                   `json:"delivered"`
	Failed           int64                   `json:"failed"`
	Pending          int64                   `json:"pending"`
	Recovered        int64                   `json:"recovered"`
	Attempts         int64                   `json:"attempts"`
	Succeeded        int64                   `json:"succeeded"`
	WithResponse     int64                   `json:"with_response"`
	WithDueWait      int64                   `json:"with_due_wait"`
	WithDuration     int64                   `json:"with_duration"`
	MeanDuration     *float64                `json:"mean_duration"`
	MeanInternal     *float64                `json:"mean_internal"`
	MeanResponse     *float64                `json:"mean_response"`
	MeanDueWait      *float64                `json:"mean_due_wait"`
	EndToEndP95      *float64                `json:"end_to_end_p95"`
	QueuePending     int64                   `json:"queue_pending"`
	DuePending       int64                   `json:"due_pending"`
	Delivering       int64                   `json:"delivering"`
	ExpiredLeases    int64                   `json:"expired_leases"`
	OldestPending    *time.Time              `json:"oldest_pending"`
	OldestDue        *time.Time              `json:"oldest_due"`
	OldestExpired    *time.Time              `json:"oldest_expired"`
	Retrying         int64                   `json:"retrying"`
	ActionableFailed int64                   `json:"actionable_failed"`
	Buckets          []deliveryMetricsBucket `json:"buckets"`
}
type dashboardMetricsEventsV3 struct {
	deliveryMetricsEvents
	EndToEndP95MS *float64 `json:"end_to_end_p95_ms"`
}
type dashboardQueueMetricsV3 struct {
	deliveryQueueMetrics
	Retrying int64 `json:"retrying"`
	Failed   int64 `json:"failed"`
}
type dashboardMetricsResponseV3 struct {
	Project  string                   `json:"project"`
	Window   deliveryMetricsWindow    `json:"window"`
	Events   dashboardMetricsEventsV3 `json:"events"`
	Attempts deliveryAttemptMetrics   `json:"attempts"`
	Queue    dashboardQueueMetricsV3  `json:"queue"`
	Notes    map[string]string        `json:"notes"`
	Trend    deliveryMetricsTrend     `json:"trend"`
}

func dashboardV3MetricsWire(raw json.RawMessage, project string, days int) (dashboardMetricsResponseV3, error) {
	var v dashboardMetricsRawV3
	if json.Unmarshal(raw, &v) != nil || v.Project != project || v.WindowStart.IsZero() ||
		v.WindowEnd.Before(v.WindowStart) || len(v.Buckets) < 1 || len(v.Buckets) > 31 ||
		v.Delivered < 0 || v.Failed < 0 || v.Pending < 0 || v.Total != v.Delivered+v.Failed+v.Pending ||
		v.Recovered < 0 || v.Recovered > v.Delivered || v.Succeeded < 0 || v.Attempts < v.Succeeded ||
		v.QueuePending < 0 || v.DuePending < 0 || v.DuePending > v.QueuePending ||
		v.Delivering < 0 || v.ExpiredLeases < 0 || v.ExpiredLeases > v.Delivering ||
		v.Retrying < 0 || v.ActionableFailed < 0 {
		return dashboardMetricsResponseV3{}, errors.New("invalid bounded metrics receipt")
	}
	interval := "day"
	if days == 1 {
		interval = "hour"
	}
	events := deliveryMetricsEvents{Total: v.Total, Delivered: v.Delivered, Failed: v.Failed, Pending: v.Pending, RecoveredAfterRetry: v.Recovered}
	if terminal := v.Delivered + v.Failed; terminal > 0 {
		rate := math.RoundToEven(10000*float64(v.Delivered)/float64(terminal)) / 100
		events.TerminalSuccessRate = &rate
	}
	return dashboardMetricsResponseV3{
		Project: project, Window: deliveryMetricsWindow{Days: days, Start: v.WindowStart.UTC(), End: v.WindowEnd.UTC(), Timezone: "UTC"},
		Events: dashboardMetricsEventsV3{events, v.EndToEndP95},
		Attempts: deliveryAttemptMetrics{
			Total: v.Attempts, Succeeded: v.Succeeded, NotSucceeded: v.Attempts - v.Succeeded,
			WithDuration: v.WithDuration, MeanDurationMS: v.MeanDuration,
			WithReceiverResponse: v.WithResponse, MeanInternalPreDispatchMS: v.MeanInternal,
			MeanReceiverResponseMS: v.MeanResponse, WithDueWait: v.WithDueWait, MeanDueWaitMS: v.MeanDueWait,
		},
		Queue: dashboardQueueMetricsV3{deliveryQueueMetrics: deliveryQueueMetrics{
			Pending: v.QueuePending, DuePending: v.DuePending, ScheduledPending: v.QueuePending - v.DuePending,
			Delivering: v.Delivering, ActiveLeases: v.Delivering - v.ExpiredLeases, ExpiredLeases: v.ExpiredLeases,
			OldestPendingAgeSeconds:   queueAge(v.WindowEnd, v.OldestPending),
			OldestDueWaitSeconds:      queueAge(v.WindowEnd, v.OldestDue),
			OldestExpiredLeaseSeconds: queueAge(v.WindowEnd, v.OldestExpired),
		}, Retrying: v.Retrying, Failed: v.ActionableFailed},
		Notes: map[string]string{"event_cohort": "Events accepted during the rolling UTC window.",
			"attempt_scope":         "Persisted attempts for the selected event cohort, including retries.",
			"terminal_success_rate": "Delivered / (delivered + terminally failed).",
			"billing":               "Read-only measurements. Billing uses accepted-event counters.",
			"queue_scope":           "Current pending, delivering and actionable failed HTTP events; historical outcomes remain unchanged.",
			"duration":              "The Go worker records pre-dispatch, receiver response and due wait separately."},
		Trend: deliveryMetricsTrend{Interval: interval, Buckets: v.Buckets},
	}, nil
}
func (a api) productionDashboardMetricsV3(w http.ResponseWriter, r *http.Request) {
	digest, project, ok := dashboardV3Identity(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	p, ok := dashboardV3Params(r, "days")
	if !ok {
		writeError(w, http.StatusBadRequest, "invalid metrics window")
		return
	}
	days, err := strconv.Atoi(p.Get("days"))
	if err != nil || (days != 1 && days != 7 && days != 30) {
		writeError(w, http.StatusBadRequest, "invalid metrics window")
		return
	}
	raw, err := a.dashboardV3.dashboardMetricsV3(r.Context(), digest, project, days)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	wire, err := dashboardV3MetricsWire(raw, project, days)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, wire)
}
func (a api) productionDashboardAnalyticsV3(w http.ResponseWriter, r *http.Request) {
	digest, project, ok := dashboardV3Identity(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	p, ok := dashboardV3Params(r, "window")
	if !ok {
		writeError(w, http.StatusBadRequest, "invalid analytics window")
		return
	}
	raw, err := a.dashboardV3.dashboardAnalyticsV3(r.Context(), digest, project, p.Get("window"))
	if errors.Is(err, errDashboardV3Capacity) {
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"code": "ANALYTICS_WINDOW_TOO_LARGE", "detail": "Choose a shorter analytics window."})
		return
	}
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, raw)
}
func (a api) productionDashboardAllowanceV3(w http.ResponseWriter, r *http.Request) {
	digest, project, ok := dashboardV3Identity(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	p, ok := dashboardV3Params(r, "workspace", "allocation", "target", "handoff", "epoch", "scope_hash")
	if !ok {
		writeError(w, http.StatusBadRequest, "invalid allowance scope")
		return
	}
	epoch, err := strconv.ParseInt(p.Get("epoch"), 10, 64)
	scope := dashboardAllowanceScopeV3{project: project, workspace: p.Get("workspace"), allocation: p.Get("allocation"), target: p.Get("target"), handoff: p.Get("handoff"), scopeHash: p.Get("scope_hash"), epoch: epoch}
	hash, hashErr := hex.DecodeString(scope.scopeHash)
	if err != nil || epoch <= 0 || hashErr != nil || len(hash) != 32 || !uuidPattern.MatchString(scope.workspace) || !uuidPattern.MatchString(scope.allocation) || !uuidPattern.MatchString(scope.target) || !uuidPattern.MatchString(scope.handoff) {
		writeError(w, http.StatusBadRequest, "invalid allowance scope")
		return
	}
	receipt, err := a.dashboardV3.dashboardAllowanceV3(r.Context(), digest, scope)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, receipt)
}
func (a api) productionDashboardPostureV3(w http.ResponseWriter, r *http.Request) {
	digest, project, ok := dashboardV3Identity(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	p, ok := dashboardV3Params(r, "handoff")
	if !ok || !uuidPattern.MatchString(p.Get("handoff")) {
		writeError(w, http.StatusBadRequest, "invalid delivery security scope")
		return
	}
	receipt, err := a.dashboardV3.dashboardPostureV3(r.Context(), digest, project, p.Get("handoff"))
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, receipt)
}
