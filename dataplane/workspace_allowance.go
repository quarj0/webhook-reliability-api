package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

// This is a read-only private receipt of committed consumption, not an
// admission decision or an additional source-side accounting writer.
type workspaceAllowanceScope struct {
	project, workspace, allocation, target, handoff, scopeHash string
	epoch                                                      int64
}

type workspaceAllowanceReceipt struct {
	Project    string    `json:"project"`
	Workspace  string    `json:"workspace"`
	Allocation string    `json:"allocation"`
	Target     string    `json:"target"`
	Handoff    string    `json:"handoff"`
	Epoch      int64     `json:"epoch"`
	Allocated  int64     `json:"allocated"`
	Consumed   int64     `json:"consumed"`
	Month      string    `json:"month"`
	ExpiresAt  time.Time `json:"expires_at"`
	ObservedAt time.Time `json:"observed_at"`
	ScopeHash  string    `json:"scope_hash"`
}

type workspaceAllowanceReader interface {
	workspaceAllowance(context.Context, [32]byte, workspaceAllowanceScope) (workspaceAllowanceReceipt, error)
}

func (a api) workspaceAllowance(w http.ResponseWriter, r *http.Request) {
	if len(r.Header.Values("Authorization")) != 1 || len(r.Header.Values("X-Hookstride-Project")) != 1 {
		writeStoreError(w, errAuthorization)
		return
	}
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	params, err := url.ParseQuery(r.URL.RawQuery)
	for _, key := range []string{"workspace", "allocation", "target", "handoff", "epoch", "scope_hash"} {
		if len(params[key]) != 1 {
			err = errors.New("invalid allowance scope")
		}
	}
	scope := workspaceAllowanceScope{
		project:   strings.ToLower(r.Header.Get("X-Hookstride-Project")),
		workspace: params.Get("workspace"), allocation: params.Get("allocation"),
		target: params.Get("target"), handoff: params.Get("handoff"), scopeHash: params.Get("scope_hash"),
	}
	epoch, epochErr := strconv.ParseInt(params.Get("epoch"), 10, 64)
	scope.epoch = epoch
	hash, hashErr := hex.DecodeString(scope.scopeHash)
	if err != nil || epochErr != nil || len(params) != 6 || scope.epoch <= 0 || hashErr != nil || len(hash) != 32 ||
		!uuidPattern.MatchString(scope.workspace) || !uuidPattern.MatchString(scope.allocation) ||
		!uuidPattern.MatchString(scope.target) || !uuidPattern.MatchString(scope.handoff) {
		writeError(w, http.StatusBadRequest, "invalid allowance scope")
		return
	}
	reader, ok := a.reads.(workspaceAllowanceReader)
	if !ok {
		writeError(w, http.StatusServiceUnavailable, "allowance observation unavailable")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	receipt, err := reader.workspaceAllowance(ctx, digest, scope)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, receipt)
}

// All scope checks, grant identity and indexed monthly counters are read in
// one statement snapshot. LIMIT bounds even a corrupt, oversized grant scope.
const workspaceAllowanceSQL = `
WITH scope AS MATERIALIZED (
 SELECT p.id project, b.workspace_id workspace, g.allocation_id allocation,
        g.allocation_epoch epoch, g.allocated, g.consumed, g.month, g.expires_at,
        p.delivery_authority_handoff_epoch handoff, a.id target
 FROM hookstride_data.dashboard_read_keys k
 JOIN hookstride_data.projects p ON p.id=k.project_id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
 JOIN hookstride_data.workspace_intake_grants g ON
   (g.workspace_id,g.allocation_id,g.allocation_epoch)=(b.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
 JOIN hookstride_data.workspace_intake_grant_projects gp ON
   (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
 CROSS JOIN hookstride_data.workspace_escrow_authority a
 WHERE k.digest=$1 AND p.id=$2::uuid AND b.workspace_id=$3::uuid
  AND g.allocation_id=$4::uuid AND g.allocation_epoch=$5
  AND a.singleton AND a.id=$6::uuid AND p.delivery_authority_handoff_epoch=$7::uuid
  AND p.active AND p.environment='production' AND p.delivery_authority_epoch>0
  AND isfinite(p.config_expires_at) AND p.config_expires_at>statement_timestamp()
  AND g.month=date_trunc('month',statement_timestamp() AT TIME ZONE 'UTC')::date
  AND g.sealed_at IS NULL AND isfinite(g.expires_at) AND g.expires_at>statement_timestamp()
  AND (SELECT count(*) FROM hookstride_data.scoped_history_keys h WHERE h.digest=$1)=1
), members AS MATERIALIZED (
 SELECT gp.project_id::text project_id, coalesce(u.accepted,0) accepted,
        (p.environment='production' AND b.workspace_id=s.workspace) AS bound
 FROM scope s JOIN hookstride_data.workspace_intake_grant_projects gp ON gp.allocation_id=s.allocation
 JOIN hookstride_data.projects p ON p.id=gp.project_id
 LEFT JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
 LEFT JOIN hookstride_data.monthly_usage u ON (u.project_id,u.month)=(gp.project_id,s.month)
 ORDER BY gp.project_id LIMIT 201
), totals AS (
 SELECT array_agg(project_id ORDER BY project_id) ids,
        coalesce(sum(accepted),0) consumed, count(*) n,
        bool_and(coalesce(bound,false)) bound FROM members
)
SELECT s.project::text,s.workspace::text,s.allocation::text,s.target::text,s.handoff::text,
       s.epoch,s.allocated,s.consumed,s.month::text,s.expires_at,statement_timestamp(),t.ids
FROM scope s CROSS JOIN totals t
WHERE t.n BETWEEN 1 AND 200 AND t.bound AND t.consumed=s.consumed
`

func (s postgresStore) workspaceAllowance(ctx context.Context, digest [32]byte, scope workspaceAllowanceScope) (workspaceAllowanceReceipt, error) {
	result := workspaceAllowanceReceipt{}
	var ids []string
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{AccessMode: pgx.ReadOnly})
	if err != nil {
		return result, err
	}
	defer func() {
		cleanup, cancel := context.WithTimeout(context.Background(), time.Second)
		defer cancel()
		_ = tx.Rollback(cleanup)
	}()
	err = tx.QueryRow(ctx, workspaceAllowanceSQL, digest[:], scope.project, scope.workspace, scope.allocation,
		scope.epoch, scope.target, scope.handoff).Scan(&result.Project, &result.Workspace, &result.Allocation,
		&result.Target, &result.Handoff, &result.Epoch, &result.Allocated, &result.Consumed,
		&result.Month, &result.ExpiresAt, &result.ObservedAt, &ids)
	if errors.Is(err, pgx.ErrNoRows) {
		return workspaceAllowanceReceipt{}, errAuthorization
	}
	if err != nil {
		return workspaceAllowanceReceipt{}, err
	}
	sum := sha256.Sum256([]byte(strings.Join(ids, "\n")))
	result.ScopeHash = hex.EncodeToString(sum[:])
	if result.ScopeHash != scope.scopeHash || result.Consumed < 0 || result.Consumed > result.Allocated {
		return workspaceAllowanceReceipt{}, errAuthorization
	}
	if err = tx.Commit(ctx); err != nil {
		return workspaceAllowanceReceipt{}, err
	}
	return result, nil
}
