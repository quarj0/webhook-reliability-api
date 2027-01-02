package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

type observationReader interface {
	dashboardObservation(context.Context, [32]byte, string, string, []string, bool) (json.RawMessage, error)
}

var errObservationProfileUnavailable = errors.New("optional observation profile unavailable")

func (a api) observationRoute(kind string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		digest, project, ok := dashboardV3Identity(r)
		if !ok {
			writeStoreError(w, errAuthorization)
			return
		}
		q, err := url.ParseQuery(r.URL.RawQuery)
		args, recovery, valid := observationParams(kind, q)
		if kind == "source-state" {
			id := r.PathValue("id")
			valid = len(q) == 0 && uuidPattern.MatchString(id) && id == strings.ToLower(id)
			args = []string{id}
		}
		if err != nil || !valid {
			writeError(w, 400, "invalid observation filters")
			return
		}
		reader, installed := a.dashboardV3.(observationReader)
		data, err := json.RawMessage(nil), errObservationProfileUnavailable
		if installed {
			data, err = reader.dashboardObservation(r.Context(), digest, project, kind, args, recovery)
		}
		if kind == "delivery-history-revision" && errors.Is(err, errObservationProfileUnavailable) && a.reads != nil {
			data, err = a.recentDeliveryRevision(r.Context(), digest, project)
		}
		if err != nil {
			writeStoreError(w, err)
			return
		}
		var scope struct {
			Project string `json:"project"`
			Source  string `json:"source"`
		}
		if json.Unmarshal(data, &scope) != nil || scope.Project != project || (kind == "source-state" && scope.Source != args[0]) {
			writeStoreError(w, errAuthorization)
			return
		}
		w.Header().Set("Cache-Control", "private, no-store")
		writeJSON(w, 200, data)
	}
}

func observationParams(kind string, q url.Values) ([]string, bool, bool) {
	switch kind {
	case "delivery-history-revision":
		return nil, false, len(q) == 0
	case "delivery-throughput":
		window := q.Get("window")
		days, err := strconv.Atoi(strings.TrimSuffix(window, "d"))
		valid := window == "1h" || window == "24h" || (err == nil && days >= 7 && days <= 360 && window == strconv.Itoa(days)+"d")
		return []string{window}, false, valid && len(q) == 1 && len(q["window"]) == 1
	case "destinations/observability":
		ids := q["destination"]
		recovery := q.Get("recovery")
		if len(q) != 2 || len(q["recovery"]) != 1 || (recovery != "0" && recovery != "1") || len(ids) < 1 || len(ids) > 50 {
			return nil, false, false
		}
		seen := map[string]bool{}
		for _, id := range ids {
			if !uuidPattern.MatchString(id) || id != strings.ToLower(id) || seen[id] {
				return nil, false, false
			}
			seen[id] = true
		}
		return ids, recovery == "1", true
	}
	return nil, false, false
}

func (s postgresStore) dashboardObservation(ctx context.Context, digest [32]byte, project, kind string, args []string, recovery bool) (json.RawMessage, error) {
	return s.dashboardV3Read(ctx, digest, project, 2*time.Second, func(ctx context.Context, tx pgx.Tx) (json.RawMessage, int, json.RawMessage, error) {
		if kind == "delivery-history-revision" {
			var installed bool
			const observation = "hookstride_data.api_observation_v3(bytea,uuid,text,text[],boolean)"
			if err := tx.QueryRow(ctx, "SELECT COALESCE(has_function_privilege(to_regprocedure($1), 'EXECUTE'), false)", observation).Scan(&installed); err != nil {
				return nil, 0, nil, err
			}
			if !installed {
				return nil, 0, nil, errObservationProfileUnavailable
			}
		}
		var data, authority json.RawMessage
		var retention int
		err := tx.QueryRow(ctx, `SELECT body,days,receipt FROM hookstride_data.api_observation_v3($1,$2::uuid,$3,$4::text[],$5)`, digest[:], project, kind, args, recovery).Scan(&data, &retention, &authority)
		if err != nil {
			return nil, 0, nil, err
		}
		if recovery && (retention <= 0 || len(authority) == 0) {
			return nil, 0, nil, errAuthorization
		}
		return data, retention, authority, nil
	})
}
