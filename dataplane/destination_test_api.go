package main

import (
	"encoding/json"
	"net/http"
	"strings"
)

func (a api) sendScopedDestinationTest(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	digest, key, ok := authorizeIntake(w, r, true)
	if !ok {
		return
	}
	destination := strings.ToLower(r.PathValue("id"))
	if !uuidPattern.MatchString(destination) || r.ContentLength != 0 {
		writeError(w, http.StatusBadRequest, "Provide a destination UUID and no request body")
		return
	}
	accepted, status := a.commitIntake(w, r, digest, acceptance{
		Scope:           "destination-test:" + destination,
		Key:             key,
		DestinationTest: true,
		Deliveries: []delivery{{
			Endpoint: destination,
			Type:     "webhook.test",
			Payload:  json.RawMessage(`{"source":"destination_test"}`),
		}},
	})
	if status == 0 {
		return
	}
	if len(accepted) != 1 {
		writeError(w, http.StatusServiceUnavailable, "test delivery could not be confirmed")
		return
	}
	writeJSON(w, http.StatusAccepted, map[string]string{"id": accepted[0].ID})
}
