package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"path/filepath"
	"regexp"
	"time"
)

var (
	errSandboxVerificationUnavailable = errors.New("sandbox verification unavailable")
	errSandboxVerificationRejected    = errors.New("sandbox verification rejected")
	sandboxScopeID                    = regexp.MustCompile(`^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$`)
	sandboxVerifierToken              = regexp.MustCompile(`^[a-f0-9]{64}$`)
	sandboxKind                       = regexp.MustCompile(`^[a-z][a-z0-9_]{0,159}$`)
)

type braintreeSandboxScope struct {
	workspace, project, source, activation string
}

func (s braintreeSandboxScope) valid() bool {
	for _, value := range []string{s.workspace, s.project, s.source, s.activation} {
		if !sandboxScopeID.MatchString(value) || value == "00000000-0000-0000-0000-000000000000" {
			return false
		}
	}
	return true
}

type braintreePrivateClient struct {
	scope braintreeSandboxScope
	token string
	http  *http.Client
	slots chan struct{}
}

type braintreeVerifiedNotification struct {
	Kind              string `json:"kind,omitempty"`
	OccurredAt        string `json:"occurred_at,omitempty"`
	ReceiptKey        string `json:"receipt_key,omitempty"`
	ChallengeResponse string `json:"challenge_response,omitempty"`
}

func newBraintreePrivateClient(path, token string, scope braintreeSandboxScope) (*braintreePrivateClient, error) {
	if !filepath.IsAbs(path) || filepath.Clean(path) != path || !sandboxVerifierToken.MatchString(token) || !scope.valid() {
		return nil, errSandboxVerificationUnavailable
	}
	return &braintreePrivateClient{
		scope: scope, token: token, slots: make(chan struct{}, 4),
		http: &http.Client{
			Timeout: 2 * time.Second,
			CheckRedirect: func(*http.Request, []*http.Request) error {
				return http.ErrUseLastResponse
			},
			Transport: &http.Transport{
				// Deliberately do not honor HTTP_PROXY or dial any TCP host.
				DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
					dialer := net.Dialer{Timeout: 250 * time.Millisecond}
					return dialer.DialContext(ctx, "unix", path)
				},
				DisableKeepAlives:      true,
				DisableCompression:     true,
				MaxResponseHeaderBytes: 4096,
			},
		},
	}, nil
}

func (c *braintreePrivateClient) call(ctx context.Context, scope braintreeSandboxScope, challenge bool, body []byte) (braintreeVerifiedNotification, error) {
	if c == nil || scope != c.scope {
		return braintreeVerifiedNotification{}, errSandboxVerificationUnavailable
	}
	path, max := "/verify", 1024*1024
	if challenge {
		path, max = "/challenge", 128
	}
	if len(body) == 0 || len(body) > max {
		return braintreeVerifiedNotification{}, errSandboxVerificationRejected
	}
	select {
	case c.slots <- struct{}{}:
		defer func() { <-c.slots }()
	case <-ctx.Done():
		return braintreeVerifiedNotification{}, errSandboxVerificationUnavailable
	default:
		return braintreeVerifiedNotification{}, errSandboxVerificationUnavailable
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, "http://braintree-sandbox.internal"+path, bytes.NewReader(body))
	if err != nil {
		return braintreeVerifiedNotification{}, errSandboxVerificationUnavailable
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	req.Header.Set("Authorization", "Bearer "+c.token)
	req.Header.Set("X-Hookstride-Workspace", scope.workspace)
	req.Header.Set("X-Hookstride-Project", scope.project)
	req.Header.Set("X-Hookstride-Source", scope.source)
	req.Header.Set("X-Hookstride-Activation", scope.activation)
	res, err := c.http.Do(req)
	if err != nil {
		return braintreeVerifiedNotification{}, errSandboxVerificationUnavailable
	}
	defer res.Body.Close()
	if res.StatusCode == http.StatusUnauthorized || res.StatusCode == http.StatusBadRequest {
		return braintreeVerifiedNotification{}, errSandboxVerificationRejected
	}
	if res.StatusCode != http.StatusOK || res.Header.Get("Content-Type") != "application/json" {
		return braintreeVerifiedNotification{}, errSandboxVerificationUnavailable
	}
	wire, err := io.ReadAll(io.LimitReader(res.Body, 2049))
	var response braintreeVerifiedNotification
	if err != nil || len(wire) > 2048 {
		return braintreeVerifiedNotification{}, errSandboxVerificationUnavailable
	}
	decoder := json.NewDecoder(bytes.NewReader(wire))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&response) != nil || decoder.Decode(new(any)) != io.EOF {
		return braintreeVerifiedNotification{}, errSandboxVerificationUnavailable
	}
	if challenge {
		if response.Kind != "" || response.ReceiptKey != "" || response.OccurredAt != "" ||
			len(response.ChallengeResponse) < 1 || len(response.ChallengeResponse) > 512 {
			return braintreeVerifiedNotification{}, errSandboxVerificationUnavailable
		}
	} else {
		_, stampErr := time.Parse(time.RFC3339Nano, response.OccurredAt)
		if !sandboxKind.MatchString(response.Kind) || !sandboxVerifierToken.MatchString(response.ReceiptKey) ||
			stampErr != nil || response.ChallengeResponse != "" {
			return braintreeVerifiedNotification{}, errSandboxVerificationUnavailable
		}
	}
	return response, nil
}
