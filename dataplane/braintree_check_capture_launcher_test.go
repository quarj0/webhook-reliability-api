package main

import (
	"context"
	"net"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestBraintreeCaptureLauncherRequiresExplicitScopedApproval(t *testing.T) {
	target := "12345678-4444-4444-8444-123456789abc"
	values := map[string]string{
		"HOOKSTRIDE_BRAINTREE_CAPTURE_MODE":               "isolated-sandbox-check",
		"HOOKSTRIDE_DEPLOYMENT_ENVIRONMENT":               "staging",
		"HOOKSTRIDE_BRAINTREE_CAPTURE_APPROVED_TARGET_ID": target,
		"HOOKSTRIDE_GO_FLEET_TARGET_ID":                   target,
		"HOOKSTRIDE_BRAINTREE_CAPTURE_CLOSES_AT":          time.Now().Add(time.Minute).Format(time.RFC3339),
		"HOOKSTRIDE_BRAINTREE_CAPTURE_PATH":               "/braintree-sandbox-check/" + strings.Repeat("a", 32),
	}
	get := func(key string) string { return values[key] }
	reads := 0
	read := func() string { reads++; return strings.Repeat("c", 64) }
	capture, err := configureCaptureLauncher(get, read)
	if err != nil || capture == nil || reads != 1 {
		t.Fatal("approved staging configuration rejected")
	}
	for _, key := range []string{
		"HOOKSTRIDE_BRAINTREE_CAPTURE_MODE", "HOOKSTRIDE_DEPLOYMENT_ENVIRONMENT", "HOOKSTRIDE_GO_FLEET_TARGET_ID",
	} {
		saved := values[key]
		values[key] = "denied"
		capture, err := configureCaptureLauncher(get, read)
		values[key] = saved
		if err == nil || capture != nil || reads != 1 {
			t.Fatalf("invalid %s reached token", key)
		}
	}
}

type captureLifecycleListener struct {
	closed chan struct{}
	once   sync.Once
}

func (f *captureLifecycleListener) Accept() (net.Conn, error) {
	<-f.closed
	return nil, net.ErrClosed
}
func (f *captureLifecycleListener) Addr() net.Addr { return &net.UnixAddr{Name: "test", Net: "unix"} }
func (f *captureLifecycleListener) Close() error {
	f.once.Do(func() { close(f.closed) })
	return nil
}

func TestBraintreeCaptureLauncherExpiresAndClosesListener(t *testing.T) {
	for _, manual := range []bool{false, true} {
		deadline := time.Now().Add(50 * time.Millisecond)
		ctx, cancel := context.WithCancel(context.Background())
		if manual {
			deadline = time.Now().Add(time.Minute)
			cancel()
		}
		listener := &captureLifecycleListener{closed: make(chan struct{})}
		capture := &braintreeCheckCapture{deadline: deadline}
		done := make(chan error, 1)
		go func() { done <- serveCaptureUntilClosed(ctx, listener, capture) }()
		select {
		case err := <-done:
			if err != nil {
				t.Fatalf("capture exit: %v", err)
			}
			select {
			case <-listener.closed:
			default:
				t.Fatal("listener did not close")
			}
		case <-time.After(2 * time.Second):
			t.Fatal("capture process did not exit")
		}
		cancel()
	}
}
