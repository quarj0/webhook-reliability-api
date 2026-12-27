package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestActualVersionedPollingPublication(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_VERSIONED_POLLING_DSN")
	if dsn == "" {
		t.Skip("requires exact disposable TLS polling authority")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil || cfg.ConnConfig.Host != "127.0.0.1" ||
		cfg.ConnConfig.User != "versioned_polling_runtime_fixture" ||
		!strings.HasPrefix(cfg.ConnConfig.Database, "test_hookstride_ci") ||
		os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" {
		t.Fatal("requires actual disposable restricted TLS polling role")
	}
	db := newRuntimePool(ctx, cfg, 2, "1")
	defer db.Close()
	target := os.Getenv("HOOKSTRIDE_VERSIONED_POLLING_TARGET")
	if !uuidPattern.MatchString(target) || !pollingLeaseRuntimeReady(ctx, db, target) {
		t.Fatal("actual independently authenticated polling runtime unavailable")
	}
	mode := os.Getenv("HOOKSTRIDE_VERSIONED_POLLING_MODE")
	if mode == "heartbeat" {
		return
	}
	project := os.Getenv("HOOKSTRIDE_VERSIONED_POLLING_PROJECT")
	destination := os.Getenv("HOOKSTRIDE_VERSIONED_POLLING_DESTINATION")
	consumer := os.Getenv("HOOKSTRIDE_VERSIONED_POLLING_CONSUMER")
	expected := os.Getenv("HOOKSTRIDE_VERSIONED_POLLING_EVENT")
	identities := []string{project, destination, consumer}
	if mode != "empty" {
		identities = append(identities, expected)
	}
	for _, id := range identities {
		if !uuidPattern.MatchString(id) {
			t.Fatal("missing exact scoped synthetic polling identity")
		}
	}
	server := httptest.NewTLSServer(pollingLeaseRoutes(pollingLeaseRuntimeStore{db: db}))
	defer server.Close()
	root := "/api/v2/polling/" + project + "/" + destination + "/" + consumer + "/"
	token := "whpc_" + strings.Repeat("a", 64)
	if os.Getenv("HOOKSTRIDE_VERSIONED_POLLING_SECONDARY") == "1" {
		token = "whpc_" + strings.Repeat("c", 64)
	}
	request := func(path, credential, body string, want int) []byte {
		t.Helper()
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, server.URL+path, strings.NewReader(body))
		if err != nil {
			t.Fatal(err)
		}
		req.Header.Set("Authorization", "Bearer "+credential)
		res, err := server.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer res.Body.Close()
		data, err := io.ReadAll(io.LimitReader(res.Body, 1<<20))
		if err != nil || res.StatusCode != want {
			t.Fatalf("actual scoped HTTPS polling response %d, expected %d: %s", res.StatusCode, want, data)
		}
		return data
	}
	request(root+"poll/", "whpc_"+strings.Repeat("b", 64), "{}", 401)
	data := request(root+"poll/", token, `{"limit":1}`, 200)
	var body struct {
		Events []struct {
			ID string `json:"id"`
			Position string `json:"position"`
			Lease string `json:"lease_id"`
		} `json:"events"`
	}
	if json.Unmarshal(data, &body) != nil {
		t.Fatal("actual polling response not JSON")
	}
	if mode == "empty" {
		if len(body.Events) != 0 {
			t.Fatal("over-cap historical group received newly accepted positions")
		}
		return
	}
	if len(body.Events) != 1 ||
		body.Events[0].ID != expected || !uuidPattern.MatchString(body.Events[0].Lease) ||
		body.Events[0].Position == "" {
		t.Fatal("actual accepted polling position/lease differs")
	}
	item := body.Events[0]
	encoded, err := json.Marshal(map[string]string{"position": item.Position, "lease_id": item.Lease})
	if err != nil {
		t.Fatal(err)
	}
	data = request(root+"ack/", token, string(encoded), 200)
	if !strings.Contains(string(data), `"acknowledged_position":"`+item.Position+`"`) {
		t.Fatal("actual exact acknowledged position differs")
	}
}
