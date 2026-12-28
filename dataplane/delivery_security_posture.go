package main

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

type deliverySecurityPosture struct {
	Project             string     `json:"project"`
	Environment         string     `json:"environment"`
	RuntimeVerification string     `json:"runtime_verification"`
	ObservedAt          *time.Time `json:"observed_at"`
}

type deliverySecurityReader interface {
	deliverySecurityPosture(context.Context, [32]byte, string, string) (deliverySecurityPosture, error)
}

func (a api) deliverySecurityPosture(w http.ResponseWriter, r *http.Request) {
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	project := strings.ToLower(r.Header.Get("X-Hookstride-Project"))
	params := r.URL.Query()
	handoff := strings.ToLower(params.Get("handoff"))
	if len(params) != 1 || len(params["handoff"]) != 1 || !uuidPattern.MatchString(project) || !uuidPattern.MatchString(handoff) || handoff == "00000000-0000-0000-0000-000000000000" {
		writeError(w, http.StatusBadRequest, "invalid posture scope")
		return
	}
	reader, ok := a.reads.(deliverySecurityReader)
	if !ok {
		writeError(w, http.StatusServiceUnavailable, "delivery posture unavailable")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	result, err := reader.deliverySecurityPosture(ctx, digest, project, handoff)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, result)
}

func (s postgresStore) deliverySecurityPosture(ctx context.Context, digest [32]byte, project, handoff string) (deliverySecurityPosture, error) {
	var result deliverySecurityPosture
	// Same snapshot authorizes the exact current production project and searches
	// only indexed scope-bound recent receipts from its current authority.
	err := s.db.QueryRow(ctx, `SELECT p.id::text,p.environment,receipt.security_observed_at
  FROM hookstride_data.dashboard_read_keys k JOIN hookstride_data.projects p ON p.id=k.project_id
  LEFT JOIN LATERAL (
   SELECT a.security_observed_at FROM hookstride_data.delivery_attempts a
   WHERE a.security_project_id=p.id AND a.security_policy_version=1
     AND a.security_authority_epoch=p.delivery_authority_epoch
     AND a.security_authority_login=p.delivery_authority_login
     AND a.security_handoff_epoch=p.delivery_authority_handoff_epoch
     AND a.security_observed_at BETWEEN statement_timestamp()-interval '15 minutes' AND statement_timestamp()
   ORDER BY a.security_observed_at DESC LIMIT 1
  ) receipt ON TRUE
  WHERE k.digest=$1 AND p.id=$2::uuid AND p.active AND p.environment='production'
    AND p.config_expires_at>statement_timestamp()
    AND p.delivery_authority_epoch>0 AND p.delivery_authority_login IS NOT NULL
    AND p.delivery_authority_handoff_epoch=$3::uuid`, digest[:], project, handoff).Scan(&result.Project, &result.Environment, &result.ObservedAt)
	if errors.Is(err, pgx.ErrNoRows) {
		return deliverySecurityPosture{}, errAuthorization
	}
	if err != nil {
		return deliverySecurityPosture{}, err
	}
	result.RuntimeVerification = "not_attested"
	if result.ObservedAt != nil {
		value := result.ObservedAt.UTC()
		result.ObservedAt = &value
		result.RuntimeVerification = "recent_worker_observation"
	}
	return result, nil
}
