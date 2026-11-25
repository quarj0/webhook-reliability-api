package main

import (
	"net/http"
	"strings"
)

func (a api) acceptSingle(w http.ResponseWriter, r *http.Request) {
	key, idempotency, ok := authorizeIntake(w, r, false)
	if !ok {
		return
	}
	var item delivery
	if !decodeIntake(w, r, maxPayload+1024, &item) {
		return
	}
	accepted, status := a.commitIntake(w, r, key, strings.ToLower(item.Endpoint), idempotency, []delivery{item})
	if status != 0 {
		writeJSON(w, status, accepted[0])
	}
}
