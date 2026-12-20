package main

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestBraintreeCaptureSyntheticUnixHops(t *testing.T) {
	script := os.Getenv("HOOKSTRIDE_BRAINTREE_OFFLINE_FIXTURE_SCRIPT")
	if script == "" {
		t.Skip("set the disposable offline official SDK fixture generator")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
	defer cancel()
	// Keep filenames portable for sockaddr_un's short platform limit.
	dir, err := os.MkdirTemp("/tmp", "hs-bt-uds-")
	if err != nil {
		t.Fatal(err)
	}
	defer os.RemoveAll(dir)
	sdkSocket, relaySocket := filepath.Join(dir, "sdk.sock"), filepath.Join(dir, "relay.sock")
	scope := testBraintreeScope
	workerToken, relayToken := strings.Repeat("ab", 32), strings.Repeat("cd", 32)
	cmd := exec.CommandContext(ctx, "python3", script, "serve", sdkSocket, workerToken,
		scope.workspace, scope.project, scope.source, scope.activation)
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	defer func() {
		_ = cmd.Process.Kill()
		_ = cmd.Wait()
	}()
	for {
		if _, err := os.Lstat(sdkSocket); err == nil {
			break
		} else if !errors.Is(err, os.ErrNotExist) {
			t.Fatal("could not inspect the private synthetic SDK socket")
		}
		select {
		case <-ctx.Done():
			t.Fatal("synthetic SDK Unix socket did not become ready")
		case <-time.After(25 * time.Millisecond):
		}
	}
	client, err := newBraintreePrivateClient(sdkSocket, workerToken, scope)
	if err != nil {
		t.Fatal(err)
	}
	var acceptCalls atomic.Int32
	receiver := &braintreeSandboxReceiver{
		client: client, relayToken: relayToken, bindPath: relaySocket,
		lookup: func(_ context.Context, got braintreeSandboxScope) (inboundSource, bool, error) {
			return sandboxFixtureSource(scope), got == scope, nil
		},
		accept: braintreeAcceptFixture(func(_ context.Context, got inboundSource, msg inboundMessage) (inboundResult, error) {
			if got.braintreeScope() != scope || msg.Type != "check" || len(msg.Destinations) != 1 {
				return inboundResult{}, errors.New("invalid synthetic acceptance")
			}
			return inboundResult{ID: "00000000-0000-0000-0000-000000000016", Type: "check",
				Routed: 1, Duplicate: acceptCalls.Add(1) == 2}, nil
		}),
	}
	listener, err := receiver.listen()
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	go receiver.serve(ctx, listener)
	path := "/braintree-sandbox-check/" + strings.Repeat("a1", 16)
	capture, err := newBraintreeCheckCapture(path, relayToken, relaySocket, time.Now().Add(time.Minute))
	if err != nil {
		t.Fatal(err)
	}
	fire := func(target *braintreeCheckCapture, kind string, want int) {
		t.Helper()
		form, err := exec.CommandContext(ctx, "python3", script, "generate", kind).Output()
		if err != nil {
			t.Fatal("offline SDK fixture failed")
		}
		req := httptest.NewRequest(http.MethodPost, path, strings.NewReader(string(form)))
		req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		out := httptest.NewRecorder()
		target.ServeHTTP(out, req)
		if out.Code != want || out.Body.Len() != 0 {
			t.Fatalf("unexpected synthetic capture status: %d", out.Code)
		}
	}
	wrong, err := newBraintreeCheckCapture(path, strings.Repeat("ef", 32), relaySocket, time.Now().Add(time.Minute))
	if err != nil {
		t.Fatal(err)
	}
	fire(wrong, "check", 503)
	fire(capture, "subscription_went_past_due", 503)
	if acceptCalls.Load() != 0 {
		t.Fatal("rejected callbacks reached acceptance")
	}
	fire(capture, "check", 200)
	if acceptCalls.Load() != 2 {
		t.Fatal("expected exactly the original and duplicate through both private sockets")
	}
	if err := listener.Close(); err != nil && !errors.Is(err, net.ErrClosed) {
		t.Fatal(err)
	}
	if _, err := os.Lstat(relaySocket); !errors.Is(err, os.ErrNotExist) {
		t.Fatal("Go relay listener did not remove its temporary socket")
	}
}
