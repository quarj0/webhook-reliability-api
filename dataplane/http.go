package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

type ingressStore interface {
	accept(context.Context, [32]byte, acceptance) ([]event, bool, error)
	lookup(context.Context, [32]byte, string) (json.RawMessage, error)
	list(context.Context, [32]byte, eventListOptions) (eventListPage, error)
	exportEvents(context.Context, [32]byte, eventListOptions, bool) (eventExport, error)
	stats(context.Context, [32]byte) (eventStats, error)
}

type api struct {
	intakeDiagnostics              *intakeRejectionCounters
	previews                       *previewHub
	sources                        map[string]inboundSource
	managedSources                 *managedInboundSources
	publicManagedIngress           bool
	publicProjectAPI               bool
	publicV2API                    bool
	polling                        *pollingEndpoint
	pollingLease                   *pollingLeaseEndpoint
	scopedKeyCapability            func(context.Context, [32]byte, string) (bool, error)
	scopedProjectCapability        func(context.Context, [32]byte, string) (bool, error)
	scopedResourceCapability       func(context.Context, [32]byte, string) (bool, error)
	inbound                        inboundAcceptor
	writes                         ingressStore
	reads                          ingressStore
	metrics                        deliveryMetricsStore
	inboundVolumeReader            inboundVolumeStore
	sourceStateReader              sourceStateStore
	destinationHealthReader        destinationHealthStore
	destinationObservabilityReader destinationObservabilityStore
	throughputReader               throughputReader
	analyticsReader                analyticsReader
	recoveryNoticeReader           recoveryNoticeStore
	admission                      *projectAdmission
	ready                          func(context.Context) error
	previewAuthorization           func(context.Context, [32]byte, string) error
	dashboardReplayAuthorization   func(context.Context, [32]byte, dashboardReplayScope, bool) (string, error)
}

func (a api) routes() http.Handler {
	mux := http.NewServeMux()
	if a.previews != nil {
		mux.HandleFunc("POST /internal/v2/local-preview/{$}", bounded(make(chan struct{}, 8), a.localPreview))
	}
	health := runtimeHealth()
	if len(a.sources) > 0 || a.managedSources != nil {
		receive := a.intakeDiagnostics.observe(bounded(make(chan struct{}, 8), a.receiveInbound))
		mux.HandleFunc("POST /ingest/v1/{source}/{$}", receive)
		if a.publicManagedIngress && a.managedSources != nil && len(a.sources) == 0 {
			publicReceive := func(w http.ResponseWriter, r *http.Request) {
				w.Header().Set("Cache-Control", "no-store")
				w.Header().Set("X-Hookstride-Managed-Ingress", "1")
				if a.managedSources.commissioned && a.publicV2API {
					w.Header().Set("X-Hookstride-Native-Setup", a.managedSources.nativeSetupHeader())
					if a.managedSources.trustedReferenceReady {
						w.Header().Set("X-Hookstride-Trusted-Reference", "v1")
					}
				}
				receive(w, r)
			}
			mux.HandleFunc("POST /go/ingest/v1/{source}/{$}", publicReceive)
			if a.publicV2API {
				mux.HandleFunc("POST /ingest/v2/{source}/{$}", publicReceive)
			}
		}
	}
	singles := make(chan struct{}, 128)
	fanouts := make(chan struct{}, 8)
	reads := make(chan struct{}, 32)
	mux.HandleFunc("GET /health/{$}", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, health)
	})
	mux.HandleFunc("GET /api/v1/sources/catalog/{$}", a.sourceCatalog)
	if a.publicV2API {
		mux.HandleFunc("GET /api/v2/sources/catalog/{$}", a.sourceCatalog)
	}
	if a.publicV2API && a.pollingLease != nil {
		mux.Handle("/api/v2/polling/", pollingLeaseRoutes(a.pollingLease))
	} else if a.publicV2API && a.polling != nil {
		// The old cursor route remains only for isolated dormant fixtures.
		mux.Handle("/api/v2/polling/", pollingRoutes(a.polling))
	}
	// Private scoped-key receipts: preserve old callers during Django-first
	// rollout without registering either public /api/v2 or /go aliases.
	// Both spellings share one bounded handler, so rotation cannot double capacity.
	scopedReceiptRoute := func(legacy, canonical string, view http.HandlerFunc) {
		handler := bounded(make(chan struct{}, 2), view)
		mux.HandleFunc("GET /api/v1/"+legacy+"/{$}", handler)
		mux.HandleFunc("GET /internal/v2/scoped-key-capabilities/"+canonical+"/{$}",
			func(w http.ResponseWriter, r *http.Request) {
				w.Header().Set("X-Hookstride-Private-Scoped-Key-V2", "1")
				handler(w, r)
			})
	}
	if a.scopedKeyCapability != nil {
		scopedReceiptRoute("scoped-event-key-capability", "event", a.scopedEventKeyCapabilityView)
	}
	if a.scopedResourceCapability != nil {
		scopedReceiptRoute("scoped-resource-key-capability", "resource", a.scopedResourceKeyCapabilityView)
	}
	if a.scopedProjectCapability != nil {
		scopedReceiptRoute("scoped-project-key-capability", "project", a.scopedProjectKeyCapabilityView)
	}
	if a.previewAuthorization != nil {
		preview := bounded(make(chan struct{}, 2), a.deliveryPayloadPreview)
		mux.HandleFunc("GET /api/v1/delivery-preview/{$}", preview)
		mux.HandleFunc("POST /api/v1/delivery-preview/{$}", preview)
		mux.HandleFunc("GET "+privateDestinationToolsV2Base+"payload-preview/{$}", privateDestinationToolsV2(preview))
		mux.HandleFunc("POST "+privateDestinationToolsV2Base+"payload-preview/{$}", privateDestinationToolsV2(preview))
		if a.managedSources != nil {
			routingPreview := bounded(make(chan struct{}, 2), a.inboundRoutingPreview)
			mux.HandleFunc("POST /api/v1/inbound-sources/{source}/routing-preview/{$}", routingPreview)
			mux.HandleFunc("POST /internal/v2/inbound-sources/{source}/routing-preview/{$}",
				func(w http.ResponseWriter, r *http.Request) {
					w.Header().Set("X-Hookstride-Private-Routing-Preview-V2", "1")
					routingPreview(w, r)
				})
		}
	}
	// Distinct private routes only. Do not register with projectRoute, which
	// creates public aliases and accepts ordinary customer API credentials.
	if a.dashboardReplayAuthorization != nil && a.admission != nil {
		a.registerDashboardReplayRoutes(mux)
	}
	privateHistoryRoute := func(path string, handler http.HandlerFunc) {
		mux.HandleFunc("GET /api/v1/"+path, handler)
		registerPrivateHistoryV2(mux, path, handler)
	}
	if a.inboundVolumeReader != nil {
		privateHistoryRoute("inbound-source-volume/{$}", bounded(make(chan struct{}, 1), a.inboundVolume))
	}
	exports := make(chan struct{}, 1)
	privateHistoryRoute("events/export/{$}", bounded(exports, a.exportHistory))
	if a.publicV2API {
		mux.HandleFunc("GET /api/v2/events/export/{$}", bounded(exports, a.exportProjectHistory))
	}
	mux.HandleFunc("GET /ready/{$}", func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), time.Second)
		defer cancel()
		if a.ready == nil || a.ready(ctx) != nil {
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"status": "not_ready"})
			return
		}
		writeJSON(w, http.StatusOK, map[string]string{"status": "ready"})
	})
	projectRoute := func(method, path, scope string, handler http.HandlerFunc) {
		if method == http.MethodPost && a.admission != nil {
			handler = a.admission.wrap(scope, handler)
		}
		if method == http.MethodPost && (scope == admissionWriteScope || scope == admissionReplayScope || scope == admissionBulkReplayScope) {
			handler = a.intakeDiagnostics.observe(handler)
		}
		mux.HandleFunc(method+" "+path, handler)
		publicHandler := func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Cache-Control", "no-store")
			if _, ok := keyDigest(r); !ok {
				writeStoreError(w, errAuthorization)
				return
			}
			handler(w, r)
		}
		if a.publicProjectAPI {
			mux.HandleFunc(method+" /go"+path, publicHandler)
		}
		if a.publicV2API {
			mux.HandleFunc(method+" "+strings.Replace(path, "/api/v1/", "/api/v2/", 1), publicHandler)
		}
	}
	if a.publicV2API {
		test := bounded(make(chan struct{}, 2), a.sendScopedDestinationTest)
		if a.admission != nil {
			test = a.admission.wrap(admissionDestinationTestScope, test)
		}
		mux.HandleFunc("POST /api/v2/destinations/{id}/test/{$}", test)
	}
	projectRoute("POST", "/api/v1/events/{$}", admissionWriteScope, intakeTiming(bounded(singles, a.acceptSingle)))
	projectRoute("POST", "/api/v1/events/fanout/{$}", admissionWriteScope, intakeTiming(bounded(fanouts, a.acceptFanout)))
	projectRoute("POST", "/api/v1/events/{id}/replay/{$}", admissionReplayScope, intakeTiming(bounded(make(chan struct{}, 8), a.replay)))
	deadLetterHistory := bounded(make(chan struct{}, 2), a.deadLetters)
	projectRoute("GET", "/api/v1/events/dead-letter/{$}", "events:read", deadLetterHistory)
	registerPrivateHistoryV2(mux, "events/dead-letter/{$}", deadLetterHistory)
	projectRoute("POST", "/api/v1/events/bulk-replay/{$}", admissionBulkReplayScope, bounded(make(chan struct{}, 2), a.bulkReplay))
	listHistory := bounded(make(chan struct{}, 2), a.listEvents)
	projectRoute("GET", "/api/v1/events/{$}", "events:read", listHistory)
	registerPrivateHistoryV2(mux, "events/{$}", listHistory)
	lookupHistory := bounded(reads, a.lookup)
	projectRoute("GET", "/api/v1/events/{id}/{$}", "events:read", lookupHistory)
	registerPrivateHistoryV2(mux, "events/{id}/{$}", lookupHistory)
	statsHistory := bounded(make(chan struct{}, 1), a.eventStats)
	projectRoute("GET", "/api/v1/stats/{$}", "metrics:read", statsHistory)
	registerPrivateHistoryV2(mux, "stats/{$}", statsHistory)
	metricsHistory := bounded(make(chan struct{}, 2), a.deliveryMetrics)
	projectRoute("GET", "/api/v1/delivery-metrics/{$}", "metrics:read", metricsHistory)
	registerPrivateHistoryV2(mux, "delivery-metrics/{$}", metricsHistory)
	privateHistoryRoute("delivery-throughput/{$}", bounded(make(chan struct{}, 2), a.deliveryThroughput))
	// Advanced analytics is private-only; Django gates paid workspace access.
	registerPrivateHistoryV2(mux, "advanced-analytics/{$}", boundedFor(make(chan struct{}, 1), 18*time.Second, a.advancedAnalytics))
	// Exact workspace usage observation; no public alias and no mutations.
	registerPrivateHistoryV2(mux, "workspace-allowance/{$}", bounded(make(chan struct{}, 4), a.workspaceAllowance))
	// Private dashboard invalidation only; never register a public API alias.
	privateHistoryRoute("delivery-history-revision/{$}", bounded(make(chan struct{}, 8), a.deliveryHistoryRevision))
	// Project dashboard authority only, not a public customer API capability.
	privateHistoryRoute("delivery-security/{$}", bounded(make(chan struct{}, 2), a.deliverySecurityPosture))
	privateHistoryRoute("destinations/observability/{$}", bounded(make(chan struct{}, 2), a.destinationObservability))
	privateHistoryRoute("inbound-sources/{id}/state/{$}", bounded(make(chan struct{}, 2), a.sourceState))
	privateHistoryRoute("destinations/{id}/health/{$}", bounded(make(chan struct{}, 2), a.destinationHealth))
	privateHistoryRoute("recovery-notices/{$}", bounded(make(chan struct{}, 2), a.recoveryNoticeHistory))
	if a.publicProjectAPI {
		mux.HandleFunc("GET /go/health/{$}", func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Cache-Control", "no-store")
			writeJSON(w, http.StatusOK, map[string]string{"status": "ok", "runtime": "go"})
		})
	}
	if a.publicV2API {
		mux.HandleFunc("GET /api/v2/health/{$}", func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Cache-Control", "no-store")
			if a.pollingLease != nil && a.pollingLease.available(r.Context()) {
				w.Header().Set("X-Hookstride-Polling-Stream", "whpc-lease-v1")
			} else if a.pollingLease == nil && a.polling != nil && a.polling.available(r.Context()) {
				w.Header().Set("X-Hookstride-Polling-Stream", "whpc-v1")
			}
			if a.scopedKeyCapability != nil {
				w.Header().Set("X-Hookstride-Scoped-Event-Keys", "whrks-v1")
			}
			if a.scopedResourceCapability != nil {
				w.Header().Set("X-Hookstride-Scoped-Resource-Keys", "whrks-v3")
			}
			if a.scopedProjectCapability != nil {
				w.Header().Set("X-Hookstride-Scoped-Project-Keys", "whrks-v2")
			}
			writeJSON(w, http.StatusOK, map[string]string{"status": "ok", "runtime": "go", "api_version": "v2"})
		})
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Hookstride-Data-Plane", "go")
		mux.ServeHTTP(w, r)
	})
}

func bounded(slots chan struct{}, next http.HandlerFunc) http.HandlerFunc {
	return boundedFor(slots, 5*time.Second, next)
}

func boundedFor(slots chan struct{}, budget time.Duration, next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
		default:
			markIntakeRejection(w, intakeHandlerSlots)
			w.Header().Set("Retry-After", "1")
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"code": "SERVICE_BUSY", "detail": "service is busy"})
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), budget)
		defer cancel()
		next(w, r.WithContext(ctx))
	}
}

func keyDigest(r *http.Request) ([32]byte, bool) {
	if identity, ok := boundMTLSFromContext(r.Context()); ok {
		return identity.internal, true
	}
	scheme, token, present := strings.Cut(r.Header.Get("Authorization"), " ")
	if !present || !strings.EqualFold(scheme, "Bearer") || len(token) > 256 ||
		(!strings.HasPrefix(token, "whrk_") && !scopedEventKeyPattern.MatchString(token)) || strings.ContainsAny(token, " \t\r\n") {
		return [32]byte{}, false
	}
	digest := sha256.Sum256([]byte(token))
	if scopedEventKeyPattern.MatchString(token) {
		// Old publishers know only the raw SHA256, so even a legacy NULL
		// projection under that digest cannot authorize a scoped token.
		digest = sha256.Sum256(append([]byte("hookstride:scoped-event-key:v1\x00"), digest[:]...))
	}
	return digest, true
}

func writeStoreError(w http.ResponseWriter, err error) {
	var pgErr *pgconn.PgError
	switch {
	case errors.Is(err, errAuthorization):
		w.Header().Set("WWW-Authenticate", "Bearer")
		writeError(w, http.StatusUnauthorized, "invalid API key")
	case errors.Is(err, errDestination):
		writeError(w, http.StatusBadRequest, "destination is unavailable")
	case errors.As(err, &pgErr) && pgErr.Code == "HSL09":
		writeJSON(w, http.StatusConflict, map[string]string{
			"detail": "This key was previously accepted by the legacy runtime.",
			"code":   "IDEMPOTENCY_KEY_CONFLICT",
		})
	case errors.Is(err, errConflict):
		writeJSON(w, http.StatusConflict, map[string]string{
			"detail": errConflict.Error(), "code": "IDEMPOTENCY_KEY_CONFLICT",
		})
	case errors.Is(err, errNotReplayable):
		writeJSON(w, http.StatusConflict, map[string]string{
			"detail": errNotReplayable.Error(), "code": "EVENT_NOT_REPLAYABLE",
		})
	case errors.Is(err, errCreditHoldBusy):
		markIntakeRejection(w, intakeHoldBusy)
		w.Header().Set("Retry-After", "1")
		writeJSON(w, http.StatusTooManyRequests, map[string]string{"code": "CREDIT_HOLD_BUSY", "detail": "No event was accepted; the credit hold buffer is temporarily busy. Retry the same event."})
	case errors.Is(err, errCreditHoldFull):
		markIntakeRejection(w, intakeHoldFull)
		w.Header().Set("Retry-After", "60")
		writeJSON(w, http.StatusTooManyRequests, map[string]string{"code": "CREDIT_HOLD_BUFFER_FULL", "detail": "No event was accepted; credit hold capacity is full. Retry after replenishing credits or capacity becomes available."})
	case errors.Is(err, errQuota):
		markIntakeRejection(w, intakeQuota)
		w.Header().Set("Retry-After", "60")
		writeJSON(w, http.StatusTooManyRequests, map[string]string{
			"detail": errQuota.Error(), "code": "EVENT_QUOTA_EXCEEDED",
		})
	case errors.Is(err, errNotFound):
		writeError(w, http.StatusNotFound, "event not found")
	case errors.As(err, &pgErr) && strings.HasPrefix(pgErr.Code, "22"):
		writeError(w, http.StatusBadRequest, "payload cannot be stored as JSON")
	default:
		markIntakeRejection(w, intakeStoreUnconfirmed)
		w.Header().Set("Retry-After", "1")
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"code": "REQUEST_UNCONFIRMED", "detail": "request could not be confirmed"})
	}
}

func writeError(w http.ResponseWriter, status int, message string) {
	writeJSON(w, status, map[string]string{"detail": message})
}

func writeJSON(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}
