package main

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"
)

func TestInboundSourceVolume(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 20)
	peer := seedTenant(t, ctx, pool, 20)
	token := "whdr_" + strings.Repeat("a", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys
		(project_id,digest) VALUES($1,$2)`, owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.inbound_volume_epoch
		SET started_at=statement_timestamp()-interval '48 hours'`); err != nil {
		t.Fatal(err)
	}
	// The peer deliberately uses the same source ID. A source-only predicate
	// would count its receipt and fail the expected value below.
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.inbound_receipts
		(project_id,source_id,external_id,fingerprint,routed,accepted_at) VALUES
		($1,$1,'unrouted',$3,0,statement_timestamp()-interval '1 hour'),
		($1,$1,'fanout',$3,4,statement_timestamp()-interval '1 hour'),
		($1,$1,'old',$3,1,statement_timestamp()-interval '25 hours'),
		($1,$1,'unknown',$3,1,NULL),
		($2,$1,'other-project',$3,9,statement_timestamp()-interval '1 hour')`,
		owner.project, peer.project, make([]byte, 32)); err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(api{inboundVolumeReader: store}.routes())
	defer server.Close()
	request := func(key, project, path string, expected int) inboundVolumeSnapshot {
		t.Helper()
		req, err := http.NewRequest(http.MethodGet, server.URL+path, nil)
		if err != nil {
			t.Fatal(err)
		}
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("X-Hookstride-Project", project)
		res, err := server.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer res.Body.Close()
		if res.StatusCode != expected {
			t.Fatalf("status %d, want %d", res.StatusCode, expected)
		}
		var result inboundVolumeSnapshot
		if expected == http.StatusOK {
			if err := json.NewDecoder(res.Body).Decode(&result); err != nil {
				t.Fatal(err)
			}
		}
		return result
	}
	path := "/api/v1/inbound-source-volume/?source=" + owner.project + "&source=" + peer.project
	result := request(token, owner.project, path, http.StatusOK)
	if result.Project != owner.project || !result.CoverageComplete ||
		len(result.Counts) != 1 || result.Counts[owner.project] != 2 {
		t.Fatalf("unexpected receipt volume: %+v", result)
	}
	// Explicit observation boundaries support multiple batches with one
	// 24-hour window. Both start and end must be echoed exactly.
	end := time.Now().UTC().Truncate(time.Microsecond)
	fixed := request(token, owner.project, path+"&window_end="+url.QueryEscape(end.Format(time.RFC3339Nano)), http.StatusOK)
	if !fixed.WindowEnd.Equal(end) || !fixed.WindowStart.Equal(end.Add(-24*time.Hour)) ||
		fixed.Counts[owner.project] != 2 {
		t.Fatalf("unexpected fixed observation: %+v", fixed)
	}
	request(token, owner.project, path+"&window_end=invalid", http.StatusBadRequest)
	request(token, owner.project, path+"&window_end="+url.QueryEscape(end.Add(-time.Hour).Format(time.RFC3339Nano)), http.StatusBadRequest)
	request(token, owner.project, path+"&window_end="+url.QueryEscape(end.Format(time.RFC3339Nano))+"&window_end="+url.QueryEscape(end.Format(time.RFC3339Nano)), http.StatusBadRequest)
	request(token, peer.project, path, http.StatusUnauthorized)
	request(owner.key, owner.project, path, http.StatusUnauthorized)
	request(token, owner.project, "/api/v1/inbound-source-volume/?source=invalid", http.StatusBadRequest)
	request(token, owner.project,
		"/api/v1/inbound-source-volume/?source="+owner.project+"&source="+owner.project,
		http.StatusBadRequest)
	request(token, owner.project, strings.Replace(path, "/api/v1/", "/api/v2/", 1), http.StatusNotFound)

	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.inbound_volume_epoch
		SET started_at=statement_timestamp()-interval '1 hour'`); err != nil {
		t.Fatal(err)
	}
	partial := request(token, owner.project, path, http.StatusOK)
	if partial.CoverageComplete || partial.Counts != nil {
		t.Fatalf("partial observation reported as complete: %+v", partial)
	}
	if _, err := pool.Exec(ctx, `DELETE FROM hookstride_data.dashboard_read_keys
		WHERE project_id=$1`, owner.project); err != nil {
		t.Fatal(err)
	}
	request(token, owner.project, path, http.StatusUnauthorized)
}
