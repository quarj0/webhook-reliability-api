package main

import (
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestGeneratePollingTokenMatchesHTTPParser(t *testing.T) {
	issued, err := generatePollingToken()
	if err != nil {
		t.Fatalf("generatePollingToken() error = %v", err)
	}
	if !strings.HasPrefix(issued.Token, "whpc_") {
		t.Fatalf("expected whpc_ prefix, got %q", issued.Token)
	}
	if len(issued.Token) != 69 {
		t.Fatalf("expected length 69, got %d", len(issued.Token))
	}
	if issued.Token != strings.ToLower(issued.Token) {
		t.Fatalf("expected lowercase hex token")
	}
	if strings.Contains(issued.Prefix, issued.Token) {
		t.Fatalf("prefix must not expose full token")
	}

	req := httptest.NewRequest(http.MethodPost, "/", nil)
	req.Header.Set("Authorization", "Bearer "+issued.Token)
	parsed, ok := pollingKeyDigest(req)
	if !ok {
		t.Fatalf("pollingKeyDigest rejected generated token")
	}
	if parsed != issued.Digest {
		t.Fatalf("digest mismatch between generator and HTTP parser")
	}
}

func TestParsePollingTokenDigestRejectsMalformed(t *testing.T) {
	cases := []string{
		"",
		"hsk_live_" + strings.Repeat("a", 64),
		"whpc_" + strings.Repeat("A", 64),
		"whpc_" + strings.Repeat("a", 63),
		"whpc_" + strings.Repeat("g", 64),
	}
	for _, tc := range cases {
		if _, ok := parsePollingTokenDigest(tc); ok {
			t.Errorf("expected malformed token %q to be rejected", tc)
		}
	}
}

func TestValidatePollingConsumerName(t *testing.T) {
	if err := validatePollingConsumerName("billing-worker"); err != nil {
		t.Fatalf("unexpected error for valid name: %v", err)
	}
	invalid := []string{"", "  leading", "trailing  ", strings.Repeat("x", 121)}
	for _, name := range invalid {
		if err := validatePollingConsumerName(name); !errors.Is(err, errInvalidPollingConsumerName) {
			t.Errorf("expected errInvalidPollingConsumerName for %q, got %v", name, err)
		}
	}
}

func TestValidatePollingGrant(t *testing.T) {
	now := time.Date(2026, 12, 17, 12, 0, 0, 0, time.UTC)
	valid := issuePollingCredentialParams{
		AllowRead: true,
		AllowAck:  false,
		ExpiresAt: now.Add(time.Hour),
	}
	if _, err := validatePollingGrant(valid, now); err != nil {
		t.Fatalf("unexpected error for valid grant: %v", err)
	}

	noScope := valid
	noScope.AllowRead = false
	if _, err := validatePollingGrant(noScope, now); !errors.Is(err, errInvalidPollingGrant) {
		t.Fatalf("expected errInvalidPollingGrant when both scopes false, got %v", err)
	}

	expired := valid
	expired.ExpiresAt = now
	if _, err := validatePollingGrant(expired, now); !errors.Is(err, errInvalidPollingGrant) {
		t.Fatalf("expected errInvalidPollingGrant for non-future expiry, got %v", err)
	}
}