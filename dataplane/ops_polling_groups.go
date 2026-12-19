package main

import (
	"context"
	_ "embed"
	"errors"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

//go:embed ops_polling_groups.sql
var opsPollingGroupsSQL string

type opsPollingGroup struct {
	ID                string  `json:"id"`
	Name              string  `json:"group"`
	Backlog           *int64  `json:"backlog"`
	BacklogLowerBound *int64  `json:"backlogLowerBound"`
	OldestSec         *int64  `json:"oldestSec"`
	Floor             string  `json:"floor"`
	Health            *string `json:"health"`
}

type opsPollingGroupPage struct {
	Version     int               `json:"contractVersion"`
	Project     string            `json:"project"`
	Destination *string           `json:"destination"`
	AsOf        time.Time         `json:"asOf"`
	Groups      []opsPollingGroup `json:"groups"`
	Next        *string           `json:"next"`
}

type opsPollingGroupReader interface {
	readOpsPollingGroups(context.Context, [32]byte, string, string, string) (opsPollingGroupPage, error)
}

func (a api) opsPollingGroups(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "private, no-store")
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	project := strings.ToLower(r.Header.Get("X-Hookstride-Project"))
	destination := strings.ToLower(r.PathValue("destination"))
	query, queryErr := url.ParseQuery(r.URL.RawQuery)
	after := strings.ToLower(query.Get("after"))
	if queryErr != nil || !uuidPattern.MatchString(destination) ||
		(len(query) != 0 && (len(query) != 1 || len(query["after"]) != 1 || !uuidPattern.MatchString(after))) {
		writeJSON(w, http.StatusBadRequest, map[string]string{"detail": "Invalid polling stream or cursor."})
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	page, err := a.opsPollingReader.readOpsPollingGroups(ctx, digest, project, destination, after)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, page)
}

func (s postgresStore) readOpsPollingGroups(
	ctx context.Context, digest [32]byte, project, destination, after string,
) (opsPollingGroupPage, error) {
	result := opsPollingGroupPage{Version: 1}
	err := s.db.QueryRow(ctx, opsPollingGroupsSQL, digest[:], project, destination, after).Scan(
		&result.Project, &result.Destination, &result.AsOf, &result.Groups, &result.Next,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		return opsPollingGroupPage{}, errAuthorization
	}
	if err != nil {
		return opsPollingGroupPage{}, err
	}
	if result.Destination == nil {
		return opsPollingGroupPage{}, errNotFound
	}
	return result, nil
}
