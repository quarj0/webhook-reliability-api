package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestVersionedOutboundRestrictedHTTPS(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_DSN")
	if dsn == "" {
		t.Skip("requires disposable source/target PostgreSQL authority")
	}
	mode := os.Getenv("HOOKSTRIDE_VERSIONED_OUTBOUND_MODE")
	customMode := strings.HasPrefix(mode, "custom")
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil || cfg.ConnConfig.Host != "127.0.0.1" ||
		cfg.ConnConfig.User != "event_plan_outbound_fixture" ||
		(!customMode && !strings.HasPrefix(cfg.ConnConfig.Database, "test_hookstride_ci")) ||
		(customMode && cfg.ConnConfig.Database != "test_hookstride_source_test") ||
		os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" {
		t.Fatal("requires exact disposable restricted role")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 40*time.Second)
	defer cancel()
	db, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal("restricted fixture connection unavailable")
	}
	defer db.Close()
	if mode != "drift" && mode != "custom-drift" {
		// Actual login has no direct read/write rights to protected ledgers.
		for _, query := range []string{
			"SELECT count(*) FROM hookstride_data.event_plan_meter_lots",
			"SELECT count(*) FROM hookstride_data.events",
			"SELECT count(*) FROM hookstride_data.event_plan_outbound_runtime",
			"SELECT count(*) FROM hookstride_data.versioned_outbound_acceptance_witness",
			"SELECT hookstride_data.event_plan_debit_outbound(NULL,NULL,NULL,NULL,NULL,NULL)",
			"UPDATE hookstride_data.event_plan_meter_lots SET consumed=0 WHERE false",
		} {
			_, err = db.Exec(ctx, query)
			var pgErr *pgconn.PgError
			if !errors.As(err, &pgErr) || pgErr.Code != "42501" {
				t.Fatal("restricted role acquired direct ledger access")
			}
		}
	}
	first, second, foreign := os.Getenv("HOOKSTRIDE_VERSIONED_OUTBOUND_FIRST"),
		os.Getenv("HOOKSTRIDE_VERSIONED_OUTBOUND_SECOND"), os.Getenv("HOOKSTRIDE_VERSIONED_OUTBOUND_FOREIGN")
	for _, id := range []string{first, second, foreign} {
		if !uuidPattern.MatchString(id) {
			t.Fatal("invalid disposable destination")
		}
	}
	if mode != "drift" && mode != "custom-drift" {
		// A restricted runtime cannot present a measured string that disagrees
		// with the actual canonical event, even if it possesses the exact key.
		digest := sha256.Sum256([]byte("whrk_synthetic_event_plan_write"))
		canonical := fmt.Sprintf(`[{"endpoint":%q,"event_type":"fixture.mismatch","payload":1}]`, first)
		mismatchedRaw := fmt.Sprintf(`{%q:"2"}`, first)
		_, err = db.Exec(ctx, "SELECT * FROM hookstride_data.event_plan_accept_outbound($1,$2,$3,$4,$5::jsonb,NULL::uuid)",
			digest[:], first, "raw-mismatch", canonical, mismatchedRaw)
		var mismatch *pgconn.PgError
		if !errors.As(err, &mismatch) || mismatch.Code != "22023" {
			t.Fatal("restricted raw evidence mismatch was not rejected")
		}
	}
	store := eventPlanOutboundStore{postgresStore{db: db}}
	server := httptest.NewTLSServer((api{writes: store, publicV2API: true}).routes())
	defer server.Close()
	client := server.Client()
	client.Timeout = 5 * time.Second
	send := func(path, token, idem, body string) (int, []byte, error) {
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, server.URL+path, bytes.NewBufferString(body))
		if err != nil {
			return 0, nil, err
		}
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("Content-Type", "application/json")
		if idem != "" {
			req.Header.Set("Idempotency-Key", idem)
		}
		if (mode == "hold" || mode == "hold-polling" || mode == "custom-pretransition-hold") && !strings.HasPrefix(idem, "no-hold-") {
			req.Header.Set("X-Hookstride-Accept-Held-Events", "1")
		}
		response, err := client.Do(req)
		if err != nil {
			return 0, nil, err
		}
		defer response.Body.Close()
		data, err := io.ReadAll(io.LimitReader(response.Body, 1<<20))
		return response.StatusCode, data, err
	}
	const token = "whrk_synthetic_event_plan_write"
	const single = "/api/v2/events/"
	const fanout = "/api/v2/events/fanout/"
	payload := func(n int) string { return `{"n":` + strings.Repeat(" ", n-7) + "1}" }
	item := func(destination, raw string) string {
		return fmt.Sprintf(`{"endpoint":%q,"event_type":"fixture.receipt","payload":%s}`, destination, raw)
	}
	batch := func(raw string) string {
		return fmt.Sprintf(`{"endpoints":[%q,%q],"event_type":"fixture.fanout","payload":%s}`, second, first, raw)
	}
	assertStatus := func(path, token, idem, body string, expected int) []byte {
		t.Helper()
		code, data, err := send(path, token, idem, body)
		if err != nil || code != expected {
			t.Fatalf("restricted HTTPS expected %d got %d", expected, code)
		}
		return data
	}
	receiptID := func(data []byte) string {
		t.Helper()
		var result event
		if json.Unmarshal(data, &result) != nil || !uuidPattern.MatchString(result.ID) ||
			result.Status != "pending" {
			t.Fatal("invalid restricted acceptance receipt")
		}
		return result.ID
	}

	if mode == "drift" || mode == "custom-drift" {
		assertStatus(single, token, "role-drift", item(first, `null`), 503)
		return
	}
	if mode == "custom-stop" {
		receiptID(assertStatus(single, token, "stable-raw", item(first, `{"n":1}`), 200))
		assertStatus(single, token, "custom-stopped-new", item(first, `null`), 503)
		return
	}
	if mode == "custom-held-released" {
		data := assertStatus(single, token, "custom-free-held", item(first, payload(65537)), 200)
		var released event
		if json.Unmarshal(data, &released) != nil || released.ID != os.Getenv("HOOKSTRIDE_CUSTOM_HELD_EVENT") ||
			released.Status != "pending" {
			t.Fatal("released Free hold retry lost original event")
		}
		return
	}
	if mode == "custom-polling" {
		id := receiptID(assertStatus(single, token, "custom-polling", item(second, payload(65537)), 201))
		if receiptID(assertStatus(single, token, "custom-polling", item(second, `{"n":1}`), 200)) != id {
			t.Fatal("polling duplicate changed ID")
		}
		return
	}
	if mode == "custom-pretransition-hold" {
		prior := receiptID(assertStatus(single, token, "custom-prior-funded", item(first, `1`), 201))
		if receiptID(assertStatus(single, token, "custom-prior-funded", item(first, `1`), 200)) != prior {
			t.Fatal("prior funded Free duplicate changed ID")
		}
		var held, repeated event
		data := assertStatus(single, token, "custom-free-held", item(first, payload(65537)), 202)
		if json.Unmarshal(data, &held) != nil || !uuidPattern.MatchString(held.ID) ||
			held.Status != heldCreditStatus || held.CreditHoldExpiresAt == nil {
			t.Fatal("actual Free held receipt invalid")
		}
		data = assertStatus(single, token, "custom-free-held", item(first, payload(65537)), 200)
		if json.Unmarshal(data, &repeated) != nil || repeated.ID != held.ID ||
			repeated.CreditHoldExpiresAt == nil || !repeated.CreditHoldExpiresAt.Equal(*held.CreditHoldExpiresAt) {
			t.Fatal("actual Free held retry changed receipt")
		}
		return
	}
	if mode == "hold" {
		assertStatus(fanout, token, "no-hold-opt-in", batch(payload(65537)), 429)
		var held, repeated event
		data := assertStatus(single, token, "held-stable", item(first, payload(65537)), 202)
		if json.Unmarshal(data, &held) != nil || !uuidPattern.MatchString(held.ID) ||
			held.Status != heldCreditStatus || held.CreditHoldExpiresAt == nil {
			t.Fatal("held receipt invalid")
		}
		data = assertStatus(single, token, "held-stable", item(first, payload(65537)), 200)
		if json.Unmarshal(data, &repeated) != nil || repeated.ID != held.ID ||
			repeated.CreditHoldExpiresAt == nil || !repeated.CreditHoldExpiresAt.Equal(*held.CreditHoldExpiresAt) {
			t.Fatal("held duplicate changed acceptance")
		}
		assertStatus(single, token, "held-stable", item(first, `{"n":2}`), 409)
		assertStatus(single, token, "no-hold-priority", item(second, `null`), 429)
		assertStatus(single, token, "held-buffer-full", item(second, payload(65537)), 429)
		return
	}
	if mode == "hold-released" {
		receiptID(assertStatus(single, token, "held-stable", item(first, payload(65537)), 200))
		receiptID(assertStatus(single, token, "post-priority-funded", item(second, `null`), 201))
		return
	}
	if mode == "polling" {
		assertStatus(fanout, token, "polling-fanout", batch(payload(65537)), 201)
		assertStatus(fanout, token, "polling-fanout", batch(payload(65537)), 200)
		receiptID(assertStatus(single, token, "", item(second, `null`), 201))
		assertStatus(single, token, "foreign-polling", item(foreign, `null`), 400)
		return
	}
	if mode == "polling-stale" {
		assertStatus(single, token, "stale-polling-projection", item(second, `null`), 503)
		return
	}
	if mode == "hold-polling" || mode == "hold-polling-released" {
		expectedStatus := heldCreditStatus
		expectedCode := 202
		if mode == "hold-polling-released" {
			expectedStatus, expectedCode = "pending", 200
		} else {
			assertStatus(fanout, token, "no-hold-opt-in", batch(payload(65537)), 429)
		}
		parseMixed := func(data []byte) map[string]string {
			t.Helper()
			var result struct {
				Events []event
			}
			if json.Unmarshal(data, &result) != nil || len(result.Events) != 2 {
				t.Fatal("invalid mixed hold receipt")
			}
			ids := make(map[string]string)
			for _, row := range result.Events {
				if !uuidPattern.MatchString(row.ID) || row.Status != expectedStatus ||
					(expectedStatus == heldCreditStatus && row.CreditHoldExpiresAt == nil) {
					t.Fatal("invalid mixed held event")
				}
				ids[row.Endpoint] = row.ID
			}
			if ids[first] == "" || ids[second] == "" || ids[first] == ids[second] {
				t.Fatal("mixed held destination identity differs")
			}
			return ids
		}
		original := parseMixed(assertStatus(fanout, token, "held-mixed", batch(payload(65537)), expectedCode))
		repeated := parseMixed(assertStatus(fanout, token, "held-mixed", batch(payload(65537)), 200))
		if original[first] != repeated[first] || original[second] != repeated[second] {
			t.Fatal("mixed receipt changed IDs")
		}
		if mode == "hold-polling" {
			assertStatus(single, token, "no-hold-priority", item(second, `null`), 429)
		}
		return
	}
	if mode == "retention-team" || mode == "retention-free" {
		firstID := receiptID(assertStatus(single, token, "retention-funded", item(first, payload(65537)), 201))
		if mode == "retention-free" {
			repeatedID := receiptID(assertStatus(single, token, "retention-funded", item(first, payload(65537)), 200))
			if repeatedID != firstID {
				t.Fatal("Free funded receipt changed")
			}
		}
		return
	}
	if mode == "replay-seed" || mode == "custom-replay-seed" {
		source := receiptID(assertStatus(single, token, "replay-source", item(first, payload(65537)), 201))
		assertStatus("/api/v2/events/"+source+"/replay/", "whrk_synthetic_event_plan_replay",
			"pending-replay", "", 409)
		return
	}
	if mode == "replay" || mode == "custom-replay" {
		source := os.Getenv("HOOKSTRIDE_VERSIONED_REPLAY_SOURCE")
		if !uuidPattern.MatchString(source) {
			t.Fatal("invalid replay fixture source")
		}
		path := "/api/v2/events/" + source + "/replay/"
		assertStatus(path, token, "write-only-replay", "", 401)
		foreignEvent := os.Getenv("HOOKSTRIDE_VERSIONED_REPLAY_FOREIGN_EVENT")
		if !uuidPattern.MatchString(foreignEvent) {
			t.Fatal("actual foreign retained event required")
		}
		foreignResult := assertStatus("/api/v2/events/"+foreignEvent+"/replay/",
			"whrk_synthetic_event_plan_replay", "foreign-replay", "", 404)
		if bytes.Contains(foreignResult, []byte("foreign-fixture")) || bytes.Contains(foreignResult, []byte(foreignEvent)) {
			t.Fatal("foreign replay disclosed retained source event")
		}
		noRead := assertStatus(path, "whrk_synthetic_event_plan_replay", "replay-stable", "", 201)
		var detail newEventRecord
		if json.Unmarshal(noRead, &detail) != nil || detail.ReplayedFrom == nil ||
			*detail.ReplayedFrom != source || (len(detail.Payload) != 0 && string(detail.Payload) != "null") {
			t.Fatal("replay-only scope disclosed original payload or lost lineage")
		}
		original := receiptID(noRead)
		if receiptID(assertStatus(path, "whrk_synthetic_event_plan_replay", "replay-stable", "", 200)) != original {
			t.Fatal("replay duplicate created another event")
		}
		read := assertStatus(path, "whrk_synthetic_event_plan_replay_read", "replay-visible", "", 201)
		var visible newEventRecord
		var payloadValue map[string]int
		if json.Unmarshal(read, &visible) != nil || visible.ReplayedFrom == nil ||
			*visible.ReplayedFrom != source || json.Unmarshal(visible.Payload, &payloadValue) != nil ||
			payloadValue["n"] != 1 {
			t.Fatal("authorized replay lost payload or lineage")
		}
		receiptID(assertStatus(path, "whrk_synthetic_event_plan_replay", "", "", 201))
		return
	}
	if mode == "legacy" {
		// A grandfathered event-v1 lot consumes one unit even at this size.
		original := receiptID(assertStatus(single, token, "legacy-raw", item(first, payload(65537)), 201))
		if receiptID(assertStatus(single, token, "legacy-raw", item(first, `{"n":1}`), 200)) != original {
			t.Fatal("legacy lot duplicate changed ID")
		}
		return
	}
	// Concurrent identical first sends must produce exactly one acceptance.
	type response struct {
		code int
		body []byte
		err  error
	}
	results := make(chan response, 8)
	var group sync.WaitGroup
	for i := 0; i < 8; i++ {
		group.Add(1)
		go func() {
			defer group.Done()
			code, body, err := send(single, token, "stable-raw", item(first, payload(65537)))
			results <- response{code, body, err}
		}()
	}
	group.Wait()
	close(results)
	created := 0
	var original string
	for response := range results {
		if response.err != nil || (response.code != 201 && response.code != 200) {
			t.Fatalf("concurrent restricted acceptance status %d", response.code)
		}
		if response.code == 201 {
			created++
		}
		id := receiptID(response.body)
		if original == "" {
			original = id
		} else if id != original {
			t.Fatal("idempotency created a second event")
		}
	}
	if created != 1 {
		t.Fatal("exactly one concurrent submission must commit")
	}
	if receiptID(assertStatus(single, token, "stable-raw", item(first, `{"n":1}`), 200)) != original {
		t.Fatal("canonical duplicate changed acceptance")
	}
	assertStatus(single, token, "stable-raw", item(first, `{"n":2}`), 409)
	assertStatus(single, "whrk_synthetic_event_plan_read", "read-only", item(first, `null`), 401)
	assertStatus(single, "whrk_synthetic_event_plan_revoked", "revoked", item(first, `null`), 401)
	assertStatus(single, token, "foreign", item(foreign, `null`), 400)
	assertStatus(single, token, "raw-oversize", item(first, payload(262145)), 400)
	// Two destinations, one unit each; a no-client-key single also works.
	assertStatus(fanout, token, "fanout-funded", batch(`{"n":1}`), 201)
	receiptID(assertStatus(single, token, "", item(first, `null`), 201))
	if mode == "custom" {
		receiptID(assertStatus(single, token, "custom-max", item(first, payload(262144)), 201))
		return
	}
	// One unit remains, so the two-destination request must be wholly rolled back.
	assertStatus(fanout, token, "fanout-unfunded", batch(`null`), 429)
	receiptID(assertStatus(single, token, "", item(second, `null`), 201))
	assertStatus(single, token, "exhausted", item(first, `null`), 429)
}

