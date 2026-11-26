package main

import (
	"encoding/json"
	"fmt"
	"net/http"
)

const maxFanout = 25

type fanoutRequest struct {
	Endpoints  []string        `json:"endpoints"`
	Type       string          `json:"event_type"`
	Payload    json.RawMessage `json:"payload"`
	Deliveries []delivery      `json:"deliveries"`
}

func (a api) acceptFanout(w http.ResponseWriter, r *http.Request) {
	key, idempotency, ok := authorizeIntake(w, r, true)
	if !ok {
		return
	}
	var batch fanoutRequest
	if !decodeIntake(w, r, maxFanout*(maxPayload+1024), &batch) {
		return
	}
	items := batch.Deliveries
	if items != nil {
		if batch.Endpoints != nil || batch.Type != "" || batch.Payload != nil {
			writeError(w, http.StatusBadRequest, "provide deliveries or shared data")
			return
		}
	} else {
		for _, endpoint := range batch.Endpoints {
			items = append(items, delivery{Endpoint: endpoint, Type: batch.Type, Payload: batch.Payload})
		}
	}
	if len(items) < 2 || len(items) > maxFanout {
		writeError(w, http.StatusBadRequest, fmt.Sprintf("provide between 2 and %d destinations", maxFanout))
		return
	}
	accepted, status := a.commitIntake(w, r, key, acceptance{
		Scope: "fanout", Key: idempotency, Deliveries: items,
	})
	if status != 0 {
		writeJSON(w, status, map[string]any{
			"duplicate": status == http.StatusOK,
			"routed":    len(accepted),
			"events":    accepted,
		})
	}
}
