package main

import (
	"context"
	"encoding/hex"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

type receiverDispositionSnapshot struct {
	Project           string `json:"project"`
	Destination       string `json:"destination"`
	Event             string `json:"event"`
	Generation        int64  `json:"receiver_generation"`
	MatchesConfigured bool   `json:"matches_configured_receiver"`
	Active            bool   `json:"destination_active"`
	LiveLease         bool   `json:"live_lease"`
	WireContract      bool   `json:"wire_contract_proven"`
}

type receiverDispositionReader interface {
	readReceiverDisposition(context.Context, [32]byte, string, string, []byte) (receiverDispositionSnapshot, error)
}

func (a api) receiverDispositionView(w http.ResponseWriter, r *http.Request) {
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	destination, event := strings.ToLower(r.PathValue("id")), strings.ToLower(r.PathValue("event"))
	marker := r.Header.Get("X-Hookstride-Configured-Receiver")
	if !uuidPattern.MatchString(destination) || !uuidPattern.MatchString(event) || len(marker) != 64 {
		writeError(w, http.StatusBadRequest, "Invalid held event or receiver identity")
		return
	}
	expected, err := hex.DecodeString(marker)
	if err != nil {
		writeError(w, http.StatusBadRequest, "Invalid receiver identity")
		return
	}
	reader, ok := a.destinationHealthReader.(receiverDispositionReader)
	if !ok {
		writeError(w, http.StatusServiceUnavailable, "Held-delivery authority unavailable")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	result, err := reader.readReceiverDisposition(ctx, digest, destination, event, expected)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, result)
}

func (s postgresStore) readReceiverDisposition(ctx context.Context, digest [32]byte, destination, event string, expected []byte) (receiverDispositionSnapshot, error) {
	var snapshot receiverDispositionSnapshot
	err := s.db.QueryRow(ctx, `
		SELECT p.id::text,d.id::text,e.id::text,d.retry_receiver_generation,
		       COALESCE(d.retry_receiver_sha256=$4::bytea,false),d.active,
		       o.lease_token IS NOT NULL AND o.available_at>clock_timestamp(),
		       coalesce(jsonb_typeof(o.payload_contract_snapshot)='object'
		           AND o.payload_contract_snapshot ? 'contract'
		           AND o.payload_contract_snapshot ? 'auth_mode',false)
		FROM hookstride_data.dashboard_read_keys k
		JOIN hookstride_data.projects p ON p.id=k.project_id
		JOIN hookstride_data.destinations d ON d.project_id=p.id
		JOIN hookstride_data.events e ON (e.project_id,e.destination_id)=(d.project_id,d.id)
		JOIN hookstride_data.delivery_outbox o
		  ON (o.event_id,o.scope_project,o.scope_destination)=(e.id,e.project_id,e.destination_id)
		WHERE k.digest=$1 AND d.id=$2::uuid AND e.id=$3::uuid
		  AND d.transport='http' AND p.environment='production' AND p.active
		  AND p.config_expires_at>clock_timestamp() AND p.delivery_authority_handoff_epoch IS NOT NULL
		  AND e.status IN ('pending','delivering') AND e.dispatch_block_reason='receiver_identity_changed'
		  AND e.retry_snapshot IS NOT NULL AND e.retry_receiver_sha256 IS NOT NULL
		  AND d.retry_receiver_generation>0
		  AND (coalesce(e.disposition_receiver_sha256,e.retry_receiver_sha256) IS DISTINCT FROM d.retry_receiver_sha256
		       OR (coalesce(e.disposition_receiver_generation,e.retry_receiver_generation,0)>0
		           AND coalesce(e.disposition_receiver_generation,e.retry_receiver_generation)<>d.retry_receiver_generation))
	`, digest[:], destination, event, expected).Scan(&snapshot.Project, &snapshot.Destination, &snapshot.Event,
		&snapshot.Generation, &snapshot.MatchesConfigured, &snapshot.Active, &snapshot.LiveLease, &snapshot.WireContract)
	if errors.Is(err, pgx.ErrNoRows) {
		return receiverDispositionSnapshot{}, errNotFound
	}
	return snapshot, err
}
