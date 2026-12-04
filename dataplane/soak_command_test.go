package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestSyntheticSoakCommandSmoke(t *testing.T) {
	binary := os.Getenv("HOOKSTRIDE_SOAK_BINARY")
	if binary == "" {
		t.Skip("requires isolated synthetic soak binary")
	}
	ctx, pool := deliveryTestDatabase(t)
	first := seedTenant(t, ctx, pool, 100)
	second := seedTenant(t, ctx, pool, 100)
	store := postgresStore{pool}
	server := httptest.NewServer(api{writes: store, reads: store}.routes())
	defer server.Close()
	root := t.TempDir()
	manifestPath := filepath.Join(root, "manifest.json")
	journalPath := filepath.Join(root, "journal.tsv")
	manifest := map[string]any{
		"run": "ci-soak-smoke", "duration_seconds": 2,
		"projects": []map[string]any{
			{"project": first.project, "destination": first.endpoints[0], "key": first.key, "count": 10},
			{"project": second.project, "destination": second.endpoints[0], "key": second.key, "count": 3},
		},
	}
	raw, err := json.Marshal(manifest)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(manifestPath, raw, 0600); err != nil {
		t.Fatal(err)
	}
	invoke := func(args ...string) error {
		command := exec.CommandContext(ctx, binary, args...)
		command.Env = append(os.Environ(), "HOOKSTRIDE_SYNTHETIC_SOAK=1", "HOOKSTRIDE_SOAK_DATABASE_URL="+os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
		// The manifest path, not credentials, is in the command arguments.
		// Do not print arbitrary subprocess output in test logs.
		return command.Run()
	}
	if err := invoke("-manifest", manifestPath, "-origin", server.URL, "-journal", journalPath, "-workers", "8", "-queue", "32"); err != nil {
		t.Fatalf("synthetic intake smoke failed: %v", err)
	}
	if err := invoke("-verify", "-manifest", manifestPath, "-journal", journalPath); err != nil {
		t.Fatalf("durable journal verification failed: %v", err)
	}
	journal, err := os.ReadFile(journalPath)
	if err != nil {
		t.Fatal(err)
	}
	if bytes.Contains(journal, []byte(first.key)) || bytes.Contains(journal, []byte(second.key)) {
		t.Fatal("journal leaked credential")
	}
	lines := strings.Split(strings.TrimSuffix(string(journal), "\n"), "\n")
	if len(lines) != 14 {
		t.Fatalf("journal has %d lines", len(lines))
	}
	fields := strings.Split(lines[1], "\t")
	if len(fields) != 8 {
		t.Fatal("invalid journal columns")
	}
	fields[5] = "00000000-0000-0000-0000-000000000000"
	lines[1] = strings.Join(fields, "\t")
	tampered := filepath.Join(root, "tampered.tsv")
	if err := os.WriteFile(tampered, []byte(strings.Join(lines, "\n")+"\n"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := invoke("-verify", "-manifest", manifestPath, "-journal", tampered); err == nil {
		t.Fatal("incorrect acknowledged identity passed database verification")
	}

	// Run the same receiver command operators will use. It validates raw HMAC
	// and durably records before responding. No forged journal from DB rows.
	keysPath := filepath.Join(root, "signing.json")
	receiverPath := filepath.Join(root, "receiver.tsv")
	const firstSecret = "synthetic-first-receiver-secret"
	const secondSecret = "synthetic-second-receiver-secret"
	keys, err := json.Marshal(map[string]string{first.endpoints[0]: firstSecret, second.endpoints[0]: secondSecret})
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(keysPath, keys, 0600); err != nil {
		t.Fatal(err)
	}
	capture := exec.CommandContext(ctx, binary, "-receive", "-manifest", manifestPath, "-signing-keys", keysPath, "-receiver-journal", receiverPath, "-listen", "127.0.0.1:0", "-workers", "8", "-queue", "32")
	capture.Env = append(os.Environ(), "HOOKSTRIDE_SYNTHETIC_SOAK=1")
	pipe, err := capture.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := capture.Start(); err != nil {
		t.Fatal(err)
	}
	waited := false
	defer func() {
		if !waited {
			_ = capture.Process.Kill()
			_ = capture.Wait()
		}
	}()
	ready := make(chan string, 1)
	go func() {
		scanner := bufio.NewScanner(pipe)
		if scanner.Scan() {
			ready <- scanner.Text()
		} else {
			ready <- ""
		}
	}()
	var receiverURL string
	select {
	case receiverURL = <-ready:
	case <-time.After(5 * time.Second):
		t.Fatal("receiver readiness timeout")
	case <-ctx.Done():
		t.Fatal("receiver fixture cancelled")
	}
	if !strings.HasPrefix(receiverURL, "http://127.0.0.1:") {
		t.Fatal("receiver did not start on loopback")
	}
	for _, group := range []struct {
		project, destination, secret string
		count                        int
	}{
		{first.project, first.endpoints[0], firstSecret, 10}, {second.project, second.endpoints[0], secondSecret, 3},
	} {
		worker := deliveryWorker{store: store, target: deliveryTarget{scope: destinationScope{group.project, group.destination}, url: receiverURL, secret: []byte(group.secret)}, client: &http.Client{Timeout: 5 * time.Second}}
		for i := 0; i < group.count; i++ {
			runClaim(t, ctx, worker, true)
		}
		runClaim(t, ctx, worker, false)
	}
	if err := capture.Process.Signal(os.Interrupt); err != nil {
		t.Fatal(err)
	}
	err = capture.Wait()
	waited = true
	if err != nil {
		t.Fatalf("receiver did not stop cleanly: %v", err)
	}
	if err := invoke("-verify", "-manifest", manifestPath, "-journal", journalPath, "-receiver-journal", receiverPath); err != nil {
		t.Fatalf("completed signed delivery reconciliation failed: %v", err)
	}
	if err := invoke("-verify", "-manifest", manifestPath, "-journal", journalPath); err == nil {
		t.Fatal("intake-only verification accepted drained queue")
	}
	received, err := os.ReadFile(receiverPath)
	if err != nil {
		t.Fatal(err)
	}
	if bytes.Contains(received, []byte(firstSecret)) || bytes.Contains(received, []byte(secondSecret)) {
		t.Fatal("receiver journal leaked signing key")
	}
	receiptLines := strings.Split(strings.TrimSuffix(string(received), "\n"), "\n")
	if len(receiptLines) != 14 {
		t.Fatalf("receiver journal has %d lines", len(receiptLines))
	}
	missingPath := filepath.Join(root, "missing-receiver.tsv")
	if err := os.WriteFile(missingPath, []byte(strings.Join(receiptLines[:len(receiptLines)-1], "\n")+"\n"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := invoke("-verify", "-manifest", manifestPath, "-journal", journalPath, "-receiver-journal", missingPath); err == nil {
		t.Fatal("missing signed receiver receipt passed")
	}
}
