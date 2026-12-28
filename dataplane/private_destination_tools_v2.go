package main

import "net/http"

const privateDestinationToolsV2Base = "/internal/v2/destination-tools/"
const privateDestinationToolsV2Marker = "X-Hookstride-Private-Destination-Tools-V2"

// The preview and probe use different credentials and runtimes. This helper
// only marks the separately mounted private route; auth and concurrency stay
// with the existing exact handler and are never shared with project API keys.
func privateDestinationToolsV2(handler http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set(privateDestinationToolsV2Marker, "1")
		w.Header().Set("Cache-Control", "private, no-store")
		handler(w, r)
	}
}
