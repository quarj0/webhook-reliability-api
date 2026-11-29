package main

import (
	"bufio"
	"context"
	"crypto/aes"
	"crypto/cipher"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestMixedManagedRecoverySizing(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_MIXED_RECOVERY_TEST") != "1" {
		t.Skip("requires explicit isolated mixed recovery opt-in")
	}
	ctx := t.Context()
	_, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	binary := os.Getenv("HOOKSTRIDE_SOAK_BINARY")
	if binary == "" {
		t.Fatal("requires the local synthetic workload binary")
	}
	apiServer := httptest.NewServer(api{writes: newGroupedIntake(store), reads: store}.routes())
	defer apiServer.Close()

	type project struct {
		ID          string `json:"project"`
		Destination string `json:"destination"`
		Key         string `json:"key"`
		Count       int    `json:"count"`
	}
	projects := make([]project, 200)
	ids := make([]string, 200)
	keys := make(map[string]string, 200)
	outage := make(map[string]bool)
	var total int
	for i := range projects {
		count := 1
		if i < 100 {
			count = 30
		} else if i < 150 {
			count = 4
		}
		tenant := seedTenant(t, ctx, pool, count+20)
		ids[i] = tenant.project
		destination := tenant.endpoints[0]
		projects[i] = project{tenant.project, destination, tenant.key, count}
		keys[destination] = fmt.Sprintf("isolated-fixture-signing-key-%d", i)
		if i%10 == 0 {
			outage[destination] = true
		}
		total += count
	}
	root := t.TempDir()
	manifest, keyFile := filepath.Join(root, "manifest.json"), filepath.Join(root, "signing.json")
	journal, receiverJournal := filepath.Join(root, "intake.tsv"), filepath.Join(root, "receiver.tsv")
	for filename, contents := range map[string]any{
		manifest: map[string]any{"run": "mixed-managed-recovery", "duration_seconds": 25, "projects": projects},
		keyFile:  keys,
	} {
		data, err := json.Marshal(contents)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filename, data, 0600); err != nil {
			t.Fatal(err)
		}
	}
	command := func(args ...string) *exec.Cmd {
		cmd := exec.CommandContext(ctx, binary, args...)
		cmd.Env = append(os.Environ(), "HOOKSTRIDE_SYNTHETIC_SOAK=1",
			"HOOKSTRIDE_SOAK_DATABASE_URL="+os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
		return cmd
	}
	capture := command("-receive", "-manifest", manifest, "-signing-keys", keyFile,
		"-receiver-journal", receiverJournal, "-listen", "127.0.0.1:0", "-workers", "16", "-queue", "128")
	pipe, err := capture.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := capture.Start(); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if capture.ProcessState == nil {
			_ = capture.Process.Kill()
			_ = capture.Wait()
		}
	}()
	ready := make(chan string, 1)
	go func() {
		scanner := bufio.NewScanner(pipe)
		if scanner.Scan() {
			ready <- scanner.Text()
		}
	}()
	var captureURL string
	select {
	case captureURL = <-ready:
		if !strings.HasPrefix(captureURL, "http://127.0.0.1:") {
			t.Fatal("invalid capture address")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("signed receiver did not start")
	}
	parsed, err := url.Parse(captureURL)
	if err != nil {
		t.Fatal(err)
	}
	forward := httputil.NewSingleHostReverseProxy(parsed)
	var online atomic.Bool
	var temporary, healthyDuringFailure atomic.Int64
	proxy := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !online.Load() {
			if outage[r.Header.Get("X-Webhook-Destination")] {
				temporary.Add(1)
				w.WriteHeader(http.StatusServiceUnavailable)
				return
			}
			healthyDuringFailure.Add(1)
		}
		forward.ServeHTTP(w, r)
	}))
	defer proxy.Close()
	client := proxy.Client()
	client.Transport.(*http.Transport).DialContext = func(ctx context.Context, network, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, network, proxy.Listener.Addr().String())
	}
	defer client.CloseIdleConnections()
	encryptionKey := make([]byte, 32)
	block, err := aes.NewCipher(encryptionKey)
	if err != nil {
		t.Fatal(err)
	}
	aead, err := cipher.NewGCMWithRandomNonce(block)
	if err != nil {
		t.Fatal(err)
	}
	scheduler := deliverySchedule{ready: make([]bool, len(projects))}
	for _, p := range projects {
		body, err := json.Marshal(map[string]string{"url": "https://example.com/", "secret": keys[p.Destination]})
		if err != nil {
			t.Fatal(err)
		}
		sealed := aead.Seal(nil, nil, body, []byte("hookstride:go-destination:v1:"+p.ID+":"+p.Destination))
		if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.destination_delivery
                 (project_id,destination_id,config,expires_at) VALUES($1::uuid,$2::uuid,$3,now()+interval '5 minutes')`,
			p.ID, p.Destination, sealed); err != nil {
			t.Fatal(err)
		}
		resolver, err := newProjectDeliveryResolver(p.ID, encryptionKey)
		if err != nil {
			t.Fatal(err)
		}
		scheduler.workers = append(scheduler.workers, deliveryWorker{
			store: store, target: deliveryTarget{scope: destinationScope{project: p.ID}}, client: client,
			resolveTarget: resolver, circuit: true, adaptiveDestination: true, extendedRecovery: true,
		})
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET config_expires_at = now()+interval '5 minutes' WHERE id = ANY($1::text[]::uuid[])", ids); err != nil {
		t.Fatal(err)
	}
	runCtx, stop := context.WithCancel(ctx)
	done := make(chan struct{})
	pollDone := make(chan struct{})
	go func() { defer close(pollDone); scheduler.poll(runCtx, ids) }()
	go func() { defer close(done); scheduler.workers[0].runClaims(runCtx, 8, scheduler.runNext) }()
	defer func() { stop(); <-done; <-pollDone }()
	start := time.Now()
	recoverTimer := time.AfterFunc(14*time.Second, func() { online.Store(true) })
	defer recoverTimer.Stop()
	if data, err := command("-manifest", manifest, "-origin", apiServer.URL, "-journal", journal,
		"-workers", "64", "-queue", "1024").CombinedOutput(); err != nil {
		t.Fatalf("intake failed: %v\n%s", err, data)
	}
	t.Logf("accepted %d out of %d scheduled offers from 200 projects in %s. During the 14s outage, %d receiver failures and %d healthy dispatches", total, total, time.Since(start), temporary.Load(), healthyDuringFailure.Load())
	if temporary.Load() < 20 || healthyDuringFailure.Load() < 100 {
		t.Fatal("the mixed run did not exercise both outage and healthy traffic")
	}
	crashMarker := os.Getenv("HOOKSTRIDE_MIXED_RECOVERY_CRASH_MARKER")
	if crashMarker != "" {
		if err := os.WriteFile(crashMarker, []byte("intake committed\n"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	ticker := time.NewTicker(500 * time.Millisecond)
	defer ticker.Stop()
	wait := time.NewTimer(90 * time.Second)
	defer wait.Stop()
	var pending, delivered, retries, databaseFailures int
	for {
		err := pool.QueryRow(ctx, `SELECT
                  (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project = ANY($1::text[]::uuid[])),
                  (SELECT count(*) FROM hookstride_data.events WHERE project_id = ANY($1::text[]::uuid[]) AND status = 'delivered'),
                  (SELECT count(*) FROM hookstride_data.delivery_attempts a JOIN hookstride_data.events e ON e.id = a.event_id
		           WHERE e.project_id = ANY($1::text[]::uuid[]) AND a.http_status=503 AND a.outcome='retry')`,
			ids).Scan(&pending, &delivered, &retries)
		if err != nil {
			if crashMarker == "" {
				t.Fatal(err)
			}
			databaseFailures++
		} else if pending == 0 {
			break
		}
		select {
		case <-ticker.C:
		case <-wait.C:
			t.Fatalf("recovery exceeded the fixture deadline pending=%d delivered=%d", pending, delivered)
		}
	}
	stop()
	<-done
	<-pollDone
	if delivered != total || retries < 20 {
		t.Fatalf("unexpected outcome delivered=%d retries=%d", delivered, retries)
	}
	if crashMarker != "" && databaseFailures == 0 {
		t.Fatal("mixed recovery verifier did not observe the database interruption")
	}
	if err := capture.Process.Signal(os.Interrupt); err != nil {
		t.Fatal(err)
	}
	if err := capture.Wait(); err != nil {
		t.Fatal(err)
	}
	if data, err := command("-verify", "-manifest", manifest, "-journal", journal, "-receiver-journal", receiverJournal).CombinedOutput(); err != nil {
		t.Fatalf("completed verification failed: %v\n%s", err, data)
	}
	t.Logf("verified %d signed completed deliveries, %d HTTP 503 retries, %d failed database polls, and %d outstanding jobs after %s", delivered, retries, databaseFailures, pending, time.Since(start))
}
