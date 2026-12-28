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

// The supplied handler is already bounded by the original operation's
// shared capacity, including legacy/private/public aliases.
func registerPrivateHistoryV2(mux *http.ServeMux, path string, handler http.HandlerFunc) {
	mux.HandleFunc("GET "+privateHistoryV2Base+path, privateHistoryV2(handler))
}
