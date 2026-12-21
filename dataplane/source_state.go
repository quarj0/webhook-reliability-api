package main

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

type sourceStateSnapshot struct {
	Project    string     `json:"project"`
	Source     string     `json:"source"`
	Revision   *time.Time `json:"revision"`
	Published  bool       `json:"published"`
	Paused     bool       `json:"paused"`
	HasHistory bool       `json:"has_history"`
}

type sourceStateStore interface {
	sourceState(context.Context, [32]byte, string, string, string, bool) (sourceStateSnapshot, error)
}

func (a api) sourceState(w http.ResponseWriter, r *http.Request) {
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	id := strings.ToLower(r.PathValue("id"))
	project := strings.ToLower(r.Header.Get("X-Hookstride-Project"))
	if !uuidPattern.MatchString(id) || !uuidPattern.MatchString(project) || len(r.URL.Query()) != 0 {
		writeError(w, http.StatusBadRequest, "invalid source identity")
		return
	}
	if a.sourceStateReader == nil || a.managedSources == nil || !a.publicManagedIngress {
		writeError(w, http.StatusServiceUnavailable, "managed source state unavailable")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	result, err := a.sourceStateReader.sourceState(ctx, digest, id, project, a.managedSources.project, a.managedSources.commissioned)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, result)
}

func (s postgresStore) sourceState(ctx context.Context, digest [32]byte, id, project, pilot string, fleet bool) (sourceStateSnapshot, error) {
	result := sourceStateSnapshot{Source: id}
	// The observation is scoped to the dashboard credential's project, not
	// caller-selected metadata. Empty, expired rows acknowledge a specific
	// pause revision. Missing or legacy rows are not pause confirmations.
	err := s.db.QueryRow(ctx, `
	    SELECT p.id::text,c.control_revision,
	           coalesce(octet_length(c.config)>0 AND c.expires_at>statement_timestamp()
	             AND (NOT $5 OR (a.prepared_allocation_id IS NULL AND a.expires_at>statement_timestamp())),false),
	           coalesce(octet_length(c.config)=0 AND c.expires_at<=statement_timestamp(),false),
	           EXISTS(SELECT 1 FROM hookstride_data.inbound_receipts r WHERE r.project_id=p.id AND r.source_id=$2::uuid)
	           OR EXISTS(SELECT 1 FROM hookstride_data.events e WHERE e.project_id=p.id AND e.source_id=$2::uuid)
	    FROM hookstride_data.dashboard_read_keys k
	    JOIN hookstride_data.projects p ON p.id=k.project_id
	    LEFT JOIN hookstride_data.inbound_source_configs c ON c.project_id=p.id AND c.id=$2::uuid
	    LEFT JOIN hookstride_data.managed_inbound_authority a ON a.project_id=p.id
	    WHERE k.digest=$1 AND p.id=$3::uuid AND p.active AND p.environment='production'
	      AND p.config_expires_at>statement_timestamp()
	      AND ($5 OR p.id::text=$4)`, digest[:], id, project, pilot, fleet).Scan(
		&result.Project, &result.Revision, &result.Published, &result.Paused, &result.HasHistory)
	if errors.Is(err, pgx.ErrNoRows) {
		return sourceStateSnapshot{}, errAuthorization
	}
	if err != nil {
		return sourceStateSnapshot{}, err
	}
	return result, nil
}
