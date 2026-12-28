package main

import (
	"context"
	"errors"
	"net/http"
	"regexp"
	"strings"

	"github.com/jackc/pgx/v5"
)

var scopedEventKeyPattern = regexp.MustCompile(`^whrks_[a-f0-9]{16}_[A-Za-z0-9_-]{43}$`)

func (s postgresStore) scopedEventKeyCapability(ctx context.Context, digest [32]byte, project string) (bool, error) {
	// This query uses only the existing private dashboard credential and exact
	// project. The public alias never mounts it. Missing permissions, migration,
	// rollout generation or ownership all deny rather than advertising issuance.
	var available bool
	err := s.db.QueryRow(ctx, `
		SELECT p.scoped_event_key_generation = p.config_generation
		   AND EXISTS (
		       SELECT FROM hookstride_data.managed_inbound_authority i
		       WHERE i.project_id=p.id AND i.prepared_allocation_id IS NULL
		         AND i.expires_at > statement_timestamp()
		   )
		   AND p.environment = 'production'
		   AND EXISTS (
		       SELECT FROM pg_constraint
		       WHERE conrelid='hookstride_data.api_keys'::regclass
		         AND conname='go_api_key_event_scopes_only' AND convalidated
		   )
		FROM hookstride_data.dashboard_read_keys k
		JOIN hookstride_data.projects p ON p.id = k.project_id
		WHERE k.digest = $1 AND p.id = $2::uuid AND p.active
		  AND p.config_expires_at > statement_timestamp()
		  AND p.scoped_event_key_generation IS NOT NULL
	`, digest[:], project).Scan(&available)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, errAuthorization
	}
	return available, err
}

func (a api) scopedEventKeyCapabilityView(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "private, no-store")
	digest, ok := dashboardHistoryKeyDigest(r)
	project := strings.ToLower(r.Header.Get("X-Hookstride-Project"))
	if !ok || !uuidPattern.MatchString(project) {
		writeStoreError(w, errAuthorization)
		return
	}
	available, err := a.scopedKeyCapability(r.Context(), digest, project)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"available": available, "project": project, "protocol": "whrks-v1",
	})
}

func (s postgresStore) scopedProjectKeyCapability(ctx context.Context, digest [32]byte, project string) (bool, error) {
	// This query uses only the existing private dashboard credential and exact
	// project. The public alias never mounts it. Missing permissions, migration,
	// rollout generation or ownership all deny rather than advertising issuance.
	var available bool
	err := s.db.QueryRow(ctx, `
		SELECT p.scoped_project_key_generation = p.config_generation
		   AND EXISTS (
		       SELECT FROM hookstride_data.managed_inbound_authority i
		       WHERE i.project_id=p.id AND i.prepared_allocation_id IS NULL
		         AND i.expires_at > statement_timestamp()
		   )
		   AND p.environment = 'production'
		   AND EXISTS (
		       SELECT FROM pg_constraint v2
		       JOIN pg_constraint legacy ON legacy.conrelid=v2.conrelid
		         AND legacy.conname='go_api_key_event_scopes_only' AND legacy.convalidated
		         AND pg_get_constraintdef(legacy.oid)=pg_get_constraintdef(v2.oid)
		       WHERE v2.conrelid='hookstride_data.api_keys'::regclass
		         AND v2.conname='go_api_key_project_scopes_v2' AND v2.convalidated
		   )
		FROM hookstride_data.dashboard_read_keys k
		JOIN hookstride_data.projects p ON p.id = k.project_id
		WHERE k.digest = $1 AND p.id = $2::uuid AND p.active
		  AND p.config_expires_at > statement_timestamp()
		  AND p.scoped_project_key_generation IS NOT NULL
	`, digest[:], project).Scan(&available)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, errAuthorization
	}
	return available, err
}

func (a api) scopedProjectKeyCapabilityView(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "private, no-store")
	digest, ok := dashboardHistoryKeyDigest(r)
	project := strings.ToLower(r.Header.Get("X-Hookstride-Project"))
	if !ok || !uuidPattern.MatchString(project) {
		writeStoreError(w, errAuthorization)
		return
	}
	available, err := a.scopedProjectCapability(r.Context(), digest, project)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"available": available, "project": project, "protocol": "whrks-v2",
	})
}

func (s postgresStore) scopedResourceKeyCapability(ctx context.Context, digest [32]byte, project string) (bool, error) {
	// This query uses only the existing private dashboard credential and exact
	// project. The public alias never mounts it. Missing permissions, migration,
	// rollout generation or ownership all deny rather than advertising issuance.
	var available bool
	err := s.db.QueryRow(ctx, `
		SELECT p.scoped_resource_key_generation = p.config_generation
		   AND EXISTS (
		       SELECT FROM hookstride_data.managed_inbound_authority i
		       WHERE i.project_id=p.id AND i.prepared_allocation_id IS NULL
		         AND i.expires_at > statement_timestamp()
		   )
		   AND p.environment = 'production'
		   AND EXISTS (
		       SELECT FROM pg_constraint v2
		       JOIN pg_constraint legacy ON legacy.conrelid=v2.conrelid
		         AND legacy.conname='go_api_key_event_scopes_only' AND legacy.convalidated
		         AND pg_get_constraintdef(legacy.oid)=pg_get_constraintdef(v2.oid)
		       WHERE v2.conrelid='hookstride_data.api_keys'::regclass
		         AND v2.conname='go_api_key_project_scopes_v3' AND v2.convalidated
		   )
		FROM hookstride_data.dashboard_read_keys k
		JOIN hookstride_data.projects p ON p.id = k.project_id
		WHERE k.digest = $1 AND p.id = $2::uuid AND p.active
		  AND p.config_expires_at > statement_timestamp()
		  AND p.scoped_resource_key_generation IS NOT NULL
	`, digest[:], project).Scan(&available)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, errAuthorization
	}
	return available, err
}

func (a api) scopedResourceKeyCapabilityView(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "private, no-store")
	digest, ok := dashboardHistoryKeyDigest(r)
	project := strings.ToLower(r.Header.Get("X-Hookstride-Project"))
	if !ok || !uuidPattern.MatchString(project) {
		writeStoreError(w, errAuthorization)
		return
	}
	available, err := a.scopedResourceCapability(r.Context(), digest, project)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"available": available, "project": project, "protocol": "whrks-v3",
	})
}
