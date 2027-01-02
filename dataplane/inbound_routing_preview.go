package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
)

// This private read path evaluates the normalized sample against the same
// published routes as ingress. It never authenticates or accepts an event.
func (a api) inboundRoutingPreview(w http.ResponseWriter, r *http.Request) {
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	project := strings.ToLower(r.Header.Get("X-Hookstride-Project"))
	if err := a.previewAuthorization(r.Context(), digest, project); err != nil {
		writeStoreError(w, err)
		return
	}
	id := strings.ToLower(r.PathValue("source"))
	if !uuidPattern.MatchString(id) {
		http.NotFound(w, r)
		return
	}
	source, found, err := a.managedSources.getForProject(r.Context(), id, project)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	if !found || source.Project != project {
		http.NotFound(w, r)
		return
	}
	var input struct {
		EventType string          `json:"event_type"`
		Payload   json.RawMessage `json:"payload"`
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 24<<10))
	decoder.DisallowUnknownFields()
	err = decodeOne(decoder, &input)
	var tooLarge *http.MaxBytesError
	if errors.As(err, &tooLarge) {
		writeError(w, 413, "preview request exceeds 24 KiB")
		return
	}
	var payload map[string]json.RawMessage
	var tree any
	treeDecoder := json.NewDecoder(bytes.NewReader(input.Payload))
	treeDecoder.UseNumber()
	nodes := 0
	if err != nil || len(input.Payload) > 16<<10 ||
		json.Unmarshal(input.Payload, &payload) != nil || payload == nil ||
		decodeOne(treeDecoder, &tree) != nil || !boundedPreviewTree(tree, 0, &nodes) {
		writeError(w, 400, "invalid or oversized preview input")
		return
	}
	if _, err := storedJSONBytes(tree, len(input.Payload)); err != nil {
		writeError(w, 400, "invalid or oversized preview input")
		return
	}
	result, err := routeInboundMessage(source, inboundMessage{Type: input.EventType, Body: input.Payload}, payload)
	if err != nil {
		writeError(w, 400, "invalid routing sample")
		return
	}
	if result.Destinations == nil {
		result.Destinations = []string{}
	}
	writeJSON(w, 200, map[string]any{
		"project": project, "source": id, "destination_ids": result.Destinations,
		"preview_only": true, "basis": "published",
	})
}
