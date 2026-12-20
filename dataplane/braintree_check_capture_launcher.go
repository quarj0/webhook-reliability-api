package main

import (
	"context"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

const (
	captureIngressSocket  = "/run/hookstride-braintree-capture/check.sock"
	captureRelaySocket    = "/run/hookstride-braintree-relay/relay.sock"
	captureRelayTokenFile = "/run/secrets/braintree_relay_token"
)

var errCaptureLaunch = errors.New("sandbox Check capture unavailable")

func configureCaptureLauncher(getenv func(string) string, readToken func() string) (*braintreeCheckCapture, error) {
	approved := getenv("HOOKSTRIDE_BRAINTREE_CAPTURE_APPROVED_TARGET_ID")
	if getenv("HOOKSTRIDE_BRAINTREE_CAPTURE_MODE") != "isolated-sandbox-check" ||
		getenv("HOOKSTRIDE_DEPLOYMENT_ENVIRONMENT") != "staging" ||
		!sandboxScopeID.MatchString(approved) ||
		approved != getenv("HOOKSTRIDE_GO_FLEET_TARGET_ID") {
		return nil, errCaptureLaunch
	}
	deadline, err := time.Parse(time.RFC3339, getenv("HOOKSTRIDE_BRAINTREE_CAPTURE_CLOSES_AT"))
	if err != nil || !captureCheckPath.MatchString(getenv("HOOKSTRIDE_BRAINTREE_CAPTURE_PATH")) {
		return nil, errCaptureLaunch
	}
	return newBraintreeCheckCapture(getenv("HOOKSTRIDE_BRAINTREE_CAPTURE_PATH"), readToken(), captureRelaySocket, deadline)
}

func loadCaptureToken() string {
	fd, err := syscall.Open(captureRelayTokenFile, syscall.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK|syscall.O_CLOEXEC, 0)
	if err != nil {
		return ""
	}
	f := os.NewFile(uintptr(fd), "capture-token")
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0o077 != 0 || info.Size() > 65 {
		return ""
	}
	raw, err := io.ReadAll(io.LimitReader(f, 66))
	if err != nil || len(raw) > 65 {
		return ""
	}
	return strings.TrimSuffix(string(raw), "\n")
}

func captureSocketDirectory(path string) bool {
	info, err := os.Lstat(filepath.Dir(path))
	return err == nil && info.IsDir() && info.Mode().Perm()&0o007 == 0
}

func listenForCapture() (*net.UnixListener, error) {
	relay, err := os.Lstat(captureRelaySocket)
	if err != nil || relay.Mode()&os.ModeSocket == 0 || relay.Mode().Perm()&0o007 != 0 ||
		!captureSocketDirectory(captureRelaySocket) || !captureSocketDirectory(captureIngressSocket) {
		return nil, errCaptureLaunch
	}
	// Never remove a pre-existing path. A successful UnixListener owns and
	// removes only its own socket after close.
	listener, err := net.ListenUnix("unix", &net.UnixAddr{Name: captureIngressSocket, Net: "unix"})
	if err != nil {
		return nil, errCaptureLaunch
	}
	if err := os.Chmod(captureIngressSocket, 0o660); err != nil {
		_ = listener.Close()
		return nil, errCaptureLaunch
	}
	return listener, nil
}

func serveCaptureUntilClosed(parent context.Context, listener net.Listener, capture *braintreeCheckCapture) error {
	ctx, cancel := context.WithDeadline(parent, capture.deadline)
	defer cancel()
	defer listener.Close()
	server := &http.Server{
		Handler: capture, ErrorLog: log.New(io.Discard, "", 0),
		BaseContext:       func(net.Listener) context.Context { return ctx },
		ReadHeaderTimeout: time.Second, ReadTimeout: 3 * time.Second,
		WriteTimeout: 16 * time.Second, IdleTimeout: time.Second, MaxHeaderBytes: 4096,
	}
	server.SetKeepAlivesEnabled(false)
	closed := make(chan struct{})
	go func() {
		defer close(closed)
		<-ctx.Done()
		_ = server.Close()
	}()
	err := server.Serve(listener)
	cancel()
	<-closed
	if errors.Is(err, http.ErrServerClosed) {
		return nil
	}
	return errCaptureLaunch
}
