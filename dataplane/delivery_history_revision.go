package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

type deliveryHistoryRevision struct {
	Project  string `json:"project"`
	Revision string `json:"revision"`
}

type deliveryHistoryRevisionReader interface {
	deliveryHistoryRevision(context.Context, [32]byte, string) (deliveryHistoryRevision, error)
}

func (a api) deliveryHistoryRevision(w http.ResponseWriter, r *http.Request) {
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	project := strings.ToLower(r.Header.Get("X-Hookstride-Project"))
	if !uuidPattern.MatchString(project) || len(r.URL.Query()) != 0 {
		writeError(w, http.StatusBadRequest, "invalid history revision request")
		return
	}
	reader, ok := a.reads.(deliveryHistoryRevisionReader)
	if !ok {
		writeError(w, http.StatusServiceUnavailable, "delivery history revision unavailable")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	result, err := reader.deliveryHistoryRevision(ctx, digest, project)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	w.Header().Set("Cache-Control", "private, no-store")
	writeJSON(w, http.StatusOK, result)
}

type historyRevisionQueryer interface {
	QueryRow(context.Context, string, ...any) pgx.Row
}

func (s postgresStore) deliveryHistoryRevision(ctx context.Context, digest [32]byte, project string) (deliveryHistoryRevision, error) {
	return readDeliveryHistoryRevision(ctx, s.db, digest, project)
}

func readDeliveryHistoryRevision(ctx context.Context, db historyRevisionQueryer, digest [32]byte, project string) (deliveryHistoryRevision, error) {
	var revision string
	result := deliveryHistoryRevision{}
	// Authorize and read at most 64 indexed counters in one snapshot. Never
	// expose database revision counts to the dashboard.
	err := db.QueryRow(ctx, `
        SELECT p.id::text, coalesce((SELECT sum(r.revision) FROM hookstride_data.delivery_history_revisions r
            WHERE r.project_id=p.id),0)::text
        FROM hookstride_data.dashboard_read_keys k
        JOIN hookstride_data.projects p ON p.id=k.project_id
        WHERE k.digest=$1 AND p.id=$2::uuid AND p.active AND p.environment='production'
          AND (p.config_expires_at IS NULL OR p.config_expires_at>statement_timestamp())`,
		digest[:], project).Scan(&result.Project, &revision)
	if errors.Is(err, pgx.ErrNoRows) {
		return deliveryHistoryRevision{}, errAuthorization
	}
	if err != nil {
		return deliveryHistoryRevision{}, err
	}
	opaque := hmac.New(sha256.New, digest[:])
	fmt.Fprintf(opaque, "hookstride-delivery-history-v1:%s:%s", project, revision)
	result.Revision = hex.EncodeToString(opaque.Sum(nil))
	return result, nil
}
