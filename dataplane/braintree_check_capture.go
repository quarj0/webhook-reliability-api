package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net"
	"net/http"
	"path/filepath"
	"regexp"
	"time"
)

// This rehearsal handler is never registered on a normal server. A separately
// approved isolated launcher can serve it only through a private Unix socket.
type braintreeCheckCapture struct {
	path     string
	token    string
	deadline time.Time
	now      func() time.Time
	client   *http.Client
	slots    chan struct{}
}

var captureCheckPath = regexp.MustCompile(`^/braintree-sandbox-check/[a-f0-9]{32}$`)

func newBraintreeCheckCapture(path, token, relaySocket string, closes time.Time) (*braintreeCheckCapture, error) {
	now := time.Now()
	if !captureCheckPath.MatchString(path) || !sandboxVerifierToken.MatchString(token) ||
		!filepath.IsAbs(relaySocket) || filepath.Clean(relaySocket) != relaySocket ||
		!closes.After(now) || closes.Sub(now) > 15*time.Minute {
		return nil, errors.New("invalid sandbox capture configuration")
	}
	return &braintreeCheckCapture{
		path: path, token: token, deadline: closes, now: time.Now, slots: make(chan struct{}, 2),
		client: &http.Client{
			Timeout:       6 * time.Second,
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
			Transport: &http.Transport{
				DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
					d := net.Dialer{Timeout: 250 * time.Millisecond}
					return d.DialContext(ctx, "unix", relaySocket)
				},
				DisableKeepAlives: true, DisableCompression: true, MaxResponseHeaderBytes: 4096,
			},
		},
	}, nil
}

func (a *braintreeCheckCapture) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	if r.Method != http.MethodPost || r.URL.EscapedPath() != a.path ||
		r.URL.RawQuery != "" || r.URL.ForceQuery || !a.now().Before(a.deadline) {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	select {
	case a.slots <- struct{}{}:
		defer func() { <-a.slots }()
	default:
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	media, _, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil || media != "application/x-www-form-urlencoded" ||
		len(r.Header.Values("Content-Type")) != 1 || r.Header.Get("Content-Encoding") != "" {
		w.WriteHeader(http.StatusUnsupportedMediaType)
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxPayload))
	if err != nil || len(body) == 0 {
		var oversized *http.MaxBytesError
		if errors.As(err, &oversized) {
			w.WriteHeader(http.StatusRequestEntityTooLarge)
		} else {
			w.WriteHeader(http.StatusBadRequest)
		}
		return
	}

	ctx, cancel := context.WithTimeout(r.Context(), 12*time.Second)
	defer cancel()
	first, ok := a.sendCheck(ctx, body)
	if !ok {
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	// Controlled duplicate probe for this disposable rehearsal only. No
	// durable capture or retrieval endpoint; both attempts share exact bytes.
	retry, ok := a.sendCheck(ctx, body)
	if !ok || retry.ID != first.ID || !retry.Duplicate {
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	w.WriteHeader(http.StatusOK)
}

func (a *braintreeCheckCapture) sendCheck(ctx context.Context, body []byte) (inboundResult, bool) {
	var result inboundResult
	req, err := http.NewRequestWithContext(ctx, http.MethodPost,
		"http://braintree-relay.internal/braintree/sandbox/", bytes.NewReader(body))
	if err != nil {
		return result, false
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	req.Header.Set("Authorization", "Bearer "+a.token)
	resp, err := a.client.Do(req)
	if err != nil {
		return result, false
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK || resp.Header.Get("Content-Type") != "application/json" {
		return result, false
	}
	wire, err := io.ReadAll(io.LimitReader(resp.Body, 1025))
	if err != nil || len(wire) > 1024 {
		return result, false
	}
	decoder := json.NewDecoder(bytes.NewReader(wire))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&result) != nil || decoder.Decode(new(any)) != io.EOF {
		return inboundResult{}, false
	}
	return result, sandboxScopeID.MatchString(result.ID) && result.Type == "check" && result.Routed == 1
}
