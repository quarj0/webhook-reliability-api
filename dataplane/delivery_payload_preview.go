package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

const previewEventID = "00000000-0000-4000-8000-000000000001"

var previewCreatedAt = time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)

type payloadPreviewRequest struct {
	deliveryPayloadContract
	EventType string          `json:"event_type"`
	Payload   json.RawMessage `json:"payload"`
}

func (s postgresStore) authorizeDeliveryPreview(ctx context.Context, digest [32]byte, project string) error {
	var allowed bool
	query := `
		SELECT true FROM hookstride_data.dashboard_read_keys k
		JOIN hookstride_data.projects p ON p.id = k.project_id
		WHERE k.digest = $1 AND p.id = $2::uuid AND p.active AND p.environment = 'production'
		  AND (SELECT count(*) FROM hookstride_data.scoped_history_keys WHERE digest = $1) = 1
		  AND p.config_expires_at > statement_timestamp()`
	if s.productionAPI() {
		query = `SELECT true WHERE hookstride_data.api_delivery_preview($1,$2::text::uuid)`
	}
	err := s.db.QueryRow(ctx, query, digest[:], project).Scan(&allowed)
	if errors.Is(err, pgx.ErrNoRows) {
		return errAuthorization
	}
	return err
}

func boundedPreviewTree(value any, depth int, nodes *int) bool {
	*nodes += 1
	if depth > 24 || *nodes > 4096 {
		return false
	}
	switch v := value.(type) {
	case []any:
		for _, child := range v {
			if !boundedPreviewTree(child, depth+1, nodes) {
				return false
			}
		}
	case map[string]any:
		for _, child := range v {
			if !boundedPreviewTree(child, depth+1, nodes) {
				return false
			}
		}
	}
	return true
}

func (a api) deliveryPayloadPreview(w http.ResponseWriter, r *http.Request) {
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
	if r.Method == http.MethodGet {
		writeJSON(w, 200, map[string]bool{"available": true})
		return
	}
	input := payloadPreviewRequest{}
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 24<<10))
	dec.DisallowUnknownFields()
	err := decodeOne(dec, &input)
	var size *http.MaxBytesError
	if errors.As(err, &size) {
		writeError(w, 413, "preview request exceeds 24 KiB")
		return
	}
	var payload any
	payloadDecoder := json.NewDecoder(bytes.NewReader(input.Payload))
	payloadDecoder.UseNumber()
	nodes := 0
	if err != nil || !input.valid() || input.FieldMap == nil || len(input.Payload) > 16<<10 ||
		len(input.EventType) < 1 || len(input.EventType) > 160 ||
		strings.ContainsFunc(input.EventType, func(r rune) bool { return r < 32 || r > 126 }) ||
		decodeOne(payloadDecoder, &payload) != nil || !boundedPreviewTree(payload, 0, &nodes) {
		writeError(w, 400, "invalid or oversized preview input")
		return
	}
	job := deliveryJob{id: previewEventID, createdAt: previewCreatedAt, eventType: input.EventType, payload: input.Payload}
	body, err := renderDeliveryPayload(job, input.deliveryPayloadContract)
	if err != nil || len(body) > 64<<10 {
		writeError(w, 400, "invalid or oversized preview output")
		return
	}
	writeJSON(w, 200, map[string]any{
		"body": string(body), "bytes": len(body), "payload_format": input.Format,
		"sample_event_id": previewEventID, "sample_created_at": deliveryContractTime(previewCreatedAt),
	})
}
