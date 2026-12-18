package main

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestEventExportFiltersAndScopesRecords(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 10)
	other := seedTenant(t, ctx, pool, 10)
	ownerID := seedDelivery(t, ctx, store, owner)
	seedDelivery(t, ctx, store, other)
	token := "whdr_" + strings.Repeat("ab", 32)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys (project_id, digest)
VALUES ($1::uuid, $2)`, owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	handler := api{reads: store}.routes()
	request := func(query, key, project string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodGet, "/api/v1/events/export/?"+query, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("X-Hookstride-Project", project)
		response := httptest.NewRecorder()
		handler.ServeHTTP(response, req)
		return response
	}
	if got := request("export_type=csv", owner.key, owner.project).Code; got != http.StatusUnauthorized {
		t.Fatalf("API key was allowed to export: status %d", got)
	}
	if got := request("export_type=json", token, other.project).Code; got != http.StatusUnauthorized {
		t.Fatalf("dashboard token was allowed to export another project: status %d", got)
	}

	export := func(t *testing.T, query string) eventExport {
		t.Helper()
		response := request(query, token, owner.project)
		var data eventExport
		if response.Code != http.StatusOK || json.Unmarshal(response.Body.Bytes(), &data) != nil {
			t.Fatalf("export returned %d: %s", response.Code, response.Body)
		}
		return data
	}

	for _, format := range []string{"csv", "json"} {
		t.Run(format, func(t *testing.T) {
			data := export(t, "export_type="+format+"&event_type=booking.confirmed")
			if data.Truncated || len(data.Results) != 1 {
				t.Fatalf("unexpected results count %d, truncated %v", len(data.Results), data.Truncated)
			}
			var record struct {
				ID       string          `json:"id"`
				Payload  json.RawMessage `json:"payload"`
				Attempts json.RawMessage `json:"attempts"`
			}
			if err := json.Unmarshal(data.Results[0], &record); err != nil {
				t.Fatal(err)
			}
			if record.ID != ownerID || (record.Payload != nil) != (format == "json") ||
				(record.Attempts != nil) != (format == "json") {
				t.Fatalf("unexpected %s record: %s", format, data.Results[0])
			}
		})
	}
	if data := export(t, "export_type=json&event_type=missing"); len(data.Results) != 0 || data.Truncated {
		t.Fatalf("unmatched filter returned %+v", data)
	}
	if _, err := pool.Exec(ctx, `
INSERT INTO hookstride_data.events (project_id, destination_id, event_type, payload)
SELECT $1::uuid, $2::uuid, 'booking.confirmed', '{}'::jsonb FROM generate_series(1, 200)`,
		owner.project, owner.endpoints[0]); err != nil {
		t.Fatal(err)
	}
	if data := export(t, "export_type=json&limit=1&offset=1000"); len(data.Results) != 200 || !data.Truncated {
		t.Fatalf("capped JSON export returned %d results, truncated %v", len(data.Results), data.Truncated)
	}
	if data := export(t, "export_type=csv"); len(data.Results) != 201 || data.Truncated {
		t.Fatalf("summary export returned %d results, truncated %v", len(data.Results), data.Truncated)
	}
}

func TestEventExportAccountsForEncodedBytes(t *testing.T) {
	result := eventExport{Results: make([]json.RawMessage, 0)}
	budget := 32
	record := json.RawMessage(`{"payload":"` + strings.Repeat("<", 4) + `"}`)
	if more, err := appendExportRecord(&result, &budget, record); err != nil || more {
		t.Fatalf("record exceeded the encoded budget: more=%v err=%v", more, err)
	}
	if !result.Truncated || len(result.Results) != 0 || budget != 32 {
		t.Fatalf("unexpected truncation result: %+v, remaining budget %d", result, budget)
	}
}
