package main

import "net/http"

// The dashboard control plane is a separate capability audience. Never mount
// these handlers through projectRoute, which creates customer-facing aliases.
const privateHistoryV2Base = "/internal/v2/history/"
const privateHistoryV2Marker = "X-Hookstride-Private-History-V2"

func privateHistoryV2(handler http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		// Mark implemented routes even on authorization denial or a missing
		// record; callers must never mistake those for an old runtime.
		w.Header().Set(privateHistoryV2Marker, "1")
		w.Header().Set("Cache-Control", "private, no-store")
		if _, ok := dashboardHistoryKeyDigest(r); !ok {
			writeStoreError(w, errAuthorization)
			return
		}
		handler(w, r)
	}
}

func (a api) registerPrivateHistoryV2(mux *http.ServeMux) {
	register := func(path string, concurrency int, handler http.HandlerFunc) {
		mux.HandleFunc("GET "+privateHistoryV2Base+path, privateHistoryV2(bounded(make(chan struct{}, concurrency), handler)))
	}
	register("events/{$}", 2, a.listEvents)
	register("events/{id}/{$}", 32, a.lookup)
	register("events/export/{$}", 1, a.exportHistory)
	register("stats/{$}", 1, a.eventStats)
	register("delivery-metrics/{$}", 2, a.deliveryMetrics)
	register("delivery-throughput/{$}", 2, a.deliveryThroughput)
	register("delivery-history-revision/{$}", 8, a.deliveryHistoryRevision)
	register("delivery-security/{$}", 2, a.deliverySecurityPosture)
	register("destinations/observability/{$}", 2, a.destinationObservability)
	register("destinations/{id}/health/{$}", 2, a.destinationHealth)
	register("recovery-notices/{$}", 2, a.recoveryNoticeHistory)
	register("inbound-sources/{id}/state/{$}", 2, a.sourceState)
	if a.inboundVolumeReader != nil {
		register("inbound-source-volume/{$}", 1, a.inboundVolume)
	}
}
